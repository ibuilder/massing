"""Geometry tessellation config — the ifcopenshell iterator worker count, env-overridable.

Every geometry pass (bake / clash / export / edit republish) runs ifcopenshell's iterator across
`cpu_count()-1` worker processes by default. That's right for a single interactive request, but it
*oversubscribes* the CPU when many passes run at once — e.g. the test gate runs ~180 tests concurrently,
each doing geometry, so cpu-1 workers × cpu-1 tests thrashes. Set `AEC_GEOM_WORKERS=1` in that outer-
parallel context so each pass is single-threaded and the outer parallelism owns the cores.
"""
from __future__ import annotations

import multiprocessing
import os


def world_settings(geom):
    """Settings that return each element's vertices where it stands in the building.

    ifcopenshell's default is the element's OWN frame, in which every wall starts at the origin. Anything
    that compares, places or exports elements together needs these instead.
    """
    settings = geom.settings()
    settings.set("use-world-coords", True)
    return settings


def geom_workers() -> int:
    """Worker processes for ONE ifcopenshell geometry iterator. `AEC_GEOM_WORKERS` overrides it.

    Scaled by how many passes are **actually running right now**, not by how many are permitted. A
    lone render still gets the machine (`cpu - 1`, as it always did); four concurrent renders get a
    quarter each. Dividing by the slot *count* instead was a regression — it cut a single render on an
    8-core box from 7 workers to 2 to protect against contention that was not happening.
    """
    override = os.environ.get("AEC_GEOM_WORKERS")
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    cpu = multiprocessing.cpu_count()
    with _INFLIGHT_LOCK:
        busy = max(1, _INFLIGHT[0])
    return max(1, (cpu - 1) if busy <= 1 else cpu // busy)


# --- PERF-THREADS: bound how many geometry passes run at once -----------------------------------
#
# `geom_workers()` above answers "how many processes should ONE pass use". It cannot answer "how many
# passes should run at once", and that is the number that actually thrashes a server: eight concurrent
# requests each starting a cpu-1 iterator asks for 8x(cpu-1) processes on a machine that has cpu.
#
# The existing mitigation is `AEC_GEOM_WORKERS=1`, which fixes it by turning per-pass parallelism OFF
# — right for the test gate, where the runner owns the cores, and wrong for a server, where a single
# interactive render should still use the machine. A semaphore separates the two questions: each pass
# keeps its workers, and the number of simultaneous passes is what gets bounded.
#
# Deliberately NOT a global lock around all model work. Reading properties, walking the spatial tree
# and serialising records are not CPU-bound and have no business queueing behind a tessellation.
import contextlib
import logging
import threading

_log = logging.getLogger("aec.geom")

def geom_slots() -> int:
    """How many geometry passes may run at once in this process.

    **Concurrency is chosen first, and the machine is divided among the passes** — not the other way
    round. The first version of this derived `slots = cpu // geom_workers()`, and since `geom_workers`
    defaults to `cpu - 1`, that is `cpu // (cpu-1)` = **1 on every host with three or more cores**.
    Bounding every pass to a single slot does not protect anything: it serialises all geometry, makes
    each queued request wait the full timeout, and then lets it proceed unbounded anyway. Worse than
    doing nothing, and the test suite could not see it because nothing there renders concurrently.

    Capped at 4 because past that the passes contend for memory bandwidth rather than cores, and a
    server that renders four drawings at once is already responsive.
    """
    override = os.environ.get("AEC_GEOM_SLOTS")
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    cpu = multiprocessing.cpu_count()
    # Floor of 2 on anything but a single-core box: one slot is the "worse than nothing" state this
    # docstring warns about — every queued pass waits the full timeout and then proceeds unbounded.
    # `cpu // 2` alone still produced exactly that on 2- and 3-core hosts.
    return 1 if cpu < 2 else max(2, min(4, cpu // 2))


_SLOTS = threading.BoundedSemaphore(geom_slots())

#: Passes running right now, across all threads. Drives `geom_workers` so a lone render still gets
#: the machine. A plain list because it is mutated under `_INFLIGHT_LOCK` and must not be rebound.
_INFLIGHT = [0]
_INFLIGHT_LOCK = threading.Lock()

#: Re-entrancy marker. Genuinely per-thread — "am *I* already inside a pass" is a thread question.
#: But it must only ever be touched BY that thread; see `_SlottedIterator._finish`.
_depth = threading.local()

#: How long a pass waits for a slot before going ahead anyway. This is a fairness guard, not a
#: correctness gate — see `geometry_slot`.
_WAIT_S = float(os.environ.get("AEC_GEOM_WAIT_S", "30"))


@contextlib.contextmanager
def geometry_slot():
    """Hold one of the geometry slots for the duration of a tessellation pass.

    **Re-entrant per thread.** A nested pass on a thread that already holds a slot does not try to
    take a second one. Without this, any future call chain where one geometry pass invokes another
    deadlocks the moment slots are scarce — and a deadlock inside a render is about the least
    diagnosable failure this codebase could ship. Nothing nests today; this makes it safe when
    something does.

    **A timeout proceeds rather than fails.** If no slot frees within the wait, the pass runs anyway
    and says so. The semaphore exists to stop a thundering herd of iterators, not to decide whether a
    user gets their drawing — briefly oversubscribing the CPU is a worse outcome than a request that
    hangs forever, and much better than one that errors because the machine was busy.
    """
    if getattr(_depth, "n", 0):
        _depth.n += 1
        try:
            yield
        finally:
            _depth.n -= 1
        return

    got = _SLOTS.acquire(timeout=_WAIT_S)
    if not got:
        _log.warning("geometry slot wait exceeded %.0fs — proceeding unbounded", _WAIT_S)
    _depth.n = 1
    try:
        yield
    finally:
        _depth.n = 0
        if got:
            _SLOTS.release()


class _SlottedIterator:
    """An ifcopenshell geometry iterator that holds a concurrency slot for as long as it is being read.

    The slot has to span **consumption**, not construction — the work is in `next()`, not in building
    the object. Wrapping the iterator instead of the call site is what makes this a one-line change at
    thirteen places rather than thirteen restructures of loops that all differ.

    Release is deterministic on both ways a read ends normally:
      - `initialize()` returning False — nothing to iterate, so let go immediately;
      - `next()` returning False — exhausted.
    `__del__` is a **backstop only**, for a caller that breaks out early or raises. It is not the
    primary path, because relying on GC for a concurrency primitive is how you get a hang that
    reproduces once a week.

    **And if the backstop misses entirely, nothing breaks.** `geometry_slot` acquires with a timeout
    and proceeds regardless, so a leaked slot degrades this to the unbounded behaviour we already had
    — never to a deadlock. That property is what makes wiring it safe rather than clever.
    """

    __slots__ = ("_it", "_rel", "_done", "_owner")

    def __init__(self, it, release):
        self._it, self._rel, self._done = it, release, False
        self._owner = threading.get_ident()   # only this thread may touch its own thread-local

    def _finish(self):
        """Release the slot exactly once.

        `__del__` can run on **any** thread — the garbage collector's, not the creator's. The first
        version decremented a thread-local from whichever thread happened to collect the object,
        which left the creating thread (a long-lived pooled worker) permanently marked "already
        inside a pass". That thread would then never take a slot again: the bound silently switched
        itself off for that worker, forever, with nothing to see. So the depth marker is only touched
        on the owning thread; the semaphore itself is thread-agnostic and is always released.
        """
        if self._done:
            return
        self._done = True
        try:
            self._rel(threading.get_ident() == self._owner)
        except Exception:   # noqa: BLE001 — releasing must never raise into a render
            pass

    def initialize(self):
        try:
            ok = self._it.initialize()
        except Exception:
            self._finish()
            raise
        if not ok:
            self._finish()
        return ok

    def get(self):
        return self._it.get()

    def next(self):
        try:
            ok = self._it.next()
        except Exception:
            self._finish()
            raise
        if not ok:
            self._finish()
        return ok

    def __getattr__(self, name):        # anything else (get_native, etc.) passes straight through
        return getattr(self._it, name)

    def __iter__(self):
        """Explicit because Python resolves special methods on the TYPE, never through
        `__getattr__` — so a wrapper that forwards everything else is still not iterable, and
        `for shape in bounded_iterator(...)` would raise despite the real iterator supporting it.
        That would make the "drop-in" claim false in exactly the idiom people reach for first."""
        return iter(self._it)

    def __del__(self):
        self._finish()


def bounded_iterator(geom_module, settings, model, num_threads=None):
    """`geom.iterator(settings, model, geom_workers())`, bounded by a concurrency slot.

    Drop-in: the returned object answers `initialize` / `get` / `next` like the real iterator and
    forwards everything else. Use this at every geometry site so the number of simultaneous
    tessellations is bounded, while each pass keeps its own worker processes.
    """
    workers = geom_workers() if num_threads is None else max(1, int(num_threads))

    if getattr(_depth, "n", 0):          # already inside a slot on this thread — do not take another
        return geom_module.iterator(settings, model, workers)

    got = _SLOTS.acquire(timeout=_WAIT_S)
    if not got:
        _log.warning("geometry slot wait exceeded %.0fs — proceeding unbounded", _WAIT_S)
    _depth.n = getattr(_depth, "n", 0) + 1
    with _INFLIGHT_LOCK:
        _INFLIGHT[0] += 1

    def _release(own_thread=True):
        if own_thread:
            _depth.n = max(0, getattr(_depth, "n", 1) - 1)
        with _INFLIGHT_LOCK:
            _INFLIGHT[0] = max(0, _INFLIGHT[0] - 1)
        if got:
            _SLOTS.release()

    # Construct INSIDE the guard. The slot is already held at this point, and if the iterator
    # constructor raises there is no `_SlottedIterator` to be finalised — so `__del__` never runs and
    # the slot is gone for the life of the process. One such failure would permanently shrink the
    # pool and add the full timeout to every later pass, silently, because callers upstream turn this
    # exception into a 400.
    try:
        return _SlottedIterator(geom_module.iterator(settings, model, workers), _release)
    except BaseException:
        _release()
        raise

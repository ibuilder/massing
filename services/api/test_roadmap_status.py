"""An item marked OPEN whose own gate reports DONE fails the build.

**This roadmap's most persistent defect is a status line, not a bug.** Its own history says so
repeatedly — "two whole bands read as open and were entirely finished" (2026-08-28), the five stale
status lines counted in the SCALE-SEAM ring, "A pull request is the one staleness clock in this file
with a real timestamp on it, and nothing consulted it." A premise-check on 2026-08-29 found four more
in one pass, including **Band 2's ⭐ — the file's own highest-value marker — pointing at an item whose
closing line already read "R46 IS COMPLETE".**

**Two neighbours already exist, and this is deliberately neither of them.**

* `roadmapLanes.test.ts` checks that every open item is in a lane — bookkeeping *between two lists*,
  neither of which measures anything.
* `roadmapStale.test.ts` is much closer: *"an item the roadmap calls OPEN must not already be
  implemented."* But it works from a **self-declaration** — it looks for a module announcing itself as
  that item's implementation. That catches an item whose work lives in one identifiable place, and it
  is why it did not catch R46 or R37-TRIAGE: neither is implemented BY a module. R46 is a count over a
  vendored package's reachability closure; R37-TRIAGE is a count of unreferenced public functions
  across the whole service. Nothing declares itself as either, so a declaration-based check is blind
  to both by construction — and both sat stale for two weeks with that gate green.

This one asks a third question: **does the item's own gate report the work done?** A measurement, not
a declaration and not a cross-reference. For the items that HAVE a measurement. Each entry pairs a roadmap item code with a
predicate that returns True when the thing the item asks for is done. If the roadmap still marks that
code open, this fails and names it. The predicates call the real gates — the same functions that
answer the question for a human — so the check cannot drift from what those gates report.

**Deliberately small, and it grows only when a measurement exists.** Most items are prose about
product decisions and cannot be measured; inventing a predicate for those would produce a check that
is either vacuous or wrong, which is the failure this file exists to catch. Two items qualify today.
A third that is genuinely open (SCALE-SEAM ㉘) is included as a NEGATIVE control: it asserts the gate
can still say "open", so a bug that made every predicate return False would not pass silently.
"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = pathlib.Path(__file__).resolve().parent
ROADMAP = (ROOT / "docs" / "roadmap.md").read_text(encoding="utf-8")

FAILED: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + label + (("   " + detail) if detail else ""))
    if not ok:
        FAILED.append(label)


#: The markers a heading may carry before its bold code. **The first four were the whole list, and
#: it was blind to five live headings** — `⛔`, `❌` and a `~~struck~~` code made the bullet regex
#: fail to match at all, so `marked_open` returned False and the loop below filed the item under
#: *"closed, and its gate agrees"*. **Fail-open, in the file whose entire subject is a marker that
#: stopped being true**: a registered item marked ⛔ would have reported PASS with its gate never
#: consulted. Measured on 2026-10-13 while closing WS-BTN-DEAD: 163 headings with the wide list
#: against 158 with the narrow one — QUALITY-ROOM, R22-PHOTO-CV, R23-PICKING, R43-CRUD-FRAGMENTS
#: and SRI. `test_gap_records.py` paid for exactly this (*"a population smaller than it looks
#: reports a clean tree in exactly the same words as a clean tree"*) and its repair was not the
#: wider list — *"a hand-widened list is a list somebody stopped widening"* — but the parity check
#: below it, which found `❌` after `⛔` and `~~` had been added by hand from the same measurement.
MARKERS = ("✅", "◧", "🟡", "⭐", "⛔", "❌")

#: What a heading's bold span looks like when it is an item CODE rather than prose. Load-bearing for
#: the parity check only: without it the loose derivation also matches `**done**`, `**settled**` and
#: `**HTML-escapes**` from mid-prose bullets, and the two sides disagree by three for a reason that
#: has nothing to do with markers.
_CODE_SHAPE = re.compile(r"^[A-Z][A-Z0-9]*(?:[-.][A-Z0-9]+)*$")


def marked_open(code: str) -> bool:
    """Whether `code` still heads a bullet the roadmap counts as open.

    Mirrors `roadmapLanes.test.ts`: a bullet carrying ✅ is shipped-but-not-yet-archived and is not
    work anyone can pick up. Matched on the item's own heading line, not on every mention — the codes
    are referenced all over the file in prose and in the lane table.

    A `~~struck~~` code counts as a heading too: struck means withdrawn, which is a status, and a
    status this cannot see is a status it reports as absent.
    """
    pat = re.compile(rf"^\s*[-*] (?:(?:{'|'.join(MARKERS)})️? )*\*\*(?:~~)?{re.escape(code)}\b", re.M)
    return any("✅" not in m.group(0) for m in pat.finditer(ROADMAP))


def _gate_says(script: str, needle: str) -> bool:
    """Run one of this suite's own gates and look for `needle` in what it printed.

    Running it rather than importing: these gates do their work at import time and print a verdict,
    and the verdict line is the contract a human reads. Asserting on the same line means this file
    and a person reading the gate cannot disagree.
    """
    r = subprocess.run([sys.executable, str(HERE / script)], capture_output=True, text=True,
                       env={**__import__("os").environ,
                            "PYTHONPATH": f"{HERE / 'src'}{__import__('os').pathsep}{HERE.parent / 'data' / 'src'}"})
    return r.returncode == 0 and needle in (r.stdout + r.stderr)


#: code -> (predicate that is True when the item's work is DONE, what the predicate reads)
DONE_WHEN = {
    "R46": (lambda: _gate_says("test_vendor_reachable.py", "0 unreached"),
            "test_vendor_reachable reports 0 unreached vendored modules"),
    "R37-TRIAGE": (lambda: _gate_says("test_dead_code_population.py", "0 unreferenced"),
                   "test_dead_code_population reports 0 unreferenced public functions"),
    #: Registered by the pull request that CLOSED it, which is the thing `test_gap_records` exists
    #: because nothing forces: *a registry reports on what it contains, and its silence is
    #: indistinguishable from a clean bill.* The needle deliberately avoids the path and operation
    #: counts in the same verdict line — those move on every route added, and a needle that decays
    #: with normal work is one somebody loosens rather than reads.
    "SCHEMA-UNGENERATED": (
        lambda: _gate_says("test_schema_types_agree.py", "all declared, 0 declared-but-gone"),
        "test_schema_types_agree reports every served (path, method) declared in schema.d.ts"),
    #: Same discipline, same day the item closed. The needle is "0 unreachable" and NOT the route or
    #: hook counts beside it: both move the moment somebody adds a public write route or a control,
    #: which is the normal work this gate exists to watch.
    "PORTAL-TXN-DARK": (
        lambda: _gate_says("test_portal_public_reach.py", "0 unreachable"),
        "test_portal_public_reach reports every public /shared/{token} write route reachable from "
        "the page it serves"),
    #: The needle is "all named in OPEN_STANDARDS", not "0 unwritable" — three standards are still
    #: unwritable and the item is closed for the one it was about. *A predicate that demands the
    #: whole sweep be finished cannot mark the slice that shipped*, and writing one that reads "3
    #: unwritable" would go stale the day one of them is wired, in the direction that says the item
    #: regressed.
    "CLAUSE-DARK": (
        lambda: _gate_says("test_stored_standard_writable.py", "all named in OPEN_STANDARDS"),
        "test_stored_standard_writable reports every unwritable project standard accounted for, and "
        "clause_playbook is no longer among them"),
    #: Same gate, same needle, different item — and deliberately not a count. Both items are about
    #: one standard each leaving that gate's open list; a predicate reading "2 unwritable" would mark
    #: BOTH as regressed the day `macros` is wired.
    "VIEWTPL-DARK": (
        lambda: _gate_says("test_stored_standard_writable.py", "all named in OPEN_STANDARDS"),
        "test_stored_standard_writable reports every unwritable project standard accounted for, and "
        "view_templates is no longer among them"),
    #: The needle is "(all named)" and not a count, for the third time and the same reason: the item
    #: closed for ONE engine, `drawing_qa` is still dark, and a predicate reading "2 dark" would mark
    #: this item regressed the day somebody wires it.
    "PROVENANCE-DARK": (
        lambda: _gate_says("test_verdict_reachable.py", "(all named)"),
        "test_verdict_reachable reports every unreadable verdict accounted for, and "
        "provenance_report's conclusion is reachable"),
}

#: Genuinely open, with a measurement that should say so. The negative control: without it, a bug
#: that made every predicate return False would leave this file green and useless.
def _client_methods_beyond_stayers() -> int:
    """How many methods in `client.ts` are NOT on its declared keep-list.

    SCALE-SEAM's claim is "domain methods still sit on ApiClient that belong in a mixin". This
    counts exactly that: every method the class declares, minus the ones the file itself names as
    deliberately client-level. It reaches 0 only when the split is actually done, and it cannot
    decay, because both halves are read from the file rather than written down.
    """
    src = (ROOT / "apps/web/src/api/client.ts").read_text(encoding="utf-8")
    #: `async` included. Leaving it out is what made SCALE-SEAM (85) under-count by five.
    methods = set(re.findall(r"^ {2}(?:async )?([a-zA-Z_]\w*)\(", src, re.M))
    #: The keep-list is declared in the STAYING banner, one line, comma-separated.
    stay_line = re.search(r"^ *// *the four that stay\s+(.+)$", src, re.M)
    stayers = {n.strip() for n in stay_line.group(1).split(",")} if stay_line else set()
    return len(methods - stayers)


OPEN_WHEN = {
    #: Was `client.ts` line count > 1200 until (85), then `"--- UNFILED —" in client.ts` until (87).
    #: BOTH were proxies. The line count decayed with every slice and broke on a normal extraction.
    #: The banner string was worse in a subtler way: it flipped when the CX-1 RESIDUE was placed,
    #: while 126 unrelated methods were still on the class — so it would have declared SCALE-SEAM
    #: finished with the great majority of the work outstanding. It was introduced in the same slice
    #: that argued for "a predicate that measures the claim itself", which is the whole point: a
    #: proxy can be replaced by another proxy and read as an improvement.
    #:
    #: This one counts the thing the item is about, and both of its inputs come from the file.
    "SCALE-SEAM": (lambda: _client_methods_beyond_stayers() > 0,
                   "client.ts still holds domain methods beyond its declared keep-list"),
}

check("the roadmap parsed and the codes are findable — else every check below is vacuous",
      len(ROADMAP) > 50_000 and "SCALE-SEAM" in ROADMAP, f"{len(ROADMAP)} chars")

#: **The check above guards the wrong thing, and this file shipped for weeks without noticing.**
#: It asserts the roadmap is READABLE. What every `DONE_WHEN` check depends on is that `marked_open`
#: can still say YES — because the loop below reads
#:
#:     if not marked_open(code): PASS("closed, and its gate agrees"); continue
#:
#: so a `marked_open` that can never return True sends every registered item down the PASS branch
#: and this file prints *"every item with a measurement agrees with its marker"*, which is then a
#: sentence about nothing. Measured, not reasoned: breaking the bullet regex with one literal leaves
#: every line green and the exit status 0. *A predicate that decides what to LOOK at is more
#: dangerous than one that decides what to report* — the same shape as `test_seeding_sweep`'s two
#: blind spots, one layer up, and the precondition that was supposed to catch it was aimed at the
#: file rather than at the function.
_SYNTH_OPEN = "- 🟡 **SYNTH-CODE — a thing** *(S — Lane G; **OPEN**)*\n"
_SYNTH_DONE = "- ✅ **SYNTH-CODE — a thing** *(S — Lane G; **CLOSED**)*\n"
_SYNTH_PROSE = "some prose mentioning SYNTH-CODE in passing, not as a bullet\n"


def _marked_open_on(text: str, code: str = "SYNTH-CODE") -> bool:
    """`marked_open` against arbitrary text — the same body, so a fix to one is a fix to both."""
    global ROADMAP
    real, ROADMAP = ROADMAP, text
    try:
        return marked_open(code)
    finally:
        ROADMAP = real


check("SELF-TEST: `marked_open` says YES to an open bullet — without this, every check below "
      "reports PASS by taking the `continue` branch",
      _marked_open_on(_SYNTH_OPEN), "a 🟡 bullet must read as open")
check("SELF-TEST: ...and NO to a ✅ bullet, so a shipped item is not re-reported as work",
      not _marked_open_on(_SYNTH_DONE), "a ✅ bullet must not read as open")
check("SELF-TEST: ...and NO to a bare prose mention — the codes appear all over this file and in "
      "the lane table, and matching those would make every item permanently open",
      not _marked_open_on(_SYNTH_PROSE), "only a heading line counts")
check("SELF-TEST: ...and YES against the REAL roadmap for a code known to be open, so the three "
      "synthetic arms above cannot be passing on a shape the live file has drifted away from",
      marked_open("SCALE-SEAM"), "SCALE-SEAM heads an open bullet")
check("SELF-TEST: ...and YES to a ⛔ bullet and to a ~~struck~~ code — the two shapes the narrow "
      "marker list could not match at all, which made `marked_open` answer NO and the loop file "
      "them as closed with their gate never run",
      _marked_open_on("- ⛔ **SYNTH-CODE — refused** *(Lane G)*\n")
      and _marked_open_on("- 🟡 **~~SYNTH-CODE~~ — withdrawn** *(Lane G)*\n"),
      "fail-OPEN, not fail-closed: the narrow list's miss was indistinguishable from a clean bill")


def _headings(markers_first: bool, text: str | None = None) -> set[str]:
    """Item codes heading a bullet, derived two ways — STRICT by marker list, LOOSE by shape.

    The LOOSE arm accepts any run of non-word tokens before the bold span, so it cannot be narrowed
    by a marker nobody added to `MARKERS`. If the two disagree, the marker list has stopped
    describing the file — which is the only way this gate's population can shrink silently.
    """
    lead = rf"(?:(?:{'|'.join(MARKERS)})️? )*" if markers_first else r"(?:[^\w\s*]\S*\s+)*"
    pat = re.compile(rf"^\s*[-*] {lead}\*\*(?:~~)?([A-Za-z][\w.-]*)", re.M)
    return {m.group(1) for m in pat.finditer(text if text is not None else ROADMAP)
            if _CODE_SHAPE.match(m.group(1))}


#: **The parity check below was not a check, and mutation is the only reason that is known.** Its
#: first draft derived the LOOSE arm from `MARKERS` too, so routing both arms through the same
#: alternation left the counts equal at 123 and the gate GREEN with the narrow list restored — the
#: defect `test_schema_types_agree.py` names in as many words: *a parity check between two
#: derivations that share a failure mode is not a check*. The guard is this fixture, not a sentence:
#: a marker nobody has ever added must be found by the loose arm and MISSED by the strict one, which
#: is false the instant the loose arm starts reading the marker list.
_SYNTH_UNKNOWN_MARKER = "- 🔶 **SYNTH-CODE — a marker nobody has added** *(Lane G)*\n"

check("SELF-TEST: the two parity derivations are INDEPENDENT — an unknown marker is found by shape "
      "and missed by the marker list, so the check below cannot pass by sharing a failure mode",
      _headings(False, _SYNTH_UNKNOWN_MARKER) == {"SYNTH-CODE"}
      and _headings(True, _SYNTH_UNKNOWN_MARKER) == set(),
      f"loose={sorted(_headings(False, _SYNTH_UNKNOWN_MARKER))}, "
      f"strict={sorted(_headings(True, _SYNTH_UNKNOWN_MARKER))}")

_strict, _loose = _headings(True), _headings(False)
check("PARITY: the marker list still reaches every heading a shape-based derivation finds — a "
      "hand-widened list is a list somebody stopped widening",
      _strict == _loose,
      f"{len(_strict)} by marker vs {len(_loose)} by shape; "
      f"loose-only={sorted(_loose - _strict)}, strict-only={sorted(_strict - _loose)}")
check("PARITY precondition: both derivations found a real population, so agreeing on nothing is "
      "not how the check above passes",
      len(_strict) > 100, f"{len(_strict)} item headings")

#: Group 1 is the marker run, 2 a `~~struck~~` code, 3 the code. ONE definition, because
#: `roadmapLanes.test.ts` records what a hand-kept second copy of an item regex cost it: the item
#: was in the population, absent from every lane, and the suite blamed the lane row.
_HEAD_LINE = re.compile(rf"^\s*[-*] ((?:(?:{'|'.join(MARKERS)})\ufe0f? )*)\*\*(~~)?([A-Za-z][\w.-]*)")


def _offline_heads(lines: list[str]) -> list[tuple[int, re.Match[str]]]:
    """The item headings in `lines` — the population the scan below can see at all."""
    return [(i, m) for i, ln in enumerate(lines)
            if (m := _HEAD_LINE.match(ln)) and _CODE_SHAPE.match(m.group(3))]


#: **The marker is read from the heading LINE, and the roadmap carried two conventions for it.**
#: `marked_open`'s match spans only as far as the code, so a ✅ written anywhere AFTER it — later on
#: the same line, or on a continuation line of the same entry — is invisible, and the item reports as
#: open work. Two shipped that way: SYSTEM-COLUMN-PHANTOM and COURT-SPLIT, both **closed 2026-09-13**
#: and both still named by `_open_headings()` on 2026-12-31, which is how they were found — a reader
#: following the open list at finished work, the cost `test_gap_records.py` exists to stop.
#:
#: **The repair is NOT to widen the predicate, and the reason is this file's own doctrine two
#: sections away**: the all-negated verdict gate reads its marker "from the contiguous comment block
#: above the key and nowhere else", because a marker further off "would let one declaration bless
#: every later verdict". The same holds here — a ✅ deep in a long entry would bless the entry's whole
#: body, and `roadmapLanes.test.ts` already says in as many words that *the item marker is the
#: authority*. So the second convention is FORBIDDEN rather than parsed, and both readers (here and
#: the TS lane gate, which shares the blind spot line for line) stay correct without changing either.
#:
#: The looseness is deliberate and it is safe HERE for a reason that does not generalise: this
#: predicate decides what to REPORT as a violation, so a false positive reds the build and somebody
#: looks, where the same looseness inside `marked_open` would invent a closure and go quiet. *The
#: direction a predicate fails in is what decides how loose it may be.*
def _offline_closures(text: str | None = None) -> list[str]:
    """Items whose heading line carries no ✅ while the entry declares one where no parser reads it."""
    lines = (text if text is not None else ROADMAP).split("\n")
    heads = _offline_heads(lines)
    starts = {i for i, _ in heads}
    out = []
    for i, m in heads:
        if "✅" in m.group(1) or m.group(2):      # already conforming, or withdrawn
            continue
        # The entry's OWN heading paragraph: its line after the marker run, then continuation lines.
        # Stopping at the next heading as well as at a blank line is load-bearing — bullets in the
        # parked bands sit with no blank line between them, and without it the walk ran on into the
        # NEXT item's ✅ and reported 6 where the answer is 2. *A wrong question returns a confident
        # number*, and this one came with a list of codes attached, which reads as evidence.
        para = [lines[i][m.end(1):]]
        for j in range(i + 1, len(lines)):
            if not lines[j].strip() or j in starts:
                break
            para.append(lines[j])
        if "✅" in "\n".join(para):
            out.append(f"{m.group(3)} (L{i + 1})")
    return out


#: Frozen as the two entries SHIPPED, not fetched: `test_gap_records.py` paid for a replay that used
#: `git show` and failed only in CI, whose checkout is shallow. *A proof-of-reach that depends on the
#: depth of somebody's clone is not a proof.*
_SHIPPED_OFFLINE = """- **SYSTEM-COLUMN-PHANTOM — two names in `SYSTEM_COLUMNS` exist on no register table, and asking
  for one is a 500** — **✅ CLOSED 2026-09-13**, gated by `services/api/test_system_columns.py`
  *(XS — Lane C; found 2026-09-13 while resolving a JSON-NULL-CLASS exemption)*

- **COURT-SPLIT — the register screen and every server-side report disagree about whose court a
  record is in, on 10 states across 9 modules** — **✅ CLOSED 2026-09-13**, gated by
  `services/api/test_court_primary.py` *(S — Lane C)*
"""
_FIXED_OFFLINE = _SHIPPED_OFFLINE.replace("- **SYSTEM", "- ✅ **SYSTEM").replace("- **COURT", "- ✅ **COURT")
#: Two bullets with NO blank line between them, the second closed — the shape that made the first
#: draft of the walk report four codes it had no view of.
_ADJACENT_BULLETS = ("- **SYNTH-OPEN — an open item, no marker** *(Lane G)*\n"
                     "- ✅ **SYNTH-DONE — the next item, closed** *(Lane G)*\n")
#: The same defect on ONE line. Measured at 0 in the tree before it was covered, so it costs no
#: exemption — the bound `test_route_shadow.py` measured before widening its own probe.
_ONE_LINE_OFFLINE = "- **SYNTH-INLINE — closed on one line** — **✅ CLOSED 2026-01-01**\n"

check("SELF-TEST: the off-line-marker scan RE-FINDS both entries as they shipped — without this the "
      "clean verdict below is a scan that cannot see the thing it is named for",
      sorted(c.split(" ")[0] for c in _offline_closures(_SHIPPED_OFFLINE))
      == ["COURT-SPLIT", "SYSTEM-COLUMN-PHANTOM"],
      f"found {_offline_closures(_SHIPPED_OFFLINE)}")
check("SELF-TEST: ...and goes quiet once the ✅ moves onto the heading line, so it is the CONVENTION "
      "being checked and not merely the presence of a ✅ somewhere in the entry",
      _offline_closures(_FIXED_OFFLINE) == [], f"found {_offline_closures(_FIXED_OFFLINE)}")
check("SELF-TEST: ...and does not charge an open item with its NEIGHBOUR's closure — the paragraph "
      "walk stops at the next heading, not only at a blank line",
      _offline_closures(_ADJACENT_BULLETS) == [], f"found {_offline_closures(_ADJACENT_BULLETS)}")
check("SELF-TEST: ...and catches the one-line form, where the ✅ trails the code on the heading line "
      "itself and is just as invisible to `marked_open`",
      [c.split(" ")[0] for c in _offline_closures(_ONE_LINE_OFFLINE)] == ["SYNTH-INLINE"],
      f"found {_offline_closures(_ONE_LINE_OFFLINE)}")

_offline_pop = len(_offline_heads(ROADMAP.split("\n")))
check("PRECONDITION: the scan below walked a real population of heading paragraphs — a regex that "
      "has stopped matching the file reports a clean tree in the same words as a clean tree",
      _offline_pop > 100, f"{_offline_pop} heading paragraphs walked")

_offline = _offline_closures()
check("every closed item declares it on its heading LINE, where both this gate and "
      "`apps/web/src/shell/roadmapLanes.test.ts` read it — a ✅ anywhere else reports as open work",
      _offline == [], f"{len(_offline)} entry(ies) closed where no parser looks: {_offline}")

#: **The closed branch below prints an unconditional True, and its label used to say "its gate
#: agrees".** It does not ask the gate — `done()` is never called on this path — so seven lines a run
#: asserted a measurement that had not happened. CLAUDE.md note 13 names this exact move and the
#: repair it chose: `cross_process_status()` reports the DIALECT, so its label was narrowed to say the
#: advisory path was *available* rather than that a lock was *taken*.
#:
#: **Narrowed rather than strengthened, and that is MEASURED rather than assumed.** Evaluating
#: `done()` here costs 30.6s per run (timed, six distinct gates) and buys nothing: every gate cited in
#: `DONE_WHEN` is itself in `run_tests.py`'s `TESTS` manifest, so work that regresses under a ✅ reds
#: that gate directly in the same suite. *A check is worth its cost where it is the ONLY one*, and
#: here it is the second. What this file uniquely sees is the OTHER direction — an item still marked
#: OPEN whose gate says the work is done — which is the branch below that does run the predicate.
for code, (done, what) in DONE_WHEN.items():
    if not marked_open(code):
        check(f"{code} is marked closed, so the stale-OPEN question below does not arise for it "
              f"(its work is held by the gate itself, which this suite runs)", True, what)
        continue
    check(f"{code} is marked OPEN but its gate says the work is done", not done(),
          f"{what} — close the entry, or the ranking sends a reader at finished work")

for code, (still_open, what) in OPEN_WHEN.items():
    check(f"{code} is open and its measurement still says so", still_open(),
          f"{what} (negative control: proves a False predicate is not how this passes)")

# The counts are DERIVED, not written. This line said "the two that HAVE a gate" and was wrong the
# moment a third registered itself — the narrative-copy-of-a-number drift CLAUDE.md names for
# `viewer/app.ts`, reproduced inside the gate whose whole subject is markers that stopped being true.
print((f"ROADMAP-STATUS OK — every item with a measurement agrees with its marker. "
       f"The four found by hand on 2026-08-29 (R46, R37-TRIAGE, R37-TESTED-UNWIRED, QTO-TRADE) are "
       f"corrected; {len(DONE_WHEN)} closed item(s) and {len(OPEN_WHEN)} open one(s) are held by a "
       f"gate here — {', '.join(sorted(DONE_WHEN))} closed, {', '.join(sorted(OPEN_WHEN))} open.")
      if not FAILED else f"roadmap_status: {len(FAILED)} FAILED — {FAILED}")
sys.exit(1 if FAILED else 0)

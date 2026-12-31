"""CMMS — preventive-maintenance generation + work-order KPIs for the operations phase.

Post-turnover, 80% of a building's lifetime cost is operations; the discipline that controls it is a
CMMS loop: PM schedules generate work orders before failures happen, and KPIs (PM compliance, MTTR,
open-by-priority) show whether maintenance is proactive or reactive. Deterministic, on the config-
driven `work_order` / `pm_schedule` modules; emergency replacements typically cost 40-65% more than
planned work, which is the economic case for the PM loop.

CMMS-TRUNC — WHY EVERY READ BELOW IS EXACT OR DECLARES ITS COVERAGE
-------------------------------------------------------------------
Both functions here used to read their population with ONE bounded `list_records` call —
`limit=10000` for work orders, `limit=1000` for schedules. `list_records` orders by `created_at`
**ascending** and applies the limit last, so that bound does not return "most of the work orders": it
returns the OLDEST ten thousand, and everything after them is invisible with no signal of any kind.

That is not a rounding error in either place, and the two failures run in opposite directions:

* `generate_pm` built its idempotence guard from that page. The open PM work orders the guard exists
  to find are, by construction, the NEWEST rows in the table — so past the bound it sees none of
  them, concludes every active schedule is due, and creates a duplicate preventive work order for
  every one of them on every run, advancing `next_due` each time. **The guard degrades to nothing
  exactly as a building accumulates history**, which is when PM matters most. A commercial building
  with 500 assets on monthly PM crosses 10,000 work orders inside two years, so this is an
  operations-horizon bound, not a hypothetical one. The schedule read had the same shape: past 1,000
  active schedules the newest assets were never maintained at all.
* `kpis` computed every number from that same page and returned `total: len(wos)` — the length of a
  page presented as the total. Because old work orders are the ones most likely to be closed, the
  bias is not random: `open` is understated, `overdue` is understated, and `pm_compliance_pct` is
  measured against ancient work while the screen labels it "PM compliance".

So: the counts come from `count_records`, which counts in SQL and cannot truncate. The guard's
population is read WHOLE, which is affordable because it is narrow by construction (below). The two
metrics that compare one field to ANOTHER — `completed_date` vs `due_date` for compliance, and
`created_at` -> `completed_date` for MTTR — cannot be expressed as a field-to-value filter, so they
scan the MOST RECENT rows and report their own coverage (`pm_scanned`, `mttr_scanned`,
`scan_truncated`). A subset verdict that does not carry its subset is the defect this file had."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any

from . import modules as me
from .timeutil import utc_today

_DONE = ("completed", "verified")

#: Rows per page when a population has to be read WHOLE. Small on purpose: these reads terminate on a
#: short page, so the page size trades round-trips against memory and never against correctness.
_PAGE = 500

#: How many of the MOST RECENT matching rows a metric scans when SQL cannot express it. Unlike the
#: bounds this module replaced, hitting this one is REPORTED (`scan_truncated`) rather than silent.
_SCAN = 2000


def _d(rec: dict) -> dict:
    return rec.get("data") or {}


def _parse(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _options(field: str) -> list[str]:
    """The declared options of a `work_order` select field, read from the module definition.

    Derived rather than copied: a literal list here would silently lose a bucket the day somebody adds
    an option to `modules/work_order/module.json`, and a missing bucket is indistinguishable from a
    zero on the screen.

    It REFUSES an unloaded registry rather than answering `[]`. `me.REGISTRY` is populated by
    `load_registry()` at app startup, so in any process that has not run it every lookup here misses
    and the buckets below collapse to their fallback — a count that is short with no signal, which is
    the exact failure this module was fixed for. An empty list is a real answer only for a field that
    declares no options; an absent module is a programming error and says so."""
    mod = me.REGISTRY.get("work_order")
    if mod is None:
        raise RuntimeError("work_order is not in the module registry — load_registry() has not run, "
                           "and guessing an empty option list here would under-count every bucket")
    for f in mod.get("fields") or []:
        if f.get("name") == field:
            return [str(o) for o in (f.get("options") or [])]
    return []


def _every(db, key: str, pid: str, **kw) -> Iterator[dict]:
    """Every record matching `kw`, page by page, until the register is exhausted.

    For a population that must be read whole. One large `limit` is a guess that fails SILENTLY when
    it is wrong — `list_records` returns a full page and says nothing about the rest — so this
    terminates on a short page instead, and cannot be wrong for a bigger building."""
    offset = 0
    while True:
        page = me.list_records(db, key, pid, limit=_PAGE, offset=offset, **kw)
        yield from page
        if len(page) < _PAGE:
            return
        offset += _PAGE


def _open_pm_schedules(db, pid: str) -> set[str]:
    """The id of every `pm_schedule` that already has an OPEN work order against it — exactly.

    Narrow by construction, which is what makes reading it whole affordable: `pm_schedule nonempty`
    drops corrective and emergency work entirely, and excluding the done states drops the closed
    history — the part that grows without bound. What remains is bounded by the number of schedules,
    because at most one open PM per schedule is precisely the invariant this set maintains."""
    return {str(sid) for wo in _every(db, "work_order", pid,
                                      filters=[("pm_schedule", "nonempty", "")],
                                      exclude_states=list(_DONE))
            if (sid := _d(wo).get("pm_schedule"))}


def generate_pm(db, pid: str, actor: str, as_of: date | None = None) -> dict[str, Any]:
    """Create preventive work orders for every ACTIVE pm_schedule that's due (next_due <= today, or
    never done). Idempotent per cycle: skips a schedule that already has an open PM work order linked.
    Advances next_due by frequency_days.

    Both populations are read whole — see CMMS-TRUNC in the module header. The schedules are
    materialised before the loop rather than streamed, because the loop WRITES to that same register
    (`next_due`), and a reader paging a table it is editing is a question nobody should have to
    answer when a list costs nothing."""
    today = as_of or utc_today()
    open_pm_for = _open_pm_schedules(db, pid)
    scheds = list(_every(db, "pm_schedule", pid, state="active"))
    created = []
    for s in scheds:
        d = _d(s)
        freq = int(float(d.get("frequency_days") or 0) or 0)
        if freq <= 0 or str(s["id"]) in open_pm_for:
            continue
        nxt = _parse(d.get("next_due")) or _parse(d.get("last_done"))
        if nxt and nxt > today:
            continue
        wo = me.create_record(db, "work_order", pid, {"data": {
            "subject": f"PM: {s.get('title') or d.get('subject') or s.get('ref')}",
            "wo_type": "Preventive", "priority": "Medium",
            "description": d.get("tasks") or "", "asset": d.get("asset"),
            "due_date": (today + timedelta(days=7)).isoformat(),
            "pm_schedule": s["id"],
        }}, actor, "GC")
        me.update_record(db, "pm_schedule", pid, s["id"],
                         {"next_due": (today + timedelta(days=freq)).isoformat()}, actor, "GC")
        created.append({"work_order": wo["ref"], "schedule": s.get("ref")})
    return {"generated": len(created), "work_orders": created, "as_of": today.isoformat()}


def _recent(db, pid: str, state: str, spec: tuple[str, str, str]) -> tuple[list[dict], bool]:
    """The most recent `_SCAN` work orders in `state` matching `spec`, and whether the bound was hit.

    Newest first, deliberately: a maintenance KPI is a statement about how the building is being run
    NOW, and the ascending default would have answered it with the oldest work on file."""
    rows = me.list_records(db, "work_order", pid, state=state, filters=[spec],
                           sort="created_at", sort_dir="desc", limit=_SCAN)
    return rows, len(rows) >= _SCAN


def kpis(db, pid: str, as_of: date | None = None) -> dict[str, Any]:
    """Maintenance KPIs: open by priority/type, overdue, PM compliance % (preventive WOs done on/before
    due), and MTTR in days (created -> completed_date, corrective+emergency only).

    The counts are SQL counts over the WHOLE register. `pm_compliance_pct` and `mttr_days` compare one
    field to another, which a field-to-value filter cannot express, so they scan the most recent rows
    and declare their coverage in `pm_scanned`, `mttr_scanned` and `scan_truncated` — read those
    before quoting either number. See CMMS-TRUNC in the module header."""
    today = as_of or utc_today()
    done = list(_DONE)

    def n(**kw) -> int:
        return me.count_records(db, "work_order", pid, **kw)

    total = n()
    completed = sum(n(state=st) for st in done)
    # `due_date < today` as a lexicographic comparison: ISO dates order correctly as text, including
    # when a value carries a time suffix. `nonempty` is not decoration — without it an unset due date
    # is an empty string, which compares <= every date and would report half the register overdue.
    overdue = n(filters=[("due_date", "nonempty", ""),
                         ("due_date", "lte", (today - timedelta(days=1)).isoformat())],
                exclude_states=done)

    open_by_priority: dict[str, int] = {}
    for p in _options("priority"):
        if c := n(filters=[("priority", "eq", p)], exclude_states=done):
            open_by_priority[p] = c
    if c := n(filters=[("priority", "empty", "")], exclude_states=done):
        open_by_priority["(none)"] = c

    by_type: dict[str, int] = {}
    for t in _options("wo_type"):
        if c := n(filters=[("wo_type", "eq", t)]):
            by_type[t] = c
    # An untyped work order counted as Corrective before this change and still does. Moving it to a
    # bucket of its own would shift a number on a screen for a reason unrelated to the truncation
    # this fixes, and one correction at a time is how a correction stays checkable.
    if c := n(filters=[("wo_type", "empty", "")]):
        by_type["Corrective"] = by_type.get("Corrective", 0) + c

    pm_total = pm_on_time = pm_scanned = 0
    truncated = False
    for st in done:
        rows, hit = _recent(db, pid, st, ("wo_type", "eq", "Preventive"))
        pm_scanned += len(rows)
        truncated = truncated or hit
        for wo in rows:
            d = _d(wo)
            pm_total += 1
            due, comp = _parse(d.get("due_date")), _parse(d.get("completed_date"))
            if comp and (not due or comp <= due):
                pm_on_time += 1

    ttr_days: list[float] = []
    mttr_scanned = 0
    # The untyped rows ride along here for the same reason they land in Corrective above: that is
    # where the previous `d.get("wo_type") or "Corrective"` default put them.
    for st in done:
        for spec in (("wo_type", "eq", "Corrective"), ("wo_type", "eq", "Emergency"),
                     ("wo_type", "empty", "")):
            rows, hit = _recent(db, pid, st, spec)
            mttr_scanned += len(rows)
            truncated = truncated or hit
            for wo in rows:
                comp, created_at = _parse(_d(wo).get("completed_date")), wo.get("created_at")
                if comp and created_at:
                    try:
                        c0 = datetime.fromisoformat(str(created_at).replace("Z", "+00:00")).date()
                        ttr_days.append(max(0, (comp - c0).days))
                    except ValueError:
                        pass

    return {
        "total": total, "open": total - completed, "completed": completed, "overdue": overdue,
        "open_by_priority": open_by_priority, "by_type": by_type,
        "pm_compliance_pct": round(100 * pm_on_time / pm_total, 1) if pm_total else None,
        "mttr_days": round(sum(ttr_days) / len(ttr_days), 1) if ttr_days else None,
        # COVERAGE — what the two scanned metrics above were actually computed over. `total`, `open`,
        # `completed` and `overdue` carry none because they are exact.
        "pm_scanned": pm_scanned, "mttr_scanned": mttr_scanned, "scan_truncated": truncated,
    }

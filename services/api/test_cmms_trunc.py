"""CMMS-TRUNC — the PM guard and the KPI totals must be exact, not a page of the OLDEST rows.

Run: PYTHONPATH="src:../data/src" ./.venv/bin/python test_cmms_trunc.py

WHY THIS EXISTS BESIDE test_operations.py, WHICH ALREADY TESTS BOTH FUNCTIONS
-----------------------------------------------------------------------------
`test_operations.py` asserts that a second `generate-pm` run creates nothing, and that `kpis` reports
`total == 2`. Both pass whatever the read bound is, because two rows fit inside every bound anybody
has ever written. The defect lives entirely past the bound: `list_records` orders by `created_at`
ASCENDING and applies its limit last, so a bounded read returns the OLDEST rows, while the open PM
work orders the guard exists to find are by construction the NEWEST. Once the closed history is
longer than the bound the guard sees none of them — and then it fails for every schedule at once,
creating a duplicate preventive work order per active schedule on every run, for ever.

**A test of a bound has to cross the bound.** Ten thousand rows is not a fixture, so every check here
runs with `_PAGE`/`_SCAN` shrunk, which is sound only because the fix pages to EXHAUSTION: the answer
must not depend on the page size, and that independence is itself the thing being asserted.

Each check is followed by its MUTATION — the pre-fix read reinstated verbatim, which must make the
same check go wrong. A truncation test that cannot reproduce the truncation proves only that the
suite is green."""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_cmms_trunc.db"
os.environ["STORAGE_DIR"] = "./test_storage_cmms_trunc"
os.environ.pop("AEC_RBAC", None)
for _f in ("./test_cmms_trunc.db",):
    if os.path.exists(_f):
        os.remove(_f)

from datetime import timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import cmms  # noqa: E402
from aec_api import modules as me  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.timeutil import utc_today  # noqa: E402

K = 6                 # schedules, and therefore closed-then-open PM work orders per cycle
today = utc_today()


def _create(c, pid, key, data):
    r = c.post(f"/projects/{pid}/modules/{key}", json={"data": data})
    assert r.status_code == 201, f"{key}: {r.text[:200]}"
    return r.json()


def _act(c, pid, rid, action):
    r = c.post(f"/projects/{pid}/modules/work_order/{rid}/transition", json={"action": action})
    assert r.status_code == 200, f"{action}: {r.text[:200]}"
    return r.json()


def _prefix_guard(db, pid, bound):
    """`generate_pm`'s guard exactly as it shipped before CMMS-TRUNC: one bounded read of the whole
    work-order register, keeping the open PM-linked ones. Reinstated to prove the checks below can
    still see the defect — with `bound` standing in for the shipped 10000."""
    out = set()
    for wo in me.list_records(db, "work_order", pid, limit=bound):
        if wo.get("workflow_state") not in cmms._DONE and cmms._d(wo).get("pm_schedule"):
            out.add(cmms._d(wo)["pm_schedule"])
    return out


with TestClient(app) as c:
    pid = c.post("/projects", json={"name": "Ops"}).json()["id"]

    # --- a register whose CLOSED history is longer than the read bound -------------------------
    scheds = [_create(c, pid, "pm_schedule",
                      {"subject": f"AHU-{i} filter change", "frequency_days": 30,
                       "next_due": (today - timedelta(days=1)).isoformat()})
              for i in range(K)]

    g = c.post(f"/projects/{pid}/cmms/generate-pm").json()
    assert g["generated"] == K, g

    # close every one of them, so the oldest rows in the table are all DONE
    for wo in c.get(f"/projects/{pid}/modules/work_order?limit=100").json():
        _act(c, pid, wo["id"], "assign")
        _act(c, pid, wo["id"], "start")
        c.patch(f"/projects/{pid}/modules/work_order/{wo['id']}",
                json={"completed_date": today.isoformat()})
        assert _act(c, pid, wo["id"], "complete")["workflow_state"] == "completed"

    # make them due again and generate the cycle whose work orders are the NEWEST rows
    for s in scheds:
        c.patch(f"/projects/{pid}/modules/pm_schedule/{s['id']}",
                json={"next_due": (today - timedelta(days=1)).isoformat()})
    g = c.post(f"/projects/{pid}/cmms/generate-pm").json()
    assert g["generated"] == K, g
    for s in scheds:          # due again on paper; only the open work order should hold them back
        c.patch(f"/projects/{pid}/modules/pm_schedule/{s['id']}",
                json={"next_due": (today - timedelta(days=1)).isoformat()})

    # --- ① each population is read WHOLE: its SIZE must not depend on the page size ------------
    # Asserting the outcome alone is not enough, and finding that out cost a mutation. `generate_pm`
    # reads the schedules AND the guard through the same `_every`, so a regression that re-truncates
    # it cuts both to the SAME prefix: every schedule still considered is one the guard still knows
    # about, `generated` stays 0, and an outcome-only check reports the tree clean. The shipped defect
    # was ASYMMETRIC — schedules capped at 1,000, work orders at 10,000 — which is exactly why it was
    # lethal; but a check that can only see the asymmetric form is a check that can only see the bug
    # somebody already found. So each population is asserted directly, and the outcome after it.
    with SessionLocal() as db:
        for page in (1, 2, 3, K, 500):
            cmms._PAGE = page
            assert len(cmms._open_pm_schedules(db, pid)) == K, (
                f"_PAGE={page}: the guard must see every open PM work order, not a page of them")
            assert len(list(cmms._every(db, "pm_schedule", pid, state="active"))) == K, (
                f"_PAGE={page}: the schedule read must see every active schedule, not a page")
    for page in (2, 3, K, 500):
        cmms._PAGE = page
        g = c.post(f"/projects/{pid}/cmms/generate-pm").json()
        assert g["generated"] == 0, f"_PAGE={page}: open PM work orders missed -> {g}"
    cmms._PAGE = 2

    # --- ① MUTATION: the pre-fix bounded read must bring the duplicates back -------------------
    _real = cmms._open_pm_schedules
    cmms._open_pm_schedules = lambda db, p: _prefix_guard(db, p, K)   # sees only the K oldest = closed
    try:
        g = c.post(f"/projects/{pid}/cmms/generate-pm").json()
        assert g["generated"] == K, (
            "MUTATION DID NOT APPLY: the pre-fix guard read the oldest K rows, which are all closed, "
            f"so it should have duplicated every schedule -> {g}")
    finally:
        cmms._open_pm_schedules = _real
    # and the duplicates it made are real records, not a counter
    dupes = c.get(f"/projects/{pid}/modules/work_order?limit=500").json()
    assert len(dupes) == 3 * K, f"expected {3*K} work orders after the mutation, got {len(dupes)}"

    # --- ② the KPI totals are SQL counts, not the length of a page -----------------------------
    exact = me.count_records  # the authority the engine now uses
    k = c.get(f"/projects/{pid}/cmms/kpis").json()
    assert k["total"] == 3 * K, f"total must count the register, not a page: {k['total']} != {3*K}"
    assert k["completed"] == K and k["open"] == 2 * K, k
    # the page a bounded read would have returned is SHORTER, so the assertion above is not passing
    # by accident — this is the number the shipped engine would have printed as the total
    with SessionLocal() as db:
        page = len(me.list_records(db, "work_order", pid, limit=K))
        assert page == K < k["total"], f"page {page} vs total {k['total']}"
        assert exact(db, "work_order", pid) == k["total"]

    # --- ③ the scanned metrics declare their coverage, and say when they were cut --------------
    cmms._SCAN = 2000
    k = c.get(f"/projects/{pid}/cmms/kpis").json()
    assert k["scan_truncated"] is False, k
    assert k["pm_scanned"] == K, f"pm_scanned should be the K closed preventive WOs: {k}"
    cmms._SCAN = 2
    k = c.get(f"/projects/{pid}/cmms/kpis").json()
    assert k["scan_truncated"] is True, f"a scan that hit its bound must SAY so: {k}"
    assert k["pm_compliance_pct"] is not None, k   # still answered, now with its coverage attached
    cmms._SCAN = 2000

    # --- ④ overdue: an unset due date is not an overdue one ------------------------------------
    before = c.get(f"/projects/{pid}/cmms/kpis").json()["overdue"]
    _create(c, pid, "work_order", {"subject": "No due date", "wo_type": "Corrective",
                                   "priority": "Low"})
    assert c.get(f"/projects/{pid}/cmms/kpis").json()["overdue"] == before, (
        "a work order with no due_date compares <= every date as an empty string; without the "
        "`nonempty` guard it reports as overdue")
    _create(c, pid, "work_order", {"subject": "Past due", "wo_type": "Corrective",
                                   "priority": "Low",
                                   "due_date": (today - timedelta(days=2)).isoformat()})
    assert c.get(f"/projects/{pid}/cmms/kpis").json()["overdue"] == before + 1, "a past due date IS overdue"
    # and one due TODAY is not yet overdue, which is where an off-by-one in the threshold would show
    _create(c, pid, "work_order", {"subject": "Due today", "wo_type": "Corrective",
                                   "priority": "Low", "due_date": today.isoformat()})
    assert c.get(f"/projects/{pid}/cmms/kpis").json()["overdue"] == before + 1, "due today is not overdue"

    # --- ⑤ the option buckets are DERIVED, and an unloaded registry is refused, not answered -----
    assert cmms._options("priority") == ["Low", "Medium", "High", "Critical"], cmms._options("priority")
    assert cmms._options("wo_type") == ["Corrective", "Preventive", "Emergency", "Inspection"]
    assert cmms._options("asset") == [], "a reference field declares no options — [] is a real answer there"
    _reg = me.REGISTRY.pop("work_order")
    try:
        try:
            cmms._options("priority")
        except RuntimeError:
            pass
        else:
            raise AssertionError("an unloaded registry must be REFUSED: answering [] drops every "
                                 "priority and type bucket, which reads on the screen as a zero")
    finally:
        me.REGISTRY["work_order"] = _reg
    # and the buckets really are populated from it, so ⑤ is not asserting an unused helper
    k = c.get(f"/projects/{pid}/cmms/kpis").json()
    assert set(k["by_type"]) <= set(cmms._options("wo_type")), k["by_type"]
    assert k["by_type"].get("Preventive"), f"the derived Preventive bucket is empty: {k['by_type']}"
    assert k["open_by_priority"].get("Low"), f"the derived Low bucket is empty: {k['open_by_priority']}"

print("PASS cmms-trunc: the PM guard reads every open PM work order whatever the page size, the "
      "pre-fix bounded read still reproduces the duplicate-per-schedule defect, the KPI totals are "
      "SQL counts rather than a page, the scanned metrics carry and cut-report their coverage, and "
      "an unset due date is not overdue, and the priority/type buckets are derived from the module "
      "definition with an unloaded registry refused rather than answered as an empty list")

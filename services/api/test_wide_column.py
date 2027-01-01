"""WIDE-COLUMN: no column may stand in a doorway, in a building whose floors hold different numbers
of apartments.

Columns run the full height, so one line has to suit every floor. Where two floors hold different
numbers of apartments their demising walls sit on different pitches, and past about 0.95 m of column
the forbidden bands around the two floors' doors interlock and leave no line at all — at which point
`plan_frame` used to fall back to an even grid that had never looked at a door.

The repair is that a line may ask a door to slide along its own wall, as a last resort, and then
`clear_doors` actually slides it. This gate holds three things that each alone would pass while the
other two failed:

  1. with sliding taken away, the shipped defect comes back
  2. with it, no column stands in a door, and no door leaves its apartment
  3. a building that already had a clear line keeps it, and moves no doors at all

Run: cd services/api && PYTHONPATH="src:../data/src" ./.venv/bin/python test_wide_column.py
"""
import sys

sys.path.insert(0, "src")
sys.path.insert(0, "../data/src")

from aec_api.structure import column_schedule, recommend  # noqa: E402
from aec_data import frame_layout as fl  # noqa: E402
from aec_data.floor_layout import DOOR_W, PARTITION, plan_floors  # noqa: E402
from aec_data.massing import compute_massing  # noqa: E402

BAY = 7.5
# The seven shapes measured to put a column in a doorway, and controls that never did. The roadmap
# entry said "columns 1 m and wider" and "from about 25 floors up"; the 22-floor, 0.95 m case is here
# because both bounds were wrong, and a reader trusting them would not have looked at it.
BAD = [(36.0, 30.0, 28, 45.0), (36.0, 30.0, 32, 45.0), (42.0, 24.0, 22, 35.0), (42.0, 24.0, 25, 35.0),
       (42.0, 24.0, 28, 35.0), (42.0, 24.0, 32, 35.0), (42.0, 30.0, 32, 45.0)]
OK = [(18.0, 16.0, 12, 28.0), (22.0, 19.8, 18, 35.0), (26.0, 24.0, 22, 45.0), (30.0, 19.8, 25, 60.0),
      (30.0, 30.0, 28, 60.0), (36.0, 24.0, 18, 28.0), (42.0, 36.0, 36, 60.0), (26.0, 30.0, 32, 35.0)]


def build(fw: float, fd: float, floors: int, unit: float):
    m = compute_massing({"lot_width": fw + 4, "lot_depth": fd, "far": 30.0, "coverage_max": 0.99,
                         "side_setback": 2.0, "front_setback": 0.0, "rear_setback": 0.0,
                         "height_limit": floors * 3.2 + 0.05, "floor_to_floor": 3.2, "avg_unit_m2": unit})
    col = recommend(floors * 3.2, floors, BAY, "concrete")["base_column_mm"] / 1000.0
    side = max(s["side_mm"] / 1000.0 for s in column_schedule(floors, col * 1000, BAY))
    return m, side


def frame(case):
    m, side = build(*case)
    plans = plan_floors(m, core=True)
    assert plans and plans[0] and plans[0]["units"], case
    was = [[d["x"] for d in p["doors"]] for p in plans]
    f = fl.plan_frame(m["plate_w"], m["plate_d"], plans, bay=BAY, side=side)
    return m, side, plans, f, was


def hits(f, plans, side):
    out = {"door": 0, "corridor": 0, "shaft": 0}
    for p in plans:
        c = fl.misplaced(f, p, side)
        for k in out:
            out[k] += c[k]
    return out


# --- 1. the defect, and the fact that NEITHER half of the repair works on its own -----------------
# The repair is two things: a line may be chosen on the promise that a door can slide, and the door is
# then actually slid. Each alone leaves some of the seven broken, in opposite directions, so a gate
# that removed only one of them would report most of the tree clean.
real_init, real_clear = fl._Fit.__init__, fl.clear_doors


def no_slide(self, plans, side, row, blocks, sides, slide=False):
    real_init(self, plans, side, row, blocks, sides, slide=False)


def no_move(plans, columns, side):
    return 0


def sweep(cases):
    out = {}
    for case in cases:
        m, side, plans, f, _ = frame(case)
        out[case] = hits(f, plans, side)["door"]
    return out


states = {}
for name, init, clear in (("as shipped (neither half)", no_slide, no_move),
                          ("sliding lines only", real_init, no_move),
                          ("moving doors only", no_slide, real_clear),
                          ("both — the repair", real_init, real_clear)):
    fl._Fit.__init__, fl.clear_doors = init, clear
    states[name] = sweep(BAD)
fl._Fit.__init__, fl.clear_doors = real_init, real_clear

shipped = states["as shipped (neither half)"]
assert all(shipped.values()), f"every one of the seven must break with the repair removed: {shipped}"
for half in ("sliding lines only", "moving doors only"):
    broke = {c: n for c, n in states[half].items() if n}
    assert broke, f"{half} must still leave some of the seven broken, or the other half is doing nothing"
assert not any(states["both — the repair"].values()), states["both — the repair"]
# and they fail on DIFFERENT buildings, which is the argument for needing both
only_a = {c for c, n in states["sliding lines only"].items() if n}
only_b = {c for c, n in states["moving doors only"].items() if n}
assert only_a != only_b, (only_a, only_b)
print("  columns left standing in a doorway across the seven shapes:")
for name, res in states.items():
    print(f"    {name:28s} {sum(res.values()):4d}  (broken on {sum(1 for n in res.values() if n)} of 7)")

# the controls were never broken, even as shipped, so they are a real control
fl._Fit.__init__, fl.clear_doors = no_slide, no_move
still_ok = sweep(OK)
fl._Fit.__init__, fl.clear_doors = real_init, real_clear
assert not any(still_ok.values()), f"the controls must be clean even before the fix: {still_ok}"

# --- 2. with the repair: nothing stands in a door, and no door leaves its apartment ---------------
moved_bad = 0
for case in BAD + OK:
    m, side, plans, f, was = frame(case)
    bad = hits(f, plans, side)
    assert bad == {"door": 0, "corridor": 0, "shaft": 0}, (case, bad)
    if case in BAD:
        moved_bad += f["doors_moved"]
    for p, before in zip(plans, was, strict=True):
        for d, b in zip(p["doors"], before, strict=True):
            u = next((u for u in p["units"] if (u["cy"] > 0) == (d["y"] > 0)
                      and u["cx"] - u["w"] / 2 - 1e-3 <= d["x"] <= u["cx"] + u["w"] / 2 + 1e-3), None)
            if u is None:                      # the second stair's door, which is fixed to its stair
                assert d["x"] == b, (case, "a stair door moved", d["x"], b)
                continue
            assert d["x"] - DOOR_W / 2 >= u["cx"] - u["w"] / 2 + PARTITION / 2 - 1e-6, (case, d["x"])
            assert d["x"] + DOOR_W / 2 <= u["cx"] + u["w"] / 2 - PARTITION / 2 + 1e-6, (case, d["x"])
assert moved_bad, "the seven must have needed doors moved"
print(f"  after the fix: 0 columns in a doorway over {len(BAD) + len(OK)} buildings; "
      f"{moved_bad} doors slid, all still inside their apartments")

# --- 3. a building that already had a clear line keeps it, untouched ------------------------------
for case in OK:
    m, side, plans, f, was = frame(case)
    assert f["doors_moved"] == 0, (case, "a sound building must not move a door", f["doors_moved"])
    assert [[d["x"] for d in p["doors"]] for p in plans] == was, case
print(f"  {len(OK)} buildings that already cleared: 0 doors moved, every door where floor_layout put it")

# --- 4. the two numbers the repair rests on, each proved load-bearing ------------------------------
# (a) MOVED_DOOR: sliding is a last resort, but the price still decides WHICH sliding line is taken.
real_cost = fl.MOVED_DOOR
counts = {}
for cost in (0.0, real_cost):
    fl.MOVED_DOOR = cost
    counts[cost] = sum(frame(case)[3]["doors_moved"] for case in BAD)
fl.MOVED_DOOR = real_cost
assert counts[0.0] > 2 * counts[real_cost], \
    f"a free door move must shift far more doors than a priced one: {counts}"

# (b) the reach of clear_doors: it may only consider columns that can actually touch a door. Asking by
# the SIDE of the corridor instead — which the first draft did — drags in the rows deep inside the
# apartments, which are metres from any door.
def by_side(plans, columns, side):
    ban = DOOR_W / 2 + side / 2 + fl.DOOR_CLEAR
    moved = 0
    for plan in plans:
        if not plan or not plan.get("units"):
            continue
        for d in plan["doors"]:
            near = sorted({x for x, y in columns if (y > 0) == (d["y"] > 0) and abs(x - d["x"]) < ban})
            if not near or (rng := fl._slide(plan, d)) is None:
                continue
            lo, hi = rng
            spots = [lo, hi, *(c for x in near for c in (x - ban, x + ban) if lo <= c <= hi)]
            best = min((t for t in sorted(spots) if all(abs(x - t) >= ban - 1e-9 for x in near)),
                       key=lambda t: abs(t - d["x"]), default=None)
            if best is not None and abs(best - d["x"]) > 1e-9:
                d["x"], moved = round(best, 3), moved + 1
    return moved


fl.clear_doors = by_side
wide = sum(frame(case)[3]["doors_moved"] for case in BAD + OK)
fl.clear_doors = real_clear
tight = sum(frame(case)[3]["doors_moved"] for case in BAD + OK)
assert wide > tight, f"asking by side of corridor must move doors that no column could reach: {wide} vs {tight}"
print(f"  both numbers load-bearing: a free move slides {counts[0.0]} doors against {counts[real_cost]}; "
      f"asking by corridor side slides {wide} against {tight}")

# --- 5. the start page plans the frame too, so its plan shows the door the model builds ------------
from aec_api import quickstart  # noqa: E402

lot = {"lot_width": 46.0, "lot_depth": 24.0, "far": 30.0, "coverage_max": 0.99, "side_setback": 2.0,
       "front_setback": 0.0, "rear_setback": 0.0, "height_limit": 32 * 3.2 + 0.05, "land_cost": 5e6,
       "hard_cost_psf": 400.0, "exit_cap": 0.05}
# `_candidate`'s third argument is `quickstart.Rents` -- (rent psf a month, monthly rents given for
# particular sizes) -- not a bare psf. It was a bare float when this gate was written; passing one now
# raises inside `_candidate` rather than returning None, so this is a hard break, not a silent skip.
cand = quickstart._candidate({**lot, "units": True, "core": True, "frame": True, "envelope": True,
                              "unit_layout": "corridor"}, 35.0, (5.0, {}))
assert cand, "the tall small-unit option must plan"
from aec_api.routers.generate import _structure_and_units  # noqa: E402

side = max(s["side_mm"] for s in
           _structure_and_units(cand["metrics"], cand["body"])["column_schedule"]) / 1000
again = fl.plan_frame(cand["metrics"]["plate_w"], cand["metrics"]["plate_d"], cand["plans"],
                      bay=cand["body"].bay_m, side=side)
assert hits(again, cand["plans"], side)["door"] == 0, \
    "the plans the option card is drawn from must already clear the frame"
print("  the start page's own plans clear the frame, so its plan and the model agree")

# --- 6. moving a door costs no apartment its rooms -------------------------------------------------
# `room_layout.unit_rooms` lays each apartment out from its OWN entry door (`plan["doors"]` ... `- left`),
# and `_with_rooms` plans the frame before it, so the rooms are laid out around the door as slid. A door
# near the end of its apartment could have made the layout fail, which would quietly turn the apartment
# into an open shell rather than red anything — so it is counted, both ways.
from aec_data import room_layout  # noqa: E402


def roomed(case, move: bool):
    m, side = build(*case)
    plans = plan_floors(m, core=True)
    was = fl.clear_doors
    if not move:
        fl.clear_doors = no_move
    f = fl.plan_frame(m["plate_w"], m["plate_d"], plans, bay=BAY, side=side)
    fl.clear_doors = was
    cols = fl.column_boxes(f, side)
    plans = [room_layout.add_rooms(p, cols) for p in plans]
    return (sum(1 for p in plans for u in p["units"] if u.get("rooms")),
            sum(len(p["units"]) for p in plans), f["doors_moved"])

kept, apts, slid = 0, 0, 0
for case in BAD:
    unmoved, _, _ = roomed(case, False)
    after, n, mv = roomed(case, True)
    assert after >= unmoved, (case, "sliding a door must not cost an apartment its rooms", unmoved, after)
    kept, apts, slid = kept + after, apts + n, slid + mv
assert slid and kept == apts, (slid, kept, apts)
print(f"  rooms laid out around the slid doors: {kept} of {apts} apartments keep theirs, "
      f"with {slid} doors moved under them")

print("WIDE-COLUMN OK - with sliding removed the shipped defect returns on all seven shapes; with it "
      "no column stands in a doorway across fifteen buildings, every door stays inside its apartment, "
      "and the eight that already cleared move no door at all; no apartment loses its rooms to a moved door")

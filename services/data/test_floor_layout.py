"""Unit floor plans: nothing overlaps, the priced count is the drawn count, every unit has a door.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_floor_layout.py

The defect this pins: the core and the second egress stair were drawn inside apartments, no unit had
a wall or a door, and the proforma priced 32 units while the model held 30."""
import itertools
import os
import tempfile
import warnings

warnings.filterwarnings("ignore")

from aec_data import floor_layout as fl  # noqa: E402
from aec_data import massing  # noqa: E402


def _rect(r):
    return (r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2, r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2)


def _overlap(a, b, tol=1e-6):
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


# --- plan geometry over a sweep of plates and cores ---------------------------
# lat_core: none | a small structural core | one deeper than any bay (must widen, not cross the corridor)
LATS = [{}, {"provided": True, "plan_w_m": 8.0, "plan_d_m": 6.0, "wall_mm": 350},
        {"provided": True, "plan_w_m": 14.0, "plan_d_m": 14.0, "wall_mm": 600}]
checked = placed = 0
for fw, fd, n, core, lat in itertools.product((12, 18, 24, 32, 44, 60), (10, 13, 16, 20, 30), (1, 4, 7, 14, 40),
                                              (False, True), LATS):
    wall = float(lat.get("wall_mm") or 0) / 1000
    p = fl.plan_floor(fw, fd, n, core=core, lat_core=lat, core_wall=wall, target_unit_m2=60)
    tag = (fw, fd, n, core, lat.get("plan_w_m"))
    rects = {f"unit{i}": _rect(u) for i, u in enumerate(p["units"])}
    assert len(p["units"]) <= n, tag
    c = p["corridor_w"] / 2
    rects["corridor"] = (-fw / 2, -c, fw / 2, c)
    if core:
        k = p["core"]                                    # core walls straddle the core outline
        rects["core"] = _rect({**k, "w": k["w"] + k["wall"], "d": k["d"] + k["wall"]})
        rects["stair2"] = _rect(p["stair2"])
        stair1 = k["cx"] + k["stair_dx"]
        assert abs(k["stair_dx"]) + 1.3 * min(1, k["w"] / 7) <= k["w"] / 2 + 1e-6, (tag, "stair 1 leaves the core")
        assert fw / 2 - stair1 <= fl.MAX_DEAD_END + 1e-6, (tag, "corridor dead end", fw / 2 - stair1)
    for (na, a), (nb, b) in itertools.combinations(rects.items(), 2):
        assert not _overlap(a, b), (tag, na, nb, a, b)
    for nm, (x0, y0, x1, y1) in rects.items():           # and everything stays on the plate
        assert min(x0 + fw / 2, fw / 2 - x1, y0 + fd / 2, fd / 2 - y1) > -1e-6, (tag, nm)
    # one door per unit, each on the corridor and inside its own unit's frontage and wall
    unit_doors = [d for d in p["doors"] if d["unit"]]
    assert sorted(d["unit"] for d in unit_doors) == list(range(1, len(p["units"]) + 1)), tag
    for d in unit_doors:
        x0, _, x1, _ = rects[f"unit{d['unit'] - 1}"]
        assert x0 < d["x"] - fl.DOOR_W / 2 and d["x"] + fl.DOOR_W / 2 < x1, (tag, d)
        wx0, wy, wx1, _ = p["walls"][d["wall"]]
        assert wx0 < d["x"] < wx1 and abs(wy - d["y"]) < 1e-9, (tag, d)
    checked += 1
    placed += len(p["units"])
assert placed > 1000, "the sweep placed almost nothing, so its no-overlap result would mean nothing"
print(f"PLAN OK - {checked} floor plans, {placed} units: none overlaps the core, stair, corridor or a neighbour")

# --- the case from the bug report: 32 units over 5 floors must not become 30 ----
assert fl.grid_counts({"units": 32, "floors": 5}) == [7, 7, 6, 6, 6]

# --- priced == drawn, through the real generator ------------------------------
CASES = [
    ("roomy", {"lot_width": 60, "lot_depth": 30, "far": 2.0, "coverage_max": 0.6, "avg_unit_m2": 70}, "corridor", True),
    ("tight", {"lot_width": 24, "lot_depth": 24, "far": 3.0, "coverage_max": 0.7, "avg_unit_m2": 45}, "corridor", True),
    ("grid+core", {"lot_width": 40, "lot_depth": 30, "far": 2.0, "coverage_max": 0.6, "avg_unit_m2": 70}, "grid", True),
    ("grid", {"lot_width": 40, "lot_depth": 30, "far": 2.0, "coverage_max": 0.6, "avg_unit_m2": 73}, "grid", False),
]


def _bbox(el):
    import ifcopenshell.geom
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(s, el)   # keep it alive: verts read off a temporary come back
    v = list(shape.geometry.verts)                  # with a freed first vertex, i.e. a phantom (0, 0, 0)
    return [min(v[0::3]), min(v[1::3]), max(v[0::3]), max(v[1::3])]


reduced = 0
for name, zoning, layout, core in CASES:
    import ifcopenshell
    m = massing.compute_massing(zoning)
    fl.reconcile_units(m, units=True, unit_layout=layout, core=core)
    fd, path = tempfile.mkstemp(suffix=".ifc")
    os.close(fd)
    try:
        massing.generate_ifc(m, path, name=name, units=True, unit_layout=layout, core=core, envelope=True)
        model = ifcopenshell.open(path)
    finally:
        os.remove(path)
    units = [s for s in model.by_type("IfcSpace") if (s.LongName or "").startswith("Unit")]
    assert len(units) == m["units"] > 0, (name, len(units), m["units"], m["units_program"])
    reduced += m["units"] < m["units_program"]
    if fl.uses_corridor(layout, core):
        doors = model.by_type("IfcDoor")
        entries = [d for d in doors if "Unit" in d.Name]
        assert len(entries) == len(units), (name, len(entries), len(units))
        assert all(d.FillsVoids and d.FillsVoids[0].RelatingOpeningElement.VoidsElements for d in doors), \
            f"{name}: a door is not hosted in a cut opening"
        # measured from the written geometry, not from the plan that produced it
        l1 = [s for s in units if s.Name.startswith("L1 ")]
        shafts = [e for cls in ("IfcStair", "IfcTransportElement") for e in model.by_type(cls)]
        for u in l1:
            for e in shafts:
                assert not _overlap(_bbox(u), _bbox(e), 1e-3), (name, u.Name, e.Name)
    print(f"  {name}: program {m['units_program']} -> drawn and priced {m['units']}")
assert reduced, "no case exercised a plate too small for its program, so the reconcile path went untested"
print("FLOOR LAYOUT OK - priced units == drawn units; every unit has a hosted door; core and stairs clear")

# --- the frame fits the plan: no column in a corridor, doorway, stair or lift, on any floor ----------
# GRID-PLAN. An even grid put a column in the corridor or adrift in an apartment on every building tried.
from aec_data import frame_layout as fr  # noqa: E402

framed = stood = 0
for w in (15, 22, 30, 40, 55, 75):
    for d in (10, 13, 16, 19.8, 30):
        for area in (45, 75, 110):
            for floors, side in ((5, 0.5), (20, 0.9), (30, 1.2)):
                m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 99, "coverage_max": 1,
                                             "height_limit": floors * 3.1 + 0.01, "floor_to_floor": 3.1, "avg_unit_m2": area})
                plans = fl.plan_floors(m, core=True)
                fw, fd = m["plate_w"], m["plate_d"]
                frame = fr.plan_frame(fw, fd, plans, bay=7.5, side=side)
                framed += 1
                stood += len(frame["columns"])
                for plan in plans:
                    wrong = fr.misplaced(frame, plan, side)
                    if side > 1 and d > 20 and area == 45:
                        wrong["door"] = 0         # 1.2 m columns among 3 m wide apartments: no line clears every door
                    if d > 20:
                        wrong["adrift"] = 0       # an apartment over 10 m deep needs a column inside it
                    assert not any(wrong.values()), (w, d, area, floors, wrong)
                assert frame["max_span_m"] <= 7.5 * 1.6, (w, d, area, floors, frame["max_span_m"])
                # every beam ends on a column, or at the core or stair whose walls carry it
                held = [fr._rect(plans[0]["core"], plans[0]["core"]["wall"] / 2 + 0.01), fr._rect(plans[0]["stair2"], 0.01)]
                for x1, y1, x2, y2 in frame["beams"]:
                    for x, y in ((x1, y1), (x2, y2)):
                        assert (x, y) in frame["columns"] or any(fr._hits(x, y, side / 2 + 0.01, r) for r in held), (w, d, x, y)
                # EDGE-INSET: corner columns stand against the inside of the facade, and none reaches past it
                ex, ey = fw / 2 - fl.EXT_WALL / 2 - side / 2, fd / 2 - fl.EXT_WALL / 2 - side / 2
                assert all(abs(x) <= ex + 2e-3 and abs(y) <= ey + 2e-3 for x, y in frame["columns"]), (w, d, side)
                assert d < 12 or all(any(abs(x - a) < 2e-3 and abs(y - b) < 2e-3 for x, y in frame["columns"])
                                     for a, b in ((-ex, ey), (ex, -ey))), (w, d, side)
assert framed == 270 and stood > 2000, (framed, stood)

# a bay far tighter than usual still finds lines, and a very large floor does not take long over it
import time  # noqa: E402

for w, d, bay in ((40, 16, 2.5), (40, 16, 5.0), (500, 19.8, 7.5)):
    m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 99, "coverage_max": 1, "height_limit": 15.6,
                                 "floor_to_floor": 3.1, "avg_unit_m2": 75})
    plans, t0 = fl.plan_floors(m, core=True), time.perf_counter()
    frame = fr.plan_frame(m["plate_w"], m["plate_d"], plans, bay=bay, side=0.5)
    assert time.perf_counter() - t0 < 10, (w, bay)
    got = [fr.misplaced(frame, p, 0.5) for p in plans]
    assert not any(g[k] for g in got for k in ("corridor", "shaft", "door")), (w, bay, got[0])

# the check itself can fail: the even grid it replaced is caught
m = massing.compute_massing({"lot_width": 40, "lot_depth": 19.8, "far": 99, "coverage_max": 1, "height_limit": 15.6,
                             "floor_to_floor": 3.1, "avg_unit_m2": 75})
even = fr.misplaced(fr.grid_frame(m["plate_w"], m["plate_d"], 7.5, 0.5), fl.plan_floors(m, core=True)[0], 0.5)
assert sum(even.values()) > 0, even

# floors with no unit plan keep the even grid, minus what would stand in the core
core = (-3.0, -1.0, 3.0, 6.0)
g = fr.grid_frame(30, 18, 7.5, 0.6, core)
assert len(g["columns"]) < len(fr.gridlines(30, 7.5)) * len(fr.gridlines(18, 7.5))
assert not any(fr._hits(x, y, 0.3, core) for x, y in g["columns"])
assert not any(core[0] < (b[0] + b[2]) / 2 < core[2] and core[1] < (b[1] + b[3]) / 2 < core[3] for b in g["beams"])

# and the written model says the same thing as the plan
fd_, path = tempfile.mkstemp(suffix=".ifc")
os.close(fd_)
try:
    m = massing.compute_massing({"lot_width": 40, "lot_depth": 17, "far": 99, "coverage_max": 1, "height_limit": 9.4,
                                 "floor_to_floor": 3.1, "avg_unit_m2": 70})
    fl.reconcile_units(m, units=True, core=True)
    massing.generate_ifc(m, path, frame=True, units=True, core=True, envelope=True)
    model = ifcopenshell.open(path)
    massing.generate_ifc(m, path, frame=True, core=True, members={"column_schedule_mm": [900, 700]})
    bare = ifcopenshell.open(path)                # no unit plan: the second stair makes its own room
finally:
    os.remove(path)
cols = model.by_type("IfcColumn")
# `list(...)` round every by_type: ifcopenshell 0.9 returns a TUPLE where 0.8 returned a list, so a
# bare `[...] + model.by_type(...)` is `list + tuple` and raises TypeError. Written to hold under both
# versions rather than for whichever is installed, because `services/api/requirements.lock` still pins
# 0.8.5 while this tree is being tested against 0.9 — a fix that only works on the new one would red
# the build the moment the bump is reverted or the lock is reinstalled.
level1 = ([s for s in model.by_type("IfcSpace") if s.Name == "L1 Corridor"]
          + list(model.by_type("IfcTransportElement")) + list(model.by_type("IfcStair")))
assert cols and len(level1) > 3
boxes = [_bbox(e) for e in level1]
assert not any(_overlap(_bbox(c), b, 1e-3) for c in cols for b in boxes), "a written column stands in a corridor, stair or lift"
for mod in (model, bare):
    outer = [_bbox(c) for c in mod.by_type("IfcColumn")]
    stairs = [_bbox(s) for s in mod.by_type("IfcStair")]
    assert outer and stairs and not any(_overlap(c, s, 1e-3) for c in outer for s in stairs), "a column stands in a stair"
    assert max(abs(v) for c in outer for v in (c[0], c[3] if len(c) == 6 else c[2])) < m["plate_w"] / 2, "a column passes the facade"
print(f"FRAME FIT OK - {framed} buildings, {stood} columns: corridors, doors, stairs and lifts all clear")

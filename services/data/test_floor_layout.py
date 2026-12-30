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
edge_end = shifted_end = 0          # EDGE-INSET: ends on the envelope vs shifted in to clear a door
for w in (15, 22, 30, 40, 55, 75):
    for d in (10, 13, 16, 19.8, 30):
        for area in (45, 75, 110):
            for floors, side in ((5, 0.5), (20, 0.9)):
                m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 99, "coverage_max": 1,
                                             "height_limit": floors * 3.1 + 0.01, "floor_to_floor": 3.1, "avg_unit_m2": area})
                plans = fl.plan_floors(m, core=True)
                fw, fd = m["plate_w"], m["plate_d"]
                frame = fr.plan_frame(fw, fd, plans, bay=7.5, side=side)
                framed += 1
                stood += len(frame["columns"])
                for plan in plans:
                    wrong = fr.misplaced(frame, plan, side)
                    if d > 20:
                        wrong["adrift"] = 0       # an apartment over 10 m deep needs a column inside it
                    assert not any(wrong.values()), (w, d, area, floors, wrong)
                assert frame["max_span_m"] <= 7.5 * 1.6, (w, d, area, floors, frame["max_span_m"])
                # every beam ends on a column, or at the core or stair whose walls carry it
                held = [fr._rect(plans[0]["core"], plans[0]["core"]["wall"] / 2 + 0.01), fr._rect(plans[0]["stair2"], 0.01)]
                for x1, y1, x2, y2 in frame["beams"]:
                    for x, y in ((x1, y1), (x2, y2)):
                        assert (x, y) in frame["columns"] or any(fr._hits(x, y, side / 2 + 0.01, r) for r in held), (w, d, x, y)
                # EDGE-INSET. Every column's outer FACE is inside the plate. A plate edge is the
                # buildable envelope AFTER setbacks, so on a lot with no side setback it IS the lot
                # line — and a column centred on the facade line reached half its width past it.
                # Measured before the fix on four ordinary plates: 74 of 111 columns over the line,
                # every one by exactly side/2. This is the whole-frame property; the corner check
                # below is the narrower claim that the perimeter line is still THERE after moving in,
                # which is what stops "inset" being satisfied by deleting it.
                for cx, cy in frame["columns"]:
                    assert abs(cx) <= fw / 2 - side / 2 + 1e-6 and abs(cy) <= fd / 2 - side / 2 + 1e-6, \
                        ("overhangs", w, d, area, floors, side, cx, cy)
                # ...and the frame still REACHES all four ends of that envelope. An end line stands
                # ON the envelope edge where nothing refuses it, and inboard of it where the first
                # apartment door does — shifted, never dropped, because a tie at a doorway would
                # claim the corridor wall carries the line where the wall has its opening.
                ex, ey = fw / 2 - side / 2, fd / 2 - side / 2
                cxs = [c[0] for c in frame["columns"]]
                cys = [c[1] for c in frame["columns"]]
                gap = max(ex - max(cxs), ex + min(cxs), ey - max(cys), ey + min(cys))
                assert gap <= 2 * side + 1e-6, ("end line too far inboard", w, d, area, floors, side, gap)
                edge_end += gap <= 1e-6
                shifted_end += gap > 1e-6
assert framed == 180 and stood > 2000, (framed, stood)
# EDGE-INSET: assert the SPLIT, not only the bound above. "Every column is inside the plate" is
# satisfiable by pulling every end line inboard, which a bound-only check would wave through — so
# pin how many ends sit exactly ON the envelope. Measured: 133 on the edge, 47 shifted to clear a
# door, worst 1.8 m = 2 x side, and every shift is a 0.9 m column: a 0.5 m one insets half as far
# and never reaches a door at all.
assert (edge_end, shifted_end) == (133, 47), (edge_end, shifted_end)

# EDGE-INSET on the PER-SIDE FALLBACK GRID, which the 180 above never reach. It is live code — 228 of
# the input combinations swept while writing this reach it — and it fires exactly when `_lines` can find
# NO door-clear set of lines, so it hands back an even grid and columns land in doors by construction:
# measured 44 here, and 64 on the same input before this change. That is not a defect to fix in the
# fallback, because there is no door-clear answer for it to find. The ENVELOPE is a different kind of
# constraint and the distinction is the point: a column in a doorway is a design compromise, a column
# over the lot line is somebody else's land. The fallback may accept the first; it may never take the
# second. Before the fix this same input put 45 of its 147 columns past the plate.
m = massing.compute_massing({"lot_width": 45, "lot_depth": 30, "far": 99, "coverage_max": 1,
                             "height_limit": 62.1, "floor_to_floor": 3.1, "avg_unit_m2": 45})
plans = fl.plan_floors(m, core=True)
for _side, _bay in ((0.7, 3.0), (0.9, 5.0)):
    _f = fr.plan_frame(m["plate_w"], m["plate_d"], plans, bay=_bay, side=_side)
    assert _f["columns"], (_side, _bay)
    assert all(abs(x) <= m["plate_w"] / 2 - _side / 2 + 1e-6 and abs(y) <= m["plate_d"] / 2 - _side / 2 + 1e-6
               for x, y in _f["columns"]), ("fallback overhangs", _side, _bay)

# A demising wall can sit between the plate edge and the column envelope, and `_lines` must not offer it
# as a candidate: the end line is now the outermost LEGAL position rather than the envelope edge, so an
# out-of-envelope candidate would be chosen and put the column back over the line. *This change is what
# made that guard load-bearing* — before it, such a candidate sorted ahead of a start node that was
# seeded regardless, and was merely unreachable.
class _FlatCost:
    walls = {-9.4, 0.0, 9.4}          # +-9.4 lie OUTSIDE an envelope of +-9.0

    def __call__(self, x: float) -> float:
        return 0.0

_ln = fr._lines(9.0, 5.0, _FlatCost(), 7.0)
assert _ln, _ln
assert all(-9.0 - 1e-9 <= x <= 9.0 + 1e-9 for x in _ln), ("line left the envelope", _ln)
assert _ln[0] == -9.0 and _ln[-1] == 9.0, _ln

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
# EDGE-INSET reaches the even grid too, which the roadmap entry did not mention: measured at 12 of 15
# columns over the plate on a 30 x 18 before the fix. The even grid has no plan and so no door to dodge,
# so here the inset is exact on every edge — there is no shifted case to allow for.
assert all(abs(x) <= 15 - 0.3 + 1e-6 and abs(y) <= 9 - 0.3 + 1e-6 for x, y in g["columns"]), g["columns"]
assert {-14.7, 14.7} <= {x for x, _ in g["columns"]} and {-8.7, 8.7} <= {y for _, y in g["columns"]}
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
finally:
    os.remove(path)
cols = model.by_type("IfcColumn")
level1 = [s for s in model.by_type("IfcSpace") if s.Name == "L1 Corridor"] + model.by_type("IfcTransportElement") + model.by_type("IfcStair")
assert cols and len(level1) > 3
boxes = [_bbox(e) for e in level1]
assert not any(_overlap(_bbox(c), b, 1e-3) for c in cols for b in boxes), "a written column stands in a corridor, stair or lift"

# EDGE-INSET, end to end through the IFC: nothing hangs outside the floor slab it sits on. Asserted
# against the written SLAB rather than against plate_w/plate_d, because the model may be written at
# real-world coordinates — comparing to the metrics would be checking plan numbers a second time
# instead of checking the model. Air terminals are in here too: the same defect reached them, found
# by following the frame's callers rather than by reading the roadmap item, which names only columns.
slabs = [_bbox(sl) for sl in model.by_type("IfcSlab")]
terminals = model.by_type("IfcFlowTerminal")
assert slabs and terminals, (len(slabs), len(terminals))
plate = [min(b[0] for b in slabs), min(b[1] for b in slabs),
         max(b[2] for b in slabs), max(b[3] for b in slabs)]
for kind, els in (("column", cols), ("air terminal", terminals)):
    for el in els:
        bb = _bbox(el)
        assert (bb[0] >= plate[0] - 1e-3 and bb[1] >= plate[1] - 1e-3
                and bb[2] <= plate[2] + 1e-3 and bb[3] <= plate[3] + 1e-3), \
            (f"a written {kind} hangs outside the slab", bb, plate)
print(f"EDGE-INSET OK - {len(cols)} columns and {len(terminals)} air terminals are inside the written slab")
print(f"FRAME FIT OK - {framed} buildings, {stood} columns: corridors, doors, stairs and lifts all clear")

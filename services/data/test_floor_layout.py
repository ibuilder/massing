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

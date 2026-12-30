"""SMALL-LOT: one-stair walk-up plans. Rooms, stair, hall and way in never overlap and fill the floor, every
apartment has a door and a window, and the written model matches the plan.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_walkup_layout.py"""
import itertools
import os
import tempfile
import warnings

warnings.filterwarnings("ignore")

import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402

from aec_data import floor_layout as fl  # noqa: E402
from aec_data import massing  # noqa: E402
from aec_data import walkup_layout as wl  # noqa: E402


def inside(poly, x, y):
    return massing._point_in_poly(x, y, poly)


def box(r):
    x, y, w, d = r["cx"], r["cy"], r["w"] / 2, r["d"] / 2
    return [(x - w, y - d), (x + w, y - d), (x + w, y + d), (x - w, y + d)]


checked = pairs = 0
for fw, fd, n, ground, target in itertools.product((5.4, 6.1, 7.6, 9.1, 10.1), (12.4, 14, 16, 19.8), (1, 2, 5), (True, False), (0, 45, 110)):
    if fw * fd > wl.MAX_PLATE_M2:
        continue
    p = wl.plan_floor(fw, fd, n, ground=ground, target_unit_m2=target)
    tag = (fw, fd, n, ground, target)
    assert 1 <= len(p["units"]) <= min(2, n), tag
    shapes = [u["poly"] for u in p["units"]] + [box(p[k]) for k in ("stair", "hall", "entry") if p[k]]
    # sample the floor: no point belongs to two rooms, and what belongs to none is only wall
    owned = total = 0
    step = 0.1
    for i in range(int(fw / step)):
        for j in range(int(fd / step)):
            x, y = -fw / 2 + (i + 0.5) * step, -fd / 2 + (j + 0.5) * step
            k = sum(inside(s, x, y) for s in shapes)
            assert k <= 1 or p["entry"] and k == 2 and abs(y - box(p["hall"])[0][1]) < 0.3, (tag, x, y, k)
            total += 1
            owned += k > 0
    assert 0.85 < owned / total < 0.97, (tag, owned / total)
    for u in p["units"]:
        assert abs(massing._polygon_area(u["poly"]) - u["area"]) < 1e-6 and u["area"] >= 20, (tag, u["area"])
        assert u["glass_w"] > 2.0 and u["from_window"] <= 11.5, (tag, u)
        assert all(abs(x) <= fw / 2 and abs(y) <= fd / 2 for x, y in u["poly"]), tag
    # each door is in its wall, with the apartment on one side of it and shared space on the other
    assert sorted(d["unit"] for d in p["doors"]) == list(range(len(p["units"]) + 1)), tag
    shared = [box(p[k]) for k in ("hall", "entry") if p[k]]
    for d in p["doors"]:
        x0, y0, x1, y1 = p["walls"][d["wall"]]
        along, across = ((d["y"], y0, y1), (0.3, 0)) if x0 == x1 else ((d["x"], x0, x1), (0, 0.3))
        assert min(along[1:]) + fl.DOOR_W / 2 <= along[0] <= max(along[1:]) - fl.DOOR_W / 2, (tag, d)
        sides = [(d["x"] + s * across[0], d["y"] + s * across[1]) for s in (1, -1)]
        room = p["units"][d["unit"] - 1]["poly"] if d["unit"] else box(p["stair"])
        assert any(inside(room, *a) and any(inside(s, *b) for s in shared) for a, b in (sides, sides[::-1])), (tag, d)
    checked += 1
    pairs += len(p["units"]) == 2
assert checked > 200 and 40 < pairs < checked, (checked, pairs)

for bad, word in (((5.0, 15, 3), "wide"), ((11.0, 15, 3), "wide"), ((6.1, 9, 3), "deep"), ((6.1, 15, 5), "floors"), ((10.0, 25, 3), "stair")):
    assert word in wl.problem(*bad), bad
assert not wl.plan_floor(12, 15, 2)["units"]

# --- the written model is the plan
for w, d, area in ((6.1, 16, 45), (7.6, 19.8, 110)):
    m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 9, "coverage_max": 1, "height_limit": 12.41,
                                 "floor_to_floor": 3.1, "avg_unit_m2": area})
    fl.reconcile_units(m, units=True, unit_layout="walkup")
    fd_, path = tempfile.mkstemp(suffix=".ifc")
    os.close(fd_)
    try:
        massing.generate_ifc(m, path, units=True, unit_layout="walkup", core=True, frame=True, envelope=True)
        model = ifcopenshell.open(path)
    finally:
        os.remove(path)
    plans = fl.plan_floors({**m, "units": m["units_program"]}, walkup=True)
    want = [u for p in plans for u in p["units"]]
    got = [s for s in model.by_type("IfcSpace") if s.LongName.startswith("Unit")]
    assert len(got) == len(want) == m["units"], (len(got), len(want), m["units"])
    assert not model.by_type("IfcColumn") and not model.by_type("IfcTransportElement") and len(model.by_type("IfcStair")) == 4
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    for space, u in zip(got, want, strict=True):
        shape = ifcopenshell.geom.create_shape(s, space)
        v = list(shape.geometry.verts)
        assert abs(max(v[1::3]) - min(v[1::3]) - u["d"]) < 1e-3 and abs(min(v[1::3]) - (u["cy"] - u["d"] / 2)) < 1e-3, space.Name
        assert len(v) // 3 == 2 * len({(round(x, 6), round(y, 6)) for x, y in u["poly"]}), (space.Name, len(v) // 3)
    doors = model.by_type("IfcDoor")
    assert len([x for x in doors if "entry" in x.Name]) == m["units"] and [x.Name for x in doors].count("Street door") == 1
    assert all(x.FillsVoids[0].RelatingOpeningElement.VoidsElements for x in doors)
    for door in doors:                                    # turned with its wall: thin across it, wide along it
        host = door.FillsVoids[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement
        spans = []
        for el in (door, host):
            shape = ifcopenshell.geom.create_shape(s, el)
            v = list(shape.geometry.verts)
            spans.append((max(v[0::3]) - min(v[0::3]), max(v[1::3]) - min(v[1::3])))
        assert (spans[0][0] > spans[0][1]) == (spans[1][0] > spans[1][1]), door.Name
    assert len(model.by_type("IfcWindow")) == 2 * 4, "front and back only"
print(f"WALK-UP OK - {checked} floors, {pairs} with two apartments; rooms never overlap, doors open onto shared space, model matches plan")

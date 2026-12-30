"""NARROW-LOT: compact elevator plans. Rooms, hall, lift, stairs and way in never overlap and fill the floor, every
apartment has a door onto shared space and a window, two stairs keep their doors 15 ft apart, and the shafts stand
over each other from floor to floor. The written model matches the plan.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_compact_layout.py"""
import collections
import itertools
import math
import os
import tempfile
import warnings

warnings.filterwarnings("ignore")

import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402

from aec_data import compact_layout as cl  # noqa: E402
from aec_data import floor_layout as fl  # noqa: E402
from aec_data import massing  # noqa: E402

inside = massing._point_in_poly


def box(r):
    x, y, w, d = r["cx"], r["cy"], r["w"] / 2, r["d"] / 2
    return [(x - w, y - d), (x + w, y - d), (x + w, y + d), (x - w, y + d)]


kinds = collections.Counter()
for fw, fd, n, ground, stairs, make in itertools.product(
        (6.0, 6.1, 7.6, 9.1, 10.1, 11.3, 12.8, 14.0, 15.24, 17.0), (15, 16.5, 18, 19.8), (1, 2, 3, 4, 5), (True, False), (1, 2),
        (cl._strip, cl._centre)):
    p = make(fw, fd, n, ground, stairs, 3.1)
    if not p:
        continue
    tag = (fw, fd, n, ground, stairs, make.__name__)
    kinds[(make.__name__, n, stairs, ground)] += 1
    solid = [(f"unit {i}", u["poly"]) for i, u in enumerate(p["units"], 1)]
    solid += [("lift", box(p["lift"])), *(("stair", box(s)) for s in p["stairs"])]
    if p["service"]:
        solid.append(("service", p["service"].get("poly") or box(p["service"])))
    halls = [box(p[k]) for k in ("hall", "entry") if p[k]]
    owned = total = 0
    step = 0.1
    for i in range(int(fw / step)):
        for j in range(int(fd / step)):
            x, y = -fw / 2 + (i + 0.5) * step, -fd / 2 + (j + 0.5) * step
            on = [nm for nm, s in solid if inside(x, y, s)]
            hall = any(inside(x, y, h) for h in halls)
            assert len(on) + hall <= 1, (tag, round(x, 2), round(y, 2), on, hall)
            total += 1
            owned += bool(on) or hall
    assert 0.80 < owned / total < 0.97, (tag, owned / total)
    for u in p["units"]:
        assert abs(massing._polygon_area(u["poly"]) - u["area"]) < 1e-6, (tag, u)
        assert all(abs(x) <= fw / 2 and abs(y) <= fd / 2 for x, y in u["poly"]), tag
        assert u["glass_w"] >= 2.4, (tag, u["glass_w"])
    # each door is in its wall with room to open, its own room on one side and shared space on the other
    assert sorted(d["unit"] for d in p["doors"] if d["unit"]) == list(range(1, len(p["units"]) + 1)), tag
    for d in p["doors"]:
        x0, y0, x1, y1 = p["walls"][d["wall"]]
        along, across = ((d["y"], y0, y1), (0.3, 0)) if x0 == x1 else ((d["x"], x0, x1), (0, 0.3))
        assert abs((d["x"] - x0) if x0 == x1 else (d["y"] - y0)) < 1e-9, (tag, d)
        assert min(along[1:]) + fl.DOOR_W / 2 - 1e-6 <= along[0] <= max(along[1:]) - fl.DOOR_W / 2 + 1e-6, (tag, d)
        if d.get("name") == "Lobby door":
            continue
        want = f"unit {d['unit']}" if d["unit"] else {"E": "lift", "L": "lift"}.get(d["name"][0], "service" if d["name"].startswith("Serv") else "stair")
        for end in (-1, 1):                                # both jambs, not only the middle of the leaf
            jamb = end * (fl.DOOR_W / 2 - 0.02)
            jx, jy = (d["x"], d["y"] + jamb) if x0 == x1 else (d["x"] + jamb, d["y"])
            a, b = [(jx + s * across[0], jy + s * across[1]) for s in (1, -1)]
            assert any(any(nm == want and inside(*q, s) for nm, s in solid) and any(inside(*r, h) for h in halls)
                       for q, r in ((a, b), (b, a))), (tag, d, end)
    # risers and facade columns stand clear of every hall, way in and door
    posts = [("riser", box(p["riser"]))] + [(f"column {k}", box({"cx": x, "cy": y, "w": cl.COLUMN, "d": cl.COLUMN})) for k, (x, y) in enumerate(p["columns"])]
    for nm, b in posts:
        for h in halls + ([box(p["lift"])] + [box(s) for s in p["stairs"]] if nm == "riser" else []):
            assert min(b[2][0], h[2][0]) - max(b[0][0], h[0][0]) < 1e-6 or min(b[2][1], h[2][1]) - max(b[0][1], h[0][1]) < 1e-6, (tag, nm)
        for d in p["doors"]:
            assert math.dist((max(b[0][0], min(d["x"], b[2][0])), max(b[0][1], min(d["y"], b[2][1]))), (d["x"], d["y"])) > fl.DOOR_W / 2, (tag, nm, d)
    exits = [d for d in p["doors"] if d.get("name", "").startswith("Stair")]
    assert len(exits) == stairs == len(p["stairs"]), tag
    if stairs == 2:
        assert math.dist(*((d["x"], d["y"]) for d in exits)) >= cl.DOORS_APART, tag
assert {(m, n, s) for m, n, s, _ in kinds} == {("_strip", n, s) for n in (1, 2) for s in (1, 2)} | {
    ("_centre", n, s) for n in (3, 4, 5) for s in (1, 2)}, kinds

# one stair only inside the code's limits, and never fewer than two beyond them
assert cl.exits(7.6, 19.8, 6) == 1 and cl.exits(7.6, 19.8, 7) == 2 and cl.exits(12.2, 19.8, 4) == 2
assert abs(cl.pair_length(3.1) - 6.983) < 1e-9
for bad, word in (((5.0, 18, 6), "wide"), ((18.0, 18, 6), "wide"), ((7.6, 18, 13), "floors"), ((7.6, 12, 6), "fit")):
    assert word in cl.problem(*bad), bad

# --- the written model is the plan, on every floor
for w, d, floors, area, per in ((7.6, 19.8, 6, 55, 2), (7.6, 19.8, 9, 50, 2), (15.0, 19.8, 5, 40, 5), (11.3, 18, 7, 40, 4)):
    m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 20, "coverage_max": 1, "height_limit": floors * 3.1 + 0.01,
                                 "floor_to_floor": 3.1, "avg_unit_m2": area})
    fl.reconcile_units(m, units=True, unit_layout="compact")
    plans = fl.plan_floors({**m, "units": m["units_program"]}, compact=True)
    tag = (w, d, floors)
    assert len(plans[1]["units"]) == per, (tag, len(plans[1]["units"]))
    for p in plans:                                        # shafts line up from floor to floor
        assert p["lift"] == plans[1]["lift"] and p["stairs"] == plans[1]["stairs"] and p["columns"] == plans[1]["columns"] and p["riser"] == plans[1]["riser"], tag
    fd_, path = tempfile.mkstemp(suffix=".ifc")
    os.close(fd_)
    try:
        massing.generate_ifc(m, path, units=True, unit_layout="compact", core=True, frame=True, envelope=True)
        model = ifcopenshell.open(path)
    finally:
        os.remove(path)
    want = [u for p in plans for u in p["units"]]
    got = [s for s in model.by_type("IfcSpace") if s.LongName.startswith("Unit")]
    assert len(got) == len(want) == m["units"], tag
    assert len(model.by_type("IfcTransportElement")) == floors, tag
    assert len(model.by_type("IfcStair")) == sum(len(p["stairs"]) for p in plans), tag
    assert len(model.by_type("IfcColumn")) == sum(len(p["columns"]) for p in plans), tag
    doors = model.by_type("IfcDoor")
    assert len([x for x in doors if "entry" in x.Name]) == m["units"] and [x.Name for x in doors].count("Street door") == 1, tag
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    for space, u in zip(got, want, strict=True):
        shape = ifcopenshell.geom.create_shape(s, space)     # keep it: its numbers go when it does
        v = list(shape.geometry.verts)
        assert abs(max(v[1::3]) - min(v[1::3]) - u["d"]) < 1e-3 and abs(max(v[0::3]) - min(v[0::3]) - u["w"]) < 1e-3, (tag, space.Name)
    # the street windows stay clear of the way in
    way = plans[0]["entry"]
    for win in model.by_type("IfcWindow"):
        shape = ifcopenshell.geom.create_shape(s, win)
        v = list(shape.geometry.verts)
        assert max(v[0::3]) - min(v[0::3]) > max(v[1::3]) - min(v[1::3]), (tag, "windows only at the street and the back")
        if min(v[1::3]) < 0 and min(v[2::3]) < 3.1:
            assert max(v[0::3]) <= way["cx"] - way["w"] / 2 + 1e-6 or min(v[0::3]) >= way["cx"] + way["w"] / 2 - 1e-6, (tag, "window in the way in")
print(f"COMPACT OK - {sum(kinds.values())} floors in {len(kinds)} kinds; rooms never overlap, doors open onto shared space, "
      "stairs 15 ft apart, model matches plan")

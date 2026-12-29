"""Fitted floor plans: nothing overlaps, every unit has a door, and the counted units are the drawn units.
Run (from services/data): PYTHONPATH=src python test_floorplan.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
from aec_data import floorplan as fp  # noqa: E402
from aec_data import massing  # noqa: E402

EPS = 0.02


def overlap(a, b):
    return min(a["u1"], b["u1"]) - max(a["u0"], b["u0"]) > EPS and min(a["v1"], b["v1"]) - max(a["v0"], b["v0"]) > EPS


# prove the detector can say yes before trusting it to say no
assert overlap({"u0": 0, "u1": 2, "v0": 0, "v1": 2}, {"u0": 1, "u1": 3, "v0": 1, "v1": 3})

schemes, count = set(), 0
for w in (6.5, 7.6, 9, 12, 15.2, 18.4, 24, 30.5, 45, 60):
    for d in (9, 12, 15, 18.4, 21, 25, 30.5):
        for lat in (None, {"plan_w_m": 10.0, "plan_d_m": 10.0, "wall_mm": 400, "provided": True}):
            p = fp.plan_floor(w, d, 70, lateral_core=lat)
            if p is None:
                continue
            count += 1
            schemes.add(p["scheme"])
            tag = (w, d, bool(lat), p["scheme"])
            named = [(u["name"], u["rect"]) for u in p["units"]]
            named += [("core", p["core"]), ("circulation", p["circulation"])]
            named += [("storage", r) for r in p["storage"]]
            if p["scheme"] != "point":
                named.append(("stair 2", p["stairs"][1]))
            for i, (na, a) in enumerate(named):
                assert abs(a["u0"]) <= p["length"] / 2 + EPS and abs(a["u1"]) <= p["length"] / 2 + EPS, (tag, na)
                assert abs(a["v0"]) <= p["depth"] / 2 + EPS and abs(a["v1"]) <= p["depth"] / 2 + EPS, (tag, na)
                for nb, b in named[i + 1:]:
                    assert not overlap(a, b), (tag, na, nb, a, b)
            core_parts = [("lift", p["lift"]), ("stair 1", p["stairs"][0])]
            if p["scheme"] == "point":
                core_parts.append(("stair 2", p["stairs"][1]))
            for i, (na, a) in enumerate(core_parts):
                c = p["core"]
                assert a["u0"] >= c["u0"] and a["u1"] <= c["u1"] and a["v0"] >= c["v0"] and a["v1"] <= c["v1"], (tag, na, a, c)
                for nb, b in core_parts[i + 1:]:
                    assert not overlap(a, b), (tag, na, nb)
            for wall in p["walls"]:                      # doors sit inside the wall that hosts them
                (u0, v0), (u1, v1) = wall["a"], wall["b"]
                size = ((u1 - u0) ** 2 + (v1 - v0) ** 2) ** 0.5
                assert size > 0.2, (tag, wall)
                for dr in wall["doors"]:
                    t = ((dr["at"][0] - u0) * (u1 - u0) + (dr["at"][1] - v0) * (v1 - v0)) / size
                    off = abs((dr["at"][0] - u0) * (v1 - v0) - (dr["at"][1] - v0) * (u1 - u0)) / size
                    assert off < 1e-6 and dr["w"] / 2 <= t <= size - dr["w"] / 2, (tag, wall["name"], dr, size)
            for u in p["units"]:                         # the entry opens onto shared circulation
                a, c = u["entry"]["at"], p["circulation"]
                assert c["u0"] - EPS <= a[0] <= c["u1"] + EPS and c["v0"] - EPS <= a[1] <= c["v1"] + EPS, (tag, u["name"])
assert schemes == {"corridor", "single-loaded", "point"} and count > 60, (schemes, count)
assert fp.plan_floor(5, 5, 70) is None

# full floors never exceed the allowed GFA (compute_massing rounds the floor count up)
for far in (1.0, 1.7, 2.0, 2.4, 3.0, 4.6):
    raw = massing.compute_massing({"lot_width": 30.48, "lot_depth": 30.48, "far": far, "coverage_max": .65,
                                   "front_setback": 3, "rear_setback": 9.1, "avg_unit_m2": 70})
    m = fp.fit_plate_to_far(raw)
    built = m["floors"] * m["plate_w"] * m["plate_d"]
    assert built <= raw["buildable_gfa_m2"] * 1.002 and built >= raw["buildable_gfa_m2"] * 0.89, (far, built, raw)

import ifcopenshell  # noqa: E402

for lot in ((30.48, 30.48), (7.62, 30.48)):              # a 100x100 lot, and the 25x100 infill lot
    m = fp.fit_plate_to_far(massing.compute_massing(
        {"lot_width": lot[0], "lot_depth": lot[1], "far": 3.0, "coverage_max": .65, "front_setback": 0,
         "rear_setback": 9.1, "side_setback": 0, "avg_unit_m2": 70}))
    m["target_unit_m2"] = 70
    m = fp.fit_program(m, fp.plan_floor(m["plate_w"], m["plate_d"], 70))
    fd, path = tempfile.mkstemp(suffix=".ifc")
    os.close(fd)
    try:
        massing.generate_ifc(m, path, frame=True, units=True, envelope=True, core=True, unit_layout="corridor")
        f = ifcopenshell.open(path)
        drawn = [s for s in f.by_type("IfcSpace") if (s.LongName or "").startswith("Unit ")]
        assert len(drawn) == m["units"], (len(drawn), m["units"])
        entries = [x for x in f.by_type("IfcDoor") if x.Name == "Unit entry door"]
        assert len(entries) == m["units"], len(entries)
        assert all(x.FillsVoids and x.FillsVoids[0].RelatingOpeningElement.VoidsElements for x in f.by_type("IfcDoor"))
        assert len(f.by_type("IfcStair")) == 2 * m["floors"]
        # doors belong to their own level, not all to the first
        per = {r.RelatingStructure.Name for x in entries for r in x.ContainedInStructure}
        assert len(per) == m["floors"], per
    finally:
        os.remove(path)
    print(f"FLOORPLAN IFC OK - lot {lot}: {m['layout']['scheme']}, {m['units']} units on {m['floors']} floors, "
          f"{len(f.by_type('IfcDoor'))} hosted doors")
print(f"FLOORPLAN OK - {count} plates, no overlaps, doors hosted, FAR respected")

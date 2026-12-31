"""Every reader that compares or places elements has to see them where they stand.

ifcopenshell returns each element's vertices in the element's OWN frame unless it is asked for world
coordinates, so two walls 20 m apart both came back at the origin: they clashed, they exported to glTF
on top of each other, and rooms were laid out around the wrong footprint. One model, walls well away
from the origin and one of them turned, checked through each of those readers.

Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_world_positions.py
"""
import os
import sys
import tempfile

import ifcopenshell
import ifcopenshell.geom as geom
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "data", "src"))

from aec_api import scan_deviation  # noqa: E402
from aec_data import clash, edit, energy_export, gltf_export, massing  # noqa: E402

tmp = tempfile.mkdtemp()


def blank():
    m = ifcopenshell.open(massing.generate_blank_ifc(os.path.join(tmp, "w.ifc"), storeys=2, ground_size=1.0))
    return m, m.by_type("IfcBuildingStorey")[0].Name


def world(m, el):
    s = geom.settings()
    s.set("use-world-coords", True)
    shape = geom.create_shape(s, el)
    v = np.array(shape.geometry.verts).reshape(-1, 3)
    return v.min(0), v.max(0)


m, st = blank()
near = edit.add_wall(m, [40, 10], [45, 10], storey=st)
far = edit.add_wall(m, [40, 30], [45, 30], storey=st)
turned = edit.add_wall(m, [60, 10], [60, 18], storey=st)

# --- clash: 20 m apart is not a collision, and a wall that really crosses still is ----------------
assert clash.detect(m, ["IfcWall"], ["IfcWall"]) == [], clash.detect(m, ["IfcWall"], ["IfcWall"])
crossing = edit.add_wall(m, [42, 8], [42, 12], storey=st)
hits = clash.detect(m, ["IfcWall"], ["IfcWall"])
assert {frozenset((h["a_guid"], h["b_guid"])) for h in hits} == {frozenset((near, crossing))}, hits
edit.delete_element(m, crossing)

# --- glTF: the exported walls span the real extent (glTF is Y-up, so plan N is -Z) ----------------
verts, _ = gltf_export._baked_by_class(m)["IfcWall"][:2]
lo, hi = verts.min(0), verts.max(0)
assert np.allclose([lo[0], hi[0]], [40, 60.1], atol=0.01) and np.allclose([lo[2], hi[2]], [-30.1, -9.9], atol=0.01), (lo, hi)

# --- energy model: each surface stands on its wall, with the wall's true area even when turned ----
diagonal = edit.add_wall(m, [70, 10], [76, 18], storey=st)
surf = {s["id"]: s for s in energy_export.build(m)["surfaces"]}
for guid, a, b in ((near, (40, 10), (45, 10)), (turned, (60, 10), (60, 18)), (diagonal, (70, 10), (76, 18))):
    pts = {(round(c[0], 2), round(c[1], 2)) for c in surf[guid]["corners"]}
    assert pts == {a, b}, (guid, pts)
    assert abs(surf[guid]["area_m2"] - 3.0 * np.hypot(b[0] - a[0], b[1] - a[1])) < 0.01, surf[guid]
    assert surf[guid]["orientation"] == "vertical" and surf[guid]["idf_type"] == "Wall", surf[guid]
storeys = sorted(m.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation)
slabs = [edit.add_slab(m, [[0, 0], [8, 0], [8, 8], [0, 8]], storey=s.Name) for s in storeys[:2]]
surf = {s["id"]: s for s in energy_export.build(m)["surfaces"]}
assert surf[slabs[0]]["boundary"] == "Ground" and surf[slabs[1]]["boundary"] != "Ground", [surf[s] for s in slabs]

mm = blank()[0]
next(u for u in mm.by_type("IfcSIUnit") if u.UnitType == "LENGTHUNIT").Prefix = "MILLI"
five = edit.add_wall(mm, [0, 0], [5, 0])
assert [round(s["area_m2"], 2) for s in energy_export.build(mm)["surfaces"] if s["id"] == five] == [15.0], "a millimetre file is still in metres here"

# --- scan comparison: the reference points are where the walls are --------------------------------
pts, truncated = scan_deviation.model_surface_points_capped(m)
assert not truncated and pts[:, 0].max() > 75 and pts[:, 1].max() > 30, (pts.min(0), pts.max(0))

# --- rooms are laid over the building, and desks go inside their own room -------------------------
m, st = blank()
for el in list(m.by_type("IfcSlab")):
    edit.delete_element(m, el.GlobalId)
for p, q in (([40, 10], [60, 10]), ([60, 10], [60, 22]), ([60, 22], [40, 22]), ([40, 22], [40, 10])):
    edit.add_wall(m, p, q, storey=st)
assert edit.add_spaces(m, rooms_per_storey=2) > 0
lows, highs = zip(*(world(m, s) for s in m.by_type("IfcSpace")), strict=True)
assert np.allclose(np.min(lows, 0)[:2], [39.9, 9.9], atol=0.02) and np.allclose(np.max(highs, 0)[:2], [60.1, 22.1], atol=0.02), (lows, highs)
assert edit.furnish_spaces(m, "desk", per_room=3) > 0
edit.program_fit(m, {"Design": 4})
for desk in m.by_type("IfcFurnishingElement"):
    dl, dh = world(m, desk)
    assert any((dl >= a - 0.01).all() and (dh[:2] <= b[:2] + 0.01).all() for a, b in zip(lows, highs, strict=True)), (dl, dh)

print("WORLD POSITIONS OK - clash, glTF, energy surfaces, scan reference, rooms and desks all use where elements stand")

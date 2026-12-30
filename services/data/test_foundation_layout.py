"""FOUNDATION: what stands under a generated building. The loads add up to the whole building, every footing stays inside
the lot and off its neighbours, no soil is pressed harder than assumed, every column and bearing wall stands on something,
and the written model is the design.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_foundation_layout.py"""
import collections
import itertools
import math
import os
import tempfile
import warnings

warnings.filterwarnings("ignore")

import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402

from aec_data import floor_layout as fl  # noqa: E402
from aec_data import foundation_layout as fn  # noqa: E402
from aec_data import frame_layout, massing  # noqa: E402

F2F, SLAB, COL = 3.1, 0.2, 0.5


def building(layout, w, d, floors, room, tsf=3.0):
    """(metrics, design, its columns) for one of the three layouts."""
    m = massing.compute_massing({"lot_width": w, "lot_depth": d, "far": 90, "coverage_max": 1, "height_limit": floors * F2F + 0.01,
                                 "floor_to_floor": F2F, "avg_unit_m2": 60})
    corridor = layout == "corridor"
    fl.reconcile_units(m, units=True, unit_layout=layout, core=corridor)
    plans = fl.plan_floors({**m, "units": m["units_program"]}, core=corridor, walkup=layout == "walkup", compact=layout == "compact")
    if not plans[0]["units"]:
        return None
    columns, core = [], None
    if corridor:
        columns = frame_layout.plan_frame(w, d, plans, bay=7.5, side=COL)["columns"]
        c = plans[0]["core"]
        core = (c["cx"] - c["w"] / 2, c["cy"] - c["d"] / 2, c["cx"] + c["w"] / 2, c["cy"] + c["d"] / 2)
    f = fn.design(fw=w, fd=d, floors=floors, f2f=F2F, slab_m=SLAB, plan=plans[0], columns=columns, column_m=COL, core=core, room=room, soil_tsf=tsf)
    return m, f, plans, columns, core


def holds(f, x, y):
    """Is there concrete footing under this point?"""
    return any(g["rect"][0] - 1e-6 <= x <= g["rect"][2] + 1e-6 and g["rect"][1] - 1e-6 <= y <= g["rect"][3] + 1e-6 for g in f["footings"])


kinds = collections.Counter()
sizes = {"walkup": ((5.6, 14), (7.6, 17)), "compact": ((6.1, 16.5), (7.6, 19.8), (12.2, 19.8), (15.24, 18.3)), "corridor": ((24, 15), (30, 18), (45, 20))}
for layout, floors, side, end, tsf in itertools.product(sizes, (2, 4, 6, 12, 22), (0.0, 0.05, 2.0), (0.0, 3.0), (1.5, 3.0, 10.0)):
    for w, d in sizes[layout]:
        if layout == "walkup" and floors > 4 or layout == "compact" and floors > 12:
            continue
        room = {"side": side, "front": end, "rear": end * 3}
        made = building(layout, w, d, floors, room, tsf)
        if not made:
            continue
        m, f, plans, columns, core = made
        tag = (layout, w, d, floors, side, end, tsf)
        kinds[layout, f["system"], f["ok"]] += 1
        x0, y0, x1, y1 = -w / 2 - side, -d / 2 - end, w / 2 + side, d / 2 + end * 3
        for g in f["footings"]:
            a, b, c, e = g["rect"]
            assert x0 - 1e-6 <= a < c <= x1 + 1e-6 and y0 - 1e-6 <= b < e <= y1 + 1e-6, (tag, "over the lot line", g)
            assert min(c - a, e - b) >= 0.4572 or g["kind"] == "edge", (tag, "under 18 in", g)
            assert g["t"] - g["top"] >= fn.FROST - 1e-6 and g["top"] < 0, (tag, "above the frost", g)
            assert not f["ok"] or g["kpa"] <= tsf * fn.TSF * 1.001, (tag, g)
        # footings never share ground, except a mat with the pit cut out of it
        for g, k in itertools.combinations(f["footings"], 2):
            assert not fn._meet(g["rect"], k["rect"]) or {g["kind"], k["kind"]} == {"mat", "pit"} and fn._around(g["hole"], k["rect"]) in (k["rect"], g["hole"]), (tag, g, k)
        for b in f["straps"]:
            assert not any(fn._meet(b["rect"], g["rect"]) for g in f["footings"]), (tag, b)
        # nothing hangs in the air: columns, bearing walls and side walls stand on a footing along their whole length
        sups, party = fn.supports(w, d, plans[0], columns or plans[0].get("columns") or [], core, 0.2)
        for s in sups:
            for k in range(21):
                x, y = (p + (q - p) * k / 20 for p, q in zip(s["a"], s["b"], strict=True))
                assert holds(f, max(x0, min(x1, x)), max(y0, min(y1, y))), (tag, s, k)
        # the outside of the building is closed below the ground, down to its footings
        for wall in f["walls"]:
            assert wall["bottom"] <= -fn.FROST + 0.6 + 1.9 and all(x0 - 1e-6 <= p[0] - fn.WALL_T / 2 * (wall["a"][0] == wall["b"][0])
                       and p[0] + fn.WALL_T / 2 * (wall["a"][0] == wall["b"][0]) <= x1 + 1e-6 for p in (wall["a"], wall["b"])), (tag, wall)
            for k in range(1, 20):
                assert holds(f, *(p + (q - p) * k / 20 for p, q in zip(wall["a"], wall["b"], strict=True))), (tag, "foundation wall with no footing", wall)
        # the elevator pit is closed on all four sides, down to its slab
        for a, b, c, e in fn.shafts(plans[0], core)["lift"]:
            for p in ((a, (b + e) / 2), (c, (b + e) / 2), ((a + c) / 2, b), ((a + c) / 2, e)):
                assert any(wall["bottom"] <= -fn.PIT + 1e-6 and min(q[0] for q in (wall["a"], wall["b"])) - 0.35 <= p[0] <= max(q[0] for q in (wall["a"], wall["b"])) + 0.35
                           and min(q[1] for q in (wall["a"], wall["b"])) - 0.35 <= p[1] <= max(q[1] for q in (wall["a"], wall["b"])) + 0.35
                           for wall in f["walls"]), (tag, "open pit", p)
        # the weight on the soil is the weight of the building
        carried = sum(g["load"] for g in f["footings"])
        assert abs(carried - f["load_kn"]) < 2, (tag, carried, f["load_kn"])
        frame = fn.BEAMS if columns else 0.0
        floor = SLAB * fn.CONCRETE + fn.FINISHES + frame
        hung = fn.FACADE * floors * F2F * (2 * w if party else 2 * (w + d))
        assert carried > w * d * ((floors - 1) * (floor + fn.LIVE) + floor + fn.ROOF) + hung, tag
        assert bool(f["bulkheads"]) and all(-w / 2 - 0.2 < r[0] < r[2] < w / 2 + 0.2 and -d / 2 < r[1] < r[3] < d / 2 for r in f["bulkheads"]), (tag, f["bulkheads"])
systems = {(a, b) for a, b, _ in kinds}
assert {("walkup", "Strip and pad footings"), ("compact", "Mat"), ("compact", "Strip and pad footings"), ("corridor", "Pad footings"),
        ("corridor", "Mat")} <= systems, kinds
assert any(not ok for _, _, ok in kinds), "a building too heavy for its soil has to say so"

# weaker soil never means less concrete, and a heavier building never presses less
soft, hard = (building("corridor", 30, 18, 4, {"side": 2, "front": 2, "rear": 9}, t)[1] for t in (2.0, 6.0))
assert sum(fn._area(g["rect"]) for g in soft["footings"]) > sum(fn._area(g["rect"]) for g in hard["footings"])
# the city's count of borings, at its own steps
assert [fn.borings(sf / 10.7639) for sf in (700, 760, 5000, 5100, 7600, 20000, 21000)] == [1, 2, 2, 3, 4, 8, 9]
assert fn.design(fw=20, fd=15, floors=3, f2f=3, slab_m=0.2) is None, "a massing with no structure has nothing to stand on"

# a core on a floor with no apartments has two stairs, and each comes out on the roof
f = fn.design(fw=20, fd=15, floors=3, f2f=3, slab_m=0.2, core=(-3, 1, 3, 6), stair2=(-9.3, -5, -6.7, -1))
assert len(f["bulkheads"]) == 2, f["bulkheads"]

# the biggest floor the public page accepts, with hundreds of columns, stays small and quick
import time  # noqa: E402
import tracemalloc  # noqa: E402

posts = [(x * 5.0 - 72.5, y * 5.0 - 72.5) for x in range(30) for y in range(30)]
t0 = time.perf_counter()
tracemalloc.start()
for tsf in (3.0, 60.0):
    f = fn.design(fw=150, fd=150, floors=25, f2f=3.1, slab_m=0.2, columns=posts, soil_tsf=tsf)
    assert f["footings"]
peak, took = tracemalloc.get_traced_memory()[1] / 2**20, time.perf_counter() - t0
tracemalloc.stop()
assert peak < 200 and took < 60, (peak, took)
try:
    fn.design(fw=200, fd=200, floors=1, f2f=3, slab_m=0.2, columns=[(x * 2.0, y * 2.0) for x in range(100) for y in range(100)])
    raise SystemExit("ten thousand columns were accepted")
except ValueError as e:
    assert "wider column spacing" in str(e), e

# --- the written model is the design
s = ifcopenshell.geom.settings()
s.set("use-world-coords", True)
for layout, w, d, floors in (("walkup", 7.6, 17, 4), ("compact", 7.6, 19.8, 9), ("compact", 15.24, 18.3, 5), ("corridor", 30, 18, 5)):
    m, f, plans, columns, core = building(layout, w, d, floors, {"side": 0.0, "front": 0.0, "rear": 9.0})
    models = []
    for found in (None, f):
        handle, path = tempfile.mkstemp(suffix=".ifc")
        os.close(handle)
        try:
            massing.generate_ifc(m, path, units=True, unit_layout=layout, core=True, frame=True, envelope=True, foundation=found,
                                 members={"slab_m": SLAB, "column_m": COL})
            models.append(ifcopenshell.open(path))
        finally:
            os.remove(path)
    plain, model = models
    n = {c: (len(plain.by_type(c)), len(model.by_type(c))) for c in ("IfcBuildingStorey", "IfcSpace", "IfcStair", "IfcTransportElement", "IfcBeam", "IfcWindow")}
    assert all(a == b for a, b in n.values()), (layout, n)     # nothing the rest of the platform counts has moved
    assert not plain.by_type("IfcFooting") and not plain.by_type("IfcRoof"), layout
    mats = [e for e in model.by_type("IfcSlab") if e.ObjectType == "MAT"]
    assert len(model.by_type("IfcFooting")) + len(mats) == len(f["footings"]) + len(f["straps"]), layout
    assert len(model.by_type("IfcColumn")) - len(plain.by_type("IfcColumn")) == len(f["piers"]), layout
    lows = {}
    for e in [*model.by_type("IfcFooting"), *mats, *model.by_type("IfcRoof"), *model.by_type("IfcBeam"), *model.by_type("IfcSlab")]:
        shape = ifcopenshell.geom.create_shape(s, e)
        v = list(shape.geometry.verts)
        lows[e] = (min(v[0::3]), min(v[1::3]), min(v[2::3]), max(v[0::3]), max(v[1::3]), max(v[2::3]))
    for g in f["footings"]:
        got = next(b for e, b in lows.items() if e.Name.startswith(g["mark"] + " "))
        want = (g["rect"][0], g["rect"][1], g["top"] - g["t"], g["rect"][2], g["rect"][3], g["top"])
        assert max(abs(p - q) for p, q in zip(got, want, strict=True)) < 1e-3, (layout, g["mark"], got, want)
    z = floors * F2F
    assert [e.Name for e, b in lows.items() if e.is_a("IfcSlab") and abs(b[2] - z) < 1e-3] == ["Roof slab"], layout
    assert any(e.is_a("IfcRoof") and b[2] > z for e, b in lows.items())
    assert not [e for e, b in lows.items() if e.is_a("IfcBeam") and b[5] < 1], (layout, "a beam under a slab on the ground")
    names = collections.Counter(e.Name for e in model.by_type("IfcWall"))
    assert names["Parapet"] == 4 and names["Bulkhead wall"] == 4 * len(f["bulkheads"]) and names["Foundation wall"] == len(f["walls"]), names
    assert [e.Name for e in model.by_type("IfcDoor")].count("Roof door") == len(f["bulkheads"]), layout
    from aec_data import energy
    a, b = (energy.envelope_areas(k) for k in models)
    # No heated room was added. These areas are summed from tessellated vertices, and `wall` is
    # MEASURABLY not reproducible: `geomconf.geom_workers()` scales the tessellation worker count by
    # how many geometry passes are running at that moment, and on one unchanged model the same wall
    # area came back 24874.400000000165 at 1 worker and 24874.40000000017 at 2 (also
    # 3287.5499999999984 against 3287.549999999999 on a smaller one). That is why `wall` has a
    # tolerance. `window` and `door` are the same kind of sum and were asserted with exact `==`.
    #
    # Honest scope: a sweep of 8 worker counts over a 20-floor model moved `wall` and left `window`
    # and `door` byte-identical, so worker drift is NOT a demonstrated cause of a window/door
    # mismatch -- it is a demonstrated hazard of the expression they sit in. One real failure of this
    # assert was seen under full-suite contention and never reproduced in eight standalone runs; its
    # cause is unidentified, and the old message printed only `wall`, which agreed, so it said
    # nothing about which value had actually differed. The tolerance removes the fragility class the
    # neighbouring arm already needed; it does not claim to explain that run.
    #
    # rel_tol 1e-9: four orders looser than the worst drift measured anywhere here (~1e-13 relative)
    # and seven tighter than the smallest real change it must catch -- one roof door is ~2.5% of the
    # door area, so failing to exclude the bulkheads reds this by a wide margin (verified: that
    # mutation gives door 23.058 against 24.980). `wall` keeps its own 2%.
    same = (abs(a.wall - b.wall) < 0.02 * a.wall and math.isclose(a.window, b.window, rel_tol=1e-9)
            and math.isclose(a.door, b.door, rel_tol=1e-9))
    # every pair, because a message naming only `wall` sends the reader at the one value that agrees
    assert same, (layout, "wall", a.wall, b.wall, "window", a.window, b.window, "door", a.door, b.door)
assert math.isclose(fn.FROST, 4 * 0.3048)
print(f"FOUNDATION OK - {sum(kinds.values())} buildings ({', '.join(f'{b} {n}' for (_, b, _), n in sorted(kinds.items()))}); "
      "loads add up, footings inside the lot and off each other, model matches the design")

"""UNIT-ROOMS: rooms inside planned apartments never overlap, every room can be reached from the entry door without
crossing a bedroom or bath, and every bedroom and living room is on a window.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_room_layout.py"""
import collections
import itertools
import warnings

warnings.filterwarnings("ignore")

from aec_data import compact_layout as cl  # noqa: E402
from aec_data import floor_layout as fl  # noqa: E402
from aec_data import frame_layout as fr  # noqa: E402
from aec_data import room_layout as rl  # noqa: E402
from aec_data import walkup_layout as wl  # noqa: E402
from aec_data.massing import _point_in_poly  # noqa: E402

E = 1e-6
framed: collections.Counter = collections.Counter()
STEP = 0.1
tally: collections.Counter = collections.Counter()


def check(tag, plan, fd, columns=()):
    for i, u in enumerate(plan["units"]):
        r = u["rooms"]
        kind = "walkup" if plan.get("walkup") else "compact" if plan.get("compact") else "corridor"
        if r is None:
            tally[kind, "shell"] += 1
            assert fl.unit_area(u) < 40 or min(u["w"], u["d"]) < 4.6, (tag, i, "no rooms", u["w"], u["d"])
            continue
        tally[kind, r["bedrooms"]] += 1
        x0, y0, x1, y1 = u["cx"] - u["w"] / 2, u["cy"] - u["d"] / 2, u["cx"] + u["w"] / 2, u["cy"] + u["d"] / 2
        for f in r["fixtures"]:
            assert not any(rl._meet(f["rect"], c) for c in columns), (tag, i, "a column in the", f["name"])
            assert not any(g is not f and rl._meet(f["rect"], g["rect"]) for g in r["fixtures"]), (tag, i, f)
        poly = u.get("poly") or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        assert r["baths"] >= 1 and any(f["name"] == "Kitchen counter" for f in r["fixtures"]), (tag, i)
        for m in r["rooms"]:
            a, b, c, d = m["rect"]
            assert a >= x0 - E and b >= y0 - E and c <= x1 + E and d <= y1 + E and m["area"] > 1, (tag, i, m)
            if m["name"] in ("Bedroom", "Living", "Living and kitchen"):
                assert max(-b, d) > fd / 2 - 0.11, (tag, i, "no window", m)
                assert min(c - a, d - b) >= 2.7, (tag, i, m)
            if m["name"] == "Bedroom":
                assert m["area"] >= 7.43, (tag, i, m)     # 80 sq ft
        assert sum(m["area"] for m in r["rooms"]) <= fl.unit_area(u) + E, (tag, i, "rooms bigger than the apartment")
        # walk the floor: a 10 cm grid, blocked by partitions (open at doors), fixtures and the apartment's edge
        nx, ny = int((x1 - x0) / STEP), int((y1 - y0) / STEP)
        free = set()
        for p, q in itertools.product(range(nx), range(ny)):
            x, y = x0 + (p + .5) * STEP, y0 + (q + .5) * STEP
            if u.get("poly") and not _point_in_poly(x, y, poly):
                continue
            solid = False
            for k, (a, b, c, d) in enumerate(r["walls"]):
                if min(a, c) - .055 <= x <= max(a, c) + .055 and min(b, d) - .055 <= y <= max(b, d) + .055:
                    if not any(dr["wall"] == k and abs(x - dr["x"]) + abs(y - dr["y"]) < rl.ROOM_DOOR / 2 for dr in r["doors"]):
                        solid = True
            solid = solid or any(a < x < c and b < y < d for a, b, c, d in [*(f["rect"] for f in r["fixtures"]), *columns])
            if not solid:
                free.add((p, q))
        door = next(d for d in plan["doors"] if d["unit"] == i + 1)
        near = min(free, key=lambda c: abs(x0 + (c[0] + .5) * STEP - door["x"]) + abs(y0 + (c[1] + .5) * STEP - door["y"]))
        assert abs(x0 + near[0] * STEP - door["x"]) + abs(y0 + near[1] * STEP - door["y"]) < 0.7, (tag, i, "entry blocked")

        def of(c, names, x0=x0, y0=y0, r=r):
            x, y = x0 + (c[0] + .5) * STEP, y0 + (c[1] + .5) * STEP
            return next((k for k, m in enumerate(r["rooms"]) if m["name"] in names
                         and any(p[0] < x < p[2] and p[1] < y < p[3] for p in m["parts"])), None)
        private = ("Bedroom", "Bath", "Storage")
        seen, todo, reached = {near}, [near], set()
        while todo:
            c = todo.pop()
            k = of(c, private)
            if k is not None:
                reached.add(k)
                continue                                  # entered, but not a way through to anywhere else
            for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                if n in free and n not in seen:
                    seen.add(n)
                    todo.append(n)
        want = {k for k, m in enumerate(r["rooms"]) if m["name"] in private}
        assert reached == want, (tag, i, "cannot reach", [r["rooms"][k] for k in want - reached])
        for k, m in enumerate(r["rooms"]):                # the open rooms are reached too
            if k not in want:
                assert any(of(c, (m["name"],)) == k for c in seen), (tag, i, m)
        for a, b in itertools.combinations([m["rect"] for m in r["rooms"] if m["name"] in private], 2):
            assert min(a[2], b[2]) - max(a[0], b[0]) < E or min(a[3], b[3]) - max(a[1], b[1]) < E, (tag, i, a, b)
        for d in r["doors"]:                              # each door lies inside its own wall
            a, b, c, e = r["walls"][d["wall"]]
            lo, hi, at = (b, e, d["y"]) if a == c else (a, c, d["x"])
            assert min(lo, hi) + rl.ROOM_DOOR / 2 <= at + .01 and at - .01 <= max(lo, hi) - rl.ROOM_DOOR / 2, (tag, i, d)


for fw, fd, n, area in itertools.product((16, 24, 36), (13, 16, 19.8), (2, 5, 9), (45, 85)):
    plan = fl.plan_floor(fw, fd, n, core=True, core_wall=0.3, target_unit_m2=area)
    for side in (0.0, 0.45, 0.6, 0.85):                   # no frame, then columns from a low to a tall building
        cols = fr.column_boxes(fr.plan_frame(fw, fd, [plan], bay=7.5, side=side), side) if side else []
        check((fw, fd, n, area, side), rl.add_rooms(plan, cols), fd, cols)
        framed[side] += sum(u["rooms"]["bedrooms"] if u["rooms"] else -1 for u in plan["units"])
for fw, fd, n, ground in itertools.product((5.4, 6.1, 7.62, 9.14, 10.1), (12.4, 15.24, 17.5, 19.8), (1, 2), (True, False)):
    check((fw, fd, n, ground), rl.add_rooms(wl.plan_floor(fw, fd, n, ground=ground)), fd)

for fw, fd, n, ground, stairs in itertools.product((6.1, 7.62, 9.14, 10.1, 11.3, 12.9, 15.24, 17.0), (16.5, 18, 19.8), (2, 3, 4, 5), (True, False), (1, 2)):
    if n == 2 and fw > cl.SPAN:                            # never offered: too wide to carry from wall to wall
        continue
    plan = (cl._strip if n == 2 else cl._centre)(fw, fd, n, ground, stairs, 3.1)
    if plan:
        cols = [(x - 0.3, y - 0.3, x + 0.3, y + 0.3) for x, y in plan["columns"]]
        r = plan["riser"]
        cols.append((r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2, r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2))
        check((fw, fd, n, ground, stairs), rl.add_rooms(plan), fd, cols)

# a wall with many columns along it is split once per column, not doubled by every one of them
long = rl._Flat(tuple((i * 3.0, 0.0, i * 3.0 + 0.6, 0.6) for i in range(40)))
assert long.counter(0.0, 0.0, 120.0, 0.6, 2.1, "high") and rl._Flat(((0.0, 0.0, 9.0, 0.6),)).counter(0.0, 0.0, 9.0, 0.6, 2.1, "low") is False
a, b, c, d = long.fixtures[0][1]
assert c - a <= rl.COUNTER_MAX + E and not any(rl._meet((a, b, c, d), k) for k in long.columns), long.fixtures
# two clear stretches that both hold a full counter: the one at the asked-for end wins
for keep, at in (("high", 5.0), ("low", 0.0)):
    split = rl._Flat(((3.6, 0.0, 4.2, 0.6),))
    assert split.counter(0.0, 0.0, 8.0, 0.6, 2.1, keep) and abs(split.fixtures[0][1][0] - at) < E, (keep, split.fixtures)
assert min(framed.values()) > 0.95 * framed[0.0] > 0, framed        # making way for columns costs few bedrooms
assert tally["walkup", "shell"] <= 2 and not tally["corridor", "shell"], tally
assert tally["compact", "shell"] < 0.05 * sum(c for (k, _), c in tally.items() if k == "compact"), tally

# --- the model holds the same rooms: partitions, doors and fixtures, with the apartment's own space counting them
import os  # noqa: E402
import tempfile  # noqa: E402

import ifcopenshell  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402

from aec_data.massing import generate_ifc  # noqa: E402

M = {"floors": 2, "plate_w": 24.0, "plate_d": 16.0, "floor_to_floor": 3.1, "units": 8, "units_program": 8, "net_sellable_m2": 560.0,
     "footprint_m2": 384.0, "building_height_m": 6.2}
with tempfile.TemporaryDirectory() as tmp:
    for layout, m in (("corridor", M), ("walkup", {**M, "plate_w": 7.62, "plate_d": 18.3, "units": 4, "units_program": 4, "net_sellable_m2": 220.0}),
                      ("compact", {**M, "plate_w": 15.24, "plate_d": 18.3})):
        plans = [rl.add_rooms(p) for p in fl.plan_floors(m, core=True, walkup=layout == "walkup", compact=layout == "compact")]
        made = {}
        for rooms in (False, True):
            path = os.path.join(tmp, "m.ifc")
            generate_ifc(m, path, units=True, core=True, unit_layout=layout, rooms=rooms)
            made[rooms] = ifcopenshell.open(path)
        laid = [u["rooms"] for p in plans for u in p["units"]]
        assert laid and all(laid), layout

        def more(cls, made=made):
            return len(made[True].by_type(cls)) - len(made[False].by_type(cls))
        assert more("IfcWall") == sum(len(r["walls"]) for r in laid) and more("IfcDoor") == sum(len(r["doors"]) for r in laid), layout
        tubs = [f for f in made[True].by_type("IfcSanitaryTerminal") if f.PredefinedType == "BATH"]
        assert len(tubs) == sum(r["baths"] for r in laid) and more("IfcFurniture") == len(laid), layout
        assert more("IfcSpace") == 0, "rooms as extra spaces would count every apartment's floor twice"
        beds = [ue.get_pset(sp, "Massing_Apartment", "Bedrooms") for sp in made[True].by_type("IfcSpace")]
        assert sorted(b for b in beds if b is not None) == sorted(r["bedrooms"] for r in laid), (layout, beds)
print("ROOMS OK -", ", ".join(f"{k} {b}: {c}" for (k, b), c in sorted(tally.items(), key=str)))

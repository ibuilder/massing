"""SERVICES: what reaches a generated building from the street. Every line lands on the front wall, the sewer keeps clear of the
water, the pipes carry what their tables say, the ladder really reaches what is claimed, and the roof path misses the stairs.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_site_services.py"""
import collections
import itertools
import math

from aec_data import site_services as sv

FT = sv.FT


def job(w, d, floors, side=0, front=0, rear=30, *, per_floor=None, blocks=None, footings=None, nyc=True):
    lot = (-(w / 2 + side) * FT, -(d / 2 + front) * FT, (w / 2 + side) * FT, (d / 2 + rear) * FT)
    b = (-w / 2 * FT, -d / 2 * FT, w / 2 * FT, d / 2 * FT)
    n = floors * (per_floor or max(1, w * d // 900))
    area = w * d * sv.SF
    return sv.plan(lot=lot, bldg=b, floors=floors, f2f=3.1, units=n, baths=n + n // 4, homes_m2=area * floors * 0.8, gross_m2=area * floors, lift=True,
                   top_m=floors * 3.1 + 1.4, bulkheads=blocks or [], footings=footings, nyc=nyc)


seen = collections.Counter()
for w, d, floors, side, front, rear in itertools.product((10, 18, 25, 50, 100, 250, 490), (45, 65), (1, 3, 6, 7, 10, 25), (0, 10), (0, 15, 30), (0, 10, 30)):
    core = (-1.4, -3.0, min(4.0, w / 2 * FT - 0.3), 3.0)
    front_strip = [{"rect": (-w / 2 * FT, -d / 2 * FT, 0.0, -d / 2 * FT + 0.6), "top": -0.92, "t": 0.6}]
    p = job(w, d, floors, side, front, rear, blocks=[core], footings=front_strip)
    tag = (w, d, floors, side, front, rear)
    by = collections.defaultdict(list)
    for s in p["shapes"]:
        by[s["kind"]].append(s)
    lot, b = by["lot"][0]["rect"], by["building"][0]["rect"]
    curb = lot[1] - p["sidewalk_m"]

    # the lines: each once, from the street through the front wall, in order, with real clear ground between them
    xs = {n["kind"]: n for n in p["lines"]}
    assert list(xs) == [k for k, _ in sv.LINES], tag
    for k, n in xs.items():
        x0, y0, x1, y1 = by[k][0]["line"]
        assert x0 == x1 == n["x"] and y0 < curb and y1 > b[1] and b[0] < x0 < b[2], (tag, k)

    def clear(a, c, at=xs):
        return at[c]["x"] - at[a]["x"] - (at[a]["size_in"] + at[c]["size_in"]) / 2 * 0.0254
    assert not p["apart"] or min(clear("water", "sewer"), clear("fire", "sewer")) >= 5 * FT - 2e-3, (tag, "sewer beside the water")
    assert p["apart"] == (w > 10), (tag, xs)
    for k in ("water", "fire", "sewer"):
        r, top = xs[k]["size_in"] * 0.0254 / 2 + 0.05, -xs[k]["cover_m"]
        if xs[k]["x"] - r > 0:
            assert xs[k]["meets"] == "wall", (tag, k)
        elif xs[k]["x"] + r < 0:
            assert xs[k]["meets"] == "footing" and top > -1.52, (tag, k)
    if w >= 50:
        assert all(n["meets"] == "wall" for n in p["lines"]), (tag, "there was room to miss the footing")

    # pipes: the smallest that carries the load
    q = p["water"]
    if q["size_in"]:
        i = sv.PIPES.index(q["size_in"])
        assert 2.448 * q["size_in"] ** 2 * 8 >= q["gpm"] - 0.05 and (i == 0 or 2.448 * sv.PIPES[i - 1] ** 2 * 8 < q["gpm"] + 0.05), (tag, q)
    assert p["sewer"]["dfu"] == 5 * p["baths"] + 4 * p["units"], tag
    e = p["electric"]
    assert e["service_a"] is None and e["amps"] > 4000 or e["service_a"] >= e["amps"], (tag, e)

    # a standpipe by the size of the floor or the height of the top one
    sf, top = w * d, (floors - 1) * 3.1 / FT
    want = floors >= 2 and sf >= 10_000 or floors >= 3 and sf >= 7_500 or top > 75 or top >= 55 and sf >= 6_000
    assert bool(p["fire"]["standpipe"]) == want, (tag, p["fire"])
    assert p["fire"]["hydrant_m"] == (100 if want else 250) * FT and p["fire"]["size_in"] == (6 if want else 4), tag

    # the ladder, from its turntable in the street
    f, truck = p["fire"], by["truck"][0]["rect"]
    assert curb - p["roadway_m"] < truck[1] < truck[3] < curb and truck[0] > xs["sewer"]["x"], (tag, "truck off the road")
    out = b[1] - (truck[1] + truck[3]) / 2
    assert f["reach_floor"] == sum(math.hypot(out, n * 3.1 + 1 - 2.5) <= 100 * FT for n in range(floors)), (tag, f)
    assert f["to_roof"] == (math.hypot(out, floors * 3.1 + 1.4 - 2.5) <= 100 * FT), tag
    assert f["door_ok"] == (front <= 27) and abs(f["door_m"] - (13 + front) * FT) < 1e-6, (tag, f)

    # the roof: a path in every 100 ft, clear of the stairs, and only where the rule applies
    assert (p["roof"] is None) == (floors * 3.1 > 100 * FT), tag
    for r in (p["roof"] or {"paths": []})["paths"]:
        if r is None:
            seen["blocked"] += 1
            continue
        assert abs(r[2] - r[0] - 6 * FT) < 1e-6 and b[0] <= r[0] and r[2] <= b[2] and (r[2] <= core[0] + 1e-6 or r[0] >= core[2] - 1e-6), (tag, r)
    if p["roof"]:
        assert len(p["roof"]["paths"]) == math.ceil((w * FT - 0.4) / (100 * FT)), tag

    # the tank holds 1.85 in. of rain and stays on the lot, off the building
    acres = (w + 2 * side) * (d + front + rear) / 43_560
    assert abs(p["storm"]["cfs"] - max(0.046, 0.1 * acres)) < 1e-6, tag
    assert abs(p["storm"]["tank_m3"] / FT ** 3 - 1.85 / 12 * acres * 43_560 * 0.95) < 0.5, tag
    if p["tank"]:
        t = p["tank"]["rect"]
        assert lot[0] < t[0] < t[2] < lot[2] and b[3] + 1.9 < t[1] < t[3] < lot[3], (tag, t)
        assert abs((t[2] - t[0]) * (t[3] - t[1]) * 1.2 - p["storm"]["tank_m3"]) < 0.01, (tag, t)
    seen["tank" if p["tank"] else "no tank"] += 1
    seen["sites"] += 1
assert min(seen[k] for k in ("blocked", "tank", "no tank")) > 0, seen

# the tables themselves, at points read from the code
assert [round(sv._demand(x), 1) for x in (10, 50, 100, 1000)] == [14.6, 29.1, 43.5, 208]
assert sv._demand(4000) > sv._demand(3000) and sv._demand(1) == 6.5
# National Electrical Code 220.84 gives 24 homes 35 percent and 6 homes 44
assert [sv.electric(n, 0, 0, False)["share"] for n in (1, 6, 24, 57, 300)] == [1.0, .44, .35, .24, .23]
assert sv.electric(10, 700, 900, True)["kva"] > sv.electric(10, 700, 900, False)["kva"]
assert job(50, 60, 3, front=71)["fire"]["reach_floor"] == 0, "a ladder that reaches nothing said it reached a floor"
paved = [(p["storm"]["permit"], p["storm"]["permit_if_paved"]) for p in (job(25, 50, 3), job(50, 70, 3), job(200, 90, 3))]
assert paved == [(False, False), (False, True), (True, False)], paved
mat = [{"rect": (-1e12, -40, 1e12, 40), "top": -1, "t": 1}]
assert all(n["meets"] == "footing" for n in job(3200, 60, 1, footings=mat)["lines"] if n["cover_m"] > 1)
try:
    job(3e9, 60, 1, per_floor=1, footings=mat)
    raise SystemExit("a lot millions of feet wide was planned rather than refused")
except ValueError as e:
    assert "m of street" in str(e), e
assert job(50, 60, 4, nyc=False)["tank"] is None, "New York's stormwater rule on somebody else's lot"
print(f"SERVICES OK - {seen['sites']} sites ({seen['tank']} with a tank in the yard); lines reach the front wall, sewer and water keep apart, "
      "pipes carry their load, ladders and roof paths hold")

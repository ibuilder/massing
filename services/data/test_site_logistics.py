"""LOGISTICS: how a building goes up on its lot. The fence closes the site and leaves people a way past, the shed is there
when the rules ask for it, the pump and the crane really reach the farthest corner, the crane's boom clears the roof, and
nothing drawn in the street is on the lot.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_site_logistics.py"""
import collections
import itertools
import math

from aec_data import site_logistics as sl

FT = sl.FT


def job(w, d, floors, side, front, rear, **k):
    return sl.plan(fw=w * FT - 0.2, fd=d * FT - 0.2, floors=floors, f2f=3.1, slab_m=0.2, top_m=floors * 3.1 + 3.3,
                   room={"side": side * FT + 0.1, "front": front * FT + 0.1, "rear": rear * FT + 0.1}, **k)


kinds = collections.Counter()
for w, d, floors, side, front, rear, framed in itertools.product((18, 25, 50, 75, 100, 200, 490), (45, 65), (1, 3, 5, 9, 14, 25), (0, 10), (0, 8, 25), (0, 30), (False, True)):
    p = job(w, d, floors, side, front, rear, framed=framed, mat_m3=60, nyc=True)
    tag = (w, d, floors, side, front, rear)
    by = collections.defaultdict(list)
    for s in p["shapes"]:
        by[s["kind"]].append(s)
    lot, b = by["lot"][0]["rect"], by["building"][0]["rect"]
    assert abs(lot[2] - lot[0] - (w + 2 * side) * FT) < 2e-3 and abs(lot[3] - lot[1] - (d + front + rear) * FT) < 2e-3, tag
    assert lot[0] - 2e-3 <= b[0] < b[2] <= lot[2] + 2e-3 and lot[1] - 2e-3 <= b[1] < b[3] <= lot[3] + 2e-3, (tag, "building over the lot line")

    # the fence and its gates make one closed loop round the site
    ends = collections.Counter()
    loop = 0.0
    for s in by["fence"] + by["gate"] + by["door"]:
        x0, y0, x1, y1 = s["line"]
        assert math.dist((x0, y0), (x1, y1)) > 0, (tag, s)
        loop += math.dist((x0, y0), (x1, y1))
        ends[round(x0, 2), round(y0, 2)] += 1
        ends[round(x1, 2), round(y1, 2)] += 1
    assert all(n == 2 for n in ends.values()), (tag, "a gap in the fence", ends)
    f = p["fence"]
    assert abs(loop - f["length_m"]) < 0.02 and f["height_m"] >= 8 * FT and f["gate_m"] >= 3.0 - 1e-6, (tag, loop, f)
    assert f["clear_walk_m"] >= 5 * FT, (tag, "no room for people to pass", f)
    assert (f["on_sidewalk_m"] > 0) == (front * FT < 1.5), tag

    # the shed: always over 40 ft and close, always under a street crane, and to within 18 in of the curb
    shed, roof = p["shed"], floors * 3.1
    if roof > 40 * FT and front * FT <= roof / 2 or p["crane"]["on_street"]:
        assert shed and shed["height_m"] >= 12 * FT, tag
        x0, y0, x1, y1 = shed["rect"]
        past = 20 * FT if roof + 3.3 > 100 * FT else 5 * FT
        assert abs(x0 - (lot[0] - past)) < 2e-3 and abs(x1 - (lot[2] + past)) < 2e-3, (tag, shed)
        assert abs(y0 - (lot[1] - p["sidewalk_m"] + 18 * 0.0254)) < 2e-3, (tag, shed)

    # the pump reaches every corner of each deck it claims, by the same rule read off its data sheet
    q = p["pump"]
    far = max(math.dist(q["at"], (x, y)) for x in (b[0], b[2]) for y in (b[1], b[3]))
    assert abs(far - q["reach_m"]) < 2e-3, tag
    size = next((s for s in sl.PUMPS if s[0] == q["size"]), None)
    assert (size is None) == (q["decks_served"] == 0), tag
    if size:
        z = q["decks_served"] * 3.1 + 0.2 - sl.BOOM_PIVOT
        assert far <= size[2] and (far / size[2]) ** 2 + (max(0, z) / (size[1] - sl.BOOM_PIVOT)) ** 2 <= 1 + 1e-9, (tag, q)
    assert q["trucks"] * sl.MIXER_M3 >= q["pour_m3"] > (q["trucks"] - 1) * sl.MIXER_M3 and q["mat_trucks"] == 8, (tag, q)
    for s in by["pump"] + by["mixer"]:
        assert s["rect"][3] <= lot[1] - p["sidewalk_m"] + 1e-6, (tag, "a truck on the sidewalk")

    # the crane reaches the farthest corner, and a straight boom clears the edge of the roof on the way
    c = p["crane"]
    kinds[c["type"]] += 1
    assert abs(max(math.dist(c["at"], (x, y)) for x in (b[0], b[2]) for y in (b[1], b[3])) - c["radius_m"]) < 2e-3, tag
    assert c["tip_m"] >= roof + 3.3 + sl.LIFT_CLEAR - 1e-6, (tag, c)
    if c["type"] == "Truck crane":
        near = b[1] - c["at"][1]
        over_edge = sl.CRANE_PIVOT + (c["tip_m"] - sl.CRANE_PIVOT) * near / c["radius_m"]
        assert over_edge >= roof + 3.3 + sl.BOOM_CLEAR - 1e-6 and c["boom_m"] <= sl.MAIN_BOOM, (tag, c)
        assert abs(math.hypot(c["radius_m"], c["tip_m"] - sl.CRANE_PIVOT) - c["boom_m"]) < 1e-6, (tag, c)
    elif c["jib_m"] and c["on_street"]:
        assert c["boom_m"] + c["jib_m"] <= sl.LUFFED and c["boom_m"] > roof, (tag, c)
    beyond = max(c["at"][0] + c["radius_m"] - lot[2], lot[0] - c["at"][0] + c["radius_m"], c["at"][1] + c["radius_m"] - lot[3], 0)
    assert abs(beyond - c["over_neighbors_m"]) < 2e-3, (tag, beyond, c)
    if y := p["yard"]:
        corner = max(math.dist(c["at"], (x, lot[3])) for x in (lot[0], lot[2]))
        assert y["all"] == (corner <= c["radius_m"] + 2e-3) or abs(corner - c["radius_m"]) < 0.01, (tag, y)
        assert y["drive_in"] == (side >= 10), (tag, y)
    assert (c["over_neighbors_m"] > 0.5) == any("past the lot line" in n for n in p["needs"]), tag
    assert p["hoist"] == (roof > 75 * FT) == any("standpipe" in n for n in p["needs"]), tag

    # what goes to the project's logistics list
    res = sl.resources(p)
    assert [r["radius"] for r in res if r["kind"] == "crane"] == [round(c["radius_m"], 1)], tag
    assert len({r["id"] for r in res}) == len(res) and {r["kind"] for r in res} <= {"crane", "gate", "fence", "laydown"}, tag
assert len(kinds) == 3, kinds

# a small building set well back from the street, built without lifting over the sidewalk, would need no shed
assert sl.boom(10, 6, 12, 20)["tip_m"] == 6 + sl.LIFT_CLEAR, "a hook short of the building has nothing to clear"
try:
    job(12, 40, 3, 0, 0, 20)
    raise SystemExit("a lot too narrow for its gates got a plan")
except ValueError as e:
    assert "truck gate" in str(e), e
low, high = (job(50, 60, n, 0, 0, 20, framed=False) for n in (4, 9))
assert low["crane"]["tip_m"] < high["crane"]["tip_m"] and int(low["pump"]["size"][:2]) <= int(high["pump"]["size"][:2])
print(f"LOGISTICS OK - {sum(kinds.values())} sites ({', '.join(f'{k} {n}' for k, n in kinds.items())}); fences close, walkways stay open, "
      "pumps and cranes reach the farthest corner")

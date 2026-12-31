"""SYSTEMS: the pipes, sprinklers, ducts and feeders of generated apartment buildings. Every system is one connected set from the
street or the riser to every apartment, nothing crosses a stair or an elevator, sprinklers cover every room, drains carry
everything above them to the sewer, and different systems run into each other only rarely.
Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_systems_layout.py"""
import collections
import itertools
import math

from aec_data import floor_layout, frame_layout, room_layout, steel_frame
from aec_data import systems_layout as sy

F2F, SLAB = 3.1, 0.2


def building(kind, w, d, floors, homes):
    metrics = {"plate_w": w, "plate_d": d, "floors": floors, "units": homes, "net_sellable_m2": w * d * floors * 0.8, "floor_to_floor": F2F, "ground_rooms": True}
    plans = floor_layout.plan_floors(metrics, core=True, walkup=kind == "walkup", compact=kind == "compact")
    return [room_layout.add_rooms(p) for p in plans]


def design(plans, w, d, **k):
    room = (plans[0].get("service") or {}).get("front") or (-w / 2 + 0.6, 0)
    x = room[0] + 0.4
    return sy.design(plans, fw=w, fd=d, f2f=F2F, slab_m=SLAB, lines={"electric": x, "water": x + 0.8, "fire": x + 1.3, "sewer": x + 2.9}, amps=800, **k)


def touch(p, q):
    return all(a[0] < b[1] and b[0] < a[1] for a, b in zip(p, q, strict=True))


def joined(runs, box):
    """A run that really reaches the box, by its own thickness."""
    return any(touch(box, list(zip(b[:3], b[3:], strict=True))) for b in (sy.box(r, 0.003) for r in runs))


def islands(runs):
    """Connected sets of runs, joined where their centre lines meet."""
    boxes = [[(min(u, v) - 0.02, max(u, v) + 0.02) for u, v in zip(r["a"], r["b"], strict=True)] for r in runs]
    left, sets = set(range(len(runs))), []
    while left:
        todo, got = [left.pop()], []
        while todo:
            i = todo.pop()
            got.append(runs[i])
            near = {j for j in left if touch(boxes[i], boxes[j])}
            left -= near
            todo += near
        sets.append(got)
    return sets


def steel(w, d, floors, homes):
    """The same corridor building on a steel frame: its plans, its columns as boxes and the frame."""
    plans = floor_layout.plan_floors({"plate_w": w, "plate_d": d, "floors": floors, "units": homes, "net_sellable_m2": w * d * floors * 0.8, "floor_to_floor": F2F, "ground_rooms": True}, core=True)
    if not all(p["units"] and p["stair2"] for p in plans):
        return None
    frame = frame_layout.plan_frame(w, d, plans, bay=7.5, side=0.45)
    posts = frame_layout.column_boxes(frame, 0.45)
    blocks = [frame_layout._rect(plans[0]["core"], plans[0]["core"]["wall"] / 2), frame_layout._rect(plans[0]["stair2"])]
    return [room_layout.add_rooms(p, posts) for p in plans], posts, steel_frame.design(frame, blocks, plate=(w, d), floors=floors, f2f=F2F)


seen, crossed, total = collections.Counter(), 0, 0
CASES = [*itertools.product(["walkup"], (5.4, 6.4, 7.6, 9.5), (13, 17), (2, 4), (1, 2)), *itertools.product(["compact"], (5.9, 7.4, 10, 12.5, 15, 17), (17, 20), (3, 6, 9), (1, 3, 5)),
         *itertools.product(["corridor"], (22, 30, 45, 75), (17, 20), (2, 5, 9), (4, 8, 14))]
for kind, w, d, floors, each in CASES:
    plans = building(kind, w, d, floors, floors * each)
    if not all(p["units"] for p in plans) or w * d * floors > 180 * sum(len(p["units"]) for p in plans):      # no floors of enormous apartments
        continue
    tag = (kind, w, d, floors, each)
    s = design(plans, w, d)
    seen[kind] += 1
    blocks, wet_at, *_ = sy._cores(plans[0])
    by = collections.defaultdict(list)
    for r in s["runs"]:
        by[r["kind"]].append(r)
        assert sum(abs(u - v) > 1e-6 for u, v in zip(r["a"], r["b"], strict=True)) == 1, (tag, "a run at an angle", r)
        assert all(abs(p[0]) <= w / 2 + 0.01 and abs(p[1]) <= d / 2 + 0.2 for p in (r["a"], r["b"])), (tag, "off the building", r)
        assert (r["in"] or 0) >= 0.75 or r["wide"] >= 0.15, (tag, r)
    # an apartment whose heat pump hangs in the living room needs no duct
    assert set(sy.KINDS) - set(by) <= {"supply"}, (tag, set(sy.KINDS) - set(by))

    # nothing through a stair or an elevator, but the fire riser that stands in the stair
    for r in s["runs"]:
        if r["a"][2] < 0 or r["kind"] == "fire" or min(r["a"][2], r["b"][2]) > floors * F2F:
            continue
        b = sy.box(r)
        hit = [q for q in blocks if b[0] < q[2] - 1e-6 and b[3] > q[0] + 1e-6 and b[1] < q[3] - 1e-6 and b[4] > q[1] + 1e-6]
        assert not hit, (tag, "through a shaft", r, hit)

    # one connected set per system, and it gets to every apartment
    homes = [(i, h) for i, p in enumerate(plans) for h in sy._homes(p, [])]
    for name in ("cold", "fire", "power", "drain", "refrigerant"):
        sets = islands(by[name])
        assert len(sets) == 1, (tag, name, "comes in pieces", [len(x) for x in sets])

    # a water heater is joined to both waters, and each unit on the roof to the lines from below
    for g in s["gear"]:
        (x, y, z), (gw, gd, gh) = g["at"], g["size"]
        solid = [(x - gw / 2, x + gw / 2), (y - gd / 2, y + gd / 2), (z, z + gh)]
        if g["name"] == "Sprinkler":
            assert joined([r for r in by["fire"] if r["floor"] == g["floor"]], solid), (tag, "a sprinkler joined to nothing", g)
        elif g["name"].endswith("water heater"):
            seen["heater"] += 1
            assert joined(by["cold"], solid) and joined(by["hot"], solid), (tag, "a water heater joined to nothing", g)
        elif g["name"].endswith(" heat pump"):
            assert joined(by["refrigerant"], solid), (tag, "a heat pump joined to nothing", g)
        elif g["name"] == "Outdoor heat pump unit":
            assert joined(by["refrigerant"], solid), (tag, "a roof unit joined to nothing", g)
    assert ("fire" in s["beyond"]) == (s["sprinklers"] > 275), (tag, s["beyond"], s["sprinklers"])
    seen["beyond"] += bool(s["beyond"])

    # water and drainage: what comes in is what every bath and kitchen asks for, and it all goes out
    wet = [x for _, h in homes for x in h["wet"]]
    street = [r for r in by["cold"] if abs(r["a"][1] + d / 2) < 0.2 and r["a"][2] == r["b"][2]]
    assert abs(max(r["load"] for r in street) - sum(x[3] for x in wet)) < 0.2, tag
    out = [r for r in by["drain"] if min(r["a"][1], r["b"][1]) < -d / 2]
    assert len(out) == 1 and abs(out[0]["load"] - sum(x[2] for x in wet)) < 0.2, (tag, out)
    assert out[0]["in"] == max(r["in"] for r in by["drain"] if r["a"][2] < 0), tag
    assert all(r["in"] >= 4 for r in by["drain"]), tag

    # sprinklers: every place in every room within reach of one, and no head outside the building or in a shaft
    spots = [g for g in s["gear"] if g["name"] == "Sprinkler"]
    assert len(spots) == s["sprinklers"] and max(r["load"] for r in by["fire"]) >= len(spots), tag
    for i, p in enumerate(plans):
        here = [g["at"] for g in spots if g["floor"] == i]
        for h in sy._homes(p, []):
            for r in h["parts"]:
                for u, v in itertools.product((0.02, 0.5, 0.98), repeat=2):
                    x, y = r[0] + (r[2] - r[0]) * u, r[1] + (r[3] - r[1]) * v
                    assert min(math.dist((x, y), g[:2]) for g in here) <= math.hypot(2.29, 2.29) + 0.6, (tag, i, "a corner no sprinkler reaches", (x, y))
        assert not any(q[0] < g[0] < q[2] and q[1] < g[1] < q[3] for g in here for q in blocks), (tag, "a sprinkler in a shaft")

    # every apartment has a panel, a heat pump and a ventilator, and no panel stands in its doorway
    for name in ("panel", "heat pump", "ventilator"):
        assert sum(g["name"].endswith(name) and g["name"].startswith("L") for g in s["gear"]) == len(homes) == s["homes"], (tag, name)
    for i, h in homes:
        assert math.dist(h["panel"], h["door"]) > floor_layout.DOOR_W / 2, (tag, i, "a panel in the doorway", h["panel"], h["door"])

    # systems against each other: counted by the design itself, so the building can say so
    crossed += s["touching"]
    total += len(s["runs"])
    if s["service_room"]["fits"]:
        r = sy._rect(plans[0]["service"])
        gear = [g for g in s["gear"] if g["at"][2] == 0.05]
        flat = [(g["at"][0] - g["size"][0] / 2, g["at"][1] - g["size"][1] / 2, g["at"][0] + g["size"][0] / 2, g["at"][1] + g["size"][1] / 2) for g in gear]
        assert gear and all(q[0] >= r[0] - 1e-6 and q[1] >= r[1] - 1e-6 and q[2] <= r[2] + 1e-6 and q[3] <= r[3] + 1e-6 for q in flat), (tag, "gear through a wall")
        assert not any(sy._meet(p, q) for p, q in itertools.combinations(flat, 2)), (tag, "gear on top of gear")
        for x, y in ((q["x"], q["y"]) for q in plans[0]["doors"]):
            assert not any(q[0] - 0.4 < x < q[2] + 0.4 and q[1] - 0.4 < y < q[3] + 0.4 for q in flat), (tag, "gear in the doorway")
        seen["room"] += 1
    seen["buildings"] += 1
assert min(seen[k] for k in ("walkup", "compact", "corridor", "room", "heater", "beyond")) > 20, seen
MOST_TOUCHING = 0.09        # lower this when the routing improves; never raise it to make a change pass
assert crossed / total < MOST_TOUCHING, f"{crossed} of {total:,} runs touch another system"
two = [{"kind": k, "a": (0, 0, z), "b": (4, 0, z), "in": 4.0, "wide": 0.0, "floor": 0} for k, z in (("cold", 1.0), ("fire", 1.05), ("cold", 1.6))]
assert sy.touching(two) == 2 and sy.touching(two[:1] + two[2:]) == 0, "two pipes in one place went uncounted"
assert sy.touching([two[0], {**two[1], "floor": 1}]) == 2, "a riser is on one floor and what it meets can be on the next"

near = [{"kind": "cold", "a": (0, 0, 1.0), "b": (4, 0, 1.0), "in": 1.5, "wide": 0.0, "floor": 0}]
assert joined(near, [(1, 2), (-1, 1), (1.015, 2)]) and not joined(near, [(1, 2), (-1, 1), (1.05, 2)]), "30 mm apart is not joined"
assert sy.merge([([(0, 0), (0, 5), (0, 2)], 3.0)]) == [((0, 0), (0, 5), 3.0)], "a path that doubles back was counted twice"

# paths that share a line are one pipe, sized for what it carries
assert sy.merge([([(0, 0), (5, 0)], 2.0), ([(0, 0), (3, 0), (3, 4)], 1.0)]) == [((0, 0), (3, 0), 3.0), ((3, 0), (5, 0), 2.0), ((3, 0), (3, 4), 1.0)]
around = sy.route((0, 0), (10, 0), [(4, -1, 6, 3)])
assert not any(sy._hits(p, q, (4, -1, 6, 3)) for p, q in itertools.pairwise(around)) and around[0] == (0, 0) and around[-1] == (10, 0), around
assert [sy.stack_in(n, up) for n, up in ((9, 2), (240, 3), (241, 3), (500, 5), (501, 5))] == [4, 4, 5, 4, 5]
assert len(sy.heads([(0, 0, 4.5, 4.0)])) == 1 and len(sy.heads([(0, 0, 4.5, 4.5)])) == 2 and len(sy.heads([(0, 0, 9.2, 3)])) == 3
tight = sy._gear_room({"cx": 0, "cy": 0, "w": 1.9, "d": 6}, 40, 800, False)
assert tight["room"] and not tight["fits"] and not tight["gear"], tight
# under steel beams: a pipe goes through a hole in the web or misses the beam, and nothing that hangs from the ceiling hits one
holes, bad, met, pieces, tried, clear = 0, 0, 0, 0, 0, 0
for w, d, floors, each in itertools.product((22, 30, 30.48, 38, 45, 60, 75), (17, 18.3, 20), (2, 5), (4, 6, 8, 14)):
    if not (made := steel(w, d, floors, floors * each)) or w * d * floors > 180 * sum(len(p["units"]) for p in made[0]):
        continue
    plans, posts, frame = made
    s = design(plans, w, d, columns=posts, beams=steel_frame.flanges(frame))
    got = steel_frame.pierce(frame, s["runs"], [sy.box(r) for r in s["runs"]])
    assert sum(len(q.get("holes", ())) for q in frame["pieces"]) == got["holes"] > 0, ((w, d, floors, each), "holes counted that no beam has")
    hung = steel_frame.pierce(frame, [{"kind": g["name"], "a": (0, 0, 0), "b": (0, 0, 1)} for g in s["gear"]],
                              [[g["at"][0] - g["size"][0] / 2, g["at"][1] - g["size"][1] / 2, g["at"][2], g["at"][0] + g["size"][0] / 2, g["at"][1] + g["size"][1] / 2, g["at"][2] + g["size"][2]] for g in s["gear"]])
    tag = (w, d, floors, each)
    assert not hung["clash"] and not hung["holes"], (tag, "a unit, grille or sprinkler inside a beam", hung)
    assert got["clash"] <= 0.012 * len(s["runs"]), (tag, "pipes that no hole can let through", got)
    assert len({g["at"] for g in s["gear"] if g["name"] == "Sprinkler"}) == s["sprinklers"], (tag, "two sprinklers in one place")
    tried, holes, bad = tried + 1, holes + got["holes"], bad + got["strengthen"]
    clear, met, pieces = clear + (not got["clash"]), met + s["touching"], pieces + len(s["runs"])
assert tried > 60 and clear / tried > 0.85, (clear, tried)
assert bad / holes < 0.25 and met / pieces < 0.16, (bad / holes, met / pieces)
print(f"STEEL PIPES OK - {tried} steel buildings, {clear} with nothing left in a beam; {holes:,} holes, {bad / holes:.0%} for an engineer; {met / pieces:.1%} of runs touch another system")
print(f"SYSTEMS OK - {seen['buildings']} buildings ({seen['walkup']} walk-ups, {seen['compact']} compact, {seen['corridor']} corridor), {total:,} runs; every system "
      f"connected and clear of the shafts, every room sprinklered; {crossed / total:.1%} of runs touch another system")

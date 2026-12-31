"""Steel frame and erection: every beam rests on something, sections carry their loads, the weight is believable, and the
crane never lifts a piece before what holds it up, or over a floor that is not decked."""
from __future__ import annotations

import collections
import itertools
import math

from aec_data import floor_layout, frame_layout, site_logistics
from aec_data import steel_erection as er
from aec_data import steel_frame as sf
from aec_data.steel import W_SHAPES

F2F = 3.1
for n, s in W_SHAPES.items():                              # a mistyped dimension shows in the weight, which is in the name
    area = 2 * s["bf"] * s["tf"] + (s["d"] - 2 * s["tf"]) * s["tw"]
    assert abs(area * 3.403 / float(n.split("x")[1]) - 1) < 0.05, (n, area * 3.403)
assert abs(sf.section("W18x50")["zx"] / 0.0254 ** 3 / 101 - 1) < 0.04 and abs(sf.section("W14x90")["ry"] / 0.0254 / 3.70 - 1) < 0.03



def overloaded(s, w, d, floors):
    """What carries more than it can, worked out from the finished pieces alone: every bit of floor out to the edge of the slab
    goes to the beam that holds it, that beam to what it rests on, and so on down to the columns."""
    level = [q for q in s["pieces"] if q["kind"] != "column" and q["level"] == 1]
    girders, others = [q for q in level if q["a"][1] == q["b"][1]], [q for q in level if q["a"][1] != q["b"][1]]
    rows, side = sorted({q["a"][1] for q in girders}), max(q["a"][0] for q in s["pieces"] if q["kind"] == "column")
    wall, bad, onto, lands = 1.2 * sf.FACADE * F2F, [], collections.Counter(), []

    def check(q, bend, ends):
        sec = sf.section(q["section"])
        if bend > 0.9 * sf.FY * sec["zx"] * 1.001 or max(ends) > 0.54 * sf.FY * sec["web"] * 1.001 or max(ends) > q["load_kn"] + 1 or max(ends) > q["bolts"] / 2 * sf.BOLT_KN * 1.001:
            bad.append((q["mark"], q["section"], round(q["length_m"], 2), round(bend / (0.9 * sf.FY * sec["zx"]), 3), [round(v) for v in ends], q["load_kn"]))
        for (what, c), kn in zip(q["on"], ends, strict=True):
            if what == "column":
                onto[c] += kn
    for q in others:
        x, long = q["a"][0], q["length_m"]
        (low, high), mid = sorted((q["a"][1], q["b"][1])), (q["a"][1] + q["b"][1]) / 2
        gap = next((b - a for a, b in itertools.pairwise(rows) if a - 0.02 < mid < b + 0.02), 9.0)
        near = [p["a"][0] for p in others if min(p["a"][1], p["b"][1]) < mid < max(p["a"][1], p["b"][1])]
        reach = [abs(x - max((v for v in near if v < x - 0.01), default=x)) / 2, abs(min((v for v in near if v > x + 0.01), default=x) - x) / 2]
        edge = abs(abs(x) - side) < 0.02
        # across a hall the deck lies on the girders, and past the next beam's half it lies on concrete
        even = (0.0 if gap <= sf.FILLER else sf.FACTORED * (min(sf.FILLER, sum(reach)) + (w / 2 - side if edge else 0.0))) + (wall if edge else 0.0)
        check(q, even * long ** 2 / 8, [even * long / 2] * 2)
        lands.append((x, low, high, even * long / 2))
    for q in girders:
        (x0, x1), y, long = sorted((q["a"][0], q["b"][0])), q["a"][1], q["length_m"]
        i, edge = rows.index(y), y in (rows[0], rows[-1])
        halls = [abs(rows[j] - y) for j in (i - 1, i + 1) if 0 <= j < len(rows) and abs(rows[j] - y) <= sf.FILLER]
        even = sf.FACTORED * (sum(halls) / 2 + (d / 2 - abs(y) if edge else 0.0)) + (wall if edge else 0.0)
        points = [(x - x0, kn) for x, low, high, kn in lands if x0 + 0.02 < x < x1 - 0.02 and min(abs(low - y), abs(high - y)) < 0.02]
        left = even * long / 2 + sum(kn * (long - a) / long for a, kn in points)
        right = even * long / 2 + sum(kn * a / long for a, kn in points)
        spots = [long * k / 60 for k in range(61)] + [a for a, _ in points]
        check(q, max(left * v - even * v * v / 2 - sum(kn * (v - a) for a, kn in points if a < v) for v in spots), [left, right] if q["a"][0] < q["b"][0] else [right, left])
    for q in s["pieces"]:
        if q["kind"] == "column" and onto[q["a"][:2]] * (floors - q["level"]) > sf.column_kn(q["section"], F2F) * 1.001:
            bad.append((q["mark"], q["section"], onto[q["a"][:2]] * (floors - q["level"])))
    return bad


seen, lifts_all = collections.Counter(), 0
CASES = [*itertools.product(["homes"], (22, 30, 45, 75), (17, 20), (1, 2, 5, 9, 14, 24), (4, 8)), *itertools.product(["grid"], (20, 36, 60), (18, 30), (1, 4, 11, 26), (0,))]
for kind, w, d, floors, each in CASES:
    tag = (kind, w, d, floors, each)
    lat = {"plan_w_m": 6.0, "plan_d_m": 6.0, "wall_mm": 250}
    if kind == "homes":
        plans = floor_layout.plan_floors({"plate_w": w, "plate_d": d, "floors": floors, "units": floors * each}, core=True, lat_core=lat, core_wall=0.25)
        if not all(p["units"] and p["stair2"] for p in plans):
            continue
        frame = frame_layout.plan_frame(w, d, plans, bay=7.5, side=0.45)
        blocks = [frame_layout._rect(plans[0]["core"], plans[0]["core"]["wall"] / 2), frame_layout._rect(plans[0]["stair2"])]
    else:
        blocks = [(-3.0, -3.0, 3.0, 3.0)]
        frame = frame_layout.grid_frame(w, d, 7.5, 0.45, blocks[0])
    s = sf.design(frame, blocks, plate=(w, d), floors=floors, f2f=F2F)
    assert not (bad := overloaded(s, w, d, floors)), (tag, "too light for what it carries", len(bad), bad[:3])
    seen[kind] += 1
    beams = [q for q in s["pieces"] if q["kind"] != "column"]
    posts = [q for q in s["pieces"] if q["kind"] == "column"]
    assert not [q for q in beams if any(what == "nothing" for what, _ in q["on"])], (tag, "a beam in the air", [q for q in beams if any(x[0] == "nothing" for x in q["on"])][:2])
    # the deck never spans farther than it can: walk each floor and look at the gaps
    level = [q for q in beams if q["level"] == 1]
    for y in [v / 10 + 0.013 for v in range(int(-d * 5) + 5, int(d * 5) - 5, 7)]:
        xs = sorted(q["a"][0] for q in level if q["a"][0] == q["b"][0] and min(q["a"][1], q["b"][1]) < y < max(q["a"][1], q["b"][1]))
        rows = sorted({q["a"][1] for q in level if q["a"][1] == q["b"][1]})
        gap = next((b - a for a, b in itertools.pairwise(rows) if a < y < b), 0)
        for a, b in itertools.pairwise(xs):
            hole = any(r[1] < y < r[3] and r[0] < b and r[2] > a for r in blocks)
            assert b - a <= sf.FILLER + 0.01 or hole or gap <= sf.FILLER, (tag, "deck too far", y, a, b)
    # carries at least the load of the floor it holds, less what stands on the concrete
    held = sum(q["load_kn"] for q in posts if q["tier"] == 0)
    hole = sum((r[2] - r[0]) * (r[3] - r[1]) for r in blocks)
    assert held > 0.45 * sf.FACTORED * (w * d - hole) * floors, (tag, held, sf.FACTORED * w * d * floors)
    psf = s["tons"] * 2000 / (w * d * floors * 10.764)
    assert 4 < psf < 17, (tag, "pounds a square foot", psf)
    for q in posts:
        assert sf.column_kn(q["section"], F2F) >= q["load_kn"] - 1, tag
        assert q["length_m"] <= 2 * F2F + 1.5, tag

    p = site_logistics.plan(fw=w, fd=d, floors=floors, f2f=F2F, slab_m=0.15, room={"side": 1.0, "front": 0.5, "rear": 9.0}, framed=True, nyc=True)
    at = {x["kind"]: x["rect"] for x in p["shapes"] if x["kind"] in ("lot", "building")}
    e = er.plan(s, crane=p["crane"], lot=at["lot"], bldg=at["building"])
    lifts_all += len(e["lifts"])
    seen[p["crane"]["type"]] += 1
    assert len(e["lifts"]) == len(s["pieces"]) == len({n["mark"] for n in e["lifts"]}), (tag, "a piece lifted twice, or never")
    # replay it: nothing goes up before what it rests on
    by = {q["mark"]: q for q in s["pieces"]}
    up, laid = collections.Counter(), set()
    for n in e["lifts"]:
        q = by[n["mark"]]
        if q["kind"] == "column":
            assert up[q["a"][:2]] == q["tier"], (tag, "a column with no column under it", n)
            up[q["a"][:2]] += 1
        else:
            for what, c in q["on"]:
                assert what == "wall" or what == "column" and up[c] > q["tier"] or what == "beam" and (*c, q["level"]) in laid, (tag, "lifted onto nothing", n, what, c)
            laid.add((*q["a"][:2], *q["b"][:2], q["level"]))
    # the floors under the work are decked before anybody works over them, and days only go forward
    done = {}
    for x in e["steps"]:
        if x["tier"] > 1 and (x["tier"] - 1, x["zone"]) in done:
            assert x["start"] >= done[x["tier"] - 1, x["zone"]] - 1e-6, (tag, "working over an open floor", x)
        done[x["tier"], x["zone"]] = x["decked"]
        assert (x["levels"][1] - x["levels"][0] + 1) * F2F <= 9.15 and x["pieces"] <= 130, (tag, x)
        assert not p["crane"]["on_street"] or at["lot"][0] <= x["spot"][0] <= at["lot"][2], (tag, "a crane parked in front of the neighbor")
    assert all(a["day"] <= b["day"] and a["truck"] <= b["truck"] for a, b in itertools.pairwise(e["lifts"])), tag
    assert max(collections.Counter(n["day"] for n in e["lifts"]).values()) <= er.LIFTS_A_DAY + 1, tag
    # every zone after the first ties into one already standing
    for k in range(1, len(e["zones"])):
        assert any(abs(e["zones"][k][0] - z[1]) < 0.02 or abs(e["zones"][k][1] - z[0]) < 0.02 for z in e["zones"][:k]), (tag, "a zone on its own", e["zones"])
    assert e["enough"], (tag, "the site plan's crane is too small", e["hardest"], e["hardest_tm"], p["crane"])
    assert e["days"] >= e["lift_days"] >= len(e["lifts"]) / er.LIFTS_A_DAY - 1, tag
    assert not e["pour_by"] or floors > 8, tag
    seen["moves"] += e["crane"]["moves"]
assert min(seen[k] for k in ("homes", "grid", "moves", "Tower crane")) > 5, seen

girder = next(q for q in s["pieces"] if q["kind"] == "girder")
(x, y, z), (x2, *_) = girder["a"], girder["b"]
mid = (x + x2) / 2
deep, half = sf.section(girder["section"])["d"], sf.section(girder["section"])["bf"]
top, at = z + deep / 2, min(x, x2)


def cut(*runs):
    """Runs given as (kind, from, to, half their thickness) against one girder."""
    boxes = [[min(p, q) - (0 if abs(p - q) > 1e-6 else r) for p, q in zip(a, b, strict=True)] + [max(p, q) + (0 if abs(p - q) > 1e-6 else r) for p, q in zip(a, b, strict=True)] for _, a, b, r in runs]
    return sf.pierce({"pieces": [girder]}, [{"kind": k, "a": a, "b": b} for k, a, b, _ in runs], boxes), girder["holes"]


def across(v, down, r=0.02, kind="cold"):
    return kind, (v, y - 1, top - down), (v, y + 1, top - down), r


got, holes = cut(across(mid, deep / 2))
assert got["holes"] == got["through"] == 1 and not got["clash"] and not got["strengthen"] and abs(holes[0]["at"] - (mid - at)) < 0.002 and abs(holes[0]["tall"] - 0.052) < 0.002, (got, holes)
got, _ = cut(across(mid, deep + 0.1), across(mid, -0.3))
assert not got["holes"] and not got["clash"], "a pipe under a beam or over it is clear of it"
got, _ = cut(across(mid, 0.0), ("cold", (mid, y, 0.0), (mid, y, top + 1), 0.02), ("cold", (x, y, top - deep / 2), (x2, y, top - deep / 2), 0.02))
assert got["clash"] == 3 and not got["holes"], ("a pipe through a flange, one down through a beam and one along it cannot be let through", got)
got, holes = cut(across(mid, 0.12), across(mid + 0.03, 0.17, kind="fire"), across(mid + 1.0, deep / 2))
assert got["holes"] == 2 and holes[0]["for"] == ["cold", "fire"] and got["through"] == 3, ("two pipes side by side share a hole", holes)
got, holes = cut(across(at + 0.2, deep / 2))
assert holes[0]["why"] == ["too near the end of the beam"], holes
got, holes = cut(across(mid, 0.05, 0.01))
assert "too near a flange" in holes[0]["why"], holes
got, holes = cut(across(mid, deep / 2, deep * 0.38))
assert "too long or too deep" in holes[0]["why"], holes
girder.pop("holes")

assert math.isclose(sf.even_load(6.0, 10.0, []), 10.0) and math.isclose(sf.even_load(8.0, 0.0, [(4.0, 40.0)]), 10.0)
assert math.isclose(sf.even_load(8.0, 0.0, [(1.0, 80.0)]), 17.5), "near an end it is the end that counts"
one = sf.beam(6.0, 10.0, 5.0)
assert sf.section(one)["zx"] * 0.9 * sf.FY >= 10 * 36 / 8
for refuse in (lambda: sf.beam(25.0, 60.0, 20.0), lambda: sf.column(90_000.0, 3.1), lambda: sf.design({"columns": [], "beams": []}, [], plate=(9, 9), floors=2, f2f=3.1), lambda: sf.design(frame, blocks, plate=(w, d), floors=2, f2f=10.0)):
    try:
        refuse()
    except ValueError:
        continue
    raise AssertionError("sized something nothing can carry")
assert math.isclose(sf.section("W12x16")["kg_m"], 23.8, abs_tol=0.1)
print(f"STEEL OK - {seen['homes']} apartment and {seen['grid']} open frames, {lifts_all:,} lifts; every beam lands on something already up, "
      f"no work over an undecked floor, {seen['moves']} with a crane that moves along the street, {seen['Tower crane']} with a tower crane")

"""A steel frame for a generated building: columns two storeys long, beams on the column lines, filler beams between them,
and the lightest section in the catalog that carries each one.

Pure geometry and first sizes (metres, kilonewtons, origin at the plate centre, z up from the ground floor), no IFC. It
starts from the column lines of `frame_layout`, so the steel fits the same apartments. The core and the second stair keep
their concrete walls: those brace the building, and beams that meet them bear on them.

Sizes by the load and resistance factors of AISC 360: full plastic bending with the deck bracing the top flange, web shear,
live load deflection of a 360th of the span, and column buckling between floors. Edge beams also hold the strip of floor past
the outer columns, and a girder is checked for the beams that land on it, where they land. The slab is not counted as helping,
and a girder and the beam lines beside it both count the load where they meet, so sizes lean heavy. Pipes go through holes in the
webs, kept inside the proportions of AISC Design Guide 2 (read 2026-12-31) or marked for an engineer. NOT here: braces or moment
frames, uplift, connections beyond a bolt count, camber, vibration, base plates, or fireproofing. An engineer has to design it.
"""
from __future__ import annotations

import collections
import functools
import itertools
import math
from typing import Any

import numpy as np

from .steel import W_SHAPES

IN, PSF = 0.0254, 0.04788                                  # metres; kN/m2
FY, E = 345_000.0, 200e6                                   # kN/m2
SLAB_M = 0.15                                              # 2 in. deck and 4 in. of concrete over it
DEAD, LIVE = (60 + 25 + 5) * PSF, 40 * PSF                 # slab and deck, then partitions, floors and ceilings, then steel; apartments
FACADE = 50 * PSF                                          # per m2 of outside wall: brick veneer, until the wall is chosen
FACTORED = 1.2 * DEAD + 1.6 * LIVE
FILLER = 3.05                                              # farthest the deck spans without shoring
PIERCED = 15.5                                             # inches: every beam is at least this deep, so the pipes of a floor pass through one row of holes
DEEPEST = 18.5                                             # inches; deeper beams only where nothing else works
AROUND = 0.006                                             # room round a pipe in its hole
GRAZE = 0.004                                              # a pipe has to be this far into a beam to count as hitting it
SPLICE = 1.22                                              # columns stop 48 in. over the floor, so safety cables can go on them (OSHA 1926.756(e))
DECK_BELOW = 9.14                                          # 30 ft: the farthest a decked floor may be under the work
BOLT_KN = 79.6                                             # a 3/4 in. A325 bolt in single shear
NEAR_WALL = 0.3                                            # a column line this close to a concrete wall has no column: a bracket on the wall carries it
FINISH = 0.1                                               # fireproofing and board round a column, both sides together
Pt = tuple[float, float]
Rect = tuple[float, float, float, float]


@functools.cache
def section(name: str) -> dict[str, float]:
    """Properties worked out from the plates of the shape, in metres. The fillets are left out, which is on the safe side."""
    d, bf, tf, tw = (W_SHAPES[name][k] * IN for k in ("d", "bf", "tf", "tw"))
    web = d - 2 * tf
    area = 2 * bf * tf + web * tw
    return {"d": d, "bf": bf, "area": area, "kg_m": float(name.split("x")[1]) * 1.488, "web": d * tw,
            "ix": bf * d ** 3 / 12 - (bf - tw) * web ** 3 / 12, "zx": bf * tf * (d - tf) + tw * web ** 2 / 4,
            "ry": math.sqrt((2 * tf * bf ** 3 / 12 + web * tw ** 3 / 12) / area)}


_LIGHTEST = sorted(W_SHAPES, key=lambda n: (float(n.split("x")[1]), n))
_COLUMNS = [n for n in _LIGHTEST if W_SHAPES[n]["bf"] / W_SHAPES[n]["d"] > 0.79]
_BEAMS = [n for n in _LIGHTEST if n not in _COLUMNS]


def beam(span: float, w: float, live: float) -> str:
    """The lightest beam for `w` kN/m factored and `live` kN/m of it unfactored live load."""
    m, v, need_i = w * span ** 2 / 8, w * span / 2, 5 * live * span ** 3 * 360 / (384 * E)
    fits = [n for n in _BEAMS if 0.9 * FY * (s := section(n))["zx"] >= m and 0.9 * 0.6 * FY * s["web"] >= v and s["ix"] >= need_i]
    if not fits:
        raise ValueError(f"A steel beam {span:.1f} m long is too far for the sections this carries. Bring the columns closer.")
    return next((n for n in fits if PIERCED <= W_SHAPES[n]["d"] <= DEEPEST), fits[0])


def column_kn(name: str, height: float) -> float:
    s = section(name)
    fe = math.pi ** 2 * E / (height / s["ry"]) ** 2
    return 0.9 * s["area"] * (0.658 ** (FY / fe) * FY if FY / fe <= 2.25 else 0.877 * fe)


def column(load: float, height: float) -> str:
    got = next((n for n in _COLUMNS if column_kn(n, height) >= load), None)
    if not got:
        raise ValueError(f"A steel column would carry {load:,.0f} kN, more than the heaviest section this holds. Bring the columns closer, or build fewer floors.")
    return got


def _inside(p: Pt, r: Rect, grow: float = 0.0) -> bool:
    return r[0] - grow <= p[0] <= r[2] + grow and r[1] - grow <= p[1] <= r[3] + grow


def fillers(frame: dict[str, Any], blocks: list[Rect]) -> list[tuple[float, float, float, float]]:
    """Beams from front to back between the column lines, no farther apart than the deck can span."""
    from .frame_layout import _clip
    rows = sorted({b[1] for b in frame["beams"] if b[1] == b[3] and b[0] != b[2]})
    out = []
    for y0, y1 in zip(rows, rows[1:], strict=False):
        if y1 - y0 <= FILLER:
            continue                                       # a hall: the deck spans it by itself
        reach = [v for b in frame["beams"] if b[1] == b[3] and b[1] in (y0, y1) for v in (b[0], b[2])]
        lines = {b[0] for b in frame["beams"] if b[0] == b[2] and min(b[1], b[3]) < y1 - 1e-6 and max(b[1], b[3]) > y0 + 1e-6}
        lines = sorted(lines | {min(reach), max(reach)})
        for a, b in zip(lines, lines[1:], strict=False):
            n = math.ceil((b - a) / FILLER - 1e-6)
            for k in range(1, n):
                x = round(a + (b - a) * k / n, 3)
                out += [(x, s, x, e) for s, e in _clip(y0, y1, x, 1, blocks)]
    return out


def flanges(steel: dict[str, Any]) -> list[Rect]:
    """The beams of one floor from above, as wide as their flanges. Every floor has the same ones."""
    out = []
    for q in steel["pieces"]:
        if q["kind"] != "column" and q["level"] == 1:
            half, (x0, y0, _), (x1, y1, _) = section(q["section"])["bf"] / 2, q["a"], q["b"]
            out.append((min(x0, x1), y0 - half, max(x0, x1), y0 + half) if y0 == y1 else (x0 - half, min(y0, y1), x0 + half, max(y0, y1)))
    return out


def _faults(q: dict[str, Any], at: float, wide: float, top: float, tall: float) -> list[str]:
    """Why a hole centred `at` along beam `q` needs an engineer to strengthen or move it. Empty when it can be plain."""
    s, shape = section(q["section"]), W_SHAPES[q["section"]]
    d, web, thin = s["d"], (shape["d"] - 2 * shape["tf"]) / shape["tw"], math.sqrt(29_000 / 50)
    out = []
    if min(top, d - top - tall) < 0.15 * d - 1e-6:
        out.append("too near a flange")
    if min(at, q["length_m"] - at) - wide / 2 < d:
        out.append("too near the end of the beam")
    # a slender web may only have a shorter hole
    if tall > 0.7 * d or wide / tall > (3.0 if web <= 420 / math.sqrt(50) else 2.2) or wide / tall + 6 * tall / d > 5.6 or web > 520 / math.sqrt(50) or web > 3.76 * thin:
        out.append("too long or too deep")
    if 0.9 * 0.6 * FY * (d - tall) * shape["tw"] * IN < q["load_kn"]:
        out.append("too little web left")
    return out


def pierce(steel: dict[str, Any], runs: list[dict[str, Any]], boxes: list[list[float]]) -> dict[str, Any]:
    """Cut the holes that `runs` need. `boxes` is the space each run fills (low x, y, z, then high). Each beam gets its
    `holes`; what no hole can let through, because it runs along a beam, drops through one or cuts a flange, is a clash."""
    holes, through, clash = 0, set(), set()
    faults: collections.Counter = collections.Counter()
    b = np.array(boxes) if boxes else np.zeros((0, 6))
    for q in steel["pieces"]:
        if q["kind"] == "column":
            continue
        q["holes"] = []
        s, along = section(q["section"]), 0 if q["a"][1] == q["b"][1] else 1
        half = [s["bf"] / 2, s["bf"] / 2, s["d"] / 2]
        half[along] = 0.0
        low, high = [min(q["a"][k], q["b"][k]) - half[k] for k in range(3)], [max(q["a"][k], q["b"][k]) + half[k] for k in range(3)]
        tf, cuts = W_SHAPES[q["section"]]["tf"] * IN, []
        for i in np.flatnonzero(np.all(b[:, :3] + GRAZE < high, axis=1) & np.all(b[:, 3:] - GRAZE > low, axis=1)):
            r, x = runs[i], boxes[i]
            top, bottom = high[2] - x[5] - AROUND, high[2] - x[2] + AROUND
            if abs(r["a"][1 - along] - r["b"][1 - along]) < 1e-6 or top < tf or bottom > s["d"] - tf:
                clash.add(int(i))
                continue
            through.add(int(i))
            cuts.append([x[along] - AROUND - low[along], x[along + 3] + AROUND - low[along], top, bottom, {r["kind"]}])
        # holes closer than the longer of them is long act as one, so they are cut as one
        cuts.sort(key=lambda c: c[:4])
        done = False
        while not done:
            done = True
            for i, j in itertools.combinations(range(len(cuts)), 2):
                c, e = cuts[i], cuts[j]
                if max(c[0], e[0]) - min(c[1], e[1]) < max(c[1] - c[0], e[1] - e[0]):
                    cuts[i] = [min(c[0], e[0]), max(c[1], e[1]), min(c[2], e[2]), max(c[3], e[3]), c[4] | e[4]]
                    del cuts[j]
                    done = False
                    break
        for x0, x1, top, bottom, kinds in cuts:
            why = _faults(q, (x0 + x1) / 2, x1 - x0, top, bottom - top)
            faults.update(why)
            q["holes"].append({"at": round((x0 + x1) / 2, 3), "wide": round(x1 - x0, 3), "top": round(top, 3), "tall": round(bottom - top, 3), "for": sorted(kinds), "why": why})
        holes += len(cuts)
    beams = [q for q in steel["pieces"] if q.get("holes")]
    return {"holes": holes, "beams": len(beams), "strengthen": sum(bool(h["why"]) for q in beams for h in q["holes"]), "why": dict(faults), "through": len(through - clash), "clash": len(clash)}


def even_load(span: float, even: float, points: list[tuple[float, float]]) -> float:
    """The even load (kN/m) that asks as much of a beam, in bending and at its ends, as `even` with `points` on top of it.
    A point is (metres from one end, kN)."""
    left = even * span / 2 + sum(p * (span - a) / span for a, p in points)
    right = even * span + sum(p for _, p in points) - left

    def bending(x: float) -> float:
        return left * x - even * x * x / 2 - sum(p * (x - a) for a, p in points if a < x)
    # bending peaks under a point load, or where the shear passes through zero between two of them
    peaks = [a for a, _ in points]
    if even > 0:
        peaks += [x for k in range(len(points) + 1) if 0 < (x := (left - sum(p for _, p in sorted(points)[:k])) / even) < span]
    return max(8 * max(map(bending, peaks), default=0.0) / span ** 2, 2 * max(left, right) / span)


def design(frame: dict[str, Any], blocks: list[Rect], *, plate: tuple[float, float], floors: int, f2f: float,
           ground_extra: float = 0.0) -> dict[str, Any]:
    """Every piece of the frame. `frame` has the columns and column-line beams of `frame_layout`, `blocks` are the plan
    rectangles of the concrete core and stairs, `plate` is how wide and deep the floor is, and `ground_extra` how much taller the ground storey is than the others."""
    def level_z(n: int) -> float:
        return n * f2f + (ground_extra if n else 0.0)
    first = f2f + max(0.0, ground_extra)
    posts = [tuple(c) for c in frame["columns"]]
    if not posts or not frame["beams"]:
        raise ValueError("A steel frame needs columns.")
    if first > DECK_BELOW:
        raise ValueError("Floors over 30 ft apart need a deck partway up while the steel goes in, which this does not plan. Bring the floors closer.")
    lines = [tuple(b) for b in frame["beams"]]
    girders = [b for b in lines if b[1] == b[3]]
    across = [b for b in lines if b[1] != b[3]]
    extra = fillers(frame, blocks)
    rows = sorted({b[1] for b in girders})
    xs = [p[0] for p in posts]
    front, back, left, right = min(rows), max(rows), min(xs), max(xs)
    past_x, past_y = max(0.0, plate[0] / 2 - right), max(0.0, plate[1] / 2 - back)      # floor outside the outer column lines

    def holds(p: Pt, me: tuple) -> tuple[str, Any]:
        """What the end of a beam rests on: a column, another beam or a concrete wall."""
        for c in posts:
            if abs(c[0] - p[0]) < 0.02 and abs(c[1] - p[1]) < 0.02:
                return "column", c
        if any(_inside(p, r, NEAR_WALL) for r in blocks):
            return "wall", None
        for b in girders if me[1] != me[3] else across:
            if b is not me and _inside(p, (min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])), 0.02):
                return "beam", b
        return "nothing", None

    def spread(x: float, y0: float, y1: float) -> float:
        """Half the way to the next beam on each side, for a beam at `x` running from y0 to y1."""
        mid = (y0 + y1) / 2
        near = [b[0] for b in [*across, *extra] if min(b[1], b[3]) < mid < max(b[1], b[3])]
        below, above = [v for v in near if v < x - 1e-6], [v for v in near if v > x + 1e-6]
        return min(FILLER, ((x - max(below)) if below else 0.0) / 2 + ((min(above) - x) if above else 0.0) / 2)
    parts = []

    def add(kind: str, b: tuple, w: float, live: float) -> None:
        span = abs(b[2] - b[0]) + abs(b[3] - b[1])
        parts.append({"kind": kind, "line": b, "span": span, "section": beam(span, w, live), "end_kn": w * span / 2, "on": [holds((b[0], b[1]), b), holds((b[2], b[3]), b)],
                      "bolts": 2 * max(2, math.ceil(w * span / 2 / BOLT_KN))})
    lands: list[tuple[float, float, float, float]] = []             # x, low y, high y and what each end of a beam puts on a girder
    for kind, group in (("beam", across), ("filler", extra)):
        for b in group:
            (y0, y1), edge = sorted((b[1], b[3])), abs(b[0] - left) < 0.02 or abs(b[0] - right) < 0.02
            width = spread(b[0], y0, y1) + (past_x if edge else 0.0)
            w = FACTORED * width + (1.2 * FACADE * f2f if edge else 0.0)
            lands.append((b[0], y0, y1, w * (y1 - y0) / 2))
            add(kind, b, w, LIVE * width)
    for b in girders:
        (x0, x1), y, at = sorted((b[0], b[2])), b[1], rows.index(b[1])
        edge = y in (front, back)
        strip, wall = past_y if edge else 0.0, 1.2 * FACADE * f2f if edge else 0.0
        width, straight, points = strip, strip, []
        for other in rows[max(0, at - 1):at] + rows[at + 1:at + 2]:
            gap = abs(other - y)
            width += gap / 2
            if gap <= FILLER:
                straight += gap / 2                                # a hall: its deck lies right on the girder
            else:
                points += [(x - x0, kn) for x, low, high, kn in lands if x0 + 0.02 < x < x1 - 0.02 and abs((low if other > y else high) - y) < 0.02]
        spread_out = FACTORED * width + wall
        w = max(spread_out, even_load(x1 - x0, FACTORED * straight + wall, points))
        add("girder", b, w, LIVE * width * w / spread_out)
    parts.sort(key=lambda p: ("girder", "beam", "filler").index(p["kind"]))
    per_floor: dict[Pt, float] = collections.defaultdict(float)
    for p in parts:
        for what, c in p["on"]:
            if what == "column":
                per_floor[c] += p["end_kn"]

    tall = 2 if first + f2f <= DECK_BELOW else 1                     # a decked floor within two storeys or 30 ft below the work (OSHA 1926.754(b)(3))
    tiers = [(k, min(floors, k + tall)) for k in range(0, floors, tall)]
    pieces: list[dict[str, Any]] = []
    for t, (low, high) in enumerate(tiers):
        for c in posts:
            load = per_floor[c] * (floors - low)
            name = column(load, f2f if low else first)
            z0, z1 = (level_z(low) + SLAB_M + SPLICE if low else 0.0), (level_z(high) + SLAB_M + SPLICE if high < floors else level_z(floors))
            pieces.append({"kind": "column", "section": name, "a": (*c, round(z0, 3)), "b": (*c, round(z1, 3)), "tier": t, "level": low, "load_kn": round(load), "bolts": 8 if low else 0,
                           "rods": 0 if low else 4, "on": []})
        for level in range(low + 1, high + 1):
            for p in parts:
                b, z = p["line"], round(level_z(level) - section(p["section"])["d"] / 2, 3)
                pieces.append({"kind": p["kind"], "section": p["section"], "a": (b[0], b[1], z), "b": (b[2], b[3], z), "tier": t, "level": level, "load_kn": round(p["end_kn"]), "bolts": p["bolts"],
                               "rods": 0, "on": p["on"]})
    letters = {"column": "C", "girder": "G", "beam": "B", "filler": "F"}
    count: collections.Counter = collections.Counter()
    for q in pieces:
        count[q["kind"]] += 1
        q["mark"] = f"{letters[q['kind']]}{count[q['kind']]}"
        q["length_m"] = round(math.dist(q["a"], q["b"]), 3)
        q["kg"] = round(section(q["section"])["kg_m"] * q["length_m"], 1)
    return {"pieces": pieces, "tiers": tiers, "blocks": [list(b) for b in blocks], "f2f": f2f, "ground_extra": ground_extra, "floors": floors, "count": dict(count),
            "tons": round(sum(q["kg"] for q in pieces) / 907.2, 1), "bolts": sum(q["bolts"] for q in pieces), "rods": sum(q["rods"] for q in pieces),
            "deepest_m": max(section(p["section"])["d"] for p in parts), "column_m": max(max(section(q["section"])["d"], section(q["section"])["bf"]) for q in pieces if q["kind"] == "column"),
            "longest_m": max(q["length_m"] for q in pieces)}

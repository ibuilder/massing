"""The order a steel frame goes up in: which piece is lifted when, from where, how heavy and how far out.

Pure planning over `steel_frame.design` and the crane of `site_logistics.plan` (metres, kilograms, working days), no IFC.

How it orders the work. The frame is cut into zones along the street. Work starts beside the concrete core, whose walls
brace the first zone, and goes outward, so each zone ties back to one that is already standing. Columns are two storeys
long, so the crane goes round the zones once for every two floors. In a zone the columns go first, then each floor from
the bottom: a beam is lifted only when what it rests on is up. A zone gets its next two floors only after its last two are
bolted and decked. A crane in the street parks in front of the zone it is working on.

Assumed: 30 lifts a day for one crew and one crane (published averages run from 25 to 40), 400 m2 of deck a day, one day to
plumb and bolt a zone first, one piece to a lift, and 18 t to a truck.

OSHA 29 CFR 1926 subpart R, read 2026-12-31: a decked floor within two storeys or 30 ft under the work and no more than eight
storeys from the last concrete floor (754); two bolts at each end before the crane lets go, and columns 48 in. over the floor
at the edge (756); written notice that the concrete reached 75% of its strength (752); at most five pieces to a lift (753).
"""
from __future__ import annotations

import collections
import math
from typing import Any

from .site_logistics import CRANE_W, RIGGING_T, boom

LIFTS_A_DAY, DECK_M2_A_DAY, BOLT_DAYS, TRUCK_KG, TRUCK_M = 30, 400.0, 1.0, 18_000.0, 12.2
ZONE_LIFTS = 45                                            # about a day and a half: enough to plumb and bolt as one
DECK_KG_M2, BUNDLE_KG = 11.0, 1500.0                       # 20 gauge deck, in bundles light enough to land on the beams
POUR_WITHIN = 8


def zones(frame: dict[str, Any]) -> list[tuple[float, float]]:
    """Where the building is cut, left to right, always between two column lines."""
    lines = sorted({q["a"][0] for q in frame["pieces"] if q["kind"] == "column"})
    first = [q for q in frame["pieces"] if q["tier"] == 0]
    want = max(1, min(len(lines) - 1, round(len(first) / ZONE_LIFTS)))
    cuts = [lines[0]]
    for k in range(1, want):
        aim = lines[0] + (lines[-1] - lines[0]) * k / want
        x = min(lines, key=lambda v: abs(v - aim))
        if x > cuts[-1] + 1.5 and x < lines[-1] - 1.5:
            cuts.append(x)
    cuts.append(lines[-1])
    return list(zip(cuts, cuts[1:], strict=False))


def _order(cut: list[tuple[float, float]], blocks: list[list[float]]) -> list[int]:
    """Zones in the order they go up: the one with the most of the core in it, then always the nearest that touches one already up."""
    core = max(blocks, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), default=None)
    at = (core[0] + core[2]) / 2 if core else cut[0][0]
    first = min(range(len(cut)), key=lambda i: (max(cut[i][0] - at, at - cut[i][1], 0.0), i))
    out = [first]
    while len(out) < len(cut):
        out.append(min((i for i in range(len(cut)) if i not in out and any(abs(i - j) == 1 for j in out)), key=lambda i: (abs((cut[i][0] + cut[i][1]) / 2 - at), i)))
    return out


def _key(line: tuple, level: int) -> tuple:
    return (*line, level)


def plan(frame: dict[str, Any], *, crane: dict[str, Any], lot: list[float], bldg: list[float]) -> dict[str, Any]:
    """The lifts in order. `lot` and `bldg` are plan rectangles, with the street in front."""
    cut = zones(frame)
    order = _order(cut, frame["blocks"])
    rank = {z: k for k, z in enumerate(order)}
    pieces = frame["pieces"]

    def zone_of(x0: float, x1: float) -> int:
        """The first zone, in the order they go up, that a place on a cut belongs to; a beam goes with the last of its two ends."""
        def at(x: float) -> int:
            return min((rank[i] for i, (a, b) in enumerate(cut) if a - 0.05 <= x <= b + 0.05), default=0 if x < cut[0][0] else rank[len(cut) - 1])
        middle = at((x0 + x1) / 2)
        return order[max(at(x0), at(x1), middle)]

    street = bool(crane["on_street"])
    spots = {}
    for i, (a, b) in enumerate(cut):
        low, high = lot[0] + CRANE_W / 2, lot[2] - CRANE_W / 2
        x = min(max((a + b) / 2, low), high) if low < high else (lot[0] + lot[2]) / 2
        spots[i] = [round(x, 2), crane["at"][1]] if street else [round(v, 2) for v in crane["at"]]

    # --- a zone and tier at a time, in an order where everything has something to stand on
    groups: dict[tuple[int, int], list[dict[str, Any]]] = collections.defaultdict(list)
    for q in pieces:
        groups[q["tier"], rank[zone_of(q["a"][0], q["b"][0])]].append(q)
    posts: dict[tuple, int] = collections.defaultdict(int)
    set_: set[tuple] = set()
    lifts: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    day, ready = 0.0, {}
    area = (bldg[2] - bldg[0]) * (bldg[3] - bldg[1])
    whole = cut[-1][1] - cut[0][0]
    left = {k: list(v) for k, v in groups.items()}
    for t, (low, high) in enumerate(frame["tiers"]):
        for k, z in enumerate(order):
            todo = left.get((t, k), [])
            if not todo:
                continue
            spot = spots[z]

            def reach(q: dict[str, Any], spot: list[float] = spot) -> float:
                return math.hypot((q["a"][0] + q["b"][0]) / 2 - spot[0], (q["a"][1] + q["b"][1]) / 2 - spot[1])
            # columns, then floor by floor; the farthest first, so the hook does not pass over what was just set
            rung = {"column": 0, "girder": 1, "beam": 2, "filler": 3}
            todo.sort(key=lambda q: (0 if q["kind"] == "column" else q["level"], rung[q["kind"]], -round(reach(q), 1), q["mark"]))
            made = []
            while todo:
                q = next((q for q in todo if q["kind"] == "column" and posts[q["a"][:2]] == q["tier"] or q["kind"] != "column" and all(
                    what == "wall" or what == "column" and posts[c] > q["tier"] or what == "beam" and _key(c, q["level"]) in set_ for what, c in q["on"])), None)
                if q is None:                              # it leans on a zone that comes later: it goes up with that one
                    later = next((j for j in range(k + 1, len(order)) if (t, j) in left), None)
                    if later is None:
                        raise ValueError("Part of the steel frame has nothing to rest on.")
                    left[t, later].extend(todo)
                    break
                todo.remove(q)
                if q["kind"] == "column":
                    posts[q["a"][:2]] += 1
                else:
                    set_.add(_key((q["a"][0], q["a"][1], q["b"][0], q["b"][1]), q["level"]))
                made.append(q)
            share = (cut[z][1] - cut[z][0]) / whole * area
            bundles = (high - low) * math.ceil(share * DECK_KG_M2 / BUNDLE_KG)
            start = max(day, ready.get(z, 0.0))
            waited = start - day
            day = start
            radius = 0.0
            for q in made:
                far = reach(q)
                radius = max(radius, far)
                lifts.append({"n": len(lifts) + 1, "mark": q["mark"], "kind": q["kind"], "section": q["section"], "kg": q["kg"], "length_m": q["length_m"], "level": q["level"], "tier": t, "zone": k + 1,
                              "day": int(day + 1e-9) + 1, "radius_m": round(far, 1), "bolts": q["bolts"], "a": q["a"], "b": q["b"], "step": len(steps) + 1})
                day += 1 / LIFTS_A_DAY
            day += bundles / LIFTS_A_DAY
            ready[z] = day + BOLT_DAYS + share * (high - low) / DECK_M2_A_DAY
            top = max(max(q["a"][2], q["b"][2]) for q in made) if made else high * frame["f2f"] + frame.get("ground_extra", 0.0)
            near = max(1.0, bldg[1] - spot[1]) if street else radius
            need = boom(radius, top, near, bldg[3] - spot[1])
            steps.append({"n": len(steps) + 1, "tier": t + 1, "levels": [low + 1, high], "zone": k + 1, "x": [round(v, 2) for v in cut[z]], "spot": spot, "pieces": len(made), "bundles": bundles,
                          "kg": round(sum(q["kg"] for q in made)), "bolts": sum(q["bolts"] for q in made), "start": round(start, 2), "end": round(day, 2), "decked": round(ready[z], 2),
                          "waited": round(waited, 2), "radius_m": round(radius, 1), "top_m": round(top, 1), "boom_m": round(need["length_m"], 1)})
    # --- trucks, loaded so that what comes off first is lifted first
    trucks, load, on = [], 0.0, 0
    for n in lifts:
        if load + n["kg"] > TRUCK_KG and on:
            trucks.append(on)
            load, on = 0.0, 0
        load, on = load + n["kg"], on + 1
        n["truck"] = len(trucks) + 1
    trucks.append(on)
    first_day = {}
    for n in lifts:
        first_day.setdefault(n["truck"], n["day"])
    a_day = collections.Counter(first_day.values())
    worst = max(lifts, key=lambda n: (n["kg"] / 1000 + RIGGING_T) * n["radius_m"])
    heavy, far = max(lifts, key=lambda n: n["kg"]), max(lifts, key=lambda n: n["radius_m"])
    moment = (worst["kg"] / 1000 + RIGGING_T) * worst["radius_m"]
    deck = (BUNDLE_KG / 1000 + RIGGING_T) * max(s["radius_m"] for s in steps)
    return {"lifts": lifts, "steps": steps, "zones": [[round(v, 2) for v in cut[z]] for z in order], "spots": [spots[z] for z in order], "days": math.ceil(max(s["decked"] for s in steps) - 1e-9),
            "lift_days": math.ceil(day - 1e-9), "waited": round(sum(s["waited"] for s in steps), 1), "trucks": len(trucks), "deck_trucks": math.ceil(sum(s["bundles"] for s in steps) * BUNDLE_KG / TRUCK_KG), "trucks_a_day": max(a_day.values()), "long": sum(n["length_m"] > TRUCK_M for n in lifts),
            "heaviest": heavy, "farthest": far, "hardest": worst, "hardest_tm": round(moment, 1), "crane": {**crane, "moves": street and len({tuple(s) for s in spots.values()}) > 1},
            "enough": max(moment, deck) <= crane["moment_tm"] + 1e-6 and (crane["type"] != "Truck crane" or max(s["boom_m"] for s in steps) <= crane["boom_m"] + 0.5),
            "pour_by": [[n - POUR_WITHIN, n] for n in range(POUR_WITHIN + 1, frame["floors"] + 1)]}

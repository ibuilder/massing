"""Pipes, sprinklers, ducts and feeders of a planned apartment building, from the street to every bath and kitchen.

Pure geometry (metres, origin at the plate centre, +y = rear, z up from the ground floor), no IFC. It takes the floor
plans with their rooms, and returns straight `runs` and `gear`, which the model writer draws and the notes count. Every
apartment is all-electric, with its own water heater, heat pump and ventilator, and an outdoor unit on the roof.

How it routes. Each system has a height of its own below the slab, so two systems cross without touching. Within one
system, paths that share a line become one pipe, sized for what flows through it. Nothing passes through a stair or an
elevator shaft. Drains fall straight down where the bath below lines up, and step across under the slab where it does not.

First sizes for a study. NOT here: fittings, valves, vents, slopes, chases in the walls, lights, outlets and wiring,
pressure and heat-loss calculations. An engineer has to design it.

Under steel beams the pipes and air ducts keep to the middle of the beam's height, where a hole may be cut, and the wide
ducts and drains go below it. Nothing stands under a beam or runs along one if it can stand beside it.

Read 2026-12-30: NYC Plumbing Code tables 709.1, 710.1 and appendix E; sprinklers at most 15 ft and 200 sq ft apart with
the light-hazard pipe schedule of NFPA 13; NYC Mechanical Code table 403.3 (20 cfm from a bath, 25 from a kitchen).
"""
from __future__ import annotations

import collections
import functools
import itertools
import math
from collections.abc import Iterable
from typing import Any

import numpy as np

from . import floor_layout
from .floor_layout import EXT_WALL, PARTITION
from .site_services import (
    BATH_DFU,
    BATH_WSFU,
    FASTEST,
    GPM_PER_IN2_FPS,
    KITCHEN_DFU,
    KITCHEN_WSFU,
    WASHER_DFU,
    WASHER_WSFU,
    _demand,
)

IN, FT = 0.0254, 0.3048
Pt = tuple[float, float]
Rect = tuple[float, float, float, float]

#: kind -> (what it is called, metres from the slab above down to its centre line)
KINDS: dict[str, tuple[str, float]] = {
    "fire": ("Sprinkler pipes", 0.04), "power": ("Electric feeders", 0.085), "refrigerant": ("Heat pump lines", 0.125), "cold": ("Cold water", 0.165),
    "hot": ("Hot water", 0.205), "air": ("Fresh air and exhaust", 0.285), "supply": ("Heating and cooling ducts", 0.415), "drain": ("Drains", 0.54)}
#: how each system is coloured, in the model, on the sheets and on the start page
COLORS = {"drain": "#4f5d2f", "cold": "#1769aa", "hot": "#c1440e", "fire": "#c1121f", "supply": "#2c7a5b", "air": "#6aa9c9", "refrigerant": "#8a5a9e", "power": "#b8860b"}
#: the same, below a steel floor: from 0.15 to 0.85 of the height of a 16 in. beam for what goes through it, and the rest under it
UNDER_STEEL = {"fire": 0.085, "power": 0.134, "hot": 0.152, "refrigerant": 0.171, "cold": 0.196, "air": 0.27, "supply": 0.457, "drain": 0.54}
STEEL_DUCT_H = 0.10
DUCT_H = 0.125                                             # supply ducts are this flat, and as wide as the air needs
SPACING, PER_HEAD_M2, OFF_WALL = 15 * FT, 200 * FT * FT, 0.15
HEADS = ((2, 1.0), (3, 1.25), (5, 1.5), (10, 2.0), (30, 2.5), (60, 3.0), (100, 3.5), (275, 4.0))      # (most sprinklers, inches)
STACKS_LOW = ((48, 3.0), (240, 4.0), (540, 5.0), (960, 6.0))              # up to three floors above: (most drainage units, inches)
STACKS_TALL = ((72, 3.0), (500, 4.0), (1100, 5.0), (1900, 6.0))
BRANCHES = ((20, 3.0), (160, 4.0), (360, 5.0), (620, 6.0))
WATER = (0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 6.0)
BATH_CFM, KITCHEN_CFM, CFM_SF, DUCT_FPM = 20, 25, 0.6, 700.0      # conditioned air for a new, well insulated apartment: assumed
ROOF_UNIT, ROOF_STEP = (0.95, 0.4), (1.6, 1.2)
CEILING, CEILING_LOW = 8 * FT, 7 * FT                      # habitable rooms, and halls and baths
UNDER_SLAB = 0.45
HUNG = 1.0                                                 # what is less than this below a ceiling hangs from it


def _rect(r: dict[str, Any], grow: float = 0.0) -> Rect:
    return (r["cx"] - r["w"] / 2 - grow, r["cy"] - r["d"] / 2 - grow, r["cx"] + r["w"] / 2 + grow, r["cy"] + r["d"] / 2 + grow)


def _size(load: float, table: Iterable[tuple[float, float]]) -> float:
    last = 0.0
    for most, last in table:
        if load <= most:
            return last
    return last


def stack_in(dfu: float, above: float) -> float:
    """A stack's size; 4 in. is the least drawn, because every one of these carries a toilet or stands under one."""
    return max(4.0, _size(dfu, STACKS_TALL if above > 3 else STACKS_LOW))


def water_in(wsfu: float) -> float:
    gpm = _demand(wsfu)
    return next((d for d in WATER if GPM_PER_IN2_FPS * d * d * FASTEST >= gpm), WATER[-1])


# --- paths -----------------------------------------------------------------------
def _hits(a: Pt, b: Pt, r: Rect) -> bool:
    e = 1e-6
    return max(a[0], b[0]) > r[0] + e and min(a[0], b[0]) < r[2] - e and max(a[1], b[1]) > r[1] + e and min(a[1], b[1]) < r[3] - e


def _along(a: Pt, b: Pt, strips: Iterable[Rect]) -> float:
    """How much of the straight line from `a` to `b` runs lengthwise under a beam."""
    way = 0 if abs(a[0] - b[0]) > abs(a[1] - b[1]) else 1
    low, high, at = min(a[way], b[way]), max(a[way], b[way]), a[1 - way]
    return sum(max(0.0, min(high, r[2 + way]) - max(low, r[way])) for r in strips
               if (r[2 + way] - r[way] > r[3 - way] - r[1 - way]) and r[1 - way] < at < r[3 - way])


def beside(p: Pt, strips: Iterable[Rect], within: Rect | None = None, room: float = 0.0) -> Pt:
    """The place nearest `p` that no beam is over, `room` from its edge, and inside `within`."""
    strips = [(r[0] - room, r[1] - room, r[2] + room, r[3] + room) for r in strips]

    def over(q: Pt) -> bool:
        return any(r[0] + 1e-6 < q[0] < r[2] - 1e-6 and r[1] + 1e-6 < q[1] < r[3] - 1e-6 for r in strips)
    if not over(p):
        return p
    near = [r for r in strips if r[0] - 1 < p[0] < r[2] + 1 and r[1] - 1 < p[1] < r[3] + 1]
    xs, ys = [p[0], *(v for r in near for v in (r[0], r[2]))], [p[1], *(v for r in near for v in (r[1], r[3]))]
    free = [q for q in itertools.product(xs, ys) if not over(q) and (within is None or within[0] <= q[0] <= within[2] and within[1] <= q[1] <= within[3])]
    x, y = min(free or [p], key=lambda q: (round(math.dist(p, q), 4), q))
    return round(x, 3), round(y, 3)


def route(a: Pt, b: Pt, blocks: list[Rect], strips: list[Rect] | None = None) -> list[Pt]:
    x0, y0, x1, y1 = min(a[0], b[0]) - 1, min(a[1], b[1]) - 1, max(a[0], b[0]) + 1, max(a[1], b[1]) + 1
    return list(_route(a, b, tuple(blocks), tuple(r for r in strips or () if r[0] < x1 and r[2] > x0 and r[1] < y1 and r[3] > y0)))


@functools.lru_cache(maxsize=20_000)
def _route(a: Pt, b: Pt, blocks: tuple[Rect, ...], strips: tuple[Rect, ...] = ()) -> tuple[Pt, ...]:
    """The shortest square path from `a` to `b` that crosses no block, with as few turns as it can. `a` or `b` may
    themselves stand in a block (a riser in the core), which then does not count. It crosses `strips`, the beams
    overhead, but goes a long way round before it runs along one."""
    solid = [r for r in blocks if not any(r[0] < p[0] < r[2] and r[1] < p[1] < r[3] for p in (a, b))]
    best = _cheapest(a, b, solid, (), ())
    if best and strips and any(_along(p, q, strips) for p, q in itertools.pairwise(best)):
        best = _cheapest(a, b, solid, strips, [r for r in strips if r[3] - r[1] > r[2] - r[0]])
    return tuple(best or (a, (a[0], b[1]), b))


def _cheapest(a: Pt, b: Pt, solid: list[Rect], strips: tuple[Rect, ...], upright: Iterable[Rect]) -> list[Pt] | None:
    level = [r for r in strips if r not in upright]
    xs = sorted({a[0], b[0], *(v for r in solid for v in (r[0] - 0.15, r[2] + 0.15)), *(v for r in upright for v in (r[0], r[2]))})
    ys = sorted({a[1], b[1], *(v for r in solid for v in (r[1] - 0.15, r[3] + 0.15)), *(v for r in level for v in (r[1], r[3]))})
    tries = [[a, (a[0], b[1]), b], [a, (b[0], a[1]), b], *([a, (x, a[1]), (x, b[1]), b] for x in xs), *([a, (a[0], y), (b[0], y), b] for y in ys),
             *([a, (x, a[1]), (x, y), (b[0], y), b] for x in xs for y in ys), *([a, (a[0], y), (x, y), (x, b[1]), b] for x in xs for y in ys)]
    paths = []
    for t in tries:
        path = [t[0]]
        for p in t[1:]:
            if abs(p[0] - path[-1][0]) + abs(p[1] - path[-1][1]) > 1e-6:
                path.append(p)
        long = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) + (3 * _along(p, q, strips) if strips else 0.0) for p, q in itertools.pairwise(path))
        paths.append((round(long, 4), len(path), path))
    # cheapest first, so the first one that clears every block is the answer
    paths.sort(key=lambda c: c[:2])
    return next((path for _, _, path in paths if not any(_hits(p, q, r) for p, q in itertools.pairwise(path) for r in solid)), None)


def short(path: list[Pt], gap: float, strips: list[Rect] | None = None) -> list[Pt]:
    """The path, ending `gap` before its last point: a water pipe stops beside a drain, not in it. It stops up to 16 in.
    sooner where that would drop it through a beam."""
    ends = [_short(path, gap + k * 0.04) for k in range(11 if strips else 1)]
    return next((p for p in ends if beside(p[-1], strips or []) == p[-1]), ends[0])


def _short(path: list[Pt], gap: float) -> list[Pt]:
    path = list(path)
    while len(path) > 1:
        (x0, y0), (x1, y1) = path[-2:]
        long = math.dist(path[-2], path[-1])
        if long > gap + 1e-6:
            return [*path[:-1], (round(x1 + (x0 - x1) * gap / long, 3), round(y1 + (y0 - y1) * gap / long, 3))]
        path.pop()
    return path


def merge(paths: list[tuple[list[Pt], float]]) -> list[tuple[Pt, Pt, float]]:
    """Paths of one system on one level, as pipes: where they share a line they are one pipe that carries all of them.
    Each result is (from, to, load), split only where the load changes."""
    lines: dict[tuple[int, float], list[tuple[float, float, int]]] = collections.defaultdict(list)
    for k, (path, _) in enumerate(paths):
        for p, q in zip(path, path[1:], strict=False):
            axis = 0 if abs(q[0] - p[0]) > abs(q[1] - p[1]) else 1
            lines[axis, round(p[1 - axis], 3)].append((*sorted((round(p[axis], 3), round(q[axis], 3))), k))
    out = []
    for (axis, at), parts in sorted(lines.items()):
        stops = sorted({v for a, b, _ in parts for v in (a, b)})
        kept: list[list[float]] = []
        for a, b in zip(stops, stops[1:], strict=False):
            load = sum(paths[k][1] for k in {k for lo, hi, k in parts if lo <= a and hi >= b})      # a path that doubles back counts once
            if load <= 0:
                continue
            if kept and kept[-1][1] == a and abs(kept[-1][2] - load) < 1e-9:
                kept[-1][1] = b
            else:
                kept.append([a, b, load])
        out += [((a, at), (b, at), load) if axis == 0 else ((at, a), (at, b), load) for a, b, load in kept]
    return out


# --- what an apartment needs -------------------------------------------------------
def _meet(a: Rect, b: Rect) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1e-6 and min(a[3], b[3]) - max(a[1], b[1]) > 1e-6


def _by_wall(room: Rect, want: Pt, solid: list[Rect]) -> Pt:
    """The place along a room's walls nearest `want` where a pipe can stand clear of `solid`."""
    x0, y0, x1, y1 = (room[0] + 0.1, room[1] + 0.1, room[2] - 0.1, room[3] - 0.1)
    spots = [(x0 + (x1 - x0) * k / 24, y) for k in range(25) for y in (y0, y1)] + [(x, y0 + (y1 - y0) * k / 24) for k in range(25) for x in (x0, x1)]
    free = [p for p in spots if not any(_meet((p[0] - 0.08, p[1] - 0.08, p[0] + 0.08, p[1] + 0.08), r) for r in solid)]
    x, y = min(free or spots, key=lambda p: (round(math.dist(p, want), 3), p))
    return round(x, 3), round(y, 3)


def _panel_spot(parts: list[Rect], way: Pt, doorways: list[Pt], columns: list[Rect]) -> tuple[Pt, bool]:
    """Where an electric panel hangs: on the wall nearest the front door that no door opens through, in the first room
    that has one. Also whether it faces sideways (along x)."""
    for x0, y0, x1, y1 in parts:
        spots = [((x0 + (x1 - x0) * k / 12, y), False) for k in range(1, 12) for y in (y0 + 0.06, y1 - 0.06)]
        spots += [((x, y0 + (y1 - y0) * k / 12), True) for k in range(1, 12) for x in (x0 + 0.06, x1 - 0.06)]
        free = [s for s in spots if all(math.dist(s[0], q) > 0.75 for q in doorways)
                and not any(_meet((s[0][0] - 0.2, s[0][1] - 0.2, s[0][0] + 0.2, s[0][1] + 0.2), c) for c in columns)]
        if free:
            (x, y), turn = min(free, key=lambda s: (round(math.dist(s[0], way), 3), s))
            return (round(x, 3), round(y, 3)), turn
    return way, False


def _homes(plan: dict[str, Any], columns: list[Rect], strips: list[Rect] | None = None) -> list[dict[str, Any]]:
    """Each apartment's wet places (x, y, drainage units, supply units, where its exhaust grille goes), its rooms, the
    point just inside its door, and where the panel and the two ceiling units go beside it. All of it keeps out from under
    `strips`, the beams overhead."""
    strips = strips or []
    solid = [*columns, *((r[0] - 0.02, r[1] - 0.02, r[2] + 0.02, r[3] + 0.02) for r in strips)]
    out = []
    for i, u in enumerate(plan["units"]):
        d = next(d for d in plan["doors"] if d["unit"] == i + 1)
        x0, y0, x1, y1 = _rect(u)
        parts = [(b[2], b[0], b[3], b[1]) for b in u.get("bands") or ()] or [(x0, y0, x1, y1)]
        rooms = (u.get("rooms") or {}).get("rooms", [])
        inside = [p for r in rooms for p in r["parts"]] or parts
        # just inside the door, whichever side of its wall the apartment is on
        w = plan["walls"][d["wall"]]
        step = PARTITION / 2 + 0.35
        sides = [(d["x"] + step, d["y"]), (d["x"] - step, d["y"])] if w[0] == w[2] else [(d["x"], d["y"] + step), (d["x"], d["y"] - step)]
        way = next((p for p in sides if any(r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3] for r in inside)), sides[0])
        along = (0.0, 1.0) if w[0] == w[2] else (1.0, 0.0)
        mine_at = next((r for r in inside if r[0] <= way[0] <= r[2] and r[1] <= way[1] <= r[3]), inside[0])

        way = beside(way, strips, mine_at)

        def by_door(k: float, way: Pt = way, along: Pt = along, r: Rect = mine_at) -> Pt:
            """A point `k` along the wall from the door, kept in the room the door opens into."""
            return (min(max(way[0] + along[0] * k, r[0] + 0.3), r[2] - 0.3), min(max(way[1] + along[1] * k, r[1] + 0.3), r[3] - 0.3))
        room_after = max((1, -1), key=lambda s: math.dist(by_door(s * 2.0), way))
        doorways = [(d["x"], d["y"]), *((q["x"], q["y"]) for q in (u.get("rooms") or {}).get("doors", []))]
        panel, turn = _panel_spot([mine_at, *inside], way, doorways, solid)
        wet: list[tuple[float, float, float, float, Pt]] = []
        fixtures = (u.get("rooms") or {}).get("fixtures", [])
        for r in rooms:
            if r["name"] == "Bath":
                box = tuple(r["rect"])
                mine = [f for f in fixtures if _meet(tuple(f["rect"]), box)]
                pan = next((f["rect"] for f in mine if f["name"] == "Toilet"), box)
                at = _by_wall(box, ((pan[0] + pan[2]) / 2, (pan[1] + pan[3]) / 2), [*(tuple(f["rect"]) for f in mine), *solid])
                wet.append((*at, BATH_DFU, BATH_WSFU, beside(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), strips, box, 0.1)))
        for f in fixtures:
            if f["name"] == "Kitchen counter":
                a, b, c, e = f["rect"]
                near = wet[0][:2] if wet else way
                at = min(((x, y) for x in (a + 0.1, c - 0.1) for y in (b + 0.1, e - 0.1)), key=lambda p: (round(math.dist(p, near), 3), p))
                at = beside(at, strips, (a + 0.05, b + 0.05, c - 0.05, e - 0.05), 0.07)
                wet.append((round(at[0], 3), round(at[1], 3), KITCHEN_DFU + WASHER_DFU, KITCHEN_WSFU + WASHER_WSFU, beside(((a + c) / 2, (b + e) / 2), strips, None, 0.1)))
        if not wet:                                        # drawn as an open shell: everything wet beside the door
            wet = [(round(way[0], 3), round(way[1], 3), BATH_DFU + KITCHEN_DFU + WASHER_DFU, BATH_WSFU + KITCHEN_WSFU + WASHER_WSFU, way)]
        out.append({"door": (d["x"], d["y"]), "in": way, "panel": panel, "turn": turn, "heat": beside(by_door(room_after * 0.5), strips, mine_at, 0.3), "vent": beside(by_door(room_after * -0.5), [(r[0] - 0.3, *r[1:]) for r in strips], mine_at, 0.28), "wet": wet, "rooms": rooms, "parts": inside, "area": floor_layout.unit_area(u),
                    "end": u.get("end") or (-1 if y0 < -abs(y1) + 1e-6 or u["cy"] < 0 else 1)})
    return out


def heads(parts: list[Rect], spare: float = 0.0) -> list[Pt]:
    """Sprinklers over a room made of rectangles: none more than 15 ft from the next, 7.5 ft from a wall or 200 sq ft each,
    even after one moves `spare` to clear a beam."""
    out = []
    for x0, y0, x1, y1 in parts:
        w, d = x1 - x0, y1 - y0
        if min(w, d) < 0.5:                                # a sliver the head beside it covers
            continue
        nx, ny = math.ceil(w / (SPACING - 2 * spare) - 1e-9), math.ceil(d / (SPACING - 2 * spare) - 1e-9)
        while (w / nx + spare) * (d / ny + spare) > PER_HEAD_M2:
            nx, ny = (nx + 1, ny) if w / nx >= d / ny else (nx, ny + 1)
        out += [(round(x0 + w * (i + 0.5) / nx, 3), round(y0 + d * (j + 0.5) / ny, 3)) for i in range(nx) for j in range(ny)]
    return out


def box(r: dict[str, Any], grow: float = 0.0) -> list[float]:
    """The space a run fills: low x, y, z, then high x, y, z."""
    half = (r["tall"] if r["wide"] else r["in"] * IN) / 2 + grow
    across = max(half, r["wide"] / 2 + grow)
    axis = max(range(3), key=lambda k: abs(r["a"][k] - r["b"][k]))
    g = [grow if k == axis else half if k == 2 or axis == 2 else across for k in range(3)]
    return [min(r["a"][k], r["b"][k]) - g[k] for k in range(3)] + [max(r["a"][k], r["b"][k]) + g[k] for k in range(3)]


def touching(runs: list[dict[str, Any]]) -> int:
    """Runs that run into one of another system, on their own floor or, for the risers, the ones next to it."""
    levels: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in runs:
        levels[r["floor"]].append(r)
    count = 0
    for floor, mine in levels.items():
        near = [r for f in (floor - 1, floor, floor + 1) for r in levels.get(f, ())]
        b, kind = np.array([box(r, -0.004) for r in near]), np.array([r["kind"] for r in near])
        for r in mine:
            q = np.array(box(r, -0.004))
            count += bool(np.any((kind != r["kind"]) & np.all(b[:, :3] < q[3:], axis=1) & np.all(b[:, 3:] > q[:3], axis=1)))
    return count


# --- the building ------------------------------------------------------------------
def _cores(plan: dict[str, Any]) -> tuple[list[Rect], Pt, Pt, Pt]:
    """Shafts no pipe may cross, and where the wet, electric and fire risers stand."""
    if plan.get("walkup"):
        s = _rect(plan["stair"])
        x, back = s[2] + PARTITION, s[3]
        return [s], (x + 0.15, back - 0.75), (x + 0.15, back - 0.25), (s[0] + 0.15, s[1] + 0.15)
    if plan.get("compact"):
        shafts, r = [_rect(s) for s in plan["stairs"]] + [_rect(plan["lift"])], _rect(plan["riser"])
        s = shafts[0]
        return shafts, (r[0] + 0.75, r[1] + 0.2), (r[0] + 0.25, r[1] + 0.25), (s[0] + 0.15, s[1] + 0.15)
    c = plan["core"]
    parts = floor_layout.core_parts(c["cx"], c["cy"], c["w"], c["d"], c["stair_dx"])
    s, x0, x1, y1 = _rect(parts["stair1"]), c["cx"] - c["w"] / 2, c["cx"] + c["w"] / 2, c["cy"] + c["d"] / 2
    inset = c["wall"] / 2 + 0.15
    return [s, _rect(parts["lift"]), _rect(plan["stair2"])], (x1 - inset, y1 - inset), (x0 + inset, y1 - inset), (s[0] + 0.15, s[1] + 0.15)


def _lifts(plan: dict[str, Any]) -> list[Rect]:
    if plan.get("walkup"):
        return []
    return [_rect(plan["lift"])] if plan.get("compact") else [_cores(plan)[0][1]]


def _path(a: Pt, home: dict[str, Any], b: Pt, plan: dict[str, Any], blocks: list[Rect], nudge: float, strips: list[Rect] | None = None) -> list[Pt]:
    """From a riser to somewhere in an apartment: along the middle of the hall, in over the front door, then across."""
    if plan.get("stair2"):                # a corridor: every branch shares one line down it
        out = (beside((home["door"][0], home["in"][1]), strips or [])[0], nudge)
        first = [a, (a[0], nudge), out]
    else:
        first = route(a, home["in"], blocks, strips)
    return [*first, *route(first[-1], home["in"], blocks, strips)[1:], *route(home["in"], b, blocks, strips)[1:]]


def _gear_room(room: dict[str, Any] | None, homes: int, amps: float, standpipe: bool, doors: Iterable[Pt] = ()) -> dict[str, Any]:
    """Meters, switchgear, water and fire entries along the two long walls of the service room, 3.5 ft clear between them
    and nothing in front of its `doors`."""
    meters = math.ceil(homes / 8)                          # stacks of up to eight meters
    electric = [("Service switch", "IfcElectricDistributionBoard", 0.9 * max(1, math.ceil(amps / 1200)), 0.6, 2.0), ("Electric meters", "IfcElectricDistributionBoard", 0.6 * meters, 0.3, 1.8)]
    wet = [("Water meter and backflow preventer", "IfcValve", 1.5, 0.45, 1.0), ("Fire water entry and valves", "IfcValve", 1.5, 0.45, 1.5)]
    if standpipe:
        wet.append(("Fire pump", "IfcPump", 1.8, 0.9, 1.2))
    lengths = [sum(g[2] for g in side) + 0.3 * (len(side) + 1) for side in (electric, wet)]
    depth = max(g[3] for g in electric) + max(g[3] for g in wet) + 3.5 * FT
    need = {"long_m": max(lengths), "wide_m": depth}
    if not room:
        return {"room": False, "fits": False, "need": need, "gear": []}
    x0, y0, x1, y1 = _rect(room, -0.05)
    turn = y1 - y0 >= x1 - x0
    long, wide = (y1 - y0, x1 - x0) if turn else (x1 - x0, y1 - y0)
    low, start = (x0, y0) if turn else (y0, x0)
    # where along each long wall a door opens: that much of the wall stays clear
    shut: list[list[tuple[float, float]]] = [[], []]
    for p in doors:
        across, along = (p[0], p[1]) if turn else (p[1], p[0])
        for side, wall in enumerate((low, low + wide)):
            if abs(across - wall) < 0.3 and 0 < along - start < long:
                shut[side].append((along - start - 0.6, along - start + 0.6))
    fits = wide >= need["wide_m"] - 1e-6
    gear = []
    if fits:
        for side, items in enumerate((electric, wet)):
            at = 0.3
            for name, cls, w, d, h in items:
                for a, b in sorted(shut[side]):
                    if at < b and at + w > a:
                        at = b
                need["long_m"] = max(need["long_m"], at + w + 0.3)
                a, b = (d / 2, at + w / 2) if turn else (at + w / 2, d / 2)
                cx, cy = x0 + a, y0 + b
                if side:
                    cx, cy = (x1 - a, cy) if turn else (cx, y1 - b)
                gear.append({"kind": "power" if not side else "cold" if "Water" in name else "fire", "cls": cls, "name": name, "at": (cx, cy, 0.05),
                             "size": (d, w, h) if turn else (w, d, h), "floor": 0})
                at += w + 0.3
    fits = fits and long >= need["long_m"] - 1e-6
    gear = gear if fits else []
    return {"room": True, "fits": fits, "need": need, "gear": gear}


def design(plans: list[dict[str, Any]], *, fw: float, fd: float, f2f: float, slab_m: float, lines: dict[str, float], columns: list[Rect] | None = None,
           bulkheads: list[Rect] | None = None, roof_paths: list[Rect] | None = None, amps: float = 0.0, standpipe: bool = False,
           beams: list[Rect] | None = None, ground_extra: float = 0.0) -> dict[str, Any]:
    """Every run and piece of gear. `plans` carry their rooms, `lines` are where the street connections cross the front
    wall (x of "electric", "water", "fire" and "sewer"), `columns` stand in the apartments, and the roof units keep off
    `bulkheads` and `roof_paths`. `beams` are the flanges of steel beams, the same over every floor. `ground_extra` is how much taller the
    ground storey is than the others: everything is routed at one floor height, then what hangs from the first ceiling or is over it goes up."""
    strips = [(r[0] - 0.05, r[1] - 0.05, r[2] + 0.05, r[3] + 0.05) for r in beams or ()]
    deep = UNDER_STEEL if beams else {k: v[1] for k, v in KINDS.items()}
    tall = STEEL_DUCT_H if beams else DUCT_H
    floors, front = len(plans), -fd / 2
    runs: list[dict[str, Any]] = []
    gear: list[dict[str, Any]] = []
    columns = columns or []
    shafts, wet_at, dry_at, fire_at = _cores(plans[0])
    x, y = fw / 2 - EXT_WALL / 2 - 0.08, fd / 2 - EXT_WALL / 2 - 0.08      # nothing runs in a wall round a shaft, or takes a short cut outside
    blocks = [*((r[0] - 0.09, r[1] - 0.09, r[2] + 0.09, r[3] + 0.09) for r in shafts), (-x - 9, -y - 9, -x, y + 9), (x, -y - 9, x + 9, y + 9), (-x, -y - 9, x, -y), (-x, y, x, y + 9)]
    roof = floors * f2f

    def run(kind: str, a: tuple, b: tuple, size: float, floor: int, load: float = 0.0, wide: float = 0.0) -> None:
        if math.dist(a, b) > 0.005:
            runs.append({"kind": kind, "a": tuple(round(v, 3) for v in a), "b": tuple(round(v, 3) for v in b), "in": size, "wide": wide, "tall": tall if wide else 0.0, "floor": floor, "load": round(load, 1)})

    def flat(kind: str, floor: int, paths: list[tuple[list[Pt], float]], size: Any, most: float = math.inf) -> None:
        z = (floor + 1) * f2f - deep[kind]
        for a, b, load in ((a, b, min(n, most)) for a, b, n in merge(paths)):
            got = size(load)
            run(kind, (*a, z), (*b, z), 0.0 if kind == "supply" else got, floor, load, got if kind == "supply" else 0.0)

    def riser(kind: str, at: Pt, loads: list[float], size: Any) -> None:
        """One pipe from the ground floor's ceiling up, that feeds `loads[i]` on floor i."""
        for i in range(1, floors):
            above = sum(loads[i:])
            run(kind, (*at, i * f2f - deep[kind]), (*at, (i + 1) * f2f - deep[kind]), size(above), i, above)

    corridor = bool(plans[0].get("stair2"))
    cw = plans[0]["corridor_w"]
    lane = {k: cw * f if corridor else 0.0 for k, f in (("fire", 0.0), ("power", 0.3), ("refrigerant", 0.2), ("cold", -0.25))}
    homes = [_homes(p, columns if corridor else [(x - 0.3, y - 0.3, x + 0.3, y + 0.3) for x, y in p.get("columns") or ()], strips) for p in plans]
    n_homes = sum(len(h) for h in homes)
    head_count = 0
    head_loads, water_loads, power_loads = [0.0] * floors, [0.0] * floors, [0.0] * floors

    # --- floor by floor: sprinklers, water, air and power
    soffits, no_closet, streets = 0, 0, []

    def spread(parts: list[Rect]) -> list[Pt]:
        return [beside(h, strips, None, 0.05) for h in heads(parts, 0.2 if strips else 0.0)]

    def feeder(n: float) -> float:
        return min(2.5, math.ceil(2 * (1.5 + 0.1 * (n - 1)) - 1e-6) / 2)

    def bundle(n: float) -> float:
        return min(2.5, math.ceil(2 * 1.5 * math.sqrt(n) - 1e-6) / 2)
    for i, (plan, flat_homes) in enumerate(zip(plans, homes, strict=True)):
        ceil = (i + 1) * f2f
        fire, cold, hot, power, lineset, air, supply = [], [], [], [], [], [], []
        shared = [_rect(plan[k]) for k in ("hall", "entry", "service") if plan.get(k)]
        if corridor:
            shared.append((-fw / 2 + EXT_WALL / 2, -cw / 2, fw / 2 - EXT_WALL / 2, cw / 2))
        for r in shared:
            for h in spread([r]):
                gear.append({"kind": "fire", "cls": "IfcFireSuppressionTerminal", "name": "Sprinkler", "at": (*h, ceil - 0.16), "size": (0.06, 0.06, 0.12), "floor": i})
                fire.append(([fire_at, *route((fire_at[0], lane["fire"]), h, blocks, strips)] if corridor else route(fire_at, h, blocks, strips), 1.0))
        for k, home in enumerate(flat_homes, 1):
            tag, way = f"L{i + 1} Unit {k:02d}", home["in"]
            for h in spread(home["parts"]):
                gear.append({"kind": "fire", "cls": "IfcFireSuppressionTerminal", "name": "Sprinkler", "at": (*h, ceil - 0.16), "size": (0.06, 0.06, 0.12), "floor": i})
                fire.append((_path(fire_at, home, h, plan, blocks, lane["fire"], strips), 1.0))
            # the water heater goes in a storage room or beside the last wet place, and cold water passes it on the way
            store = next((tuple(r["rect"]) for r in home["rooms"] if r["name"] == "Storage" and min(r["rect"][2] - r["rect"][0], r["rect"][3] - r["rect"][1]) > 0.7), None)
            tank = ((store[0] + store[2]) / 2, (store[1] + store[3]) / 2) if store else short(route(way, home["wet"][-1][:2], blocks, strips), 0.4)[-1]
            no_closet += not store
            tank = beside(tank, [(r[0], r[1], r[2] + 0.17, r[3]) for r in strips], store, 0.03)
            if store:
                gear.append({"kind": "hot", "cls": "IfcElectricAppliance", "name": f"{tag} water heater", "at": (*tank, i * f2f + slab_m), "size": (0.5, 0.5, 1.4), "floor": i})
                # its cold supply, beside the lines to the taps, which already count this water; and both drop to its top
                asks = sum(w[3] for w in home["wet"]) * 0.75
                feed = route(way, (tank[0] - 0.15, tank[1]), blocks, strips)
                for a, b in itertools.pairwise(feed):
                    run("cold", (*a, ceil - deep["cold"]), (*b, ceil - deep["cold"]), water_in(asks), i, asks)
                for kind, at in (("cold", feed[-1]), ("hot", tank)):
                    run(kind, (*at, i * f2f + slab_m + 1.4), (*at, ceil - deep[kind]), water_in(asks), i, asks)
            for x, y, _, wsfu, _ in home["wet"]:
                pipes = {"cold": short(_path(wet_at, home, (x, y), plan, blocks, lane["cold"], strips), 0.1, strips), "hot": short(route(tank, (x, y), blocks, strips), 0.18, strips)}
                cold.append((pipes["cold"], wsfu))
                hot.append((pipes["hot"], wsfu * 0.75))
                for kind, path in pipes.items():
                    run(kind, (*path[-1], i * f2f + slab_m + 0.5), (*path[-1], ceil - deep[kind]), water_in(wsfu * 0.75), i, wsfu * 0.75)
            power.append((_path(dry_at, home, home["panel"], plan, blocks, lane["power"], strips), 1.0))
            run("power", (*home["panel"], ceil - deep["power"]), (*home["panel"], i * f2f + 1.9), 1.5, i, 1.0)
            lineset.append((_path((dry_at[0] + 0.2, dry_at[1]), {**home, "in": (way[0] + 0.12, way[1] + 0.12), "door": (home["door"][0] + 0.12, home["door"][1] + 0.12)},
                                  (home["heat"][0] + 0.12, home["heat"][1] + 0.12), plan, blocks, lane["refrigerant"], strips), 1.0))
            run("refrigerant", (*lineset[-1][0][-1], ceil - deep["refrigerant"]), (*lineset[-1][0][-1], ceil - 0.26), 1.5, i, 1.0)      # down to the heat pump
            gear += [{"kind": "power", "cls": "IfcElectricDistributionBoard", "name": f"{tag} panel", "at": (*home["panel"], i * f2f + 1.1), "size": (0.1, 0.36, 0.8) if home["turn"] else (0.36, 0.1, 0.8), "floor": i},
                     {"kind": "supply", "cls": "IfcUnitaryEquipment", "name": f"{tag} heat pump", "at": (*home["heat"], ceil - 0.50), "size": (0.6, 0.6, 0.24), "floor": i},
                     {"kind": "air", "cls": "IfcAirToAirHeatRecovery", "name": f"{tag} ventilator", "at": (*home["vent"], ceil - 0.35), "size": (0.55, 0.55, 0.15), "floor": i}]
            # conditioned air to each bedroom and living room, through the wall nearest the unit
            live = [r for r in home["rooms"] if r["name"] == "Bedroom" or r["name"].startswith("Living")] or [{"name": "Apartment", "rect": max(home["parts"], key=lambda p: (p[2] - p[0]) * (p[3] - p[1])), "area": home["area"]}]
            for r in live:
                x0, y0, x1, y1 = r["rect"]
                to = (min(max(home["heat"][0], x0 + 0.2), x1 - 0.2), min(max(home["heat"][1], y0 + 0.2), y1 - 0.2))
                to = beside(to, strips, (x0, y0, x1, y1), 0.15)
                supply.append((route(home["heat"], to, blocks, strips), r["area"] / FT ** 2 * CFM_SF))
                gear.append({"kind": "supply", "cls": "IfcAirTerminal", "name": "Supply grille", "at": (*to, ceil - deep["supply"] - 0.055), "size": (0.3, 0.12, 0.15), "floor": i})
            baths = [w for w in home["wet"] if w[2] == BATH_DFU]
            vent = home["vent"]
            round_pipes = [*blocks, *((w[0] - 0.13, w[1] - 0.13, w[0] + 0.13, w[1] + 0.13) for w in home["wet"])]
            for *_, dfu, _, (x, y) in home["wet"]:
                air.append((route((x, y), vent, round_pipes, strips), BATH_CFM if dfu == BATH_DFU else KITCHEN_CFM))
                gear.append({"kind": "air", "cls": "IfcAirTerminal", "name": "Exhaust grille", "at": (x, y, ceil - 0.33), "size": (0.2, 0.2, 0.04), "floor": i})
            cfm = len(baths) * BATH_CFM + KITCHEN_CFM
            face = home["end"] * (fd / 2 + 0.1)
            for off in (0.0, 0.3):                         # out, and in
                air.append((route((vent[0] + off, vent[1]), (vent[0] + off, face), round_pipes, strips), cfm))
        water_loads[i] = sum(w[3] for h in flat_homes for w in h["wet"])
        power_loads[i] = float(len(flat_homes))
        head_loads[i] = float(len(fire))
        head_count += len(fire)
        streets.append((fire, cold, power))
        if i:
            flat("fire", i, fire, lambda n: _size(n, HEADS))
            flat("cold", i, cold, water_in)
            flat("power", i, power, feeder)
        flat("hot", i, hot, water_in)
        flat("refrigerant", i, lineset, bundle)
        flat("air", i, air, lambda c: 5.0 if c > 60 else 4.0)
        flat("supply", i, supply, lambda c: max(0.15, round(c / DUCT_FPM * FT ** 2 / tall, 2)))

    # --- risers, from the street line up
    for kind, at, loads, size, line, branches in (("cold", wet_at, water_loads, water_in, "water", streets[0][1]), ("fire", fire_at, head_loads, lambda n: _size(n, HEADS), "fire", streets[0][0]),
                                                  ("power", dry_at, power_loads, feeder, "electric", streets[0][2])):
        x, z, every = lines[line], f2f - deep[kind], sum(loads)
        total = size(every)
        run(kind, (x, front - 0.1, 0.4), (x, front + 0.5, 0.4), total, 0, sum(loads))      # through the front wall, then up in the room behind it
        run(kind, (x, front + 0.5, 0.4), (x, front + 0.5, z), total, 0, sum(loads))
        # the ground floor's branches and the main to the riser are one set of pipes, and none carries more than comes in
        flat(kind, 0, [*branches, (route((x, front + 0.5), at, blocks, strips), every)], size, most=every)
        riser(kind, at, loads, size)
    for i in range(floors):                                # the lines collect on the way up to the outdoor units
        gathered = sum(power_loads[:i + 1])
        run("refrigerant", (dry_at[0] + 0.2, dry_at[1], (i + 1) * f2f - deep["refrigerant"]),
            (dry_at[0] + 0.2, dry_at[1], roof + slab_m + 0.3 if i == floors - 1 else (i + 2) * f2f - deep["refrigerant"]), bundle(gathered), i, gathered)

    # --- drains, from the top floor down
    falling: list[list[float]] = []                        # x, y, drainage units, floors above
    offsets = 0
    for i in range(floors - 1, -1, -1):
        here = [[x, y, float(dfu), 0.0] for h in homes[i] for x, y, dfu, *_ in h["wet"]]
        if not here and falling:
            # GROUND-SHOP-DRAIN: a floor with NO wet fixtures is a floor the stacks pass THROUGH on
            # their way to the sewer. That is what a plumber does -- the stack drops through the
            # retail ceiling in a chase and ties into nothing, because there is nothing on that floor
            # to tie into. This loop assumed every floor carries a fixture to offset onto, so
            # `min(here, ...)` over an empty list raised ValueError and the whole systems design 500d.
            #
            # A street-level shop is exactly that floor: `plan_ground` gives the ground storey to the
            # shop, so `homes[0]` is empty while every floor above holds apartments. Measured: a shop
            # on /start was a 500 on 5 of 8 lots and a 422 on the other 3 -- the option had never once
            # been served.
            #
            # Each stack is run straight down, drawn and sized, and `up` rises by one so the floors
            # below still size it for everything above. No offset is recorded, because none happens.
            for x, y, dfu, up in falling:
                run("drain", (x, y, (i + 1) * f2f), (x, y, i * f2f), stack_in(dfu, up), i, dfu)
            falling = [[x, y, dfu, up + 1] for x, y, dfu, up in falling]
            continue
        moved = []
        for x, y, dfu, up in falling:
            to = min(here, key=lambda s: (round(abs(s[0] - x) + abs(s[1] - y), 3), s[0], s[1]))
            if abs(to[0] - x) + abs(to[1] - y) > 0.05:
                offsets += 1
                moved.append((route((x, y), (to[0], to[1]), blocks, strips), dfu))
                run("drain", (x, y, (i + 1) * f2f), (x, y, (i + 1) * f2f - deep["drain"]), stack_in(dfu, up), i, dfu)
            to[2], to[3] = to[2] + dfu, max(to[3], up)
            to.append(dfu)                                 # what comes down past this floor's own fixtures
        flat("drain", i, moved, lambda n: max(4.0, _size(n, BRANCHES)))
        for s in here:
            if len(s) > 4:
                run("drain", (s[0], s[1], (i + 1) * f2f), (s[0], s[1], i * f2f), stack_in(sum(s[4:]), s[3]), i, sum(s[4:]))
        falling = [[s[0], s[1], s[2], s[3] + 1] for s in here]
    sx = lines["sewer"]
    for x, y, dfu, up in falling:
        run("drain", (x, y, 0.0), (x, y, -UNDER_SLAB), stack_in(dfu, up), 0, dfu)
    lifts = [(r[0] - 0.6, r[1] - 0.6, r[2] + 0.6, r[3] + 0.6) for r in _lifts(plans[0])]      # the pit goes deeper than the drains
    for a, b, load in merge([([(sx, front - 0.1), *route((sx, front + 0.6), (x, y), lifts)], dfu) for x, y, dfu, _ in falling]):
        size_in = max(4.0, _size(load, ((180, 4.0), (390, 5.0), (700, 6.0), (1600, 8.0), (2900, 10.0), (4600, 12.0))))
        run("drain", (*a, -UNDER_SLAB), (*b, -UNDER_SLAB), size_in, 0, load)
    longest = max((abs(x - sx) + abs(y - front) for x, y, *_ in falling), default=0.0)

    # --- outdoor units on the roof, clear of the stairs, the fire path and the street edge
    keep = [*(bulkheads or []), *(roof_paths or [])]
    keep = [(a - 0.9, b - 0.9, c + 0.9, d + 0.9) for a, b, c, d in keep]
    spots = [(-fw / 2 + 1.2 + ROOF_STEP[0] * i, fd / 2 - 1.2 - ROOF_STEP[1] * j)
             for j in range(max(0, int((fd - 3.4) / ROOF_STEP[1]) + 1)) for i in range(max(0, int((fw - 2.4) / ROOF_STEP[0]) + 1))]
    half = (ROOF_UNIT[0] / 2, ROOF_UNIT[1] / 2)
    spots = [p for p in spots if not any(_meet((p[0] - half[0], p[1] - half[1], p[0] + half[0], p[1] + half[1]), r) for r in keep)]
    # lines along the roof from the riser to each unit, round the stairs unless the riser comes up inside them
    up, top = (dry_at[0] + 0.2, dry_at[1]), roof + slab_m + 0.3
    round_ = [tuple(r) for r in bulkheads or [] if not (r[0] < up[0] < r[2] and r[1] < up[1] < r[3])]
    for a, b, n in merge([(route(up, p, round_), 1.0) for p in spots[:n_homes]]):
        run("refrigerant", (*a, top), (*b, top), bundle(n), floors - 1, n)
    for x, y in spots[:n_homes]:
        run("refrigerant", (x, y, top), (x, y, top + 0.05), 1.5, floors - 1, 1.0)
        gear.append({"kind": "refrigerant", "cls": "IfcUnitaryEquipment", "name": "Outdoor heat pump unit", "at": (x, y, roof + slab_m + 0.35), "size": (*ROOF_UNIT, 0.9), "floor": floors - 1})

    # loads past the end of the tables above keep the last size, and say so
    def past(r: dict[str, Any]) -> bool:
        if r["kind"] == "drain":
            level = r["a"][2] == r["b"][2]
            return r["load"] > (4600 if level and r["a"][2] < 0 else BRANCHES[-1][0] if level else STACKS_LOW[-1][0])
        return r["load"] > HEADS[-1][0] if r["kind"] == "fire" else r["kind"] == "cold" and GPM_PER_IN2_FPS * r["in"] ** 2 * FASTEST < _demand(r["load"])
    beyond = sorted({r["kind"] for r in runs if past(r)})

    room = _gear_room(plans[0].get("service"), n_homes, amps, standpipe, [(d["x"], d["y"]) for d in plans[0].get("doors") or ()])
    gear += room.pop("gear")

    # --- how low the ceilings come
    low: dict[tuple[int, int, int], float] = {}
    for r in runs:
        if r["a"][2] != r["b"][2] or r["a"][2] < 0:
            continue
        depth = (r["floor"] + 1) * f2f - r["a"][2] + (r["tall"] / 2 if r["wide"] else r["in"] * IN / 2)
        for k, home in enumerate(homes[r["floor"]]):
            for m, rm in enumerate(home["rooms"]):
                if any(_hits((min(r["a"][0], r["b"][0]) - 0.01, min(r["a"][1], r["b"][1]) - 0.01), (max(r["a"][0], r["b"][0]) + 0.01, max(r["a"][1], r["b"][1]) + 0.01),
                             (p[0] + 0.25, p[1] + 0.25, p[2] - 0.25, p[3] - 0.25)) for p in rm["parts"] if min(p[2] - p[0], p[3] - p[1]) > 0.5):
                    low[r["floor"], k, m] = max(low.get((r["floor"], k, m), 0.0), depth)
    for (i, k, m), depth in low.items():
        rm = homes[i][k]["rooms"][m]
        lived = rm["name"] == "Bedroom" or rm["name"].startswith("Living")
        soffits += f2f - slab_m - depth < (CEILING if lived else CEILING_LOW) - 1e-6

    if ground_extra:
        def up(p: tuple) -> tuple:
            return (*p[:2], round(p[2] + ground_extra, 3)) if p[2] > f2f - HUNG else p
        for r in runs:
            r["a"], r["b"] = up(r["a"]), up(r["b"])
        for g in gear:
            g["at"] = up(g["at"])
    feet: dict[str, float] = collections.defaultdict(float)
    for r in runs:
        feet[r["kind"]] += math.dist(r["a"], r["b"]) / FT
    return {"runs": runs, "gear": gear, "f2f": f2f, "ground_extra": ground_extra, "bare": plans[0].get("use_name") if plans[0].get("ground_use") else None, "roof": {"bulkheads": list(bulkheads or []), "paths": list(roof_paths or [])}, "homes": n_homes, "sprinklers": head_count, "offsets": offsets, "beyond": beyond, "soffits": soffits, "touching": touching(runs), "no_closet": no_closet,
            "roof_units": min(len(spots), n_homes), "service_room": room, "feet": {k: round(v) for k, v in feet.items()},
            "drain_fall_m": round(longest / 96, 2), "stacks": len(falling)}

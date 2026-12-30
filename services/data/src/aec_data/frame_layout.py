"""Where a generated building's columns and beams stand, so the frame fits the floors it carries.

Pure plan geometry in metres (origin at the plate centre, +y = rear), no IFC, like `floor_layout`. Columns run
the full height, so one layout has to suit every floor's plan. Edge columns stand just inside the facade wall, so
nothing reaches past the plate. On a planned apartment floor the rest stand against the corridor walls, in line with the walls between apartments where the floors allow it. The
service core and the second stair are never crossed: their walls carry the floor beside them.
"""
from __future__ import annotations

from typing import Any

from .floor_layout import DOOR_W, EXT_WALL, PARTITION, core_parts

Rect = tuple[float, float, float, float]
STRETCH = 1.35            # a bay may run this much past the asked-for spacing to reach a better line
LONG = 20.0               # weight on a bay longer than asked for, against leaving an apartment wall
DOOR_CLEAR = 0.05         # column face to door edge
STEP = 0.1                # resolution of the search for column lines


def gridlines(extent: float, bay: float) -> list[float]:
    """Evenly-spaced grid line positions across `extent` (centred on 0) with spacing ≈ `bay` —
    columns land on both edges and the interior. Returns n+1 coordinates for n bays."""
    n = max(1, round(extent / max(0.5, bay)))
    step = extent / n
    return [round(-extent / 2 + i * step, 3) for i in range(n + 1)]


def edge(extent: float, side: float) -> float:
    """Centre line of the edge columns, from the plate's centre: their outer face on the facade wall's inner one."""
    return max(0.0, round(extent / 2 - EXT_WALL / 2 - side / 2, 3))


def _rect(r: dict, grow: float = 0.0) -> Rect:
    return (r["cx"] - r["w"] / 2 - grow, r["cy"] - r["d"] / 2 - grow,
            r["cx"] + r["w"] / 2 + grow, r["cy"] + r["d"] / 2 + grow)


def _hits(x: float, y: float, half: float, r: Rect) -> bool:
    eps = 1e-6
    return x + half > r[0] + eps and x - half < r[2] - eps and y + half > r[1] + eps and y - half < r[3] - eps


def _clip(a: float, b: float, at: float, axis: int, blocks: list[Rect]) -> list[tuple[float, float]]:
    """The parts of the span a..b (along `axis`, 0 = x) at cross position `at` that lie outside every block."""
    parts = [(a, b)]
    for r in blocks:
        lo, hi = r[axis], r[axis + 2]
        if not r[1 - axis] < at < r[3 - axis]:
            continue
        parts = [p for s, e in parts for p in ((s, min(e, lo)), (max(s, hi), e)) if p[1] - p[0] > 0.3]
    return parts


def _beams(columns: list[tuple[float, float]], blocks: list[Rect], ties: list[tuple[float, float]]
           ) -> list[tuple[float, float, float, float]]:
    """Beams along every column line in both directions, stopped at the blocks. `ties` are places a wall
    carries a line that has no column of its own there."""
    out: list[tuple[float, float, float, float]] = []
    for axis in (0, 1):
        lines: dict[float, set[float]] = {}
        for p in columns + ties:
            lines.setdefault(p[1 - axis], set()).add(p[axis])
        for at, along in sorted(lines.items()):
            run = sorted(along)
            for a, b in zip(run, run[1:], strict=False):
                for s, e in _clip(a, b, at, axis, blocks):
                    out.append((s, at, e, at) if axis == 0 else (at, s, at, e))
    return out


def _lines(hw: float, bay: float, cost: Any, reach: float) -> list[float] | None:
    """Column lines from one end of the plate to the other: the cheapest set by `cost(x)` (None = not
    allowed) plus how far each bay strays from `bay`. None when no set keeps every bay within `reach`."""
    n = round(2 * hw / STEP)
    xs = sorted({-hw, hw, *(round(-hw + i * STEP, 3) for i in range(1, n)), *cost.walls})
    price = {x: 0.0 if abs(x) >= hw else cost(x) for x in xs}
    best: dict[float, tuple[float, float | None]] = {-hw: (0.0, None)}
    least = min(3.0, 0.7 * bay, 2 * hw)
    first = 0
    for i, x in enumerate(xs[1:], 1):
        while x - xs[first] > reach + 1e-9:
            first += 1
        p = price[x]
        if p is None:
            continue
        prior = [(best[w][0] + p + (LONG if x - w > bay else 2) * ((x - w - bay) / bay) ** 2, w)
                 for w in xs[first:i] if w in best and x - w >= least - 1e-9]
        if prior:
            best[x] = min(prior)
    if hw not in best:
        return None
    out: list[float] = [hw]
    while (back := best[out[-1]][1]) is not None:
        out.append(back)
    return [round(x, 3) for x in reversed(out)]


class _Fit:
    """What a column line at `x` costs on the floors it passes through."""

    def __init__(self, plans: list[dict[str, Any]], side: float, row: float, blocks: list[Rect], sides: tuple[int, ...]):
        self.half, self.row, self.blocks, self.sides = side / 2, row, blocks, sides
        self.floors = [{s: ([w[0] for w in p["walls"] if w[0] == w[2] and (w[1] > 0) == (s > 0)],
                            [d["x"] for d in p["doors"] if (d["y"] > 0) == (s > 0)]) for s in sides} for p in plans]
        self.walls = {round(x, 3) for f in self.floors for s in f.values() for x in s[0]}

    def stands(self, x: float, s: int) -> bool:
        return not any(_hits(x, s * self.row, self.half, b) for b in self.blocks)

    def __call__(self, x: float) -> float | None:
        total = 0.0
        for s in self.sides:
            if not self.stands(x, s):
                continue                                  # the core or stair carries this end of the line
            for f in self.floors:
                walls, doors = f[s]
                if any(abs(x - d) < DOOR_W / 2 + self.half + DOOR_CLEAR for d in doors):
                    return None
                off = min((abs(x - w) for w in walls), default=9.0)
                total += (min(1.0, off / 2) if off < self.half else 1.5) / len(self.floors)
        return total


def _span(beams: list[tuple[float, float, float, float]]) -> float:
    return round(max((abs(b[2] - b[0]) + abs(b[3] - b[1]) for b in beams), default=0.0), 2)


def grid_frame(fw: float, fd: float, bay: float, side: float, core: Rect | None = None) -> dict[str, Any]:
    """An even grid for floors with no plan of their own, left out where the service core stands."""
    blocks = [core] if core else []
    columns = [(x, y) for x in gridlines(2 * edge(fw, side), bay) for y in gridlines(2 * edge(fd, side), bay)]
    kept = [c for c in columns if not any(_hits(c[0], c[1], side / 2, b) for b in blocks)]
    beams = _beams(kept, blocks, [c for c in columns if c not in kept])
    return {"columns": kept, "beams": beams, "max_span_m": _span(beams)}


def plan_frame(fw: float, fd: float, plans: list[dict[str, Any]], *, bay: float, side: float) -> dict[str, Any]:
    """Columns and beams for a building whose floors are `plans` (from `floor_layout.plan_floors`).
    `side` is the largest column in the stack, so what clears a door at the base clears it above."""
    p0 = plans[0]
    plans = list({len(p["units"]): p for p in plans}.values())      # floors with the same count have the same plan
    hw, hd, cw = edge(fw, side), edge(fd, side), p0["corridor_w"]
    row = cw / 2 + side / 2                               # corridor face flush with the corridor wall
    blocks: list[Rect] = []
    if p0["core"]:
        blocks.append(_rect(p0["core"], p0["core"]["wall"] / 2))
        blocks.append(_rect(p0["stair2"]))

    def lines(*sides: int) -> list[float] | None:
        fit = _Fit(plans, side, row, blocks, sides)
        return next((ln for k in (STRETCH, 1.6) if (ln := _lines(hw, bay, fit, bay * k))), None)
    # one set of lines across the building; where the doors leave no room for that, one for each side of the corridor
    both = lines(1, -1)
    at = {s: both or lines(s) or gridlines(2 * hw, bay) for s in (-1, 1)}

    columns: list[tuple[float, float]] = []
    ties: list[tuple[float, float]] = []
    deep = hd - row
    extra = max(0, -int(-deep // (bay * STRETCH)) - 1)    # a bay too deep to cross in one gets rows inside it
    for s in (-1, 1):
        for x in at[s]:
            for k in range(extra + 2):
                y = s * round(row + deep * k / (extra + 1), 3)
                spot = (x, y)
                (ties if any(_hits(x, y, side / 2, b) for b in blocks) else columns).append(spot)
    if p0["core"]:
        # the end wall beside stair 2 has no column at the corridor, so give it one past the stair if that
        # leaves too long a span
        past = round(blocks[1][1] - side / 2 - DOOR_CLEAR, 3)
        if hd + row > bay * STRETCH and past + hd >= 1.5 and not extra:
            columns.append((-hw, past))
    beams = _beams(columns, blocks, ties)
    return {"columns": columns, "beams": beams, "max_span_m": _span(beams)}


def column_boxes(frame: dict[str, Any], side: float) -> list[Rect]:
    """The columns as plan rectangles, for laying rooms out around them."""
    return [(x - side / 2, y - side / 2, x + side / 2, y + side / 2) for x, y in frame["columns"]]


def shafts(plan: dict[str, Any]) -> list[Rect]:
    """The stairs and lift of a planned, cored floor as rectangles."""
    c = plan["core"]
    parts = core_parts(c["cx"], c["cy"], c["w"], c["d"], c["stair_dx"])
    return [_rect(parts["lift"]), _rect(parts["stair1"]), _rect(plan["stair2"])]


def misplaced(frame: dict[str, Any], plan: dict[str, Any], side: float) -> dict[str, int]:
    """How many columns stand somewhere they should not on this floor. `adrift` is out in an apartment,
    touching none of its walls."""
    half, cw = side / 2, plan["corridor_w"]
    doors = [(d["x"] - DOOR_W / 2, d["y"] - PARTITION, d["x"] + DOOR_W / 2, d["y"] + PARTITION) for d in plan["doors"]]
    inside = [_rect(u, -side - 0.05) for u in plan["units"]]
    count = {"corridor": 0, "shaft": 0, "door": 0, "adrift": 0}
    for x, y in frame["columns"]:
        count["corridor"] += abs(y) < cw / 2 + half - 1e-3
        count["shaft"] += any(_hits(x, y, half, r) for r in (shafts(plan) if plan["core"] else []))
        count["door"] += any(_hits(x, y, half, r) for r in doors)
        count["adrift"] += any(r[0] < x < r[2] and r[1] < y < r[3] for r in inside)
    return count

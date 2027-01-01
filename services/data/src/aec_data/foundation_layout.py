"""What stands under and on top of a generated building: footings, foundation walls, elevator pit and roof.

Pure plan geometry and hand arithmetic (metres, kilonewtons, origin at the plate centre, +y = rear), no IFC, like
`floor_layout`. The building's weight is added up floor by floor and each square of floor goes to the nearest
column or bearing wall, so the loads always add up to the whole building. Every footing is then sized for one
bearing pressure, kept inside the lot, and joined to its neighbour where the two would touch. When footings would
cover half the building, one mat takes their place.

The soil is an ASSUMPTION until somebody drills. The default is medium-dense sand from the 2022 NYC Building Code's
table. Gravity only: no wind, earthquake, water pressure, settlement or neighbouring foundations. This gives a
study something to price and coordinate. An engineer has to design the real thing.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from .floor_layout import EXT_WALL, core_parts

Rect = tuple[float, float, float, float]

TSF = 95.76                   # kPa in a ton per square foot
SOIL_TSF = 3.0                # medium granular soil, class 3b in BC Table 1806.1
FROST = 1.2192                # 4 ft: least depth of an outside footing, BC 1809.3.1
CONCRETE = 23.6               # kN/m3, 150 pcf
FINISHES, LIVE, ROOF, FACADE = 0.96, 1.92, 1.44, 2.4      # kPa: 20, 40, 30 and 50 psf
BEAMS = 1.0                   # kPa of floor, for a building that has them
WALL_T = 0.25                 # foundation wall
MIN_STRIP, MIN_PAD, MIN_T = 0.6, 0.9, 0.3
PIT = 1.524                   # 5 ft elevator pit
MAT_SHARE = 0.5               # footings covering more of the plate than this become one mat
STRAP_W, STRAP_D, STRAP_EVERY = 0.45, 0.6, 5.0
SHEAR = 0.75 * 0.33 * math.sqrt(28.0) * 1000        # kPa, punching strength of 4,000 psi concrete with no ties
FACTOR = 1.5                  # service to factored load, near enough for dead and live together
PARAPET, BULKHEAD, ROOFING = 1.07, 2.75, 0.13
MOST_SUPPORTS = 1500          # columns and walls in one design; footings are compared in pairs, so this bounds the memory
CELL, MOST_CELLS = 0.25, 40_000      # the floor is shared out in squares this size, larger on a very big floor


def _up(x: float, step: float = 0.05) -> float:
    return round(math.ceil(x / step - 1e-6) * step, 3)


def _meet(a: Rect, b: Rect, gap: float = -1e-6) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > -gap and min(a[3], b[3]) - max(a[1], b[1]) > -gap


def _area(r: Rect) -> float:
    return (r[2] - r[0]) * (r[3] - r[1])


def _around(*rs: Rect) -> Rect:
    return min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)


def _box(r: dict, grow: float = 0.0) -> Rect:
    return r["cx"] - r["w"] / 2 - grow, r["cy"] - r["d"] / 2 - grow, r["cx"] + r["w"] / 2 + grow, r["cy"] + r["d"] / 2 + grow


def borings(footprint_m2: float) -> int:
    """How many borings BC 1803.4.1 asks for under a building of this footprint."""
    sf = footprint_m2 * 10.7639
    if sf <= 750:
        return 1
    if sf <= 5000:
        return 2
    if sf <= 20000:
        return 2 + math.ceil((sf - 5000) / 2500 - 1e-9)
    return 8 + math.ceil((sf - 20000) / 5000 - 1e-9)


def supports(fw: float, fd: float, plan: dict | None, columns: list[tuple[float, float]], core: Rect | None, core_wall: float
             ) -> tuple[list[dict], bool]:
    """What brings the building's weight down to the ground, and whether its side walls do."""
    hw, hd = fw / 2, fd / 2
    out: list[dict] = [{"kind": "column", "a": (x, y), "b": (x, y), "t": 0.0} for x, y in columns]
    party = bool(plan and (plan.get("walkup") or plan.get("compact")))
    if party and plan:
        out += [{"kind": "side", "a": (s * hw, -hd), "b": (s * hw, hd), "t": EXT_WALL} for s in (-1, 1)]
        for i in plan["bearing"]:
            x0, y0, x1, y1 = plan["walls"][i]
            out.append({"kind": "wall", "a": (x0, y0), "b": (x1, y1), "t": 0.2})
    elif core:
        x0, y0, x1, y1 = core
        out += [{"kind": "wall", "a": a, "b": b, "t": core_wall} for a, b in
                (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0)))]
    return out, party


def share_loads(fw: float, fd: float, sups: list[dict], floor_kpa: float, edge_kn_m: float, party: bool) -> np.ndarray:
    """Load in kN on each support: every cell of the plate, and every step along a hung facade, to the nearest one."""
    cell = max(CELL, math.sqrt(fw * fd / MOST_CELLS))
    nx, ny = max(1, round(fw / cell)), max(1, round(fd / cell))
    xs, ys = (np.arange(nx) + 0.5) * fw / nx - fw / 2, (np.arange(ny) + 0.5) * fd / ny - fd / 2
    gx, gy = np.meshgrid(xs, ys)
    pts = [np.stack([gx.ravel(), gy.ravel(), np.full(nx * ny, floor_kpa * fw * fd / (nx * ny))], 1)]
    for s in (-1, 1):                                      # the side walls of a narrow building carry themselves
        pts.append(np.stack([xs, np.full(nx, s * fd / 2), np.full(nx, edge_kn_m * fw / nx)], 1))
        if not party:
            pts.append(np.stack([np.full(ny, s * fw / 2), ys, np.full(ny, edge_kn_m * fd / ny)], 1))
    p = np.concatenate(pts)
    near, who = np.full(len(p), np.inf), np.zeros(len(p), dtype=int)      # one running answer: a big floor has hundreds of columns
    for i, s in enumerate(sups):
        a, b = np.array(s["a"], float), np.array(s["b"], float)
        run = b - a
        long = float(run @ run)
        t = np.clip(((p[:, :2] - a) @ run) / long, 0, 1) if long else np.zeros(len(p))
        off = np.hypot(*(p[:, :2] - a - t[:, None] * run).T)
        closer = off < near
        near[closer], who[closer] = off[closer], i
    return np.bincount(who, weights=p[:, 2], minlength=len(sups))


def _thick(rect: Rect, load: float, foot: Rect) -> float:
    """Thickness of a footing under a load standing on `foot`: half the overhang, and enough to resist punching."""
    out = max(foot[0] - rect[0], rect[2] - foot[2], foot[1] - rect[1], rect[3] - foot[3], 0.0)
    t = max(MIN_T, _up(out / 2))
    c0, c1 = foot[2] - foot[0], foot[3] - foot[1]
    while t < 2.5:
        d = t - 0.09
        ring = 2 * (c0 + c1 + 2 * d)
        inside = min(1.0, (c0 + d) * (c1 + d) / max(_area(rect), 1e-9))
        if FACTOR * load * (1 - inside) / (ring * d) <= SHEAR:
            break
        t = round(t + 0.05, 3)
    return t


def _size(load: float, foot: Rect, soil: float, room: Rect, least: float) -> tuple[Rect, float]:
    """A footing for `load` standing on `foot`: the same overhang all round, slid inward where the lot ends."""
    out, t = 0.1, MIN_T
    for _ in range(400):
        w, d = max(least, foot[2] - foot[0] + 2 * out), max(least, foot[3] - foot[1] + 2 * out)
        w, d = min(_up(w), room[2] - room[0]), min(_up(d), room[3] - room[1])
        cx = min(room[2] - w / 2, max(room[0] + w / 2, (foot[0] + foot[2]) / 2))
        cy = min(room[3] - d / 2, max(room[1] + d / 2, (foot[1] + foot[3]) / 2))
        rect = (cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2)
        t = _thick(rect, load, foot)
        if load <= (soil - CONCRETE * t) * _area(rect):
            break
        out += 0.05
    return rect, t


def _minus(a: float, b: float, cuts: list[tuple[float, float]], least: float = 0.05) -> list[tuple[float, float]]:
    parts = [(a, b)]
    for lo, hi in cuts:
        parts = [q for s, e in parts for q in ((s, min(e, lo)), (max(s, hi), e)) if q[1] - q[0] > least]
    return parts


def _spread(sups: list[dict], loads: np.ndarray, room: Rect, soil: float, side: float, party: bool, fw: float, fd: float
            ) -> list[dict] | None:
    """Strips under the side walls and pads under everything else. None when they crowd each other into a mat."""
    made: list[dict] = []
    strips: list[dict] = []
    for s, p in zip(sups, loads, strict=True):
        if s["kind"] != "side":
            continue
        x, long = s["a"][0], room[3] - room[1]
        y0, y1 = max(room[1], -fd / 2 - 0.3), min(room[3], fd / 2 + 0.3)
        long, w, t = y1 - y0, MIN_STRIP, MIN_T
        while w < fw:
            x0 = min(room[2] - w, max(room[0], x - w / 2))
            t = max(MIN_T, _up(max(x - x0, x0 + w - x) / 2))
            if p <= (soil - CONCRETE * t) * w * long:
                break
            w = round(w + 0.05, 3)
        strips.append({"kind": "strip", "rect": (x0, y0, x0 + w, y1), "t": t, "load": float(p), "foot": (x - 0.1, y0, x + 0.1, y1)})
    inner = room
    if strips:
        inner = (strips[0]["rect"][2], room[1], strips[1]["rect"][0], room[3])
        if inner[2] - inner[0] < 0.3 * fw:
            return None
    for s, p in zip(sups, loads, strict=True):
        if s["kind"] == "side":
            continue
        half = side / 2 if s["kind"] == "column" else s["t"] / 2
        foot = (min(s["a"][0], s["b"][0]) - half, min(s["a"][1], s["b"][1]) - half,
                max(s["a"][0], s["b"][0]) + half, max(s["a"][1], s["b"][1]) + half)
        foot = (max(foot[0], inner[0]), foot[1], min(foot[2], inner[2]), foot[3])      # a wall that ends on a side wall
        rect, t = _size(float(p), foot, soil, inner, MIN_PAD if s["kind"] == "column" else MIN_STRIP)
        made.append({"kind": "pad", "rect": rect, "t": t, "load": float(p), "foot": foot})
    if sum(_area(f["rect"]) for f in made + strips) > MAT_SHARE * fw * fd:      # joining only makes them larger
        return None
    while len(made) > 1:                                   # join what touches, until nothing does
        r = np.array([f["rect"] for f in made])
        touch = np.triu((np.minimum(r[:, None, 2:], r[None, :, 2:]) - np.maximum(r[:, None, :2], r[None, :, :2]) > -0.15).all(-1), 1)
        if not touch.any():
            break
        pair = sorted((int(v) for v in np.argwhere(touch)[0]), reverse=True)
        one, two = made.pop(pair[0]), made.pop(pair[1])
        load, foot = one["load"] + two["load"], _around(one["foot"], two["foot"])
        rect, t = _size(load, foot, soil, inner, MIN_PAD)
        rect = _around(rect, one["rect"], two["rect"])
        t = max(t, one["t"], two["t"], _up(min(rect[2] - rect[0], rect[3] - rect[1]) / 10))      # it spans between what stands on it
        while load > (soil - CONCRETE * t) * _area(rect) and t < 2.5 and rect != inner:      # the extra weight needs a little more ground
            rect = (max(inner[0], rect[0] - 0.05), max(inner[1], rect[1] - 0.05), min(inner[2], rect[2] + 0.05), min(inner[3], rect[3] + 0.05))
        made.append({"kind": "combined", "rect": rect, "t": t, "load": load, "foot": foot})
    made += strips
    if sum(_area(f["rect"]) for f in made) > MAT_SHARE * fw * fd or any(
            f["load"] > (soil - CONCRETE * f["t"]) * _area(f["rect"]) + 1e-6 for f in made):
        return None
    return made


def _straps(made: list[dict], lot: Rect) -> list[Rect]:
    """Beams that tie a footing pushed off its wall or column by the lot line to the next footing inside."""
    out: list[Rect] = []

    def clear(r: Rect) -> bool:
        return not any(_meet(r, s) for s in out) and not any(_meet(r, g["rect"]) for g in made)

    def cast(f: dict, axis: int, way: int, at: float) -> None:
        edge = f["rect"][axis + (2 if way > 0 else 0)]
        lo, hi = at - STRAP_W / 2, at + STRAP_W / 2
        ends = [g["rect"][axis if way > 0 else axis + 2] for g in made if g is not f
                and g["rect"][1 - axis] < hi and g["rect"][3 - axis] > lo
                and way * (g["rect"][axis if way > 0 else axis + 2] - edge) > -0.01]
        if not ends:
            return
        a, b = sorted((edge, min(ends) if way > 0 else max(ends)))
        if b - a < 0.05:
            return                                         # they already touch
        r = (a, lo, b, hi) if axis == 0 else (lo, a, hi, b)
        if clear(r):
            out.append(r)
    for f in made:
        r, foot = f["rect"], f["foot"]
        for axis in (0, 1):
            if f["kind"] == "strip" and axis:
                continue
            off = (foot[axis] + foot[axis + 2]) / 2 - (r[axis] + r[axis + 2]) / 2
            if abs(off) < 0.05:
                continue
            way = -1 if off > 0 else 1
            if abs(r[axis if way > 0 else axis + 2] - lot[axis if way > 0 else axis + 2]) > 0.02:
                continue                                   # not the lot line's doing
            if f["kind"] == "strip":
                n = max(2, math.ceil((r[3] - r[1]) / STRAP_EVERY) + 1)
                for k in range(n):
                    cast(f, axis, way, r[1] + 1.2 + k * (r[3] - r[1] - 2.4) / (n - 1))
            else:
                cast(f, axis, way, (r[1 - axis] + r[3 - axis]) / 2)
    return out


def shafts(plan: dict | None, core: Rect | None, stair2: Rect | None = None) -> dict[str, list[Rect]]:
    """The stairs and the lift, as rectangles. `stair2` is the second stair of a core on a floor with no plan."""
    if plan and plan.get("compact"):
        return {"stairs": [_box(s) for s in plan["stairs"]], "lift": [_box(plan["lift"])]}
    if plan and plan.get("walkup"):
        return {"stairs": [_box(plan["stair"])], "lift": []}
    if not core:
        return {"stairs": [], "lift": []}
    c = {"cx": (core[0] + core[2]) / 2, "cy": (core[1] + core[3]) / 2, "w": core[2] - core[0], "d": core[3] - core[1]}
    parts = core_parts(c["cx"], c["cy"], c["w"], c["d"], plan["core"]["stair_dx"] if plan else None)
    second = [_box(plan["stair2"])] if plan and plan.get("stair2") else [stair2] if stair2 else []
    return {"stairs": [_box(parts["stair1"]), *second], "lift": [_box(parts["lift"])]}


def bulkheads(plan: dict | None, core: Rect | None, stair2: Rect | None = None) -> list[Rect]:
    """The little buildings on the roof over the stairs and the lift. Neighbours share one, with the hall between."""
    s = shafts(plan, core, stair2)
    rs = [(r[0] - 0.1, r[1] - 0.1, r[2] + 0.1, r[3] + 0.1) for r in s["stairs"] + s["lift"]]
    while pair := next(((i, j) for i in range(len(rs)) for j in range(i) if _meet(rs[i], rs[j], 1.9)), None):
        one, two = rs.pop(pair[0]), rs.pop(pair[1])
        rs.append(_around(one, two))
    return rs


def design(*, fw: float, fd: float, floors: int, f2f: float, slab_m: float, plan: dict | None = None,
           columns: list[tuple[float, float]] | None = None, column_m: float = 0.6, core: Rect | None = None, core_wall: float = 0.2,
           stair2: Rect | None = None,
           room: dict[str, float] | None = None, soil_tsf: float = SOIL_TSF, ground_extra: float = 0.0) -> dict[str, Any] | None:
    """The foundation of a building, or None when nothing in it carries weight (a massing with no frame or walls).

    `plan` is the ground floor's, `columns` the frame's, and `core` the centre lines of the service core's walls.
    `room` is the open ground beyond the plate at the "side", "front" and "rear"; footings stay inside it.
    `ground_extra` is how much taller the ground storey is than the others.
    """
    posts = list(columns or [])
    sups, party = supports(fw, fd, plan, posts or (plan or {}).get("columns") or [], core, core_wall)
    if not sups:
        return None
    if len(sups) > MOST_SUPPORTS:
        raise ValueError(f"A foundation can be sized for up to {MOST_SUPPORTS:,} columns and walls; this building has {len(sups):,}. "
                         "Use a wider column spacing or a smaller lot.")
    has_frame = bool(posts)
    posts = [s["a"] for s in sups if s["kind"] == "column"]
    room = {k: max(0.0, float((room or {}).get(k) or 0.0)) for k in ("side", "front", "rear")}
    lot: Rect = (-fw / 2 - room["side"], -fd / 2 - room["front"], fw / 2 + room["side"], fd / 2 + room["rear"])
    height, soil = floors * f2f + ground_extra, soil_tsf * TSF
    # the ground floor rests on the soil; the floors above it and the roof come down through the walls and columns
    floor = slab_m * CONCRETE + FINISHES + (BEAMS if has_frame else 0.0)
    area_load = (floors - 1) * (floor + LIVE) + floor + ROOF
    loads = share_loads(fw, fd, sups, area_load, FACADE * height, party)
    below = WALL_T * FROST * CONCRETE
    own = np.array([column_m ** 2 * height * CONCRETE if s["kind"] == "column" else
                    math.dist(s["a"], s["b"]) * (s["t"] * height * CONCRETE + below) for s in sups])
    loads = loads + own
    total = float(loads.sum())
    sh = shafts(plan, core)

    made = _spread(sups, loads, lot, soil, column_m, party, fw, fd)
    straps: list[Rect] = []
    if made is None:
        t = max(0.6, _up(0.07 * floors))
        out = 0.0
        while True:                                        # a mat reaches past the building only when it has to
            rect = (max(lot[0], -fw / 2 - out), max(lot[1], -fd / 2 - out), min(lot[2], fw / 2 + out), min(lot[3], fd / 2 + out))
            if total <= (soil - CONCRETE * t) * _area(rect) or out > 1.5:
                break
            out += 0.1
        made = [{"kind": "mat", "rect": rect, "t": t, "load": total, "foot": rect}]
        system = "Mat"
    else:
        # the outside walls that carry nothing still need a strip below the frost, between the footings already there
        e = MIN_STRIP / 2
        runs = [(1, s * (fd / 2)) for s in (-1, 1)] + ([] if party else [(0, s * (fw / 2)) for s in (-1, 1)])
        bands = [(axis, min(lot[axis + 2] - e, max(lot[axis] + e, at))) for axis, at in runs]      # axis 1: along x at y = c
        for (axis, at), (_, c) in zip(runs, bands, strict=True):      # a footing that reaches into a strip's place carries that wall too
            for f in made:
                r = list(f["rect"])
                if at > 0 and c - e < r[axis + 2] < c + e:
                    r[axis + 2] = c + e
                elif at < 0 and c - e < r[axis] < c + e:
                    r[axis] = c - e
                f["rect"] = tuple(r)
        straps = _straps(made, lot)
        light: list[dict] = []
        for axis, c in bands:
            lo, hi = (-fw / 2, fw / 2) if axis == 1 else (-fd / 2 + e, fd / 2 - e)
            others = [f["rect"] for f in made + light]
            hit = [r for r in others if r[axis] < c + e - 1e-6 and r[axis + 2] > c - e + 1e-6]
            for a, b in _minus(max(lo, lot[1 - axis]), min(hi, lot[3 - axis]), [(r[1 - axis], r[3 - axis]) for r in hit]):
                r = (a, c - e, b, c + e) if axis == 1 else (c - e, a, c + e, b)
                light.append({"kind": "edge", "rect": r, "t": MIN_T, "load": (b - a) * below, "foot": r})
        straps = [b for b in straps if not any(_meet(b, g["rect"]) for g in light)]      # an outside footing already ties there
        made += light
        total += sum(f["load"] for f in light)
        system = "Strip and pad footings" if party else "Pad footings"

    # depths: everything goes below the frost, and whatever is under the lift goes below its pit
    footings: list[dict] = []
    for f in made:
        f["top"] = -(max(FROST, f["t"] + 0.3) - f["t"])
        f["hole"] = None
        for lift in sh["lift"]:
            if not _meet(f["rect"], lift):
                continue
            if f["kind"] == "mat":
                pit = tuple(v + g for v, g in zip(lift, (-0.55, -0.55, 0.55, 0.55), strict=True))
                pit = (max(pit[0], f["rect"][0]), max(pit[1], f["rect"][1]), min(pit[2], f["rect"][2]), min(pit[3], f["rect"][3]))
                # the mat stops at the outside of the pit's walls, which stand on the pit slab
                f["hole"] = (lift[0] - 0.05 - WALL_T / 2, lift[1] - 0.05 - WALL_T / 2, lift[2] + 0.05 + WALL_T / 2, lift[3] + 0.05 + WALL_T / 2)
                f["hole"] = (max(f["hole"][0], f["rect"][0]), max(f["hole"][1], f["rect"][1]), min(f["hole"][2], f["rect"][2]), min(f["hole"][3], f["rect"][3]))
                footings.append({"kind": "pit", "rect": pit, "t": f["t"], "top": -PIT, "hole": None, "load": 0.0})
            else:
                f["top"] = min(f["top"], -PIT)
                f["pit"] = True
        footings.append(f)
    rank = {"mat": 0, "pit": 1, "strip": 2, "combined": 3, "pad": 4, "edge": 5}
    footings.sort(key=lambda f: (rank[f["kind"]], f["rect"]))
    for i, f in enumerate(footings, 1):
        solid = _area(f["rect"]) - (_area(f["hole"]) if f["hole"] else 0.0)
        f["mark"], f["volume"] = f"F{i}", solid * f["t"]
        f["kpa"] = f["load"] / _area(f["rect"]) + CONCRETE * f["t"]
        f.pop("foot", None)

    def top_at(x: float, y: float) -> float:
        on = [f["top"] for f in footings if f["rect"][0] - 1e-6 <= x <= f["rect"][2] + 1e-6 and f["rect"][1] - 1e-6 <= y <= f["rect"][3] + 1e-6
              and not (f["hole"] and f["hole"][0] < x < f["hole"][2] and f["hole"][1] < y < f["hole"][3])]
        return min(on, default=-FROST)

    # foundation walls: round the outside and under every bearing wall, each stretch down to the footing it finds
    h = WALL_T / 2
    x_out, y_front, y_back = min(fw / 2 + room["side"] - h, fw / 2), min(fd / 2 + room["front"] - h, fd / 2), min(fd / 2 + room["rear"] - h, fd / 2)
    lines = [((-x_out, -y_front), (x_out, -y_front)), ((-x_out, y_back), (x_out, y_back)),
             ((-x_out, -y_front), (-x_out, y_back)), ((x_out, -y_front), (x_out, y_back))]
    for s in sups:
        if s["kind"] == "wall":
            a, b = ((max(-x_out, min(x_out, x)), max(-y_front, min(y_back, y))) for x, y in (s["a"], s["b"]))
            if math.dist(a, b) > 0.1:
                lines.append((a, b))
    for lift in sh["lift"]:                                # close the pit on the sides no bearing wall does
        a0, b0, a1, b1 = lift[0] - 0.05, lift[1] - 0.05, lift[2] + 0.05, lift[3] + 0.05
        for a, b in (((a0, b0), (a1, b0)), ((a0, b1), (a1, b1)), ((a0, b0), (a0, b1)), ((a1, b0), (a1, b1))):
            axis = 0 if a[1] == b[1] else 1
            if not any(p[1 - axis] == q[1 - axis] and abs(p[1 - axis] - a[1 - axis]) < 0.2 and min(p[axis], q[axis]) < a[axis] + 0.2
                       and max(p[axis], q[axis]) > b[axis] - 0.2 for p, q in lines):
                lines.append((a, b))
    walls = []
    for a, b in lines:
        axis = 0 if a[1] == b[1] else 1
        lo, hi = sorted((a[axis], b[axis]))
        at = a[1 - axis]
        stops = sorted({lo, hi, *(v for f in footings for v in (f["rect"][axis], f["rect"][axis + 2]) if lo < v < hi)})
        run: list[list[float]] = []
        for p, q in zip(stops, stops[1:], strict=False):
            top = top_at(*(((p + q) / 2, at) if axis == 0 else (at, (p + q) / 2)))
            if run and abs(run[-1][2] - top) < 1e-6:
                run[-1][1] = q
            else:
                run.append([p, q, top])
        walls += [{"a": (p, at) if axis == 0 else (at, p), "b": (q, at) if axis == 0 else (at, q), "bottom": top} for p, q, top in run]
    piers = [{"at": p, "bottom": top_at(*p)} for p in posts]
    beams = [{"rect": r, "top": round(-FROST + STRAP_D, 3), "t": STRAP_D} for r in straps]

    worst = max(f["kpa"] for f in footings)
    volume = sum(f["volume"] for f in footings) + sum(_area(b["rect"]) * STRAP_D for b in beams) + sum(
        math.dist(w["a"], w["b"]) * WALL_T * -w["bottom"] for w in walls)
    return {"system": system, "soil_tsf": soil_tsf, "assumed": True, "load_kn": round(total), "pressure_tsf": round(worst / TSF, 2),
            "ok": worst <= soil * 1.001, "depth_m": round(max(f["t"] - f["top"] for f in footings), 3),
            "least_depth_m": round(min(f["t"] - f["top"] for f in footings), 4),
            "least_width_m": round(min(MIN_STRIP if f["kind"] == "edge" else min(f["rect"][2] - f["rect"][0], f["rect"][3] - f["rect"][1]) for f in footings), 3),
            "borings": borings(fw * fd), "concrete_m3": round(volume, 1), "at_lot_line": bool(party and room["side"] < 0.5),
            "footings": footings, "walls": walls, "wall_t": WALL_T, "piers": piers, "pier_m": column_m, "straps": beams,
            "bulkheads": bulkheads(plan, core, stair2)}

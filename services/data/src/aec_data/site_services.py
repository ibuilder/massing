"""How the Fire Department reaches a generated building, and what connects it to the street.

Pure plan geometry (metres, origin at the plate centre, +y = rear, the street along the front), no IFC. It places and
sizes the water, fire, sewer, electric and data lines at the front wall, a stormwater tank, a fire truck in the street
and the clear path across the roof. First sizes for a study: the utilities, a hydraulic calculation and an engineer set
the real ones. Where the mains and hydrants are is NOT known, and the ground floor is taken as level with the sidewalk.

New York rules, read 2026-12-30: Fire Code 503, 504 and 507; Building Code 905.3.1 from the Buildings Department's
standpipe notes; Plumbing Code 603.2, tables 709.1 and 710.1(1), and appendix E; 15 RCNY 20-02 (water taps) and
chapter 31 (sewer connections) with the stormwater rates of the 2022 Unified Stormwater Rule. Electric demand follows
the optional multifamily method of the National Electrical Code, 220.84.
"""
from __future__ import annotations

import math
from typing import Any

from .site_logistics import FT, ROADWAY, SIDEWALK, Rect

IN, SF, GPM_PER_IN2_FPS = 0.0254, 0.09290304, 2.448

# --- the fire truck and the roof
LADDER, LADDER_BASE = 100 * FT, 2.5          # an aerial ladder of common length, turning on top of its truck: assumed
TRUCK = (12.0, 2.5)
CURB_TO_DOOR, ROOF_RULE, ROOF_PATH, PATHS_APART = 40 * FT, 100 * FT, 6 * FT, 100 * FT
HYDRANT_STANDPIPE, HYDRANT = 100 * FT, 250 * FT
SF_PER_PERSON = 200.0                        # apartments, gross

# --- water: (supply fixture units, gallons a minute), flush-tank toilets
DEMAND = ((3, 6.5), (10, 14.6), (20, 19.6), (30, 23.3), (40, 26.3), (50, 29.1), (60, 32), (80, 38), (100, 43.5), (120, 48), (140, 52.5), (160, 57),
          (180, 61), (200, 65), (225, 70), (250, 75), (275, 80), (300, 85), (400, 105), (500, 124), (750, 170), (1000, 208), (1250, 239),
          (1500, 269), (1750, 297), (2000, 325), (2500, 380), (3000, 433))
BATH_WSFU, KITCHEN_WSFU, WASHER_WSFU = 3.6, 2.8, 1.4
PIPES, FASTEST = (1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 12.0), 8.0      # inches, and feet a second
TOP_PSI, LOSS_PSI, PSI_PER_FT = 20.0, 15.0, 0.433                         # at the top shower, and in meter and pipes (assumed)

# --- sewer: (inches, most drainage fixture units at 1/4 in. a foot)
DRAINS = ((6, 840), (8, 1920), (10, 3500), (12, 5600))
BATH_DFU, KITCHEN_DFU, WASHER_DFU = 5, 2, 2
RAIN_IN, RATE_PER_ACRE, RATE_LEAST, RUNOFF, TANK_DEEP = 1.85, 0.1, 0.046, 0.95, 1.2      # to a combined sewer
PERMIT_SF, PERMIT_PAVED_SF = 20_000, 5_000        # soil disturbed, or ground newly covered
MOST_STEPS = 200                             # places along the front to try the trench in

# --- electric, everything in the building electric: volt-amperes
RANGE, DRYER, WATER_HEATER, DISHWASHER, SMALL, HEAT_COOL_SF, LIGHT_SF = 12_000, 5_000, 4_500, 1_200, 4_500, 5.0, 3.0
HOUSE_SF, LIFT_VA = 2.0, 25_000
#: (most apartments, share of the connected load), NEC table 220.84
SHARE = ((5, .45), (7, .44), (10, .43), (11, .42), (13, .41), (15, .40), (17, .39), (20, .38), (21, .37), (23, .36), (25, .35), (27, .34),
         (30, .33), (31, .32), (33, .31), (36, .30), (38, .29), (42, .28), (45, .27), (50, .26), (55, .25), (61, .24))
SERVICES = (100, 200, 400, 600, 800, 1200, 1600, 2000, 2500, 3000, 4000)

# --- the trench: cover over each line, and the least clear distance from the line before it
COVER_WET, COVER_DRY = 4 * FT, 2 * FT
LINES = (("electric", 0.0), ("data", 0.3), ("water", 0.6), ("fire", 18 * IN), ("sewer", 5 * FT))
EDGE = 0.6
MOST_FRONT = 1000.0                          # metres of street; past this it is a campus, with more than one of everything


def _demand(wsfu: float) -> float:
    pts = DEMAND
    if wsfu <= pts[0][0]:
        return pts[0][1]
    i = next((k for k in range(1, len(pts)) if wsfu <= pts[k][0]), len(pts) - 1)      # past the table, on at its last slope
    (a, p), (b, q) = pts[i - 1], pts[i]
    return p + (q - p) * (wsfu - a) / (b - a)


def water(units: int, baths: int, top_floor_m: float) -> dict[str, Any]:
    wsfu = baths * BATH_WSFU + units * (KITCHEN_WSFU + WASHER_WSFU)
    gpm = _demand(wsfu)
    size = next((d for d in PIPES if GPM_PER_IN2_FPS * d * d * FASTEST >= gpm), None)
    return {"wsfu": round(wsfu, 1), "gpm": round(gpm, 1), "size_in": size, "psi": round((top_floor_m + 1.5) / FT * PSI_PER_FT + TOP_PSI + LOSS_PSI)}


def sewer(units: int, baths: int) -> dict[str, Any]:
    dfu = baths * BATH_DFU + units * (KITCHEN_DFU + WASHER_DFU)
    return {"dfu": dfu, "size_in": next((d for d, most in DRAINS if dfu <= most), None)}


def storm(lot_m2: float) -> dict[str, Any]:
    """What a new building may let into a combined sewer, and the tank that holds the rest. Every surface sheds water."""
    sf = lot_m2 / SF
    return {"cfs": max(RATE_LEAST, RATE_PER_ACRE * sf / 43_560), "tank_m3": RAIN_IN * IN * lot_m2 * RUNOFF, "permit": sf >= PERMIT_SF, "permit_if_paved": PERMIT_PAVED_SF <= sf < PERMIT_SF}


def electric(units: int, homes_m2: float, gross_m2: float, lift: bool) -> dict[str, Any]:
    each = units * (RANGE + DRYER + WATER_HEATER + DISHWASHER + SMALL) + homes_m2 / SF * (LIGHT_SF + HEAT_COOL_SF)
    share = 1.0 if units < 3 else next((s for most, s in SHARE if units <= most), .23)
    va = each * share + max(0.0, gross_m2 - homes_m2) / SF * HOUSE_SF + (LIFT_VA if lift else 0)
    amps = va / (math.sqrt(3) * 208)
    return {"kva": round(va / 1000), "amps": round(amps), "service_a": next((s for s in SERVICES if s >= amps), None), "share": share}


def standpipe(floors: int, f2f: float, floor_m2: float, ground_extra: float = 0.0) -> list[str]:
    """Why the building needs a standpipe, or nothing."""
    sf, top = floor_m2 / SF, ((floors - 1) * f2f + (ground_extra if floors > 1 else 0.0)) / FT
    why = []
    if floors >= 2 and sf >= 10_000:
        why.append("a floor is 10,000 sq ft or more")
    elif floors >= 3 and sf >= 7_500:
        why.append("it has three or more floors of 7,500 sq ft")
    if top > 75:
        why.append("its top floor is more than 75 ft up")
    elif top >= 55 and sf / SF_PER_PERSON >= 30:
        why.append("30 or more people can be on a floor 55 ft up")
    return why


def roof_paths(bldg: Rect, blocks: list[Rect]) -> list[Rect | None]:
    """A clear strip from the front to the back of the roof in each 100 ft of its width, None where the stairs leave none."""
    x0, x1 = bldg[0] + 0.2, bldg[2] - 0.2
    n = max(1, math.ceil((x1 - x0) / PATHS_APART - 1e-9))
    out: list[Rect | None] = []
    for i in range(n):
        a, b = x0 + (x1 - x0) * i / n, x0 + (x1 - x0) * (i + 1) / n
        starts = [(a + b - ROOF_PATH) / 2, a, b - ROOF_PATH, *(v for r in blocks for v in (r[2], r[0] - ROOF_PATH))]
        free = [s for s in starts if a - 1e-6 <= s and s + ROOF_PATH <= b + 1e-6
                and not any(r[0] < s + ROOF_PATH - 1e-6 and r[2] > s + 1e-6 for r in blocks)]
        s = min(free, key=lambda v: abs(v - starts[0]), default=None)
        out.append(None if s is None else (s, bldg[1], s + ROOF_PATH, bldg[3]))
    return out


def _meets(x: float, radius: float, top: float, bottom: float, front: float, footings: list[dict]) -> str:
    """What a line meets at the front wall: "wall" above the footing, "footing" through it, or "under" it."""
    said = "wall"
    for f in footings:
        a, b, c, d = f["rect"]
        if not (a < x + radius and c > x - radius and b < front + 0.6 and d > front - 0.6) or bottom >= f["top"]:
            continue
        if top > f["top"] - f["t"]:
            return "footing"
        said = "under"
    return said


def plan(*, lot: Rect, bldg: Rect, floors: int, f2f: float, units: int, baths: int, homes_m2: float, gross_m2: float, lift: bool,
         top_m: float, bulkheads: list[Rect] | None = None, footings: list[dict] | None = None, nyc: bool = False,
         room: tuple[float, float] | None = None, ground_extra: float = 0.0) -> dict[str, Any]:
    """The fire access and utility plan. `lot` and `bldg` are the lot and the building to its outer face, `top_m` the
    top of the parapet, and `footings` those of `foundation_layout.design`. The lines aim for `room`, the ends of the service
    room along the front wall, when there is one. `ground_extra` is how much taller the ground storey is than the others."""
    if lot[2] - lot[0] > MOST_FRONT:
        raise ValueError(f"A fire access and utilities plan covers up to {MOST_FRONT:,.0f} m of street; this lot has {lot[2] - lot[0]:,.0f} m.")
    front, line = bldg[1], lot[1]
    curb, floor_m2 = line - SIDEWALK, (bldg[2] - bldg[0]) * (bldg[3] - bldg[1])
    lot_m2 = (lot[2] - lot[0]) * (lot[3] - lot[1])
    shapes: list[dict[str, Any]] = []

    def rect(kind: str, r: Rect, label: str = "") -> None:
        shapes.append({"kind": kind, "rect": [round(v, 3) for v in r], "label": label})
    long = max(lot[2] - lot[0] + 12.0, 40.0)
    rect("road", (-long / 2, curb - ROADWAY, long / 2, curb), "Roadway")
    rect("sidewalk", (-long / 2, curb, long / 2, line), "Sidewalk")
    rect("lot", lot)
    rect("building", bldg)

    # --- sizes
    def level(n: int) -> float:
        return n * f2f + (ground_extra if n else 0.0)
    top_floor = level(floors - 1)
    w, s, e, r = water(units, baths, top_floor), sewer(units, baths), electric(units, homes_m2, gross_m2, lift), storm(lot_m2)
    why = standpipe(floors, f2f, floor_m2, ground_extra)
    # a sprinkler main, or one that feeds hoses as well: what these buildings usually get before anybody calculates it
    fire_in = 6 if why else 4
    size = {"electric": 5.0, "data": 2.0, "water": w["size_in"] or PIPES[-1], "fire": float(fire_in), "sewer": float(s["size_in"] or DRAINS[-1][0])}

    # --- the lines: side by side at the front wall, sewer last and 5 ft from any water, moved along to miss what footings they can
    at, offs = 0.0, []
    for i, (name, gap) in enumerate(LINES):
        half = size[name] * IN / 2
        at += half if not i else size[LINES[i - 1][0]] * IN / 2 + gap + half
        offs.append(at)
    wide = at + size["sewer"] * IN / 2
    spare = (bldg[2] - bldg[0]) - 2 * EDGE - wide
    apart = spare >= -1e-6                                 # else they close up, and the water goes over the sewer instead of beside it
    first = bldg[0] + EDGE
    if not apart:
        squeeze = (bldg[2] - bldg[0]) * 0.8 / wide
        offs, first = [v * squeeze for v in offs], bldg[0] + (bldg[2] - bldg[0]) * 0.1

    def crossing(x0: float) -> list[tuple[str, float, float, str]]:
        out = []
        for (name, _), off in zip(LINES, offs, strict=True):
            d, cover = size[name] * IN, COVER_DRY if name in ("electric", "data") else COVER_WET
            out.append((name, x0 + off, cover, _meets(x0 + off, d / 2 + 0.05, -cover, -cover - d, front, footings or [])))
        return out
    tries = min(MOST_STEPS, int(max(0.0, spare) / 0.25)) if footings or room else 0
    steps = [first + spare * k / tries for k in range(tries + 1)] if tries else [first]

    def cost(ls: list[tuple[str, float, float, str]]) -> tuple[float, int]:
        """Metres the electric and water lines miss the service room by, then the footings run into."""
        aim = [max(room[0] + 0.15 - x, x - room[1] + 0.15, 0.0) for name, x, *_ in ls if name in ("electric", "water", "fire")] if room else []
        return round(sum(aim), 2), sum(m == "footing" for *_, m in ls)
    lines = min((crossing(x) for x in steps), key=cost)
    main = curb - ROADWAY / 2
    for name, x, *_ in lines:
        shapes.append({"kind": name, "line": [round(v, 3) for v in (x, main, x, front + 1.0)], "label": ""})
    xs = {name: x for name, x, *_ in lines}

    # --- the tank: behind the building where it fits clear of the footings, else inside or on the roof
    tank = None
    if nyc:
        need, back = r["tank_m3"] / TANK_DEEP, lot[3] - bldg[3] - 2.0 - EDGE
        across = lot[2] - lot[0] - 2 * EDGE
        if back >= 1.5 and across > 0 and need <= back * across:
            deep = max(1.5, need / across)
            half = min(across, need / deep) / 2
            tank = (-half, bldg[3] + 2.0, half, bldg[3] + 2.0 + deep)
            rect("tank", tank, "Stormwater tank")

    # --- the fire truck: in the middle of the street, its ladder to the front edge of the roof
    tx = max(xs["sewer"] + 1.0, -TRUCK[0] / 2)
    rect("truck", (tx, main - TRUCK[1] / 2, tx + TRUCK[0], main + TRUCK[1] / 2), "Ladder truck")
    out_to = front - main

    def ladder(z: float) -> float:
        return math.hypot(out_to, z - LADDER_BASE)
    # floors counted from 1, and 0 when even the ground floor's windows are too far
    reach = max((n + 1 for n in range(floors) if ladder(level(n) + 1.0) <= LADDER), default=0)
    shapes.append({"kind": "siamese", "circle": [round(xs["fire"], 3), round(front, 3), 0.45], "label": ""})
    paths = roof_paths(bldg, bulkheads or []) if level(floors) <= ROOF_RULE else []      # to the roof: a low parapet does not count as height
    for b in bulkheads or []:
        rect("bulkhead", b)
    for p in paths:
        if p:
            rect("roof_path", p)

    return {"shapes": shapes, "nyc": nyc, "units": units, "lift": lift, "baths": baths, "sidewalk_m": SIDEWALK, "roadway_m": ROADWAY,
            "water": w, "sewer": s, "storm": r, "electric": e,
            "fire": {"size_in": fire_in, "standpipe": why, "psi": round(top_m / FT * PSI_PER_FT + 65 + LOSS_PSI),
                     "hydrant_m": HYDRANT_STANDPIPE if why else HYDRANT, "door_m": front - curb, "door_ok": front - curb <= CURB_TO_DOOR,
                     "ladder_m": ladder(top_m), "to_roof": ladder(top_m) <= LADDER, "reach_floor": reach},
            "roof": {"paths": [list(p) if p else None for p in paths], "openings": max(1, int((bldg[2] - bldg[0]) / (12 * FT)))} if paths else None,
            "lines": [{"kind": n, "x": round(x, 3), "cover_m": c, "size_in": size[n], "meets": m} for n, x, c, m in lines],
            "apart": apart, "tank": {"rect": list(tank)} if tank else None}

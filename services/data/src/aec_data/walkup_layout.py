"""One-stair walk-up floor plans for lots too narrow for two stairs, a lift and a corridor.

Pure plan geometry (metres, origin at the plate centre, +y = rear), no IFC, like `floor_layout`, and in the
same plan shape so the model, the price and the drawing read one plan. The stair stands against the left side
wall near the middle of the building with a small hall in front of it. One apartment sits at the street and
one at the back, or a single apartment runs through. The ground floor gives up a strip on the left for the way
in from the street. The side walls carry the floors, so there are no columns and no side windows: on a lot
this narrow the neighbour's wall usually stands against them.
"""
from __future__ import annotations

from typing import Any

from .floor_layout import DOOR_W, EXT_WALL, MIN_AREA_SHARE, PARTITION, STAIR_W

MIN_W, MAX_W = 5.25, 10.1     # plate width: room beside the stair, and as far as a floor spans wall to wall
STAIR_D, HALL_D = 4.0, 1.5
ENTRY_W = 1.5                 # the way in from the street, clear width
MAX_FLOORS = 4                # five storeys need an elevator (NYC BC 3002.4)
MAX_PLATE_M2 = 232.2          # 2,500 sq ft (NYC BC 1006.3.2 item 6)
MIN_ROOM_D = 3.0              # least depth of a room between its windows and the stair
MIN_UNIT_M2 = 30.0
WINDOW_SHARE = 0.9            # ribbon windows cover this much of a facade
BAND = HALL_D + STAIR_D + 3 * PARTITION


def problem(fw: float, fd: float, floors: int) -> str | None:
    """Why this building cannot be a one-stair walk-up, or None."""
    if not MIN_W - 1e-6 <= fw <= MAX_W + 1e-6:
        return f"A walk-up has to be {MIN_W} to {MAX_W} m wide; this is {fw:.1f} m."
    if fd < BAND + 2 * MIN_ROOM_D + EXT_WALL:
        return f"A walk-up has to be at least {BAND + 2 * MIN_ROOM_D + EXT_WALL:.1f} m deep; this is {fd:.1f} m."
    if floors > MAX_FLOORS:
        return f"A walk-up has at most {MAX_FLOORS} floors; this has {floors}."
    if fw * fd > MAX_PLATE_M2 + 0.01:
        return f"With one stair a floor can be at most {MAX_PLATE_M2:.0f} m2; this is {fw * fd:.0f} m2."
    return None


def _unit(steps: list[tuple[float, float, float]], right: float, half_w: float, fronts: int, deepest: float) -> dict[str, Any]:
    """An apartment whose right side is straight and whose left side steps in around the stair. `steps` are
    (y0, y1, left edge) from the street back. cx/cy/w/d are its outer box; `poly` and `area` are the real shape."""
    y0, y1, left = steps[0][0], steps[-1][1], min(s[2] for s in steps)
    poly = [(right, y0), (right, y1)]
    for a, b, x in reversed(steps):
        poly += [(x, b), (x, a)]
    glass = sum(WINDOW_SHARE * (half_w - s[2]) for s in ([steps[0]] if fronts & 1 else []) + ([steps[-1]] if fronts & 2 else []))
    return {"cx": (left + right) / 2, "cy": (y0 + y1) / 2, "w": right - left, "d": y1 - y0, "poly": poly,
            "area": sum((b - a) * (right - x) for a, b, x in steps), "glass_w": glass, "from_window": deepest}


def plan_floor(fw: float, fd: float, n: int, *, ground: bool = False, target_unit_m2: float = 0.0) -> dict[str, Any]:
    """One floor with one or two apartments. No units when the plate does not suit a walk-up."""
    if problem(fw, fd, 1):
        return {"walkup": True, "corridor_w": HALL_D, "units": [], "walls": [], "doors": [], "bearing": [],
                "core": None, "stair2": None}
    p, hw = PARTITION, fw / 2
    left, right, front, rear = -hw + EXT_WALL / 2, hw - EXT_WALL / 2, -fd / 2 + EXT_WALL / 2, fd / 2 - EXT_WALL / 2
    stair_x1 = left + STAIR_W
    beside = stair_x1 + p                                 # the rooms beside the stair start here
    # the back apartment has the strip beside the stair, so the street one gets more depth to match it
    rooms = rear - front - BAND
    strip = (right - beside) * BAND / (right - left)
    street_d = min(rooms - MIN_ROOM_D, max(MIN_ROOM_D, (rooms + strip) / 2))
    hall0 = front + street_d + p                          # clear faces: hall, then stair, then the back rooms
    hall1 = hall0 + HALL_D
    stair0, stair1 = hall1 + p, hall1 + p + STAIR_D
    back0 = stair1 + p
    entry_x1 = left + ENTRY_W
    street_x0 = entry_x1 + p if ground else left

    street = _unit([(front, hall0 - p, street_x0)], right, hw, 1, street_d)
    back = _unit([(hall0, back0, beside), (back0, rear, left)], right, hw, 2, rear - hall0)
    small = min(street["area"], back["area"])
    split = n >= 2 and small >= max(MIN_UNIT_M2, target_unit_m2 * MIN_AREA_SHARE)
    if split:
        units = [street, back]
    else:
        units = [_unit([(front, hall0 - p, street_x0), (hall0 - p, back0, beside), (back0, rear, left)], right, hw, 3,
                       (rear - front) / 2)]

    y_hall, y_stair, y_back, x_side = hall0 - p / 2, hall1 + p / 2, stair1 + p / 2, stair_x1 + p / 2
    walls = [(entry_x1 + p / 2 if ground else -hw, y_hall, hw if split else x_side, y_hall),    # street side of the hall
             (-hw, y_stair, x_side, y_stair), (-hw, y_back, x_side, y_back), (x_side, y_hall, x_side, y_back)]
    doors = [{"wall": 3, "x": x_side, "y": (hall0 + hall1) / 2, "unit": len(units)},
             {"wall": 1, "x": left + STAIR_W / 2, "y": y_stair, "unit": 0, "name": "Stair door"}]
    if ground:
        walls.append((entry_x1 + p / 2, -fd / 2, entry_x1 + p / 2, y_hall))
    if split:                                             # the street apartment opens off the hall, or the way in
        doors.insert(0, {"wall": 4, "x": entry_x1 + p / 2, "y": y_hall - 0.4 - DOOR_W / 2, "unit": 1} if ground
                     else {"wall": 0, "x": left + STAIR_W / 2, "y": y_hall, "unit": 1})
    return {"walkup": True, "corridor_w": HALL_D, "units": units, "walls": walls, "doors": doors,
            "bearing": [1, 2, 3], "core": None, "stair2": None,
            "stair": {"cx": left + STAIR_W / 2, "cy": (stair0 + stair1) / 2, "w": STAIR_W, "d": STAIR_D},
            "hall": {"cx": left + STAIR_W / 2, "cy": (hall0 + hall1) / 2, "w": STAIR_W, "d": HALL_D},
            "entry": {"cx": left + ENTRY_W / 2, "cy": (front + hall0) / 2, "w": ENTRY_W, "d": hall0 - front} if ground else None}


def plan_floors(metrics: dict, counts: list[int], target: float) -> list[dict[str, Any]]:
    """A plan per floor. Every floor has at least one apartment, whatever the program's arithmetic says."""
    fw, fd = float(metrics["plate_w"]), float(metrics["plate_d"])
    if problem(fw, fd, len(counts)):
        counts = [0] * len(counts)
        return [{**plan_floor(0.0, 0.0, 0)} for _ in counts]
    # the ground floor is smallest, so when the program is uneven it is the one with fewer apartments
    return [plan_floor(fw, fd, n, ground=i == 0, target_unit_m2=target) for i, n in enumerate(sorted(counts))]


def outline(fw: float, fd: float, plan: dict[str, Any]) -> dict[str, Any]:
    """The floor as rectangles and wall lines, in the shape `floor_layout.outline` returns: no lift, one stair,
    and on the ground floor the way in."""
    def rect(r: dict) -> list[float]:
        return [round(v, 3) for v in (r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2, r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2)]
    lines = [(w, [d for d in plan["doors"] if d["wall"] == i], i in plan["bearing"]) for i, w in enumerate(plan["walls"])]
    if plan["entry"]:
        x = plan["entry"]["cx"]
        lines.append(((-fw / 2, -fd / 2, x + ENTRY_W / 2, -fd / 2), [{"x": x, "y": -fd / 2}], False))
    return {"units": [{"rect": rect(u), "poly": [[round(x, 3), round(y, 3)] for x, y in u["poly"]],
                       "area_m2": round(u["area"], 1)} for u in plan["units"]],
            "corridor": rect(plan["hall"]), "entry": rect(plan["entry"]) if plan["entry"] else None,
            "core": rect(plan["stair"]), "lift": None, "stairs": [rect(plan["stair"])],
            "walls": [{"a": [round(x0, 3), round(y0, 3)], "b": [round(x1, 3), round(y1, 3)], "t": PARTITION, "core": bearing,
                       "doors": [{"at": [round(d["x"], 3), round(d["y"], 3)], "w": DOOR_W} for d in doors]}
                      for (x0, y0, x1, y1), doors, bearing in lines]}

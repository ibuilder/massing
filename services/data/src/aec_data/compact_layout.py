"""Compact elevator floors for New York lots about 20 to 55 ft wide.

Pure plan geometry (metres, origin at the plate centre, +y = rear), no IFC, in the shape `walkup_layout` uses.
A long corridor with a stair at each end takes most of a floor this small. Here the stair, the lift and a short
hall stand in the middle of the building, where there is no daylight anyway, and the apartments take the street
and the back. The side walls are solid, because on these lots the neighbour usually stands against them.

Two arrangements. `_strip` stacks lift, hall and stair along the left side wall: one apartment at the street and
one at the back. `_centre` lays the hall across the building: two or three at the street, one or two at the back.

Exits follow the 2022 NYC Building Code. Up to six storeys and 2,000 sq ft a floor one stair may serve (BC 1006.3.2
item 7). Anything larger gets two interlocking stairs in one shaft with their doors at least 15 ft apart, which
BC 1007.1.1 exception 3 allows for apartments. Most other places count that as ONE stair, so this layout is offered
only in New York.
"""
from __future__ import annotations

import math
from typing import Any

from .floor_layout import DOOR_W, EXT_WALL, MIN_AREA_SHARE, MIN_UNIT_W, PARTITION, STAIR_W

P = PARTITION
MIN_W, MAX_W = 5.85, 17.0     # plate width
MAX_FLOORS = 12
ONE_STAIR_FLOORS, ONE_STAIR_M2 = 6, 185.8     # BC 1006.3.2 item 7
DOORS_APART = 4.572           # 15 ft, BC 1007.1.1 exception 3.1
HALL_D, PASSAGE = 1.5, 1.2    # hall depth, and the passage beside the lift and stair
LIFT_W, LIFT_D = 2.0, 2.4
STAIR_L = 4.0                 # one stair that turns back on itself
PAIR_W = 2.3                  # two interlocking straight flights and the wall between them
MIN_ROOM_D = 3.0              # least depth between a window and the middle of the building
MIN_UNIT_M2 = 28.0
DOOR_ROOM = 0.15 + DOOR_W / 2            # door centre to the wall beside it
WINDOW_SHARE = 0.9            # ribbon windows cover this much of a facade
COLUMN = 0.7                  # the widest a facade column gets on the ground floor
RISER_W, RISER_D = 0.95, 0.5  # one duct and one pipe side by side
SPAN = 10.1                   # as far as a floor spans between walls without columns


def pair_length(f2f: float) -> float:
    """Length of a straight flight between floors (7 in risers, 11 in treads) with a 44 in landing at each end."""
    return (math.ceil(f2f / 0.178 - 1e-9) - 1) * 0.279 + 2 * 1.12


def exits(fw: float, fd: float, floors: int) -> int:
    return 1 if floors <= ONE_STAIR_FLOORS and fw * fd <= ONE_STAIR_M2 + 0.01 else 2


def problem(fw: float, fd: float, floors: int, f2f: float = 3.1) -> str | None:
    """Why this building cannot have a compact elevator plan, or None."""
    if not MIN_W - 1e-6 <= fw <= MAX_W + 1e-6:
        return f"A compact elevator building has to be {MIN_W:g} to {MAX_W:g} m wide; this is {fw:.1f} m."
    if floors > MAX_FLOORS:
        return f"A compact elevator building has at most {MAX_FLOORS} floors; this has {floors}."
    if not _typical(fw, fd, floors, 1, 0.0, f2f):
        return f"A compact elevator building does not fit on a floor {fw:.1f} by {fd:.1f} m."
    return None


def _unit(bands: list[tuple[float, float, float, float]], fw: float, end: int) -> dict[str, Any]:
    """An apartment from (y0, y1, x0, x1) bands stacked from the street back. `end` is -1 at the street, 1 at the back."""
    bands = [b for b in bands if b[1] - b[0] > 1e-6]
    y0, y1 = bands[0][0], bands[-1][1]
    left, right = min(b[2] for b in bands), max(b[3] for b in bands)
    raw = [p for a, b, _, x in bands for p in ((x, a), (x, b))] + [p for a, b, x, _ in reversed(bands) for p in ((x, b), (x, a))]
    poly: list[tuple[float, float]] = []
    for q in raw:                                          # drop points that sit on a straight run
        while len(poly) > 1 and (abs(poly[-2][0] - poly[-1][0]) < 1e-9 and abs(poly[-1][0] - q[0]) < 1e-9
                                 or abs(poly[-2][1] - poly[-1][1]) < 1e-9 and abs(poly[-1][1] - q[1]) < 1e-9):
            poly.pop()
        if not poly or math.dist(poly[-1], q) > 1e-9:
            poly.append(q)
    _, _, a, b = bands[0 if end < 0 else -1]
    glass = max(0.0, min(b, WINDOW_SHARE * fw / 2) - max(a, -WINDOW_SHARE * fw / 2))
    return {"cx": (left + right) / 2, "cy": (y0 + y1) / 2, "w": right - left, "d": y1 - y0, "poly": poly,
            "area": sum((y - x) * (d - c) for x, y, c, d in bands), "glass_w": glass, "from_window": y1 - y0,
            "front": (a, b), "bands": bands, "end": end}


def _box(x0: float, y0: float, x1: float, y1: float) -> dict[str, float]:
    return {"cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2, "w": x1 - x0, "d": y1 - y0}


def _frame(fw: float, fd: float) -> tuple[float, float, float, float]:
    e = EXT_WALL / 2
    return -fw / 2 + e, fw / 2 - e, -fd / 2 + e, fd / 2 - e


def _finish(fw: float, units: list, walls: list, doors: list, bearing: list, **k: Any) -> dict[str, Any]:
    if k["stairs"]:                                        # risers stand in the back apartment, against the back of the stair
        x0, y1 = min(s["cx"] - s["w"] / 2 for s in k["stairs"]), max(s["cy"] + s["d"] / 2 for s in k["stairs"]) + P
        x0 = P / 2 if x0 > -fw / 2 + EXT_WALL else x0      # a stair in the middle has a wall between apartments behind it
        k["riser"] = _box(x0, y1, x0 + RISER_W, y1 + RISER_D)
    return {"walkup": False, "compact": True, "party": True, "units": units, "doors": doors,
            "walls": walls, "bearing": bearing, "core": None, "stair2": None, "service": None, "entry": None,
            "columns": [], **k}


def _strip(fw: float, fd: float, n: int, ground: bool, stairs: int, f2f: float) -> dict[str, Any] | None:
    """Lift, hall and stair along the left side wall. One or two apartments."""
    left, right, street, back = _frame(fw, fd)
    hw, hd = fw / 2, fd / 2
    sw = STAIR_W if stairs == 1 else PAIR_W
    sl = STAIR_L if stairs == 1 else pair_length(f2f)
    sx = left + sw                                         # the strip's inner face, then the passage beside it
    px0, px1 = sx + P, sx + P + PASSAGE
    core = LIFT_D + sl + P + (HALL_D + P if stairs == 1 else 0.0)
    rooms = back - street - core - 2 * P
    if rooms < 2 * MIN_ROOM_D or right - px1 - P < 0.3 or n > 2:
        return None
    wide, by_core, by_pass = right - left, right - px0, right - px1 - P

    def lay(front_d: float) -> tuple:
        lift0 = street + front_d + P
        lift1 = lift0 + LIFT_D
        hall0, hall1 = (lift1 + P, lift1 + P + HALL_D) if stairs == 1 else (lift0, lift1 + P + sl)
        stair0 = hall1 + P if stairs == 1 else lift1 + P
        return lift0, lift1, hall0, hall1, stair0, stair0 + sl

    # share the floor evenly: the two flanks beside the core are not the same size
    if stairs == 1:
        front_d = (rooms * wide + by_core * (sl + P) - by_core * (LIFT_D + P) - by_pass * (HALL_D + P)) / (2 * wide)
    else:
        front_d = rooms / 2
    front_d = min(rooms - MIN_ROOM_D, max(MIN_ROOM_D, front_d))
    lift0, lift1, hall0, hall1, stair0, stair1 = lay(front_d)
    split = hall1 + P / 2 if stairs == 1 else (hall0 + hall1) / 2
    roomy = right - px1 - P >= MIN_UNIT_W                  # the ground floor can still hold a street apartment
    lone = ground and not roomy

    mid = (px0 + px1) / 2
    if stairs == 1:
        f_bands = [(street, lift0 - P, left, right), (lift0 - P, hall0 - P, px0, right), (hall0 - P, hall1, px1 + P, right)]
        b_bands = [(hall1 + P, stair1 + P, px0, right), (stair1 + P, back, left, right)]
        join = [(hall1, hall1 + P, px1 + P, right)]
    else:
        f_bands = [(street, lift0 - P, left, right), (lift0 - P, split - P / 2, px1 + P, right)]
        b_bands = [(split + P / 2, stair1 + P, px1 + P, right), (stair1 + P, back, left, right)]
        join = [(split - P / 2, split + P / 2, px1 + P, right)]

    entry = service = None
    if ground:
        entry = _box(px0, street, right if lone else px1, hall0 - P if lone and stairs == 1 else hall0)
        service = {**_box(left, street, sx, lift0 - P), "front": (left, sx)}
        f_bands = [(street, hall1 if stairs == 1 else split - P / 2, px1 + P, right)]
        if lone and stairs == 2:                           # the back apartment takes the whole flank
            entry = _box(px0, street, right, lift0 - P)
            b_bands = [(lift0, stair1 + P, px1 + P, right), (stair1 + P, back, left, right)]
    hall_x1 = right if lone and stairs == 1 else px1
    hall = _box(left if stairs == 1 else px0, hall0, hall_x1, hall1)

    x_side, x_pass = sx + P / 2, px1 + P / 2
    walls: list[tuple[float, float, float, float]] = []
    doors: list[dict] = []

    def wall(*w: float) -> int:
        walls.append(w)
        return len(walls) - 1

    bearing = [wall(x_side, lift0 - P / 2, x_side, hall0 - P / 2 if stairs == 1 else stair1 + P / 2),
               wall(-hw, lift0 - P / 2, x_side, lift0 - P / 2), wall(-hw, stair1 + P / 2, x_side, stair1 + P / 2)]
    through = n == 1 and not ground
    if stairs == 1:
        front = wall(-hw, hall0 - P / 2, hw if lone else x_side if ground else x_pass, hall0 - P / 2)
        rear = wall(-hw, hall1 + P / 2, x_pass if through else hw, hall1 + P / 2)
        side = wall(x_side, hall1 + P / 2, x_side, stair1 + P / 2)
        bearing += [rear, side]
        doors += [{"wall": rear, "x": left + sw / 2, "y": hall1 + P / 2, "unit": 0, "name": "Stair door"},
                  {"wall": front, "x": left + sw / 2, "y": hall0 - P / 2, "unit": 0, "name": "Elevator door"}]
        if not lone:
            pw = wall(x_pass, -hd if ground else hall0 - P / 2, x_pass, hall1 + P / 2)
        else:
            doors.append({"wall": front, "x": mid, "y": hall0 - P / 2, "unit": 0, "name": "Lobby door"})
        back_door = {"wall": rear, "x": mid, "y": hall1 + P / 2}
        front_door = {"wall": pw, "x": x_pass, "y": hall0 - P - DOOR_ROOM - 0.3} if ground and not lone else \
            {"wall": front, "x": mid, "y": hall0 - P / 2}
    else:
        between = wall(-hw, lift1 + P / 2, x_side, lift1 + P / 2)
        bearing.append(between)
        rear = wall(x_side, stair1 + P / 2, x_pass, stair1 + P / 2)
        pw = wall(x_pass, -hd if ground and not lone else lift0 - P / 2, x_pass, stair1 + P / 2)
        for y, nm in ((lift0 + LIFT_D / 2, "Elevator door"), (stair0 + DOOR_ROOM, "Stair 1 door"), (stair1 - DOOR_ROOM, "Stair 2 door")):
            doors.append({"wall": bearing[0], "x": x_side, "y": y, "unit": 0, "name": nm})
        front = wall(x_side, lift0 - P / 2, hw if lone else x_pass, lift0 - P / 2) if lone or not ground else -1
        if lone:
            doors.append({"wall": front, "x": mid, "y": lift0 - P / 2, "unit": 0, "name": "Lobby door"})
        elif not through:
            wall(x_pass, split, hw, split)
        back_door = {"wall": rear, "x": mid, "y": stair1 + P / 2}
        front_door = {"wall": pw, "x": x_pass, "y": lift0 + LIFT_D / 2} if ground else {"wall": front, "x": mid, "y": lift0 - P / 2}
    if ground:
        s = wall(x_side, -hd, x_side, lift0 - P / 2)
        doors.append({"wall": s, "x": x_side, "y": lift0 - P - DOOR_ROOM - 0.3, "unit": 0, "name": "Services door"})

    if through:
        units = [_unit(f_bands + join + b_bands, fw, -1)]
        units[0]["glass_w"] *= 2
        units[0]["from_window"] = (back - street) / 2
        units[0]["back"] = (left, right)
        doors.append({**front_door, "unit": 1})
    else:
        units, back_unit = [], _unit(b_bands, fw, 1)
        if not lone:
            units.append(_unit(f_bands, fw, -1))
            doors.append({**front_door, "unit": 1})
        units.append(back_unit)
        doors.append({**back_door, "unit": len(units)})
    lift = _box(left + (sw - LIFT_W) / 2, lift0, left + (sw + LIFT_W) / 2, lift1)
    return _finish(fw, units, walls, doors, bearing, corridor_w=HALL_D if stairs == 1 else PASSAGE, hall=hall, entry=entry,
                   service=service, lift=lift, stairs=_flights(_box(left, stair0, sx, stair1), stairs))


def _flights(shaft: dict, stairs: int) -> list[dict[str, float]]:
    """The shaft itself, or its two interlocking flights side by side along its length."""
    if stairs == 1:
        return [shaft]
    x0, x1 = shaft["cx"] - shaft["w"] / 2, shaft["cx"] + shaft["w"] / 2
    y0, y1 = shaft["cy"] - shaft["d"] / 2, shaft["cy"] + shaft["d"] / 2
    if shaft["d"] > shaft["w"]:
        return [_box(x0, y0, shaft["cx"] - P / 2, y1), _box(shaft["cx"] + P / 2, y0, x1, y1)]
    return [_box(x0, y0, x1, shaft["cy"] - P / 2), _box(x0, shaft["cy"] + P / 2, x1, y1)]


def _centre(fw: float, fd: float, n: int, ground: bool, stairs: int, f2f: float, rooms: bool = False) -> dict[str, Any] | None:
    """A short hall across the middle, lift on its street side, stair behind it. Three to five apartments:
    two at the street and one or two behind, or three and two. The ground floor has the way in instead of the
    middle street apartment, and a services room where the space left of it is too narrow to live in, or `rooms` asks for one."""
    if not 3 <= n <= 5:
        return None
    left, right, street, back = _frame(fw, fd)
    hw, hd, width = fw / 2, fd / 2, right - left
    nf, nr = (3 if n == 5 else 2), (1 if n == 3 else 2)
    sw = STAIR_W if stairs == 1 else PAIR_W
    sl = STAIR_L if stairs == 1 else pair_length(f2f)
    if width / nf < MIN_UNIT_W + P:
        return None
    room = 2 * DOOR_ROOM                                   # hall frontage a door needs
    third = width / 6
    lx = max(0.0, 2 * P + LIFT_W / 2 + room - third) if nf == 3 else 0.0      # lift centre: leaves the middle one a door
    l0, l1 = lx - LIFT_W / 2 - P, lx + LIFT_W / 2 + P                          # lift with its walls
    sc = left + sl / 2 if nr == 1 else 0.0
    s0, s1 = sc - sl / 2 - P, sc + sl / 2 + P
    if nr == 1:
        s0 = left
    way1, way0 = l0, l0 - PASSAGE                          # the way in from the street, on the ground floor
    need_r = max(s1 + room, max(l1, third + P / 2 if nf == 3 else 0.0) + room)
    need_l = min(s0 - room if nr == 2 else 0.0, (-third - P / 2 if nf == 3 else l0) - room, way0)
    if need_r > right + 1e-6 or need_l < left - 1e-6:
        return None
    ha = left if need_l - left < 0.9 or nr == 1 else need_l      # a sliver beside the hall goes to the hall
    hb = right if right - need_r < 0.9 else need_r

    # put the hall where street and back apartments come out the same size
    lift_a, hall_a = (l1 - l0) * (LIFT_D + P), (hb - ha + (P if ha > left else 0) + (P if hb < right else 0)) * (HALL_D + P)
    stair_a = (s1 - s0) * (sw + P)
    lo, hi = street + MIN_ROOM_D + LIFT_D + 2 * P + HALL_D, back - MIN_ROOM_D - sw - 2 * P
    if lo > hi:
        return None
    # width * (y - street) - lift_a - hall_a over nf == width * (back - y - P) - stair_a over nr
    y = ((width * (back - P) - stair_a) * nf + (width * street + lift_a + hall_a) * nr) / (width * (nf + nr))
    hall1 = min(hi, max(lo, y))
    hall0 = hall1 - HALL_D
    lift1, lift0 = hall0 - P, hall0 - P - LIFT_D
    stair0, stair1 = hall1 + P, hall1 + P + sw

    walls: list[tuple[float, float, float, float]] = []
    doors: list[dict] = []

    def wall(*w: float) -> int:
        walls.append(w)
        return len(walls) - 1

    yf, yd = hall0 - P / 2, hall1 + P / 2
    demise = wall(-hw, yd, hw, yd)
    bearing = [demise]
    x_way = way0 - P / 2
    a_end, b_end = (-hw if ha == left else ha - P / 2), (hw if hb == right else hb + P / 2)
    if ground:
        f_left, f_right = wall(a_end, yf, x_way, yf), wall(l0 + P / 2, yf, b_end, yf)
        way = wall(x_way, -hd, x_way, yf)
        bearing.append(wall(l0 + P / 2, -hd, l0 + P / 2, yf))
    else:
        f_left = f_right = wall(a_end, yf, b_end, yf)
        bearing.append(wall(l0 + P / 2, lift0 - P / 2, l0 + P / 2, yf))
    bearing += [wall(l0 + P / 2, lift0 - P / 2, l1 - P / 2, lift0 - P / 2), wall(l1 - P / 2, lift0 - P / 2, l1 - P / 2, yf)]
    if ha > left:
        wall(ha - P / 2, yf, ha - P / 2, yd)
    if hb < right:
        wall(hb + P / 2, yf, hb + P / 2, yd)
    if nr == 2:
        bearing.append(wall(s0 + P / 2, yd, s0 + P / 2, stair1 + P / 2))
    bearing += [wall(s1 - P / 2, yd, s1 - P / 2, stair1 + P / 2),
                wall(-hw if nr == 1 else s0 + P / 2, stair1 + P / 2, s1 - P / 2, stair1 + P / 2)]
    if nr == 2:
        wall(0.0, stair1 + P / 2, 0.0, hd)

    units: list[dict] = []
    service = entry = None
    beside_l = [(hall0 - P, hall1, left, ha - P)] if ha > left else []
    beside_r = [(hall0 - P, hall1, hb + P, right)] if hb < right else []
    front_y = lift0 - P

    def put(u: dict, w: int, x: float, y: float) -> None:
        units.append(u)
        doors.append({"wall": w, "x": x, "y": y, "unit": len(units)})

    if ground:
        entry = _box(way0, street, way1, hall0)
        if way0 - P - left >= MIN_UNIT_W and not rooms:
            put(_unit([(street, hall0 - P, left, way0 - P), *beside_l], fw, -1), way, x_way, hall0 - P - DOOR_ROOM - 0.3)
        else:
            u = _unit([(street, hall0 - P, left, way0 - P), *beside_l], fw, -1)
            service = {k: u[k] for k in ("cx", "cy", "w", "d", "poly", "area", "front")}
            doors.append({"wall": way, "x": x_way, "y": hall0 - P - DOOR_ROOM - 0.3, "unit": 0, "name": "Services door"})
        put(_unit([(street, front_y, way1, right), (front_y, hall0 - P, l1, right), *beside_r], fw, -1),
            f_right, l1 + DOOR_ROOM, yf)
    elif nf == 2:
        wall(0.0, -hd, 0.0, lift0 - P / 2)
        put(_unit([(street, front_y, left, -P / 2), (front_y, hall0 - P, left, l0), *beside_l], fw, -1), f_left, l0 - DOOR_ROOM, yf)
        put(_unit([(street, front_y, P / 2, right), (front_y, hall0 - P, l1, right), *beside_r], fw, -1), f_right, l1 + DOOR_ROOM, yf)
    else:
        wall(-third, -hd, -third, yf)
        wall(third, -hd, third, yf if third > l1 - P / 2 + 1e-6 else lift0 - P / 2)
        r0 = max(third + P / 2, l1)
        put(_unit([(street, hall0 - P, left, -third - P / 2), *beside_l], fw, -1), f_left, -third - P / 2 - DOOR_ROOM, yf)
        put(_unit([(street, front_y, -third + P / 2, third - P / 2), (front_y, hall0 - P, -third + P / 2, l0)], fw, -1),
            f_left, l0 - DOOR_ROOM, yf)
        put(_unit([(street, front_y, third + P / 2, right), (front_y, hall0 - P, r0, right), *beside_r], fw, -1), f_right, r0 + DOOR_ROOM, yf)
    if nr == 2:
        put(_unit([(stair0, stair1 + P, left, s0), (stair1 + P, back, left, -P / 2)], fw, 1), demise, s0 - DOOR_ROOM, yd)
        put(_unit([(stair0, stair1 + P, s1, right), (stair1 + P, back, P / 2, right)], fw, 1), demise, s1 + DOOR_ROOM, yd)
    else:
        put(_unit([(stair0, stair1 + P, s1, right), (stair1 + P, back, left, right)], fw, 1), demise, s1 + DOOR_ROOM, yd)
    doors.append({"wall": f_right, "x": lx, "y": yf, "unit": 0, "name": "Elevator door"})
    if stairs == 1:
        doors.append({"wall": demise, "x": sc, "y": yd, "unit": 0, "name": "Stair door"})
    else:
        doors += [{"wall": demise, "x": sc + s * (sl / 2 - DOOR_ROOM), "y": yd, "unit": 0, "name": f"Stair {i} door"}
                  for i, s in ((1, -1), (2, 1))]
    # columns where the apartments meet, at the facades: the side walls and the core carry the rest
    e = 0.2
    beside = -third                                        # clear of the way in on the ground floor
    if way0 - COLUMN / 2 < beside < way1 + COLUMN / 2:
        beside = min(way0 - P - COLUMN / 2, way1 + P + COLUMN / 2, key=lambda x: abs(x - beside))
    columns = [(x, -hd + EXT_WALL / 2 + e) for x in ((0.0,) if nf == 2 else (beside, third))] + [(0.0, hd - EXT_WALL / 2 - e)]
    return _finish(fw, units, walls, doors, bearing, corridor_w=HALL_D, hall=_box(ha, hall0, hb, hall1), entry=entry,
                   service=service, lift=_box(lx - LIFT_W / 2, lift0, lx + LIFT_W / 2, lift1), columns=columns,
                   stairs=_flights(_box(sc - sl / 2, stair0, sc + sl / 2, stair1), stairs))


def _typical(fw: float, fd: float, floors: int, n: int, target: float, f2f: float) -> tuple | None:
    """(arrangement, apartments a floor, plan) for the upper floors: the most apartments, up to `n`, that are not
    much smaller than `target`. Every floor uses one arrangement, so stairs, lift and walls stand over each other."""
    stairs, least = exits(fw, fd, floors), max(MIN_UNIT_M2, target * MIN_AREA_SHARE)
    fallback = None
    for k in (5, 4, 3, 2, 1):
        make = _centre if k > 2 else _strip
        if k == 1 and fallback:                            # one apartment a floor only where two do not fit
            break
        if make is _strip and fw > SPAN:                   # too wide to carry the floors from wall to wall
            continue
        plan, low = make(fw, fd, k, False, stairs, f2f), make(fw, fd, k, True, stairs, f2f)
        if not plan or not low or not low["units"] or min(u["area"] for u in plan["units"] + low["units"]) < MIN_UNIT_M2:
            continue
        fallback = (make, k, plan)
        if k <= n and min(u["area"] for u in plan["units"]) >= least:
            return fallback
    return fallback                                        # fewer were asked for than this floor can be cut into


def plan_floors(metrics: dict, program: int, target: float) -> list[dict[str, Any]]:
    """A plan per floor: the ground floor with its way in, then the same plan on every floor above."""
    fw, fd, floors = float(metrics["plate_w"]), float(metrics["plate_d"]), int(metrics["floors"])
    f2f = float(metrics.get("floor_to_floor") or 3.1)
    empty = _finish(fw, [], [], [], [], corridor_w=HALL_D, hall=None, lift=None, stairs=[])
    if problem(fw, fd, floors, f2f):
        return [empty] * floors
    made = _typical(fw, fd, floors, max(1, math.ceil(program / floors)), target, f2f)
    assert made
    make, n, plan = made
    ground = make(fw, fd, n, True, exits(fw, fd, floors), f2f, **({"rooms": True} if make is _centre and metrics.get("ground_rooms") else {}))
    return [{**ground, "columns": plan["columns"]}] + [plan] * (floors - 1)


def outline(fw: float, fd: float, plan: dict[str, Any]) -> dict[str, Any]:
    """The floor as rectangles and wall lines, in the shape `floor_layout.outline` returns."""
    def rect(r: dict) -> list[float]:
        return [round(v, 3) for v in (r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2, r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2)]
    lines = [(w, [d for d in plan["doors"] if d["wall"] == i], i in plan["bearing"]) for i, w in enumerate(plan["walls"])]
    if e := plan["entry"]:
        x, half = e["cx"], e["w"] / 2
        lines.append(((x - half, -fd / 2, x + half, -fd / 2), [{"x": x, "y": -fd / 2}], False))
    boxes = [rect(s) for s in plan["stairs"]]
    shaft = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
    return {"units": [{"rect": rect(u), "poly": [[round(x, 3), round(y, 3)] for x, y in u["poly"]],
                       "area_m2": round(u["area"], 1)} for u in plan["units"]],
            "corridor": rect(plan["hall"]), "entry": rect(plan["entry"]) if plan["entry"] else None,
            "service": rect(plan["service"]) if plan["service"] else None,
            "core": shaft, "lift": rect(plan["lift"]), "stairs": boxes,
            "columns": [[round(x, 3), round(y, 3)] for x, y in plan["columns"]],
            "walls": [{"a": [round(x0, 3), round(y0, 3)], "b": [round(x1, 3), round(y1, 3)], "t": P, "core": carries,
                       "doors": [{"at": [round(d["x"], 3), round(d["y"], 3)], "w": DOOR_W} for d in doors]}
                      for (x0, y0, x1, y1), doors, carries in lines]}

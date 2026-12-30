"""Rooms inside a planned apartment: bedrooms, living room, kitchen, baths and storage.

Pure plan geometry (metres), no IFC, on top of `floor_layout` and `walkup_layout` plans. Bedrooms and the living
room get the windows; baths, storage and the kitchen take the dark side near the entry door. An apartment is
tried with the most bedrooms its floor area suits, then with fewer, until every room is a usable size, so a
bedroom that is counted is one that was drawn.

Each layout is worked out in its own frame: u runs along the window wall, v from the window into the building.
"""
from __future__ import annotations

import functools
import math
from typing import Any

from .floor_layout import DOOR_W, PARTITION, unit_area

T = 0.1                       # partition inside an apartment
ROOM_DOOR = 0.86              # gives 32 in clear
BED_W, BED_MAX_W = 2.75, 3.4
BED_D, BED_MAX_D = 2.75, 4.6
LIVING_W, LIVING_M2 = 3.0, 14.0
LIVING_LIKES = 3.8            # width the living room gets before bedrooms grow past their least
BATH_D, BATH_MIN_D = 2.2, 1.7
BATH_DEPTHS = (BATH_D, 2.6, 3.0)  # deeper where a column takes part of it
HALL = 0.95
COUNTER_D, COUNTER_MAX = 0.62, 3.0
CLOSET_D = 1.1                # shallowest storage room its door still fits
ENTRY = 1.2                   # clear floor inside the entry door
BY_AREA = (50.0, 72.0, 95.0)  # least apartment area for one, two and three bedrooms
OFF = 0.1 + ROOM_DOOR / 2     # door centre from the corner beside it

Box = tuple[float, float, float, float]
#: (length along its wall, depth out from it, clear floor in front) of what a bath holds
SIZES = {"Tub": (1.52, 0.76, 0.0), "Shower": (0.9, 0.9, 0.0), "Toilet": (0.4, 0.7, 0.45), "Washbasin": (0.45, 0.42, 0.45)}


def _down(x: float) -> float:
    return math.floor(x * 1000 + 1e-6) / 1000


def _meet(a: Box, b: Box) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1e-6 and min(a[3], b[3]) - max(a[1], b[1]) > 1e-6


def _spots(kind: str, w: float, d: float) -> list[tuple[Box, Box]]:
    """Places against a wall of a w x d bath for one fixture, each with the clear floor in front of it."""
    long, deep, front = SIZES[kind]
    out: list[tuple[Box, Box]] = []
    for wall in ("back", "right", "left", "front"):
        run, across = (w, d) if wall in ("back", "front") else (d, w)
        if long > run or deep + front > across:
            continue
        steps = int((run - long) / 0.1 + 1e-9)
        for a in [run - long - k * 0.1 for k in range(steps + 1)] + [0.0]:
            b = a + long
            if wall == "back":
                out.append(((a, d - deep, b, d), (a, d - deep - front, b, d - deep)))
            elif wall == "right":
                out.append(((w - deep, a, w, b), (w - deep - front, a, w - deep, b)))
            elif wall == "left":
                out.append(((0.0, a, deep, b), (deep, a, deep + front, b)))
            else:
                out.append(((a, 0.0, b, deep), (a, deep, b, deep + front)))
    return out


@functools.lru_cache(maxsize=4096)
def _bath(w: float, d: float, door: tuple[str, float], columns: tuple[Box, ...]) -> tuple[tuple[str, Box], ...] | None:
    """A tub (or a shower where no tub fits), a toilet and a washbasin, clear of the door, the columns and each
    other. `door` is on the "left" or "front" wall, at a distance along it. None when they do not fit."""
    at, half = door[1], ROOM_DOOR / 2
    swing = (0.0, at - half, 0.55, at + half) if door[0] == "left" else (at - half, 0.0, at + half, 0.55)

    def free(kind: str, solid: list[Box], kept: list[Box]) -> list[tuple[Box, Box]]:
        return [(box, clear) for box, clear in _spots(kind, w, d)
                if not any(_meet(box, o) for o in (*solid, *kept, *columns, swing))
                and not any(_meet(clear, o) for o in (*solid, *columns))]
    for wash in ("Tub", "Shower"):
        for first, _ in free(wash, [], []):
            for seat, room in free("Toilet", [first], []):
                if basin := free("Washbasin", [first, seat], [room]):
                    return ((wash, first), ("Toilet", seat), ("Washbasin", basin[0][0]))
    return None


class _Flat:
    """One apartment's rooms, being drawn in its own frame. `columns` are the ones standing in it."""

    def __init__(self, columns: tuple[Box, ...] = ()) -> None:
        self.columns = columns
        self.fits = True
        self.rooms: list[dict[str, Any]] = []
        self.walls: list[Box] = []
        self.doors: list[tuple[int, float, float]] = []
        self.fixtures: list[tuple[str, Box]] = []

    def room(self, name: str, *parts: Box) -> float:
        """A room made of rectangles that do not overlap, the main one first. Empty ones are left out."""
        parts = tuple(p for p in parts if p[2] - p[0] > 0.01 and p[3] - p[1] > 0.01)
        area = sum((p[2] - p[0]) * (p[3] - p[1]) for p in parts)
        self.rooms.append({"name": name, "parts": parts, "area": area})
        return area

    def _door(self, u: float, v: float, way: tuple[float, float]) -> None:
        self.doors.append((len(self.walls) - 1, u, v))
        a, b = way
        self.fits &= not any(_meet((u - a, v - b, u + a, v + b), c) for c in self.columns)

    def across(self, v: float, u0: float, u1: float, *doors: float) -> None:
        self.walls.append((u0, v, u1, v))
        for u in doors:
            self._door(u, v, (ROOM_DOOR / 2, 0.6))

    def along(self, u: float, v0: float, v1: float, *doors: float) -> None:
        self.walls.append((u, v0, u, v1))
        for v in doors:
            self._door(u, v, (0.6, ROOM_DOOR / 2))

    def bath(self, u0: float, v0: float, u1: float, v1: float, door: tuple[str, float]) -> None:
        self.room("Bath", (u0, v0, u1, v1))
        # to the millimetre, so equal baths are worked out once: columns outward, the room inward
        inside = tuple((_down(a - u0), _down(b - v0), -_down(u0 - c), -_down(v0 - e))
                       for a, b, c, e in self.columns if _meet((a, b, c, e), (u0, v0, u1, v1)))
        got = _bath(_down(u1 - u0), _down(v1 - v0), (door[0], round(door[1], 3)), inside)
        self.fits &= got is not None
        self.fixtures += [(name, (a + u0, b + v0, c + u0, e + v0)) for name, (a, b, c, e) in got or ()]

    def counter(self, u0: float, v0: float, u1: float, v1: float, least: float, keep: str) -> bool:
        """The longest clear run of a strip along a wall, up to COUNTER_MAX, at its `keep` end ("low" or "high")."""
        axis = 0 if u1 - u0 > v1 - v0 else 1
        strip = (u0, v0, u1, v1)
        runs = [(strip[axis], strip[axis + 2])]
        for c in self.columns:
            if _meet(c, strip):
                runs = [r for a, b in runs for r in ((a, min(b, c[axis])), (max(a, c[axis + 2]), b)) if r[1] - r[0] > 1e-6]
        if not runs:
            return False
        a, b = max(runs, key=lambda r: (round(min(COUNTER_MAX, r[1] - r[0]), 3), r[1] if keep == "high" else -r[0]))
        a, b = (a, min(b, a + COUNTER_MAX)) if keep == "low" else (max(a, b - COUNTER_MAX), b)
        if b - a < least - 1e-6:
            return False
        self.fixtures.append(("Kitchen counter", (a, v0, b, v1) if axis == 0 else (u0, a, u1, b)))
        return True


def _bed_width(room: float, n: int) -> float:
    return min(BED_MAX_W, max(BED_W, (room - LIVING_LIKES) / n - T))


def _one_sided(w: float, d: float, door: tuple[str, float, float], beds: int, columns: tuple[Box, ...] = (),
               deep: float = BATH_D) -> _Flat | None:
    """An apartment with windows on one side. `door` is ("back", u0, u1) in the wall opposite the windows, or
    ("left", v0, v1) in the wall at u = 0 near the back. `deep` is how deep a bath may be."""
    f = _Flat(columns)
    back = door[0] == "back"
    if beds == 0:
        bw = min(1.8, max(1.35, w * 0.3))
        gap = w - bw - T                                  # way past the bath
        s = 0.0 if gap >= (door[2] + 0.1 if back else ENTRY) else ENTRY
        v0, v1 = d - s - deep, d - s
        if gap < 0.92 or v0 < 2.0:
            return None
        f.bath(w - bw, v0, w, v1, ("left", OFF))
        f.along(w - bw - T / 2, v0 - T, v1 + (T if s else 0), v0 + OFF)
        f.across(v0 - T / 2, w - bw, w)
        if s:
            f.across(v1 + T / 2, w - bw, w)
        end = d - 0.6 if back else door[1] - 0.15
        if gap - COUNTER_D < 0.92 or s:                   # too tight to pass a counter beside the bath
            end = min(end, v0 - T)
        ok = f.counter(0.0, 1.0, COUNTER_D, end, 1.5, "high")
        area = f.room("Living and kitchen", (0.0, 0.0, w, v0 - T), (0.0, v0 - T, gap, min(d, v1 + T)), (0.0, v1 + T, w, d))
        return f if ok and f.fits and area >= LIVING_M2 else None

    b = _bed_width(w, beds)
    lw = w - beds * (b + T)
    if lw < LIVING_W - 1e-6:
        return None
    x0 = dl = 0.0
    if beds > 1:                                          # one bedroom on the entry side, the entry behind it
        dl = min(BED_MAX_D, d - T - 2.25)
        if dl < BED_D:
            return None
        f.room("Bedroom", (0.0, 0.0, b, dl))
        f.along(b + T / 2, 0.0, dl + T, dl - OFF)
        f.across(dl + T / 2, 0.0, b)
        x0 = b + T
    x1 = x0 + lw
    r0 = x1 + T
    if beds < 3:                                          # bedroom, storage and bath, each opening off the living room
        db = min(BED_MAX_D, d - T - (BATH_MIN_D if deep == BATH_D else deep))
        if db < BED_D:
            return None
        rest = d - db - T
        store = rest - deep - T
        if 0.55 <= store < CLOSET_D:                      # nearly a storage room: take the rest from the bedroom
            db, rest, store = db - (CLOSET_D - store), rest + CLOSET_D - store, CLOSET_D
        elif 0.0 < store < 0.55:                          # not worth a room: give it to the bedroom
            db, rest, store = db + store, rest - store, 0.0
        elif store <= 0.0:
            store = 0.0
        bath0 = d - (deep if store else rest)
        f.room("Bedroom", (r0, 0.0, w, db))
        doors = [db - OFF, bath0 + OFF]
        f.across(db + T / 2, r0, w)
        if store:
            f.room("Storage", (r0, db + T, w, db + T + store))
            f.across(bath0 - T / 2, r0, w)
            doors.append(db + T + store / 2)
        f.bath(r0, bath0, w, d, ("left", OFF))
        f.along(x1 + T / 2, 0.0, d, *doors)
    else:                                                 # two bedrooms, a hall behind them, baths behind that
        db = min(BED_MAX_D, d - 2 * T - HALL - (BATH_MIN_D if deep == BATH_D else deep))
        if db < BED_D:
            return None
        h0, h1 = db + T, db + T + HALL
        f.room("Bedroom", (r0, 0.0, r0 + b, db))
        f.room("Bedroom", (r0 + b + T, 0.0, w, db))
        f.room("Hall", (x1, h0, w, h1))
        f.along(x1 + T / 2, 0.0, h0)
        f.along(r0 + b + T / 2, 0.0, db)
        f.across(db + T / 2, r0, w, r0 + OFF, r0 + b + T + OFF)
        ends = [r0, r0 + 1.8 + T, r0 + 3.6 + 2 * T]
        f.across(h1 + T / 2, x1, w, r0 + 0.9, ends[1] + 0.9, (ends[2] + w) / 2)
        f.along(x1 + T / 2, h1 + T, d)
        for a in ends[:2]:
            f.bath(a, h1 + T, a + 1.8, d, ("front", 0.9))
            f.along(a + 1.8 + T / 2, h1 + T, d)
        f.room("Storage", (ends[2], h1 + T, w, d))
    if beds == 1:
        ok = f.counter(0.0, 1.0, COUNTER_D, d - 0.6 if back else door[1] - 0.15, 2.1, "high")
    else:
        ok = f.counter(door[2] + 0.15 if back else ENTRY, d - COUNTER_D, x1, d, 2.1, "high")
    area = f.room("Living and kitchen", (x0, 0.0, x1, d), (0.0, dl + T, x0, d) if beds > 1 else (0.0, 0.0, 0.0, 0.0))
    return f if ok and f.fits and area >= LIVING_M2 else None


def _around_stair(w: float, r: float, d: float, s: float, beds: int) -> _Flat | None:
    """The back of a walk-up: a full-width part `r` deep at the windows, then a strip from u = `s` beside the
    stair back to v = `d`, where the entry door is on its left."""
    f = _Flat()
    b = _bed_width(w, beds) if beds else 0.0
    lw = w - beds * (b + T)
    strip = w - s
    if lw < LIVING_W - 1e-6 or beds > 2:
        return None
    db = r - T if r - T <= BED_MAX_D + 0.9 else BED_MAX_D
    if beds and db < BED_D:
        return None
    if beds:
        f.room("Bedroom", (0.0, 0.0, b, db))
        f.along(b + T / 2, 0.0, db + T, db - OFF)
        flush = db > r - T - 1e-6                         # the stair's own wall closes most of it
        if not flush or b > s:
            f.across(db + T / 2, s - T if flush else 0.0, b)
    if beds == 2:
        f.room("Bedroom", (w - b, 0.0, w, db))
        f.along(w - b - T / 2, 0.0, db + T, db - OFF)
        f.across(db + T / 2, w - b, w)
    bw = min(2.2, max(1.35, strip - T - 1.0))
    if strip - bw - T < 0.92:
        return None
    b0 = d - 2.4
    f.bath(w - bw, b0, w, d, ("left", OFF))
    f.along(w - bw - T / 2, b0 - T, d, b0 + OFF)
    f.across(b0 - T / 2, w - bw, w)
    ok = f.counter(w - COUNTER_D, r + 0.1, w, b0 - T, 2.1, "high")
    x0 = b + T if beds else 0.0
    area = f.room("Living", (x0, 0.0, x0 + lw, r), (0.0, db + T, x0, r), (x0 + lw, db + T, w, r))
    f.room("Kitchen and entry", (s, r, w, b0 - T), (s, b0 - T, w - bw - T, d))
    return f if ok and f.fits and area >= LIVING_M2 * 0.65 else None


def _street_bedrooms(w: float, d: float, s: float, n: int) -> _Flat | None:
    """The street end of an apartment that runs right through a walk-up: `n` bedrooms, reached from the strip
    that starts at u = `s`."""
    f = _Flat()
    each = (w - (n - 1) * T) / n
    db = min(BED_MAX_D, d - T - (HALL if n > 1 else 0.0))
    if n == 1 and d - T - db < 0.9:
        db = d - T
    if each < BED_W - 1e-6 or db < BED_D:
        return None
    starts = [k * (each + T) for k in range(n)]
    f.across(db + T / 2, 0.0, w, *([max(OFF, s + 0.6)] if n == 1 else [a + OFF for a in starts]))
    for a in starts:
        f.room("Bedroom", (a, 0.0, a + each, db))
        if a:
            f.along(a - T / 2, 0.0, db)
    if d - db - T >= 0.9:
        f.room("Hall" if d - db - T < 2.0 else "Hall and storage", (0.0, db + T, w, d))
    return f


def _place(parts: list[tuple[_Flat, float, float, int]]) -> dict[str, Any]:
    """Turn the parts of one apartment into plate coordinates. Each part is (rooms, x of u = 0, y of the window
    wall's inner face, direction into the building)."""
    out: dict[str, Any] = {"rooms": [], "walls": [], "doors": [], "fixtures": []}
    for f, x, y, way in parts:
        def box(r: Box, x: float = x, y: float = y, way: int = way) -> list[float]:
            ys = sorted((y + way * r[1], y + way * r[3]))
            return [x + r[0], ys[0], x + r[2], ys[1]]
        base = len(out["walls"])
        out["rooms"] += [{"name": r["name"], "rect": box(r["parts"][0]), "parts": [box(p) for p in r["parts"]], "area": r["area"]}
                         for r in f.rooms]
        out["walls"] += [(x + a, y + way * b, x + c, y + way * e) for a, b, c, e in f.walls]
        out["doors"] += [{"wall": base + w, "x": x + u, "y": y + way * v} for w, u, v in f.doors]
        out["fixtures"] += [{"name": n, "rect": box(r)} for n, r in f.fixtures]
    names = [r["name"] for r in out["rooms"]]
    out["bedrooms"], out["baths"] = names.count("Bedroom"), names.count("Bath")
    return out


def _walkup_unit(plan: dict[str, Any], u: dict[str, Any], beds: int) -> dict[str, Any] | None:
    stair, hall = plan["stair"], plan["hall"]
    left, right = stair["cx"] - stair["w"] / 2, u["cx"] + u["w"] / 2
    hall0, back0 = hall["cy"] - hall["d"] / 2, stair["cy"] + stair["d"] / 2 + PARTITION
    front, rear = u["cy"] - u["d"] / 2, u["cy"] + u["d"] / 2
    s = stair["w"] + PARTITION
    # the street end: narrower on the ground floor, where the way in runs past it
    street_x = left + (plan["entry"]["w"] + PARTITION if plan["entry"] else 0.0)
    if rear < hall0:
        d = rear - front
        door = ("left", d - 0.3 - DOOR_W, d - 0.3) if plan["entry"] else (
            "back", stair["cx"] - DOOR_W / 2 - left, stair["cx"] + DOOR_W / 2 - left)
        f = _one_sided(right - street_x, d, door, beds)
        return _place([(f, street_x, front, 1)]) if f else None
    if front > hall0 - 0.01:
        f = _around_stair(right - left, rear - back0, rear - hall0, s, beds)
        return _place([(f, left, rear, -1)]) if f else None
    beds = max(1, beds)                                   # its street end is a room of its own whatever the size
    for n in range(beds, 0, -1):                          # right through: bedrooms at the street first
        ends = _around_stair(right - left, rear - back0, rear - hall0, s, beds - n)
        street = _street_bedrooms(right - street_x, hall0 - front, s - (street_x - left), n)
        if ends and street:
            return _place([(ends, left, rear, -1), (street, street_x, front, 1)])
    return None


def unit_rooms(plan: dict[str, Any], i: int, columns: list[Box] | None = None) -> dict[str, Any] | None:
    """The rooms of apartment `i` (from 0) of a planned floor in plate coordinates, or None when it is too tight
    or too oddly shaped to lay out. `columns` are the frame's columns as rectangles; a walk-up has none."""
    u = plan["units"][i]
    most = sum(unit_area(u) >= least for least in BY_AREA)
    if plan.get("walkup"):
        return next((got for beds in range(most, -1, -1) if (got := _walkup_unit(plan, u, beds))), None)
    left, side = u["cx"] - u["w"] / 2, 1 if u["cy"] > 0 else -1
    face = u["cy"] + side * u["d"] / 2                    # the window wall; v runs from it towards the corridor
    door = next(d["x"] for d in plan["doors"] if d["unit"] == i + 1) - left
    inside, wide = [], u["w"]
    for x0, y0, x1, y1 in (c for c in columns or [] if c[2] > left and c[0] < left + wide):
        v0, v1 = sorted((side * (face - y0), side * (face - y1)))
        if _meet((x0 - left, v0, x1 - left, v1), (0.0, 0.0, u["w"], u["d"])):
            inside.append((x0 - left, v0, x1 - left, v1))
    for beds in range(most, -1, -1):
        for deep in BATH_DEPTHS:
            f = _one_sided(u["w"], u["d"], ("back", door - DOOR_W / 2, door + DOOR_W / 2), beds, tuple(inside), deep)
            if f:
                return _place([(f, left, face, -side)])
    return None


def mix(plans: list[dict[str, Any]]) -> dict[str, int]:
    """Apartments by drawn bedrooms, smallest first. `Open` counts the ones left without rooms."""
    beds = [u["rooms"]["bedrooms"] if u.get("rooms") else -1 for p in plans for u in p["units"]]
    return {"Open" if b < 0 else f"{b}BR" if b else "Studio": beds.count(b) for b in sorted(set(beds))}


def outline(u: dict[str, Any]) -> dict[str, Any]:
    """An apartment's rooms for the plan drawing, in the shape `floor_layout.outline` uses for walls."""
    r = u.get("rooms")
    if not r:
        return {"bedrooms": 0, "baths": 0, "rooms": [], "partitions": [], "fixtures": []}

    def rect(b: list[float]) -> list[float]:
        return [round(v, 3) for v in b]
    return {"bedrooms": r["bedrooms"], "baths": r["baths"],
            "rooms": [{"name": m["name"], "rect": rect(m["rect"]), "area_m2": round(m["area"], 1)} for m in r["rooms"]],
            "partitions": [{"a": rect(list(w[:2])), "b": rect(list(w[2:])), "t": T, "core": False,
                            "doors": [{"at": rect([d["x"], d["y"]]), "w": ROOM_DOOR} for d in r["doors"] if d["wall"] == i]}
                           for i, w in enumerate(r["walls"])],
            "fixtures": [{"name": f["name"], "rect": rect(f["rect"])} for f in r["fixtures"]]}


def add_rooms(plan: dict[str, Any], columns: list[Box] | None = None) -> dict[str, Any]:
    """Lay out every apartment of a floor. Sets `rooms` on each unit, None where it stays an open shell."""
    for i, u in enumerate(plan["units"]):
        u["rooms"] = unit_rooms(plan, i, columns)
    return plan

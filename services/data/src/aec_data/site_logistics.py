"""How a generated building gets built on its lot: fence, sidewalk shed, concrete pump, crane and hoist.

Pure plan geometry (metres, origin at the plate centre, +y = rear, the street along the front), no IFC. The street
in front is ASSUMED to be a common narrow one until somebody measures it. Machines are sized by the reach the job
needs; a supplier picks the model from its own load charts.

New York rules, read 2026-12-30 (2022 Building Code chapter 33 as amended, Local Law 47 of 2025, 34 RCNY 2-05 and 2-11):
a fence at least 8 ft high round the site; a shed over the sidewalk when a building over 40 ft stands within half its
height of it, or whenever loads are lifted over it; 5 ft of clear walkway; and from 75 ft up a hoist and a standpipe
the Fire Department can use. Elsewhere the same layout is drawn and the rules are left to the local code.
"""
from __future__ import annotations

import math
from typing import Any

FT = 0.3048
Rect = tuple[float, float, float, float]

SIDEWALK, ROADWAY, PARKING = 13 * FT, 34 * FT, 8 * FT      # a 60 ft street with a parking lane on each side: assumed
FENCE_H, WALKWAY, CURB_GAP = 8 * FT, 5 * FT, 18 * 0.0254
SHED_FROM, SHED_H, SHED_PAST, SHED_PAST_TALL, TALL = 40 * FT, 12 * FT, 5 * FT, 20 * FT, 100 * FT
HOIST_FROM = 75 * FT
GATE, DOOR = 14 * FT, 1.2
MIN_FRONTAGE = 3.0 + DOOR + 0.6      # a 10 ft truck gate, a worker gate and the posts
DRIVE = 3.0                   # open ground beside the building a truck can use

#: Truck-mounted boom pumps: (class, reach up, reach across, outrigger spread or None), metres from makers' data sheets
PUMPS = (("28 m", 27.3, 23.8, None), ("36 m", 35.6, 31.7, None), ("47 m", 46.1, 42.1, 8.7), ("62 m", 62.1, 58.1, None))
PUMP_L, MIXER_L, TRUCK_W = 12.0, 9.0, 2.5
PUMP_BACK = 3.0               # the boom turns this far behind the front of the truck
BOOM_PIVOT = 3.5              # height the boom starts from
MIXER_M3, POUR_M3_H = 7.6, 30.0       # a 10 yd truck, and what a small deck crew places in an hour

LIFT_T, RIGGING_T = 3.0, 0.5  # heaviest ordinary pick: a bundle of bars, a lift of forms, elevator or roof equipment
LIFT_CLEAR, BOOM_CLEAR = 6.0, 1.5     # hook, slings and load over the roof; boom over the parapet
CRANE_PIVOT, CRANE_W = 2.0, 7.5
MAIN_BOOM, LUFFED = 45.0, 90.0        # past these lengths a truck crane needs a luffing jib, then a tower crane


def _pump(r: float, z: float) -> tuple | None:
    """The smallest pump whose boom gets to a point `r` across and `z` up. The working range is taken as an ellipse
    through its two reaches, which is inside what the data sheets draw."""
    return next((p for p in PUMPS if (r / p[2]) ** 2 + (max(0.0, z - BOOM_PIVOT) / (p[1] - BOOM_PIVOT)) ** 2 <= 1.0), None)


def _far(p: tuple[float, float], r: Rect) -> float:
    return max(math.hypot(x - p[0], y - p[1]) for x in (r[0], r[2]) for y in (r[1], r[3]))


def boom(radius: float, top: float, near: float, far: float) -> dict[str, float]:
    """The shortest straight boom that puts a hook `radius` away over a roof at `top`, without touching the building,
    which starts `near` from the crane and ends `far` from it."""
    tip = top + LIFT_CLEAR
    if near < radius:                                      # it has to pass over the near edge of the roof
        tip = max(tip, CRANE_PIVOT + (top + BOOM_CLEAR - CRANE_PIVOT) * radius / max(near, 0.5))
    return {"tip_m": tip, "length_m": math.hypot(radius, tip - CRANE_PIVOT)}


def plan(*, fw: float, fd: float, floors: int, f2f: float, slab_m: float, room: dict[str, float], wall: float = 0.2,
         framed: bool = False, steel: bool = False, top_m: float | None = None, mat_m3: float = 0.0, nyc: bool = False,
         ground_extra: float = 0.0) -> dict[str, Any]:
    """The site plan. `room` is the open ground from the plate's edge to the lot line at the "side", "front" and "rear".
    `top_m` is the highest thing on the roof, `mat_m3` the largest foundation pour and `ground_extra` how much
    taller the ground storey is than the others."""
    lot: Rect = (-fw / 2 - room["side"], -fd / 2 - room["front"], fw / 2 + room["side"], fd / 2 + room["rear"])
    out = wall / 2
    bldg: Rect = (-fw / 2 - out, -fd / 2 - out, fw / 2 + out, fd / 2 + out)
    line, frontage, roof = lot[1], lot[2] - lot[0], floors * f2f + ground_extra
    top = max(top_m or 0.0, roof + 1.4)
    yard = max(0.0, bldg[1] - line)                        # open ground between the building and the sidewalk
    curb = line - SIDEWALK
    shapes: list[dict[str, Any]] = []
    needs: list[str] = []

    def rect(kind: str, r: Rect, label: str = "") -> None:
        shapes.append({"kind": kind, "rect": [round(v, 3) for v in r], "label": label})

    def seg(kind: str, a: tuple[float, float], b: tuple[float, float], label: str = "") -> None:
        shapes.append({"kind": kind, "line": [round(v, 3) for v in (*a, *b)], "label": label})
    long = max(frontage + 2 * SHED_PAST_TALL, 40.0)
    rect("road", (-long / 2, curb - ROADWAY, long / 2, curb), "Roadway")
    rect("sidewalk", (-long / 2, curb, long / 2, line), "Sidewalk")
    rect("lot", lot)
    rect("building", bldg)

    # --- the fence: on the lot line, or out on the sidewalk where the building leaves no room to work behind it
    if frontage < MIN_FRONTAGE:
        raise ValueError(f"A site plan needs {MIN_FRONTAGE:g} m of street for a truck gate and a worker gate; this lot has {frontage:.1f} m.")
    push = 0.0 if yard >= 1.5 else min(4 * FT, SIDEWALK - WALKWAY - CURB_GAP)
    front = line - push
    walk = SIDEWALK - push - CURB_GAP
    gate_w = min(GATE, frontage - DOOR - 0.6)
    gx0 = lot[2] - gate_w - 0.3                            # trucks at one end, people at the other
    dx1 = lot[0] + 0.3 + DOOR
    seg("fence", (lot[0], front), (lot[0] + 0.3, front))
    seg("door", (lot[0] + 0.3, front), (dx1, front), "Worker gate")
    if gx0 - dx1 > 1e-3:
        seg("fence", (dx1, front), (gx0, front))
    else:
        gx0 = dx1
    seg("gate", (gx0, front), (gx0 + gate_w, front), "Truck gate")
    seg("fence", (gx0 + gate_w, front), (lot[2], front))
    fence_m = frontage
    for x in (lot[0], lot[2]):                             # a side the building fills closes itself once the walls are up
        end = lot[3]
        seg("fence", (x, front), (x, end))
        fence_m += end - front
    seg("fence", (lot[0], lot[3]), (lot[2], lot[3]))
    fence_m += frontage
    if push:
        needs.append(f"City permit to put the fence {push / FT:.0f} ft onto the sidewalk")

    # --- the pump stands at the curb, in front of the middle of the building
    turn = (0.0, curb - TRUCK_W / 2 - 0.3)
    reach = _far(turn, bldg)
    pump, served = None, 0
    for n in range(1, floors + 1):                         # the slab over each storey in turn; the last one is the roof
        got = _pump(reach, n * f2f + ground_extra + slab_m)
        if not got:
            break
        pump, served = got, n
    pump_x = (turn[0] - PUMP_BACK, turn[0] - PUMP_BACK + PUMP_L)
    mixer = (pump_x[0] - MIXER_L - 0.5, pump_x[0] - 0.5)
    lane = (curb - TRUCK_W - 0.3, curb - 0.3)
    rect("pump", (pump_x[0], lane[0], pump_x[1], lane[1]), f"{pump[0]} pump" if pump else "Pump")
    rect("mixer", (mixer[0], lane[0], mixer[1], lane[1]), "Mixer")
    if pump:
        shapes.append({"kind": "pump_reach", "circle": [round(turn[0], 3), round(turn[1], 3), round(reach, 3)], "label": ""})
    deck = (bldg[2] - bldg[0]) * (bldg[3] - bldg[1]) * slab_m * (0.85 if steel else 1.35 if framed else 1.1)      # ribs of the deck, beams, or thickenings
    walls = 0.0 if framed else 2 * fd * wall * (f2f + max(0.0, ground_extra) - slab_m)
    pour = max(deck, walls)
    curb_m = pump_x[1] - mixer[0]
    street = (pump[3] if pump and pump[3] else 7.0) + 0.3

    # --- the crane takes the pump's place on days nothing is poured
    spot = (0.0, curb - CRANE_W / 2)
    radius, near = _far(spot, bldg), bldg[1] - spot[1]
    b = boom(radius, top, near, bldg[3] - spot[1])
    # with a luffing jib the main boom stands up beside the building and only the jib leans over it
    mast = top + BOOM_CLEAR + 2.0 - CRANE_PIVOT
    jib = math.hypot(max(0.0, radius - near * 0.5), LIFT_CLEAR)
    if b["length_m"] <= MAIN_BOOM:
        crane = {"type": "Truck crane", "boom_m": b["length_m"], "jib_m": 0.0}
    elif mast + jib <= LUFFED:
        crane = {"type": "Truck crane with a luffing jib", "boom_m": mast, "jib_m": jib}
    else:
        crane = {"type": "Tower crane", "boom_m": top + LIFT_CLEAR + 4.0, "jib_m": 0.0}
        spot = (0.0, bldg[3] + 2.5) if room["rear"] - out >= 5.0 else (0.0, 0.0)
        radius = _far(spot, bldg)
        crane["jib_m"] = radius + 1.0
    rect("crane", (spot[0] - CRANE_W / 2, spot[1] - CRANE_W / 2, spot[0] + CRANE_W / 2, spot[1] + CRANE_W / 2), "Crane")
    shapes.append({"kind": "crane_reach", "circle": [round(spot[0], 3), round(spot[1], 3), round(radius, 3)], "label": ""})
    over = max(0.0, spot[0] + radius - lot[2], spot[1] + radius - lot[3])      # to the sides, and over the back
    crane.update(radius_m=radius, tip_m=max(b["tip_m"], top + LIFT_CLEAR), pick_t=LIFT_T, moment_tm=(LIFT_T + RIGGING_T) * radius,
                 at=[spot[0], spot[1]], over_neighbors_m=over, on_street=crane["type"] != "Tower crane")
    lifts_over_walk = crane["on_street"]

    # --- the shed
    because = []
    if roof > SHED_FROM and yard <= roof / 2:
        because.append(f"the building is over {SHED_FROM / FT:.0f} ft and stands within half its height of the sidewalk")
    if lifts_over_walk:
        because.append("loads are lifted over the sidewalk")
    shed = None
    if because:
        past = SHED_PAST_TALL if top > TALL else SHED_PAST
        r = (lot[0] - past, curb + CURB_GAP, lot[2] + past, front)
        rect("shed", r, "Sidewalk shed")
        shed = {"rect": [round(v, 3) for v in r], "length_m": r[2] - r[0], "width_m": r[3] - r[1], "height_m": SHED_H, "past_m": past,
                "because": because}
        needs.append("Sidewalk shed permit")
        if past:
            needs.append("Agreement from the neighbors for the shed in front of their buildings")
    # --- what is left of the lot
    back, yard_behind = lot[3] - bldg[3], None
    if back >= 3.0:
        yard_behind = {"depth_m": back, "reached_m": min(back, max(0.0, spot[1] + radius - bldg[3])),
                       "all": _far(spot, (lot[0], bldg[3], lot[2], lot[3])) <= radius, "drive_in": bldg[0] - lot[0] >= DRIVE}
        rect("laydown", (lot[0] + 0.6, bldg[3] + 0.6, lot[2] - 0.6, lot[3] - 0.6), "Materials")
    if curb_m > frontage:
        needs.append(f"Curb space for pour days: {curb_m / FT:.0f} ft for the pump and one mixer, and the lot has {frontage / FT:.0f} ft")
    needs.append("Street permit for the pump" + (" and the crane" if crane["on_street"] else "") + f", with about {street / FT:.0f} ft of roadway taken")
    if nyc:
        needs.append("City crane notice and on-site inspection certificate, drawn by an engineer")
    if over > 0.5:
        needs.append(f"Agreement from the neighbors: the crane can reach {over / FT:.0f} ft past the lot line")
    hoist = roof > HOIST_FROM
    if hoist:
        needs.append(f"Personnel hoist and a working standpipe once the top deck passes {HOIST_FROM / FT:.0f} ft")
    trucks = math.ceil(pour / MIXER_M3 - 1e-9)
    mat_trucks = math.ceil(mat_m3 / MIXER_M3 - 1e-9)
    return {
        "shapes": shapes, "needs": needs, "frontage_m": frontage, "street_assumed": True,
        "sidewalk_m": SIDEWALK, "roadway_m": ROADWAY, "nyc": nyc,
        "fence": {"length_m": fence_m, "height_m": FENCE_H, "on_sidewalk_m": push, "clear_walk_m": walk, "gate_m": gate_w},
        "shed": shed,
        "pump": {"size": pump[0] if pump else None, "reach_m": reach, "decks_served": served, "decks": floors,
                 "at": [turn[0], turn[1]], "curb_m": curb_m, "pour_m3": pour, "trucks": trucks, "hours": pour / POUR_M3_H,
                 "minutes_apart": 60 * MIXER_M3 / POUR_M3_H, "mat_m3": mat_m3, "mat_trucks": mat_trucks},
        "crane": crane, "hoist": hoist, "yard": yard_behind}


def resources(p: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan as the project's site-logistics list, so it shows on the schedule and in the swing check. Dates are
    left open: nothing here knows when the job starts."""
    out: list[dict[str, Any]] = []
    kinds = {"gate": "gate", "door": "gate", "laydown": "laydown"}
    for i, s in enumerate(p["shapes"]):
        if s["kind"] in kinds or s["kind"] == "fence":
            if "line" in s:
                x0, y0, x1, y1 = s["line"]
                out.append({"id": f"auto-{s['kind']}-{i}", "kind": kinds.get(s["kind"], "fence"), "label": s["label"] or "Site fence",
                            "position": [(x0 + x1) / 2, (y0 + y1) / 2, 0.0], "polygon": [[x0, y0], [x1, y1]]})
            else:
                x0, y0, x1, y1 = s["rect"]
                out.append({"id": f"auto-{s['kind']}-{i}", "kind": kinds[s["kind"]], "label": s["label"],
                            "position": [(x0 + x1) / 2, (y0 + y1) / 2, 0.0], "polygon": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]})
    c = p["crane"]
    out.append({"id": "auto-crane", "kind": "crane", "label": c["type"], "position": [*c["at"], 0.0], "radius": round(c["radius_m"], 1)})
    return out

"""Fitted residential floor plans: core, two egress stairs, corridor, units, partitions and doors laid
out TOGETHER, so nothing overlaps and the unit count is counted off the plan.

The generator's older passes were independent: units tiled the whole plate, then the core and stairs were
dropped on top. The core therefore sat inside a unit, and the pro forma priced `GFA x efficiency / unit
size` while the model drew something else. Here `plan_floor` allocates the plate once (pure, no IFC) and
both the pro forma and `emit_floor` read that one answer.

Two schemes, chosen from the plate:
  * **corridor** - central (or, on a thin plate, single-loaded) corridor along the long axis;
  * **point** - a narrow, short plate (the 25 ft infill lot): core band mid-depth, a unit front and rear.

Schematic only. Room sizes, stair geometry, accessibility and exit remoteness still need an architect;
`notes` says so wherever the plan already knows it is short of something.
"""
from __future__ import annotations

import math
from typing import Any

CORRIDOR_W = 1.6
PARTITION = 0.12
DEMISING = 0.2
FACADE_HALF = 0.1
STAIR_BAY = 3.0
MIN_UNIT_W = 3.6
MIN_UNIT_M2 = 25.0
MIN_BAY = 5.0
POINT_BAND = 7.8
DOOR_W = 0.9
DOOR_H = 2.1


def fit_plate_to_far(metrics: dict) -> dict:
    """Return `metrics` with a plate whose FULL floors total no more than the allowed GFA.

    `compute_massing` rounds the floor count up and caps only the GFA *number*, so modelling every floor
    at full size builds more than the zoning allows. Drop the top floor when it is a sliver (<=10% of the
    GFA), otherwise shrink the plate."""
    m = dict(metrics)
    floors, w, d = int(m["floors"]), float(m["plate_w"]), float(m["plate_d"])
    gfa = float(m["buildable_gfa_m2"])
    plate = w * d
    if plate <= 0 or floors * plate <= gfa * 1.001:
        return m
    fewer = floors - 1
    if fewer >= 1 and fewer * plate >= gfa * 0.9:
        floors, gfa = fewer, min(gfa, fewer * plate)
    k = min(1.0, math.sqrt(gfa / (floors * plate)))
    w, d = w * k, d * k
    gfa = floors * w * d
    m.update(floors=floors, plate_w=round(w, 3), plate_d=round(d, 3), footprint_m2=round(w * d, 1),
             buildable_gfa_m2=round(gfa, 1), buildable_gfa_sf=round(gfa * 10.7639),
             building_height_m=round(floors * float(m["floor_to_floor"]), 1),
             far_achieved=round(gfa / float(m["lot_area_m2"]), 2))
    return m


def _rect(u0: float, v0: float, u1: float, v1: float) -> dict[str, float]:
    return {"u0": min(u0, u1), "v0": min(v0, v1), "u1": max(u0, u1), "v1": max(v0, v1)}


def _wall(name: str, a: tuple, b: tuple, t: float, doors: list | None = None, bearing: bool = False) -> dict:
    return {"name": name, "a": a, "b": b, "t": t, "doors": doors or [], "bearing": bearing}


def _clear_of(pos: float, lo: float, hi: float, blocked: list[float], clear: float) -> float:
    """Nearest position to `pos` within [lo, hi] at least `clear` from every blocked (column) line."""
    if hi <= lo:
        return (lo + hi) / 2
    cands = [pos] + [b + s * clear for b in blocked for s in (-1, 1)]
    good = [c for c in cands if lo <= c <= hi and all(abs(c - b) >= clear - 1e-9 for b in blocked)]
    return min(good, key=lambda c: abs(c - pos)) if good else min(max(pos, lo), hi)


def _unit(name: str, along: tuple[float, float], entry_edge: float, facade_edge: float, axis: str,
          blocked: list[float], door_clear: float) -> dict[str, Any]:
    """One unit. `along` runs beside the entry wall; depth runs entry -> facade. `axis` is the plan axis
    (`u` or `v`) that `along` lies on. Returns the unit rectangle + its interior partitions + entry."""
    s0, s1 = along
    w, d = s1 - s0, abs(facade_edge - entry_edge)
    sgn = 1.0 if facade_edge > entry_edge else -1.0

    def pt(s: float, depth: float) -> tuple[float, float]:
        q = entry_edge + sgn * depth
        return (s, q) if axis == "u" else (q, s)

    p, q = pt(s0 + DEMISING / 2, DEMISING / 2), pt(s1 - DEMISING / 2, d - FACADE_HALF)
    rect = _rect(p[0], p[1], q[0], q[1])
    area = (rect["u1"] - rect["u0"]) * (rect["v1"] - rect["v0"])

    bath_w, bath_d = 1.9, 2.6
    walls = [
        _wall("Bathroom partition", pt(s1 - bath_w, 0.0), pt(s1 - bath_w, bath_d), PARTITION,
              [{"at": pt(s1 - bath_w, bath_d - 0.7), "w": 0.8, "name": "Bathroom door"}]),
        _wall("Bathroom partition", pt(s1 - bath_w, bath_d), pt(s1, bath_d), PARTITION),
    ]
    bed_d = min(3.8, d - bath_d - 1.1)
    want = 0 if area < 42 else 1 if area < 76 else 2 if area < 108 else 3
    beds = max(0, min(want, int((w - 3.0) // 2.8))) if bed_d >= 2.7 else 0
    if beds:
        bed_w = min(3.6, (w - 3.0) / beds)
        y = d - bed_d
        for i in range(beds):
            hi = s1 - i * bed_w
            lo = hi - bed_w
            walls.append(_wall("Bedroom partition", pt(lo, y), pt(hi, y), PARTITION,
                               [{"at": pt(lo + 0.7, y), "w": 0.8, "name": "Bedroom door"}]))
            walls.append(_wall("Bedroom partition", pt(lo, y), pt(lo, d - FACADE_HALF), PARTITION))
    entry = _clear_of(s0 + 1.0, s0 + 0.65, s1 - bath_w - 0.55, blocked, door_clear)
    return {"name": name, "rect": rect, "area_m2": round(area, 2), "bedrooms": beds, "walls": walls,
            "entry": {"at": pt(entry, 0.0), "w": DOOR_W, "name": "Unit entry door"}}


def _split(length: float, depth: float, target_m2: float) -> int:
    if length < MIN_UNIT_W or length * depth < MIN_UNIT_M2:
        return 0
    return max(1, min(round(length * depth / target_m2), int(length // MIN_UNIT_W)))


def plan_floor(plate_w: float, plate_d: float, target_unit_m2: float, bay: float = 7.5,
               lateral_core: dict | None = None, column_m: float = 0.6) -> dict[str, Any] | None:
    """Lay out one typical floor in plan axes (u = long side, v = short side, origin at the centre).
    None when the plate is too small to hold two stairs, a lift and a unit; callers then say so."""
    swapped = plate_d > plate_w
    length, depth = (plate_d, plate_w) if swapped else (plate_w, plate_d)
    lat = lateral_core or {}
    core_t = max(0.2, float(lat.get("wall_mm") or 0) / 1000.0 if lat.get("provided") else 0.0)
    clear = column_m / 2 + DOOR_W / 2 + 0.05
    target = max(MIN_UNIT_M2, float(target_unit_m2 or 0) or 70.0)

    def grid(extent: float) -> list[float]:
        n = max(1, round(extent / bay))
        return [round(-extent / 2 + i * extent / n, 3) for i in range(n + 1)]

    if depth < 12.0 and length <= 30.0:
        plan = _point(length, depth, core_t, grid(depth), clear)
    else:
        plan = _corridor(length, depth, target, core_t, lat, grid(length), clear)
    if plan is None or not plan["units"]:
        return None
    units = plan["units"]
    net = sum(u["area_m2"] for u in units)
    plan.update(swapped=swapped, length=length, depth=depth, units_per_floor=len(units),
                net_m2=round(net, 2), efficiency=round(net / (length * depth), 3))
    return plan


def _corridor(length: float, depth: float, target: float, core_t: float, lat: dict,
              cols: list[float], clear: float) -> dict[str, Any] | None:
    double = depth >= 2 * MIN_BAY + CORRIDOR_W
    bay_d = (depth - CORRIDOR_W) / 2 if double else depth - CORRIDOR_W
    if bay_d < MIN_BAY:
        return None
    half_l, top = length / 2, depth / 2
    c1 = top - bay_d                                  # corridor edge on the core side
    c0 = c1 - CORRIDOR_W
    # the lateral advisor always returns a size, but only `provided` cores carry the building
    core_area = float(lat.get("plan_w_m") or 0) * float(lat.get("plan_d_m") or 0) if lat.get("provided") else 0.0
    core_w = min(max(6.0, core_area / bay_d), length * 0.5)
    if length < core_w + 2 * core_t + STAIR_BAY + MIN_UNIT_W:
        return None
    core_v1 = top - FACADE_HALF - core_t / 2
    hw = core_w / 2
    stair_l = min(5.2, bay_d - 1.0)
    st1 = _rect(hw - core_t - 2.7, c1 + 0.4, hw - core_t - 0.1, c1 + 0.4 + stair_l)
    lift = _rect(-hw + core_t + 0.1, c1 + 0.3, -hw + core_t + 2.1, c1 + 2.7)
    walls = [
        _wall("Core wall", (-hw, c1), (hw, c1), core_t, [
            {"at": ((lift["u0"] + lift["u1"]) / 2, c1), "w": 0.9, "name": "Lift door"},
            {"at": ((st1["u0"] + st1["u1"]) / 2, c1), "w": 0.9, "name": "Stair 1 door"}], True),
        _wall("Core wall", (hw, c1), (hw, core_v1), core_t, bearing=True),
        _wall("Core wall", (hw, core_v1), (-hw, core_v1), core_t, bearing=True),
        _wall("Core wall", (-hw, core_v1), (-hw, c1), core_t, bearing=True)]

    # stair 2 takes the far end of the opposite bay (or of the only bay): remote from the core stair
    s_edge, s_far = (c0, -top) if double else (c1, top)
    s_sgn = 1.0 if s_far > s_edge else -1.0
    su0, su1 = -half_l, -half_l + STAIR_BAY
    st2 = _rect(su0 + 0.25, s_edge + s_sgn * 0.4, su1 - 0.15, s_edge + s_sgn * (0.4 + stair_l))
    door_u = _clear_of((su0 + su1) / 2, su0 + 0.6, su1 - 0.55, cols, clear)
    walls += [_wall("Stair 2 wall", (su0, s_edge), (su1, s_edge), DEMISING,
                    [{"at": (door_u, s_edge), "w": 0.9, "name": "Stair 2 door"}], True),
              _wall("Stair 2 wall", (su1, s_edge), (su1, s_far - s_sgn * FACADE_HALF), DEMISING, bearing=True)]

    left = -half_l if double else su1
    segments = [(left, -hw - core_t / 2, c1, top), (hw + core_t / 2, half_l, c1, top)]
    if double:
        segments.append((su1, half_l, c0, -top))
    else:                                             # the corridor's outer side is the facade
        c0 = -top
    units: list[dict] = []
    boh: list[dict] = []
    for a, b, edge, far in segments:
        n = _split(b - a, abs(far - edge), target)
        if not n:
            if b - a > 0.8:
                boh.append(_rect(a + 0.1, edge, b - 0.1, far))
                walls.append(_wall("Storage wall", (a, edge), (b, edge), DEMISING,
                                   [{"at": ((a + b) / 2, edge), "w": 0.8, "name": "Storage door"}]
                                   if b - a > 1.2 else []))
            continue
        step = (b - a) / n
        for i in range(n):
            x0, x1 = a + i * step, a + (i + 1) * step
            u = _unit(f"Unit {len(units) + 1:02d}", (x0, x1), edge, far, "u", cols, clear)
            units.append(u)
            walls.append(_wall("Corridor wall", (x0, edge), (x1, edge), DEMISING, [u["entry"]]))
            if i:
                walls.append(_wall("Demising wall", (x0, edge),
                                   (x0, far - math.copysign(FACADE_HALF, far - edge)), DEMISING))
    walls += [w for u in units for w in u["walls"]]
    v_lines = sorted({round(v, 3) for v in (-top, c0, c1, top)})
    notes = _exit_notes(st1, st2, length, depth)
    if bay_d > 9.5:
        notes.append(f"Units are {bay_d:.1f} m deep; rooms far from the facade will lack daylight.")
    return {"scheme": "corridor" if double else "single-loaded", "units": units, "storage": boh,
            "circulation": _rect(-half_l, c0, half_l, c1), "core": _rect(-hw, c1, hw, core_v1),
            "lift": lift, "stairs": [st1, st2], "walls": walls, "grid_u": cols, "grid_v": v_lines,
            "notes": notes}


def _point(length: float, depth: float, core_t: float, v_grid: list[float],
           clear: float) -> dict[str, Any] | None:
    unit_d = (length - POINT_BAND) / 2
    if unit_d < 4.5 or depth < 6.0:
        return None
    hb, hv = POINT_BAND / 2, depth / 2
    hall = -hv + CORRIDOR_W                           # hall strip along one party wall, facade to core
    stair_l = min(5.2, hv - hall - 0.6)
    v0, v1 = hall + 0.3, hall + 0.3 + stair_l
    st1, st2 = _rect(-hb + 0.2, v0, -hb + 2.5, v1), _rect(hb - 2.5, v0, hb - 0.2, v1)
    lift = _rect(-1.0, v0, 1.0, min(v0 + 2.4, v1))
    walls = [_wall("Core wall", (-hb, hall), (hb, hall), core_t, [
                {"at": (-hb + 1.35, hall), "w": 0.9, "name": "Stair 1 door"},
                {"at": (0.0, hall), "w": 0.9, "name": "Lift door"},
                {"at": (hb - 1.35, hall), "w": 0.9, "name": "Stair 2 door"}], True)]
    units = []
    for edge, far in ((-hb, -length / 2), (hb, length / 2)):
        u = _unit(f"Unit {len(units) + 1:02d}", (-hv, hv), edge, far, "v", [], clear)
        # the only common area touching this wall is the hall strip, so the entry must land in it
        u["entry"]["at"] = (edge, (-hv + FACADE_HALF + hall) / 2)
        units.append(u)
        walls.append(_wall("Core wall", (edge, -hv + FACADE_HALF), (edge, hv - FACADE_HALF), core_t,
                           [u["entry"]], True))
    walls += [w for u in units for w in u["walls"]]
    notes = _exit_notes(st1, st2, length, depth)
    return {"scheme": "point", "units": units, "storage": [], "circulation": _rect(-hb, -hv, hb, hall),
            "core": _rect(-hb, hall, hb, hv - FACADE_HALF), "lift": lift, "stairs": [st1, st2],
            "walls": walls, "grid_u": [-length / 2, -hb, hb, length / 2], "grid_v": v_grid, "notes": notes}


def _exit_notes(a: dict, b: dict, length: float, depth: float) -> list[str]:
    gap = math.hypot((a["u0"] + a["u1"] - b["u0"] - b["u1"]) / 2, (a["v0"] + a["v1"] - b["v0"] - b["v1"]) / 2)
    need = math.hypot(length, depth) / 3              # one third of the diagonal, sprinklered
    return [] if gap >= need else [f"The two stairs are {gap:.1f} m apart; a third of the floor diagonal is "
                                   f"{need:.1f} m. Exit arrangement needs a code review."]


def fit_program(metrics: dict, plan: dict | None) -> dict:
    """Replace the area-derived unit count with what the plan holds. The old estimate is kept beside it."""
    m = dict(metrics)
    m["units_by_area"] = m.get("units", 0)
    if plan is None:
        m["layout"] = {"fitted": False, "notes": ["The floor is too small for two stairs, a lift and a unit; "
                                                  "the unit count is an area estimate."]}
        return m
    floors = int(m["floors"])
    m.update(units=plan["units_per_floor"] * floors, net_sellable_m2=round(plan["net_m2"] * floors, 1))
    beds: dict[str, int] = {}
    for u in plan["units"]:
        k = "Studio" if not u["bedrooms"] else f"{u['bedrooms']}BR"
        beds[k] = beds.get(k, 0) + floors
    m["layout"] = {"fitted": True, "scheme": plan["scheme"], "units_per_floor": plan["units_per_floor"],
                   "efficiency": plan["efficiency"], "mix": beds, "notes": plan["notes"]}
    return m


def emit_floor(fac: Any, storey: Any, elev: float, i: int, plan: dict, bay: float = 7.5) -> None:
    """Write one planned floor as IFC: spaces, hosted-door partitions, lift, stairs and MEP mains."""
    from .edit_enclosure import add_opening
    from .massing import gridlines
    sw, f2f = plan["swapped"], fac.f2f

    def xy(p: tuple) -> tuple[float, float]:
        return (-p[1], p[0]) if sw else (p[0], p[1])

    def box(r: dict) -> tuple[float, float, float, float]:
        cx, cy = xy(((r["u0"] + r["u1"]) / 2, (r["v0"] + r["v1"]) / 2))
        w, d = r["u1"] - r["u0"], r["v1"] - r["v0"]
        return (cx, cy, d, w) if sw else (cx, cy, w, d)

    lv = f"L{i + 1}"
    for u in plan["units"]:
        fac.make_space(storey, elev, f"{lv} {u['name']}", u["name"], *box(u["rect"]), "UNIT")
    fac.make_space(storey, elev, f"{lv} Corridor", "Corridor", *box(plan["circulation"]), "CIRCULATION")
    for n, r in enumerate(plan["storage"]):
        fac.make_space(storey, elev, f"{lv} Storage {n + 1}", "Storage", *box(r), "STORAGE")
    for w in plan["walls"]:
        (x1, y1), (x2, y2) = xy(w["a"]), xy(w["b"])
        el = fac.add_planar("IfcWall", storey, elev, x1, y1, x2, y2, 1.0, w["t"], f2f,
                            psets={"Pset_WallCommon": {"IsExternal": False, "LoadBearing": w["bearing"]}})
        el.Name = w["name"]
        for dr in w["doors"]:
            guid = add_opening(fac.model, el.GlobalId, width=dr["w"], height=DOOR_H, kind="door",
                               storey=storey.Name, position=xy(dr["at"]), parametric=False)
            fac.model.by_guid(guid).Name = dr["name"]
    fac.add_box("IfcTransportElement", storey, elev, *box(plan["lift"]), f2f, predefined="ELEVATOR", name="Elevator")
    for n, r in enumerate(plan["stairs"]):
        fac.add_box("IfcStair", storey, elev, *box(r), f2f, name=f"Egress stair {n + 1}")

    core, cor = plan["core"], plan["circulation"]
    mid = (plan["lift"]["u0"] + plan["lift"]["u1"]) / 2
    rise_v = core["v1"] - 0.5
    fac.add_box("IfcDuctSegment", storey, elev, *box(_rect(mid - 0.25, rise_v - 0.25, mid + 0.25, rise_v + 0.25)),
                f2f, name="Supply riser")
    fac.add_box("IfcPipeSegment", storey, elev, *box(_rect(mid + 0.5, rise_v - 0.15, mid + 0.8, rise_v + 0.15)),
                f2f, name="Plumbing riser")
    run, cv = (cor["u1"] - cor["u0"]) * 0.45, (cor["v0"] + cor["v1"]) / 2
    ceil = elev + f2f - 0.5
    fac.add_box("IfcDuctSegment", storey, ceil, *box(_rect(-run, cv - 0.25, run, cv + 0.25)), 0.35,
                name=f"Supply-air main {lv}")
    fac.add_box("IfcPipeSegment", storey, ceil - 0.2, *box(_rect(-run, cv + 0.35, run, cv + 0.6)), 0.25,
                name=f"Domestic-water main {lv}")
    gap = max(bay * 1.5, 6.0)
    for tu in gridlines(plan["length"], gap):
        for tv in gridlines(plan["depth"], gap):
            x, y = xy((tu, tv))
            fac.add_box("IfcFlowTerminal", storey, elev + f2f - 0.3, x, y, 0.4, 0.4, 0.15,
                        predefined="AIRTERMINAL", name="Diffuser")


def column_lines(plan: dict) -> tuple[list[float], list[float]]:
    """Column lines in model x, y. They follow the corridor walls instead of splitting the corridor."""
    gu, gv = plan["grid_u"], plan["grid_v"]
    return (sorted(-v for v in gv), gu) if plan["swapped"] else (gu, gv)


def outline(plan: dict) -> dict[str, Any]:
    """The planned floor as plain metres in model x, y: enough to draw it without opening an IFC."""
    def xy(p: tuple) -> tuple[float, float]:
        x, y = (-p[1], p[0]) if plan["swapped"] else (p[0], p[1])
        return round(x, 3), round(y, 3)

    def rect(r: dict) -> list[float]:
        (x0, y0), (x1, y1) = xy((r["u0"], r["v0"])), xy((r["u1"], r["v1"]))
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]

    walls = []
    for w in plan["walls"]:
        walls.append({"a": xy(w["a"]), "b": xy(w["b"]), "t": w["t"], "core": w["bearing"],
                      "doors": [{"at": xy(d["at"]), "w": d["w"]} for d in w["doors"]]})
    return {"units": [{"name": u["name"], "rect": rect(u["rect"]), "area_m2": u["area_m2"],
                       "bedrooms": u["bedrooms"]} for u in plan["units"]],
            "corridor": rect(plan["circulation"]), "core": rect(plan["core"]), "lift": rect(plan["lift"]),
            "stairs": [rect(s) for s in plan["stairs"]], "storage": [rect(s) for s in plan["storage"]],
            "walls": walls}

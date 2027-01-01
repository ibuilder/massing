"""Double-loaded unit floor plans — where the corridor, core, second stair and apartments go.

Pure plan geometry (metres, origin at the plate centre, +y = rear), no IFC. ``massing.generate_ifc``
draws exactly what `plan_floors` returns and the API prices exactly what it returns, so the unit
count in the proforma cannot drift from the units in the model. Before this module each side did its
own arithmetic: the program said 32 apartments, the model drew 30, and the core and second stair
were placed on top of two of them.
"""
from __future__ import annotations

from typing import Any

EXT_WALL = 0.2            # facade wall, centred on the plate edge (matches _floor_envelope)
PARTITION = 0.2           # demising + corridor wall
DOOR_W, DOOR_H = 0.915, 2.1
MIN_UNIT_W = 3.0          # narrowest frontage drawn as an apartment
MIN_AREA_SHARE = 0.85     # a drawn unit may be this much smaller than the program average, no more
DOOR_SET = 0.65           # unit door edge in from the wall beside it: room for a column on that wall
END_SET = 1.25            # the same beside a facade, where the whole column stands inside
STAIR_W = 2.6             # egress stair 2, clear plan width
STAIR1_DX = 1.6           # egress stair 1's usual offset from the core centre
MAX_DEAD_END = 12.0       # corridor beyond the last exit; under NYC's 40 ft and the IBC's sprinklered 50 ft


def window_band(f2f: float, wwr: float) -> tuple[float, float]:
    """(sill, height) of a floor's ribbon window above the floor line. The head reaches 2.2 m and the
    sill sits at 0.762 m (30 in) or higher where the storey allows: glass below that height does little
    for daylight, and NYC does not count it at all (BC 1205.2.7)."""
    h = max(0.3, f2f * float(wwr))
    return min(max(0.762, 2.2 - h), max(f2f * 0.1, f2f - 0.3 - h)), h


def _split(total: int, buckets: int) -> list[int]:
    """`total` shared over `buckets` as evenly as whole numbers allow, larger shares first."""
    base, extra = divmod(max(0, total), max(1, buckets))
    return [base + (1 if i < extra else 0) for i in range(buckets)]


def _allocate(n: int, runs: list[dict], min_w: float) -> list[int]:
    """Share `n` units over the frontage runs, always adding to the run whose units are widest."""
    counts = [0] * len(runs)
    for _ in range(n):
        best = max(range(len(runs)), key=lambda j: (runs[j]["x1"] - runs[j]["x0"]) / (counts[j] + 1))
        if (runs[best]["x1"] - runs[best]["x0"]) / (counts[best] + 1) < min_w - 1e-6:
            break
        counts[best] += 1
    return counts


def core_plan(fw: float, fd: float, corridor_w: float, bay_d: float,
              lat_core: dict | None, core_wall: float) -> dict[str, float]:
    """The service core inside the rear bay, its front wall on the corridor. A structural core deeper
    than the bay is widened to keep its plan area rather than pushed across the corridor. When the
    advisor says there is NO central core at this scale (``provided`` false), its 20%-of-plate figure
    is not a requirement, so the ordinary stair-and-lift core is used instead."""
    lat = lat_core or {}
    if lat.get("provided") is False:
        lat = {}
    wall = core_wall or 0.2
    want_w, want_d = float(lat.get("plan_w_m") or 7.0), float(lat.get("plan_d_m") or 5.0)
    d = min(want_d, max(1.5, bay_d - wall - EXT_WALL / 2))
    w = min(max(want_w, want_w * want_d / d) if lat.get("plan_w_m") else want_w, fw * 0.6)
    # Stair 2 is at the left end, so everything right of the core's stair is a dead end. On a long plate
    # a centred core leaves half the corridor with one way out; slide it right until it does not.
    dx = STAIR1_DX * min(1.0, w / 7.0)
    cx = min(max(0.0, fw / 2 - MAX_DEAD_END - dx), max(0.0, fw / 2 - (w + wall + EXT_WALL) / 2))
    dx = max(dx, fw / 2 - MAX_DEAD_END - cx)             # a core as wide as the wing: move the stair in it
    return {"cx": cx, "cy": corridor_w / 2 + wall / 2 + d / 2, "w": w, "d": d, "wall": wall, "stair_dx": dx}


def plan_floor(fw: float, fd: float, n: int, *, core: bool = False, lat_core: dict | None = None,
               core_wall: float = 0.0, target_unit_m2: float = 0.0) -> dict[str, Any]:
    """One floor: up to `n` units either side of a central corridor, clear of the core and stairs.
    Returns fewer than `n` when the plate cannot hold them at a sensible size."""
    corridor_w = min(2.0, fd * 0.2)
    bay_d = (fd - corridor_w) / 2
    hw = fw / 2
    core_rect = stair = None
    if core:
        core_rect = core_plan(fw, fd, corridor_w, bay_d, lat_core, core_wall)
        half = core_rect["w"] / 2 + core_rect["wall"] / 2 + PARTITION / 2
        stair_x1 = min(-hw + EXT_WALL / 2 + STAIR_W + PARTITION / 2, hw)
        stair_d = min(4.0, bay_d - PARTITION - EXT_WALL)
        stair = {"cx": -hw + EXT_WALL / 2 + STAIR_W / 2,
                 "cy": -(corridor_w / 2 + PARTITION + stair_d / 2), "w": STAIR_W, "d": stair_d,
                 "x1": stair_x1}
        runs = [{"side": 1, "x0": -hw, "x1": core_rect["cx"] - half},
                {"side": 1, "x0": core_rect["cx"] + half, "x1": hw},
                {"side": -1, "x0": stair_x1, "x1": hw}]
    else:
        runs = [{"side": 1, "x0": -hw, "x1": hw}, {"side": -1, "x0": -hw, "x1": hw}]
    runs = [r for r in runs if r["x1"] - r["x0"] >= MIN_UNIT_W]

    net_d = bay_d - PARTITION - EXT_WALL / 2             # corridor-wall inner face → facade inner face
    min_w = MIN_UNIT_W
    if target_unit_m2 and net_d > 0:
        min_w = max(MIN_UNIT_W, target_unit_m2 * MIN_AREA_SHARE / net_d + PARTITION)
        widest = max((r["x1"] - r["x0"] for r in runs), default=0.0)
        min_w = min(min_w, widest) if widest else min_w  # a small plate still holds one unit
    counts = _allocate(n, runs, min_w) if runs and net_d >= 2.0 else [0] * len(runs)

    units: list[dict] = []
    walls: list[tuple[float, float, float, float]] = []
    doors: list[dict] = []
    for run, k in zip(runs, counts, strict=True):
        side = run["side"]
        y_corr = side * (corridor_w / 2 + PARTITION / 2)
        y_fac = side * (fd / 2 - EXT_WALL / 2)
        cy = side * (corridor_w / 2 + PARTITION + net_d / 2)
        step = (run["x1"] - run["x0"]) / k if k else 0.0
        for c in range(k + 1 if k else 0):               # demising walls, skipping the facade lines
            x = run["x0"] + c * step
            if abs(abs(x) - hw) > 0.01:
                walls.append((x, side * corridor_w / 2, x, y_fac))
        if k:
            wall_i = len(walls)
            walls.append((run["x0"], y_corr, run["x1"], y_corr))
        for c in range(k):
            a, b = run["x0"] + c * step, run["x0"] + (c + 1) * step
            left = EXT_WALL / 2 if abs(a + hw) < 0.01 else PARTITION / 2
            right = EXT_WALL / 2 if abs(b - hw) < 0.01 else PARTITION / 2
            units.append({"cx": (a + left + b - right) / 2, "cy": cy,
                          "w": (b - right) - (a + left), "d": net_d})
            doors.append({"wall": wall_i, "x": a + left + (END_SET if a <= -hw else DOOR_SET) + DOOR_W / 2, "y": y_corr, "unit": len(units)})
    if stair is not None:                                # enclose the second stair, with its own door
        walls.append((-hw, -(corridor_w / 2 + PARTITION / 2), stair["x1"], -(corridor_w / 2 + PARTITION / 2)))
        doors.append({"wall": len(walls) - 1, "x": stair["cx"], "y": -(corridor_w / 2 + PARTITION / 2),
                      "unit": 0})
        if not any(r["side"] == -1 and k for r, k in zip(runs, counts, strict=True)):
            walls.append((stair["x1"], -corridor_w / 2, stair["x1"], -(fd / 2 - EXT_WALL / 2)))
    return {"corridor_w": corridor_w, "units": units, "walls": walls, "doors": doors,
            "core": core_rect, "stair2": stair}


LOBBY_W, SERVICE_W = 2.0, 1.8          # the way in from the street, and the least room worth having for meters


def with_ground_rooms(plan: dict[str, Any], fw: float, fd: float) -> dict[str, Any]:
    """The same floor at street level: its front apartment beside stair 2 becomes a lobby and a room for the meters,
    pumps and electric gear. The walls stay where they are on every floor, so the frame does not change. A floor whose
    front apartment is too narrow for both, or is the only one, stays as it is."""
    at = next((i for i, u in enumerate(plan["units"]) if u["cy"] < 0), None)
    if at is None or len(plan["units"]) < 2 or plan["units"][at]["w"] < LOBBY_W + PARTITION + SERVICE_W:
        return plan
    u = plan["units"][at]
    x0, x1, y0, y1 = u["cx"] - u["w"] / 2, u["cx"] + u["w"] / 2, u["cy"] - u["d"] / 2, u["cy"] + u["d"] / 2
    door = next(d for d in plan["doors"] if d["unit"] == at + 1)
    # the lobby takes the end the old door is in, and the service room opens off the lobby
    left = door["x"] < (x0 + x1) / 2
    split = x0 + LOBBY_W + PARTITION / 2 if left else x1 - LOBBY_W - PARTITION / 2
    lobby = (x0, split - PARTITION / 2) if left else (split + PARTITION / 2, x1)
    room = (split + PARTITION / 2, x1) if left else (x0, split - PARTITION / 2)

    def box(a: float, b: float) -> dict[str, Any]:
        return {"cx": (a + b) / 2, "cy": u["cy"], "w": b - a, "d": u["d"], "front": (a, b)}
    doors = [{**d, "unit": d["unit"] - (d["unit"] > at + 1)} for d in plan["doors"] if d is not door]
    doors += [{**door, "unit": 0, "name": "Lobby door"},
              {"wall": len(plan["walls"]), "x": split, "y": y0 + (y1 - y0) * 0.6, "unit": 0, "name": "Services door"}]
    return {**plan, "units": plan["units"][:at] + plan["units"][at + 1:], "doors": doors,
            "walls": [*plan["walls"], (split, -fd / 2 + EXT_WALL / 2, split, -plan["corridor_w"] / 2 - PARTITION / 2)],
            "entry": box(*lobby), "service": box(*room)}


def unit_area(u: dict) -> float:
    """Net floor area of a planned apartment. A walk-up's can step around the stair, so its box overstates it."""
    return float(u.get("area") or u["w"] * u["d"])


def plan_floors(metrics: dict, *, core: bool = False, lat_core: dict | None = None,
                core_wall: float = 0.0, walkup: bool = False, compact: bool = False,
                ground_use: str = "") -> list[dict[str, Any]]:
    """A plan per floor for the whole program. The program's units are shared so every one of them
    is asked for (32 over 5 floors is 7/7/6/6/6, not 6 on each).

    With `ground_use` set, floor 0 is a shop, cafe or office instead of apartments, and the program is
    shared over the floors ABOVE it — so the unit count the proforma prices is the count the model
    draws, which is the whole reason this module exists."""
    floors, program = int(metrics["floors"]), int(metrics.get("units") or 0)
    target = float(metrics.get("net_sellable_m2") or 0) / program if program else 0.0
    if walkup:
        from . import walkup_layout
        return walkup_layout.plan_floors(metrics, _split(program, floors), target)
    if compact:
        from . import compact_layout
        return compact_layout.plan_floors(metrics, program, target)
    fw, fd = float(metrics["plate_w"]), float(metrics["plate_d"])
    if ground_use:
        from . import ground_layout
        if ground_layout.problem(fw, fd, ground_use) or floors < 2:
            return []                      # the caller asked for a use this building cannot hold
        above = [plan_floor(fw, fd, n, core=core, lat_core=lat_core, core_wall=core_wall,
                            target_unit_m2=target) for n in _split(program, floors - 1)]
        # `with_ground_rooms` is deliberately NOT applied on this path, and applying it would change
        # nothing: it works by converting a front APARTMENT into a lobby plus a meter room, and
        # `plan_ground` returns `units: []`, so its own guard hands the plan back untouched. Measured
        # against the module, not assumed. The consequence is worth naming rather than hiding -- a
        # street-level shop floor carries NO meter room, while an ordinary ground floor now does. The
        # shop plan has its own lobby and a stockroom, so nothing is misplaced; the gear simply has
        # nowhere declared to go on that floor.
        return [ground_layout.plan_ground(fw, fd, use=ground_use, lat_core=lat_core,
                                          core_wall=core_wall), *above]
    plans = [plan_floor(fw, fd, n, core=core, lat_core=lat_core, core_wall=core_wall, target_unit_m2=target)
             for n in _split(program, floors)]
    if metrics.get("ground_rooms") and core:
        plans[0] = with_ground_rooms(plans[0], fw, fd)
    return plans


def uses_corridor(unit_layout: str, core: bool) -> bool:
    """A cored unit floor is always corridor-planned: the plain grid has no way to reach a unit and
    nowhere to put the core except on top of one."""
    return unit_layout in ("corridor", "walkup", "compact") or core


def reconcile_units(metrics: dict, *, units: bool, unit_layout: str = "grid", core: bool = False,
                    lat_core: dict | None = None, ground_use: str = "") -> dict:
    """Set ``metrics['units']`` to what the model will draw, keeping the zoning-math figure beside it
    as ``units_program``. No-op when the caller is not subdividing floors into units.

    With a shop at street level this also records ``commercial_m2`` — the floor area the ground floor
    gives to the shop and its stockroom — because the proforma prices the commercial area and the
    apartments separately and BOTH have to be the areas the model draws, not the ones asked for."""
    if not units or not int(metrics.get("units") or 0):
        return metrics
    program = int(metrics["units"])
    drawn, area = program, 0.0
    if uses_corridor(unit_layout, core):
        lat = lat_core or {}
        plans = plan_floors(metrics, core=core, lat_core=lat, core_wall=float(lat.get("wall_mm") or 0) / 1000,
                            walkup=unit_layout == "walkup", compact=unit_layout == "compact",
                            ground_use=ground_use)
        placed = [u for p in plans for u in p["units"]]
        drawn, area = len(placed), sum(unit_area(u) for u in placed)
        if plans and plans[0].get("ground_use"):
            metrics["commercial_m2"] = plans[0]["commercial_m2"]
            metrics["ground_use"] = plans[0]["ground_use"]
    metrics["units_program"], metrics["units"] = program, drawn
    if drawn and area:
        metrics["avg_unit_drawn_m2"] = round(area / drawn, 1)
    return metrics


def grid_counts(metrics: dict) -> list[int]:
    """Units per floor for the plain grid — the whole program, shared floor by floor."""
    return _split(int(metrics.get("units") or 0), int(metrics["floors"]))



def core_parts(cx: float, cy: float, w: float, d: float, stair_dx: float | None = None) -> dict[str, dict]:
    """Where stair 1 and the lift stand inside a `w` x `d` core. The IFC and the plan drawing both read
    this, so a drawn stair is the modelled one. A core narrower than usual shrinks both."""
    fit = min(1.0, w / 7.0)
    return {"lift": {"cx": cx - 1.4 * fit, "cy": cy, "w": 2.0 * fit, "d": min(2.4, d * 0.8)},
            "stair1": {"cx": cx + (STAIR1_DX * fit if stair_dx is None else stair_dx), "cy": cy,
                       "w": STAIR_W * fit, "d": d * 0.8}}


def wall_lines(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The partitions of a plan as wall lines, each with its doors."""
    return [{"a": [round(x0, 3), round(y0, 3)], "b": [round(x1, 3), round(y1, 3)], "t": PARTITION, "core": False,
             "doors": [{"at": [round(d["x"], 3), round(d["y"], 3)], "w": DOOR_W}
                       for d in plan["doors"] if d["wall"] == i]}
            for i, (x0, y0, x1, y1) in enumerate(plan["walls"])]


def core_outline(c: dict[str, Any]) -> tuple[list[float], dict[str, dict], list[dict[str, Any]]]:
    """The core as a rectangle, the stair and lift in it, and its walls with the doors to both."""
    parts = core_parts(c["cx"], c["cy"], c["w"], c["d"], c["stair_dx"])
    x0, y0, x1, y1 = (round(v, 3) for v in (c["cx"] - c["w"] / 2, c["cy"] - c["d"] / 2, c["cx"] + c["w"] / 2, c["cy"] + c["d"] / 2))
    walls = [{"a": list(a), "b": list(b), "t": c["wall"], "core": True, "doors": []}
             for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0)))]
    walls[0]["doors"] = [{"at": [round(parts[k]["cx"], 3), y0], "w": DOOR_W} for k in ("stair1", "lift")]
    return [x0, y0, x1, y1], parts, walls


def outline(fw: float, fd: float, plan: dict[str, Any]) -> dict[str, Any]:
    """A cored floor as plain rectangles and wall lines in metres: enough to draw it without an IFC."""
    if plan.get("walkup"):
        from . import walkup_layout
        return walkup_layout.outline(fw, fd, plan)
    if plan.get("ground_use"):
        from . import ground_layout
        return ground_layout.outline(fw, fd, plan)
    if plan.get("compact"):
        from . import compact_layout
        return compact_layout.outline(fw, fd, plan)
    def rect(r: dict) -> list[float]:
        return [round(v, 3) for v in (r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2,
                                      r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2)]
    core, parts, walls = core_outline(plan["core"])
    half = plan["corridor_w"] / 2
    return {"units": [{"rect": rect(u), "area_m2": round(u["w"] * u["d"], 1)} for u in plan["units"]],
            "entry": rect(plan["entry"]) if plan.get("entry") else None, "service": rect(plan["service"]) if plan.get("service") else None,
            "corridor": [round(v, 3) for v in (EXT_WALL / 2 - fw / 2, -half, fw / 2 - EXT_WALL / 2, half)],
            "core": core, "lift": rect(parts["lift"]),
            "stairs": [rect(parts["stair1"]), rect(plan["stair2"])], "walls": [*wall_lines(plan), *walls]}

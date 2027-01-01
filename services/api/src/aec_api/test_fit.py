"""Test fitting (TestFit-style) — fit a unit mix to a floor plate and optimize yield.

`layout()` tiles a unit mix along a double-loaded corridor on a rectangular floor plate (units on
both sides of a central corridor) and returns placed unit rectangles + yield metrics. `parking()`
sizes parking to a stalls/unit ratio. `compare()` evaluates several schemes side-by-side so the
team can find the one that pencils. Pure — no IFC needed (the geometry rects feed massing).

IFC-native is the differentiator: the same placed rectangles become real IfcSpaces in the model."""
from __future__ import annotations

import math
from typing import Any

M2_TO_SF = 10.7639
DEFAULT_MIX = [
    {"name": "Studio", "target_sf": 500, "mix_pct": 0.2},
    {"name": "1BR", "target_sf": 750, "mix_pct": 0.5},
    {"name": "2BR", "target_sf": 1050, "mix_pct": 0.3},
]


def layout(plate_w: float, plate_d: float, floors: int = 1, unit_types: list[dict] | None = None,
           corridor_w: float = 1.8, max_lease_depth_m: float = 9.0) -> dict[str, Any]:
    """Double-loaded corridor fit on a plate_w × plate_d (m) plate. R1 (Willis, *Form Follows
    Finance*): leasable depth is daylight-limited — space deeper than `max_lease_depth_m` (~25–30 ft)
    from a window earns no rent, so a too-deep plate loses rentable area to a dark interior core.
    Returns placed units (metres) + yield metrics incl. **daylight efficiency** (rentable ÷ gross)."""
    types = unit_types or DEFAULT_MIX
    total_pct = sum(t.get("mix_pct", 0) for t in types) or 1.0
    bay_d = max(2.5, (plate_d - corridor_w) / 2)          # geometric depth per side (m)
    lease_d = min(bay_d, max_lease_depth_m)               # daylight-limited *leasable* depth (m)
    units: list[dict] = []
    by_type: dict[str, int] = {t["name"]: 0 for t in types}

    # unit widths sized so width × leasable-depth ≈ target SF; tile each side along X
    seq: list[tuple[str, float]] = []
    for t in types:
        w_m = max(2.5, (float(t["target_sf"]) / M2_TO_SF) / lease_d)
        n = max(1, round((t.get("mix_pct", 0) / total_pct) * 12))
        seq += [(t["name"], w_m)] * n
    if not seq:
        seq = [("Unit", 8.0)]

    for _side, y_sign in (("N", 1), ("S", -1)):
        x = -plate_w / 2
        i = 0
        cy = y_sign * (plate_d / 2 - lease_d / 2)          # units pulled to the facade (daylight)
        while True:
            name, w_m = seq[i % len(seq)]
            if x + w_m > plate_w / 2 + 0.01:
                break
            units.append({"name": name, "cx": round(x + w_m / 2, 2), "cy": round(cy, 2),
                          "w": round(w_m, 2), "d": round(lease_d, 2)})
            by_type[name] = by_type.get(name, 0) + 1
            x += w_m
            i += 1

    units_per_floor = len(units)
    total_units = units_per_floor * max(1, floors)
    nsf_floor = sum(u["w"] * u["d"] for u in units) * M2_TO_SF   # rentable (daylight-aware)
    gsf_floor = plate_w * plate_d * M2_TO_SF
    core_depth = round(max(0.0, plate_d - 2 * lease_d - corridor_w), 2)   # dark non-rentable strip
    # core-efficiency: share of the gross plate NOT lost to the dark daylight core (the vertical-
    # circulation / interior strip a too-deep plate can't rent). 1.0 on a shallow plate; falls as depth
    # pushes area past the daylight reach. Distinct from `efficiency`, which also nets out the corridor.
    gross_m2 = plate_w * plate_d
    core_efficiency = round(1 - (core_depth * plate_w) / gross_m2, 3) if gross_m2 else 0.0
    by_type_total = {k: v * max(1, floors) for k, v in by_type.items()}
    return {
        "units": units,                                  # one floor's placed rects (metres)
        "corridor": {"w": corridor_w, "length": round(plate_w, 2)},
        "bay_depth": round(bay_d, 2), "leasable_depth": round(lease_d, 2),
        "daylight_limited": bay_d > max_lease_depth_m + 0.01, "core_depth_m": core_depth,
        "egress": egress(plate_w, plate_d),
        "metrics": {
            "units_per_floor": units_per_floor,
            "total_units": total_units,
            "nsf_per_floor": round(nsf_floor),
            "gsf_per_floor": round(gsf_floor),
            "total_nsf": round(nsf_floor * max(1, floors)),
            "total_gsf": round(gsf_floor * max(1, floors)),
            "efficiency": round(nsf_floor / gsf_floor, 3) if gsf_floor else 0.0,
            "daylight_efficiency": round(nsf_floor / gsf_floor, 3) if gsf_floor else 0.0,
            "core_efficiency": core_efficiency,
            "avg_unit_sf": round(nsf_floor / units_per_floor) if units_per_floor else 0,
            "mix": by_type_total,
        },
    }


# IBC occupant-load factors (Table 1004.5), gross m² per occupant, and travel-distance limits
# (Table 1017.2): (sprinklered, non-sprinklered) metres. Approximations for early test-fit checks.
_OCC_LOAD_M2 = {"residential": 18.6, "office": 9.3, "business": 9.3, "mercantile": 5.6, "assembly": 1.4}
_TRAVEL_LIMIT_M = {"residential": (76.0, 61.0), "office": (91.0, 61.0), "business": (91.0, 61.0),
                   "mercantile": (76.0, 61.0), "assembly": (76.0, 61.0)}


def _modelled_separation(plate_w: float, plate_d: float) -> tuple[float, str]:
    """(separation, basis) of the two egress stairs AS THIS PRODUCT WILL DRAW THEM on a bare plate.

    Laid out by `floor_layout` — the one module `massing.generate_ifc` draws from — so the screen's
    number is a prediction of the model rather than a rule of thumb about buildings in general. The
    unit count does not move the core or the second stair (both are placed before any apartment is
    allocated), so `n=0` is passed deliberately.

    Falls back to the old `plate_w * 0.8` heuristic, **labelled as a heuristic**, only where the
    layout module cannot be reached or declines to place a second stair on a plate this small. An
    unlabelled fallback is how the original assumption survived unexamined, so the label is the point.
    """
    try:
        from aec_data import floor_layout as fl  # type: ignore

        plan = fl.plan_floor(plate_w, plate_d, 0, core=True)
        core, stair2 = plan.get("core"), plan.get("stair2")
        if core and stair2:
            s1 = fl.core_parts(core["cx"], core["cy"], core["w"], core["d"], core["stair_dx"])["stair1"]
            return math.dist((s1["cx"], s1["cy"]), (stair2["cx"], stair2["cy"])), "modelled layout"
    except Exception:  # noqa: BLE001 — a screen must still answer when the layout module is absent
        pass
    return plate_w * 0.8, "heuristic (layout unavailable) — verify against the model"


def egress(plate_w: float, plate_d: float, n_stairs: int = 2, sprinklered: bool = True,
           occupancy: str = "residential", floors: int = 1, corridor_w: float = 1.8) -> dict[str, Any]:
    """A2 — egress / life-safety screen on a rectangular plate (IBC-style, approximate). Checks the
    big four early-design fails: max **travel distance** (1017.2), **occupant load** & required
    **egress width** (1004.5 / 1005.3), minimum **number of exits** (1006.3.2), and **exit
    separation** (1007.1.1, ½ diagonal / ⅓ if sprinklered). Returns per-check detail + flags; keeps
    the original top-level keys (stairs / max_travel_m / limit_m / compliant / flags) for callers."""
    occ = occupancy if occupancy in _OCC_LOAD_M2 else "residential"
    travel_limit = _TRAVEL_LIMIT_M[occ][0 if sprinklered else 1]
    travel = plate_w / (2 * max(1, n_stairs)) + plate_d / 2     # to nearest of n stairs, + half-depth

    # occupant load (worst single floor drives stair/exit sizing) + required egress width
    floor_area = plate_w * plate_d
    occ_per_floor = math.ceil(floor_area / _OCC_LOAD_M2[occ])
    width_per_occ = 7.6 if sprinklered else 12.7                # mm/occupant, stairways (1005.3.1)
    req_width_mm = occ_per_floor * width_per_occ
    provided_width_mm = n_stairs * 1118                         # 1118 mm = 44" min stair width each

    # minimum number of exits by occupant load (1006.3.2)
    min_exits = 2 if occ_per_floor <= 500 else 3 if occ_per_floor <= 1000 else 4

    # exit remoteness (IBC 1007.1.1): exits ≥ ½ the plate diagonal apart, ⅓ with sprinklers.
    #
    # EXIT-REMOTE. This read `achieved_sep = plate_w * 0.8`, on the stated assumption that "stairs sit
    # toward opposite corridor ends" — and **this product does not place them there.**
    # `floor_layout.plan_floor` puts stair 1 inside the core and stair 2 hard against the left end just
    # off the corridor, so the separation is shorter, and shorter by an amount that depends on
    # `plate_d` — which `plate_w * 0.8` cannot see at all, while the diagonal it is compared against
    # grows with it.
    #
    # Measured across fourteen plates: the assumption over-states the built separation on **all
    # fourteen**, by **1.01 m to 6.06 m**, and never under-states. On **two** — 26 x 16 and 30 x 30,
    # both DEEP plates — it reported the base rule MET on a building whose stairs the generator draws
    # below it (14.85 m vs 15.26 m; 17.94 m vs 21.21 m). *The error is not random: a heuristic in
    # `plate_w` alone is wrong in one direction and worst exactly where depth matters.*
    #
    # (An earlier draft of this note said "1.8 m to 15.7 m, eight of eleven". Those were real numbers
    # from `massing._open_stair2` — the placement used on a plate with NO unit plan — and the floors
    # this screen is about are laid out by `plan_floor`. *A measurement of the wrong code path is a
    # confident number about a building nobody builds*, which is the same mistake as the assumption
    # it replaced, one layer in.)
    #
    # *A screen may approximate the world; it may not approximate the building its own product will
    # draw, because that one it can simply ask.* It asks now, through the same function the generator
    # lays the floor out with, so this answer and the model cannot disagree.
    diagonal = math.hypot(plate_w, plate_d)
    req_sep = diagonal * (1 / 3 if sprinklered else 1 / 2)
    achieved_sep, sep_basis = _modelled_separation(plate_w, plate_d) if n_stairs >= 2 else (0.0, "one exit")

    checks = [
        {"name": "Two means of egress", "ok": n_stairs >= 2, "value": n_stairs, "limit": min_exits},
        {"name": "Max travel distance (m)", "ok": travel <= travel_limit,
         "value": round(travel, 1), "limit": travel_limit},
        {"name": "Egress width (mm)", "ok": provided_width_mm >= req_width_mm,
         "value": provided_width_mm, "limit": round(req_width_mm)},
        {"name": "Exit separation (m)", "ok": achieved_sep >= req_sep,
         "value": round(achieved_sep, 2), "limit": round(req_sep, 2)},
    ]
    flags: list[str] = []
    if n_stairs < min_exits:
        flags.append(f"Fewer than {min_exits} means of egress — {occ} at {occ_per_floor} occ/floor "
                     f"requires ≥{min_exits}." if min_exits > 2 else
                     "Fewer than two means of egress — most occupancies require ≥2.")
    if travel > travel_limit:
        flags.append(f"Max travel distance ≈ {travel:.0f} m exceeds the {travel_limit:.0f} m limit — "
                     "add a stair or shorten the corridor.")
    if provided_width_mm < req_width_mm:
        flags.append(f"Egress width {provided_width_mm:.0f} mm < required {req_width_mm:.0f} mm for "
                     f"{occ_per_floor} occupants — widen or add a stair.")
    if achieved_sep < req_sep:
        # Two decimals, not none: at 19.20 against 19.21 the old `:.0f` printed "≈ 19 m apart, below
        # the 19 m remoteness rule", which reads as a rounding artefact rather than a finding and
        # invites the reader to dismiss a real one. *A flag whose own numbers look equal is a flag
        # nobody acts on.*
        flags.append(f"Exits ≈ {achieved_sep:.2f} m apart, below the {req_sep:.2f} m remoteness rule "
                     "(½ diagonal, ⅓ if sprinklered) — separate the stairs.")

    return {"stairs": n_stairs, "max_travel_m": round(travel, 1), "limit_m": travel_limit,
            "sprinklered": sprinklered, "occupancy": occ,
            "occupant_load_per_floor": occ_per_floor, "occupant_load_total": occ_per_floor * max(1, floors),
            "required_egress_width_mm": round(req_width_mm), "provided_egress_width_mm": provided_width_mm,
            "min_exits_required": min_exits, "exit_separation_m": round(achieved_sep, 2),
            "required_separation_m": round(req_sep, 2), "exit_separation_basis": sep_basis,
            "checks": checks, "compliant": not flags, "flags": flags}


def parking(units: int, ratio: float = 1.2, kind: str = "surface") -> dict[str, Any]:
    """Size parking to a stalls/unit ratio. SF/stall by type: surface ~320, structured ~350 (incl.
    drive aisles/ramps). Returns stall count + footprint + a rough cost."""
    stalls = math.ceil(units * ratio)
    sf_per = {"surface": 320, "podium": 360, "structured": 350}.get(kind, 320)
    cost_per = {"surface": 5_000, "podium": 28_000, "structured": 32_000}.get(kind, 5_000)
    return {"stalls": stalls, "ratio": ratio, "kind": kind,
            "area_sf": stalls * sf_per, "cost": stalls * cost_per}


# candidate unit-mix presets the optimizer sweeps
_PRESETS: dict[str, list[dict]] = {
    "Studio-heavy": [{"name": "Studio", "target_sf": 480, "mix_pct": 0.6}, {"name": "1BR", "target_sf": 720, "mix_pct": 0.4}],
    "1BR-heavy": [{"name": "Studio", "target_sf": 480, "mix_pct": 0.2}, {"name": "1BR", "target_sf": 720, "mix_pct": 0.6}, {"name": "2BR", "target_sf": 1000, "mix_pct": 0.2}],
    "Balanced": DEFAULT_MIX,
    "2BR-heavy": [{"name": "1BR", "target_sf": 750, "mix_pct": 0.3}, {"name": "2BR", "target_sf": 1050, "mix_pct": 0.5}, {"name": "3BR", "target_sf": 1350, "mix_pct": 0.2}],
    "Family": [{"name": "2BR", "target_sf": 1100, "mix_pct": 0.6}, {"name": "3BR", "target_sf": 1400, "mix_pct": 0.4}],
}


def depth_range(plate_d: float, n: int = 5) -> list[float]:
    """A symmetric plate-depth sweep around `plate_d` (×0.6 … ×1.4), clamped to a buildable band
    (a double-loaded plate needs ≥ ~14 m and rarely exceeds ~45 m). Used to find the depth where
    daylight-limited yield peaks before a dark interior core starts eating rentable area."""
    factors = [0.6, 0.8, 1.0, 1.2, 1.4] if n >= 5 else [0.7, 1.0, 1.3]
    seen: list[float] = []
    for f in factors:
        d = round(min(45.0, max(14.0, plate_d * f)), 1)
        if d not in seen:
            seen.append(d)
    return sorted(seen)


def optimize(plate_w: float, plate_d: float, floors: int, targets: dict | None = None,
             econ: dict | None = None, depths: list[float] | None = None) -> dict[str, Any]:
    """Generative design — sweep unit-mix presets × parking ratios (× optional **plate depths**), score
    each on yield-on-cost and the development spread, filter by `targets` (min_units, min_efficiency,
    max_parking_ratio, min_yoc), and rank. `econ`: rent_psf_yr, hard_psf, stall_cost, opex_ratio, land,
    **stabilized_occ** (lease-up vacancy) and **exit_cap** (for the dev spread). Pass `depths=[…]` (or
    `targets.sweep_depth=True` for an auto range) to make **daylight-limited leasable depth an optimize
    objective** — the result then carries a `depth_curve` (best yield + daylight/core efficiency per
    depth), surfacing where a plate stops paying for its own depth. Yield-on-cost and the spread use the
    canonical proforma functions, so this generative screen stays consistent with the full underwriting.
    "Find the deal that pencils — at the depth that pencils.\""""
    from .proforma import returns  # canonical YoC + dev-spread (untie from a proxy)

    t = targets or {}
    e = {"rent_psf_yr": 34.0, "hard_psf": 220.0, "stall_cost": 12_000.0, "opex_ratio": 0.35,
         "land": 0.0, "stabilized_occ": 0.93, "exit_cap": 0.05, **(econ or {})}
    depth_set = depths if depths else (depth_range(plate_d) if t.get("sweep_depth") else [plate_d])
    swept = len(depth_set) > 1
    candidates = []
    for pd in depth_set:
        for mix_name, mix in _PRESETS.items():
            for pr in (0.5, 1.0, 1.5):
                lay = layout(plate_w, pd, floors, mix)
                m = lay["metrics"]
                pk = parking(m["total_units"], pr)
                nsf, gsf = m["total_nsf"], m["total_gsf"]
                egi = nsf * e["rent_psf_yr"] * e["stabilized_occ"]      # effective gross income (vacancy)
                noi = egi * (1 - e["opex_ratio"])
                cost = gsf * e["hard_psf"] + pk["cost"] + e["land"]
                yoc = round(returns.yield_on_cost(noi, cost), 4)
                spread = round(returns.dev_spread(yoc, e["exit_cap"]) * 10000)   # basis pts vs exit cap
                name = f"{mix_name} · {pr:g}/unit pkg" + (f" · {pd:g}m deep" if swept else "")
                candidates.append({
                    "name": name, "mix_preset": mix_name, "parking_ratio": pr, "plate_d": round(pd, 1),
                    "total_units": m["total_units"], "efficiency": m["efficiency"],
                    "daylight_efficiency": m["daylight_efficiency"], "core_efficiency": m["core_efficiency"],
                    "daylight_limited": lay["daylight_limited"], "core_depth_m": lay["core_depth_m"],
                    "total_nsf": nsf, "parking_stalls": pk["stalls"],
                    "noi": round(noi), "total_cost": round(cost),
                    "yield_on_cost": yoc, "dev_spread_bps": spread,
                })
    # filter by targets
    def passes(c: dict) -> bool:
        return (c["total_units"] >= t.get("min_units", 0)
                and c["efficiency"] >= t.get("min_efficiency", 0)
                and c["parking_ratio"] <= t.get("max_parking_ratio", 99)
                and c["yield_on_cost"] >= t.get("min_yoc", 0))
    feasible = [c for c in candidates if passes(c)]
    objective = t.get("objective", "yield_on_cost")
    feasible.sort(key=lambda c: c.get(objective, 0), reverse=True)
    # per-depth best (the "form follows finance" curve) — the depth where yield peaks
    curve = []
    for pd in sorted(depth_set):
        at = [c for c in feasible if c["plate_d"] == round(pd, 1)]
        if at:
            top = max(at, key=lambda c: c.get(objective, 0))
            curve.append({"plate_d": round(pd, 1), "yield_on_cost": top["yield_on_cost"],
                          "daylight_efficiency": top["daylight_efficiency"],
                          "core_efficiency": top["core_efficiency"], "total_units": top["total_units"],
                          "dev_spread_bps": top["dev_spread_bps"]})
    best_depth = max(curve, key=lambda c: c.get(objective, 0))["plate_d"] if curve else None
    return {"considered": len(candidates), "feasible": len(feasible),
            "ranked": feasible[:8], "best": feasible[0] if feasible else None,
            "objective": objective, "swept_depths": [round(d, 1) for d in sorted(depth_set)],
            "depth_curve": curve, "best_depth_m": best_depth}


def compare(plate_w: float, plate_d: float, floors: int, schemes: list[dict]) -> dict[str, Any]:
    """Evaluate several schemes side-by-side. Each scheme: {name, unit_types?, parking_ratio?,
    parking_kind?}. Returns per-scheme yield metrics + parking, ranked by total units."""
    out = []
    for sc in schemes:
        lay = layout(plate_w, plate_d, floors, sc.get("unit_types"),
                     corridor_w=float(sc.get("corridor_w", 1.8)))
        m = lay["metrics"]
        pk = parking(m["total_units"], float(sc.get("parking_ratio", 1.2)), sc.get("parking_kind", "surface"))
        out.append({
            "name": sc.get("name", "Scheme"),
            "total_units": m["total_units"], "efficiency": m["efficiency"],
            "daylight_efficiency": m["daylight_efficiency"], "daylight_limited": lay["daylight_limited"],
            "total_nsf": m["total_nsf"], "total_gsf": m["total_gsf"],
            "avg_unit_sf": m["avg_unit_sf"], "mix": m["mix"],
            "parking_stalls": pk["stalls"], "parking_area_sf": pk["area_sf"],
        })
    out.sort(key=lambda s: s["total_units"], reverse=True)
    # egress/life-safety is a plate-level property (depends on plate dims + stairs, not the unit mix),
    # so report it once for the plate rather than per scheme.
    return {"schemes": out, "best": out[0]["name"] if out else None,
            "plate": {"w": plate_w, "d": plate_d, "floors": floors},
            "egress": egress(plate_w, plate_d, floors=floors)}

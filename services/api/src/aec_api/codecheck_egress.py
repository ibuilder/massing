"""Computed occupancy-load + egress-capacity analysis (Wave 9 · W9-2) — extracted from `codecheck.py`.

A COMPUTED pre-check over the model's IfcSpaces / IfcDoors: the depth layer above the presence-only
`/elements/code-check`. Encodes IBC *thresholds* (which are facts of law), never ICC prose. NOT a certified
review or a substitute for the AHJ; travel-distance / performance-based egress are out of scope.

Fully decoupled from the free-text code-check half of `codecheck.py`; that module re-exports the public
functions here (`egress_analysis`, `code_analysis`, `approvability`, `egress_from_model`) as a façade, so
`codecheck.approvability` etc. keep working unchanged.
"""
from __future__ import annotations

import math
import re
from typing import Any

# --- Computed occupancy-load + egress-capacity analysis (Wave 9 · W9-2) ------------------------------
# A COMPUTED pre-check over the model's IfcSpaces/IfcDoors — the depth layer above the presence-only
# /elements/code-check. Encodes IBC *thresholds* (which are facts), never ICC prose. NOT a certified
# review or a substitute for the AHJ; travel-distance / performance-based egress are out of scope.
_M2_TO_FT2 = 10.7639
_M_TO_IN = 39.3701
_MIN_EGRESS_DOOR_M = 0.813   # 32 in clear width (IBC 1010.1.1)

# IBC Table 1004.5 — maximum floor-area allowance per occupant (ft²/occupant) + basis (net vs gross).
_OCC_FACTORS = [   # (keyword regex, label, ft²/occupant, basis)
    (r"assembly.*concentrat|chairs? only|theater|auditorium|arena|stadium", "Assembly (concentrated)", 7, "net"),
    (r"assembly|dining|restaurant|conference|lobby|gym|exhibit|worship|church", "Assembly (unconcentrated)", 15, "net"),
    (r"kitchen", "Commercial kitchen", 200, "gross"),
    (r"classroom|education|school|daycare|kindergarten", "Educational (classroom)", 20, "net"),
    (r"office|business|clinic|bank|professional|admin", "Business", 150, "gross"),
    (r"mercantile|retail|store|sales|shop", "Mercantile", 60, "gross"),
    (r"resid|dwelling|apartment|hotel|dorm|sleeping|bedroom|guest", "Residential", 200, "gross"),
    (r"warehouse|storage|stock", "Storage", 500, "gross"),
    (r"industrial|factory|manufactur", "Industrial", 100, "gross"),
    (r"institution|hospital|nursing|patient|ward", "Institutional", 240, "gross"),
    (r"parking|garage", "Parking", 200, "gross"),
    (r"mechanical|electrical|equipment|utility|riser|shaft|closet|corridor|circulation", "Accessory", 300, "gross"),
]
_DEFAULT_FACTOR = ("Business (assumed)", 150, "gross")


# CODE-2: edition-scoped occupant-load-factor deltas (facts of law). The one well-established change in
# Table 1004.5 across current editions: Business areas moved from 100 gross (IBC 2012/2015) to 150 gross
# (IBC 2018 onward). Same regex label, edition-dependent factor. Everything else is stable across editions.
_OCC_FACTOR_BY_EDITION: dict[str, dict[int, int]] = {
    "Business": {2012: 100, 2015: 100, 2018: 150, 2021: 150, 2024: 150},
    "Business (assumed)": {2012: 100, 2015: 100, 2018: 150, 2021: 150, 2024: 150},
}


def _edition_factor(label: str, factor: int, edition: int | None) -> int:
    """Apply an edition-specific occupant-load factor when one differs from the default (else `factor`)."""
    if edition is None:
        return factor
    table = _OCC_FACTOR_BY_EDITION.get(label)
    return table.get(int(edition), factor) if table else factor


def _occ_factor(text: str, edition: int | None = None, building: str = "") -> tuple[str, int, str]:
    """`building` is the occupancy the building states, used where `text` matches no known use."""
    for t in ((text or "").lower(), (building or "").lower()):
        for rx, label, factor, basis in _OCC_FACTORS:
            if re.search(rx, t):
                return label, _edition_factor(label, factor, edition), basis
    label, factor, basis = _DEFAULT_FACTOR
    return label, _edition_factor(label, factor, edition), basis


def _space_area_ft2(e: dict) -> float | None:
    qtos = e.get("qtos") or {}
    q = qtos.get("Qto_SpaceBaseQuantities") or {}
    for key in ("NetFloorArea", "GrossFloorArea"):
        v = q.get(key)
        if isinstance(v, (int, float)):
            return float(v) * _M2_TO_FT2
    return None


def _space_occupancy(e: dict) -> str:
    p = (e.get("psets") or {}).get("Pset_SpaceOccupancyRequirements") or {}
    return str(p.get("OccupancyType") or e.get("name") or e.get("long_name") or "")


def _door_width_m(e: dict) -> float | None:
    # authored doors store their clear width in the OverallWidth ATTRIBUTE (not a pset); prefer it,
    # then fall back to the (less common) quantity/pset widths.
    ow = e.get("overall_width")
    if isinstance(ow, (int, float)) and ow > 0:
        return float(ow)
    for container, grp, key in (("qtos", "Qto_DoorBaseQuantities", "Width"),
                                ("psets", "Pset_DoorCommon", "Width")):
        v = ((e.get(container) or {}).get(grp) or {}).get(key)
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


def egress_analysis(elements: dict[str, dict], edition: int | None = None, building: str = "") -> dict[str, Any]:
    """Occupant load (IBC 1004) per space + building total, and egress capacity (IBC 1005) vs the
    provided egress-door width. `elements` is the property index {guid: element-dict}. `edition` (an IBC
    year) selects edition-scoped load factors (CODE-2) — e.g. the Business factor is 100 gross ≤2015 vs 150
    gross ≥2018; None keeps the current-edition default (150). `building` is the building's stated occupancy."""
    spaces: list[dict] = []
    by_occ: dict[str, dict] = {}
    total_load, total_area = 0, 0.0
    for guid, e in elements.items():
        if e.get("ifc_class") != "IfcSpace":
            continue
        area = _space_area_ft2(e)
        # a stated use the table does not know keeps the assumed default; the building's would hide it
        stated = ((e.get("psets") or {}).get("Pset_SpaceOccupancyRequirements") or {}).get("OccupancyType")
        label, factor, basis = _occ_factor(_space_occupancy(e), edition, "" if stated else building)
        if area is None:
            spaces.append({"guid": guid, "name": e.get("name"), "occupancy": label,
                           "storey_guid": e.get("storey_guid"),
                           "area_ft2": None, "load": None, "note": "no floor-area quantity"})
            continue
        load = math.ceil(area / factor - 1e-6)   # round up genuine fractions, not float-dust
        total_load += load
        total_area += area
        agg = by_occ.setdefault(label, {"occupancy": label, "factor": factor, "basis": basis,
                                        "spaces": 0, "area_ft2": 0.0, "load": 0})
        agg["spaces"] += 1
        agg["area_ft2"] = round(agg["area_ft2"] + area, 1)
        agg["load"] += load
        spaces.append({"guid": guid, "name": e.get("name"), "occupancy": label, "factor": factor,
                       "basis": basis, "area_ft2": round(area, 1), "load": load,
                       "storey_guid": e.get("storey_guid"),
                       "needs_2_exits": load > 49})
    # egress capacity: required egress width = occupant load × 0.15 in/occ (IBC 1005.3.2, doors/level)
    req_in = round(total_load * 0.15, 1)
    doors = below_min = 0
    provided_in = 0.0
    min_fail: list[str] = []
    for guid, e in elements.items():
        if e.get("ifc_class") != "IfcDoor":
            continue
        w = _door_width_m(e)
        if w is None:
            continue
        doors += 1
        if w + 1e-6 < _MIN_EGRESS_DOOR_M:
            below_min += 1
            min_fail.append(guid)
        else:
            provided_in += w * _M_TO_IN   # egress-capable doors contribute capacity
    return {
        "code_edition": int(edition) if edition else None,
        "building": {"occupant_load": total_load, "area_ft2": round(total_area, 1),
                     "spaces": sum(1 for s in spaces if s["load"] is not None),
                     "spaces_missing_area": sum(1 for s in spaces if s["load"] is None)},
        "egress": {"required_width_in": req_in, "provided_width_in": round(provided_in, 1),
                   "adequate": (round(provided_in, 1) >= req_in) if total_load else None,
                   "factor_in_per_occ": 0.15, "code": "IBC 1005.3"},
        "doors": {"checked": doors, "below_min_32in": below_min, "fail_guids": min_fail,
                  "min_clear_m": _MIN_EGRESS_DOOR_M, "code": "IBC 1010.1.1"},
        "by_occupancy": sorted(by_occ.values(), key=lambda x: -x["load"]),
        "spaces": spaces,
        "citations": ["IBC 1004.5 (occupant-load factors)", "IBC 1005.3 (egress width per occupant)",
                      "IBC 1006.2 (two exits when load > 49)", "IBC 1010.1.1 (32 in min clear door)"],
        "disclaimer": "Pre-check / design assist computed from the IFC — not a certified code review or "
                      "a substitute for the authority having jurisdiction. Travel-distance and "
                      "performance-based egress are out of scope.",
    }


# IBC occupancy-label → group letter (Ch. 3), for the code-analysis summary. Matched as ordered
# substrings, NOT exact keys — the labels `_occ_factor` emits carry parentheticals and synonyms
# ("Assembly (unconcentrated)", "Educational (classroom)", "Industrial", "Business (assumed)"), so an
# exact dict silently drops most of them to "". First substring hit wins (order matters where a label
# could match two keys). Accessory/utility spaces have no standalone group → left unresolved ("").
_OCC_GROUP_MATCH: list[tuple[str, str]] = [
    ("assembly", "A"), ("kitchen", "B"), ("business", "B"), ("educational", "E"),
    ("institutional", "I"), ("mercantile", "M"), ("residential", "R"),
    ("parking", "S"), ("storage", "S"), ("industrial", "F"), ("factory", "F"),
    ("high-hazard", "H"),
]


# --- EXIT-REMOTE: the one egress rule whose answer is a premise nobody states -----------------------
#
# IBC 1007.1.1 requires the two required exits to stand at least **half** the served area's maximum
# overall diagonal apart; Exception 2 relaxes that to **one third** where an approved automatic
# sprinkler system is installed. That single premise moves the threshold by 50%, and this tree takes
# the exception in three places without ever recording it:
#
#   * `massing._floor_core`'s own comment — *"two stairs are remote (>=1/3-diagonal separation,
#     IBC 1007.1.1) — two code-positioned exits"*;
#   * `floor_layout.MAX_DEAD_END = 12.0`, annotated *"the IBC's sprinklered 50 ft"* (the base
#     dead-end limit is 20 ft);
#   * `test_fit.egress(sprinklered=True)`, whose default is the exception.
#
# Meanwhile `code_analysis(sprinklered=False)` defaults the OTHER way, and the one screen that
# renders the value has never passed it — so the same building is assumed sprinklered by the early
# screen and unsprinklered by the code sheet. Measured on a default-generated 5-storey residential
# model (24 x 30 m plate, diagonal 38.42 m): the two egress stairs stand **13.97 m** apart, which
# clears the one-third threshold (12.81 m) and misses the base rule (19.21 m) by 5.24 m, and the IFC
# contains **zero** fire-suppression elements. *The building is on the right side of the rule only if
# a premise the model does not substantiate happens to be true.*
#
# So the premise is resolved from the model and CARRIES ITS BASIS, and an unresolved premise yields a
# verdict of `None` with both thresholds reported — never a confident pass under the more generous
# one. An absent sprinkler system is not the same fact as a building with no sprinklers: the model may
# simply not draw them, which is why `sprinkler_basis` returns `None` rather than `False`.
#: MEP-FP authors hydrants, hose reels and the fire-department connection as
#: `IfcFireSuppressionTerminal` too (`edit_mep._FIRE_EQUIPMENT`), because that is what the schema
#: says they are: `IfcFireSuppressionTerminalTypeEnum` is BREECHINGINLET, FIREHYDRANT, HOSEREEL,
#: SPRINKLER, SPRINKLERDEFLECTOR. So the CLASS cannot answer "is this building sprinklered" — only
#: the PredefinedType can, and the first draft of this file asked the class. That was wrong in the
#: UNSAFE direction: one hydrant in the yard returned `sprinklered: True`, basis "modelled", and
#: handed the storey the IBC 1007.1.1 one-third exception it had not earned. *A broader class than
#: the question is not a conservative approximation of it — here it is the permissive one.*
#: (The same draft also listed "IfcSprinkler", which is not an entity in any IFC schema, so that
#: half of the tuple matched nothing ever. A name that resolves to nothing fails silently, and
#: beside a name that over-matches it looks like breadth.)
_SPRINKLER_TYPES = ("SPRINKLER", "SPRINKLERDEFLECTOR")


def sprinkler_basis(model, stated: bool | None = None) -> dict[str, Any]:
    """Is the building sprinklered, and HOW was that decided?

    `stated` is a caller's assertion and wins when given — a project knows its own fire-protection
    scope and the IFC may predate it. Otherwise the model answers: any fire-suppression element makes
    it `True`; **none makes it `None`, not `False`**, because "nothing is drawn" and "nothing is
    installed" are different claims and only one of them is in the file. Callers that collapse the
    two are the defect this exists to stop.
    """
    if stated is not None:
        return {"sprinklered": bool(stated), "basis": "stated", "suppression_elements": None,
                "note": ("Sprinklered per the caller/project — the IBC 1007.1.1 one-third exit "
                         "separation and the §506/§504 sprinkler increase apply."
                         if stated else
                         "Unsprinklered per the caller/project — the base IBC 1007.1.1 one-half exit "
                         "separation applies and no sprinkler area/height increase is available.")}
    import ifcopenshell.util.element as ue

    n = other = 0
    try:
        terminals = model.by_type("IfcFireSuppressionTerminal")
    except Exception:  # noqa: BLE001 — a schema without the class is an absence, not an error
        terminals = []
    for t in terminals:
        # Through `get_predefined_type`, so a head whose type sits on the IfcFireSuppressionTerminalType
        # rather than the occurrence is still counted. Reading `t.PredefinedType` alone misses every
        # model authored type-first, which is how a library-driven MEP model is normally built.
        pt = str(ue.get_predefined_type(t) or "").upper()
        if pt in _SPRINKLER_TYPES:
            n += 1
        else:
            other += 1
    if n:
        return {"sprinklered": True, "basis": "modelled", "suppression_elements": n,
                # Not "substantiate". N heads prove a system is DRAWN, not that it covers the building
                # to NFPA-13 density — `mep.sprinkler_coverage` is the check that answers that, and a
                # verdict that overstates its own evidence is the defect this whole item is about.
                "note": f"{n} sprinkler head(s) modelled — a suppression system is drawn. Coverage "
                        f"density is a separate check (sprinkler coverage, NFPA-13)."
                        + (f" {other} other fire-protection element(s) (hydrant/hose reel/FDC) are "
                           "present and are not sprinklers." if other else "")}
    return {"sprinklered": None, "basis": "not_modelled", "suppression_elements": 0,
            # Naming the non-sprinkler kit matters: a model holding a hydrant and an FDC is NOT a
            # model with no fire protection drawn, and a reader told only "no sprinkler heads" would
            # reasonably think nobody had started. *Saying what was found instead is the difference
            # between "unanswered" and "answered no".*
            "note": (f"{other} fire-protection element(s) are modelled (hydrant/hose reel/FDC) but "
                     "none is a sprinkler head, so they are not sprinklers for IBC 1007.1.1. "
                     if other else "No sprinkler heads in the model. ")
                    + "This does not mean the building is "
                      "unsprinklered — it means the IFC does not say. Resolve it (most Group R and "
                    "high-rise work requires suppression throughout, IBC 903.2.8 / 903.2.11) before "
                    "relying on any threshold that depends on it."}


def _storey_stairs(model) -> dict[str, list[dict[str, Any]]]:
    """Egress stairs per building storey, with world-space plan positions.

    Keyed by the storey's own `GlobalId`, never its Name: two storeys may share a name and a reader
    merging them would compare a stair on level 2 with one on level 5 and report a separation no
    occupant can walk.
    """
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.unit as uu

    scale = uu.calculate_unit_scale(model)
    out: dict[str, list[dict[str, Any]]] = {}
    for st in model.by_type("IfcBuildingStorey"):
        out[st.GlobalId] = []
    for el in model.by_type("IfcStair"):
        try:
            mtx = up.get_local_placement(el.ObjectPlacement)
            x, y = float(mtx[0][3]) * scale, float(mtx[1][3]) * scale
        except Exception:  # noqa: BLE001 — a stair with no placement cannot be measured, only named
            x = y = None
        st = ue.get_container(el)
        while st is not None and not st.is_a("IfcBuildingStorey"):
            st = ue.get_container(st) if hasattr(st, "GlobalId") else None
        key = st.GlobalId if st is not None else ""
        out.setdefault(key, []).append({"guid": el.GlobalId, "name": getattr(el, "Name", None),
                                        "x": x, "y": y})
    return out


def _profile_points(prof) -> list[tuple[float, float]]:
    """Corner points of a swept-area profile, in the profile's own 2D coordinates.

    A rectangle is four corners, an arbitrary closed profile its polyline vertices. Anything else
    returns `[]`, which the caller must treat as *unmeasured* rather than as a zero-sized plate — a
    circular or I-section slab is not a plate of no extent.
    """
    if prof is None:
        return []
    try:
        if prof.is_a("IfcRectangleProfileDef"):
            hx, hy = float(prof.XDim) / 2, float(prof.YDim) / 2
            pts = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
        elif prof.is_a("IfcArbitraryClosedProfileDef") and prof.OuterCurve.is_a("IfcPolyline"):
            pts = [(float(c.Coordinates[0]), float(c.Coordinates[1])) for c in prof.OuterCurve.Points]
        else:
            return []
        pos = getattr(prof, "Position", None)          # the profile's own 2D placement, when set
        if pos is not None and pos.Location is not None:
            ox, oy = float(pos.Location.Coordinates[0]), float(pos.Location.Coordinates[1])
            pts = [(x + ox, y + oy) for x, y in pts]
        return pts
    except Exception:  # noqa: BLE001 — a malformed profile is unmeasured, never zero-sized
        return []


def _storey_extent(model, storey_guid: str, scale: float) -> tuple[float, float] | None:
    """Plan extent (w, d) of a storey, from the slabs it contains — the floor plate the exits serve.

    Slabs rather than every product, because a parapet, a footing or a roof bulkhead belongs to the
    storey and is not part of the area being egressed, and the rule measures the **served area**.

    The footprint comes from each slab's swept PROFILE transformed by its placement, not from the
    placement origin alone. A floor is normally ONE slab centred on the plate, so origins alone give
    every storey an extent of 0 x 0 m — measured: all five levels of a generated building came back
    `no_extent`, which fails closed and is therefore safe, and is also useless. *A bounding box over
    one point is a point.* Rotation is handled by transforming the corners rather than assuming the
    slab is axis-aligned.

    **The datum plane is not a floor plate.** `generate_blank_ifc` authors a 30 x 30 m slab named
    "Ground reference" so there is something to draw on, and GROUND-DATUM marked it `ObjectType =
    "DATUM"` precisely so readers could tell. This function did not ask, so on a real 16 x 12 m plate
    (diagonal 20.00 m, half 10.00 m) the datum took the extent to 30 x 30 (diagonal 42.43 m, half
    21.21 m) and two stairs 14.21 m apart went from compliant to a FAILURE on a building that passes.
    *A false failure on a correct building is how a reviewer learns to stop reading the check.*
    """
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up

    from aec_data import ifc_loader

    xs: list[float] = []
    ys: list[float] = []
    for el in model.by_type("IfcSlab"):
        if ifc_loader.is_datum(el):
            continue
        st = ue.get_container(el)
        if st is None or getattr(st, "GlobalId", None) != storey_guid:
            continue
        try:
            mtx = up.get_local_placement(el.ObjectPlacement)
        except Exception:  # noqa: BLE001 — an unplaced slab contributes no extent
            continue
        rep = getattr(el, "Representation", None)
        for r in (rep.Representations if rep is not None else []):
            for item in r.Items:
                if not item.is_a("IfcExtrudedAreaSolid"):
                    continue
                for px, py in _profile_points(item.SweptArea):
                    xs.append((mtx[0][0] * px + mtx[0][1] * py + mtx[0][3]) * scale)
                    ys.append((mtx[1][0] * px + mtx[1][1] * py + mtx[1][3]) * scale)
    if not xs:
        return None
    return max(xs) - min(xs), max(ys) - min(ys)


def exit_remoteness(model, sprinklered: bool | None = None) -> dict[str, Any]:
    """IBC 1007.1.1 — are the required exits placed remotely enough, measured from the MODEL?

    Per storey: the widest separation between two modelled `IfcStair` positions against the served
    plate's overall diagonal, at both the base one-half threshold and the sprinklered one-third
    exception. The widest pair is the right reading: the rule asks that two remote exits EXIST, so a
    third stair beside one of them neither helps nor hurts.

    Three things it refuses to do, each of which would make it useless:

    * **It never scores an unmeasurable storey.** Fewer than two stairs, or a stair with no
      placement, or no slab to take an extent from, lands in `unevaluated` with the reason — not in
      the denominator as a pass. A storey with one stair is a `one_exit` finding, which is a
      different and worse fact than a pair that is too close.
    * **It never picks a threshold the model has not earned.** With the premise unresolved and a
      storey that clears one third but not one half, `compliant` is `None` and
      `depends_on_sprinklers` is `true`. That case is the entire reason this function exists.
    * **It reports the WORST storey, not the average.** Egress is not a budget; one floor whose
      exits are 4 m apart is not offset by five floors where they are 30 m apart.
    """
    import ifcopenshell.util.unit as uu

    scale = uu.calculate_unit_scale(model)
    spr = sprinkler_basis(model, sprinklered)
    names = {st.GlobalId: (getattr(st, "Name", None) or st.GlobalId) for st in model.by_type("IfcBuildingStorey")}
    levels: list[dict[str, Any]] = []
    unevaluated: list[dict[str, Any]] = []

    for guid, stairs in sorted(_storey_stairs(model).items(), key=lambda kv: names.get(kv[0], "")):
        label = names.get(guid) or "(no storey)"
        placed = [s for s in stairs if s["x"] is not None]
        if len(stairs) < 2:
            if stairs:
                unevaluated.append({"storey": label, "storey_guid": guid,
                                    "stairs": len(stairs), "reason": "one_exit",
                                    "detail": "one modelled stair — a second means of egress is "
                                              "required for most occupancies (IBC 1006.3.2)"})
            continue
        if len(placed) < 2:
            unevaluated.append({"storey": label, "storey_guid": guid,
                                "stairs": len(stairs), "reason": "no_placement",
                                "detail": "fewer than two stairs carry a world placement, so no "
                                          "separation can be measured"})
            continue
        extent = _storey_extent(model, guid, scale)
        if not extent or min(extent) <= 0:
            unevaluated.append({"storey": label, "storey_guid": guid,
                                "stairs": len(stairs), "reason": "no_extent",
                                "detail": "no placed IfcSlab on this storey, so the served area's "
                                          "diagonal is unknown"})
            continue
        sep = max(math.dist((a["x"], a["y"]), (b["x"], b["y"]))
                  for i, a in enumerate(placed) for b in placed[i + 1:])
        diag = math.hypot(*extent)
        half, third = diag / 2, diag / 3
        meets_half, meets_third = sep + 1e-9 >= half, sep + 1e-9 >= third
        levels.append({
            "storey": label, "storey_guid": guid,
            "stairs": len(stairs), "separation_m": round(sep, 2),
            "diagonal_m": round(diag, 2), "required_half_m": round(half, 2),
            "required_third_m": round(third, 2),
            "meets_half": meets_half, "meets_third": meets_third,
            # `ok` is the verdict under the RESOLVED premise, and None while it is open — the caller
            # must not have to re-derive which threshold applied.
            "ok": meets_third if spr["sprinklered"] else (meets_half if spr["sprinklered"] is False else None),
        })

    # The worst storey is the one with the least slack against the threshold that GOVERNS, not a
    # fixed one. Measuring slack against the one-third exception regardless meant that on a building
    # with MIXED plate sizes, `compliant: False` could be reported beside a `worst` storey that
    # passes — because the storey driving the failure had more third-slack and less half-slack. *A
    # verdict and the evidence named beside it must be about the same storey, or the reader fixes the
    # wrong floor.* Unresolved resolves to the base rule here: it is the one a reviewer must satisfy
    # if the premise settles badly, so it is the honest thing to point at while the question is open.
    gov = "required_third_m" if spr["sprinklered"] is True else "required_half_m"
    worst = min(levels, key=lambda lv: lv["separation_m"] - lv[gov]) if levels else None
    all_third = all(lv["meets_third"] for lv in levels) if levels else None
    all_half = all(lv["meets_half"] for lv in levels) if levels else None
    depends = bool(levels) and spr["sprinklered"] is None and all_third is not all_half
    if not levels:
        compliant = None
    elif spr["sprinklered"] is True:
        compliant = all_third
    elif spr["sprinklered"] is False:
        compliant = all_half
    else:
        compliant = True if all_half else (None if all_third else False)

    # A PASS over the storeys that could be measured is not a pass for the building. This function
    # already refuses to score an unmeasurable storey — it puts it in `unevaluated` with a reason —
    # and then the verdict was computed over `levels` alone, so a five-storey building with one
    # single-exit storey and four compliant ones returned `compliant: True` and rendered green.
    # *Keeping the coverage and then not consulting it is the same defect as never measuring it*,
    # which is precisely the shape `test_verdict_coverage.py` exists to catch — and it did not,
    # because that gate reads a dict key whose value is `bool(A) and (all(...) | not B)` and this
    # verdict is built in an if/elif chain instead. A MEASURED failure is still a failure, so `False`
    # survives; a measured pass over a subset degrades to `None`, never to `True`.
    if unevaluated and compliant is not False:
        compliant = None

    flags: list[str] = []
    for lv in levels:
        if not lv["meets_third"]:
            flags.append(f"{lv['storey']}: exits {lv['separation_m']:.2f} m apart, below even the "
                         f"sprinklered {lv['required_third_m']:.2f} m (IBC 1007.1.1 Exception 2) — "
                         "separate the stairs.")
        elif not lv["meets_half"] and spr["sprinklered"] is not True:
            flags.append(f"{lv['storey']}: exits {lv['separation_m']:.2f} m apart — clears the "
                         f"sprinklered {lv['required_third_m']:.2f} m but not the base "
                         f"{lv['required_half_m']:.2f} m (IBC 1007.1.1). "
                         + ("Confirm the NFPA-13 system." if spr["sprinklered"] is None
                            else "Unsprinklered: separate the stairs."))
    for u in unevaluated:
        if u["reason"] == "one_exit":
            flags.append(f"{u['storey']}: {u['detail']}.")

    return {
        "code": "IBC 1007.1.1", "levels": levels, "unevaluated": unevaluated,
        "levels_evaluated": len(levels), "levels_unevaluated": len(unevaluated),
        "worst": worst, "compliant": compliant,
        "covers_all_storeys": not unevaluated,
        "sprinklered": spr["sprinklered"], "sprinkler_basis": spr["basis"],
        "suppression_elements": spr["suppression_elements"], "sprinkler_note": spr["note"],
        "depends_on_sprinklers": depends, "flags": flags,
        "note": "Measured between modelled IfcStair positions on each storey against that storey's "
                "slab extent. Exit-access travel distance is a separate check "
                "(/projects/{pid}/egress/routes).",
    }


def _occ_group(label: str) -> str:
    t = (label or "").lower()
    return next((g for key, g in _OCC_GROUP_MATCH if key in t), "")


def code_analysis(model, occupancy_group: str = "", construction_type: str = "",
                  sprinklered: bool | None = None, jurisdiction: str = "") -> dict[str, Any]:
    """Assemble the **IBC code-analysis summary** a permit set carries on its G-series code sheet —
    occupancy classification, construction type, gross area + stories, the **computed occupant load +
    egress** (reused from the egress analysis), and the governing code sections for allowable area/height
    and fire-resistance. `occupancy_group`/`construction_type` are project inputs (else inferred/defaulted);
    `jurisdiction` (US state code) resolves the adopted IBC **edition** so citations name it (CODE-1/3).
    A pre-check assist that cites sections; NOT a certified review — verify allowable area against the
    actual Table 506.2 with the AHJ."""
    # CODE-1/2/3: resolve the jurisdiction's adopted IBC edition first, so the occupant-load computation
    # uses that edition's load factors and the summary names it.
    from aec_data import codes  # type: ignore
    ctx = codes.resolve(jurisdiction)
    ibc_ed = ctx["primary"].get("IBC")

    # SPRINKLER-UNASKED: `sprinklered` was `bool = False`, so "the caller said no" and "the caller
    # said nothing" were the same value — and the only screen that renders it has never passed it, so
    # every call this route has ever served reported **"Sprinklered (NFPA-13): no"** and
    # `sprinkler_increase: "not applied"`, foregoing the §506/§504 increase on every project. `None`
    # is now "unstated" and the model answers it, carrying the basis.
    spr = sprinkler_basis(model, sprinklered)
    eg = egress_from_model(model, ibc_ed, sprinklered)
    by_occ = eg.get("by_occupancy") or []
    primary = by_occ[0]["occupancy"] if by_occ else ""
    group = (occupancy_group or _occ_group(primary)).upper()
    ctype = construction_type or "II-B (verify with AHJ)"
    stories = len(model.by_type("IfcBuildingStorey"))
    gross_ft2 = eg["building"]["area_ft2"]
    ibc_label = f"IBC {ibc_ed}" if ibc_ed else "IBC"

    return {
        "code_context": {"jurisdiction": ctx["jurisdiction"], "ibc_edition": ibc_ed,
                         "resolved": ctx["resolved"], "as_of": ctx["as_of"], "verify": ctx["verify"]},
        "occupancy": {"group": group or "—", "primary": primary or "—",
                      "mix": [o["occupancy"] for o in by_occ]},
        "construction_type": ctype,
        # `null` is a real value here: the model does not say and nobody has. A reader must be able to
        # tell that apart from a stated "no", because the two imply opposite thresholds downstream.
        "sprinklered": spr["sprinklered"], "sprinkler_basis": spr["basis"],
        "sprinkler_note": spr["note"], "suppression_elements": spr["suppression_elements"],
        "exit_separation": eg["exit_separation"],
        "building": {"gross_area_ft2": gross_ft2, "stories": stories,
                     "occupant_load": eg["building"]["occupant_load"]},
        "occupant_load_by_occupancy": by_occ,
        "egress": eg["egress"], "doors": eg["doors"],
        "allowable": {
            "note": "Compare gross area/height/stories against the allowable for this occupancy + "
                    "construction type. Base allowable area (Table 506.2) increases for frontage "
                    "(§506.3) and an NFPA-13 sprinkler system (§506.2/§504).",
            "sections": ["IBC Table 506.2 (allowable area)", "IBC §504 (height & stories)",
                         "IBC §506.3 (frontage increase)", "IBC Table 601/602 (element fire ratings)"],
            "sprinkler_increase": ("eligible" if spr["sprinklered"]
                                   else "not applied" if spr["sprinklered"] is False
                                   else "unresolved — the model does not record a suppression system"),
        },
        "citations": eg["citations"] + [f"{ibc_label} Ch. 3 (occupancy)",
                                        f"{ibc_label} Ch. 6 / Table 601 (construction type)",
                                        f"{ibc_label} Table 506.2 (allowable area)",
                                        f"{ibc_label} §504 (height/stories)"],
        "disclaimer": eg["disclaimer"] + (f" Code context: {ibc_label}"
                                          + (f" ({ctx['jurisdiction']} adoption, as-of {ctx['as_of']})"
                                             if ctx["resolved"] else " (national baseline — set a jurisdiction)")
                                          + f". {ctx['verify']}"),
    }


def _fire_rating(el, ue) -> str | None:
    """A fire-resistance rating from the standard psets (Pset_*Common.FireRating), if any."""
    for pset in (f"Pset_{el.is_a()[3:]}Common", "Pset_WallCommon", "Pset_SlabCommon"):
        p = ue.get_pset(el, pset) or {}
        fr = p.get("FireRating")
        if fr and str(fr).strip() not in ("", "0"):
            return str(fr)
    return None


def _has_assembly_ref(el) -> bool:
    """Whether a rated element carries a tested-assembly reference — a classification (UL/GA/etc.) or an
    attached document (the assembly listing / detail). The reviewer signal that a rating is substantiated."""
    for rel in (getattr(el, "HasAssociations", None) or []):
        if rel.is_a() in ("IfcRelAssociatesClassification", "IfcRelAssociatesDocument"):
            return True
    return False


def _wall_gross_area_m2(el, scale: float) -> float | None:
    """Gross side area (m²) of an authored wall — rectangle profile length × extrusion depth. None
    when the wall isn't a simple extruded rectangle (counted as unmeasured, never guessed)."""
    rep = getattr(el, "Representation", None)
    for r in (rep.Representations if rep else []):
        for item in r.Items or []:
            if item.is_a("IfcExtrudedAreaSolid") and item.SweptArea.is_a("IfcRectangleProfileDef"):
                return float(item.SweptArea.XDim) * scale * float(item.Depth) * scale
    return None


def _has_thermal(el, ue) -> bool:
    for props in (ue.get_psets(el, psets_only=True) or {}).values():
        for k in props:
            if k in ("ThermalTransmittance", "UValue", "RValue"):
                return True
    return False


def envelope_accessibility_checks(model) -> list[dict[str, Any]]:
    """D8 — the COMcheck/A117.1 layer of the pre-flight: window-wall ratio vs the IECC prescriptive
    cap, U-value coverage on the envelope (a COMcheck run needs them), and an accessible entrance
    (≥ 1 door at the 32 in clear width). Areas come from the authored rectangle-profile walls and the
    windows' overall dims — coarse and honest (unmeasured elements are counted, never guessed)."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.unit as uu

    scale = uu.calculate_unit_scale(model)
    checks: list[dict[str, Any]] = []

    # envelope = walls explicitly flagged IsExternal (never guessed — an unflagged interior wall must
    # not demand a U-value) + windows + roofs, which are inherently envelope
    walls = [w for w in model.by_type("IfcWall") if not w.is_a("IfcElementType")]
    ext = [w for w in walls
           if (ue.get_pset(w, "Pset_WallCommon") or {}).get("IsExternal") in (True, "TRUE", "True", 1)]
    wall_area = 0.0
    unmeasured = 0
    for w in ext:
        a = _wall_gross_area_m2(w, scale)
        if a is None:
            unmeasured += 1
        else:
            wall_area += a
    windows = [w for w in model.by_type("IfcWindow") if not w.is_a("IfcElementType")]
    win_area = sum(float(w.OverallWidth) * scale * float(w.OverallHeight) * scale
                   for w in windows
                   if isinstance(getattr(w, "OverallWidth", None), (int, float))
                   and isinstance(getattr(w, "OverallHeight", None), (int, float)))
    if wall_area > 0:
        wwr = win_area / wall_area
        status = "pass" if wwr <= 0.30 else "info"
        note = (f"WWR {wwr:.0%} — within the 30% prescriptive cap" if status == "pass"
                else f"WWR {wwr:.0%} exceeds the 30% prescriptive cap — use the COMcheck "
                     "trade-off/performance path (or daylighting credits) and document it")
        if unmeasured:
            note += f" ({unmeasured} wall(s) unmeasured — not simple extrusions)"
        checks.append({"check": "Window-wall ratio (prescriptive)", "citation": "IECC C402.4.1",
                       "status": status, "detail": note})
    else:
        checks.append({"check": "Window-wall ratio (prescriptive)", "citation": "IECC C402.4.1",
                       "status": "na",
                       "detail": "no measurable exterior walls — flag envelope walls "
                                 "(Pset_WallCommon.IsExternal) to compute the WWR"})

    envelope = ext + windows + [r for r in model.by_type("IfcRoof") if not r.is_a("IfcElementType")]
    if envelope:
        missing = [e for e in envelope if not _has_thermal(e, ue)]
        checks.append({
            "check": "Envelope U-values present (COMcheck-ready)", "citation": "IECC C303.1 / C402",
            "status": "pass" if not missing else "fail",
            "detail": (f"{len(envelope) - len(missing)} of {len(envelope)} envelope element(s) carry a "
                       "ThermalTransmittance/U-value — a COMcheck submission needs one on every "
                       "envelope assembly"),
            "guids": [e.GlobalId for e in missing[:20]]})
    else:
        checks.append({"check": "Envelope U-values present (COMcheck-ready)",
                       "citation": "IECC C303.1 / C402", "status": "na",
                       "detail": "no envelope elements authored yet"})

    doors = [d for d in model.by_type("IfcDoor") if not d.is_a("IfcElementType")]
    wide = [d for d in doors
            if isinstance(getattr(d, "OverallWidth", None), (int, float))
            and float(d.OverallWidth) * scale >= _MIN_EGRESS_DOOR_M]
    checks.append({
        "check": "Accessible entrance (≥ 1 door at 32 in clear)", "citation": "IBC 1105.1 / A117.1 404",
        "status": "na" if not doors else ("pass" if wide else "fail"),
        "detail": (f"{len(wide)} of {len(doors)} door(s) meet the 32 in clear width — at least one "
                   "accessible entrance is required") if doors else "no doors authored yet"})
    return checks


def approvability(model) -> dict[str, Any]:
    """D8 — a **plan-reviewer pre-flight checklist** over the model: is it permit-ready? Each check reports
    pass/fail with counts + the governing citation. Reuses the computed egress; scans rated assemblies for
    a substantiating reference. A pre-check assist that mirrors what a reviewer looks for first — NOT a
    certified review or a guarantee of approval."""
    import ifcopenshell.util.element as ue

    checks: list[dict[str, Any]] = []
    eg = egress_from_model(model)

    # 1. egress capacity (IBC 1005)
    adeq = eg["egress"]["adequate"]
    checks.append({"check": "Egress capacity", "citation": "IBC 1005.3",
                   "status": "na" if adeq is None else ("pass" if adeq else "fail"),
                   "detail": (f"{eg['egress']['provided_width_in']} in provided vs "
                              f"{eg['egress']['required_width_in']} in required for "
                              f"{eg['building']['occupant_load']} occupants")
                   if adeq is not None else "no occupiable spaces with area — add IfcSpaces"})

    # 2. egress door clear width (IBC 1010.1.1 / A117.1 404)
    below = eg["doors"]["below_min_32in"]
    checks.append({"check": "Egress door clear width (≥32 in)", "citation": "IBC 1010.1.1 / A117.1 404",
                   "status": "na" if eg["doors"]["checked"] == 0 else ("pass" if below == 0 else "fail"),
                   "detail": f"{below} of {eg['doors']['checked']} door(s) below the 32 in minimum"})

    # 3. two exits where required (IBC 1006.2)
    #
    # This detail said "exit count isn't modeled", and that was FALSE — the generator writes two
    # `IfcStair` per storey and has since the core shipped, so the count was in the file all along.
    # *A sentence saying the fact is absent is what stops the next reader looking for it*, which is
    # how IBC 1007.1.1 went unmeasured here for as long as it did. It now reports the count it has.
    needs2 = [s for s in eg["spaces"] if s.get("needs_2_exits")]
    rem = eg.get("exit_separation") or {}
    one_exit = [u for u in (rem.get("unevaluated") or []) if u.get("reason") == "one_exit"]
    stairs_seen = sum(lv["stairs"] for lv in (rem.get("levels") or [])) + sum(
        u.get("stairs", 0) for u in (rem.get("unevaluated") or []))
    # A single exit is NOT per se a violation, and calling it one made the product's own walk-up
    # generator fail its own code check: IBC 1006.3.3 and Table 1006.3.4(1) allow ONE exit from a
    # Group R-2 storey within limits on storey count, dwelling units per floor and travel distance,
    # which is exactly the small 3-storey / 2-units-per-floor building the start page produces. So
    # this row reports `info` — "confirm the single-exit allowance applies" — and keeps `fail` for
    # the case the model can actually demonstrate: a storey with one stair that also holds a space
    # over 49 occupants, where no single-exit exception reaches.
    # *A check that fails a correct building teaches the reviewer to ignore it, which costs more
    # than the check was worth.*
    over49_storeys = {s.get("storey_guid") for s in needs2 if s.get("storey_guid")}
    one_exit_over49 = [u for u in one_exit if u.get("storey_guid") in over49_storeys]
    checks.append({"check": "Two exits where occupant load > 49", "citation": "IBC 1006.2 / 1006.3.2",
                   "status": ("fail" if one_exit_over49 else
                              "info" if (one_exit or needs2) else "pass"),
                   "detail": (f"{len(one_exit_over49)} storey(s) model ONE egress stair AND hold a "
                              "space over 49 occupants — no single-exit allowance reaches that"
                              if one_exit_over49 else
                              f"{len(one_exit)} storey(s) model only ONE egress stair; confirm the "
                              "single-exit allowance applies (IBC 1006.3.3 / Table 1006.3.4(1): "
                              "storey count, units per floor and travel distance)"
                              if one_exit else
                              f"{len(needs2)} space(s) exceed 49 occupants; {stairs_seen} egress stair(s) "
                              f"modelled across {rem.get('levels_evaluated', 0) + rem.get('levels_unevaluated', 0)} "
                              "storey(s) — verify each space reaches two of them"
                              if needs2 else
                              # The stair count belongs here too. A plan reviewer asking "how many
                              # exits are modelled" should not have to create a 50-occupant space to
                              # find out, and the previous text — "no space exceeds 49 occupants" —
                              # answers a different question than the one the row is named for.
                              f"no space exceeds 49 occupants; {stairs_seen} egress stair(s) modelled")})

    # 3b. EXIT-REMOTE — remoteness of those exits (IBC 1007.1.1), measured, with the premise named.
    # `na` when nothing could be measured and `info` when the verdict hangs on the sprinkler premise:
    # neither is a pass, because a pre-flight that scores an unresolved life-safety rule as passing is
    # the one failure mode a plan reviewer cannot recover from.
    if rem.get("compliant") is True:
        st, detail = "pass", (f"worst storey {rem['worst']['separation_m']} m apart vs "
                              f"{rem['worst']['required_half_m']} m required")
    elif rem.get("compliant") is False:
        st, detail = "fail", "; ".join(rem.get("flags") or []) or "exits too close"
    elif rem.get("depends_on_sprinklers"):
        st, detail = "info", (f"worst storey {rem['worst']['separation_m']} m apart — meets the "
                              f"sprinklered {rem['worst']['required_third_m']} m, not the base "
                              f"{rem['worst']['required_half_m']} m. {rem['sprinkler_note']}")
    else:
        st, detail = "na", (f"{rem.get('levels_unevaluated', 0)} storey(s) could not be measured"
                            if rem.get("unevaluated") else "no modelled stairs to measure")
    checks.append({"check": "Remoteness of exits (≥½ diagonal, ⅓ if sprinklered)",
                   "citation": "IBC 1007.1.1", "status": st, "detail": detail})

    # 4. occupancy classification present (spaces carry an occupancy → the code analysis is valid)
    spaces = model.by_type("IfcSpace")
    # a real occupancy classification lives in Pset_SpaceOccupancyRequirements.OccupancyType — NOT the
    # space's free-text LongName (which our own add_spaces always sets to "Room NN"), so LongName would
    # green-light every auto-authored space.
    classified = [s for s in spaces
                  if str((ue.get_pset(s, "Pset_SpaceOccupancyRequirements") or {}).get("OccupancyType") or "").strip()]
    checks.append({"check": "Occupancy classification on spaces", "citation": "IBC Ch. 3",
                   "status": "na" if not spaces else ("pass" if len(classified) == len(spaces) else "fail"),
                   "detail": f"{len(classified)} of {len(spaces)} space(s) carry an occupancy type "
                             "(Pset_SpaceOccupancyRequirements.OccupancyType)"})

    # 5. fire-rated assemblies substantiated (a rated wall/slab carries a UL/GA/detail reference)
    rated, undocumented = [], []
    for el in (*model.by_type("IfcWall"), *model.by_type("IfcSlab")):
        if el.is_a("IfcElementType"):
            continue
        if _fire_rating(el, ue):
            rated.append(el)
            if not _has_assembly_ref(el):
                undocumented.append(el.GlobalId)
    checks.append({"check": "Fire-rated assemblies substantiated (UL/GA or detail)", "citation": "IBC Table 721 / 703.2",
                   "status": "na" if not rated else ("pass" if not undocumented else "fail"),
                   "detail": (f"{len(rated) - len(undocumented)} of {len(rated)} rated assembly(ies) carry a "
                              "tested-assembly reference (classification or attached detail)")
                   if rated else "no fire-rated walls/slabs found (set FireRating to track)",
                   "guids": undocumented[:20]})

    # 6–8. D8: the COMcheck/A117.1 layer — WWR, envelope U-value coverage, accessible entrance
    checks.extend(envelope_accessibility_checks(model))

    passed = sum(1 for c in checks if c["status"] == "pass")
    failed = sum(1 for c in checks if c["status"] == "fail")
    gating = sum(1 for c in checks if c["status"] in ("pass", "fail"))
    return {
        "checks": checks,
        "summary": {"passed": passed, "failed": failed, "gating": gating,
                    "ready": failed == 0, "score_pct": round(100 * passed / gating) if gating else None},
        "disclaimer": "Plan-reviewer pre-flight computed from the IFC — mirrors first-pass review checks but "
                      "is NOT a certified review or a guarantee of permit approval. Confirm with the AHJ.",
    }


def egress_from_model(model, edition: int | None = None,
                      sprinklered: bool | None = None) -> dict[str, Any]:
    """Extract IfcSpace + IfcDoor (with their psets/qtos) straight from the source IFC and run the
    egress analysis. Spaces are read from the model — the property index holds only *physical*
    elements, so IfcSpace (a spatial element) isn't in it. `edition` selects edition-scoped load factors."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.unit as uu

    scale = uu.calculate_unit_scale(model)                # OverallWidth is in file units → metres
    idx: dict[str, dict] = {}
    for cls in ("IfcSpace", "IfcDoor"):
        for el in model.by_type(cls):
            ow = getattr(el, "OverallWidth", None) if cls == "IfcDoor" else None
            # The containing storey, by GlobalId. Needed so a per-space finding can be tied to the
            # storey whose stairs were counted -- `approvability` has to ask whether a ONE-STAIR
            # storey is the same storey that holds an over-49 space, and without this key that
            # question has no answer, so the guard that asks it could never fire. *A guard whose
            # precondition is absent is not conservative, it is inert.* GUID, never Name: two
            # storeys may share a name, which `_storey_stairs` already refuses to merge on.
            sc = ue.get_container(el)
            while sc is not None and not sc.is_a("IfcBuildingStorey"):
                sc = ue.get_container(sc) if hasattr(sc, "GlobalId") else None
            idx[el.GlobalId] = {
                "ifc_class": cls,
                "name": getattr(el, "Name", None),
                "storey_guid": sc.GlobalId if sc is not None else None,
                "long_name": getattr(el, "LongName", None),
                "overall_width": float(ow) * scale if isinstance(ow, (int, float)) else None,
                "psets": ue.get_psets(el, psets_only=True),
                "qtos": ue.get_psets(el, qtos_only=True),
            }
    # several buildings may differ, and nothing here ties a space to its own, so they count only when they agree
    stated = {str((ue.get_pset(b, "Pset_BuildingCommon") or {}).get("OccupancyType") or "").strip().lower() for b in model.by_type("IfcBuilding")}
    out = egress_analysis(idx, edition, stated.pop() if len(stated) == 1 else "")
    # EXIT-REMOTE: the separation is measured from IfcStair, which is a PHYSICAL element and so is
    # absent from the space/door index above — hence the model, not `idx`.
    out["exit_separation"] = exit_remoteness(model, sprinklered)
    out["citations"] = out["citations"] + ["IBC 1007.1.1 (remoteness of exits)"]
    return out

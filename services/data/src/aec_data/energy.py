"""Energy & MEP analysis (open, IFC-native).

A simplified building-envelope energy model (steady-state UA + degree-day method, the
CIBSE/ASHRAE rule-of-thumb) computed from the *actual* IFC geometry — exterior wall, window,
door, roof and ground-floor areas, plus an infiltration term — giving design heating/cooling
loads, annual energy, and EUI. Also a lightweight MEP systems inventory.

This is an engineering estimate (not a full dynamic simulation like EnergyPlus), but it runs
fully offline on the model with no proprietary tools."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import ifcopenshell
import ifcopenshell.geom as geom
import numpy as np

from .geomconf import bounded_iterator
from .ifc_loader import is_datum, open_model

# default constructions (SI, W/m²K) + climate — all overridable
DEFAULTS = {
    "u_wall": 0.30, "u_window": 1.80, "u_door": 2.00, "u_roof": 0.20, "u_floor": 0.25,
    "ach": 0.5,          # air changes / hour (infiltration)
    "delta_t": 25.0,     # design indoor-outdoor temp difference (K)
    "hdd": 2500.0,       # heating degree-days (K·day)
    "cdd": 500.0,        # cooling degree-days (K·day)
    "ceiling_height": 3.0,
}
_AIR = 0.33  # volumetric heat capacity of air, W·h/(m³·K)


@dataclass
class _Areas:
    wall: float = 0.0
    window: float = 0.0
    door: float = 0.0
    roof: float = 0.0
    floor: float = 0.0
    footprint: float = 0.0  # ground-floor footprint (largest horizontal slab)
    counts: dict = field(default_factory=dict)
    # GROUND-DATUM. Whether any geometry was READ at all. `envelope_areas` returns an all-zero
    # `_Areas()` when the iterator will not initialise, and an all-zero envelope is byte-identical
    # to a building that genuinely has no walls -- so every number downstream, the EUI included,
    # was computed from zeros with nothing saying the measurement never happened.
    measured: bool = False
    #: Drawing datums left out of the envelope (see `ifc_loader.is_datum`).
    datums: int = 0


def _bbox_dims(verts: np.ndarray) -> tuple[float, float, float]:
    mn, mx = verts.min(axis=0), verts.max(axis=0)
    d = mx - mn
    return float(d[0]), float(d[1]), float(d[2])


def envelope_areas(model: ifcopenshell.file) -> _Areas:
    """Sum envelope areas from real geometry. Planar elements use their largest face;
    horizontal elements (roof/slab) use the footprint."""
    a = _Areas()
    counts: dict[str, int] = {}
    settings = geom.settings()
    it = bounded_iterator(geom, settings, model)
    if not it.initialize():
        # Still `measured = False`, which is the whole point: the caller can now tell this apart
        # from a measured building whose envelope happens to be nothing.
        return a
    a.measured = True
    while True:
        shape = it.get()
        el = model.by_guid(shape.guid)
        cls = el.is_a() if el else shape.type
        verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
        # below the ground or above the roof: none of these encloses a heated room
        outside = el is not None and (getattr(el, "ObjectType", None) in ("FOUNDATIONWALL", "MAT", "ROOFDECK", "BULKHEAD")
                                      or getattr(el, "PredefinedType", None) == "PARAPET")
        # GROUND-DATUM: a drawing datum is not "outside the heated envelope", it is not part of the
        # building at all, so it is counted separately rather than folded into `outside`. On a blank
        # project the 30x30 m datum was the only geometry present, and the arithmetic below charged
        # the SAME plane as both roof and ground floor: `roof = max(roof - footprint, footprint)` is
        # 900 when there is one slab, so a 10x8 m building on two storeys reported 1,800 m2
        # conditioned instead of 160 -- and the same building with and without its walls differed by
        # 2.4%, because the datum dwarfed the envelope either way.
        #
        # `physical_elements` already excludes datums, and that is not enough here: this function
        # walks the GEOMETRY ITERATOR, not that list. *Two readers of the same model reach it by
        # different doors, and a filter on one door is not a filter on the other.*
        if is_datum(el):
            a.datums += 1
            if not it.next():
                break
            continue
        if verts.size and not outside:
            dx, dy, dz = _bbox_dims(verts)
            dims = sorted([dx, dy, dz], reverse=True)
            face = dims[0] * dims[1]        # largest face (vertical for walls/windows)
            foot = dx * dy                  # horizontal footprint
            counts[cls] = counts.get(cls, 0) + 1
            if cls in ("IfcWall", "IfcWallStandardCase"):
                a.wall += face
            elif cls == "IfcWindow":
                a.window += face
            elif cls == "IfcDoor":
                a.door += face
            elif cls in ("IfcRoof", "IfcSlab") and dz < min(dx, dy):  # flat-ish → roof/floor
                a.roof += foot  # provisionally roof; ground floor handled below
                a.footprint = max(a.footprint, foot)
        if not it.next():
            break
    a.counts = counts
    # split the largest horizontal area off as ground floor (heat loss to ground)
    if a.footprint:
        a.floor = a.footprint
        a.roof = max(a.roof - a.footprint, a.footprint)  # remaining horizontal ≈ roof
    return a


def _basis_note(a: _Areas, cond_floor_area: float) -> str:
    """Why the figures can or cannot be read, in the order a reader needs it."""
    if not a.measured:
        return ("No geometry could be read from this model, so every area and load above is a zero "
                "standing in for a measurement that did not happen -- not a building with no envelope.")
    if cond_floor_area <= 0:
        bits = ["No floor or roof was found, so there is no conditioned floor area and the EUI "
                "cannot be computed. The figure shown is zero because the arithmetic has no "
                "denominator, NOT because the building performs well."]
        if a.wall > 0:
            bits.append(f"There are walls ({a.wall:,.0f} m2 gross) but nothing horizontal to enclose "
                        "-- draw the floor slab or the roof.")
        if a.datums:
            bits.append(f"{a.datums} drawing datum(s) were left out on purpose; a datum is not a floor.")
        return " ".join(bits)
    note = [f"Conditioned floor area is the {a.footprint:,.0f} m2 footprint, carried across every storey."]
    if a.datums:
        note.append(f"{a.datums} drawing datum(s) excluded.")
    if a.wall <= 0:
        note.append("No walls were found, so the fabric heat loss is windows, roof and floor only.")
    return " ".join(note)


def analyze(model: ifcopenshell.file, params: dict | None = None) -> dict[str, Any]:
    p = {**DEFAULTS, **(params or {})}
    a = envelope_areas(model)

    storeys = max(len(model.by_type("IfcBuildingStorey")), 1)
    cond_floor_area = a.footprint * storeys if a.footprint else a.floor
    volume = cond_floor_area * p["ceiling_height"]

    net_wall = max(a.wall - a.window - a.door, 0.0)
    ua = {
        "wall": round(net_wall * p["u_wall"], 1),
        "window": round(a.window * p["u_window"], 1),
        "door": round(a.door * p["u_door"], 1),
        "roof": round(a.roof * p["u_roof"], 1),
        "floor": round(a.floor * p["u_floor"], 1),
        "infiltration": round(_AIR * p["ach"] * volume, 1),
    }
    ua_total = round(sum(ua.values()), 1)

    design_heat_w = round(ua_total * p["delta_t"], 0)
    design_cool_w = round(ua_total * (p["delta_t"] * 0.6), 0)  # cooling ΔT smaller
    annual_heat = round(ua_total * p["hdd"] * 24 / 1000, 0)    # kWh
    annual_cool = round(ua_total * p["cdd"] * 24 / 1000, 0)
    total_annual = annual_heat + annual_cool
    eui = round(total_annual / cond_floor_area, 1) if cond_floor_area else 0.0

    return {
        "inputs": p,
        "areas_m2": {"exterior_wall_net": round(net_wall, 1), "window": round(a.window, 1),
                     "door": round(a.door, 1), "roof": round(a.roof, 1),
                     "ground_floor": round(a.floor, 1),
                     "conditioned_floor_area": round(cond_floor_area, 1),
                     "window_wall_ratio": round(a.window / a.wall, 2) if a.wall else 0.0},
        "ua_w_per_k": {**ua, "total": ua_total},
        "loads": {"design_heating_w": design_heat_w, "design_cooling_w": design_cool_w,
                  "design_heating_kw": round(design_heat_w / 1000, 1),
                  "design_cooling_kw": round(design_cool_w / 1000, 1)},
        "annual_kwh": {"heating": annual_heat, "cooling": annual_cool, "total": total_annual},
        "eui_kwh_m2_yr": eui,
        "element_counts": a.counts,
        # GROUND-DATUM. Everything above is arithmetic over whatever geometry was found, and until
        # this block nothing said what that was. Three ways the numbers can be unreadable and all
        # three printed as confident figures:
        #
        #   * the geometry iterator would not initialise  -> every area 0, `eui` 0.0
        #   * no floor or roof was found                  -> `conditioned_floor_area` 0, `eui` 0.0
        #   * the only horizontal plane was a DRAWING DATUM -> the 30x30 m plane counted as BOTH
        #     roof and ground floor, so a 10x8 m building on two storeys reported 1,800 m2
        #     conditioned instead of 160
        #
        # The third was the loud one and the first two are the ones that survive fixing it: an
        # `eui` of **0.0 reads as a perfect building**, not as "not computed". The datum was
        # MASKING the second -- a model with walls and no slab used to borrow the datum's footprint
        # and look plausible. *Removing a wrong input does not give you a right answer, it gives
        # you an honest absence, and the absence needs saying out loud.*
        "basis": {
            # False => no geometry was read AT ALL; every figure above is zeros.
            "geometry_read": a.measured,
            # How `conditioned_floor_area` was arrived at.
            "floor_area_from": ("footprint x storeys" if a.footprint else
                                "ground-floor slab" if a.floor else "nothing measurable"),
            "storeys": storeys,
            "datums_excluded": a.datums,
            "has_walls": a.wall > 0, "has_windows": a.window > 0,
            # The one a screen must consult before printing the headline number.
            "eui_meaningful": bool(a.measured and cond_floor_area > 0),
            "note": _basis_note(a, cond_floor_area),
        },
    }


def mep_inventory(model: ifcopenshell.file) -> dict[str, Any]:
    """Lightweight MEP systems inventory: distribution elements/terminals/segments by class
    and by system, plus total run length of any linear segments."""
    # leaf classes for the breakdown; the total is deduplicated by element id since these
    # overlap (e.g. IfcFlowTerminal IS-A IfcDistributionElement)
    classes = ["IfcFlowTerminal", "IfcFlowSegment", "IfcDuctSegment", "IfcPipeSegment",
               "IfcFlowController", "IfcFlowFitting", "IfcEnergyConversionDevice",
               "IfcSpaceHeater", "IfcAirTerminal"]
    by_class = {}
    for cls in classes:
        try:
            n = len(model.by_type(cls))
        except RuntimeError:
            n = 0
        if n:
            by_class[cls] = n
    ids = set()
    for cls in ("IfcDistributionElement",) + tuple(classes):
        try:
            ids.update(e.id() for e in model.by_type(cls))
        except RuntimeError:
            pass
    systems = {}
    for sys_cls in ("IfcDistributionSystem", "IfcSystem"):
        try:
            for s in model.by_type(sys_cls):
                systems[s.Name or s.GlobalId] = getattr(s, "PredefinedType", None)
        except RuntimeError:
            pass
    return {"by_class": by_class, "systems": systems, "total_distribution_elements": len(ids)}


def analyze_file(ifc_path: str, params: dict | None = None) -> dict[str, Any]:
    return analyze(open_model(ifc_path), params)

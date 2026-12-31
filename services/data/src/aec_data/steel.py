"""Structural steel sections (P4) — parametric AISC W-shapes as native IFC ``IfcIShapeProfileDef``.

openBIM authors standard steel by feeding published section *dimensions* into IFC's parametric profile
entity — no imported geometry. The dimensions below are **facts** re-keyed from the AISC Shapes Database
(imperial, inches); we do not redistribute AISC's file. A column/beam then extrudes this profile along
its axis (see ``edit.add_steel_column`` / ``add_steel_beam``). Attribution: docs/ATTRIBUTIONS.md.
"""
from __future__ import annotations

from typing import Any

_IN = 0.0254   # inch -> metre

# W-shape dimensions in INCHES: d = overall depth, bf = flange width, tf = flange thickness,
# tw = web thickness (AISC Shapes Database v16 nominal values). Common gravity/lateral members.
W_SHAPES: dict[str, dict[str, float]] = {
    "W8x31":    {"d": 8.00, "bf": 8.000, "tf": 0.435, "tw": 0.285},
    "W10x33":   {"d": 9.73, "bf": 7.960, "tf": 0.435, "tw": 0.290},
    "W10x39":   {"d": 9.92, "bf": 7.990, "tf": 0.530, "tw": 0.315},
    "W10x49":   {"d": 10.00, "bf": 10.000, "tf": 0.560, "tw": 0.340},
    "W10x60":   {"d": 10.20, "bf": 10.100, "tf": 0.680, "tw": 0.420},
    "W10x77":   {"d": 10.60, "bf": 10.200, "tf": 0.870, "tw": 0.530},
    "W12x14":   {"d": 11.90, "bf": 3.970, "tf": 0.225, "tw": 0.200},
    "W12x16":   {"d": 12.00, "bf": 3.990, "tf": 0.265, "tw": 0.220},
    "W12x19":   {"d": 12.20, "bf": 4.010, "tf": 0.350, "tw": 0.235},
    "W12x26":   {"d": 12.22, "bf": 6.490, "tf": 0.380, "tw": 0.230},
    "W12x65":   {"d": 12.10, "bf": 12.000, "tf": 0.605, "tw": 0.390},
    "W12x79":   {"d": 12.40, "bf": 12.100, "tf": 0.735, "tw": 0.470},
    "W12x96":   {"d": 12.70, "bf": 12.200, "tf": 0.900, "tw": 0.550},
    "W12x120":  {"d": 13.10, "bf": 12.300, "tf": 1.105, "tw": 0.710},
    "W14x22":   {"d": 13.70, "bf": 5.000, "tf": 0.335, "tw": 0.230},
    "W14x26":   {"d": 13.90, "bf": 5.030, "tf": 0.420, "tw": 0.255},
    "W14x30":   {"d": 13.84, "bf": 6.730, "tf": 0.385, "tw": 0.270},
    "W14x90":   {"d": 14.00, "bf": 14.500, "tf": 0.710, "tw": 0.440},
    "W14x109":  {"d": 14.30, "bf": 14.600, "tf": 0.860, "tw": 0.525},
    "W14x132":  {"d": 14.70, "bf": 14.700, "tf": 1.030, "tw": 0.645},
    "W14x159":  {"d": 15.00, "bf": 15.600, "tf": 1.190, "tw": 0.745},
    "W14x193":  {"d": 15.50, "bf": 15.700, "tf": 1.440, "tw": 0.890},
    "W14x233":  {"d": 16.00, "bf": 15.900, "tf": 1.720, "tw": 1.070},
    "W14x283":  {"d": 16.70, "bf": 16.100, "tf": 2.070, "tw": 1.290},
    "W14x342":  {"d": 17.50, "bf": 16.400, "tf": 2.470, "tw": 1.540},
    "W16x26":   {"d": 15.70, "bf": 5.500, "tf": 0.345, "tw": 0.250},
    "W16x31":   {"d": 15.90, "bf": 5.530, "tf": 0.440, "tw": 0.275},
    "W16x36":   {"d": 15.90, "bf": 6.990, "tf": 0.430, "tw": 0.295},
    "W16x40":   {"d": 16.01, "bf": 6.995, "tf": 0.505, "tw": 0.305},
    "W18x35":   {"d": 17.70, "bf": 6.000, "tf": 0.425, "tw": 0.300},
    "W18x40":   {"d": 17.90, "bf": 6.020, "tf": 0.525, "tw": 0.315},
    "W18x46":   {"d": 18.10, "bf": 6.060, "tf": 0.605, "tw": 0.360},
    "W18x50":   {"d": 17.99, "bf": 7.495, "tf": 0.570, "tw": 0.355},
    "W21x44":   {"d": 20.70, "bf": 6.500, "tf": 0.450, "tw": 0.350},
    "W21x50":   {"d": 20.80, "bf": 6.530, "tf": 0.535, "tw": 0.380},
    "W21x62":   {"d": 20.99, "bf": 8.240, "tf": 0.615, "tw": 0.400},
    "W24x55":   {"d": 23.60, "bf": 7.010, "tf": 0.505, "tw": 0.395},
    "W24x62":   {"d": 23.70, "bf": 7.040, "tf": 0.590, "tw": 0.430},
    "W24x76":   {"d": 23.92, "bf": 8.990, "tf": 0.680, "tw": 0.440},
    "W24x84":   {"d": 24.10, "bf": 9.020, "tf": 0.770, "tw": 0.470},
}

# Standard US reinforcing bar sizes: designation -> nominal diameter (metres).
REBAR_SIZES: dict[str, float] = {
    "#3": 0.375 * _IN, "#4": 0.500 * _IN, "#5": 0.625 * _IN, "#6": 0.750 * _IN,
    "#7": 0.875 * _IN, "#8": 1.000 * _IN, "#9": 1.128 * _IN, "#10": 1.270 * _IN, "#11": 1.410 * _IN,
}


def section_name(name: str) -> str:
    """The catalog's spelling of a section. One it has no dimensions for is refused: drawing another
    shape under the asked-for name would put the wrong steel in the model and its takeoff."""
    key = str(name).strip().lower()
    for known in W_SHAPES:
        if known.lower() == key:
            return known
    raise ValueError(f"no dimensions for steel section {name!r}; available: {', '.join(W_SHAPES)}")


def section_dims_m(name: str) -> dict[str, float]:
    """W-shape dimensions in METRES (ValueError for a section the catalog does not hold)."""
    return {k: v * _IN for k, v in W_SHAPES[section_name(name)].items()}


def i_profile(model, name: str):
    """A native IfcIShapeProfileDef for a W-shape (with a Position — web-ifc needs it). Dims are given
    in METRES but the profile must carry file units (metres ÷ unit_scale), else the section is 1000×
    too small on a millimetre model."""
    import ifcopenshell.util.unit as uu
    s = uu.calculate_unit_scale(model)
    d = section_dims_m(name)
    pos = model.create_entity("IfcAxis2Placement2D",
                              Location=model.create_entity("IfcCartesianPoint", (0.0, 0.0)),
                              RefDirection=model.create_entity("IfcDirection", (1.0, 0.0)))
    return model.create_entity(
        "IfcIShapeProfileDef", ProfileType="AREA", ProfileName=name, Position=pos,
        OverallWidth=d["bf"] / s, OverallDepth=d["d"] / s, WebThickness=d["tw"] / s,
        FlangeThickness=d["tf"] / s)


def rebar_diameter(size: str) -> float:
    """Nominal bar diameter (metres) for a size designation like '#5'; default #5."""
    return REBAR_SIZES.get(size, REBAR_SIZES["#5"])


def catalog() -> dict[str, Any]:
    """Picker data: the W-shapes (name + nominal depth) + rebar sizes (designation + diameter mm)."""
    return {
        "w_shapes": [{"section": k, "depth_in": v["d"], "flange_in": v["bf"]} for k, v in W_SHAPES.items()],
        "rebar_sizes": [{"size": k, "diameter_mm": round(v * 1000, 1)} for k, v in REBAR_SIZES.items()],
    }

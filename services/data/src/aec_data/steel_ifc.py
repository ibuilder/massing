"""Write a `steel_frame.design` into an IFC model: one element for each piece that is lifted, with its section, piece mark, how
many holes its web needs (counted, not cut out of the solid) and, when the erection is planned, its place in the order."""
from __future__ import annotations

import math
from typing import Any

from .steel import i_profile

COLOR = (0.45, 0.20, 0.16)                                 # shop primer


def write(model: Any, body: Any, storeys: list, frame: dict[str, Any], erection: dict[str, Any] | None = None) -> None:
    import ifcopenshell.guid
    new, make = ifcopenshell.guid.new, model.create_entity
    ways = {k: make("IfcDirection", v) for k, v in {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}.items()}
    origin = make("IfcAxis2Placement3D", Location=make("IfcCartesianPoint", (0.0, 0.0, 0.0)))
    colour = make("IfcColourRgb", Red=COLOR[0], Green=COLOR[1], Blue=COLOR[2])
    style = make("IfcSurfaceStyle", Name="Steel, shop primed", Side="BOTH", Styles=[make("IfcSurfaceStyleShading", SurfaceColour=colour, Transparency=0.0)])
    profiles: dict[str, Any] = {}
    inside: dict[int, list] = {}
    made: list[Any] = []
    lifts = {n["mark"]: n for n in (erection or {}).get("lifts", ())}
    for q in frame["pieces"]:
        a, b = (q["a"], q["b"]) if sum(q["a"]) <= sum(q["b"]) else (q["b"], q["a"])
        axis = max(range(3), key=lambda k: abs(a[k] - b[k]))
        if q["section"] not in profiles:
            profiles[q["section"]] = i_profile(model, q["section"])
        item = make("IfcExtrudedAreaSolid", SweptArea=profiles[q["section"]], Position=origin, ExtrudedDirection=ways["z"], Depth=math.dist(a, b))
        make("IfcStyledItem", Item=item, Styles=[style])
        rep = make("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[item])
        spot = make("IfcAxis2Placement3D", Location=make("IfcCartesianPoint", tuple(float(v) for v in a)), Axis=ways["xyz"[axis]], RefDirection=ways["yxx"[axis]])
        column = q["kind"] == "column"
        el = make("IfcColumn" if column else "IfcBeam", GlobalId=new(), Name=f"{q['section']} {q['kind']}", Tag=q["mark"], ObjectPlacement=make("IfcLocalPlacement", RelativePlacement=spot),
                  Representation=make("IfcProductDefinitionShape", Representations=[rep]), PredefinedType="COLUMN" if column else "BEAM")
        made.append(el)
        inside.setdefault(min(q["level"], len(storeys) - 1), []).append(el)
        facts = [("PieceMark", "IfcLabel", q["mark"]), ("Section", "IfcLabel", q["section"]), ("Weight_kg", "IfcReal", q["kg"]), ("FieldBolts", "IfcInteger", q["bolts"])]
        if q.get("holes"):
            facts += [("WebHoles", "IfcInteger", len(q["holes"])), ("WebHolesForEngineer", "IfcInteger", sum(bool(h["why"]) for h in q["holes"]))]
        if n := lifts.get(q["mark"]):
            facts += [("LiftNumber", "IfcInteger", n["n"]), ("Step", "IfcInteger", n["step"]), ("Zone", "IfcInteger", n["zone"]), ("WorkingDay", "IfcInteger", n["day"]),
                      ("Truck", "IfcInteger", n["truck"]), ("CraneRadius_m", "IfcReal", n["radius_m"])]
        pset = make("IfcPropertySet", GlobalId=new(), Name="Pset_Massing_Erection", HasProperties=[
            make("IfcPropertySingleValue", Name=k, NominalValue=make(t, float(v) if t == "IfcReal" else v)) for k, t, v in facts])
        make("IfcRelDefinesByProperties", GlobalId=new(), RelatedObjects=[el], RelatingPropertyDefinition=pset)
    for level, els in inside.items():
        make("IfcRelContainedInSpatialStructure", GlobalId=new(), RelatedElements=els, RelatingStructure=storeys[level])
    make("IfcRelAssociatesMaterial", GlobalId=new(), RelatedObjects=made, RelatingMaterial=make("IfcMaterial", Name="Structural steel, ASTM A992", Category="steel"))

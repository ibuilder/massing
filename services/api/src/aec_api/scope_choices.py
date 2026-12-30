"""FACADE-SCOPE: the wording that depends on two choices a model cannot settle, the exterior wall system
and who builds the stairs. Data only; `trade_scopes` decides when each line applies.

ScopeMaker's catalog has no curtain wall, wall panel or window section, and its clauses name curtain wall
and stairs whatever the building has, so choosing masonry would still leave a curtain wall in the glazing
scope. The lines here replace those. They carry `choice_only`, which keeps them out of a default exhibit:
there, two versions of one clause would contradict each other."""
from __future__ import annotations

from typing import Any

#: choice -> the division whose package carries it
WALLS = {"masonry": "04", "panel": "07", "curtain_wall": "08"}
STAIRS = {"metals": "05", "concrete": "03"}
CARRIER = {"wall_system": WALLS, "stairs_by": STAIRS}

SECTIONS: list[dict[str, Any]] = [
    {"code": "074200", "division": "07", "default": False, "universal": False, "related": [], "title": "Wall Panels"},
    {"code": "084413", "division": "08", "default": False, "universal": False, "related": [],
     "title": "Glazed Aluminum Curtain Walls"},
    {"code": "085113", "division": "08", "default": False, "universal": False, "related": [], "title": "Aluminum Windows"},
]


def _clause(cid: str, category: str, title: str, body: str) -> dict[str, Any]:
    return {"id": cid, "division": cid[1:3], "category": category, "title": title, "default": False,
            "choice_only": True, "body": body}


CLAUSES: list[dict[str, Any]] = [
    _clause("d03.incl.concrete_stairs", "Scope", "Concrete Stairs",
            "Concrete stairs and landings, complete, including formwork, reinforcing, finishing, nosings, and setting "
            "of embeds and sleeves for railings."),
    _clause("d03.incl.pan_fill", "Scope", "Stair Pan Fill",
            "Concrete fill of metal stair pans and landings, including reinforcing and finishing, after the stairs are "
            "erected."),
    _clause("d05.incl.misc_metals_no_stairs", "Scope", "Misc Metals",
            "Miscellaneous and ornamental metals including handrails, guardrails, ladders, bollards, lintels, shelf "
            "angles, embeds, bumper posts and support framing not furnished under another Section."),
    _clause("d05.excl.concrete_stairs", "Exclusions", "Concrete Stairs",
            "Concrete stairs and landings, which are by the Concrete Subcontractor. Railings on them are included."),
    _clause("d07.incl.wall_panels", "Scope", "Wall Panels",
            "Complete exterior wall panel system, including panels, subframing, attachments, joints, trim, closures and "
            "flashing at openings, with delegated design for wind, thermal movement and deflection sealed by a "
            "professional engineer licensed in the Project jurisdiction."),
    _clause("d08.incl.windows", "Scope", "Windows and Storefront",
            "Complete exterior windows and aluminum entrance and storefront systems, including glass, glazing, gaskets, "
            "perimeter sealants, anchors, flashing, sill pans and all associated trim."),
    _clause("d08.incl.windows_design", "Scope", "Delegated Design",
            "Delegated design of window and storefront systems for the specified wind, seismic, thermal movement and "
            "deflection criteria, sealed by a professional engineer licensed in the Project jurisdiction."),
]


def toggles(wall: str | None, stairs: str | None) -> dict[str, bool]:
    """clause id -> included, for the choices made. An open choice leaves the library's own wording."""
    out = {"d03.incl.concrete_stairs": stairs == "concrete", "d03.incl.pan_fill": stairs == "metals",
           "d05.excl.concrete_stairs": stairs == "concrete", "d05.incl.misc_metals_no_stairs": stairs == "concrete",
           "d07.incl.wall_panels": wall == "panel", "d04.incl.flashing_install": True, "d04.excl.air_barrier": True}
    if stairs == "concrete":
        out["d05.incl.misc_metals"] = False
    windows = wall in ("masonry", "panel")
    out |= {"d08.incl.windows": windows, "d08.incl.windows_design": windows}
    if windows:
        out |= {"d08.incl.glazing": False, "d08.incl.delegated_design": False}
    return out

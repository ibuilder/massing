"""Generative massing — turn a municipal zoning envelope (lot, FAR, setbacks, height limit) into
a buildable program + a real IFC model (stacked floor-plate spaces). The IFC-native answer to
TestFit/Forma feasibility: the output is openBIM, so it flows straight into drawings, QTO, the
estimate, and the model→proforma link.

`compute_massing()` is pure (zoning math, unit-testable). `generate_ifc()` writes a minimal valid
IFC4 with a site/building + one IfcBuildingStorey and floor-plate IfcSpace per level (areas in the
Qto so the spaces/estimate/proforma engines read them). The generator is an orchestrator over
`_ElementFactory` (one method per element kind) and per-feature helpers (`_floor_spaces`,
`_floor_frame`, `_floor_envelope`, `_floor_core`, `_parking_storey`) — each feature block is
independently readable and the shared IFC bootstrap lives in `ifc_scaffold`.
"""
from __future__ import annotations

import math
from typing import Any

from . import compact_layout, floor_layout, frame_layout, ground_layout, room_layout, systems_layout, walkup_layout
from .frame_layout import gridlines
from .ifc_scaffold import new_project, rect_profile

M2_TO_SF = 10.7639


def stamp_conformance(model: Any, name: str, *, view: str = "DesignTransferView_V1.0") -> None:
    """Bring a freshly generated file up to the IFC implementer agreements ``norm_valid`` checks — the
    parts ``ifcopenshell.api`` does not fill in for us:

      * a **PLANEANGLEUNIT** assignment. IFC angles are radians by definition, but a file that never
        says so leaves every consumer of an ``IfcPlaneAngleMeasure`` (roof pitch, wall rotation, solar
        azimuth) guessing between radians and degrees.
      * a populated **FILE_DESCRIPTION** carrying the ``ViewDefinition[…]`` this file claims to satisfy
        — an authoring model is a DesignTransferView (it is meant to be edited downstream), not a
        read-only ReferenceView — and a **FILE_NAME** with a name + timestamp.

    Idempotent: re-stamping an already-stamped model changes nothing.
    """
    import ifcopenshell

    proj = next(iter(model.by_type("IfcProject")), None)
    ctx = getattr(proj, "UnitsInContext", None) if proj is not None else None
    if ctx is not None:
        units = list(getattr(ctx, "Units", None) or [])
        if not any(str(getattr(u, "UnitType", "") or "").upper() == "PLANEANGLEUNIT" for u in units):
            units.append(model.create_entity("IfcSIUnit", UnitType="PLANEANGLEUNIT", Name="RADIAN"))
            ctx.Units = units

    header = model.header      # NB not `wrapped_data.header` — that is a method, not the header object
    try:
        if not any((d or "").strip() for d in (header.file_description.description or [])):
            header.file_description.description = (f"ViewDefinition[{view}]",)
    except Exception:                                # noqa: BLE001 — malformed header: leave it alone
        pass
    try:
        fn = header.file_name
        # ifcopenshell defaults the name to "/dev/null" — a placeholder, not a name, so treat it as absent
        if (fn.name or "").strip() in ("", "/dev/null"):
            fn.name = name
        if not (fn.time_stamp or "").strip():
            from datetime import datetime, timezone
            fn.time_stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        fn.originating_system = f"Massing (ifcopenshell {ifcopenshell.version})"
    except Exception:                                # noqa: BLE001
        pass


def _polygon_area(poly: list) -> float:
    """Shoelace area (m²) of a closed polygon given as [[x,y],...] in metres."""
    n = len(poly)
    a = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def _signed_area(poly: list) -> float:
    n = len(poly); a = 0.0
    for i in range(n):
        x1, y1 = poly[i]; x2, y2 = poly[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def offset_polygon(poly: list, d: float) -> list:
    """Inward-offset (shrink) a simple polygon by `d` metres — the real buildable footprint after a
    uniform setback, instead of approximating with the bounding box. Each edge is pushed inward along
    its normal and consecutive edges re-intersected. Returns the offset polygon, or [] if it collapses
    (setback larger than the parcel can take). Robust for convex parcels and mild concavity."""
    import math as _m

    pts = [[float(x), float(y)] for x, y in poly]
    if len(pts) < 3 or d <= 0:
        return pts
    if _signed_area(pts) < 0:                 # normalise to CCW so the left normal points inward
        pts = pts[::-1]
    n = len(pts)
    lines = []                                # each shifted edge as (point, unit-direction)
    for i in range(n):
        ax, ay = pts[i]; bx, by = pts[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        ln = _m.hypot(ex, ey) or 1e-9
        ux, uy = ex / ln, ey / ln
        nx, ny = -uy, ux                      # inward (left) normal for CCW
        lines.append(((ax + nx * d, ay + ny * d), (ux, uy)))

    def _intersect(l1, l2):
        (p1, d1), (p2, d2) = l1, l2
        denom = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denom) < 1e-9:                 # parallel — fall back to the shifted endpoint
            return p2
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / denom
        return [p1[0] + d1[0] * t, p1[1] + d1[1] * t]

    out = [_intersect(lines[i - 1], lines[i]) for i in range(n)]
    # collapsed / over-offset (setback deeper than the parcel can take) → no buildable area. A
    # double-inversion can keep positive area, so also reject if any edge flipped direction.
    for i in range(n):
        ix, iy = pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]
        ox, oy = out[(i + 1) % n][0] - out[i][0], out[(i + 1) % n][1] - out[i][1]
        if ix * ox + iy * oy < 0:             # edge reversed → polygon turned inside-out
            return []
    if _polygon_area(out) < 1.0 or _signed_area(out) <= 0:
        return []
    return [[round(x, 3), round(y, 3)] for x, y in out]


def compute_massing(p: dict) -> dict[str, Any]:
    """Zoning envelope → program. Inputs (metres): lot_width/lot_depth or lot_area or lot_polygon
    ([[x,y],…]), far, coverage_max, front/side/rear_setback, height_limit, floor_to_floor,
    efficiency, avg_unit_m2. With `walls_inside_lot` the setbacks run to the outer face of the outside walls: the
    plate's edges are the walls' centre lines, so the plate is a wall smaller than the building it belongs to."""
    lot_w, lot_d = float(p.get("lot_width") or 0), float(p.get("lot_depth") or 0)
    lot_area = float(p.get("lot_area") or (lot_w * lot_d))
    poly = p.get("lot_polygon")
    ss, fs, rs = float(p.get("side_setback", 0)), float(p.get("front_setback", 0)), float(p.get("rear_setback", 0))
    far = float(p.get("far", 1.0))
    coverage = float(p.get("coverage_max", 0.6))
    f2f = float(p.get("floor_to_floor", 3.5))
    height_limit = p.get("height_limit")
    ground_use = str(p.get("ground_use") or "")
    buildable_poly = None

    if poly and len(poly) >= 3:                  # real parcel: area from shoelace, dims from bbox
        lot_area = _polygon_area(poly)
        xs = [float(pt[0]) for pt in poly]; ys = [float(pt[1]) for pt in poly]
        lot_w, lot_d = max(xs) - min(xs), max(ys) - min(ys)
        # true inward polygon offset by a uniform setback — the real buildable footprint, not a
        # bounding-box guess. A polygon has no front/rear/side semantics, so use the average of the
        # provided (nonzero) setbacks.
        _nz = [v for v in (ss, fs, rs) if v > 0]
        sb = sum(_nz) / len(_nz) if _nz else 0.0
        if sb > 0:
            buildable_poly = offset_polygon(poly, sb)
            poly_fp = _polygon_area(buildable_poly) if buildable_poly else 0.0
        else:
            buildable_poly = [[float(x), float(y)] for x, y in poly]
            poly_fp = lot_area
    if lot_area <= 0:
        raise ValueError("provide lot_area, lot_width × lot_depth, or a lot_polygon")

    if buildable_poly is not None:               # polygon parcel → use the offset footprint area
        fp_raw = poly_fp
        bx = [pt[0] for pt in buildable_poly] or [0]; by = [pt[1] for pt in buildable_poly] or [0]
        fw, fd = (max(bx) - min(bx)) or 1.0, (max(by) - min(by)) or 1.0
    elif lot_w and lot_d:
        fw, fd = max(1.0, lot_w - 2 * ss), max(1.0, lot_d - fs - rs)
        fp_raw = fw * fd
    else:
        side = math.sqrt(lot_area); fw = fd = max(1.0, side - 2 * ss)
        fp_raw = fw * fd
    footprint = min(fp_raw, lot_area * coverage)
    # rescale plate dims to the coverage-capped footprint (keep aspect ratio)
    if fw * fd > footprint and fw * fd > 0:
        k = math.sqrt(footprint / (fw * fd)); fw, fd = fw * k, fd * k

    if p.get("walls_inside_lot"):                           # areas below stay the building's own, to its outer face
        fw, fd = fw - floor_layout.EXT_WALL, fd - floor_layout.EXT_WALL
        if min(fw, fd) < 1.0:
            raise ValueError("that lot and those limits leave no room between the outside walls")

    max_gfa = lot_area * far
    floors_by_far = max(1, math.ceil(max_gfa / footprint)) if footprint else 1
    # A shop at street level needs a taller storey than a bedroom, so it spends more of the height
    # limit than one residential floor would: the limit buys the ground floor FIRST and the rest is
    # divided by the residential height. Dividing the whole limit by one uniform figure overstates
    # the floor count on exactly the buildings this option is for.
    ground_f2f = ground_layout.GROUND_F2F if ground_use else 0.0
    if height_limit and ground_use:
        floors_by_height = (1 + int((float(height_limit) - ground_f2f) // f2f)
                            if float(height_limit) >= ground_f2f else 0)
    elif height_limit:
        floors_by_height = int(height_limit // f2f)
    else:
        floors_by_height = floors_by_far
    floors = max(1, min(floors_by_far, floors_by_height))
    gfa = min(floors * footprint, max_gfa)
    binding = ("height" if floors_by_height < floors_by_far else
               ("coverage" if footprint >= lot_area * coverage - 1e-6 and floors >= floors_by_far else "FAR"))
    eff = float(p.get("efficiency", 0.82))
    avg_unit = float(p.get("avg_unit_m2", 0) or 0)
    # the apartments are the floors ABOVE the shop: asking the planner for a program sized over the
    # whole building would name a unit count no floor of it was ever going to hold
    shop_deducted = footprint if (ground_use and floors > 1) else 0.0
    resi_gfa = max(0.0, gfa - footprint) if ground_use and floors > 1 else gfa
    units = int(resi_gfa * eff / avg_unit) if avg_unit else 0

    return {
        "lot_area_m2": round(lot_area, 1), "lot_area_exact_m2": lot_area, "far": far, "far_achieved": round(gfa / lot_area, 2),
        "footprint_m2": round(footprint, 1), "plate_w": round(fw, 2), "plate_d": round(fd, 2),
        "floors": floors, "floor_to_floor": f2f,
        "building_height_m": round(ground_f2f + (floors - 1) * f2f if ground_use and floors else floors * f2f, 1),
        **({"ground_use": ground_use, "ground_floor_to_floor": ground_f2f,
            # GROUND-SILENT: the GROSS plate this deduction took out of the apartment program,
            # recorded HERE, in the same return as the deduction that produced it. The line above
            # removes the ground floor from `resi_gfa` on every path, while `commercial_m2` -- the
            # area a tenant can actually lease -- is set much later and ONLY by `plan_floors`, on the
            # corridor path. So on the default path the developer lost the apartments and gained no
            # shop: measured at 29 units -> 24 and yield on cost 5.71% -> 4.73% on a 30x30 m lot.
            # This is NOT a rentable area and must never be priced as one (the lobby, core and stair
            # are in it). It exists so that a consumer can tell "there is a shop nobody has planned"
            # from "there is no shop", which were previously the same absence.
            "commercial_gross_m2": round(shop_deducted, 1)} if ground_use else {}),
        "buildable_gfa_m2": round(gfa, 1), "buildable_gfa_sf": round(gfa * M2_TO_SF),
        "net_sellable_m2": round(gfa * eff, 1), "units": units, "binding_constraint": binding,
        **({"buildable_polygon": buildable_poly} if buildable_poly is not None else {}),
        **({"ground_rooms": True} if p.get("systems") else {}),
    }


def _point_in_poly(x: float, y: float, poly: list) -> bool:
    """Ray-cast point-in-polygon (even-odd rule). `poly` is [[x,y],…] in metres."""
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def pack_parking(poly: list, bldg_w: float, bldg_d: float, n: int,
                 stall_w: float = 2.5, stall_d: float = 5.0, aisle: float = 7.0,
                 buffer: float = 2.0) -> list[list[float]]:
    """Pack up to `n` surface stalls into the parcel `poly` REMAINDER — the land inside the polygon
    that the building footprint (an origin-centred `bldg_w × bldg_d` rectangle, plus a `buffer`
    setback for the drive apron) doesn't occupy. Stalls are laid in double-loaded modules (two 5 m
    stall rows sharing a 7 m two-way aisle), swept row-by-row across the parcel's bounding box; a
    stall is kept only when its whole rectangle is inside the polygon and clear of the building box.
    Returns [[cx, cy], …] stall centres (may be < n when the parcel can't hold that many — that IS
    the parcel-limited answer). `poly` must be centred in the same frame as the building (origin)."""
    if not poly or len(poly) < 3 or n <= 0:
        return []
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    hbw, hbd = bldg_w / 2 + buffer, bldg_d / 2 + buffer     # building keep-out half-extents
    stalls: list[list[float]] = []
    module = 2 * stall_d + aisle
    base = miny + stall_d / 2
    while base < maxy and len(stalls) < n:
        for ry in (base, base + stall_d + aisle):           # the two rows in this double-loaded module
            x = minx + stall_w / 2
            while x < maxx and len(stalls) < n:
                corners = [(x - stall_w / 2, ry - stall_d / 2), (x + stall_w / 2, ry - stall_d / 2),
                           (x + stall_w / 2, ry + stall_d / 2), (x - stall_w / 2, ry + stall_d / 2)]
                inside = all(_point_in_poly(cx, cy, poly) for cx, cy in corners)
                # AABB overlap with the building keep-out box
                overlaps = abs(x) < hbw + stall_w / 2 and abs(ry) < hbd + stall_d / 2
                if inside and not overlaps:
                    stalls.append([round(x, 2), round(ry, 2)])
                x += stall_w
        base += module
    return stalls


class _ElementFactory:
    """The element builders the massing generators share — each method writes ONE IFC product
    (placement + extruded-profile body + spatial containment) into a storey. Bound to a single
    model/Body context and the floor-to-floor height; column/beam sections come from the structural
    advisor (R3) via ``generate_ifc(members=…)``. Heavy imports stay inside methods so importing
    ``aec_data.massing`` remains cheap (several callers defer it deliberately)."""

    def __init__(self, model: Any, body: Any, f2f: float,
                 col: float = 0.6, beam_w: float = 0.4, beam_d: float = 0.6):
        self.model, self.body, self.f2f = model, body, f2f
        self.col, self.beam_w, self.beam_d = col, beam_w, beam_d

    def _represent(self, el, storey, matrix, profile, depth, aggregate=False):
        """Placement + extruded body + containment. Spaces AGGREGATE into the storey (spatial
        decomposition); physical elements are CONTAINED in it — the IFC distinction consumers rely on."""
        import ifcopenshell.api
        ifcopenshell.api.run("geometry.edit_object_placement", self.model, product=el, matrix=matrix)
        rep = ifcopenshell.api.run("geometry.add_profile_representation", self.model, context=self.body,
                                   profile=profile, depth=depth)
        ifcopenshell.api.run("geometry.assign_representation", self.model, product=el, representation=rep)
        if aggregate:
            ifcopenshell.api.run("aggregate.assign_object", self.model, products=[el], relating_object=storey)
        else:
            ifcopenshell.api.run("spatial.assign_container", self.model, products=[el], relating_structure=storey)

    def add_column(self, storey, elev, x, y, side=None):
        import ifcopenshell.api
        import numpy as np
        s = float(side) if side else self.col
        col = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcColumn", name="Column",
                                   predefined_type="COLUMN")
        m = np.eye(4); m[0, 3] = x; m[1, 3] = y; m[2, 3] = elev
        self._represent(col, storey, m, rect_profile(self.model, s, s), self.f2f)

    def add_beam(self, storey, elev, x1, y1, x2, y2):
        import ifcopenshell.api
        import numpy as np
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        dx, dy = (x2 - x1) / length, (y2 - y1) / length
        beam = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcBeam", name="Beam",
                                    predefined_type="BEAM")
        m = np.array([[-dy, 0, dx, x1], [dx, 0, dy, y1], [0, 1, 0, elev], [0, 0, 0, 1]], dtype=float)
        self._represent(beam, storey, m, rect_profile(self.model, self.beam_w, self.beam_d), length)

    def make_space(self, storey, elev, name, longname, cx, cy, w, d, reference, poly=None, net=None):
        """A room `w` x `d`, or `poly` (plan corners) with its `net` area when it is not a rectangle."""
        import ifcopenshell.api
        import numpy as np
        sp = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcSpace", name=name)
        sp.LongName = longname
        m = np.eye(4); m[0, 3] = cx; m[1, 3] = cy; m[2, 3] = elev
        shape = rect_profile(self.model, w, d)
        if poly:
            ring = [self.model.create_entity("IfcCartesianPoint", (float(x - cx), float(y - cy))) for x, y in poly]
            shape = self.model.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=self.model.create_entity(
                "IfcPolyline", Points=[*ring, ring[0]]))
        self._represent(sp, storey, m, shape, self.f2f, aggregate=True)
        area = round(net or w * d, 2)
        qto = ifcopenshell.api.run("pset.add_qto", self.model, product=sp, name="Qto_SpaceBaseQuantities")
        ifcopenshell.api.run("pset.edit_qto", self.model, qto=qto,
                             properties={"NetFloorArea": area, "GrossFloorArea": area,
                                         "NetVolume": round(area * self.f2f, 2), "Height": self.f2f})
        ps = ifcopenshell.api.run("pset.add_pset", self.model, product=sp, name="Pset_SpaceCommon")
        ifcopenshell.api.run("pset.edit_pset", self.model, pset=ps, properties={"Reference": reference})
        if use := _OCCUPANCY.get(reference):     # a bare floor plate states none: nobody has said what goes on it
            ps = ifcopenshell.api.run("pset.add_pset", self.model, product=sp, name="Pset_SpaceOccupancyRequirements")
            ifcopenshell.api.run("pset.edit_pset", self.model, pset=ps, properties={"OccupancyType": use})
        return sp

    def add_slab(self, storey, elev, name, w, d, t, kind="FLOOR"):
        """The renderable floor plate (IfcSlab FLOOR) that makes the massing visible in the viewer."""
        import ifcopenshell.api
        import numpy as np
        slab = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcSlab",
                                    name=name, predefined_type=kind)
        m = np.eye(4); m[2, 3] = elev
        self._represent(slab, storey, m, rect_profile(self.model, w, d), t)
        return slab

    def add_box(self, cls, storey, elev, cx, cy, w, d, h, predefined=None, name=None, hole=None):
        """A vertical box element (cx,cy plan centre, extruded up by h) — for cores/MEP stubs. `hole` is a plan
        rectangle left out of it."""
        import ifcopenshell.api
        import numpy as np
        kw = {"predefined_type": predefined} if predefined else {}
        try:
            el = ifcopenshell.api.run("root.create_entity", self.model, ifc_class=cls,
                                      name=name or cls.replace("Ifc", ""), **kw)
        except Exception:                        # noqa: BLE001 — invalid predefined enum for this class
            el = ifcopenshell.api.run("root.create_entity", self.model, ifc_class=cls,
                                      name=name or cls.replace("Ifc", ""))
        m = np.eye(4); m[0, 3] = cx; m[1, 3] = cy; m[2, 3] = elev
        shape = rect_profile(self.model, w, d)
        if hole:
            def ring(x0, y0, x1, y1):
                pts = [self.model.create_entity("IfcCartesianPoint", (float(x), float(y))) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
                return self.model.create_entity("IfcPolyline", Points=[*pts, pts[0]])
            shape = self.model.create_entity("IfcArbitraryProfileDefWithVoids", ProfileType="AREA", OuterCurve=ring(-w / 2, -d / 2, w / 2, d / 2),
                                             InnerCurves=[ring(hole[0] - cx, hole[1] - cy, hole[2] - cx, hole[3] - cy)])
        self._represent(el, storey, m, shape, h)
        return el

    def add_planar(self, cls, storey, elev, x1, y1, x2, y2, length_frac, depth, height, psets=None):
        """A vertical planar element (wall/window) along the x1y1->x2y2 edge: a rectangular profile
        (edge length × `depth`) extruded up by `height`, centred on the edge and rotated to it."""
        import ifcopenshell.api
        import numpy as np
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        ang = math.atan2(y2 - y1, x2 - x1)
        c, s = math.cos(ang), math.sin(ang)
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        el = ifcopenshell.api.run("root.create_entity", self.model, ifc_class=cls, name=cls.replace("Ifc", ""))
        m = np.array([[c, -s, 0, mx], [s, c, 0, my], [0, 0, 1, elev], [0, 0, 0, 1]], dtype=float)
        self._represent(el, storey, m, rect_profile(self.model, length * length_frac, depth), height)
        for pset_name, props in (psets or {}).items():
            ps = ifcopenshell.api.run("pset.add_pset", self.model, product=el, name=pset_name)
            ifcopenshell.api.run("pset.edit_pset", self.model, pset=ps, properties=props)
        return el

    def add_door(self, wall, elev, x, y, name, wall_t=floor_layout.PARTITION, turn=False, w=floor_layout.DOOR_W):
        """A hinged door filling a real opening in an X-running `wall` (`turn`: Y-running), so the wall is cut and
        the door is hosted (IfcRelVoidsElement + IfcRelFillsElement), not laid over it."""
        import ifcopenshell.api
        import ifcopenshell.util.element
        import numpy as np
        h, t = floor_layout.DOOR_H, wall_t
        m = np.eye(4)
        if turn:
            m[:2, :2] = [[0, -1], [1, 0]]
        m[0, 3] = x; m[1, 3] = y; m[2, 3] = elev
        made = []
        for cls, nm, depth in (("IfcOpeningElement", f"{name} opening", t * 1.5), ("IfcDoor", name, 0.05)):
            el = ifcopenshell.api.run("root.create_entity", self.model, ifc_class=cls, name=nm)
            ifcopenshell.api.run("geometry.edit_object_placement", self.model, product=el, matrix=m)
            rep = ifcopenshell.api.run("geometry.add_profile_representation", self.model, context=self.body,
                                       profile=rect_profile(self.model, w, depth), depth=h)
            ifcopenshell.api.run("geometry.assign_representation", self.model, product=el, representation=rep)
            made.append(el)
        opening, door = made
        door.OverallWidth, door.OverallHeight = w, h
        ifcopenshell.api.run("feature.add_feature", self.model, feature=opening, element=wall)
        ifcopenshell.api.run("feature.add_filling", self.model, opening=opening, element=door)
        ifcopenshell.api.run("spatial.assign_container", self.model, products=[door],
                             relating_structure=ifcopenshell.util.element.get_container(wall))
        return door


def _unit_grid(n: int, w: float, d: float) -> tuple[int, int]:
    """Rows × cols to lay `n` units on a `w × d` plate with roughly square units."""
    cols = max(1, round(math.sqrt(n * w / d)))
    rows = max(1, math.ceil(n / cols))
    return cols, rows


#: what a space is for, by its Reference, in the words the code check looks for
_OCCUPANCY = {"UNIT": "Residential", "CIRCULATION": "Circulation", "SERVICE": "Utility"}

#: fixture -> (IFC class, predefined type, height off the floor, own height)
_FIXTURES = {"Tub": ("IfcSanitaryTerminal", "BATH", 0.0, 0.55), "Shower": ("IfcSanitaryTerminal", "SHOWER", 0.0, 0.1),
             "Toilet": ("IfcSanitaryTerminal", "TOILETPAN", 0.0, 0.4),
             "Washbasin": ("IfcSanitaryTerminal", "WASHHANDBASIN", 0.0, 0.85),
             "Kitchen counter": ("IfcFurniture", None, 0.0, 0.9)}


def _unit_rooms(fac: _ElementFactory, storey, elev, name, space, rooms):
    """An apartment's partitions, inside doors and fixtures. The rooms themselves are counted on the apartment's
    own space, not written as more spaces: every area total adds up spaces and would count the floor twice."""
    import ifcopenshell.api
    ps = ifcopenshell.api.run("pset.add_pset", fac.model, product=space, name="Massing_Apartment")
    ifcopenshell.api.run("pset.edit_pset", fac.model, pset=ps, properties={
        "Bedrooms": rooms["bedrooms"], "Baths": rooms["baths"],
        "Rooms": "; ".join(f"{r['name']} {r['area']:.1f} m2" for r in rooms["rooms"])})
    walls = [fac.add_planar("IfcWall", storey, elev, *w, 1.0, room_layout.T, fac.f2f,
                            psets={"Pset_WallCommon": {"IsExternal": False, "LoadBearing": False}}) for w in rooms["walls"]]
    for d in rooms["doors"]:
        w = rooms["walls"][d["wall"]]
        fac.add_door(walls[d["wall"]], elev, d["x"], d["y"], f"{name} room door", wall_t=room_layout.T,
                     turn=w[0] == w[2], w=room_layout.ROOM_DOOR)
    for f in rooms["fixtures"]:
        cls, kind, off, high = _FIXTURES[f["name"]]
        x0, y0, x1, y1 = f["rect"]
        fac.add_box(cls, storey, elev + off, (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, high, predefined=kind,
                    name=f"{name} {f['name'].lower()}")


def _floor_spaces(fac: _ElementFactory, storey, elev, i, fw, fd, n_units, plan):
    """The floor's IfcSpaces: a planned corridor floor (`plan`, see floor_layout), a unit grid, or one
    floor plate."""
    if plan is not None:
        for k, u in enumerate(plan["units"], 1):
            space = fac.make_space(storey, elev, f"L{i + 1} Unit {k:02d}", f"Unit {k:02d}",
                           u["cx"], u["cy"], u["w"], u["d"], "UNIT", poly=u.get("poly"), net=u.get("area"))
            if u.get("rooms"):
                _unit_rooms(fac, storey, elev, f"L{i + 1} Unit {k:02d}", space, u["rooms"])
        # Main hoisted this loop out of the walk-up branch so EVERY plan gets a hall/entrance/service
        # room -- its own systems work puts a meter room on the ground floor. `ground_layout` returns
        # none of those three keys, so it is a no-op on a shop floor and this merge changes that
        # floor's space list not at all; checked against the module rather than assumed.
        for key, nm in (("hall", "Hall"), ("entry", "Entrance"), ("service", "Services")):
            if r := plan.get(key):
                fac.make_space(storey, elev, f"L{i + 1} {nm}", nm, r["cx"], r["cy"], r["w"], r["d"],
                               "SERVICE" if key == "service" else "CIRCULATION", poly=r.get("poly"), net=r.get("area"))
        if plan.get("ground_use"):
            # street level: the shop, the lobby the apartments above are reached through, and the
            # stockroom behind the shop where the plate leaves room for one. No corridor -- nothing
            # on this floor is reached from one, which is why this arm comes BEFORE the corridor test
            # rather than being folded into it: main's `not (walkup or compact)` is true here.
            fac.make_space(storey, elev, f"L{i + 1} {plan['use_name']}", plan["use_name"],
                           plan["shop"]["cx"], plan["shop"]["cy"], plan["shop"]["w"], plan["shop"]["d"],
                           "RETAIL" if plan["ground_use"] in ("retail", "cafe") else "OFFICE")
            fac.make_space(storey, elev, f"L{i + 1} Residential lobby", "Residential lobby",
                           plan["lobby"]["cx"], plan["lobby"]["cy"], plan["lobby"]["w"], plan["lobby"]["d"],
                           "CIRCULATION", net=plan["lobby"]["net_m2"])
            if plan["boh"]:
                fac.make_space(storey, elev, f"L{i + 1} Stockroom", "Stockroom", plan["boh"]["cx"],
                               plan["boh"]["cy"], plan["boh"]["w"], plan["boh"]["d"], "STORAGE")
        elif not (plan.get("walkup") or plan.get("compact")):
            fac.make_space(storey, elev, f"L{i + 1} Corridor", "Corridor", 0.0, 0.0, fw - floor_layout.EXT_WALL,
                           plan["corridor_w"], "CIRCULATION")
        walls = [fac.add_planar("IfcWall", storey, elev, *w, 1.0, floor_layout.PARTITION, fac.f2f,
                                psets={"Pset_WallCommon": {"IsExternal": False, "LoadBearing": k in plan.get("bearing", ())}})
                 for k, w in enumerate(plan["walls"])]
        for d in plan["doors"]:
            fac.add_door(walls[d["wall"]], elev, d["x"], d["y"],
                         f"L{i + 1} Unit {d['unit']:02d} entry" if d["unit"] else f"L{i + 1} {d.get('name', 'Stair 2 door')}",
                         turn=plan["walls"][d["wall"]][0] == plan["walls"][d["wall"]][2])
    elif n_units:                            # subdivide the floor into per-unit apartments
        cols, rows = _unit_grid(n_units, fw, fd)
        cw, cd = fw / cols, fd / rows
        for k in range(n_units):
            r, c = divmod(k, cols)
            # 0.96 leaves a hair of demising-wall gap so units read as separate volumes
            fac.make_space(storey, elev, f"L{i + 1} Unit {k + 1:02d}", f"Unit {k + 1:02d}",
                           -fw / 2 + (c + 0.5) * cw, -fd / 2 + (r + 0.5) * cd, cw * 0.96, cd * 0.96, "UNIT")
    else:
        fac.make_space(storey, elev, f"Level {i + 1} floor plate", f"Floor plate {i + 1}",
                       0.0, 0.0, fw, fd, "PLATE")


def _foundation(fac: _ElementFactory, storey, f, fw, fd):
    """Footings, foundation walls, column piers, tie beams and the slab on the ground, from `foundation_layout`."""
    fac.add_slab(storey, 0.0, "Slab on grade", fw, fd, 0.15, kind="BASESLAB")
    names = {"mat": "Mat foundation", "pit": "Elevator pit slab", "strip": "Wall footing", "edge": "Outside wall footing",
             "combined": "Combined footing", "pad": "Column footing"}
    for g in f["footings"]:
        x0, y0, x1, y1 = g["rect"]
        thick = g["kind"] in ("mat", "pit")
        el = fac.add_box("IfcSlab" if thick else "IfcFooting", storey, g["top"] - g["t"], (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0,
                         g["t"], predefined="BASESLAB" if thick else "STRIP_FOOTING" if g["kind"] in ("strip", "edge") else "PAD_FOOTING",
                         name=f"{g['mark']} {names[g['kind']]}", hole=g["hole"])
        if thick:
            el.ObjectType = "MAT"
    for b in f["straps"]:
        x0, y0, x1, y1 = b["rect"]
        fac.add_box("IfcFooting", storey, b["top"] - b["t"], (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, b["t"],
                    predefined="FOOTING_BEAM", name="Tie beam")
    for w in f["walls"]:
        el = fac.add_planar("IfcWall", storey, w["bottom"], *w["a"], *w["b"], 1.0, f["wall_t"], -w["bottom"],
                            psets={"Pset_WallCommon": {"IsExternal": False, "LoadBearing": True}})
        el.Name, el.ObjectType = "Foundation wall", "FOUNDATIONWALL"
    for p in f["piers"]:
        fac.add_box("IfcColumn", storey, p["bottom"], *p["at"], f["pier_m"], f["pier_m"], -p["bottom"], predefined="COLUMN", name="Column pier")


def _roof(fac: _ElementFactory, storey, z, fw, fd, slab_t, f):
    """The roof slab and its covering, a parapet, and a bulkhead over each stair and lift."""
    from . import foundation_layout as fnd
    deck = fac.add_slab(storey, z, "Roof slab", fw, fd, slab_t, kind="ROOF")
    deck.ObjectType = "ROOFDECK"
    top = z + slab_t + fnd.ROOFING
    fac.add_box("IfcRoof", storey, z + slab_t, 0.0, 0.0, fw, fd, fnd.ROOFING, predefined="FLAT_ROOF", name="Roofing and insulation")
    ext = {"Pset_WallCommon": {"IsExternal": True, "LoadBearing": False}}

    def ring(x0, y0, x1, y1, base, high):
        return [fac.add_planar("IfcWall", storey, base, *e, 1.0, 0.2, high, psets=ext)
                for e in ((x0, y0, x1, y0), (x1, y1, x0, y1), (x1, y0, x1, y1), (x0, y1, x0, y0))]
    for w in ring(-fw / 2, -fd / 2, fw / 2, fd / 2, z, top + fnd.PARAPET - z):
        w.Name, w.PredefinedType = "Parapet", "PARAPET"
    for x0, y0, x1, y1 in f["bulkheads"]:
        walls = ring(x0, y0, x1, y1, top, fnd.BULKHEAD)
        for w in walls:
            w.Name, w.ObjectType = "Bulkhead wall", "BULKHEAD"
        near = 0 if y0 + y1 > 0 else 1                     # its door faces the larger part of the roof
        door = fac.add_door(walls[near], top, (x0 + x1) / 2, (y0, y1)[near], "Roof door", wall_t=0.2)
        lid = fac.add_box("IfcRoof", storey, top + fnd.BULKHEAD, (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + 0.2, y1 - y0 + 0.2, 0.2,
                    predefined="FLAT_ROOF", name="Bulkhead roof")
        door.ObjectType = lid.ObjectType = "BULKHEAD"


def _floor_frame(fac: _ElementFactory, storey, elev, layout, col_side, beams=True):
    """Concrete frame for one floor from `frame_layout`. `col_side` is this storey's tapered column
    section (metres) from the R3 schedule, or None for the default."""
    for x, y in layout["columns"]:
        fac.add_column(storey, elev, x, y, side=col_side)
    for x1, y1, x2, y2 in layout["beams"] if beams else ():
        fac.add_beam(storey, elev, x1, y1, x2, y2)


def _open_core(fw, fd, lat_core):
    """(w, d, cx, cy) of the core on a floor with no unit plan: to the rear, off the facade. Sized by the
    lateral core (structure.lateral_core) when provided, else the default."""
    cw = min(7.0, fw * 0.4) if not lat_core.get("plan_w_m") else min(float(lat_core["plan_w_m"]), fw * 0.6)
    cd = min(5.0, fd * 0.5) if not lat_core.get("plan_d_m") else min(float(lat_core["plan_d_m"]), fd * 0.6)
    return cw, cd, 0.0, fd / 2 - cd / 2 - 1.0


def _open_stair2(fw, fd, core_d, end_col):
    """(cx, cy, d) of the second stair on a floor with no unit plan, clear of the end columns."""
    return -fw / 2 + 1.3 + 0.1 + max(0.6, end_col), -(fd / 2 - core_d / 2 - 1.0), min(4.0, fd * 0.45)


def _floor_envelope(fac: _ElementFactory, storey, elev, fw, fd, wwr, plan=None):
    """Perimeter facade walls + ribbon windows at window-to-wall ratio `wwr` — so elevations show an
    enclosure and the energy model has real exterior-wall + glazing areas. The side walls of a walk-up or a
    compact building carry the floors and have no windows; the ground floor has a street door, and glass only in
    front of the apartments."""
    hw, hd = fw / 2, fd / 2
    edges = [(-hw, -hd, hw, -hd), (hw, hd, -hw, hd),     # front, back (along X)
             (hw, -hd, hw, hd), (-hw, hd, -hw, -hd)]      # right, left (along Y)
    sill, win_h = floor_layout.window_band(fac.f2f, wwr)
    blind = bool(plan and (plan.get("walkup") or plan.get("compact")))
    for (x1, y1, x2, y2) in edges:
        party = blind and x1 == x2
        wall = fac.add_planar("IfcWall", storey, elev, x1, y1, x2, y2, 1.0, 0.2, fac.f2f,
                              psets={"Pset_WallCommon": {"IsExternal": True, "LoadBearing": party}})
        if party:
            continue
        spans = [(x1, x2)]
        if plan and y1 < 0 and y1 == y2 and (entry := plan.get("entry")):
            fac.add_door(wall, elev, entry["cx"], y1, "Street door")
            if not blind:                                  # no glass across the lobby and the service room
                ends = [v for r in (entry, plan["service"]) for v in r["front"]]
                spans = [(x1, min(ends)), (max(ends), x2)]
            elif plan.get("compact"):
                rooms = [*plan["units"], *([plan["service"]] if plan["service"] else [])]
                spans = [r["front"] for r in rooms if r["cy"] - r["d"] / 2 < -hd + 0.2 and "front" in r]
            else:
                spans = [(plan["units"][0]["poly"][-1][0], x2)]      # from the street apartment's left edge
        if plan and plan.get("ground_use") and y1 < 0 and y1 == y2:
            # the street elevation of a shop is not a ribbon window: it is a shopfront, glass from
            # near the floor to the ceiling line across the shop's frontage, with its own door beside
            # the one the apartments are reached through. Both doors face the street, which is what
            # makes the ground_egress_separate check above true rather than hopeful.
            fac.add_door(wall, elev, plan["lobby"]["cx"], y1, "Residential street door")
            fac.add_door(wall, elev, plan["shop"]["cx"], y1, f"{plan['use_name']} street door")
            shop = plan["shop"]
            sf_h = min(ground_layout.STOREFRONT_HEAD, fac.f2f - 0.4) - ground_layout.STOREFRONT_SILL
            front = fac.add_planar("IfcWindow", storey, elev + ground_layout.STOREFRONT_SILL,
                                   shop["cx"] - shop["w"] / 2, y1, shop["cx"] + shop["w"] / 2, y2,
                                   0.95, 0.05, sf_h)
            try:
                front.OverallWidth, front.OverallHeight = shop["w"] * 0.95, sf_h
            except Exception:            # noqa: BLE001 — attributes are optional
                pass
            continue
        for a, b in spans:
            win = fac.add_planar("IfcWindow", storey, elev + sill, a, y1, b, y2, 0.9, 0.05,
                                 win_h)
            length = math.hypot(b - a, y2 - y1) or 1.0
            try:
                win.OverallWidth = length * 0.9
                win.OverallHeight = win_h
            except Exception:                # noqa: BLE001 — attributes are optional
                pass


def _floor_core(fac: _ElementFactory, storey, elev, i, fw, fd, bay, lat_core, core_wall, plan=None, end_col=0.6):
    """Service core for one floor: core walls (thickened to shear walls when `core_wall` is set),
    elevator, TWO code-separated egress stairs (IBC 1007.1.1 remoteness), MEP risers + ceiling
    mains + diffusers on a ~bay grid. `lat_core` (structure.lateral_core) sizes the core plan. On a
    planned unit floor (`plan`) the core and second stair take the slots the plan left for them, and
    the ceiling mains run in the corridor instead of through apartments."""
    f2f = fac.f2f
    cw, cd, ccx, ccy = _open_core(fw, fd, lat_core)
    if plan is not None:
        c = plan["core"]
        cw, cd, ccx, ccy = c["w"], c["d"], c["cx"], c["cy"]
    half_w, half_d = cw / 2, cd / 2
    wall_t = core_wall or 0.2               # thicken to the shear-wall spec when supplied
    core_walls = []
    for (x1, y1, x2, y2) in [(ccx - half_w, ccy - half_d, ccx + half_w, ccy - half_d),
                             (ccx + half_w, ccy + half_d, ccx - half_w, ccy + half_d),
                             (ccx + half_w, ccy - half_d, ccx + half_w, ccy + half_d),
                             (ccx - half_w, ccy + half_d, ccx - half_w, ccy - half_d)]:
        core_walls.append(fac.add_planar("IfcWall", storey, elev, x1, y1, x2, y2, 1.0, wall_t, f2f,
                       psets={"Pset_WallCommon": {"IsExternal": False, "LoadBearing": True,
                                                  "ThicknessMm": round(wall_t * 1000)}}))
    parts = floor_layout.core_parts(ccx, ccy, cw, cd, plan["core"]["stair_dx"] if plan is not None else None)
    lift, stair1 = parts["lift"], parts["stair1"]
    fac.add_box("IfcTransportElement", storey, elev, lift["cx"], lift["cy"], lift["w"], lift["d"], f2f,
                predefined="ELEVATOR", name="Elevator")
    fac.add_box("IfcStair", storey, elev, stair1["cx"], stair1["cy"], stair1["w"], stair1["d"], f2f,
                name="Egress stair 1")
    if plan is not None:                    # the stair and lift open onto the corridor
        for x, nm in ((stair1["cx"], "Stair 1 door"), (lift["cx"], "Elevator door")):
            fac.add_door(core_walls[0], elev, x, ccy - half_d, f"L{i + 1} {nm}", wall_t)
    # A2 — a SECOND means of egress, placed at the opposite corner from the rear core so the
    # two stairs are remote (≥⅓-diagonal separation, IBC 1007.1.1) — two code-positioned exits.
    esx, esy, esd = _open_stair2(fw, fd, cd, end_col)
    if plan is not None:
        esx, esy, esd = plan["stair2"]["cx"], plan["stair2"]["cy"], plan["stair2"]["d"]
    fac.add_box("IfcStair", storey, elev, esx, esy, 2.6, esd, f2f, name="Egress stair 2")
    if not fac.stubs:
        return
    fac.add_box("IfcDuctSegment", storey, elev, ccx - half_w + 0.4, ccy + half_d - 0.4,
                0.5, 0.5, f2f, name="Supply riser")
    fac.add_box("IfcPipeSegment", storey, elev, ccx + half_w - 0.4, ccy + half_d - 0.4,
                0.3, 0.3, f2f, name="Plumbing riser")
    # per-floor MEP distribution off the risers — a supply-air duct main + a domestic-water main
    # near the ceiling, plus ceiling diffusers on a ~bay grid. Parametric: scales with plate/bay.
    ceil = elev + f2f - 0.5
    duct_y, pipe_y = (ccy, ccy - 1.0) if plan is None else (plan["corridor_w"] * 0.2, -plan["corridor_w"] * 0.25)
    fac.add_box("IfcDuctSegment", storey, ceil, 0.0, duct_y, fw * 0.85, 0.5, 0.35,
                name=f"Supply-air main L{i + 1}")
    fac.add_box("IfcPipeSegment", storey, ceil - 0.2, 0.0, pipe_y, fw * 0.6, 0.25, 0.25,
                name=f"Domestic-water main L{i + 1}")
    diff_sp = max(bay * 1.5, 6.0)          # diffuser spacing — coarse so counts stay sane
    # EDGE-INSET, the same defect in a different element and found by following the frame's callers:
    # a 0.4 m terminal centred on the plate edge hangs half of itself outside the building. Measured
    # at 12 of 15 on a 40 x 17, 22 of 36 on a 60 x 20. Space them over the inset extent, as the frame
    # does, so the grid still reaches the edge without crossing it.
    diff_w = 0.4
    for tx in gridlines(fw - diff_w, diff_sp):
        for ty in gridlines(fd - diff_w, diff_sp):
            fac.add_box("IfcFlowTerminal", storey, elev + f2f - 0.3, tx, ty, diff_w, diff_w, 0.15,
                        predefined="AIRTERMINAL", name="Diffuser")


def _floor_walkup(fac: _ElementFactory, storey, elev, i, fd, plan):
    """The one stair of a walk-up, a duct and a pipe riser beside it, and the branch pipe and air terminals of
    this floor. The stair's walls and door come from the plan."""
    s, f2f = plan["stair"], fac.f2f
    fac.add_box("IfcStair", storey, elev, s["cx"], s["cy"], s["w"], s["d"], f2f, name="Egress stair")
    if not fac.stubs:
        return
    x, back = s["cx"] + s["w"] / 2 + floor_layout.PARTITION, s["cy"] + s["d"] / 2
    fac.add_box("IfcDuctSegment", storey, elev, x + 0.25, back - 0.25, 0.5, 0.5, f2f, name="Supply riser")
    fac.add_box("IfcPipeSegment", storey, elev, x + 0.15, back - 0.75, 0.3, 0.3, f2f, name="Plumbing riser")
    fac.add_box("IfcPipeSegment", storey, elev + f2f - 0.7, x + 0.15, 0.0, 0.25, fd * 0.6, 0.25,
                name=f"Domestic-water main L{i + 1}")
    for u in plan["units"]:                               # one at each end that has a window
        ends = [y for y in (u["cy"] - u["d"] / 2 + 2.0, u["cy"] + u["d"] / 2 - 2.0) if abs(y) > fd / 2 - 2.2]
        for y in ends:
            fac.add_box("IfcFlowTerminal", storey, elev + f2f - 0.3, u["cx"] + u["w"] / 4, y, 0.4, 0.4, 0.15,
                        predefined="AIRTERMINAL", name="Diffuser")


def _floor_compact(fac: _ElementFactory, storey, elev, i, fd, plan, col_side):
    """The stair or pair of stairs, lift, columns, risers and branch services of a compact elevator floor. The
    shaft walls and doors come from the plan."""
    f2f, stairs, lift = fac.f2f, plan["stairs"], plan["lift"]
    for k, s in enumerate(stairs, 1):
        fac.add_box("IfcStair", storey, elev, s["cx"], s["cy"], s["w"], s["d"], f2f,
                    name=f"Egress stair {k}" if len(stairs) > 1 else "Egress stair")
    fac.add_box("IfcTransportElement", storey, elev, lift["cx"], lift["cy"], lift["w"], lift["d"], f2f,
                predefined="ELEVATOR", name="Elevator")
    for x, y in plan["columns"]:
        fac.add_column(storey, elev, x, y, side=col_side)
    if not fac.stubs:
        return
    r = plan["riser"]
    x, y = r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2
    fac.add_box("IfcDuctSegment", storey, elev, x + 0.25, y + 0.25, 0.5, 0.5, f2f, name="Supply riser")
    fac.add_box("IfcPipeSegment", storey, elev, x + 0.75, y + 0.2, 0.3, 0.3, f2f, name="Plumbing riser")
    fac.add_box("IfcPipeSegment", storey, elev + f2f - 0.7, x + 0.75, 0.0, 0.25, fd * 0.6, 0.25,
                name=f"Domestic-water main L{i + 1}")
    for u in plan["units"]:
        for y in {(-fd / 2 + 2.0 if u["cy"] - u["d"] / 2 < -fd / 2 + 0.2 else fd / 2 - 2.0),
                  (fd / 2 - 2.0 if u["cy"] + u["d"] / 2 > fd / 2 - 0.2 else -fd / 2 + 2.0)}:
            fac.add_box("IfcFlowTerminal", storey, elev + f2f - 0.3, sum(u["front"]) / 2, y, 0.4, 0.4, 0.15,
                        predefined="AIRTERMINAL", name="Diffuser")


#: systems_layout kind -> (IFC class of its runs, their type, the system's name, its type, what the runs are made of)
_SYSTEMS = {"fire": ("IfcPipeSegment", "RIGIDSEGMENT", "Sprinklers", "FIREPROTECTION", "Black steel"),
            "power": ("IfcCableCarrierSegment", "CONDUITSEGMENT", "Electric feeders", "ELECTRICAL", "Steel conduit"),
            "refrigerant": ("IfcPipeSegment", "RIGIDSEGMENT", "Heat pump lines", "REFRIGERATION", "Insulated copper"),
            "cold": ("IfcPipeSegment", "RIGIDSEGMENT", "Cold water", "DOMESTICCOLDWATER", "Copper"),
            "hot": ("IfcPipeSegment", "RIGIDSEGMENT", "Hot water", "DOMESTICHOTWATER", "Insulated copper, hot water"),
            "air": ("IfcDuctSegment", "RIGIDSEGMENT", "Fresh air and exhaust", "VENTILATION", "Galvanised steel, round"),
            "supply": ("IfcDuctSegment", "RIGIDSEGMENT", "Heating and cooling", "AIRCONDITIONING", "Insulated galvanised steel"),
            "drain": ("IfcPipeSegment", "RIGIDSEGMENT", "Drains", "WASTEWATER", "Cast iron")}
_GEAR_TYPES = {"IfcFireSuppressionTerminal": "SPRINKLER", "IfcElectricDistributionBoard": "DISTRIBUTIONBOARD",
               "IfcAirTerminal": "GRILLE", "IfcUnitaryEquipment": "SPLITSYSTEM", "IfcElectricAppliance": "FREESTANDINGWATERHEATER"}


def _systems(model, body, storeys, s):
    """The runs and gear of a `systems_layout.design`. There are thousands, so entities are written directly and share
    profiles, directions and property sets, and each storey and system gets one relation for all of its members."""
    import ifcopenshell.guid
    new, make = ifcopenshell.guid.new, model.create_entity
    ways = {k: make("IfcDirection", v) for k, v in {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}.items()}
    origin = make("IfcAxis2Placement3D", Location=make("IfcCartesianPoint", (0.0, 0.0, 0.0)))
    flat = make("IfcAxis2Placement2D", Location=make("IfcCartesianPoint", (0.0, 0.0)), RefDirection=make("IfcDirection", (1.0, 0.0)))
    profiles: dict[tuple, Any] = {}
    styles: dict[str, Any] = {}
    sizes: dict[tuple, list] = {}
    inside: dict[int, list] = {}
    members: dict[str, list] = {}

    def profile(key: tuple):
        if key not in profiles:
            profiles[key] = (make("IfcCircleProfileDef", ProfileType="AREA", Position=flat, Radius=key[1]) if key[0] == "round" else
                             make("IfcRectangleProfileDef", ProfileType="AREA", Position=flat, XDim=key[1], YDim=key[2]))
        return profiles[key]

    def style(kind: str):
        if kind not in styles:
            rgb = [int(systems_layout.COLORS[kind][i:i + 2], 16) / 255 for i in (1, 3, 5)]
            colour = make("IfcColourRgb", Red=rgb[0], Green=rgb[1], Blue=rgb[2])
            styles[kind] = make("IfcSurfaceStyle", Name=_SYSTEMS[kind][2], Side="BOTH", Styles=[make("IfcSurfaceStyleShading", SurfaceColour=colour, Transparency=0.0)])
        return styles[kind]

    def solid(cls, name, kind, at, floor, shape, depth, axis="z", ref="x", type_=None):
        spot = make("IfcAxis2Placement3D", Location=make("IfcCartesianPoint", tuple(float(v) for v in at)), Axis=ways[axis], RefDirection=ways[ref])
        item = make("IfcExtrudedAreaSolid", SweptArea=profile(shape), Position=origin, ExtrudedDirection=ways["z"], Depth=float(depth))
        make("IfcStyledItem", Item=item, Styles=[style(kind)])
        rep = make("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[item])
        el = make(cls, GlobalId=new(), Name=name, ObjectPlacement=make("IfcLocalPlacement", RelativePlacement=spot),
                  Representation=make("IfcProductDefinitionShape", Representations=[rep]))
        if type_:
            el.PredefinedType = type_
        inside.setdefault(floor, []).append(el)
        members.setdefault(kind, []).append(el)
        return el

    for r in s["runs"]:
        cls, type_, name, *_ = _SYSTEMS[r["kind"]]
        a, b = (r["a"], r["b"]) if sum(r["a"]) <= sum(r["b"]) else (r["b"], r["a"])      # along +x, +y or +z
        axis = max(range(3), key=lambda k: abs(a[k] - b[k]))
        shape = ("flat", r["wide"], r["tall"]) if r["wide"] else ("round", r["in"] * systems_layout.IN / 2)
        # the profile's own x is level, so a flat duct lies flat
        el = solid(cls, f"{name} {'riser' if axis == 2 else 'run'}", r["kind"], a, r["floor"], shape, math.dist(a, b), "xyz"[axis], "yxx"[axis], type_)
        sizes.setdefault((round(r["wide"] * 1000) or round(r["in"] * 25.4), "rect" if r["wide"] else "round"), []).append(el)
    for g in s["gear"]:
        w, d, h = g["size"]
        solid(g["cls"], g["name"], g["kind"], g["at"], g["floor"], ("flat", w, d), h, type_=_GEAR_TYPES.get(g["cls"]))
    for floor, els in inside.items():
        make("IfcRelContainedInSpatialStructure", GlobalId=new(), RelatedElements=els, RelatingStructure=storeys[floor])
    for (mm, shape), els in sizes.items():
        pset = make("IfcPropertySet", GlobalId=new(), Name="Pset_Massing_MEPSizing", HasProperties=[
            make("IfcPropertySingleValue", Name="NominalSize_mm", NominalValue=make("IfcReal", float(mm))),
            make("IfcPropertySingleValue", Name="Shape", NominalValue=make("IfcLabel", shape))])
        make("IfcRelDefinesByProperties", GlobalId=new(), RelatedObjects=els, RelatingPropertyDefinition=pset)
    for kind, els in members.items():
        _, _, name, type_, material = _SYSTEMS[kind]
        stuff = make("IfcMaterial", Name=material, Category="services")
        make("IfcRelAssociatesMaterial", GlobalId=new(), RelatedObjects=els, RelatingMaterial=stuff)
        system = make("IfcDistributionSystem", GlobalId=new(), Name=name, PredefinedType=type_)
        make("IfcRelAssignsToGroup", GlobalId=new(), RelatedObjects=els, RelatingGroup=system)


def _parking_storey(model, fac: _ElementFactory, building, fw, fd, n, parcel_polygon):
    """A2/A6 — a surface lot as real IfcSpace stalls on a 'Site Parking' storey: packed into the
    REAL parcel remainder when the polygon is known, else the legacy strip beyond the rear setback."""
    import ifcopenshell.api
    STALL_W, STALL_D, AISLE = 2.5, 5.0, 7.0  # standard stall (m) + two-way drive aisle
    pstorey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey",
                                   name="Site Parking")
    pstorey.Elevation = 0.0
    ifcopenshell.api.run("aggregate.assign_object", model, products=[pstorey], relating_object=building)
    centres: list[list[float]] = []
    if parcel_polygon and len(parcel_polygon) >= 3:
        # A6 — pack stalls into the REAL parcel remainder: recentre the parcel on its bbox centre
        # so it shares the building's origin frame, then fill the land the building doesn't use.
        pxs = [float(pt[0]) for pt in parcel_polygon]; pys = [float(pt[1]) for pt in parcel_polygon]
        cx0, cy0 = (min(pxs) + max(pxs)) / 2, (min(pys) + max(pys)) / 2
        centred = [[float(x) - cx0, float(y) - cy0] for x, y in parcel_polygon]
        centres = pack_parking(centred, fw, fd, n, STALL_W, STALL_D, AISLE)
    if not centres:
        # fallback (no parcel geometry): the legacy strip beyond the rear setback
        per_row = max(1, int(fw // STALL_W))
        y0 = fd / 2 + 6.0
        placed, row = 0, 0
        while placed < n and row < 60:
            base = y0 + row * (2 * STALL_D + AISLE)
            for ry in (base + STALL_D / 2, base + STALL_D + AISLE + STALL_D / 2):
                x = -fw / 2 + STALL_W / 2
                col = 0
                while placed < n and col < per_row:
                    centres.append([x, ry]); x += STALL_W; col += 1; placed += 1
            row += 1
    for idx, (x, ry) in enumerate(centres):
        fac.make_space(pstorey, 0.0, f"Stall {idx + 1:03d}", f"Parking {idx + 1:03d}",
                       x, ry, STALL_W * 0.94, STALL_D * 0.94, "PARKING")


def generate_ifc(metrics: dict, out_path: str, name: str = "Massing Study",
                 frame: bool = False, bay: float = 7.5, units: bool = False,
                 envelope: bool = False, wwr: float = 0.4, core: bool = False,
                 unit_layout: str = "grid", members: dict | None = None,
                 parking: int = 0, parcel_polygon: list | None = None, rooms: bool = False,
                 ground_use: str = "", foundation: dict | None = None,
                 systems: dict | None = None, steel: dict | None = None,
                 erection: dict | None = None) -> str:
    """Write an IFC4 model: site → building → one storey + slab per level. Each floor gets either a
    single floor-plate space, or — with `units=True` — the floor subdivided into per-unit IfcSpaces
    (the proforma's unit count), so areas/COBie/rent are grounded in real apartments. With
    `frame=True`, also generate a concrete structural frame with ~`bay`-metre bays, fitted to the unit plans. With
    `envelope=True`, wrap each floor in perimeter facade walls + ribbon windows at the given
    window-to-wall ratio `wwr`. With `core=True`, add the service core (shafts, stairs, MEP).
    `rooms=True` lays out each planned apartment (`room_layout`): partitions, doors, baths and a kitchen counter.
    `foundation` is a `foundation_layout.design`: its footings, walls and pit go on the first level, a roof, parapet
    and bulkheads on the last, so the number of storeys stays the number of floors.
    `systems` is a `systems_layout.design`: its pipes, ducts, feeders and gear take the place of the stand-in risers and mains.
    `steel` is a `steel_frame.design`: its pieces take the place of the concrete columns and beams, in the order of `erection`.
    `parking` stalls go on a Site Parking storey, packed into `parcel_polygon` when given.

    This function only orchestrates: each feature block lives in its own `_floor_*` helper over a
    shared `_ElementFactory`, so a change to one feature can't silently bend another."""
    import ifcopenshell.api

    floors = int(metrics["floors"])
    fw, fd, f2f = float(metrics["plate_w"]), float(metrics["plate_d"]), float(metrics["floor_to_floor"])
    # member sizes — defaults, overridable by the structural advisor (R3) via `members` (metres).
    # column_schedule_mm: per-floor column side lengths in MILLIMETRES, base floor first, so the
    # frame narrows storey-by-storey along the axial load path. lateral_core: an optional
    # {plan_w_m, plan_d_m, wall_mm} that thickens the service-core walls into real shear walls.
    mem = members or {}
    slab_t = float(mem.get("slab_m", 0.3))   # thin floor plate per level (renders the massing)
    col_schedule = [float(s) / 1000.0 for s in mem.get("column_schedule_mm", [])]
    lat_core = mem.get("lateral_core") or {}
    core_wall = float(lat_core.get("wall_mm", 0)) / 1000.0 if lat_core.get("wall_mm") else 0.0

    plans: list = [None] * floors
    grid = [0] * floors
    if units and int(metrics.get("units") or 0):
        # Ask for the PROGRAM's units, not an already-reconciled count: re-planning from the reduced
        # figure would redistribute it and could draw a different building from the one that was priced.
        want = {**metrics, "units": metrics.get("units_program") or metrics["units"]}
        if floor_layout.uses_corridor(unit_layout, core):
            plans = floor_layout.plan_floors(want, core=core, lat_core=lat_core, core_wall=core_wall,
                                             walkup=unit_layout == "walkup", compact=unit_layout == "compact",
                                             ground_use=ground_use)
            if ground_use and not plans:
                raise ValueError(ground_layout.problem(fw, fd, ground_use)
                                 or f"{ground_layout.phrase(ground_use)} at street level needs at least two floors")
        else:
            grid = floor_layout.grid_counts(want)

    walkup = plans[0] is not None and bool(plans[0].get("walkup"))
    if walkup:
        if not plans[0]["units"]:
            raise ValueError(walkup_layout.problem(fw, fd, floors) or "no walk-up fits")
        frame = core = False              # its side walls carry the floors, and its stair is in the plan
    compact = plans[0] is not None and bool(plans[0].get("compact"))
    if compact:
        if not plans[0]["units"]:
            raise ValueError(compact_layout.problem(fw, fd, floors, f2f) or "no compact elevator building fits")
        frame = core = False              # its walls, few columns, stairs and lift are all in the plan

    model, body, _, building = new_project(name)
    if any(grid) or any(p and p["units"] for p in plans):
        ps = ifcopenshell.api.run("pset.add_pset", model, product=building, name="Pset_BuildingCommon")
        ifcopenshell.api.run("pset.edit_pset", model, pset=ps, properties={"OccupancyType": _OCCUPANCY["UNIT"]})
    fac = _ElementFactory(model, body, f2f, col=float(mem.get("column_m", 0.6)),
                          beam_w=float(mem.get("beam_width_m", 0.4)),
                          beam_d=float(mem.get("beam_depth_m", 0.6)))

    columns: list = []
    if frame:
        side = max(col_schedule, default=fac.col)
        if plans[0] is not None:
            layout = frame_layout.plan_frame(fw, fd, plans, bay=bay, side=side)
            columns = frame_layout.column_boxes(layout, side)
        else:
            w, d, cx, cy = _open_core(fw, fd, lat_core)
            t = (core_wall or 0.2) / 2
            layout = frame_layout.grid_frame(fw, fd, bay, side, (cx - w / 2 - t, cy - d / 2 - t, cx + w / 2 + t,
                                                                cy + d / 2 + t) if core else None)
    if rooms and plans[0] is not None:
        # `add_rooms` mutates each plan and hands the same dict back, so the ground floor keeps its
        # shop, lobby and stockroom, and the doors `plan_frame` just slid keep their new positions.
        plans = [room_layout.add_rooms(p, columns) for p in plans]
    # A shop needs a 3 m ceiling and the services above it, so its storey is taller than a bedroom's
    # and everything above it sits that much higher. `_ElementFactory.f2f` is read at call time by
    # every element, so the walls, glass, columns and shafts of THIS storey take the ground height
    # and the floors above take the residential one.
    ground_f2f = (plans[0]["f2f"] if plans[0] is not None and plans[0].get("ground_use") else f2f)
    elevations = [0.0 if i == 0 else ground_f2f + (i - 1) * f2f for i in range(floors)]
    roof = floors * f2f + ground_f2f - f2f
    storeys = []
    fac.stubs = not systems
    for i in range(floors):
        elev = elevations[i]
        fac.f2f = ground_f2f if i == 0 else f2f
        storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey",
                                      name=f"Level {i + 1}")
        storeys.append(storey)
        storey.Elevation = elev
        ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=building)
        _floor_spaces(fac, storey, elev, i, fw, fd, grid[i], plans[i])
        # renderable floor plate (IfcSlab) so the massing is visible in the viewer
        if i or not foundation:
            fac.add_slab(storey, elev, f"Level {i + 1} plate", fw, fd, slab_t)
        else:
            _foundation(fac, storey, foundation, fw, fd)
        if frame and not steel:
            # taper: pick this storey's column side from the schedule (base floor = index 0), clamp
            # to the last entry for any floors beyond the schedule length
            col_side = col_schedule[min(i, len(col_schedule) - 1)] if col_schedule else None
            # on a foundation the first floor is a slab on the ground: no beams there, and a set under the roof instead
            _floor_frame(fac, storey, elev, layout, col_side, beams=bool(i or not foundation))
        if envelope:
            _floor_envelope(fac, storey, elev, fw, fd, wwr, plans[i])
        if walkup:
            _floor_walkup(fac, storey, elev, i, fd, plans[i])
        if compact:
            _floor_compact(fac, storey, elev, i, fd, plans[i], col_schedule[min(i, len(col_schedule) - 1)] if col_schedule else None)
        if core:
            _floor_core(fac, storey, elev, i, fw, fd, bay, lat_core, core_wall, plans[i], max(col_schedule, default=fac.col))
    if foundation:
        for beam in layout["beams"] if frame and not steel else ():
            fac.add_beam(storey, roof, *beam)
        _roof(fac, storey, roof, fw, fd, slab_t, foundation)
    if parking:
        _parking_storey(model, fac, building, fw, fd, int(parking), parcel_polygon)
    from . import material_layers, materials
    materials.apply_palette(model)               # real IFC materials + surface colours (M1)
    material_layers.apply_layer_sets(model)      # Revit-style layered assemblies on walls/slabs/roofs (M3)
    if steel:
        from . import steel_ifc
        steel_ifc.write(model, body, storeys, steel, erection)
    if systems:                                  # after the palette: each system has a colour of its own
        _systems(model, body, storeys, systems)
    stamp_conformance(model, name)   # units + header the implementer agreements expect
    model.write(out_path)
    return out_path


def generate_blank_ifc(out_path: str, name: str = "New Model", storeys: int = 3,
                       storey_height: float = 3.5, ground_size: float = 30.0) -> str:
    """A **blank authoring model** — the from-scratch starting point for the in-browser modeler.
    Writes a minimal valid IFC4: project/site/building, `storeys` levels spaced `storey_height` apart
    (the datum you draw against), and a single thin **ground-reference slab** at level 0 so the viewer
    has a visible ground plane + scale to place geometry on. No walls/columns/spaces — the user authors
    everything from here via the edit recipes (add_wall, add_column, add_family, …). Returns the path."""
    import ifcopenshell.api
    import numpy as np

    from . import ifc_loader

    storeys = max(1, int(storeys))
    storey_height = max(2.0, float(storey_height))

    model, body, _, building = new_project(name)

    storey_objs = []
    for i in range(storeys):
        s = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey",
                                 name=f"Level {i + 1}")
        s.Elevation = round(i * storey_height, 3)
        ifcopenshell.api.run("aggregate.assign_object", model, products=[s], relating_object=building)
        storey_objs.append(s)

    # a thin ground-reference slab at level 0 — a visible datum/ground plane to draw on (deletable)
    slab = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSlab",
                                name="Ground reference", predefined_type="BASESLAB")
    # GROUND-DATUM. Declare it non-physical AT CREATION. Until this line the datum was an ordinary
    # IfcSlab to every reader, and `ifc_loader.physical_elements` yielded it as the building's only
    # element on a blank project: `energy.envelope_areas` counted the same 30x30 m plane as BOTH the
    # roof and the ground floor (900 m2 each), `qto.measure` reported 45 m3 of concrete and 900 m2
    # of slab before anybody drew anything, and COBie handed the owner a Component row for "Ground
    # reference" awaiting a serial number and a warranty date.
    #
    # `PredefinedType` CANNOT carry this. BASESLAB is also the right type for a real slab-on-grade,
    # so a rule keyed on it would exclude real ground floors -- *the marker has to say what the thing
    # IS FOR, and no existing field says that.* `ObjectType` is free text in IFC4 and is already
    # used that way two files over, where `energy.envelope_areas` reads FOUNDATIONWALL and ROOFDECK
    # off it to decide what encloses a heated room.
    slab.ObjectType = ifc_loader.DATUM_OBJECT_TYPE
    m = np.eye(4); m[2, 3] = -0.05
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=slab, matrix=m)
    rep = ifcopenshell.api.run("geometry.add_profile_representation", model, context=body,
                               profile=rect_profile(model, float(ground_size), float(ground_size)),
                               depth=0.05)
    ifcopenshell.api.run("geometry.assign_representation", model, product=slab, representation=rep)
    ifcopenshell.api.run("spatial.assign_container", model, products=[slab], relating_structure=storey_objs[0])

    from . import materials
    materials.apply_palette(model)               # so the ground slab renders shaded, not flat grey
    stamp_conformance(model, name)   # units + header the implementer agreements expect
    model.write(out_path)
    return out_path


def dome_metrics(radius: float, efficiency: float = 0.85, avg_unit_m2: float = 0) -> dict[str, Any]:
    """Program metrics for a monolithic / earth dome house (a hemisphere of `radius` m)."""
    import math
    fa = math.pi * radius * radius
    return {"floors": 1, "footprint_m2": round(fa, 1), "plate_w": round(2 * radius, 2),
            "plate_d": round(2 * radius, 2), "floor_to_floor": round(radius, 2),
            "building_height_m": round(radius, 1), "buildable_gfa_m2": round(fa, 1),
            "buildable_gfa_sf": round(fa * M2_TO_SF), "net_sellable_m2": round(fa * efficiency, 1),
            "units": 1, "binding_constraint": "dome", "shape": "dome", "radius_m": radius}


def generate_dome_ifc(out_path: str, name: str = "Earth Dome House", radius: float = 8.0,
                      thickness: float = 0.3, segs: int = 32, rings: int = 14) -> str:
    """Write an IFC4 monolithic/earth dome: a hemispherical shell (IfcRoof as a triangulated face
    set) on a circular floor slab, with an interior IfcSpace carrying the floor area. Renders in the
    viewer (tessellation) and feeds budget/QTO/furnish like any other model."""
    import ifcopenshell.api
    import numpy as np

    model, body, _, building = new_project(name)
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Ground floor")
    ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=building)

    def circle_profile(r):
        pos = model.create_entity("IfcAxis2Placement2D",
                                  Location=model.create_entity("IfcCartesianPoint", (0.0, 0.0)),
                                  RefDirection=model.create_entity("IfcDirection", (1.0, 0.0)))
        return model.create_entity("IfcCircleProfileDef", ProfileType="AREA", Position=pos, Radius=float(r))

    def place(el, z=0.0):
        m = np.eye(4); m[2, 3] = z
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=el, matrix=m)

    # --- hemispherical shell as a triangulated face set (the dome roof) ---
    coords, faces = [], []
    for ri in range(rings + 1):
        phi = (math.pi / 2) * (ri / rings)          # 0 at apex → π/2 at base
        z, rad = radius * math.cos(phi), radius * math.sin(phi)
        for s in range(segs):
            th = 2 * math.pi * s / segs
            coords.append([round(rad * math.cos(th), 4), round(rad * math.sin(th), 4), round(z, 4)])
    for ri in range(rings):
        for s in range(segs):
            a = ri * segs + s + 1; b = ri * segs + (s + 1) % segs + 1
            c = (ri + 1) * segs + s + 1; d = (ri + 1) * segs + (s + 1) % segs + 1
            faces.append([a, c, d]); faces.append([a, d, b])     # 1-based, CCW
    plist = model.create_entity("IfcCartesianPointList3D", CoordList=coords)
    tfs = model.create_entity("IfcTriangulatedFaceSet", Coordinates=plist, CoordIndex=faces, Closed=False)
    shell_rep = model.create_entity("IfcShapeRepresentation", ContextOfItems=body,
                                    RepresentationIdentifier="Body", RepresentationType="Tessellation", Items=[tfs])
    roof = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcRoof", name="Dome shell")
    place(roof)
    roof.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[shell_rep])
    ifcopenshell.api.run("spatial.assign_container", model, products=[roof], relating_structure=storey)
    ps = ifcopenshell.api.run("pset.add_pset", model, product=roof, name="Pset_RoofCommon")
    ifcopenshell.api.run("pset.edit_pset", model, pset=ps, properties={"IsExternal": True})

    # --- circular floor slab ---
    slab = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSlab", name="Floor slab", predefined_type="BASESLAB")
    place(slab, -0.2)
    srep = ifcopenshell.api.run("geometry.add_profile_representation", model, context=body,
                                profile=circle_profile(radius), depth=0.2)
    ifcopenshell.api.run("geometry.assign_representation", model, product=slab, representation=srep)
    ifcopenshell.api.run("spatial.assign_container", model, products=[slab], relating_structure=storey)

    # --- interior space (carries the floor area) ---
    space = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSpace", name="Interior")
    space.LongName = "Dome interior"
    place(space)
    rep = ifcopenshell.api.run("geometry.add_profile_representation", model, context=body,
                               profile=circle_profile(radius * 0.97), depth=max(2.4, radius * 0.85))
    ifcopenshell.api.run("geometry.assign_representation", model, product=space, representation=rep)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[space], relating_object=storey)
    area = round(math.pi * radius * radius, 2)
    qto = ifcopenshell.api.run("pset.add_qto", model, product=space, name="Qto_SpaceBaseQuantities")
    ifcopenshell.api.run("pset.edit_qto", model, qto=qto,
                         properties={"NetFloorArea": area, "GrossFloorArea": area})
    from . import material_layers, materials
    materials.apply_palette(model)               # real IFC materials + surface colours (M1)
    material_layers.apply_layer_sets(model)      # Revit-style layered assemblies on walls/slabs/roofs (M3)
    stamp_conformance(model, name)   # units + header the implementer agreements expect
    model.write(out_path)
    return out_path

"""Subsea generator for Massing: a multi-sphere research submarine and a seabed station.

Drop-in companion to services/data/src/aec_data. Reuses Massing's project scaffold, body context,
storey/pset helpers and edit recipes, and adds what the AEC generators lack: round solids on any
axis (spheres, trunks, domes, ducts), placed on a rigid transform so a vessel can be moored.
Extrusions stay parametric; round goods are watertight tessellations. Units: metres, tonnes, MPa.
"""
import math, uuid
import numpy as np
import manifold3d
import ifcopenshell, ifcopenshell.api
from aec_data import ifc_scaffold, edit
from aec_data.edit_core import _body_context
import ifcopenshell.guid
from . import naval, services
from .naval import pressure, sphere_stress, cyl_stress, hull_r, crown_area, flank_area
api = ifcopenshell.api.run
G = 9.81

# ---------- engineering lives in naval.py ----------
SUB = dict(name="Ondine", depth=6000, ri=2.8, t=.18, pitch=7.4, crew=12, mat="Ti-6Al-4V", trunk_r=.6, trunk_t=.12,
           battery_mwh=20, pod_y=6.6, pod_z=-1.8, seat=-5.75, seal_r=.85)
STA = dict(name="Benthos Station", depth=4000, ri=4.0, t=.20, ring=15.0, z=11.0, crew=16, mat="HY-100 steel",
           trunk_r=.8, trunk_t=.12, dock_x=30.0, dock_ri=3.0, dock_t=.15, seat=16.5)

# ---------- geometry ----------
def nrm(v): v = np.array(v, float); return v / np.linalg.norm(v)
def basis(z, x=None):
    z = nrm(z)
    if x is None: x = (1, 0, 0) if abs(z[0]) < .9 else (0, 1, 0)
    x = np.array(x, float); x = nrm(x - z * (x @ z)); return x, np.cross(z, x), z
def segs(r): return 10 if r < .35 else 20 if r < 1.3 else 36 if r < 3.5 else 48
def man(mesh): return manifold3d.Manifold(manifold3d.Mesh(np.asarray(mesh[1], np.float32), np.asarray(mesh[2], np.uint32)))
def unman(M): q = M.to_mesh(); return ("mesh", np.asarray(q.vert_properties, float)[:, :3], np.asarray(q.tri_verts, int))
def lathe(rh, o, d, ang=360., start=None):
    """Closed (r,h) polygon swept about axis d through o, counter-clockwise from `start`."""
    d = nrm(d); u = np.array(start if start is not None else ((0, 0, 1) if abs(d[2]) < .9 else (1, 0, 0)), float); u = nrm(u - d * (u @ d)); v = np.cross(d, u)
    P = [(max(float(r), 0), float(h)) for r, h in rh]; area = sum(P[i-1][0]*P[i][1] - P[i][0]*P[i-1][1] for i in range(len(P)))
    if area < 0: P = P[::-1]
    CS = manifold3d.CrossSection([np.array(P, float)]); M = manifold3d.Manifold.revolve(CS, segs(max(p[0] for p in P)), ang)   # about local z, x = radius
    _, V, F = unman(M); W = np.outer(V[:, 0], u) + np.outer(V[:, 1], v) + np.outer(V[:, 2], d) + np.array(o, float); return ("mesh", W, F)
def ext_mesh(e):
    _, prof, o, d, L, x = e; X, Y, Z = basis(d, x)
    if prof[0] == "circ":
        n = segs(prof[1]); ring = lambda r: np.array([(r*math.cos(2*math.pi*i/n), r*math.sin(2*math.pi*i/n)) for i in range(n)]); C = manifold3d.CrossSection([ring(prof[1])])
        if prof[2]: C = C - manifold3d.CrossSection([ring(prof[1] - prof[2])])
    else:
        P = np.array(prof[1], float); ar = np.sum(P[:, 0]*np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1)*P[:, 1]); C = manifold3d.CrossSection([P if ar > 0 else P[::-1]])
    _, V, F = unman(manifold3d.Manifold.extrude(C, float(L))); return ("mesh", V @ np.array([X, Y, Z]) + np.array(o, float), F)
as_mesh = lambda q: q if q[0] == "mesh" else ext_mesh(q)

class Kit:
    """Extrusions are written as native IfcExtrudedAreaSolid. Round goods are written as watertight
    IfcTriangulatedFaceSet, as Massing's own dome generator does, because web-ifc 0.0.77 (the viewer
    and .frag converter) draws nothing for IfcRevolvedAreaSolid. Real dimensions travel in the pset."""
    def __init__(s, model, T=np.eye(4)):
        s.ti = False; s.m, s.T, s.body, s.storey, s.pfx, s.phase, s.pfx2 = model, T, _body_context(model), None, "", 0, ""; s.els, s.many, s.levels = {}, {}, None
    def pt(s, *c): return s.m.create_entity("IfcCartesianPoint", tuple(round(float(x), 5) for x in c))
    def dr(s, *c): return s.m.create_entity("IfcDirection", tuple(float(x) for x in c))
    def prof(s, pts): return ("poly", [tuple(p) for p in pts])
    def circ(s, r, t=None): return ("circ", r, t)
    def ext(s, prof, o, d, L, x=None): return ("ext", prof, np.array(o, float), nrm(d), float(L), x)
    def rev(s, rh, o, d, ang=360., start=None): return lathe(rh, o, d, ang, start)
    def cut(s, a, *bs):
        A = man(as_mesh(a))
        for b in bs: A = A - man(as_mesh(b))
        return unman(A)
    def box(s, c, w, d, h, x=(1, 0, 0)):           # c = centre of base
        return s.ext(s.prof([(-w/2, -d/2), (w/2, -d/2), (w/2, d/2), (-w/2, d/2)]), c, (0, 0, 1), h, x)
    def tube(s, a, b, r, t=None):
        a, b = np.array(a, float), np.array(b, float); return s.ext(s.circ(r, t), a, b - a, np.linalg.norm(b - a))
    def ball(s, c, r, n=12):
        A = [math.pi * i / n - math.pi / 2 for i in range(n + 1)]
        return s.rev([(r * math.cos(a) if 0 < i < n else 0, r * math.sin(a)) for i, a in enumerate(A)], c, (0, 0, 1))
    def shell(s, c, ri, t, ports=()):
        """Spherical shell with radial bores: ports = [(direction, radius)]."""
        c = np.array(c, float); A = man(s.ball(c, ri + t, 28)) - man(s.ball(c, ri, 28))
        for d, r in ports: A = A - man(ext_mesh(s.ext(s.circ(r), c + nrm(d) * ri * .6, d, ri * .4 + t + .6)))
        return unman(A)
    def emit(s, q, dz):
        off = np.array((0, 0, dz)) if np.isscalar(dz) else dz
        if q[0] == "mesh":
            V = np.round(q[1] + off, 4); pl = s.m.create_entity("IfcCartesianPointList3D", V.tolist())
            return s.m.create_entity("IfcTriangulatedFaceSet", Coordinates=pl, Closed=True, CoordIndex=(q[2] + 1).tolist())
        _, prof, o, d, L, x = q; X, Y, Z = basis(d, x)
        if prof[0] == "circ":
            pos = s.m.create_entity("IfcAxis2Placement2D", s.pt(0, 0), s.dr(1, 0))
            P = s.m.create_entity("IfcCircleHollowProfileDef", "AREA", None, pos, prof[1], prof[2]) if prof[2] else s.m.create_entity("IfcCircleProfileDef", "AREA", None, pos, prof[1])
        else:
            v = [s.pt(*p) for p in prof[1]]; P = s.m.create_entity("IfcArbitraryClosedProfileDef", "AREA", None, s.m.create_entity("IfcPolyline", v + [v[0]]))
        return s.m.create_entity("IfcExtrudedAreaSolid", P, s.m.create_entity("IfcAxis2Placement3D", s.pt(*(o + off)), s.dr(*Z), s.dr(*X)), s.dr(0, 0, 1), L)
    def add(s, cls, name, solids, tag, desc=None, predef=None, system=None, at=None, zdir=None, xdir=None, **props):
        solids = solids if isinstance(solids, list) else [solids]
        el = api("root.create_entity", s.m, ifc_class=cls, name=s.pfx + name)
        if at is not None and s.levels: s.storey = s.levels[0] if (s.T @ np.r_[np.array(at, float), 1.])[2] < s.levels[2] else s.levels[1]      # services belong to the deck they serve
        if at is None:                                              # everything else sits at its own middle, on its own level
            B = np.vstack([as_mesh(q)[1] for q in solids]); mid = (B.min(0) + B.max(0)) / 2; at = (round(mid[0], 3), round(mid[1], 3), s.storey.Elevation - s.T[2, 3])
        if predef: el.PredefinedType = predef
        if desc: el.Description = desc
        at = np.array(at, float); F = np.eye(4); F[:3, 3] = at; dz = -at        # placed at its own joint, so tools that read placements find it
        if zdir is not None: X, Y, Z = basis(zdir, xdir); F[:3, 0], F[:3, 1], F[:3, 2] = X, Y, Z; q = solids[0]; solids = [("ext", q[1], np.zeros(3), np.array((0, 0, 1.)), q[4], (1, 0, 0))]; dz = 0
        M = s.T @ F
        api("geometry.edit_object_placement", s.m, product=el, matrix=M)
        s.els[name] = el; s.many.setdefault(name, []).append(el)
        tess = any(q[0] == "mesh" for q in solids)
        if tess: solids = [as_mesh(q) for q in solids]
        rep = s.m.create_entity("IfcShapeRepresentation", s.body, "Body", "Tessellation" if tess else "SweptSolid", [s.emit(q, dz) for q in solids])
        api("geometry.assign_representation", s.m, product=el, representation=rep)
        if cls == "IfcSpace": api("aggregate.assign_object", s.m, products=[el], relating_object=s.storey)
        else: api("spatial.assign_container", s.m, products=[el], relating_structure=s.storey)
        dress(s.m, el, rep, tag)
        ps = api("pset.add_pset", s.m, product=el, name="Massing_Subsea")
        api("pset.edit_pset", s.m, pset=ps, properties={"Group": tag, "Phase": s.phase, **({"System": system} if system else {}), **props})
        if cls != "IfcSpace": material(s.m, el, props.get("Material") or MATERIAL.get(tag) or ("Ti-6Al-4V" if s.ti else "HY-100 steel"))
        if system and el.is_a("IfcDistributionElement"): s.enrol(el, system)
        return el
    def enrol(s, el, system):
        sy = next((x for x in s.m.by_type("IfcDistributionSystem") if x.Name == s.pfx2 + system), None)
        if sy is None:
            sy = api("system.add_system", s.m, ifc_class="IfcDistributionSystem"); sy.Name = s.pfx2 + system
            sy.PredefinedType = services.SYS.get(system) or ("ELECTRICAL" if "Power" in system else "CHILLEDWATER" if "Cooling" in system else "GAS" if "Oxygen" in system else "DATA" if "Data" in system else "DOMESTICCOLDWATER")
        api("system.assign_system", s.m, products=[el], system=sy)
    def space(s, name, c, r, h, number, use, occ=0):
        el = s.add("IfcSpace", name, s.ext(s.circ(r), c, (0, 0, 1), h), "space"); el.LongName = number
        q = api("pset.add_qto", s.m, product=el, name="Qto_SpaceBaseQuantities")
        api("pset.edit_qto", s.m, qto=q, properties={"NetFloorArea": round(math.pi*r*r, 1), "NetVolume": round(math.pi*r*r*h, 1), "Height": h})
        p = api("pset.add_pset", s.m, product=el, name="Pset_SpaceCommon"); api("pset.edit_pset", s.m, pset=p, properties={"Reference": use})
        g = next((v for a, v in (("berth", "R-2"), ("Berth", "R-2"), ("ess", "A-2"), ("edical", "I-2"), ("lock", "S-1"), ("tores", "S-1"), ("store", "S-1"), ("Supply", "S-1"), ("plant", "F-1"), ("Machinery", "F-1"), ("Workshop", "F-1")) if a in name), "B")
        p = api("pset.add_pset", s.m, product=el, name="Pset_SpaceOccupancyRequirements"); api("pset.edit_pset", s.m, pset=p, properties={"OccupancyType": f"{g} (nearest IBC group, for reference)", **({"OccupancyNumber": float(occ)} if occ else {})})

COLOR = dict(pressure="b9c7c4", collar="8b9d9c", hatch="f2c14e", dock="f2c14e", fairing_port="ff6a3d", fairing_starboard="ff6a3d", pods="f4efe2", trim="dfe7e2", frame="5e7c80", foot="486367", foam="f3dfae", battery="7cc36a",
    power="8ddc6f", powerb="d58cf0", reactor="e7e2d2", core="ff4f3a", te="ffa24d", raft="8ddc6f", cool="52b7ff", supply_o2="ffffff", supply_w="4a8fe0", data="9aa8ff", plant="9ed0b5", fitout="cfa878", deck="7d9493", rov="d8dc57", arm="e3b23c",
    ballast="9c5a3c", light="fff6cf", glass="9fe6ff", rotor="39484a", escape="ffd23f", guard="2f3b3d", shield="bfeaf5", sonar="1f5f8b", seabed="6f8a84", space="d9e8e1")
COLOR.update(services.COLOR)
MATERIAL = dict(air="Aluminum", ret="Aluminum", cw="Copper-nickel", hw="Copper-nickel", waste="Stainless steel 316L", mist="Stainless steel 316L", chw="Copper-nickel", o2="Monel 400", alarm="Fire-rated cable and ABS", ea="Copper, low-smoke jacket", eb="Copper, low-smoke jacket", lamp="Aluminum", fixture="Stainless steel 316L", ahu="Aluminum",
    foam="Syntactic foam, 0.68 t/m3", glass="Cast acrylic", shield="Polycarbonate", fairing_port="Glass and carbon composite", fairing_starboard="Glass and carbon composite", pods="Glass and carbon composite", battery="Lithium-ion cells in oil",
    ballast="Cast iron", foot="Structural steel S355", frame="Structural steel S355", guard="Ti-6Al-4V", seabed="Abyssal clay")
_cache = {}
def dress(m, el, rep, tag):
    """Every element gets a named material and a surface colour, so other viewers do not show it grey."""
    if tag == "space": return
    c = _cache.setdefault(id(m), {})
    if tag not in c:
        h = COLOR.get(tag, "aaaaaa"); rgb = [int(h[i:i+2], 16)/255 for i in (0, 2, 4)]; st = api("style.add_style", m, name="Ondine " + tag)
        api("style.add_surface_style", m, style=st, ifc_class="IfcSurfaceStyleShading", attributes={"SurfaceColour": dict(Name=None, Red=rgb[0], Green=rgb[1], Blue=rgb[2]), "Transparency": .6 if tag in ("glass", "shield") else 0.}); c[tag] = st
    api("style.assign_representation_styles", m, shape_representation=rep, styles=[c[tag]]); el.Tag = tag if hasattr(el, "Tag") else None
def material(m, el, name):
    c = _cache.setdefault(id(m), {}); key = "mat:" + name
    if key not in c: c[key] = api("material.add_material", m, name=name)
    api("material.assign_material", m, products=[el], material=c[key])
def settle_ids(m):
    """Same element, same GlobalId on every build and in every file it appears in."""
    n = {}
    for e in sorted(m.by_type("IfcRoot"), key=lambda e: e.id()):
        own = ""
        if e.is_a("IfcElement") or e.is_a("IfcSpatialElement"):
            r = e
            for _ in range(6):
                up = [x.RelatingStructure for x in getattr(r, "ContainedInStructure", ()) or ()] + [x.RelatingObject for x in getattr(r, "Decomposes", ()) or ()]
                if not up or r.is_a("IfcBuilding"): break
                r = up[0]
            own = r.Name or ""
        k_ = f"{own}|{e.is_a()}|{getattr(e, 'Name', None) or ''}"; n[k_] = n.get(k_, 0) + 1
        e.GlobalId = ifcopenshell.guid.compress(uuid.uuid5(uuid.UUID("6f1d2c3a-0d5e-4c6b-9a57-0f4a11de6000"), f"{k_}|{n[k_]}").hex)
def save(m, path, title, settle=True):
    for r in m.by_type("IfcRelationship"):                          # sets come out of the API in hash order
        for f in ("RelatedElements", "RelatedObjects"):
            v = getattr(r, f, None)
            if v and len(v) > 1: setattr(r, f, sorted(v, key=lambda e: e.id()))
    for u in m.by_type("IfcUnitAssignment"): u.Units = sorted(u.Units, key=lambda e: e.id())
    for t, f in (("IfcCartesianPoint", "Coordinates"), ("IfcDirection", "DirectionRatios"), ("IfcExtrudedAreaSolid", "Depth"), ("IfcCircleProfileDef", "Radius"), ("IfcCircleHollowProfileDef", "WallThickness")):
        for e in m.by_type(t):                                          # processors disagree in the last digit, so stop at a billionth of a meter
            v = getattr(e, f); w = tuple(round(x, 9) + 0. for x in v) if isinstance(v, tuple) else round(v, 9)
            if w != v: setattr(e, f, w)
    if settle: settle_ids(m)
    h = m.header if hasattr(m, "header") else m.wrapped_data.header
    h.file_name.name = path.split("/")[-1]; h.file_name.time_stamp = "2026-12-28T00:00:00"; h.file_description.description = ("ViewDefinition [ReferenceView_V1.2]", title); m.write(path)
def new_project(name):
    m, body, site, bldg = ifc_scaffold.new_project(name)
    deg = api("unit.add_conversion_based_unit", m, name="degree")   # scaffold leaves plane angle unset (= radians)
    m.by_type("IfcUnitAssignment")[0].Units = list(m.by_type("IfcUnitAssignment")[0].Units) + [deg]
    return m, site, bldg
def storey(m, bldg, name, z):
    st = api("root.create_entity", m, ifc_class="IfcBuildingStorey", name=name); st.Elevation = float(z)
    M = np.eye(4); M[2, 3] = z; api("geometry.edit_object_placement", m, product=st, matrix=M)
    api("aggregate.assign_object", m, products=[st], relating_object=bldg); return st

def ladder(k, x, y, z0, z1, d=(0, 1), name="Ladder"):
    """Rails and rungs facing d; 350 mm wide."""
    e = np.array((-d[1], d[0], 0)) * .16; c = np.array((x, y, 0)); u = np.array((0, 0, 1)); nr = max(1, int((z1 - z0) / .3))
    k.add("IfcMember", name, [k.tube(c+e*q+u*z0, c+e*q+u*z1, .02) for q in (1, -1)] + [k.tube(c-e+u*(z0+.15+i*.3), c+e+u*(z0+.15+i*.3), .013) for i in range(nr) if z0+.15+i*.3 < z1], "fitout")
def duct(k, name, o, d, R, L, tag, hub=.28, blades=7):
    o, d = np.array(o, float), np.array(d, float); d /= np.linalg.norm(d)
    foil = [(R, 0), (R*1.10, .10*L), (R*1.12, .3*L), (R*1.05, L), (R*1.0, L), (R*.98, .4*L)]
    k.add("IfcFan", name + " duct", k.rev(foil, o, d), tag, "Ducted, magnetically coupled, oil-compensated motor")
    u = np.array((0, 0, 1.)) if abs(d[2]) < .9 else np.array((1., 0, 0)); v = np.cross(d, u); bl = []
    for i in range(blades):
        a = 2 * math.pi * i / blades; e = u * math.cos(a) + v * math.sin(a); tq = np.cross(d, e); ch = d * .8 + tq * .6
        bl.append(k.ext(k.prof([(-.16*R, -.02), (.16*R, -.02), (.16*R, .02), (-.16*R, .02)]), o + d * L * .5 + e * hub * R * .8, e, R * (.96 - hub * .8), ch))
    bl.append(k.rev([(0, 0), (hub*R, .15*L), (hub*R, .7*L), (0, 1.15*L)], o, d))
    k.add("IfcFan", name + " rotor", bl, "rotor")

# ---------- submarine: +x bow, +z up, origin on the sphere axis amidships ----------
SUB_ROOMS = [("Observation and piloting", "Bow sphere, five acrylic viewports"), ("Command and sonar", "Navigation, sonar, vehicle control"),
    ("Wet lab and life support A", "Sample transfer; first scrubber and oxygen set"), ("Docking lock and refuge", "Belly hatch; bus tie; emergency battery"),
    ("Galley and mess", "12 seats in two sittings"), ("Berthing", "12 bunks"), ("Machinery and life support B", "Unattended when closed up; second scrubber and oxygen set")]

def build_sub(m, bldg, T=np.eye(4), z0=0.0):
    S = SUB; k = Kit(m, T); k.phase = 9; k.pfx2 = "Ondine "; k.ti = True; k.storey = storey(m, bldg, "Submarine deck", z0 - 1.0); ri, t = S["ri"], S["t"]; ro = ri + t
    P = pressure(S["depth"]); X = [S["pitch"] * (3 - i) for i in range(7)]; tr = S["trunk_r"]; tw = tr + S["trunk_t"]
    view = [(1, 0, -.10), (.82, .55, -.12), (.82, -.55, -.12), (.80, .28, -.62), (.80, -.28, -.62)]
    zt_ = -math.sqrt(ro**2 - tr**2) + .02
    slabs, holes = [], {i: [] for i in range(7)}
    for i, x in enumerate(X):
        ports = []
        if i > 0: ports.append(((1, 0, 0), tr))
        if i < 6: ports.append(((-1, 0, 0), tr))
        if i == 0: ports += [(v, .20) for v in view]
        if i == 3: ports.append(((0, 0, -1), tr))
        k.add("IfcTank", f"Sphere {i+1} pressure hull: {SUB_ROOMS[i][0]}", k.shell((x, 0, 0), ri, t, ports), "pressure", SUB_ROOMS[i][1], "PRESSUREVESSEL",
              Material=S["mat"], InsideDiameter_m=2*ri, Wall_mm=t*1000, DesignDepth_m=float(S["depth"]), DesignPressure_MPa=round(P, 1),
              BoreStress_MPa=round(sphere_stress(P, ri, t), 0), YieldFactor=round(828/sphere_stress(P, ri, t), 2))
        rd = math.sqrt(ri**2 - 1) - .06
        slab = k.ext(k.circ(rd), (x, 0, -1.08), (0, 0, 1), .08)
        if i == 3:
            slab = k.cut(slab, k.ext(k.circ(.55), (x, 0, -1.2), (0, 0, 1), .4)); h = k.add("IfcDoor", "Deck hatch cover", k.ext(k.circ(.54), (x, 0, -1.07), (0, 0, 1), .06), "hatch"); h.OverallWidth = 1.1; h.OverallHeight = 1.1
        slabs.append(slab)
        k.add("IfcFurniture", f"Emergency air locker {i+1}", k.box((x + (-1.9 if i == 0 else 1.95), -1.0, -1.0), .4, .5, .8), "fitout", "Four days of oxygen candles and carbon dioxide absorbent")
        k.space(SUB_ROOMS[i][0], (x, 0, -1.0), rd, 2.0, f"S{i+1}", SUB_ROOMS[i][1], [2, 4, 3, 2, 6, 12, 1][i])
    for v in view:
        d = np.array(v) / np.linalg.norm(v); c = np.array((X[0], 0, 0))
        k.add("IfcWindow", "Conical acrylic viewport", k.rev([(0, 0), (.10, 0), (.20, .20), (0, .20)], c + d * (ri - .01), d), "glass", "Cone-frustum acrylic, seats tighter with depth")
        k.add("IfcMember", "Viewport seat ring", k.rev([(.205, 0), (.36, -.02), (.33, .10), (.215, .10)], c + d * (ro - .03), d), "collar")
    for i in range(6):
        a, b = X[i] - math.sqrt(ro**2 - tr**2) + .02, X[i+1] + math.sqrt(ro**2 - tr**2) - .02
        k.add("IfcTank", f"Trunk {i+1}-{i+2}", k.tube((a, 0, 0), (b, 0, 0), tr + S["trunk_t"], S["trunk_t"]), "pressure", "Crew passage between spheres", "PRESSUREVESSEL", Material=S["mat"])
        for q, e in ((a, -1), (b, 1)):
            k.add("IfcMember", "Trunk collar", k.rev([(tw, -.12), (tr+.42, -.12), (tr+.30, .16), (tw, .22)], (q, 0, 0), (e, 0, 0)), "collar", "Bore reinforcement")
            h = k.add("IfcDoor", "Pressure hatch", k.ext(k.circ(tr - .01), (q + e * .25, 0, 0), (e, 0, 0), .11), "hatch"); h.OverallWidth = 2*tr; h.OverallHeight = 2*tr
    def guard(nm, o, ax, R_, bars=3, d=.035, rings=()):
        o = np.array(o, float); u, v, w = basis(ax); sol = [k.rev([(R_-.05, -.03), (R_, -.03), (R_, .03), (R_-.05, .03)], o, ax)]
        for i in range(bars): e = u*math.cos(math.pi*i/bars) + v*math.sin(math.pi*i/bars); sol.append(k.tube(o-e*(R_-.02), o+e*(R_-.02), d/2))
        for f in rings: sol.append(k.rev([(R_*f-.03, -.02), (R_*f, -.02), (R_*f, .02), (R_*f-.03, .02)], o, ax))
        k.add("IfcMember", nm, sol, "guard", "Keeps animals, hands and nets out of the blades")
    def rotor(nm, o, ax):
        o = np.array(o, float); u, v, w = basis(ax); bl = [k.rev([(0, 0), (.13, 0), (.13, .24), (0, .24)], o, ax)]
        for i in range(4): e = u*math.cos(math.pi/2*i) + v*math.sin(math.pi/2*i); bl.append(k.ext(k.prof([(-.09, -.012), (.09, -.012), (.09, .012), (-.09, .012)]), o+w*.12+e*.1, e, .34, w*.8+np.cross(w, e)*.6))
        k.add("IfcFan", nm, bl, "rotor")
    def arc_bar(q):
        """One bar of the bow cage, running fore and aft over the bow sphere at clock angle q."""
        e = np.array((0, math.cos(q), math.sin(q))); c = np.array((X[0], 0, 0)); P_ = [c + 3.42*(np.array((math.cos(a), 0, 0)) + e*math.sin(a)) for a in np.linspace(.42, 1.02, 6)]
        return [k.tube(a, b, .0225) for a, b in zip(P_, P_[1:])]
    ladder(k, -.42, 0, zt_ - .05, -1.12, (1, 0)); ladder(k, -.42, 0, S["seat"] + 1.02, zt_ - .42, (1, 0))
    # interior fit-out
    fur = lambda n, *b: k.add("IfcFurniture", n, [k.box(*q) for q in b], "fitout")
    D = -1.0
    fur("Pilot seats and console", ((X[0]+.9, .75, D), .6, .6, 1.0), ((X[0]+.9, -.75, D), .6, .6, 1.0), ((X[0]+1.6, 0, D), .4, 2.2, .75))
    fur("Command consoles", ((X[1], 2.0, D), 2.4, .6, 1.2), ((X[1], -2.0, D), 2.4, .6, 1.2), ((X[1]+1.25, .95, D), .6, .7, .85))
    fur("Lab benches", ((X[2], 1.95, D), 2.6, .7, .9), ((X[2], -1.95, D), 2.6, .7, .9))
    fur("Docking bench and suit lockers", ((X[3], 2.05, D), 2.0, .6, 1.8), ((X[3], -2.05, D), 2.0, .5, .45))
    fur("Galley and mess table", ((X[4], 1.9, D), 2.8, .7, .9), ((X[4], -1.4, D), 2.2, .8, .72))
    fur("Bunks", *[((X[5]+sx, sy, D + .25 + .62*lv), 1.85, .68, .12) for sx in (-.95, .95) for sy in (1.45, -1.45) for lv in range(3)])
    fur("Life-support racks", ((X[6], 1.9, D), 2.6, .7, 1.7), ((X[6], -1.9, D), 2.6, .7, 1.7))
    # free-flooding fairing as port and starboard halves, open at the bow
    xs = [23.7, 22.5, 21, 19, 17, 15, 12, 6, 0, -7, -14, -17, -20, -23, -26, -29, -32, -35, -38]
    prof = [(hull_r(x), x) for x in xs] + [(hull_r(x) - .06, x) for x in xs[::-1]]
    skirt_cut = lambda: k.ext(k.circ(1.25), (0, 0, -3.4), (0, 0, -1), 3)
    VT = [(x, y) for x in (18.5, -18.5) for y in (2.5, -2.5)]; LT = [11.1, -11.1]
    bores = [k.tube((x, y, -5.5), (x, y, 5.5), .5) for x, y in VT] + [k.tube((x, -5.5, 2.3), (x, 5.5, 2.3), .5) for x in LT]
    for nm, st in (("port", (0, 0, -1)), ("starboard", (0, 0, 1))):
        k.add("IfcCovering", f"Outer fairing, {nm}", k.cut(k.rev(prof, (0, 0, 0), (1, 0, 0), 180, st), skirt_cut(), *bores), "fairing_" + nm, "Free-flooding composite skin on titanium frames; carries no pressure", "CLADDING")
    k.add("IfcMember", "Bow collar", k.rev([(3.0, 23.5), (3.2, 23.5), (3.2, 23.85), (3.0, 23.85)], (0, 0, 0), (1, 0, 0)), "trim")
    for x in (20.0, 13.0, 3.7, -3.7, -13.0, -20.6, -27.5):
        r = hull_r(x) - .08; k.add("IfcMember", "Ring frame", k.rev([(r-.22, -.05), (r, -.05), (r, .05), (r-.22, .05)], (x, 0, 0), (1, 0, 0)), "frame")
    # buoyancy crown: circular segment above the spheres
    R, zc = 4.70, 3.05; a = math.acos(zc / R); seg = [(R*math.sin(q), R*math.cos(q)) for q in np.linspace(-a, a, 21)]
    for j, x in enumerate((naval.FOAM_X-14.2, naval.FOAM_X-4.6, naval.FOAM_X+5.0)):
        k.add("IfcBuildingElementProxy", f"Syntactic foam block {j+1}", k.ext(k.prof(seg), (x, 0, 0), (1, 0, 0), 9.2, (0, 1, 0)), "foam", "Glass-microsphere foam, 0.68 t/m3", Volume_m3=round(crown_area()*9.2, 1))
    fl = [(math.sqrt(4.7**2 - z*z), z) for z in np.linspace(-1.0, 3.0, 10)] + [(3.08, 3.0), (3.08, -1.0)]
    for sy, nm in ((1, "port"), (-1, "starboard")):
        k.add("IfcBuildingElementProxy", f"Flank foam, {nm}", k.ext(k.prof([(y*sy, z) for y, z in fl]), (-9.5, 0, 0), (1, 0, 0), 19.0, (0, 1, 0)), "foam", "Buys the buoyancy that pays for the heavier drop ballast", Volume_m3=round(flank_area()*19.0, 1))
    # external service racks: A to port, B to starboard, nothing passes through a hatch
    rack = [("Power", "power", "IfcCableSegment", .10, 3.75, -1.55), ("Cooling water", "cool", "IfcPipeSegment", .11, 3.65, -1.95), ("Oxygen", "supply_o2", "IfcPipeSegment", .07, 3.5, -2.3)]
    for sy, L in ((1, "A"), (-1, "B")):
        for nm, tag, cls, r, y, z in rack:
            sysn = f"{nm} {L}"; sol = [k.tube((18.6, sy*y, z), (-22.2, sy*y, z), r)]
            for x in X:
                p = np.array((min(x, 18.6), sy*y, z)); q = np.array((x, 0, 0)) + services.sub_port(X.index(x), nm, sy, ro)
                sol.append(k.tube(p, q, r*.7))
            k.add(cls, f"{nm} header {L}", sol, tag, "Outside the spheres; one hull penetrator per sphere", system=sysn)
        for x in (12.5, -14.5):
            k.add("IfcHeatExchanger", f"Keel cooler {L}", [k.tube((x-2.2, sy*(1.1+.28*i), -4.35+.10*i), (x+2.2, sy*(1.1+.28*i), -4.35+.10*i), .06) for i in range(6)], "cool", "Closed fresh-water loop rejects heat outside; no seawater pipe enters a crewed sphere", system=f"Cooling water {L}")
    for i, L in ((2, "A"), (6, "B")): k.add("IfcUnitaryEquipment", f"Scrubber and oxygen set {L}", [k.box((X[i]-1.75, .95, D), .6, .8, 1.5)], "plant", "Regenerative amine scrubber, CO and hydrogen burner, oxygen control", system=f"Oxygen {L}")
    k.add("IfcElectricDistributionBoard", "Bus tie and emergency battery", [k.box((X[3]-1.75, .95, D), .6, .8, 1.5), k.box((X[3]-1.75, -.95, D), .6, .8, 1.5)], "plant", "Normally open tie between A and B", system="Power A")
    for x in (17.0, -17.0):          # bottoming wheels, shown retracted
        k.add("IfcBuildingElementProxy", "Bottoming wheels", [k.tube((x, sy*.9 - .2, -hull_r(x)+.35), (x, sy*.9 + .2, -hull_r(x)+.35), .6) for sy in (1, -1)], "arm", "Extend to hold the hull off the seabed while the arms work")
    # dorsal fin
    foil = lambda L, th: [(L*(.5-u), s_*th*(2.97*math.sqrt(u)-1.26*u-3.516*u*u+2.843*u**3-1.036*u**4)/2) for s_, us in ((1, np.linspace(0, 1, 14)), (-1, np.linspace(1, 0, 14)[1:-1])) for u in us]
    k.add("IfcBuildingElementProxy", "Dorsal fin", k.ext(k.prof(foil(9, 1.5)), (4, 0, 4.85), (0, 0, 1), 1.9), "pods", "Rescue buoy, acoustic modem, satellite mast")
    k.add("IfcCommunicationsAppliance", "Mast and beacon, folded", [k.box((3, 0, 6.76), 2.4, .22, .16)], "trim", "Folds flush into the fin so a line cannot catch it")
    for sy, sz in ((1, 1), (1, -1), (-1, 1), (-1, -1)):      # X-tail
        d = np.array((0, sy, sz)) / math.sqrt(2); k.add("IfcBuildingElementProxy", "Stern plane", k.ext(k.prof(foil(3.6, .42)), np.array((-33, 0, 0)) + d * 2.0, d, 3.4), "pods")
    duct(k, "Main propulsor", (-38.0, 0, 0), (-1, 0, 0), 1.75, 1.9, "trim")
    # battery pods
    for sy, nm in ((1, "port"), (-1, "starboard")):
        y, z = S["pod_y"] * sy, S["pod_z"]; q = [(1.5*math.sqrt(max(0, 1-((u-14)/4)**2)) if u > 14 else 1.5 if u > -11 else 1.5-1.0*((-11-u)/5)**1.6, u) for u in (18, 17.6, 16.8, 15.5, 14, 0, -11, -12.5, -14, -16)]
        skin = [(0, 18)] + q[1:] + [(0, -16)]; inner = [(max(r - .05, 0), min(max(u, -15.95), 17.95)) for r, u in skin]
        k.add("IfcCovering", f"Battery pod shell, {nm}", k.cut(k.rev(skin, (0, y, z), (1, 0, 0)), k.rev(inner, (0, y, z), (1, 0, 0))), "pods", "Flooded, smooth, also the inductive charging face")
        k.add("IfcElectricFlowStorageDevice", f"Battery string, {nm}", [k.tube((naval.BATT_X-6.98+2*i, y, z), (naval.BATT_X-5.03+2*i, y, z), .85) for i in range(7)], "battery", "Oil-compensated lithium-ion; whole pod can be jettisoned", "BATTERY", system="Power A" if sy > 0 else "Power B", Capacity_MWh=S["battery_mwh"]/2)
        for x in (8, -7): k.add("IfcMember", "Pod pylon", k.ext(k.prof(foil(3.2, .5)), (x, sy*4.6, -1.65), (0, sy, 0), .9, (1, 0, 0)), "pods")
        k.add("IfcBuildingElementProxy", f"Vectoring vanes, {nm}", [k.box((-17.35, y, z-.035), .5, 1.7, .07), k.ext(k.prof([(-.25, -.035), (.25, -.035), (.25, .035), (-.25, .035)]), (-17.35, y, z-.85), (0, 0, 1), .75)], "trim", "Turn the pod jets up, down or sideways")
        guard(f"Pod thruster guard, {nm}", (-15.85, y, z), (1, 0, 0), .95)
        duct(k, f"Pod thruster, {nm}", (-16, y, z), (-1, 0, 0), .95, 1.0, "trim", blades=5)
    for n_, (x, y) in enumerate(VT):
        h = math.sqrt(hull_r(x)**2 - y*y); k.add("IfcFan", "Vertical thruster tunnel", k.tube((x, y, -h+.25), (x, y, h-.25), .5, .04), "trim"); rotor("Vertical thruster rotor", (x, y, -.12), (0, 0, 1))
        for sg in (1, -1): guard("Tunnel grille", (x, y, sg*(h-.22)), (0, 0, 1), .46, bars=3, d=.03)
    for x in LT:
        h = math.sqrt(25 - 2.3**2); k.add("IfcFan", "Lateral thruster tunnel", k.tube((x, -h+.1, 2.3), (x, h-.1, 2.3), .5, .04), "trim"); rotor("Lateral thruster rotor", (x, -.12, 2.3), (0, 1, 0))
        for sg in (1, -1): guard("Tunnel grille", (x, sg*(h-.12), 2.3), (0, 1, 0), .46, bars=3, d=.03)
    guard("Main propulsor guard", (-37.8, 0, 0), (1, 0, 0), 1.74, bars=5, d=.045, rings=(.62,)); guard("Main propulsor aft guard", (-40.35, 0, 0), (-1, 0, 0), 1.74, bars=5, d=.045, rings=(.62,))
    k.add("IfcBuildingElementProxy", "Shaft line cutter", k.rev([(.5, -.05), (.62, 0), (.5, .05)], (-37.7, 0, 0), (1, 0, 0)), "guard", "Cuts net or rope before it winds on")
    for v in view:                                   # clear sacrificial shield standing off each window
        d = np.array(v)/np.linalg.norm(v); c = np.array((X[0], 0, 0)); k.add("IfcPlate", "Window strike shield", k.rev([(0, 0), (.33, 0), (.33, .06), (0, .06)], c + d*(ro+.12), d), "shield", "60 mm polycarbonate, flooded behind, replaced after a hit")
    k.add("IfcMember", "Bow guard", [seg for q in (.35, .95, 2.19, 2.79) for seg in arc_bar(q)], "guard", "45 mm titanium bars take a fish strike and shed nets", BarEnergy_kJ=round(naval.guard_bar(), 1))
    for sy in (1, -1): k.add("IfcSensor", "Flank sonar", k.box((0, sy*4.93, .6), 20, .1, .9), "sonar", "Sees boats, nets and large animals early")
    k.add("IfcSensor", "Chin sonar", k.ball((20.4, 0, -3.45), .42), "sonar", "Obstacle avoidance ahead")
    # work systems
    for i, x in enumerate((11.1, -11.1)):
        k.add("IfcBuildingElementProxy", f"ROV garage {i+1}", [k.box((x, 0, -4.55), 2.6, 1.5, .85)], "rov", "Tethered vehicle, through-hull launch")
    for sy in (1, -1):
        p0, p1, p2, p3 = (22.3, sy*2.75, -2.2), (24.6, sy*2.7, -3.1), (26.2, sy*1.9, -2.6), (27.0, sy*1.5, -2.9)
        k.add("IfcBuildingElementProxy", "Manipulator arm", [k.tube(p0, p1, .13), k.ball(p1, .2, 8), k.tube(p1, p2, .11), k.ball(p2, .17, 8), k.tube(p2, p3, .08), k.box((27.1, sy*1.5, -3.0), .3, .22, .2)], "arm", "Seven-function hydraulic")
    k.add("IfcBuildingElementProxy", "Sample basket", [k.box((25.2, 0, -3.5), 1.6, 2.4, .08), k.box((26.0, 0, -3.42), .06, 2.4, .3), k.box((25.2, 1.2, -3.42), 1.6, .06, .3), k.box((25.2, -1.2, -3.42), 1.6, .06, .3), k.tube((24.6, 0, -3.45), (22.4, 0, -3.3), .12)], "arm")
    k.add("IfcLightFixture", "Flood lights", [k.rev([(0, 0), (.09, 0), (.10, .25), (0, .25)], (23.60, 3.10*math.sin(q), 3.10*math.cos(q)), (1, 0, 0)) for q in np.linspace(-1.2, 1.2, 6)], "light")
    for sx in (6.6, -6.6): k.add("IfcTank", "Emergency drop ballast", k.box((sx, 0, -hull_r(sx) + .4), 2.4, 2.1, .77), "ballast", "Cast iron, 28 t each; magnets let go if power fails, or by hand from inside")
    # belly mating trunk
    zt, zb = -math.sqrt(ro**2 - tr**2) + .02, S["seat"]
    k.add("IfcTank", "Mating trunk", k.tube((0, 0, zt), (0, 0, zb + .3), tw, S["trunk_t"]), "pressure", "Vertical access, two hatches", "PRESSUREVESSEL", Material=S["mat"])
    k.add("IfcMember", "Mating skirt", k.rev([(tr, zb+.32), (tw, zb+.75), (.95, zb+.32), (.95, zb), (.80, zb), (.80, zb+.2), (tr, zb+.24)], (0, 0, 0), (0, 0, 1)), "dock", "Seals on the station seat; seawater pressure clamps it", SealRadius_m=S["seal_r"])
    for zz in (zt - .35, zb + .85):
        h = k.add("IfcDoor", "Lock hatch", k.ext(k.circ(tr - .01), (0, 0, zz), (0, 0, 1), .11), "hatch"); h.OverallWidth = 2*tr; h.OverallHeight = 2*tr
    services.submarine(k, X, holes)
    for i, x in enumerate(X): k.add("IfcSlab", f"Deck {i+1}", k.cut(slabs[i], *[k.ext(k.circ(r), (x+a, b, -1.3), (0, 0, 1), .5) for a, b, r in holes[i]]), "deck", predef="FLOOR")
    return k
# ---------- station: seabed at z = 0 ----------
MODS = [("Hub", "Command and communications", "Life support plant A"), ("R1", "Dock lobby and stores", "Supply manifold"), ("R2", "Wet lab", "Pressurised aquaria"),
        ("R3", "Geochemistry lab", "Core store"), ("R4", "Workshop and cargo receiving", "Life support plant B"), ("R5", "Cabins, ten berths", "Cabins, six berths"), ("R6", "Mess and galley", "Medical bay")]
def build_station(m, bldg):
    S = STA; k = Kit(m); Z = S["z"]; ri, t = S["ri"], S["t"]; ro = ri + t; tr = S["trunk_r"]; P = pressure(S["depth"])
    k.pfx2 = "Station "; s0 = storey(m, bldg, "Seabed", 0.0); s1 = storey(m, bldg, "Lower deck", Z - 3.0); s2 = storey(m, bldg, "Main deck", Z - .85); s3 = storey(m, bldg, "Docking level", S["seat"])
    C = [np.array((0, 0, Z))] + [np.array((S["ring"]*math.cos(a), S["ring"]*math.sin(a), Z)) for a in [math.pi/3*i for i in range(6)]]
    D1, D2 = np.array((S["dock_x"], 0, Z)), np.array((-S["dock_x"], 0, Z)); up = np.array((0, 0, 1.)); dri, dt = S["dock_ri"], S["dock_t"]
    links = [(0, i) for i in range(1, 7)] + [(i, i % 6 + 1) for i in range(1, 7)]; ports = {i: [] for i in range(7)}
    for a, b in links: ports[a].append((C[b]-C[a], tr)); ports[b].append((C[a]-C[b], tr))
    ports[1].append((D1-C[1], tr)); ports[4].append((D2-C[4], tr)); pods = (2, 4, 6)
    for i in pods: ports[i].append((up, .5))
    slabs, holes = [], {(i, l): [] for i in range(7) for l in "AB"}; k.storey = s2
    for i, c in enumerate(C):
        n, a, b = MODS[i]; k.phase = 2 if i == 0 else 3 if i in (1, 4) else 4
        k.add("IfcTank", f"{n} pressure sphere: {a}", k.shell(c, ri, t, ports[i]), "pressure", f"{a} over {b.lower()}", "PRESSUREVESSEL", Material=S["mat"], InsideDiameter_m=2*ri, Wall_mm=t*1000,
              DesignDepth_m=float(S["depth"]), DesignPressure_MPa=round(P, 1), BoreStress_MPa=round(sphere_stress(P, ri, t), 0), YieldFactor=round(690/sphere_stress(P, ri, t), 2))
        for z, st, nm, h, lv in ((-.85, s2, a, 2.6, "A"), (-3.0, s1, b, 2.0, "B")):
            k.storey = st; r = math.sqrt(ri*ri - (z-.1)**2) - .05
            slab = k.ext(k.circ(r), c + up*(z-.1), up, .1)
            if lv == "A": slab = k.cut(slab, k.box(c + np.array((0, -2.2, z-.2)), .8, .8, .4))
            slabs.append((st, f"{n} deck {lv}", slab, (i, lv), c, k.phase, z))
            occ = {"R5A": 10, "R5B": 6}.get(n + lv, 0); k.space(nm, c + up*z, r if lv == "B" else min(r, 3.0), h, n + lv, nm, occ)
        k.storey = s2
        at = [(np.array((2.9*math.cos(a), 2.9*math.sin(a), 0)), (-math.sin(a), math.cos(a), 0)) for a in np.radians((30, 150, 210, 330))]      # doorways sit on the 60 degree lines
        if n == "R5": its = [k.box(c + q + up*(-.85 + .3 + .9*l), 1.9, .8, .14, x) for q, x in at for l in (0, 1)]
        else: its = [k.box(c + q - up*.85, 1.6, .8, .9 if j % 2 else 1.4, x) for j, (q, x) in enumerate(at)]
        k.add("IfcFurniture", f"Emergency air locker {n}", k.box(c + np.array((0, 3.1, -.85)), .7, .5, 1.1), "fitout", "Four days of oxygen candles and carbon dioxide absorbent"); ladder(k, c[0], c[1]-2.45, Z-2.98, Z+.15)
        k.add("IfcFurniture", f"{n} fit-out", its, "fitout")
    k.phase = 5
    def trunk(a, ra, b, rb, nm, r=tr, tt=S["trunk_t"], sto=s2):
        d = (b-a)/np.linalg.norm(b-a); p, q = a + d*(math.sqrt(ra*ra-r*r)-.02), b - d*(math.sqrt(rb*rb-r*r)-.02); k.storey = sto
        k.add("IfcTank", nm, k.tube(p, q, r+tt, tt), "pressure", "Passage trunk, hatch at each end", "PRESSUREVESSEL", Material=S["mat"])
        L = np.linalg.norm(q-p)
        for f in (1/3, 2/3): k.add("IfcMember", "Trunk stiffener", k.rev([(r+tt, -.06), (r+tt+.16, -.06), (r+tt+.16, .06), (r+tt, .06)], p + d*L*f, d), "collar")
        for o, e in ((p, d), (q, -d)):
            k.add("IfcMember", "Bore collar", k.rev([(r+tt, -.15), (r+tt+.5, -.15), (r+tt+.32, .2), (r+tt, .3)], o, e), "collar")
            h = k.add("IfcDoor", "Pressure hatch", k.ext(k.circ(r-.01), o + e*.35, e, .12), "hatch"); h.OverallWidth = 2*r; h.OverallHeight = 2*r
    for a, b in links: trunk(C[a], ro, C[b], ro, f"Trunk {MODS[a][0]}-{MODS[b][0]}")
    dro = dri + dt
    for D, i, nm, use in ((D1, 1, "Dock 1", "Submarine transfer lock"), (D2, 4, "Dock 2", "Cargo transfer lock")):
        k.storey = s2
        k.add("IfcTank", f"{nm} pressure sphere", k.shell(D, dri, dt, [(C[i]-D, tr), (up, .6)]), "pressure", use, "PRESSUREVESSEL", Material=S["mat"], InsideDiameter_m=2*dri, Wall_mm=dt*1000,
              DesignDepth_m=float(S["depth"]), BoreStress_MPa=round(sphere_stress(P, dri, dt), 0), YieldFactor=round(690/sphere_stress(P, dri, dt), 2))
        r = math.sqrt(dri**2-.72)-.06; k.add("IfcSlab", f"{nm} deck", k.ext(k.circ(r), D+up*-.95, up, .1), "deck", predef="FLOOR"); k.space(use, D+up*-.85, 2.3, 2.3, nm.replace("Dock ", "D"), use)
        trunk(C[i], ro, D, dro, f"Trunk {MODS[i][0]}-{nm}")
        k.storey = s3; z0 = Z + math.sqrt(dro**2-.36) - .02; e_ = 1 if D[0] > 0 else -1; ladder(k, D[0]+.42*e_, 0, Z-.84, z0+.08, (1, 0)); ladder(k, D[0]+.42*e_, 0, z0+.25, S["seat"]-.55, (1, 0)); k.add("IfcTank", f"{nm} riser", k.tube((D[0], 0, z0), (D[0], 0, S["seat"]-.3), .7, .1), "pressure", "Vertical lock with ladder", "PRESSUREVESSEL")
        k.add("IfcMember", f"{nm} mating seat", k.rev([(.6, -.32), (.7, -.75), (1.15, -.32), (1.15, 0), (.6, 0)], (D[0], 0, S["seat"]), up), "dock", "Machined seat, common gauge for submarine, cargo and rescue vehicles")
        for zz in (z0+.12, S["seat"]-.5):
            h = k.add("IfcDoor", "Lock hatch", k.ext(k.circ(.59), (D[0], 0, zz), up, .11), "hatch"); h.OverallWidth = 1.2; h.OverallHeight = 1.2
    # escape pods
    k.phase = 7
    k.storey = s3
    for i in pods:
        c = C[i]; z1 = Z + ro + 2.35
        k.add("IfcTank", f"Pod trunk {MODS[i][0]}", k.tube((c[0], c[1], Z+ro-.05), (c[0], c[1], z1-1.4), .6, .1), "pressure", None, "PRESSUREVESSEL")
        k.add("IfcTank", f"Escape pod {MODS[i][0]}", k.shell((c[0], c[1], z1), 1.35, .10, [(-up, .5)]), "escape", "Buoyant ascent sphere, eight people", "PRESSUREVESSEL", Material="Ti-6Al-4V", People=8)
        for zz in (Z+ro+.05, z1-1.33):
            h = k.add("IfcDoor", "Escape hatch", k.ext(k.circ(.49 if zz > Z+ro+.5 else .59), (c[0], c[1], zz), up, .09), "hatch"); h.OverallWidth = 1.0; h.OverallHeight = 1.0
        k.add("IfcBuildingElementProxy", "Pod foam collar", k.rev([(1.5, -.45), (2.1, -.45), (2.1, .45), (1.5, .45)], (c[0], c[1], z1), up), "foam")
    # foundations
    k.phase = 1
    k.storey = s0
    def feet(c, r, R, zc, sph):
        k.storey = s0; k.add("IfcMember", "Sphere saddle ring", k.rev([(R-.25, -.3), (R+.35, -.3), (R+.35, .3), (R-.05, .3)], (c[0], c[1], zc), up), "frame")
        for j in range(3):
            a = math.atan2(c[1], c[0]) + math.pi/3 + j*2*math.pi/3 if sph else j*2*math.pi/3 + math.pi/3
            q = np.array((c[0]+R*math.cos(a), c[1]+R*math.sin(a), 0)); f = np.array((c[0]+(R+.9)*math.cos(a), c[1]+(R+.9)*math.sin(a), 0))
            k.add("IfcColumn", "Raking leg", k.tube(f+up*.5, q+up*(zc-.25), .32, .05), "frame")
            k.add("IfcFooting", "Suction caisson and mudmat", [k.ext(k.circ(1.3), f, up, .5), k.tube(f, f-up*4, 1.1, .05)], "foot", "Pumped into the clay, reversible", "CAISSON_FOUNDATION")
    for c in C: feet(c, ri, 3.35, Z - 2.75, True)
    for D in (D1, D2): feet(D, dri, 2.5, Z - 2.1, True)
    for i in range(1, 7):
        a, b = C[i], C[i % 6 + 1]; d = (b-a)/np.linalg.norm(b-a); k.add("IfcBeam", "Base ring brace", k.tube(a*np.array((1,1,0)) + d*3.4 + up*(Z-2.75), b*np.array((1,1,0)) - d*3.4 + up*(Z-2.75), .22, .03), "frame")
    # submarine cradle
    k.phase = 7
    zk = S["seat"] - SUB["seat"] - 5.0; X0 = S["dock_x"]
    for y in (13, -11):
        k.storey = s3; sad = [(5.12*math.sin(q), -5.12*math.cos(q)) for q in np.linspace(-.62, .62, 13)]; sad += [(5.75*math.sin(q), -5.75*math.cos(q)) for q in np.linspace(.62, -.62, 13)]
        k.add("IfcMember", "Hull saddle", k.ext(k.prof(sad), (X0, y+.6, zk+5), (0, -1, 0), 1.2, (1, 0, 0)), "dock", "Elastomer-faced guide and support")
        k.storey = s0
        for sx in (-1, 1):
            f, h = np.array((X0+sx*5.2, y, .5)), np.array((X0+sx*2.9, y, zk-.05)); k.add("IfcColumn", "Cradle leg", k.tube(f, h, .4, .06), "frame"); k.add("IfcFooting", "Cradle caisson", [k.ext(k.circ(1.4), f-up*.5, up, .5), k.tube(f-up*.5, f-up*4.5, 1.2, .05)], "foot", None, "CAISSON_FOUNDATION")
        k.add("IfcBeam", "Cradle tie", k.tube((X0-4.1, y, 8.5), (X0+4.1, y, 8.5), .25, .04), "frame")
    k.storey = s3
    pz = S["seat"] - SUB["seat"] + SUB["pod_z"]
    for sx in (-1, 1):
        k.add("IfcElectricDistributionBoard", "Inductive charging pad", [k.box((X0+sx*6.6, 3.0, pz-2.1), 1.6, 5.0, .45), k.tube((X0+sx*6.6, 3, .4), (X0+sx*6.6, 3, pz-2.1), .3, .04)], "power", "Wet-side, contactless, 250 kW each", Power_kW=250)
        k.storey = s0; k.add("IfcFooting", "Pad caisson", k.ext(k.circ(1.0), (X0+sx*6.6, 3, 0), up, .4), "foot", None, "CAISSON_FOUNDATION"); k.storey = s3
    # cargo lander on dock 2
    k.phase = 8
    q = np.array((D2[0], 0, S["seat"])); k.add("IfcTank", "Cargo lander", k.shell(q+up*2.1, 1.5, .11, [(-up, .6)]), "escape", "Uncrewed free-fall freight sphere from a surface ship", "PRESSUREVESSEL", Payload_t=6.0)
    h = k.add("IfcDoor", "Lander hatch", k.ext(k.circ(.59), q+up*.68, up, .1), "hatch"); h.OverallWidth = 1.2; h.OverallHeight = 1.2
    k.add("IfcMember", "Lander skirt", k.rev([(.6, 0), (.95, 0), (.95, .35), (.7, .75), (.6, .75)], q, up), "dock")
    k.add("IfcBuildingElementProxy", "Lander foam and frame", [k.rev([(1.75, 1.5), (2.4, 1.5), (2.4, 2.9), (1.75, 2.9)], q, up)] + [k.tube(q+np.array((2.1*math.cos(a), 2.1*math.sin(a), 1.5)), q+np.array((2.1*math.cos(a), 2.1*math.sin(a), 4.3)), .07) for a in (0, 1.57, 3.14, 4.71)], "foam")
    # yards: stores south, power and data split A north / B south-west
    k.phase = 6; k.storey = s0
    for j in range(6):
        x = -10 + j*4; typ = "Oxygen" if j % 2 == 0 else "Fresh water"; L = "A" if j < 3 else "B"
        P0 = [(0, -4)] + [(1.3*math.cos(a), -2.7+1.3*math.sin(a)) for a in np.linspace(-1.2, 0, 5)] + [(1.3*math.cos(a), 2.7+1.3*math.sin(a)) for a in np.linspace(0, 1.2, 5)] + [(0, 4)]
        k.add("IfcTank", f"{typ} tank {j//2+1}", k.rev(P0, (x, -29, 2.2), (0, 1, 0)), "supply_o2" if j % 2 == 0 else "supply_w", "Pressure-balanced storage", "STORAGE")
        k.add("IfcMember", "Tank skid", [k.box((x, -31, 0), 2.2, .5, 1.3), k.box((x, -27, 0), 2.2, .5, 1.3)], "frame")
    def reactor(L, x, y):
        c = np.array((x, y, 5.0)); rr, rt = 2.6, .13; S_ = f"Power {L}"
        k.add("IfcElectricGenerator", f"Reactor module {L}", k.shell(c, rr, rt), "reactor", "Sealed heat-pipe fission microreactor, 3 MW heat, 1 MW electric; no coolant pumps, sea is the heat sink; lifted out whole at end of life", system=S_, Material=S["mat"], Power_kW=1000, Heat_kW=3000)
        k.add("IfcBuildingElementProxy", f"Core and heat pipes {L}", [k.tube(c+up*-1.5, c+up*.1, .85)] + [k.tube(c+up*.1+np.array((.55*math.cos(q), .55*math.sin(q), 0)), c+up*1.7+np.array((.55*math.cos(q), .55*math.sin(q), 0)), .06) for q in np.linspace(0, 2*math.pi, 13)[:-1]], "core", "Sodium heat pipes move heat by evaporation and capillary return", system=S_)
        k.add("IfcElectricGenerator", f"Turbine-generator {L}", [k.tube(c+np.array((-1.2, 0, 1.75)), c+np.array((1.2, 0, 1.75)), .38)], "plant", "Closed Brayton set, the only moving part", system=S_)
        k.add("IfcElectricGenerator", f"Thermoelectric bypass {L}", [k.box(c+np.array((1.35*math.cos(q), 1.35*math.sin(q), -.6)), .3, .3, 1.0) for q in np.linspace(0, 2*math.pi, 9)[:-1]], "te", "Solid state, no moving parts; carries the life-safety load if the turbine stops", system=S_, Power_kW=60)
        fins = [k.box(c+np.array((3.45*math.cos(q), 3.45*math.sin(q), -1.25)), 1.35, .05, 2.5, (math.cos(q), math.sin(q), 0)) for q in np.linspace(0, 2*math.pi, 25)[:-1]]
        k.add("IfcHeatExchanger", f"Passive sea cooler {L}", fins, "cool", "Natural convection, no pumps, no valves to open", system=f"Cooling water {L}", Area_m2=162)
        k.add("IfcMember", f"Reactor cradle {L}", [k.rev([(2.2, -2.3), (3.0, -2.3), (3.0, -1.7), (2.35, -1.7)], c, up)] + [k.tube((x+2.7*math.cos(q), y+2.7*math.sin(q), 0), (x+2.7*math.cos(q), y+2.7*math.sin(q), 2.9), .22) for q in (.5, 2.07, 3.64, 5.21)], "frame")
        k.add("IfcFooting", f"Reactor caisson {L}", [k.ext(k.circ(4.0), (x, y, 0), up, .35), k.tube((x, y, 0), (x, y, -4), 2.6, .06)], "foot", None, "CAISSON_FOUNDATION")
    reactor("A", 8, 51); reactor("B", -46, -33)
    k.add("IfcCableSegment", "Reactor cable A", k.tube((5, 49, .3), (2.2, 32.5, .3), .16), "power", system="Power A"); k.add("IfcCableSegment", "Reactor cable B", k.tube((-43, -31, .3), (-33, -27.5, .3), .16), "powerb", system="Power B")
    # surface raft tether: wave and solar trickle plus a data link
    tp = np.array((-10, 53, 0)); k.add("IfcFooting", "Raft anchor", k.rev([(0, 0), (2.4, 0), (1.6, 1.4), (0, 1.4)], tp, up), "foot", None, "CAISSON_FOUNDATION")
    k.add("IfcCableSegment", "Surface raft tether", k.tube(tp+up*1.4, tp+up*34, .09), "raft", "First 34 m of a 4,000 m riser to a wave and solar raft; about 60 kW average, plus a data link", system="Power A", Power_kW=60)
    k.add("IfcBuildingElementProxy", "Riser float", k.ball(tp+up*22, 1.0), "foam", "Keeps the tether off the seabed"); k.add("IfcCableSegment", "Raft cable", k.tube((-10, 50.7, .3), (-7, 32.5, .3), .1), "raft", system="Power A")
    # isotope heat sources: beacons and instruments only
    for i, (x, y) in enumerate(((12.5, 20), (-12.5, -20), (-14, 21), (19, -20))): k.add("IfcElectricGenerator", f"Radioisotope unit {i+1}", [k.tube((x, y, .1), (x, y, 1.1), .32)] + [k.box((x+.5*math.cos(q), y+.5*math.sin(q), .2), .4, .03, .8, (math.cos(q), math.sin(q), 0)) for q in np.linspace(0, 2*math.pi, 9)[:-1]], "te", "About 100 W for decades with nothing moving: beacon, leak and atmosphere sensors, acoustic modem", Power_kW=.1)
    for L, x0, y0, sg in (("A", -7, 30, 1), ("B", -40, -25, -1)):
        S_ = f"Power {L}"
        for j in range(2): k.add("IfcElectricFlowStorageDevice", f"Station battery {L}{j+1}", k.box((x0+j*4.2, y0, .3), 3.2, 5, 2.4), "battery", "Oil-compensated, 10 MWh", "BATTERY", system=S_, Capacity_MWh=10)
        k.add("IfcTransformer", f"Switchgear and converter {L}", [k.box((x0+9.2, y0, .3), 4.0, 5, 3.0)], "power", "Carries the whole station alone", system=S_, Power_kW=1000)
        if L == "B": k.add("IfcCableSegment", "Shore cable", [k.tube((x0+9.2, y0-2.5, .5), (x0+13.2, -53, .15), .16)], "powerb", "Optional 10 kV DC backup, routed away from everything on side A", system=S_, Power_kW=1000)
    # unattended compute vessels (sealed, nitrogen filled, passively cooled)
    k.phase = 8
    for L, y in (("A", 41), ("B", 46)):
        ri_c, t_c, hl = 1.2, .17, 4.2; ro_c = ri_c + t_c; A_ = np.linspace(0, math.pi/2, 9)
        outp = [(max(ro_c*math.cos(a), 0), hl+ro_c*math.sin(a)) for a in A_]; inp = [(max(ri_c*math.cos(a), 0), hl+ri_c*math.sin(a)) for a in A_]; outp[-1] = (0, hl+ro_c); inp[-1] = (0, hl+ri_c)
        half = outp + inp[::-1]; full = [(r, -h) for r, h in outp[::-1]] + outp + inp[::-1] + [(r, -h) for r, h in inp]
        k.add("IfcTank", f"Compute vessel {L}", k.rev(full, (-24, y, 2.0), (1, 0, 0)), "data", "Ten racks, sealed in dry nitrogen, swapped whole", "PRESSUREVESSEL", system=f"Data {L}", Material=S["mat"], BoreStress_MPa=round(cyl_stress(P, ri_c, t_c), 0), IT_kW=100)
        k.add("IfcElectricAppliance", f"Racks {L}", [k.box((-24-3.4+i*.75, y, 1.05), .6, 1.0, 1.9) for i in range(10)], "plant", "One row, cold side and hot side separated", system=f"Data {L}")
        k.add("IfcHeatExchanger", f"Vessel cooler {L}", [k.tube((-28, y+sx*(1.65+.0*i), 1.1+.32*i), (-20, y+sx*1.65, 1.1+.32*i), .07) for sx in (-1, 1) for i in range(6)], "cool", "Passive, seawater outside only", system=f"Cooling water {L}")
        k.add("IfcMember", "Vessel skid", [k.box((-27, y, 0), .5, 2.6, .75), k.box((-21, y, 0), .5, 2.6, .75)], "frame")
    # Massing's own MEP recipes for the yard lines
    k.phase = 6
    def yard(r, a, b, sz, sysn, tag):
        g = edit.RECIPES[r](m, dict(start=list(a), end=list(b), size=sz, storey="Seabed", system="Station " + sysn)); g = g["guid"] if isinstance(g, dict) else g
        el = m.by_guid(g); el.Name = sysn + " yard line"; dress(m, el, el.Representation.Representations[0], tag); material(m, el, "HY-100 steel" if r == "add_pipe" else "Copper cable, armored"); ps = api("pset.add_pset", m, product=el, name="Massing_Subsea"); api("pset.edit_pset", m, pset=ps, properties={"Group": tag, "Phase": 6, "System": sysn, "AuthoredBy": "Massing recipe " + r})
    for a_ in (("add_pipe", (-10, -24.6), (6, -24.6), .2, "Oxygen A", "supply_o2"), ("add_pipe", (-2, -24.6), (-2, -21.5), .2, "Oxygen A", "supply_o2"), ("add_pipe", (-6, -23.8), (10, -23.8), .2, "Fresh water", "supply_w"), ("add_pipe", (2, -23.8), (2, -21.5), .2, "Fresh water", "supply_w"),
               ("add_wire", (-7, 26.5), (2.2, 26.5), .22, "Power A", "power"), ("add_wire", (0, 26.5), (0, 22), .22, "Power A", "power"), ("add_wire", (-40, -21.5), (-30.8, -21.5), .22, "Power B", "powerb"), ("add_wire", (-32, -21.5), (-18.5, -12), .22, "Power B", "powerb"),
               ("add_wire", (-24, 39), (-24, 28), .16, "Data A", "data"), ("add_wire", (-24, 28), (-10.6, 18.36), .16, "Data A", "data"), ("add_wire", (-29.2, 46), (-31, 46), .16, "Data B", "data"), ("add_wire", (-31, 46), (-31, 18), .16, "Data B", "data"), ("add_wire", (-31, 18), (-18.9, 10.9), .16, "Data B", "data")): yard(*a_)
    for L_, (x, y), T_ in (("A", (-10.6, 18.36), C[3]), ("B", (-18.9, 10.9), C[4])):
        p = np.array((x, y, 10.6)); g_ = T_ + nrm(p - T_)*(ro - .06); k.add("IfcCableSegment", f"Compute cable riser {L_}", [k.tube((x, y, .1), p, .08), k.tube(p, g_, .07)], "data", "Power and data for one compute vessel", system=f"Data {L_}")
    # ring mains: every sphere is fed from both directions on both systems
    k.storey = s1
    ap = lambda R, i, z: np.array((R*math.cos(math.pi/3*i), R*math.sin(math.pi/3*i), z))
    for nm, tag, cls, R_, z, r in (("Power A", "power", "IfcCableSegment", 22.9, 9.2, .11), ("Power B", "powerb", "IfcCableSegment", 22.9, 12.6, .11), ("Oxygen A", "supply_o2", "IfcPipeSegment", 22.9, 8.7, .09), ("Oxygen B", "supply_o2", "IfcPipeSegment", 22.9, 13.1, .09), ("Fresh water", "supply_w", "IfcPipeSegment", 22.9, 13.6, .10)):
        sol = []
        for i in range(6):
            a_, b_ = ap(R_, i-.5, z), ap(R_, i+.5, z); sol.append(k.tube(a_, b_, r)); mid = (a_+b_)/2
            if i in (0, 3): continue
        for i in range(6):
            for sg in (-.22, .22):
                p = ap(R_*.866/math.cos(math.pi/3*sg), i+sg, z); q = C[i+1] + (p-C[i+1])/np.linalg.norm(p-C[i+1])*(ro-.08); sol.append(k.tube(p, q, r*.7))
        k.add(cls, f"{nm} ring main", sol, tag, "Closed loop with isolation either side of each sphere", system=nm)
    for (x, y), tag, nm, z in (((-2, -21.5), "supply_o2", "Oxygen A", 8.7), ((2, -21.5), "supply_w", "Fresh water", 13.6), ((0, 22), "power", "Power A", 9.2), ((-18.5, -12), "powerb", "Power B", 12.6)):
        a0 = math.atan2(y, x); f = 22.9*math.cos(math.pi/6)/math.cos((a0 + math.pi/6) % (math.pi/3) - math.pi/6)
        k.add("IfcCableSegment" if "Power" in nm else "IfcPipeSegment", f"{nm} riser", [k.tube((x, y, .1), (1.03*f*math.cos(a0), 1.03*f*math.sin(a0), z), .11), k.tube((1.03*f*math.cos(a0), 1.03*f*math.sin(a0), z), (f*math.cos(a0), f*math.sin(a0), z), .11)], tag, system=nm)
    # passive seawater coolers, N+1
    k.storey = s0
    for j, a_ in enumerate((math.pi/6*2.0+.52, math.pi/6*8+.52, math.pi/6*4+.52, math.pi/6*10+.52)):
        c = np.array((10.2*math.cos(a_), 10.2*math.sin(a_), 0)); u = np.array((-math.sin(a_), math.cos(a_), 0)); L = "A" if j % 2 == 0 else "B"
        k.add("IfcHeatExchanger", f"Seawater cooler {j+1}", [k.tube(c-u*3+up*(1.2+.35*i), c+u*3+up*(1.2+.35*i), .09) for i in range(10)] + [k.tube(c+u*q+up*0, c+u*q+up*4.8, .14) for q in (-3, 3)], "cool", "Three of four carry the full load; fresh water inside, sea outside", system=f"Cooling water {L}", Area_m2=56)
    k.storey = s1
    for i, L in ((0, "A"), (4, "B")): k.add("IfcUnitaryEquipment", f"Life support plant {L}", [k.box(C[i]+np.array((x, 0, -3.0)), .9, 1.8, 1.7) for x in (-1.2, .2, 1.4)], "plant", "Electrolyser, amine scrubber, burner, dehumidifier; either plant carries everyone", system=f"Oxygen {L}")
    # cargo logistics: landers come down well clear, a crawler makes the last leg
    k.storey = s0; k.phase = 8
    k.add("IfcBuildingElementProxy", "Cargo crawler", [k.box((-43, 0, .9), 6, 3.6, .5)] + [k.box((-43, sy*2.1, .05), 6.4, .9, 1.2) for sy in (1, -1)] + [k.tube((-43+sx*2, sy*1.4, 1.4), (-43+sx*1.2, 0, 5.2), .12) for sx in (1, -1) for sy in (1, -1)] + [k.box((-43, 0, 5.1), 3.2, .5, .5)], "arm", "Carries canisters from the landing zone, which sits outside the drop hazard radius")
    for j in range(4): k.add("IfcBuildingElementProxy", "Cargo canister", k.tube((-52+j*3.2, 9, 0), (-52+j*3.2, 9, 2.6), 1.1), "supply_w", "Standard canister, fits the lock")
    for j in range(6):
        a_ = math.pi/3*j + .1; x, y = 56*math.cos(a_), 56*math.sin(a_)
        k.add("IfcSensor", f"Perimeter sonar post {j+1}", [k.ext(k.circ(.9), (x, y, 0), up, .3), k.tube((x, y, .3), (x, y, 4.2), .09), k.ball((x, y, 4.4), .32)], "sonar", "Listens and watches; warns the crew and any approaching vehicle, does nothing to either", system="Data A" if j % 2 else "Data B")
    # AUV garage, hub mast
    k.storey = s0
    for j in range(3):
        x = 14 + j*4.2; k.add("IfcBuildingElementProxy", f"AUV garage {j+1}", [k.box((x, 44, 0), 3.2, 7, .25), k.box((x-1.5, 44, .25), .15, 7, 2.2), k.box((x+1.5, 44, .25), .15, 7, 2.2), k.box((x, 44, 2.45), 3.2, 7, .15)], "rov", "Resident survey vehicle, wet charging")
        k.add("IfcBuildingElementProxy", f"Survey AUV {j+1}", k.rev([(0, -2.6), (.3, -2.2), (.45, -1.2), (.45, 1.6), (.3, 2.3), (0, 2.6)], (x, 43.5, 1.2), (0, -1, 0)), "pods")
    k.storey = s3; k.add("IfcCommunicationsAppliance", "Acoustic mast", [k.tube((0, 0, Z+ro-.1), (0, 0, Z+ro+9), .18)] + [k.tube((-1.6, 0, Z+ro+h), (1.6, 0, Z+ro+h), .06) for h in (5, 7)] + [k.ball((0, 0, Z+ro+9.2), .4)], "trim")
    k.add("IfcLightFixture", "Mast lights", [k.ball((x, 0, Z+ro+h), .22, 8) for x in (-1.6, 1.6) for h in (5, 7)], "light")
    services.station(k, C, (D1, D2), Z, ro, MODS, (s1, s2), holes); services.link(k)
    for st, nm, slab, h, c, ph, z in slabs: k.storey, k.phase = st, ph; k.add("IfcSlab", nm, k.cut(slab, *[k.ext(k.circ(r), (a, b, c[2]+z-.3), up, .5) for a, b, r in holes[h]]), "deck", predef="FLOOR")
    k.phase = 0; k.storey = s0; k.add("IfcGeographicElement", "Seabed datum", k.ext(k.circ(62), (0, 0, -.4), up, .4), "seabed", "Nominal abyssal clay at 4,000 m", "TERRAIN")
    return k

PHASES = ["Seabed survey", "Suction caissons and legs", "Hub sphere", "Cross-dock spine: R1 and R4", "Rest of the ring", "Trunks and both locks", "Reactors, yards and ring mains", "Escape pods and cradle", "Compute vessels and cargo", "First docking"]
def programme(m):
    from aec_data import fourd_ifc
    from datetime import date, timedelta
    import ifcopenshell.util.element as ue
    by = {}
    for e in m.by_type("IfcElement"):
        ph = ue.get_psets(e).get("Massing_Subsea", {}).get("Phase")
        if ph is not None: by.setdefault(int(ph), []).append(e.GlobalId)
    t, out = date(2032, 4, 1), []
    for i, d in enumerate((20, 45, 20, 30, 45, 60, 75, 40, 40, 10)):
        out.append(dict(id=f"P{i}", name=PHASES[i], start=t.isoformat(), finish=(t+timedelta(d)).isoformat(), task_type="INSTALLATION", guids=by.get(i, []))); t += timedelta(d)
    r = fourd_ifc.write_work_schedule(m, out, name="Notional installation sequence (placeholder dates)")
    for x in m.by_type("IfcTask"): x.IsMilestone = False            # required by IFC4, left empty by the writer
    for x in m.by_type("IfcWorkSchedule"): x.CreationDate = "2026-12-28T00:00:00"; x.StartTime = "2032-04-01T00:00:00"
    return r
def bound(m):
    """Tie each room to the hull and deck around it."""
    import ifcopenshell.util.element as ue
    E = {}
    for e in m.by_type("IfcTank") + m.by_type("IfcSlab"): E.setdefault(e.Name.split(":")[0], e)
    for sp in m.by_type("IfcSpace"):
        n = sp.LongName; sub = ue.get_aggregate(sp).Name == "Submarine deck"
        names = (f"Sphere {n[1]} pressure hull", f"Deck {n[1]}") if sub else (f"Dock {n[1]} pressure sphere", f"Dock {n[1]} deck") if n[0] == "D" else (f"{n[:-1]} pressure sphere", f"{n[:-1]} deck {n[-1]}")
        for q in names: m.create_entity("IfcRelSpaceBoundary", GlobalId=ifcopenshell.guid.new(), Name=f"{n} to {q}", RelatingSpace=sp, RelatedBuildingElement=E[q], PhysicalOrVirtualBoundary="PHYSICAL", InternalOrExternalBoundary="INTERNAL" if "eck" in q else "EXTERNAL")
def type_up(m):
    """One IFC type per kind and size of part, plus run lengths, so schedules and takeoffs work."""
    import re, ifcopenshell.util.element as ue
    sch = ifcopenshell.schema_by_name("IFC4"); T = {}
    for e in m.by_type("IfcElement"):
        n = re.sub(r"^(S\d|Hub|R\d|D\d)[AB]? ", "", e.Name).split(":")[0]; n = re.sub(r"(,? (port|starboard)|(?<=[a-z]) ([AB]|\d(-\d)?|[AB]\d))+$", "", n); n = re.sub(r"^(Station |)?(Sphere|Deck|Trunk|Dock|Hub|R\d) ?\d?(-\d)? ?", lambda q: q[2] + " " if not q[2][0] == "R" else "", n).strip()
        z = ue.get_psets(e).get("Pset_Massing_MEPSizing", {}); size = z.get("NominalSize_mm"); pt = getattr(e, "PredefinedType", None)
        if size: q = api("pset.add_qto", m, product=e, name=f"Qto_{e.is_a()[3:]}BaseQuantities"); api("pset.edit_qto", m, qto=q, properties={"Length": z["Length_m"]})
        T.setdefault((e.is_a() + "Type", n[:1].upper() + n[1:] + (f", {size:.0f} mm" if size else ""), pt), []).append(e)
    for (cls, nm, pt), L in T.items():
        if cls == "IfcTransformerType": continue                    # a misspelling in the IFC4 schema rejects this one
        d = sch.declaration_by_name(cls); kw = {}
        for i, a in enumerate(d.all_attributes()):
            if not a.optional() and a.name() not in ("GlobalId",) and "enumeration" in str(a.type_of_attribute()): kw[a.name()] = "NOTDEFINED"
        if pt and any(a.name() == "PredefinedType" for a in d.all_attributes()): kw["PredefinedType"] = pt
        t = m.create_entity(cls, GlobalId=ifcopenshell.guid.new(), Name=nm, **kw); m.create_entity("IfcRelDefinesByType", GlobalId=ifcopenshell.guid.new(), Name=nm, RelatedObjects=L, RelatingType=t)
    api("project.assign_declaration", m, definitions=m.by_type("IfcTypeObject"), relating_context=m.by_type("IfcProject")[0])
def dock_T():
    T = np.eye(4); T[:3, :3] = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.]]); T[:3, 3] = (STA["dock_x"], 0, STA["seat"] - SUB["seat"]); return T

def make(which):
    if which == "ondine-submarine":
        m, _, bl = new_project("Ondine research submarine"); bl.Name = "Ondine"; build_sub(m, bl)
    elif which == "benthos-station":
        m, _, bl = new_project("Benthos Station"); bl.Name = "Benthos Station"; build_station(m, bl); programme(m)
    else:
        m, site, bl = new_project("Benthos Station with Ondine docked"); bl.Name = "Benthos Station"; build_station(m, bl)
        b2 = api("root.create_entity", m, ifc_class="IfcBuilding", name="Ondine"); api("aggregate.assign_object", m, products=[b2], relating_object=site)
        build_sub(m, b2, dock_T(), STA["seat"] - SUB["seat"]); programme(m)
    bound(m); type_up(m); return m
def systems_only(m):
    """Strip a saved model to its services and rooms, for a trade that wants only its own scope. IDs stay the same."""
    import ifcopenshell.util.element as ue
    for e in m.by_type("IfcElement"):
        if not (e.is_a("IfcDistributionElement") and ue.get_psets(e).get("Massing_Subsea", {}).get("System")): api("root.remove_product", m, product=e)
    return m
SYSTEMS = {"ondine-submarine": ("ondine-systems", "Ondine, services only"), "benthos-station": ("benthos-systems", "Benthos Station, services only")}
MODELS = {"ondine-submarine": "Ondine, 6,000 m research submarine", "benthos-station": "Benthos Station, 4,000 m seabed base", "station-with-submarine-docked": "Station with the submarine docked"}

"""The IFC files themselves: validity, identity, solids, collisions, clearances, and that the geometry matches the sums."""
import collections, itertools, os, re
import ifcopenshell, ifcopenshell.geom as G, ifcopenshell.validate as V, ifcopenshell.util.element as ue
import manifold3d as mf, numpy as np, pytest, trimesh
from ondine import model, naval, services
NAMES = list(model.MODELS); D = os.environ.get("ONDINE_IFC", "docs/ifc")

@pytest.fixture(scope="session")
def files(): return {n: ifcopenshell.open(f"{D}/{n}.ifc") for n in NAMES}
def solids(m):
    st = G.settings(); st.set("use-world-coords", True); st.set("mesher-linear-deflection", .02); it = G.iterator(st, m, 4); it.initialize(); out = []
    while True:
        s = it.get(); e = m.by_guid(s.guid); v = np.array(s.geometry.verts).reshape(-1, 3); f = np.array(s.geometry.faces).reshape(-1, 3)
        t = trimesh.Trimesh(v, f, process=True); M = mf.Manifold(mf.Mesh(np.asarray(t.vertices, np.float32), np.asarray(t.faces, np.uint32)))
        c = ue.get_container(e) or ue.get_aggregate(e); out.append((e.Name, ue.get_psets(e)["Massing_Subsea"]["Group"], t.bounds, M, c.Name == "Submarine deck", e.is_a(), ue.get_psets(e)["Massing_Subsea"].get("System"), e.GlobalId))
        if not it.next(): return out
@pytest.fixture(scope="session")
def docked(files): return solids(files["station-with-submarine-docked"])

@pytest.mark.parametrize("n", NAMES)
def test_schema_valid(files, n):
    l = V.json_logger(); V.validate(files[n], l, express_rules=True); assert l.statements == []
@pytest.mark.parametrize("n", NAMES)
def test_identity(files, n):
    m = files[n]; g = [e.GlobalId for e in m.by_type("IfcRoot")]; assert len(g) == len(set(g))
    for e in m.by_type("IfcElement"): assert ue.get_material(e) and e.Representation and ue.get_container(e)
def test_same_part_same_id_in_every_file(files):
    a, b, c = (set(e.GlobalId for e in files[n].by_type("IfcElement")) for n in NAMES); assert a | b == c and not a & b
def test_rebuild_is_identical(tmp_path):
    p = str(tmp_path / "ondine-submarine.ifc"); model.save(model.make(NAMES[0]), p, model.MODELS[NAMES[0]]); assert open(p).read() == open(f"{D}/{NAMES[0]}.ifc").read()
def test_massing_checks():
    from aec_data import roundtrip, constraints
    for n in NAMES: assert roundtrip.roundtrip_file(f"{D}/{n}.ifc")["fidelity_ok"]; assert constraints.check_file(f"{D}/{n}.ifc")["errors"] == 0
def test_every_part_is_a_closed_solid(docked):
    assert [n for n, g, b, M, *_ in docked if M.is_empty() or M.volume() <= 0] == []

# parts that are welded, bolted, seated or cast into one another on purpose
JOIN = [{"pressure", "collar"}, {"pressure", "dock"}, {"pressure", "frame"}, {"pressure", "hatch"}, {"fairing", "pods"}, {"fairing", "trim"}, {"fairing", "arm"}, {"fairing", "guard"}, {"fairing", "sonar"}, {"fairing", "frame"}, {"fairing", "light"},
        {"pods", "trim"}, {"pods", "frame"}, {"trim", "guard"}, {"trim", "rotor"}, {"frame", "foot"}, {"frame", "supply"}, {"frame", "data"}, {"power", "foot"}, {"power", "foam"}, {"power", "frame"}, {"arm"}, {"collar", "glass"}, {"pressure", "glass"},
        {"pressure", "power"}, {"pressure", "supply"}, {"pressure", "cool"}, {"escape", "dock"}, {"escape", "pressure"}, {"escape", "foam"}, {"light", "trim"}, {"reactor", "frame"}, {"reactor", "cool"}, {"cool"}, {"power"}, {"supply"}, {"collar"}, {"frame"}, {"battery", "power"}, {"guard", "rotor"},
        {"trim", "pressure"}, {"frame", "arm"}, {"deck", "fitout"}, {"deck", "plant"}, {"foam", "frame"}, {"guard"}, {"data", "plant"}, {"core", "plant"}, {"core"}, {"pods"}, {"escape", "hatch"}, {"data", "pressure"}, {"data"}]
kin = lambda g: "fairing" if g.startswith("fairing") else "supply" if g.startswith("supply") else "power" if g in ("powerb", "raft", "power") else g
MEP = set(services.MEP); NOT = ("IfcSpace", "IfcGeographicElement")
def meant(a, b):
    """Service parts that touch other work on purpose, named one by one."""
    n, g = sorted((a, b), key=lambda q: q[1] not in MEP)[:2]; w = g[1]
    if w == "pressure": return bool(re.search(r"hull fitting|ring main|header|feeder", n[0])) and ("sphere" in g[0].lower() or "Sphere" in g[0])        # through a sealed bore
    if w == "fitout": return bool(re.search(r"(sink|cold water pipe|hot water pipe|drain)( bend| branch)?$", n[0])) and "locker" not in g[0]            # set into a bench
    if "Pod feeder" in n[0]: return w in ("pods", "fairing_port", "fairing_starboard")                                                                 # inside the pylon
    return (g[0], n[0]) == ("Tank skid", "Waste holding tank")
def near(S):
    lo, hi = np.array([s[2][0] for s in S]), np.array([s[2][1] for s in S])
    for i in range(len(S)):
        for j in np.where((lo[i+1:] < hi[i]).all(1) & (hi[i+1:] > lo[i]).all(1))[0] + i + 1: yield S[i], S[j]
def clashes(S, joined=frozenset(), limit=.004):
    out = collections.Counter()
    for a, b in near([s for s in S if s[5] not in NOT]):
        mep = {a[1], b[1]} & MEP
        if {kin(a[1]), kin(b[1])} in JOIN and a[4] == b[4]: continue
        if mep and ((a[7], b[7]) in joined or (a[1] in MEP and b[1] in MEP and a[6] == b[6] and a[4] == b[4]) or meant(a, b)): continue
        v = (a[3] ^ b[3]).volume()
        if v > (2e-6 if mep else limit): out[(a[0], b[0])] += round(v, 6)
    return out
def joints(m):
    own = lambda q: q.Nests[0].RelatingObject.GlobalId; P = [(own(r.RelatingPort), own(r.RelatedPort)) for r in m.by_type("IfcRelConnectsPorts")]; return set(P) | {p[::-1] for p in P}
def test_no_unplanned_collisions(docked, files): assert dict(clashes(docked, joints(files["station-with-submarine-docked"]))) == {}
def test_the_collision_test_can_fail(docked, files):
    S = [s for s in docked if s[0] in ("S3 supply duct", "S3 cable tray B")]; moved = [(*s[:2], s[2] + np.array((0, 0, -.25)), s[3].translate((0, 0, -.25)), *s[4:]) if "tray" in s[0] else s for s in S]; assert clashes(moved, joints(files["station-with-submarine-docked"]))
def test_joints_stay_small(docked):
    big = [(a[0], b[0]) for a, b in near([s for s in docked if s[5] not in NOT]) if (a[3] ^ b[3]).volume() > .35 * min(a[3].volume(), b[3].volume()) and min(a[3].volume(), b[3].volume()) > .2]
    assert big == []
def test_submarine_can_come_straight_down_onto_the_dock(docked):
    sub, sta = [s for s in docked if s[4] and s[5] != "IfcSpace"], [s for s in docked if not s[4] and s[5] not in ("IfcSpace", "IfcGeographicElement")]
    sub = [s for s in sub if not (s[1] in MEP and re.match(r"S\d ", s[0]))]; sta = [s for s in sta if not (s[1] in MEP and re.match(r"(Hub|R\d|D\d)[AB]? ", s[0]))]        # parts sealed inside a sphere move with it
    for up in (.3, 1, 2, 4, 8):
        for off in (-.3, .3):
            for a in sub:
                M = a[3].translate((off, 0, up)); lo, hi = a[2] + np.array((off, 0, up))
                for b in sta:
                    if (lo > b[2][1]).any() or (b[2][0] > hi).any(): continue
                    if up < .5 and {a[1], b[1]} == {"dock"}: continue       # the skirt's own guide clearance
                    assert (M ^ b[3]).volume() < .004, (up, off, a[0], b[0])
def test_doorways_and_aisles_are_clear(docked):
    """A person-sized box walks every route from sphere to sphere."""
    st = [s for s in docked if s[1] in ("fitout", "plant", *MEP) and s[2][0][2] < 60]; Z = 11.0; S_ = [np.array((0, 0, Z))] + [np.array((15*np.cos(a), 15*np.sin(a), Z)) for a in np.radians(range(0, 360, 60))]
    walk = [(S_[a], S_[b]) for a, b in naval.LINKS] + [(S_[1], np.array((29.5, 0, Z))), (S_[4], np.array((-29.5, 0, Z)))]; zs = model.STA["seat"] - model.SUB["seat"]
    for a, b, z0, sub in [(a, b, Z - .80, False) for a, b in walk] + [(np.array((30, 22.6, 0)), np.array((30, -23.2, 0)), zs - .95, True)]:
        L = np.linalg.norm((b - a)[:2]); an = np.degrees(np.arctan2(*(b - a)[:2][::-1])); B = mf.Manifold.cube((L, .6, 1.4)).translate((0, -.3, 0)).rotate((0, 0, an)).translate((a[0], a[1], z0))
        assert [s[0] for s in st if s[4] == sub and (s[3] ^ B).volume() > 1e-4] == []
def test_reactors_keep_their_distance(docked):
    crew = [(b[0] + b[1]) / 2 for n, g, b, M, s, c, *_ in docked if c == "IfcSpace"]; hot = [(b[0] + b[1]) / 2 for n, g, b, M, s, c, *_ in docked if n.startswith("Reactor module")]
    assert len(hot) == 2 and min(np.linalg.norm(h - c) for h in hot for c in crew) - 2.7 - 4 > 20
def test_geometry_matches_the_weight_sheet(docked):
    V_ = lambda k, s=True: sum(M.volume() for n, g, b, M, sub, c, *_ in docked if sub == s and re.match(k, n))
    assert V_("Battery string") == pytest.approx(naval.PODS / 2.0, rel=.05); assert V_("Emergency drop") == pytest.approx(naval.BALLAST / 7.2, rel=.03)
    assert V_("Syntactic|Flank foam") == pytest.approx(naval.FOAM_ROOM, rel=.02); assert V_("Sphere . pressure") * 4.43 == pytest.approx(586, rel=.03)
def test_two_ways_out_of_every_ring_sphere(files):
    t = [e.Name for e in files["benthos-station"].by_type("IfcTank") if e.Name.startswith("Trunk ")]; d = collections.Counter(p for n in t for p in re.findall(r"Hub|R\d", n)); assert all(d[k] >= 3 for k in ("Hub", "R1", "R2", "R3", "R4", "R5", "R6"))

# ---------- services ----------
SERV = ["ondine-submarine", "benthos-station"]
@pytest.mark.parametrize("n", SERV)
def test_every_service_is_joined(files, n):
    from aec_data import mep, edit_mep
    c = mep.connectivity(files[n]); assert c["ports_open"] == 0 and c["dangling_count"] == 0; assert edit_mep.auto_connect(ifcopenshell.open(f"{D}/{n}.ifc"))["count"] == 0
@pytest.mark.parametrize("n", SERV)
def test_massing_sizing(files, n):
    from aec_data import mep, mep_sizing as z
    m = files[n]; assert z.sizing_check(m)["failed"] == 0; assert z.pressure_loss(m)["failed"] == 0; assert z.tray_fill(m)["failed"] == 0; assert mep.sprinkler_coverage(m, "ordinary")["adequate"]
def trace(m, start):
    J = collections.defaultdict(set)
    for a, b in joints(m): J[a].add(b)
    seen, st = {start}, [start]
    while st:
        for x in J[st.pop()]: x in seen or (seen.add(x), st.append(x))
    return seen
@pytest.mark.parametrize("n,src", [("ondine-submarine", "Battery string, port"), ("ondine-submarine", "Battery string, starboard"), ("benthos-station", "Reactor module A"), ("benthos-station", "Reactor module B")])
def test_power_reaches_its_board_in_every_sphere(files, n, src):
    m = files[n]; e = next(e for e in m.by_type("IfcElement") if e.Name == src); got = {m.by_guid(g).Name for g in trace(m, e.GlobalId)}; L = "A" if src.endswith((" A", "port")) else "B"
    assert {f"{r} board {L}" for r in ([f"S{i}" for i in range(1, 8)] if n.startswith("ondine") else ["Hub", "D1", "D2"] + [f"R{i}" for i in range(1, 7)])} <= got
def test_every_sphere_has_its_own_safety_set(files):
    for n in SERV:
        N = collections.Counter((re.match(r"(S\d|Hub|R\d|D\d)", e.Name) or [""])[0] + "|" + re.sub(r"^(S\d|Hub|R\d|D\d)[AB]? ", "", e.Name) for e in files[n].by_type("IfcElement"))
        for r in {re.sub("[AB]$", "", s.LongName) for s in files[n].by_type("IfcSpace")}:
            assert N[f"{r}|mist head"] >= 2 and N[f"{r}|smoke detector"] and N[f"{r}|gas sensor (O2, CO2, CO, H2)"] and N[f"{r}|board A"] and N[f"{r}|board B"] and N[f"{r}|light"] >= 2 and N[f"{r}|fire and atmosphere panel"]
def test_nothing_runs_through_a_hatch(docked):
    """Service parts keep out of every passage, trunk to trunk."""
    H = [s for s in docked if s[0] in ("Pressure hatch", "Lock hatch", "Escape hatch")]; assert len(H) > 40
    for h in H: assert [s[0] for s in docked if s[1] in MEP and not ((s[2][0] > h[2][1]).any() or (h[2][0] > s[2][1]).any()) and (s[3] ^ h[3]).volume() > 1e-6] == []
def test_headroom(docked):
    st = [s for s in docked if s[1] in MEP]; zs = model.STA["seat"] - model.SUB["seat"]
    for i in range(7): x = 22.2 - 7.4*i; B = mf.Manifold.cube((.6, 3.5, 2.2), True).translate((30, x, zs - 1 + 1.12)); assert [s[0] for s in st if s[4] and (s[3] ^ B).volume() > 1e-6] == []
    for i in range(7): c = (0, 0) if i == 0 else (15*np.cos(np.pi/3*(i-1)), 15*np.sin(np.pi/3*(i-1))); B = mf.Manifold.cylinder(2.4, 2.0).translate((*c, 10.17)); assert [s[0] for s in st if not s[4] and (s[3] ^ B).volume() > 1e-6] == []
def test_services_only_files_match(files):
    for a, b in model.SYSTEMS.items():
        A, B = ({e.GlobalId for e in ifcopenshell.open(f"{D}/{x}.ifc").by_type("IfcElement")} for x in (a, b[0])); assert B < A and len(B) > 1000

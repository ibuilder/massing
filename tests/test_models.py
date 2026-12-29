"""The IFC files themselves: validity, identity, solids, collisions, clearances, and that the geometry matches the sums."""
import collections, itertools, os, re
import ifcopenshell, ifcopenshell.geom as G, ifcopenshell.validate as V, ifcopenshell.util.element as ue
import manifold3d as mf, numpy as np, pytest, trimesh
from ondine import model, naval
NAMES = list(model.MODELS); D = os.environ.get("ONDINE_IFC", "docs/ifc")

@pytest.fixture(scope="session")
def files(): return {n: ifcopenshell.open(f"{D}/{n}.ifc") for n in NAMES}
def solids(m):
    st = G.settings(); st.set("use-world-coords", True); st.set("mesher-linear-deflection", .02); it = G.iterator(st, m, 4); it.initialize(); out = []
    while True:
        s = it.get(); e = m.by_guid(s.guid); v = np.array(s.geometry.verts).reshape(-1, 3); f = np.array(s.geometry.faces).reshape(-1, 3)
        t = trimesh.Trimesh(v, f, process=True); M = mf.Manifold(mf.Mesh(np.asarray(t.vertices, np.float32), np.asarray(t.faces, np.uint32)))
        c = ue.get_container(e) or ue.get_aggregate(e); out.append((e.Name, ue.get_psets(e)["Massing_Subsea"]["Group"], t.bounds, M, c.Name == "Submarine deck", e.is_a()))
        if not it.next(): return out
@pytest.fixture(scope="session")
def docked(files): return solids(files["station-with-submarine-docked"])

@pytest.mark.parametrize("n", NAMES)
def test_schema_valid(files, n):
    l = V.json_logger(); V.validate(files[n], l); assert l.statements == []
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
    assert [n for n, g, b, M, s, c in docked if M.is_empty() or M.volume() <= 0] == []

# parts that are welded, bolted, seated or cast into one another on purpose
JOIN = [{"pressure", "collar"}, {"pressure", "dock"}, {"pressure", "frame"}, {"pressure", "hatch"}, {"fairing", "pods"}, {"fairing", "trim"}, {"fairing", "arm"}, {"fairing", "guard"}, {"fairing", "sonar"}, {"fairing", "frame"}, {"fairing", "light"},
        {"pods", "trim"}, {"pods", "frame"}, {"trim", "guard"}, {"trim", "rotor"}, {"frame", "foot"}, {"frame", "supply"}, {"frame", "data"}, {"power", "foot"}, {"power", "foam"}, {"power", "frame"}, {"arm"}, {"collar", "glass"}, {"pressure", "glass"},
        {"pressure", "power"}, {"pressure", "supply"}, {"pressure", "cool"}, {"escape", "dock"}, {"escape", "pressure"}, {"escape", "foam"}, {"light", "trim"}, {"reactor", "frame"}, {"reactor", "cool"}, {"cool"}, {"power"}, {"supply"}, {"collar"}, {"frame"}, {"battery", "power"}, {"guard", "rotor"}, {"power", "data"},
        {"trim", "pressure"}, {"frame", "arm"}, {"deck", "fitout"}, {"deck", "plant"}, {"foam", "frame"}, {"guard"}, {"data", "plant"}, {"core", "plant"}, {"core"}, {"pods"}, {"escape", "hatch"}, {"data", "supply"}, {"data", "pressure"}, {"data"}]
kin = lambda g: "fairing" if g.startswith("fairing") else "supply" if g.startswith("supply") else "power" if g in ("powerb", "raft", "power") else g
def clashes(S, limit=.004):
    out = collections.Counter()
    for a, b in itertools.combinations([s for s in S if s[5] not in ("IfcSpace", "IfcGeographicElement")], 2):
        if (a[2][0] > b[2][1]).any() or (b[2][0] > a[2][1]).any(): continue
        if {kin(a[1]), kin(b[1])} in JOIN and a[4] == b[4]: continue
        v = (a[3] ^ b[3]).volume()
        if v > limit: out[(a[0], b[0])] += round(v, 3)
    return out
def test_no_unplanned_collisions(docked): assert dict(clashes(docked)) == {}
def test_joints_stay_small(docked):
    big = [(a[0], b[0]) for a, b in itertools.combinations([s for s in docked if s[5] not in ("IfcSpace", "IfcGeographicElement")], 2)
           if not ((a[2][0] > b[2][1]).any() or (b[2][0] > a[2][1]).any()) and (a[3] ^ b[3]).volume() > .35 * min(a[3].volume(), b[3].volume()) and min(a[3].volume(), b[3].volume()) > .2]
    assert big == []
def test_submarine_can_come_straight_down_onto_the_dock(docked):
    sub, sta = [s for s in docked if s[4] and s[5] != "IfcSpace"], [s for s in docked if not s[4] and s[5] not in ("IfcSpace", "IfcGeographicElement")]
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
    st = [s for s in docked if s[1] in ("fitout", "plant") and s[2][0][2] < 60]; Z = 11.0; S_ = [np.array((0, 0, Z))] + [np.array((15*np.cos(a), 15*np.sin(a), Z)) for a in np.radians(range(0, 360, 60))]
    walk = [(S_[a], S_[b]) for a, b in naval.LINKS] + [(S_[1], np.array((29.5, 0, Z))), (S_[4], np.array((-29.5, 0, Z)))]; zs = model.STA["seat"] - model.SUB["seat"]
    for a, b, z0, sub in [(a, b, Z - .80, False) for a, b in walk] + [(np.array((30, 22.6, 0)), np.array((30, -23.2, 0)), zs - .95, True)]:
        L = np.linalg.norm((b - a)[:2]); an = np.degrees(np.arctan2(*(b - a)[:2][::-1])); B = mf.Manifold.cube((L, .6, 1.4)).translate((0, -.3, 0)).rotate((0, 0, an)).translate((a[0], a[1], z0))
        assert [s[0] for s in st if s[4] == sub and (s[3] ^ B).volume() > 1e-4] == []
def test_reactors_keep_their_distance(docked):
    crew = [(b[0] + b[1]) / 2 for n, g, b, M, s, c in docked if c == "IfcSpace"]; hot = [(b[0] + b[1]) / 2 for n, g, b, M, s, c in docked if n.startswith("Reactor module")]
    assert len(hot) == 2 and min(np.linalg.norm(h - c) for h in hot for c in crew) - 2.7 - 4 > 20
def test_geometry_matches_the_weight_sheet(docked):
    V_ = lambda k, s=True: sum(M.volume() for n, g, b, M, sub, c in docked if sub == s and re.match(k, n))
    assert V_("Battery string") == pytest.approx(naval.PODS / 2.0, rel=.05); assert V_("Emergency drop") == pytest.approx(naval.BALLAST / 7.2, rel=.03)
    assert V_("Syntactic|Flank foam") == pytest.approx(naval.FOAM_ROOM, rel=.02); assert V_("Sphere . pressure") * 4.43 == pytest.approx(586, rel=.03)
def test_two_ways_out_of_every_ring_sphere(files):
    t = [e.Name for e in files["benthos-station"].by_type("IfcTank") if e.Name.startswith("Trunk ")]; d = collections.Counter(p for n in t for p in re.findall(r"Hub|R\d", n)); assert all(d[k] >= 3 for k in ("Hub", "R1", "R2", "R3", "R4", "R5", "R6"))

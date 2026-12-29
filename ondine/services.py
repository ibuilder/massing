"""Mechanical, electrical, plumbing, sprinkler (water mist) and fire alarm systems for both vessels.

Rules the layout keeps: every sphere is self-contained once its hatches are shut; services come from the outside
headers through one hull fitting each, with a stop valve just inside; nothing runs through a hatch; no seawater
enters a crewed sphere; A and B arrive at different places. Sizes are worked out from flow, not typed in.
Networks are real port-to-port IFC systems, so Massing can trace, size and balance them.
"""
import math
import numpy as np
import ifcopenshell, ifcopenshell.api, ifcopenshell.guid, ifcopenshell.util.placement
from . import naval
api = ifcopenshell.api.run
# ---------- sums ----------
CFM, GPM = 2118.88, 15.8503                                       # per m3/s, per L/s
DUCT = (.10, .125, .16, .20, .25, .28, .315); PIPE = (.012, .015, .02, .025, .032, .04, .05)
AIR_KW = dict(S1=1.0, S2=1.6, S3=1.2, S4=.8, S5=1.6, S6=1.3, S7=1.6, Hub=3.0, R1=1.5, R2=2.5, R3=2.5, R4=3.0, R5=2.2, R6=3.0)   # heat left in the air; racks and scrubbers are water-cooled
FIX = dict(sink=.15, basin=.10, shower=.15, wc=.10, plant=.10)      # L/s cold or hot at each tap
def airflow(kw, dt=10): return kw / (1.2 * 1.005 * dt)              # m3/s
def coolant(kw, dt=5): return kw * 1.25 / (4.19 * dt)               # L/s, 25 percent for moisture
def friction(kind, d, q):
    """Loss per 100 ft, the same two formulas Massing checks with: in. of water for ducts, feet of head for pipes. q in m3/s."""
    i = d / .0254; return .109136 * (q * CFM)**1.9 / i**5.02 / .1 if kind == "Duct" else .2083 * (100/140)**1.852 * (q * 1e3 * GPM)**1.852 / i**4.8655 / 4.0       # as a share of the limit: 0.1 in., 4 ft
def pick(kind, q, vmax): return next(d for d in (DUCT if kind == "Duct" else PIPE) if q / (math.pi * d * d / 4) <= vmax and friction(kind, d, q) <= 1)
MIST = dict(head=.10, sub_l=2 * math.pi * .16**2 * 1.0 * 1e3 * .9, sta_l=2 * math.pi * .15**2 * 1.35 * 1e3 * .9, dock_l=math.pi * .15**2 * .9 * 1e3 * .9)   # L/s a head, litres carried
WATER = dict(sub_tanks=3, sub_l=1.1 * 1.15 * .8 * 1e3 * .95, per_day=22, crew=12, sta_tanks=7, sta_l=.9 * 1.2 * .45 * 1e3 * .95)
def water_days(): return WATER["sub_tanks"] * WATER["sub_l"] / WATER["per_day"] / WATER["crew"]
def transfer_kw(depth, lph=200, eta=.7): return lph / 3.6e6 * naval.pressure(depth) * 1e6 / eta / 1e3                                                     # lifting waste out against the sea
def sub_mass(): return 7 * (.15 + .12 + .20 + .10 + .08 + .05 + 1.6 * MIST["sub_l"] / 1e3) + WATER["sub_tanks"] * (1.15 * WATER["sub_l"] / 1e3 + .12)      # t: air handler, boards, trays and cable, ducts, pipe, devices, mist sets; tanks, pumps and heater. Allowances, not vendor weights
WATTS = dict(light=40, outlet=300, fan=60, ahu=350, pump=400, heater=1500, alarm=30, convector=1000)

SYS = {"Supply air": "VENTILATION", "Return air": "EXHAUST", "Cold water": "DOMESTICCOLDWATER", "Hot water": "DOMESTICHOTWATER", "Waste water": "WASTEWATER", "Water mist": "FIREPROTECTION", "Fire alarm": "SIGNAL"}
TAG = {"Supply air": "air", "Return air": "ret", "Cold water": "cw", "Hot water": "hw", "Waste water": "waste", "Water mist": "mist", "Fire alarm": "alarm", "Power A": "ea", "Power B": "eb", "Cooling water A": "chw", "Cooling water B": "chw", "Oxygen A": "o2", "Oxygen B": "o2", "Fresh water": "cw"}
COLOR = dict(air="8fd3e8", ret="c3b6e6", cw="3f7fe0", hw="e0645a", waste="8d7350", mist="d8262c", alarm="ff8a00", ea="8ddc6f", eb="d58cf0", chw="2fb5c9", o2="eef4f4", lamp="fff3b0", fixture="f3f6f6", ahu="7fb9c9")
MEP = tuple(COLOR)
PORT = {"Duct": "DUCT", "Pipe": "PIPE", "Cable": "CABLE", "CableCarrier": "CABLECARRIER"}
class Tag(dict):
    def __missing__(s, k): return s[k[:7]]                          # "Power A S1 circuits" is coloured like Power A
TAG = Tag(TAG)
key = lambda p: tuple(int(round(float(x) * 2000)) for x in p)
A3 = lambda *p: np.array(p, float)

# ---------- ports ----------
def port(k, el, at, kind, flow="SOURCEANDSINK"):
    """A connection port nested in an element, placed where the joint really is."""
    m = k.m; api_o = ifcopenshell.guid.new
    for r in el.IsNestedBy or ():                                   # lines made by Massing's own recipes arrive with two unnamed ports: use those first
        for p in r.RelatedObjects:
            if p.is_a("IfcDistributionPort") and not p.ConnectedTo and not p.ConnectedFrom: p.Name = f"{el.Name} port"; p.FlowDirection = flow; p.PredefinedType = PORT[kind]; return p
    M = None if at is None else np.linalg.inv(ifcopenshell.util.placement.get_local_placement(el.ObjectPlacement)) @ k.T @ np.r_[np.array(at, float), 1.]
    pl = None if at is None else m.create_entity("IfcLocalPlacement", el.ObjectPlacement, m.create_entity("IfcAxis2Placement3D", k.pt(*M[:3])))
    p = m.create_entity("IfcDistributionPort", GlobalId=api_o(), Name=f"{el.Name} port", ObjectPlacement=pl, FlowDirection=flow, PredefinedType=PORT[kind])
    r = next((r for r in el.IsNestedBy or () if r.RelatedObjects[0].is_a("IfcDistributionPort")), None)
    if r: r.RelatedObjects = tuple(r.RelatedObjects) + (p,)
    else: m.create_entity("IfcRelNests", GlobalId=api_o(), Name=f"{el.Name} ports", RelatingObject=el, RelatedObjects=(p,))
    return p
def join(k, a, b, at, kind):
    """a feeds b."""
    k.m.create_entity("IfcRelConnectsPorts", GlobalId=ifcopenshell.guid.new(), Name=f"{a.Name} to {b.Name}", RelatingPort=port(k, a, at, kind, "SOURCE"), RelatedPort=port(k, b, at, kind, "SINK"))
def by(k, name): return k.els[name]
def seg(k, cls, name, a, b, d, system, shape="round", flow=None, desc=None, tag=None):
    """Straight run placed at its start with local z along it, as Massing's own runs are."""
    a, b = np.array(a, float), np.array(b, float); L = float(np.linalg.norm(b - a)); kind = cls[3:-7]
    prof = k.circ(d / 2) if shape == "round" else k.prof([(-d/2, -.02), (d/2, -.02), (d/2, .02), (-d/2, .02)])
    v = (b - a) / L; x = None if shape == "round" else (np.cross((0, 0, 1.), v) if abs(v[2]) < .95 else (1., 0, 0))
    el = k.add(cls, name, k.ext(prof, a, v, L, x), tag or TAG[system], desc, system=system, at=a, zdir=v, xdir=x)
    P = {"NominalSize_mm": round(d * 1e3, 1), "Shape": shape, "Length_m": round(L, 3)}
    if flow: P.update(FlowRate=round(flow * (CFM if kind == "Duct" else GPM if kind == "Pipe" else 1), 3), FlowUnit="CFM" if kind == "Duct" else "GPM" if kind == "Pipe" else "A")
    ps = api("pset.add_pset", k.m, product=el, name="Pset_Massing_MEPSizing"); api("pset.edit_pset", k.m, pset=ps, properties=P); return el

class Net:
    """Lines between points. Corners and branches get fittings; every joint gets a pair of connected ports.
    Flow is summed back from the outlets to each source in turn, and each run is sized for the worst case."""
    def __init__(s, k, pre, system, kind, size=None, vmax=None, tray=False): s.k, s.pre, s.sys, s.kind, s.size, s.vmax, s.E, s.N, s.P, s.D = k, pre, system, kind, size, vmax, {}, {}, {}, {}
    def path(s, *pts, kind=None, size=None):
        for a, b in zip(pts, pts[1:]):
            ka, kb = key(a), key(b)
            if ka == kb: continue
            s.P.setdefault(ka, np.array(a, float)); s.P.setdefault(kb, np.array(b, float))
            if (kb, ka) not in s.E: s.E[(ka, kb)] = [kind or s.kind, size or s.size]
        return s
    def end(s, at, el, demand=0., source=False): s.P.setdefault(key(at), np.array(at, float)); s.N.setdefault(key(at), []).append((el, demand, source)); return el
    def build(s, nm):
        k = s.k; adj = {}
        for e in s.E: adj.setdefault(e[0], []).append(e); adj.setdefault(e[1], []).append(e)
        Q = {e: 0. for e in s.E}; up = {}; src = [n for n, L in s.N.items() if any(x[2] for x in L)]; assert src, (s.pre, s.sys)
        for r in src:
            order, par = [r], {r: None}
            for n in order:
                for e in adj.get(n, ()):
                    o = e[1] if e[0] == n else e[0]
                    if o not in par: par[o] = e; order.append(o)
            assert set(par) >= set(adj), f"{s.pre} {s.sys}: a run is not reached from its source"
            q = {n: sum(x[1] for x in s.N.get(n, ())) for n in order}
            for n in reversed(order):
                e = par[n]
                if e: Q[e] = max(Q[e], q[n]); q[e[0] if e[1] == n else e[1]] += q[n]; up.setdefault(e, e[0] if e[1] == n else e[1])
        ends = {}
        for e, (kind, size) in s.E.items():
            flow = Q[e] if kind in ("Duct", "Pipe") else None
            d = size or pick(kind, flow / (1 if kind == "Duct" else 1e3), s.vmax or (5.5 if kind == "Duct" else 1.5)); a, b = (e if up.get(e, e[0]) == e[0] else e[::-1])
            el = seg(k, f"Ifc{kind}Segment", f"{s.pre} {nm}", s.P[a], s.P[b], d, s.sys, "rect" if kind == "CableCarrier" else "round", flow)
            ends.setdefault(a, []).append((el, d, kind, False)); ends.setdefault(b, []).append((el, d, kind, True))
        for n, L in ends.items():
            T = [x[0] for x in s.N.get(n, ())]; at = s.P[n]
            if len(L) + len(T) == 2:                                        # plain joint: corner between two runs, or a run into equipment
                if T: (el, d, kind, into), = L; join(k, *((el, T[0]) if into and not s.N[n][0][2] else (T[0], el) if not into else (el, T[0])), at, kind); continue
            if len(L) + len(T) == 1: raise ValueError(f"{s.pre} {s.sys} {nm}: loose end at {at.round(2)}")
            d = max(x[1] for x in L); kind = "CableCarrier" if any(x[2] == "CableCarrier" for x in L) else L[0][2]; many = len(L) + len(T) > 2
            pre = {"CableCarrier": "TEE" if many else "BEND", "Cable": "JUNCTION" if many else "CONNECTOR"}.get(kind, "JUNCTION" if many else "BEND")
            r = d * (.505 if kind == "Duct" else .5) + (.003 if kind != "Duct" else 0)
            f = k.add(f"Ifc{kind}Fitting", f"{s.pre} {nm} {'branch' if many else 'bend'}", k.box(at - A3(0, 0, .024), d * 1.04, d * 1.04, .048) if kind == "CableCarrier" else k.ball(at, r, 6) if kind == "Duct" else k.tube(at - A3(0, 0, r), at + A3(0, 0, r), r), TAG[s.sys], None, pre, system=s.sys, at=at)
            for el, _, kd, into in L: join(k, *((el, f) if into else (f, el)), at, kd)
            for el, _, source in s.N.get(n, ()): join(k, *((el, f) if source else (f, el)), at, L[0][2])
        return s

def hull(k, pre, header, system, q, inner, kind, d, what, twin=False):
    """Hull fitting from an outside header to a point inside, then a stop valve for anything that carries fluid."""
    el = seg(k, f"Ifc{kind}Segment", f"{pre} {what} hull fitting", q, inner, d, system, desc="One bore, sealed at both faces, rated for full depth")
    join(k, by(k, header), el, q, kind)
    if kind == "Cable": return el
    v = k.add("IfcValve", f"{pre} {what} stop valve", k.ball(inner, d * .72, 6) if not twin else k.box(np.array(inner) - A3(0, 0, .03), .15, .09, .09), TAG[system], "Shut from inside; closes by itself if the line drops in pressure", "ISOLATING", system=system, at=inner)
    join(k, el, v, inner, kind); return v
def lamp(k, pre, system, at, w=.6): return k.add("IfcLightFixture", f"{pre} light", k.box(at - A3(0, 0, .08), w, .2, .08), "lamp", "LED with its own battery for two hours", system=system, at=at, Watts=WATTS["light"])
def board(k, pre, L, c, w, d, h, x=(1, 0, 0)): return k.add("IfcElectricDistributionBoard", f"{pre} board {L}", k.box(c, w, d, h, x), "e" + L.lower(), f"Fed from the {L} header only; either board can run the sphere's life support", "DISTRIBUTIONBOARD", system=f"Power {L}", at=c)
def outlet(k, pre, system, at): return k.add("IfcOutlet", f"{pre} outlet", k.box(at - A3(0, 0, .06), .1, .1, .12), TAG[system], None, "POWEROUTLET", system=system, at=at, Watts=WATTS["outlet"])
def head(k, pre, at): return k.add("IfcFireSuppressionTerminal", f"{pre} mist head", [k.tube(at - A3(0, 0, .05), at, .02), k.tube(at - A3(0, 0, .065), at - A3(0, 0, .05), .035)], "mist", "High-pressure water mist, 6 litres a minute; little water, no gas to breathe", "SPRINKLER", system="Water mist", at=at)
def dev(k, pre, kind, at):
    c, nm, p, r, h = dict(smoke=("IfcSensor", "smoke detector", "SMOKESENSOR", .06, .05), gas=("IfcSensor", "gas sensor (O2, CO2, CO, H2)", "GASSENSOR", .05, .08), siren=("IfcAlarm", "siren and strobe", "SIREN", .06, .06), pull=("IfcAlarm", "manual alarm", "MANUALPULLBOX", .05, .08))[kind]
    return k.add(c, f"{pre} {nm}", k.tube(at - A3(0, 0, h), at, r), "alarm", None, p, system="Fire alarm", at=at)
def grille(k, pre, system, at, w=.3, up=False): return k.add("IfcAirTerminal", f"{pre} {'return grille' if system == 'Return air' else 'diffuser'}", k.box(at if up else at - A3(0, 0, .04), w, w, .04), TAG[system], None, "GRILLE" if system == "Return air" else "DIFFUSER", system=system, at=at)
def tap(k, pre, kind, solids, at, desc=None):
    p = dict(sink="SINK", basin="WASHHANDBASIN", shower="SHOWER", wc="TOILETPAN")[kind]
    return k.add("IfcSanitaryTerminal", f"{pre} {'toilet' if kind == 'wc' else kind}", solids, "fixture", desc, p, system="Waste water", at=at)

# ---------- submarine ----------
SUB_FIX = {2: "lab", 4: "galley", 6: "head"}                         # sphere index -> plumbing
def sub_port(i, svc, sy, ro=2.98):
    """Where a header branch meets the hull of sphere i, in that sphere's own coordinates."""
    if i == 0: a = math.radians({"Power": 128, "Cooling water": 135, "Oxygen": 142}[svc]); e = math.radians(-27); d = A3(math.cos(a)*math.cos(e), sy*math.sin(a)*math.cos(e), math.sin(e)); return d * (ro - .06)
    y, z = dict(Power=(3.75, -1.55), Oxygen=(3.5, -2.3)).get(svc, (3.65, -1.95)); d = A3(0, sy*y, z); return d / np.linalg.norm(d) * (ro - .06) + A3({"Power": -.35, "Oxygen": .35}.get(svc, 0), 0, 0)
def submarine(k, X, deck):
    k.phase = 9; ro = 2.98
    for sy, nm, sysn, tag, z in ((1, "Fresh water fill header", "Cold water", "cw", -2.62), (-1, "Waste offload header", "Waste water", "waste", -2.62)):
        k.add("IfcPipeSegment", nm, [k.tube((8.5, sy*3.3, z), (-22.0, sy*3.3, z), .05), k.tube((2.2, sy*3.3, z), (2.2, sy*3.3, -3.4), .05)] +
              [k.tube((X[i] + x_, sy*3.3, z), np.array((X[i] + x_, 0, 0)) + A3(0, sy*.783, -.622) * (ro - .06 - .08), .035) for i, f in SUB_FIX.items() for x_ in [sy * (-.7 if f != "head" else .7)]], tag, "Used at the dock only, valved shut at sea", system=sysn)
        k.add("IfcValve", nm.replace("header", "coupling"), k.tube((2.2, sy*3.3, -3.55), (2.2, sy*3.3, -3.4), .1), tag, "Hose point for the station's service arm", "ISOLATING", system=sysn); join(k, by(k, nm), by(k, nm.replace("header", "coupling")), (2.2, sy*3.3, -3.4), "Pipe")
    for sy, L, nm in ((1, "A", "port"), (-1, "B", "starboard")):
        p = seg(k, "IfcCableSegment", f"Pod feeder {L}", (8.0, sy*5.8, -1.8), (8.0, sy*3.8, -1.55), .12, f"Power {L}", desc="Runs inside the pylon; parts at a wet-mate plug when a pod is dropped"); join(k, by(k, f"Battery string, {nm}"), p, (8.0, sy*5.8, -1.8), "Cable"); join(k, p, by(k, f"Power header {L}"), (8.0, sy*3.8, -1.55), "Cable")
        for j, x in enumerate((12.5, -14.5)):
            n = Net(k, "Keel", f"Cooling water {L}", "Pipe", size=.14); a, z = A3(x, sy*2.5, -3.80), A3(x, sy*3.68, -2.0); n.end(a, k.many[f"Keel cooler {L}"][j], source=True); n.path(a, A3(x, sy*3.75, -2.85), z); n.end(z, by(k, f"Cooling water header {L}"), coolant(sum(v for n_, v in AIR_KW.items() if n_[0] == "S")) / 2); n.build(f"cooler {L} line")
    for i, x0 in enumerate(X):
        S = f"S{i+1}"; e = -1 if i == 0 else 1; pe = 1 if i in (0, 6) else -1; C = A3(x0, 0, 0); fix = SUB_FIX.get(i); pm = -1 if fix == "head" else 1; hole = deck[i]
        P = lambda x, y, z: C + A3(e*x, y, z)                         # duct side
        W = lambda x, y, z: C + A3(pe*x, y, z)                        # board side
        R = lambda x, y, z: C + A3(x, y, z)
        V = lambda x, y, z: C + A3(pm*x, y, z)                        # plumbing side
        kw = AIR_KW[S]; q = airflow(kw); qw = coolant(kw)
        ahu = k.add("IfcUnitaryEquipment", f"{S} air handler", k.box(R(0, 1.45, -1.75), 1.0, .6, .6), "ahu", "Fan, filter and two cooling coils, one on each loop; under the deck plates", "AIRHANDLER", system="Supply air", at=R(0, 1.45, -1.75), Airflow_CFM=round(q*CFM), Cooling_kW=kw, Watts=WATTS["ahu"])
        # air
        n = Net(k, S, "Supply air", "Duct"); n.end(P(.5, 1.45, -1.42), ahu, source=True); n.path(P(.5, 1.45, -1.42), P(2.0, 1.0, -1.42), P(2.0, 1.0, 1.45), P(1.0, 1.0, 1.45), P(0, 1.0, 1.45), P(-1.0, 1.0, 1.45)).path(P(0, 1.0, 1.45), P(0, -1.0, 1.45), P(1.0, -1.0, 1.45)).path(P(0, -1.0, 1.45), P(-1.0, -1.0, 1.45)); hole.append((2.0*e, 1.0, .15))
        for a, b in ((1, 1), (-1, 1), (1, -1), (-1, -1)): n.path(P(a, b, 1.45), P(a, b, 1.30)); n.end(P(a, b, 1.30), grille(k, S, "Supply air", P(a, b, 1.30)), q/4)
        n.build("supply duct")
        n = Net(k, S, "Return air", "Duct", vmax=6.7); gx = -.9 if i else .22; g = R(gx, .85, -1.0); n.end(g, grille(k, S, "Return air", g, .32, True), source=True); z = R(-.5, 1.45, -1.45) if i else R(gx, 1.15, -1.45); n.path(g, R(gx, .85, -1.45), *([R(gx, 1.45, -1.45)] if i else []), z); n.end(z, ahu, q); n.build("return duct"); hole.append((gx, .85, .145))
        # cooling water, two loops
        for sy, L in ((1, "A"), (-1, "B")):
            sn = f"Cooling water {L}"; qh = R(*sub_port(i, "Cooling water", sy)); u = 1.45 if i == 0 else 0; va = P(1.35, 1.85, -1.42) if i == 0 and sy > 0 else P(1.35, -1.85, -1.42) if i == 0 else R(0, sy*2.25, -1.42)
            v = hull(k, S, f"Cooling water header {L}", sn, qh, va, "Pipe", .06, sn.lower(), True)
            for w, sg in (("supply", 1), ("return", -1)):
                n = Net(k, S, sn, "Pipe"); a = va + A3(sg*.06, 0, 0)
                if sy > 0 and i: pts = [a, a + A3(0, -.5, 0)]
                elif sy > 0: pts = [a, P(.5, 1.68 + sg*.04, -1.42)]
                else:
                    y0 = va[1] - C[1]; s_ = sg if i else (1 if sg > 0 else -1); pts = [a, A3(a[0], a[1], C[2] - 1.2)]; pts += [R(s_*1.42, -1.7 if i else -1.6, -1.2), R(s_*1.42, 1.35, -1.2), R(s_*.5, 1.35, -1.2)]
                n.path(*pts)
                (n.end(pts[0], v, source=True), n.end(pts[-1], ahu, qw)) if w == "supply" else (n.end(pts[-1], ahu, source=True), n.end(pts[0], v, qw)); n.build(f"cooling {w} {L}")
        # oxygen
        for sy, L in ((1, "A"), (-1, "B")):
            sn = f"Oxygen {L}"; va = R(.35, sy*2.2, -1.5) if i else P(1.6, sy*1.55, -1.5)
            v = hull(k, S, f"Oxygen header {L}", sn, R(*sub_port(i, "Oxygen", sy)), va, "Pipe", .03, sn.lower()); n = Net(k, S, sn, "Pipe", size=.015); n.end(va, v, source=True)
            if sy > 0: z = R(.35, 1.75, -1.5) if i else P(.5, 1.6, -1.6); n.path(va, z)
            else: a = A3(va[0], va[1], -1.3); z = P(.2, 1.15, -1.3); n.path(va, a, P(.8, -.9, -1.3), P(.8, .9, -1.3), z)
            n.end(z, ahu, .01)
            if (i, L) == (2, "A"): z = R(-1.75, 1.2, -1.0); n.path(va, R(.35, 2.2, -1.32), R(-1.2, 1.95, -1.32), R(-1.75, 1.2, -1.32), z); n.end(z, by(k, "Scrubber and oxygen set A"), .01); hole.append((-1.75, 1.2, .02))
            if (i, L) == (6, "B"): z = R(-1.75, .7, -1.0); n.path(R(.35, -2.2, -1.3), R(-1.5, -1.5, -1.3), R(-1.75, .7, -1.3), z); n.end(z, by(k, "Scrubber and oxygen set B"), .01); hole.append((-1.75, .7, .02))
            n.build(f"oxygen line {L}")
        # electrical
        for sy, L in ((1, "A"), (-1, "B")):
            sn = f"Power {L}"; q0 = R(*sub_port(i, "Power", sy)); inn = R(-.35, sy*2.3, -1.25) if i else P(1.2, sy*2.0, -1.22)
            c = hull(k, S, f"Power header {L}", sn, q0, inn, "Cable", .05, sn.lower()); b = board(k, S, L, W(2.1, sy*.5, .75), .15, .5, .5)
            n = Net(k, S, sn, "Cable", .03); n.end(inn, c, source=True)
            mid = [R(0, sy*2.33, -1.22), W(1.2, sy*2.05, -1.22)] if i in (0, 6) else [W(1.2, sy*2.05, -1.22)]
            z = W(2.15, sy*.75, 1.0); xf = 2.30 if i == 6 else 2.22; n.path(inn, *mid, W(xf, sy*.95, -1.22), W(xf, sy*.95, 1.0), z); n.end(z, b, 1); n.build(f"feeder {L}"); sn += f" {S} circuits"; hole.append((pe*xf, sy*.95, .03))
            n = Net(k, S, sn, "CableCarrier", .10); t0 = W(2.1, sy*.5, 1.25); n.end(t0, b, source=True); T = lambda x: W(x, sy*.5, 1.70)
            n.path(t0, T(1.6), T(1.0), T(.6), T(-.6), T(-1.0))
            for x in (1.0, -1.0): n.path(T(x), W(x, sy*.5, 1.35), kind="Cable", size=.012); n.end(W(x, sy*.5, 1.35), lamp(k, S, sn, W(x, sy*.5, 1.35)))
            for x in (.6, -.6): z = W(x, sy*2.55, .41); n.path(T(x), W(x, sy*1.75, 1.7), W(x, sy*2.3, 1.2), z, kind="Cable", size=.012); n.end(z, outlet(k, S, sn, z))
            fx = R(-1.95, -1.0, .85)
            if L == "B" and i < 6:
                fan = k.add("IfcFan", f"{S} transfer fan", [k.tube(fx + A3(-.12, 0, 0), fx + A3(.12, 0, 0), .12, .012), k.tube(fx + A3(-.05, 0, 0), fx + A3(.05, 0, 0), .05)] + [k.box(fx + A3(0, 0, -.115), .02, .03, .23), k.box(fx + A3(0, 0, -.015), .02, .23, .03)], "air", "Moves air to the next sphere through the open hatch, beside the opening, no duct in the way", system=sn, at=fx + A3(0, 0, .12), Watts=WATTS["fan"])
                if pe > 0: n.path(T(-1.0), W(-1.4, -.5, 1.7), R(-1.95, -1.0, 1.25), fx + A3(0, 0, .12), kind="Cable", size=.012); n.end(fx + A3(0, 0, .12), fan)
            n.build(f"cable tray {L}")
            if L == "B" and i < 6 and pe < 0: n = Net(k, S, sn, "Cable", .012); a = W(2.1, -.75, 1.1); n.end(a, b, source=True); n.path(a, R(-1.95, -1.0, 1.1), fx + A3(0, 0, .12)); n.end(fx + A3(0, 0, .12), fan); n.build("fan cable")
            if L == "A": n = Net(k, S, sn, "Cable", .012); a, z = W(2.1, .74, .75), W(.4, 1.3, -1.15); n.end(a, b, source=True); n.path(a, W(2.22, .82, .60), W(2.22, .82, -1.11), *([W(1.7, .7, -1.11)] if i == 6 else []), W(.4, 1.3, -1.11), z); n.end(z, ahu); n.build("air handler cable"); hole.append((pe*2.22, .82, .02))
            if L == "B": bB = b
        # water mist
        mb = k.add("IfcTank", f"{S} mist cylinders", [k.tube(R(-.5, -1.45, -1.6), R(.5, -1.45, -1.6), .16), k.tube(R(-.45, -1.45, -1.93), R(.45, -1.45, -1.93), .15)], "mist", "Fresh water driven by nitrogen; works with no power", "PRESSUREVESSEL", system="Water mist", at=P(.5, -1.45, -1.6), Litres=round(MIST["sub_l"]))
        n = Net(k, S, "Water mist", "Pipe", vmax=2.0); z = P(.5, -1.45, -1.6); n.end(z, mb, source=True); a, b = P(2.22, -.72, -1.27), P(2.22, -.72, 1.32)
        H = [P(1.0, -.72, 1.32), P(-1.0, -.72, 1.32), P(.5, .72, 1.32)]; n.path(z, P(1.3, -1.5, -1.27), a, b, H[0], P(.5, -.72, 1.32), H[1]).path(P(.5, -.72, 1.32), H[2]); hole.append((e*2.22, -.72, .02))
        for h in H: n.end(h, head(k, S, h), MIST["head"])
        n.build("mist pipe")
        # fire alarm
        fp = k.add("IfcUnitaryControlElement", f"{S} fire and atmosphere panel", k.box(W(2.3, 0, .9), .1, .3, .3), "alarm", "Main panel" if i == 1 else "Repeats to the main panel in S2 and the second one in S7", "ALARMPANEL", system="Fire alarm", at=W(2.3, 0, 1.2))
        n = Net(k, S, "Fire alarm", "Cable", .01); a = W(2.3, 0, 1.2); n.end(a, fp, source=True); D = {x: W(x, 0, 1.9) for x in (.9, .3, -.3)}; n.path(a, W(1.9, 0, 1.6), D[.9], D[.3], D[-.3])
        for x, t in ((.9, "siren"), (.3, "smoke"), (-.3, "gas")): n.end(D[x], dev(k, S, t, D[x]))
        n.build("alarm cable"); n = Net(k, S, "Fire alarm", "Cable", .01); a, z = W(2.3, 0, .9), W(2.5, 0, .75); n.end(a, fp, source=True); n.path(a, z); n.end(z, dev(k, S, "pull", z)); n.build("alarm cable")
        # plumbing
        if not fix: continue
        fw = k.add("IfcTank", f"{S} fresh water tank", k.box(V(-.675, 0, -2.15), 1.15, 1.2, .8), "cw", "Baffled day tank, isolated when the sphere is closed up", "STORAGE", system="Cold water", Litres=round(WATER["sub_l"])); wt = k.add("IfcTank", f"{S} waste tank", k.box(V(.675, 0, -2.15), 1.15, 1.2, .8), "waste", "Held until docked; nothing goes overboard", "STORAGE", system="Waste water")
        for sy, tk, hd, sn, w in ((1, fw, "Fresh water fill header", "Cold water", "fill"), (-1, wt, "Waste offload header", "Waste water", "offload")):
            sg = -1 if sy > 0 else 1; qh = V(sg*.7, 0, 0) + A3(0, sy*.783, -.622) * (ro - .06 - .08); va = V(sg*.7, sy*1.88, -1.8); v = hull(k, S, hd, sn, qh, va, "Pipe", .04, w)
            n = Net(k, S, sn, "Pipe", size=.025); 
            if sy > 0: z = V(-.7, .6, -1.8); n.end(va, v, source=True); n.path(va, z); n.end(z, tk, .1); n.build("fill pipe")
            else:
                pu = k.add("IfcPump", f"{S} waste pump", k.box(V(1.0, -.95, -1.95), .22, .22, .25), "waste", "Macerator and transfer pump, runs at the dock", system=sn, at=V(1.0, -.95, -1.95), Watts=WATTS["pump"])
                n.end(V(1.0, -.6, -1.85), tk, source=True); n.path(V(1.0, -.6, -1.85), V(1.0, -.84, -1.85)); n.end(V(1.0, -.84, -1.85), pu, .1); n.build("waste pipe"); n = Net(k, S, sn, "Pipe", size=.025); n.end(V(1.0, -1.06, -1.85), pu, source=True); n.path(V(1.0, -1.06, -1.85), va); n.end(va, v, .1); n.build("waste pipe")
        pu = k.add("IfcPump", f"{S} water pump", k.box(V(-.6, -.95, -1.75), .25, .25, .25), "cw", "Pressure set", system="Cold water", at=V(-.6, -.95, -1.75), Watts=WATTS["pump"]); wh = k.add("IfcElectricAppliance", f"{S} water heater", k.box(V(.6, -.95, -1.75), .3, .3, .35), "hw", "15 litres, electric", "FREESTANDINGWATERHEATER", system="Hot water", at=V(.6, -.95, -1.75), Watts=WATTS["heater"])
        n = Net(k, S, "Cold water", "Pipe"); a, z = V(-.6, -.6, -1.6), V(-.6, -.825, -1.6); n.end(a, fw, source=True); n.path(a, z); n.end(z, pu, .3); n.build("cold water pipe")
        if fix == "lab": F = [("sink", V(.8, sy*1.95, -.24)) for sy in (1, -1)]
        elif fix == "galley": F = [("sink", V(.8, 1.95, -.24))]
        else: F = [("shower", None), ("wc", None), ("basin", None)]
        cw, hw, dr = Net(k, S, "Cold water", "Pipe"), Net(k, S, "Hot water", "Pipe"), Net(k, S, "Waste water", "Pipe", size=.04)
        top = V(-.6, -.95, -1.5); cw.end(top, pu, source=True); K0, K1, K2 = V(-.6, -.95, -1.14), V(-.6, -.75, -1.14), V(.5, -.75, -1.14); cw.path(top, K0, K1, K2, V(.5, -.95, -1.14), V(.5, -.95, -1.4)); cw.end(V(.5, -.95, -1.4), wh, .10 * sum(1 for f in F if f[0] != "wc")); K3 = V(.76, -.75, -1.14); cw.path(K2, K3)
        h0 = V(.68, -.95, -1.4); H0 = V(.68, -.95, -1.11); hw.end(h0, wh, source=True); hw.path(h0, H0); I0 = V(.9, .3 if fix != "head" else -.3, -1.25); dr.path(I0, I0 - A3(0, 0, .10)); dr.end(I0 - A3(0, 0, .10), wt, source=True)
        def up(net, at, el, q_, hr): net.end(at, el, q_); hole.append((at[0]-x0, at[1], hr))
        for f, c in F:
            if f == "sink":
                s_ = 1 if c[1] > 0 else -1; el = tap(k, S, "sink", k.box(c, .4, .35, .2), c, "Set into the bench"); xx = lambda x, z: V(x, c[1], z)
                cw.path(K3, xx(.76, -1.14), xx(.76, -.24)); up(cw, xx(.76, -.24), el, .15, .02); hw.path(H0, xx(.68, -1.11), xx(.68, -.24)); up(hw, xx(.68, -.24), el, .10, .02)
                d0 = xx(.9, -1.25); dr.path(xx(.9, -.24), d0, *((V(.9, -.3, -1.25),) if s_ < 0 else ()), I0); up(dr, xx(.9, -.24), el, .25, .035)
            elif f == "shower":
                c = R(-1.75, -.85, -1.0); el = tap(k, S, "shower", [k.box(c, .8, .8, .05), k.tube(R(-1.42, -.5, -.95), R(-1.42, -.5, .9), .02), k.box(R(-1.42, -.58, .86), .12, .2, .03)], c, "Recirculating, 6 litres a use")
                cw.path(K3, R(-1.48, -.75, -1.14), R(-1.48, -.62, -1.14), R(-1.48, -.62, -1.0)); up(cw, R(-1.48, -.62, -1.0), el, .15, .02); hw.path(H0, R(-1.56, -.95, -1.11), R(-1.56, -.95, -1.0)); up(hw, R(-1.56, -.95, -1.0), el, .10, .02); d0 = R(-1.75, -.7, -1.25); dr.path(R(-1.75, -.7, -1.0), d0, I0); up(dr, R(-1.75, -.7, -1.0), el, .25, .035)
            elif f == "wc":
                c = R(-2.1, .05, -1.0); el = tap(k, S, "wc", [k.box(c, .5, .38, .4)], c, "Vacuum flush, 0.5 litre"); J = R(-1.9, .2, -1.14)
                cw.path(R(-1.48, -.62, -1.14), R(-1.48, .2, -1.14), J, R(-1.9, .2, -1.0)); up(cw, R(-1.9, .2, -1.0), el, .10, .02); dr.path(R(-2.0, -.05, -1.0), R(-2.0, -.05, -1.25), I0); up(dr, R(-2.0, -.05, -1.0), el, .1, .035)
            else:
                c = R(-2.5, .05, -.25); el = tap(k, S, "basin", k.box(c, .28, .42, .15), c, "Over the toilet cistern"); cw.path(J, R(-2.44, .2, -1.14), R(-2.44, .2, -.25)); up(cw, R(-2.44, .2, -.25), el, .10, .02)
                hw.path(R(-1.56, -.95, -1.11), R(-1.8, .08, -1.11), R(-2.44, .08, -1.11), R(-2.44, .08, -.25)); up(hw, R(-2.44, .08, -.25), el, .10, .02); dr.path(R(-2.44, -.1, -.25), R(-2.44, -.1, -1.25), R(-2.0, -.05, -1.25)); up(dr, R(-2.44, -.1, -.25), el, .2, .035)
        # drains gather toward the tank, so the "source" of the traced network is the tank end
        cw.build("cold water pipe"); hw.build("hot water pipe"); dr.build("drain")
        n = Net(k, S, f"Power B {S} circuits", "Cable", .012); a = W(2.1, -.74, .75); n.end(a, bB, source=True); u1 = V(-.66, -1.02, -1.11); n.path(a, W(2.22, -.82, .60), W(2.22, -.82, -1.11), u1, V(-.66, -1.02, -1.5)); n.end(V(-.66, -1.02, -1.5), pu); n.path(u1, V(.6, -1.05, -1.11), V(.6, -1.05, -1.4)); n.end(V(.6, -1.05, -1.4), wh); hole.append((pe*2.22, -.82, .02)); n.build("pump cable")

# ---------- station ----------
STA_FIX = {0: [("plant", 0)], 1: [("wc", 180), ("basin", 215)], 2: [("sink", 150), ("sink", 330)], 3: [("sink", 150)], 4: [("sink", 330), ("plant", 0)], 5: [("shower", 0), ("shower", 318), ("wc", 180), ("wc", 215), ("basin", 150), ("basin", 240)], 6: [("sink", 150), ("sink", 330), ("basin", 215)]}
LOW = {"Power A": -1.12, "Oxygen A": -1.75, "Cooling water A": -1.95, "Waste water": -2.32}; HIGH = {"Power B": .98, "Oxygen B": 1.14, "Fresh water": 1.30, "Cooling water B": 1.46}
RL = lambda z: math.sqrt(16 - z*z) - .12
HUB = {"Power A": (30, 9.2), "Oxygen A": (90, 8.7), "Fresh water": (150, 13.6), "Power B": (210, 12.6), "Oxygen B": (270, 13.1), "Waste water": (330, 8.0), "Cooling water A": (150, 7.9), "Cooling water B": (330, 14.1)}
pol = lambda R, az, z: A3(R*math.cos(math.radians(az)), R*math.sin(math.radians(az)), z)
def outside(k, C, Z, ro):
    """Outside lines that were missing: cooling rings, waste ring, hub and lock feeders. Returns hull points by sphere and service."""
    pens = {i: {} for i in range(9)}; unit = lambda v: v / np.linalg.norm(v); up3 = A3(0, 0, 1)
    ap = lambda R_, i, z: pol(R_, 60*i, z)
    for nm, z in (("Power A", 9.2), ("Power B", 12.6), ("Oxygen A", 8.7), ("Oxygen B", 13.1), ("Fresh water", 13.6), ("Waste water", 8.0)):
        for i in range(6): pens[i+1][nm] = [C[i+1] + unit(ap(22.9*.866/math.cos(math.pi/3*sg), i+sg, z) - C[i+1]) * (ro - .08) for sg in (-.22, .22)]
    sol = [k.tube(ap(22.9, i-.5, 8.0), ap(22.9, i+.5, 8.0), .08) for i in range(6)] + [k.tube(ap(22.9*.866/math.cos(math.pi/3*sg), i+sg, 8.0), pens[i+1]["Waste water"][j], .055) for i in range(6) for j, sg in enumerate((-.22, .22))]
    k.phase = 6; k.add("IfcPipeSegment", "Waste water ring main", sol, "waste", "Every sphere can pump out both ways round", system="Waste water")
    k.add("IfcTank", "Waste holding tank", k.rev([(0, -4)] + [(1.3*math.cos(a), -2.7+1.3*math.sin(a)) for a in np.linspace(-1.2, 0, 5)] + [(1.3*math.cos(a), 2.7+1.3*math.sin(a)) for a in np.linspace(0, 1.2, 5)] + [(0, 4)], (14, -29, 2.2), (0, 1, 0)), "waste", "Pressure-balanced bladder; leaves with the cargo lander", "STORAGE", system="Waste water")
    k.add("IfcMember", "Tank skid", [k.box((14, -31, 0), 2.2, .5, 1.3), k.box((14, -27, 0), 2.2, .5, 1.3)], "frame")
    w0 = A3(14, -24.95, 2.2); k.add("IfcPipeSegment", "Waste water riser", [k.tube(w0, (14, -23.6, 2.2), .07), k.tube((14, -23.6, 2.2), pol(22.9*.866/math.cos(math.radians(2)), 302, 8.0), .07)], "waste", system="Waste water")
    for L, z, azs in (("A", 7.9, (90, 150)), ("B", 14.1, (270, 330))):
        sn = f"Cooling water {L}"; sol = [k.tube(pol(8, a, z), pol(8, a+30, z), .09) for a in range(0, 360, 30)]
        for i in range(6): d = A3(-7.0, 1.3, z - Z); c_, s_ = math.cos(math.pi/3*i), math.sin(math.pi/3*i); d = unit(A3(d[0]*c_ - d[1]*s_, d[0]*s_ + d[1]*c_, d[2])); q = C[i+1] + d*(ro - .08); pens[i+1][sn] = [q]; sol.append(k.tube(pol(8, 60*i, z), q, .06))
        for j, az in enumerate(azs):
            c = pol(10.2, az - .2, 0); u = pol(1, az + 89.8, 0); p = c + u*3 + up3*4.8; r = pol(8, math.degrees(math.atan2(p[1], p[0])), z); a0 = round(math.degrees(math.atan2(p[1], p[0])) / 30) * 30
            sol += [k.tube(p, A3(p[0], p[1], z), .07), k.tube(A3(p[0], p[1], z), pol(8, a0, z), .07)]
        a_, z_ = HUB[sn]; q = C[0] + unit(pol(8, a_, z) - C[0]) * (ro - .08); pens[0][sn] = [q]; sol.append(k.tube(pol(8, a_, z), q, .06)); k.add("IfcPipeSegment", f"{sn} ring main", sol, "chw", "Twin-bore line, supply and return, fresh water inside; the coolers give their heat to the sea", system=sn)
    for nm, (az, z) in HUB.items():
        if "Cooling" in nm: continue
        a, b = pol(22.9, az, z), pol(6, az, z); cls = "IfcCableSegment" if "Power" in nm else "IfcPipeSegment"
        W_ = [a, pol(22.0, az, z), pol(21.4, az, 8.9), pol(6, az, 8.9)] if nm == "Waste water" else [a, b]; b = W_[-1]; q = C[0] + unit(b - C[0]) * (ro - .08); pens[0][nm] = [q]
        k.add(cls, f"{nm} hub feeder", [k.tube(u_, w_, .08) for u_, w_ in zip(W_, W_[1:])] + [k.tube(b, q, .06)], TAG[nm], "From the ring main to the hub, clear above or below the trunks", system=nm)
    for j, s_ in ((7, 1), (8, -1)):
        D = A3(30*s_, 0, Z)
        for L, z, d in (("A", 9.2, (-.72, -.68, -.15)), ("B", 12.6, (-.68, -.64, .35))):
            p = A3(19.83*s_, -3, z); q = D + unit(A3(d[0]*s_, d[1], d[2])) * (3.15 - .06); pens[j][f"Power {L}"] = [q]; k.add("IfcCableSegment", f"Power {L} lock {j-6} feeder", k.tube(p, q, .06), "e" + L.lower(), system=f"Power {L}")
    return pens

def header(k, i, nm):
    """The outside line a sphere's fitting belongs to."""
    return by(k, f"{nm} ring main") if (1 <= i <= 6 or "Cooling" in nm) else by(k, f"{nm} hub feeder") if i == 0 else by(k, f"{nm} lock {i-6} feeder")
def station(k, C, D, Z, ro, mods, stor, deck):
    s1, s2 = stor; k.storey = s1; pens = outside(k, C, Z, ro)
    k.storey = s2; k.phase = 5; k.levels = (s1, s2, Z - .955)
    k.els = {**k.els, **{f"@{i}{n}": header(k, i, n) for i in range(9) for n in pens[i]}}
    def arcs(n, C_, ps, v, az1, z, tgt):
        """Lead every hull point round the wall to one bearing, nearest first; a point behind another joins it."""
        az = lambda p: math.degrees(math.atan2(p[1]-C_[1], p[0]-C_[0])); L = sorted(((az(p) - az1 + 180) % 360 - 180, p, w) for p, w in zip(ps, v)); R_ = RL(z); at = lambda a: C_ + pol(R_, az1 + a, z)
        for side in (1, -1):
            prev = 0.
            for a, p, w in sorted((x for x in L if x[0]*side > 0), key=lambda x: abs(x[0])):
                m_ = max(1, math.ceil(abs(a - prev) / 20)); n.path(*[at(prev + (a - prev)*t/m_) for t in range(m_, -1, -1)]); prev = a
        n.path(at(0), *tgt)
    lane = lambda C_, p, z: C_ + pol(RL(z), math.degrees(math.atan2(p[1]-C_[1], p[0]-C_[0])), z)
    for i, c in enumerate(C):
        S = mods[i][0]; k.phase = 5; H = deck[(i, "A")]; HB = deck[(i, "B")]; R = lambda x, y, z: c + A3(x, y, z); Q = lambda r, az, z: c + pol(r, az, z); kw = AIR_KW[S]; q = airflow(kw); qw = coolant(kw); F = STA_FIX[i]
        def bring(nm, sn, d, tgt, az1, z, el, demand, label, twin=False, size=None, kind="Pipe", z2=None):
            """One service: hull fitting(s), stop valve(s), wall run, then the run to the equipment."""
            ps = pens[i][nm]; inn = [lane(c, p, z) for p in ps]; v = [hull(k, S, f"@{i}{nm}", sn, p, a, kind, d, label, twin) for p, a in zip(ps, inn)]
            if not twin: n = Net(k, S, sn, kind, size); [n.end(a, w, source=True) for a, w in zip(inn, v)]; arcs(n, c, inn, v, az1, z, tgt); n.end(tgt[-1], el, demand); return n, v
            return inn, v
        k.storey = s1
        ahu = k.add("IfcUnitaryEquipment", f"{S} air handler", k.box(R(0, 1.9, -3.0), 1.4, .6, 1.3), "ahu", "Fan, filter and two cooling coils, one on each loop", "AIRHANDLER", system="Supply air", at=R(0, 1.9, -3.0), Airflow_CFM=round(q*CFM), Cooling_kW=kw, Watts=WATTS["ahu"])
        # air
        J = lambda a, z: Q(3.129, a, z); n = Net(k, S, "Supply air", "Duct"); a0 = R(.45, 1.9, -1.7); n.end(a0, ahu, source=True); n.path(a0, R(.45, 1.9, -1.25), J(77, -1.25), J(137, -1.25), J(197, -1.25)).path(J(77, -1.25), J(17, -1.25), J(-43, -1.25))
        for a in (137, 197, 17, -43): n.path(J(a, -1.25), J(a, -1.42)); n.end(J(a, -1.42), grille(k, S + "B", "Supply air", J(a, -1.42), .25), q/12)
        G_ = lambda a, z=2.10: Q(2.3, a, z); n.path(J(77, -1.25), J(77, 2.10), G_(77), G_(137), G_(197)).path(G_(77), G_(17), G_(-43)); H.append((*J(77, 0)[:2], .16))
        for a in (137, 197, 17, -43): n.path(G_(a), G_(a, 1.95)); n.end(G_(a, 1.95), grille(k, S + "A", "Supply air", G_(a, 1.95)), q/6)
        n.build("supply duct")
        n = Net(k, S, "Return air", "Duct", vmax=5.5); a, b = R(-.704, 3.05, -.45), R(-.45, 1.9, -1.7); n.end(a, grille(k, S, "Return air", a, .3, True), source=True); n.path(a, R(-.704, 3.05, -1.5), R(-.45, 1.9, -1.5), b); n.end(b, ahu, q); H.append((*a[:2], .16)); n.build("return duct")
        # cooling water
        for L, z, tgt, az in (("A", LOW["Cooling water A"], ((.28, 85), (.55, 80)), None), ("B", HIGH["Cooling water B"], ((-.93, 3.06, -.6, -2.0), (-1.02, 3.02, -.5, -2.12)), None)):
            sn = f"Cooling water {L}"; inn, v = bring(sn, sn, .06, None, None, z + (-.06 if L == "A" else .06), ahu, 0, sn.lower(), True)
            for w, (nm_, t) in enumerate(zip(("supply", "return"), tgt)):
                zz = z + (-.12 if L == "A" else .12) * w; n = Net(k, S, sn, "Pipe"); p0 = inn[0]; p1 = c + pol(RL(zz), math.degrees(math.atan2(p0[1]-c[1], p0[0]-c[0])), zz)
                if L == "A": arcs(n, c, [p1], v, t[1], zz, [Q(RL(zz), t[1], zz), R(t[0], 2.2, zz)]); z_ = R(t[0], 2.2, zz)
                else: a1 = math.degrees(math.atan2(t[1], t[0])); z_ = R(t[2], 2.2, t[3]); arcs(n, c, [p1], v, a1, zz, [R(t[0], t[1], zz), R(t[0], t[1], t[3]), z_]); H.append((c[0]+t[0], c[1]+t[1], .02))
                (n.end(p1, v[0], source=True), n.end(z_, ahu, qw)) if w == 0 else (n.end(z_, ahu, source=True), n.end(p1, v[0], qw)); n.build(f"cooling {nm_} {L}")
        # oxygen
        plant = by(k, "Life support plant " + ("A" if i == 0 else "B")) if i in (0, 4) else None
        for L in "AB":
            sn = f"Oxygen {L}"; z = (LOW if L == "A" else HIGH)[sn]; tgt = [Q(RL(z), 88, z), R(.12, 2.2, z)] if L == "A" else [R(-.47, 3.1, z), R(-.47, 3.1, -1.85), R(-.47, 2.2, -1.85)]
            n, v = bring(sn, sn, .03, tgt, 88 if L == "A" else math.degrees(math.atan2(3.1, -.47)), z, ahu, .01, sn.lower(), size=.015)
            if L == "B": H.append((c[0]-.47, c[1]+3.1, .02))
            if plant and (i, L) in ((0, "A"), (4, "B")):
                e_ = [Q(RL(z), 88, z)] if L == "A" else [R(-.47, 3.1, -1.08)]
                if L == "A": n.path(R(-1.2, .7, -1.3), R(-1.2, .7, -1.08), R(-.3, .7, -1.08), R(-.3, 2.85, -1.08), A3(e_[0][0], e_[0][1], c[2]-1.08), e_[0])
                else:
                    for e in list(n.E):                                  # open the riser where the plant joins
                        P_ = [n.P[x] for x in e]
                        if abs(P_[0][0]-P_[1][0]) < 1e-6 and abs(P_[0][1]-P_[1][1]) < 1e-6 and min(P_[0][2], P_[1][2]) < c[2]-1.08 < max(P_[0][2], P_[1][2]): v_ = n.E.pop(e); n.path(P_[0], e_[0], P_[1])
                    n.path(R(-1.2, .7, -1.3), R(-1.2, .7, -1.08), R(-.3, .7, -1.08), R(-.3, 2.85, -1.08), e_[0])
                n.end(R(-1.2, .7, -1.3), plant, .01)
            n.build(f"oxygen line {L}")
        # electrical
        k.storey = s2; Bd = {}
        for L, sx, zt in (("A", -1, 2.30), ("B", 1, 2.50)):
            sn = f"Power {L}"; z = (LOW if L == "A" else HIGH)[sn]; k.storey = s2; b = Bd[L] = board(k, S, L, R(sx*.75, -3.2, -.2), .5, .15, .8); a1 = 257 if L == "A" else 283
            tgt = [R(-.75, -3.2, z), R(-.75, -3.2, -.2)] if L == "A" else [R(.85, -3.36, z), R(.85, -3.2, .6)]
            n, v = bring(sn, sn, .05, tgt, a1, z, b, 1, sn.lower(), kind="Cable", size=.035); n.build(f"feeder {L}"); sn += f" {S} circuits"
            if L == "A": H.append((c[0]-.75, c[1]-3.2, .03))
            n = Net(k, S, sn, "CableCarrier", .15); a = R(sx*.6, -3.2, .6); n.end(a, b, source=True); T = lambda az: Q(2.75, az, zt); n0 = 240 if L == "A" else 300; n.path(a, R(sx*.6, -3.0, 1.6), *([Q(2.98, n0, zt)] if L == "B" else []), T(n0)); n.path(*[T(n0 + 30*j) for j in range(13)])
            for az in ((30, 210) if L == "A" else (150, 330)): p = Q(1.5, az, zt); n.path(T(az), p, Q(1.5, az, 1.95), kind="Cable", size=.012); n.end(Q(1.5, az, 1.95), lamp(k, S + "A", sn, Q(1.5, az, 1.95)))
            for az in ((30, 210) if L == "A" else (150, 330)): z_ = Q(3.55, az, .72); n.path(T(az), Q(3.2, az, 1.75), z_, kind="Cable", size=.012); n.end(z_, outlet(k, S + "A", sn, z_))
            doors = [60*j for j in range(6)] if i == 0 else [60*(i-1) + 120] + ([0] if i == 1 else [180] if i == 4 else [])
            for j, az in enumerate(doors):
                if (j % 2 == 0) != (L == "A"): continue
                fx = Q(3.28, az, 1.28); u = pol(1, az, 0); t_ = fx + A3(0, 0, .12); fan = k.add("IfcFan", f"{S} transfer fan", [k.tube(fx - u*.12, fx + u*.12, .12, .012), k.tube(fx - u*.05, fx + u*.05, .05), k.box(fx + A3(0, 0, -.115), .02, .03, .23, u), k.box(fx + A3(0, 0, -.015), .02, .23, .03, u)], "air", "Above the doorway; moves air to the next sphere through the open hatch", system=sn, at=t_, Watts=WATTS["fan"]); n.path(T(az), t_, kind="Cable", size=.012); n.end(t_, fan)
            n.build(f"cable tray {L}")
            # lower deck
            k.storey = s1; n = Net(k, S, sn, "Cable", .012); a = R(sx*.62, -3.2, -.2); n.end(a, b, source=True); d0, d1, d2 = R(sx*.62, -3.2, -1.0), R(sx*1.2, -1.2, -1.0), R(sx*1.2, 0, -1.0); H.append((c[0]+sx*.62, c[1]-3.2, .02)); n.path(a, d0, d1, d2, d2 - A3(0, 0, .04)); z_ = d2 - A3(0, 0, .04); n.end(z_, lamp(k, S + "B", sn, z_))
            z_ = Q(2.98, 270 + sx*45, -1.9); n.path(d0, Q(2.98, 270 + sx*45, -1.3), z_); n.end(z_, outlet(k, S + "B", sn, z_))
            if L == "A": n.path(d2, R(-1.2, 1.75, -1.0), R(0, 1.75, -1.0), R(0, 1.75, -1.7)); n.end(R(0, 1.75, -1.7), ahu)
            else:                                                        # pumps and heater under the lower deck
                P1 = R(.62, -2.33, -3.03); n.path(d0, R(.62, -3.05, -2.2), R(.62, -2.4, -2.9), R(.62, -2.2, -3.17), R(.55, -1.1, -3.17)); pc = R(.55, -1.1, -3.17); HB.append((c[0]+.62, c[1]-2.28, .11))
            if L == "A": n.build("lower deck cable")
            else: nb = n
        # mist
        k.storey = s1; mb = k.add("IfcTank", f"{S} mist cylinders", [k.tube(R(1.15, 1.85, -3.0), R(1.15, 1.85, -1.65), .15), k.tube(R(1.45, 1.45, -3.0), R(1.45, 1.45, -1.65), .15), k.tube(R(1.15, 1.85, -1.68), R(1.45, 1.45, -1.68), .02)], "mist", "Fresh water driven by nitrogen; works with no power", "PRESSUREVESSEL", system="Water mist", at=R(1.15, 1.85, -1.65), Litres=round(MIST["sta_l"]))
        n = Net(k, S, "Water mist", "Pipe", vmax=2.0); a = R(1.15, 1.85, -1.65); n.end(a, mb, source=True); M0 = R(.47, 3.1, -1.05); n.path(a, R(1.15, 1.85, -1.05), M0); H.append((c[0]+.47, c[1]+3.1, .025))
        U = [R(0, 1.4, 1.75), Q(1.4, 210, 1.75), Q(1.4, 330, 1.75)]; O = R(0, 0, 1.75); n.path(M0, R(.47, 3.1, 1.75), U[0], O, U[1]).path(O, U[2]); lo = [R(.75, .6, -1.05), R(-.75, -.6, -1.05)]; n.path(R(1.15, 1.85, -1.05), lo[0], lo[1])
        for h, lv in [(h, "A") for h in U] + [(h, "B") for h in lo]: n.end(h, head(k, S + lv, h), MIST["head"])
        n.build("mist pipe")
        # fire alarm
        k.storey = s2; fp = k.add("IfcUnitaryControlElement", f"{S} fire and atmosphere panel", k.box(R(0, -3.55, .4), .4, .1, .4), "alarm", "Main panel" if i == 0 else "Second main panel" if i == 4 else "Repeats to the main panels in Hub and R4", "ALARMPANEL", system="Fire alarm", at=R(0, -3.55, .4))
        n = Net(k, S, "Fire alarm", "Cable", .01); a = R(0, -3.5, .8); n.end(a, fp, source=True); n.path(a, R(0, -3.3, 1.0), R(0, -2.9, 2.1), R(0, -.8, 2.65), R(0, 0, 2.65), R(0, .8, 2.65)); n.end(R(0, 0, 2.65), dev(k, S + "A", "smoke", R(0, 0, 2.65))); n.end(R(0, .8, 2.65), dev(k, S + "A", "siren", R(0, .8, 2.65)))
        for sx, t in ((-1, "gas"), (1, "pull")): z_ = R(sx*.32, -3.55, .5); n2 = Net(k, S, "Fire alarm", "Cable", .01); a2 = R(sx*.2, -3.55, .5); n2.end(a2, fp, source=True); n2.path(a2, z_); n2.end(z_, dev(k, S + "A", t, z_)); n2.build("alarm cable")
        n.build("alarm cable"); k.storey = s1; n = Net(k, S, "Fire alarm", "Cable", .01); a = R(.1, -3.55, .4); n.end(a, fp, source=True); zc = -1.02; n.path(a, R(.1, -3.55, zc), R(.52, -2.9, zc), R(.52, -1.0, zc), R(.25, -.35, zc)); H.append((c[0]+.1, c[1]-3.55, .02)); n.end(R(.25, -.35, zc), dev(k, S + "B", "smoke", R(.25, -.35, zc))); n.end(R(.52, -1.0, zc), dev(k, S + "B", "gas", R(.52, -1.0, zc))); n.build("alarm cable")
        # plumbing
        fw = k.add("IfcTank", f"{S} fresh water day tank", k.box(R(-.5, 0, -3.75), .9, 1.2, .45), "cw", "Under the lower deck; isolated when the sphere is closed up", "STORAGE", system="Cold water", Litres=round(WATER["sta_l"])); wt = k.add("IfcTank", f"{S} waste tank", k.box(R(.5, 0, -3.75), .9, 1.2, .45), "waste", "Under the lower deck", "STORAGE", system="Waste water")
        z = HIGH["Fresh water"]; fa = math.degrees(math.atan2(-3.05, -.42)); tgt = [R(-.42, -3.05, z), R(-.42, -3.05, -2.2), R(-.42, -2.5, -2.75), R(-.42, -2.25, -3.0), R(-.42, -2.25, -3.25), R(-.42, -.3, -3.25), R(-.42, -.3, -3.3)]
        n, v = bring("Fresh water", "Fresh water", .04, tgt, fa, z, fw, .1, "fresh water", size=.025); n.build("tank fill"); H.append((c[0]-.42, c[1]-3.05, .03)); HB.append((c[0]-.42, c[1]-2.25, .035))
        wp = k.add("IfcPump", f"{S} waste pump", k.box(R(.4, -1.0, -3.6), .22, .22, .25), "waste", "Macerator and high-pressure transfer pump", system="Waste water", at=R(.4, -1.0, -3.6), Watts=WATTS["pump"]); pu = k.add("IfcPump", f"{S} water pump", k.box(R(-.75, -.95, -3.6), .22, .22, .25), "cw", "Pressure set", system="Cold water", at=R(-.75, -.95, -3.6), Watts=WATTS["pump"])
        n = Net(k, S, "Waste water", "Pipe", .032); a, b = R(.4, -.6, -3.5), R(.4, -.89, -3.5); n.end(a, wt, source=True); n.path(a, b); n.end(b, wp, .3); n.build("waste pipe")
        # pump-out: the pump is the source, each hull valve an outlet
        z = LOW["Waste water"]; ps = pens[i]["Waste water"]; inn = [lane(c, p, z) for p in ps]; v = [hull(k, S, f"@{i}Waste water", "Waste water", p, a, "Pipe", .04, "waste") for p, a in zip(ps, inn)]; n = Net(k, S, "Waste water", "Pipe", .032); a = R(.4, -1.0, -3.35); n.end(a, wp, source=True)
        arcs(n, c, inn, v, math.degrees(math.atan2(-3.05, .42)), z, [R(.42, -2.85, z), R(.42, -2.5, -2.75), R(.42, -2.25, -3.0), R(.42, -2.25, -3.2), R(.4, -1.0, -3.2), a]); [n.end(x, w, .2 / len(inn)) for x, w in zip(inn, v)]; HB.append((c[0]+.42, c[1]-2.25, .035)); n.build("waste pipe")
        cw, hw, dr = Net(k, S, "Cold water", "Pipe"), Net(k, S, "Hot water", "Pipe"), Net(k, S, "Waste water", "Pipe", .04); a, b = R(-.75, -.6, -3.5), R(-.75, -.84, -3.5); n = Net(k, S, "Cold water", "Pipe"); n.end(a, fw, source=True); n.path(a, b); hot = [f for f in F if f[0] not in ("wc", "plant")]; n.end(b, pu, min(.6, sum(FIX[f[0]] for f in F) + .1*len(hot))); n.build("cold water pipe")
        a, M1 = R(-.75, -.95, -3.35), R(-.75, -.95, -3.15); cw.end(a, pu, source=True); cw.path(a, M1); I0 = R(.55, 0, -3.2); dr.path(I0, I0 - A3(0, 0, .1)); dr.end(I0 - A3(0, 0, .1), wt, source=True); HM = R(.12, 1.0, -3.125); nw = lambda net, r1, az1, z0, r2=None: None
        if hot: wh = k.add("IfcElectricAppliance", f"{S} water heater", k.box(R(0, 1.0, -3.65), .4, .4, .3), "hw", "Electric, 45 litres", "FREESTANDINGWATERHEATER", system="Hot water", at=R(0, 1.0, -3.65), Watts=WATTS["heater"]); cw.path(M1, R(-.12, 1.0, -3.15), R(-.12, 1.0, -3.35)); cw.end(R(-.12, 1.0, -3.35), wh, .1*len(hot)); hw.path(R(.12, 1.0, -3.35), HM); hw.end(R(.12, 1.0, -3.35), wh, source=True)
        def riser(net, node, az, zf, el, dem, zu, rb, rt=None):
            """From the lines under the lower deck up to a fixture; main-deck fixtures follow the wall."""
            zu += 0; b_ = Q(rb, az, zu); net.path(node, b_); HB.append((*b_[:2], .035 if net is dr else .02)); pts = [b_, Q(rb, az, -2.95), Q(rt, az, -2.3), Q(rt, az, zf)] if rt else [b_, Q(rb, az, zf)]; net.path(*pts); net.end(pts[-1], el, dem)
            if rt: H.append((*pts[-1][:2], .035 if net is dr else .02))
        for f, az in F:
            if f == "plant": cw.path(M1, R(.1, -.7, -3.15), R(.1, -.7, -3.0)); cw.end(R(.1, -.7, -3.0), plant, .10); HB.append((c[0]+.1, c[1]-.7, .02)); dr.path(R(1.4, .4, -3.0), R(1.4, .4, -3.2), I0); dr.end(R(1.4, .4, -3.0), plant, .05); HB.append((c[0]+1.4, c[1]+.4, .035)); continue
            u = pol(1, az, 0); t = (-u[1], u[0], 0); lv = "A" if f == "sink" else "B"; k.storey = s2 if f == "sink" else s1
            if f == "sink": p = Q(2.95, az, -.10); el = tap(k, S + lv, f, k.box(p, .5, .4, .16, t), p, "Set into the bench"); da, db, zf, rb, rt = 0, 4, -.10, 2.30, 3.05
            elif f == "basin": p = Q(2.45, az, -2.15); el = tap(k, S + lv, f, k.box(p, .45, .34, .14, t), p); da, db, zf, rb, rt = 0, 4, -2.15, 2.30, None
            elif f == "wc": p = Q(2.0, az, -3.0); el = tap(k, S + lv, f, [k.box(p, .38, .5, .4, t), k.box(Q(2.32, az, -2.6), .36, .12, .35, t)], p, "Vacuum flush, 0.5 litre"); da, db, zf, rb, rt = 0, 5, -3.0, 1.95, None
            else: p = Q(1.95, az, -3.0); el = tap(k, S + lv, f, [k.box(p, .8, .8, .05, t), k.tube(Q(2.34, az, -2.95), Q(2.34, az, -1.2), .02), k.box(Q(2.22, az, -1.23), .2, .12, .03, u)], p, "Recirculating, 6 litres a use"); da, db, zf, rb, rt = 0, 7, -3.0, 1.95, None
            k.storey = s1; riser(dr, I0, az + da, zf, el, .2, -3.2, rb if f != "wc" else 1.95, rt); riser(cw, M1, az + db, zf, el, FIX[f], -3.15, rb if f != "shower" else 2.2, rt)
            if f != "wc": riser(hw, HM, az - db, zf, el, .1, -3.125, rb if f != "shower" else 2.2, rt)
        cw.build("cold water pipe"); dr.build("drain")
        if hot: hw.build("hot water pipe")
        nb.path(pc, R(.46, -1.06, -3.17), R(.46, -1.06, -3.35)); nb.end(R(.46, -1.06, -3.35), wp); nb.path(pc, R(-.7, -1.02, -3.17), R(-.7, -1.02, -3.35)); nb.end(R(-.7, -1.02, -3.35), pu)
        if hot: nb.path(pc, R(.98, -.8, -3.17), R(.98, 1.0, -3.17), R(.18, 1.1, -3.17), R(.18, 1.1, -3.35)); nb.end(R(.18, 1.1, -3.35), wh)
        nb.build("lower deck cable"); k.storey = s2
    k.storey = s2; k.phase = 8
    for L, i, a in (("A", 3, A3(-10.6, 18.36, Z-.4)), ("B", 4, A3(-18.9, 10.9, Z-.4))):
        u = (a - C[i]) / np.linalg.norm(a - C[i]); q, z_ = C[i] + u*(ro - .06), C[i] + u*3.62; g = k.add("IfcCommunicationsAppliance", f"{mods[i][0]} compute gateway {L}", k.box(z_ - A3(0, 0, .25) - u*.08, .3, .16, .5, (-u[1], u[0], 0)), "alarm", "Fibre end of one compute vessel; crew never open the vessel", system=f"Data {L}", at=z_)
        c_ = seg(k, "IfcCableSegment", f"{mods[i][0]} data hull fitting {L}", q, z_, .05, f"Data {L}", tag="data"); join(k, by(k, f"Compute cable riser {L}"), c_, q, "Cable"); join(k, c_, g, z_, "Cable")
    k.phase = 5
    for j, d in enumerate(D):
        i = 7 + j; S = f"D{j+1}"; s_ = 1 if d[0] > 0 else -1; R = lambda x, y, z: d + A3(s_*x, y, z); k.storey = s2; q_ = lambda *p: R(*p)
        for L, bx, route in (("A", -.42, [(-1.95, -1.85, -.4), (-.95, -2.5, -.2), (-.62, -2.55, .2)]), ("B", .42, [(-1.75, -1.9, .95), (-1.0, -2.5, 1.0), (.42, -2.65, 1.0), (.42, -2.55, .6)])):
            sn = f"Power {L}"; b = board(k, S, L, q_(bx, -2.55, .05), .4, .12, .55); r = [q_(*p) for p in route]; c_ = hull(k, S, f"@{i}{sn}", sn, pens[i][sn][0], r[0], "Cable", .05, sn.lower()); n = Net(k, S, sn, "Cable", .03); n.end(r[0], c_, source=True); n.path(*r); n.end(r[-1], b, 1); n.build(f"feeder {L}"); sn += f" {S} circuits"
            n = Net(k, S, sn, "Cable", .012); a = q_(bx - .08, -2.55, .6) if L == "B" else q_(bx, -2.55, .6); n.end(a, b, source=True); y_ = -1.3 if L == "A" else 1.3; bx2 = a[0]*s_ - d[0]*s_; z_ = q_(bx2, y_, 1.95); n.path(a, q_(bx2, -2.3, 1.5), q_(bx2, -1.3, 2.0), *([q_(bx2, y_, 2.0)] if L == "B" else []), z_); n.end(z_, lamp(k, S, sn, z_)); n.build("light cable")
            if L == "A": h = k.add("IfcSpaceHeater", f"{S} heater", k.box(q_(0, -2.52, -.85), .9, .12, .5), "ea", "The lock loses heat to the sea; this keeps the walls dry", "CONVECTOR", system=sn, at=q_(-.42, -2.55, -.35), Watts=WATTS["convector"]); n = Net(k, S, sn, "Cable", .012); n.end(q_(-.42, -2.55, .05), b, source=True); n.path(q_(-.42, -2.55, .05), q_(-.42, -2.55, -.35)); n.end(q_(-.42, -2.55, -.35), h); n.build("heater cable")
        a = q_(0, 2.25, .05); mb = k.add("IfcTank", f"{S} mist cylinder", k.tube(q_(0, 2.25, -.85), a, .15), "mist", "Fresh water driven by nitrogen; works with no power", "PRESSUREVESSEL", system="Water mist", at=a, Litres=round(MIST["dock_l"])); n = Net(k, S, "Water mist", "Pipe", vmax=2.0); n.end(a, mb, source=True); t = q_(0, 1.6, 1.75); n.path(a, q_(0, 2.25, 1.4), t)
        for x in (.95, -.95): n.path(t, q_(x, .9, 1.75)); n.end(q_(x, .9, 1.75), head(k, S, q_(x, .9, 1.75)), MIST["head"])
        n.build("mist pipe"); fp = k.add("IfcUnitaryControlElement", f"{S} fire and atmosphere panel", k.box(q_(0, -2.6, .15), .3, .1, .35), "alarm", "Repeats to the main panels", "ALARMPANEL", system="Fire alarm", at=q_(0, -2.6, .15)); n = Net(k, S, "Fire alarm", "Cable", .01); a = q_(0, -2.58, .5); n.end(a, fp, source=True); n.path(a, q_(0, -2.4, 1.3), q_(0, -1.0, 2.15), q_(0, -.75, 2.2)); n.end(q_(0, -1.0, 2.15), dev(k, S, "smoke", q_(0, -1.0, 2.15))); n.end(q_(0, -.75, 2.2), dev(k, S, "gas", q_(0, -.75, 2.2))); n.build("alarm cable")
def link(k):
    """Join the outside lines that already touch, so a trace runs from the reactor to the lamp."""
    k.levels = None
    def j(a, b, kind="Cable", at=None):
        a, b = (x if not isinstance(x, str) else by(k, x) for x in (a, b)); join(k, a, b, at, kind)
    Y = {}
    for e in k.m.by_type("IfcDistributionElement"):
        if (e.Name or "").endswith("yard line"): Y.setdefault(e.Name.replace(" yard line", ""), []).append(e)
    for L, y in (("A", 32.5), ("B", -27.5)):
        sg = f"Switchgear and converter {L}"; j(f"Reactor module {L}", f"Reactor cable {L}", at=(5, 49, .3) if L == "A" else (-43, -31, .3)); j(f"Reactor cable {L}", sg, at=(2.2, 32.5, .3) if L == "A" else (-33, -27.5, .3)); p0 = (2.2, 26.5, 0) if L == "A" else (-30.8, -21.5, 0); j(sg, Y[f"Power {L}"][0], at=p0); j(*Y[f"Power {L}"][:2], at=(0, 26.5, 0) if L == "A" else (-32, -21.5, 0)); q = (0, 22, .1) if L == "A" else (-18.5, -12, .1); j(Y[f"Power {L}"][1], f"Power {L} riser", at=q); j(f"Power {L} riser", f"Power {L} ring main", at=None)
        for n in (1, 2): j(f"Station battery {L}{n}", Y[f"Power {L}"][0], at=((-7 if L == "A" else -40) + (n-1)*4.2, 26.5 if L == "A" else -21.5, 0))
        for i, nm in ((0, "hub feeder"), (1, "lock 1 feeder"), (4, "lock 2 feeder")): j(f"Power {L} ring main", f"Power {L} {nm}")
        for c in ((1, 3) if L == "A" else (2, 4)): j(f"Seawater cooler {c}", f"Cooling water {L} ring main", "Pipe")
        j(f"Oxygen {L} ring main", f"Oxygen {L} hub feeder", "Pipe")
    j("Shore cable", "Switchgear and converter B"); j("Surface raft tether", "Raft cable"); j("Raft cable", "Station battery A1")
    j(*Y["Oxygen A"][:2], "Pipe", (-2, -24.6, 0)); j(Y["Oxygen A"][1], "Oxygen A riser", "Pipe", (-2, -21.5, .1)); j("Oxygen A riser", "Oxygen A ring main", "Pipe"); j(*Y["Fresh water"][:2], "Pipe", (2, -23.8, 0)); j(Y["Fresh water"][1], "Fresh water riser", "Pipe", (2, -21.5, .1)); j("Fresh water riser", "Fresh water ring main", "Pipe"); j("Fresh water ring main", "Fresh water hub feeder", "Pipe")
    for n in (1, 2, 3): j(f"Oxygen tank {n}", Y["Oxygen A"][0], "Pipe", (-10 + (n-1)*8, -24.6, 0)); j(f"Fresh water tank {n}", Y["Fresh water"][0], "Pipe", (-6 + (n-1)*8, -23.8, 0))
    j("Waste water hub feeder", "Waste water ring main", "Pipe"); j("Waste water ring main", "Waste water riser", "Pipe"); j("Waste water riser", "Waste holding tank", "Pipe", (14, -24.95, 2.2))
    for L in "AB":
        j(f"Compute vessel {L}", f"Racks {L}"); j(f"Racks {L}", Y[f"Data {L}"][0]); [j(a, b) for a, b in zip(Y[f"Data {L}"], Y[f"Data {L}"][1:])]; j(Y[f"Data {L}"][-1], f"Compute cable riser {L}")

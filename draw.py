"""Issue the drawing set. Cuts come from Massing's section engine on the IFC files; every number in a table comes from naval.py."""
import html, json, pathlib, subprocess, sys
import cairosvg, ifcopenshell, ifcopenshell.util.element as ue, numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union
from aec_data import drawings
from ondine import model, naval as n, services as sv
import re, collections
OUT = pathlib.Path("docs/drawings"); OUT.mkdir(parents=True, exist_ok=True); W, H = 420, 297; esc = html.escape
SKIP = ("IfcGeographicElement",); FILL_MEP = dict(air="#2b9fc0", ret="#8a6fd0", cw="#2f6fd6", hw="#d8463c", waste="#7a5f36", mist="#d8262c", alarm="#e07a00", ea="#3f9130", eb="#9a45c0", chw="#0f97ad", o2="#5d7480", lamp="#e0b400", fixture="#8fa0a5", ahu="#7fb9c9")
INSIDE = re.compile(r"^(S\d|Hub|R\d|D\d)[AB]? (?!pressure|deck|fit-out)")
FILL = dict(pressure="#2b3a40", collar="#56676d", hatch="#e6b73a", dock="#c99a1f", deck="#7d8b8f", foam="#f3e6c4", battery="#b9dcae", fitout="#ead9c0", plant="#bcd8c8", fairing_port="#e2572b", fairing_starboard="#e2572b", pods="#c9d2d3", power="#5cab3f", powerb="#a45fc2",
            cool="#3b93d6", supply_o2="#ffffff", supply_w="#8bb4ea", frame="#8d9a9e", foot="#a9b3b5", data="#9aa8ff", reactor="#d9d0b4", core="#e0523f", te="#f0a35a", guard="#26343a", sonar="#2d6a96", escape="#f2c93a", rotor="#3d4a4e", trim="#aebabc", raft="#5cab3f", ballast="#a8694c", arm="#d2a63a", rov="#cfd35c", shield="#cfe9f2", glass="#a8dcee")
FILL.update(FILL_MEP)
class M:
    def __init__(s, name):
        s.f = ifcopenshell.open(f"docs/ifc/{name}.ifc"); s.bake = [b for b in drawings.bake(s.f) if b[1] not in SKIP + ("IfcSpace",)]; s.g, s.nm = {}, {}
        for g, c, _ in s.bake: e = s.f.by_guid(g); s.g[g] = ue.get_psets(e)["Massing_Subsea"]["Group"]; s.nm[g] = e.Name
        s.rooms = [(e.Name, e.LongName, m.bounds.mean(0), e) for (g, c, m) in drawings.bake(s.f) if c == "IfcSpace" for e in [s.f.by_guid(g)]]
class Sheet:
    def __init__(s, no, title, scale=None, file="Ondine"): s.no, s.title, s.scale, s.file, s.b = no, title, scale, file, []
    def t(s, x, y, txt, size=2.8, w=400, a="start", c="#16262c"): s.b.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" font-weight="{w}" text-anchor="{a}" fill="{c}">{esc(str(txt))}</text>')
    def line(s, x1, y1, x2, y2, w=.18, c="#16262c", dash=""): s.b.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{c}" stroke-width="{w}"' + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")
    def rect(s, x, y, w, h, fill="none", stroke="#16262c", sw=.25, r=0): s.b.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    def path(s, rings, fill, sw=.13, stroke="#16262c"): s.b.append(f'<path fill-rule="evenodd" d="{"".join("M" + "L".join(f"{x:.2f},{y:.2f}" for x, y in r) + "Z" for r in rings)}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>')
    def view(s, m, kind, at, cx, cy, k, title, want=lambda g, nm: True, origin=(0, 0), labels=True):
        """Place a cut (plan, section-x, section-y) with model point `origin` at paper (cx,cy). k = mm per metre."""
        by = {}
        for g, c, p in drawings.cut_baked_guided(m.bake, kind, at):
            if m.g[g] in sv.MEP or (INSIDE.match(m.nm[g]) and m.g[g] == "data"): continue
            if want(m.g[g], m.nm[g]): by.setdefault(g, []).append(p)
        P = lambda q: [(cx + (x - origin[0]) * k, cy - (y - origin[1]) * k) for x, y in q]
        pts = [xy for ps in by.values() for q in ps for xy in P(q)]
        for g in sorted(by, key=lambda g: m.g[g] in ("hatch", "fitout", "plant", "power", "powerb", "cool")): s.path([P(q) for q in by[g]], FILL.get(m.g[g], "#c7d0d2"))
        if labels:
            ax = {"plan": (0, 1, 2), "section-x": (1, 2, 0), "section-y": (0, 2, 1)}[kind]
            for nm, num, c, e in m.rooms:
                if abs(c[ax[2]] - at) < 1.4: x, y = P([(c[ax[0]], c[ax[1]])])[0]; s.t(x, y - (1.2 if kind != "plan" else 0), num, 3, 700, "middle")
        lo, hi = np.min(pts, 0), np.max(pts, 0); s.cap(cx if False else (lo[0]+hi[0])/2, hi[1] + 9, title); return lo, hi
    def outside(s, m, d, up, cx, cy, k, title, want=lambda g, nm: True, origin=(0, 0)):
        """Hidden-line outside view looking along d, painted far to near by each part's nearest point."""
        d, up = np.array(d, float), np.array(up, float); r = np.cross(d, up); pts = []; it = []
        for g, c, me in m.bake:
            if INSIDE.match(m.nm[g]) and m.g[g] in sv.MEP + ("data",): continue
            if not want(m.g[g], m.nm[g]): continue
            if m is sub and (("grille" in m.nm[g] and np.ptp(me.vertices @ d) > .3) or (m.g[g] == "pressure" and d[0] > .5 and "trunk" not in m.nm[g].lower()) or (m.nm[g] == "Bottoming wheels" and abs(d[1]) > .5)): continue
            V = me.vertices; q = np.c_[V @ r, V @ up]; F = q[me.faces]; a, c = F[:, 1]-F[:, 0], F[:, 2]-F[:, 0]; ar = np.abs(a[:, 0]*c[:, 1] - a[:, 1]*c[:, 0]); F = F[ar > 1e-6]
            U = unary_union([Polygon(f).buffer(1e-3) for f in F]); it.append(((V @ d).min(), (V @ d).max(), m.g[g], U))
        skin = [q for q in it if q[2].startswith("fairing")]; mid = np.mean([(a+b)/2 for a, b, *_ in skin]) if skin else None
        def rank(q):                                    # the skin hides whatever lies past the middle of the boat
            a, b, g, U = q
            if mid is None or b - a > 200: return (0, -a)
            if g.startswith("fairing"): return (1, 0)
            return (0 if a > mid - .3 or (g in ("pressure", "sonar", "glass") and abs(d[0]) < .5 and m is sub) else 2, -(a - (1.2 if g in ("shield", "guard", "glass") else 0)))
        for _, _, g, U in sorted(it, key=rank if m is sub else lambda q: -q[0]):
            for p in getattr(U, "geoms", [U]):
                R = [[(cx + (x-origin[0])*k, cy - (y-origin[1])*k) for x, y in ring.coords] for ring in (p.exterior, *p.interiors) if Polygon(ring).area > .002]
                if R: s.path(R, {"fairing_port": "#f4c3b1", "fairing_starboard": "#f4c3b1", "pressure": "#dbe2e3"}.get(g, FILL.get(g, "#e4e9ea"))); pts += [xy for ring in R for xy in ring]
        lo, hi = np.min(pts, 0), np.max(pts, 0); s.cap((lo[0]+hi[0])/2, hi[1] + 9, title); return lo, hi
    def cap(s, x, y, txt): s.t(x, y, txt, 3.4, 700, "middle")
    def dim(s, x1, x2, y, txt): s.line(x1, y, x2, y, .15); [s.line(x, y-1.5, x, y+1.5, .15) for x in (x1, x2)]; s.rect((x1+x2)/2 - len(txt)*.8, y-1.8, len(txt)*1.6, 3.4, "#fff", "none"); s.t((x1+x2)/2, y+1, txt, 2.8, 400, "middle")
    def vdim(s, y1, y2, x, txt): s.line(x, y1, x, y2, .15); [s.line(x-1.5, y, x+1.5, y, .15) for y in (y1, y2)]; s.t(x+1.8, (y1+y2)/2+1, txt, 2.8)
    def note(s, x, y, tx, ty, txt): s.line(x, y, tx, ty, .13); s.b.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r=".5" fill="#16262c"/>'); s.t(tx + (1 if tx >= x else -1), ty + 1, txt, 2.7, 400, "start" if tx >= x else "end")
    def table(s, x, y, cols, rows, widths, size=2.9, lh=5.4):
        for c, dx in zip(cols, np.cumsum([0] + widths[:-1])): s.t(x+dx, y, c, size, 700)
        s.line(x, y+1.6, x+sum(widths), y+1.6, .3)
        for i, r in enumerate(rows):
            for c, dx in zip(r, np.cumsum([0] + widths[:-1])): s.t(x+dx, y+lh*(i+1), c, size)
            s.line(x, y+lh*(i+1)+1.6, x+sum(widths), y+lh*(i+1)+1.6, .08, "#9fb0b4")
        return y + lh*(len(rows)+1)
    def bar(s, x, y, k, step): 
        for i in range(4): s.rect(x+i*step*k, y, step*k, 1.6, "#16262c" if i % 2 else "#fff"); s.t(x+i*step*k, y-1, i*step, 2.4, 400, "middle")
        s.t(x+4*step*k, y-1, f"{4*step} m", 2.4, 400, "middle")
    def svg(s):
        f = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}mm" height="{H}mm" font-family="DejaVu Sans, Arial, sans-serif"><rect width="{W}" height="{H}" fill="#fff"/><rect x="8" y="8" width="{W-16}" height="{H-16}" fill="none" stroke="#16262c" stroke-width=".5"/>']
        o, s.b = s.b, []; y = H-26; s.line(8, y, W-8, y, .5)
        for x in (150, 292, 340, 378): s.line(x, y, x, H-8, .25)
        s.t(12, y+7, "Ondine and Benthos Station", 4.2, 700); s.t(12, y+13, "Concept design. Not for construction.", 2.8)
        s.t(154, y+5, "Drawing", 2.3, c="#5d7076"); s.t(154, y+12, s.title, 4 if len(s.title) < 46 else 3.3, 700); s.t(296, y+5, "Scale at A3", 2.3, c="#5d7076"); s.t(296, y+12, f"1:{s.scale}" if s.scale else "None", 4, 700)
        s.t(344, y+5, "Date", 2.3, c="#5d7076"); s.t(344, y+12, "29 Dec 2026", 3.2, 700); s.t(382, y+5, "Sheet", 2.3, c="#5d7076"); s.t(382, y+13, s.no, 5.4, 700)
        tb, s.b = s.b, o; return "".join(f + tb + o + ["</svg>"])

INNER = sv.MEP + ("foam", "battery", "power", "powerb", "cool", "supply_o2", "supply_w", "deck", "fitout", "plant", "collar", "hatch", "rov", "ballast", "frame", "glass")
OUTER = lambda g, nm: g not in INNER and "tunnel" not in nm.lower() and "rotor" not in nm.lower() or "grille" in nm or nm in ("Main propulsor rotor",)
sub, sta, dock = M("ondine-submarine"), M("benthos-station"), M("station-with-submarine-docked"); S = []
b, fl, sp, hv, ck = n.balance(), n.flooding(), n.sprint(), n.hover(), n.clamp(); top = n.top_speed(); f0 = lambda v: f"{v:,.0f}"

s = Sheet("O-101", "Submarine: section and deck plan", 200); k = 5
lo, hi = s.view(sub, "section-y", .001, 242, 82, k, "Section on the centerline"); s.dim(lo[0], hi[0], 42, f"{(hi[0]-lo[0])/k:.1f} m overall"); s.vdim(82-5*k, 82+5*k, 392, "10.0 m")
s.note(242+22.2*k, 82+2.9*k, 350, 118, "180 mm titanium sphere"); s.note(242-6*k, 82-3.8*k, 200, 50, "Syntactic foam"); s.note(242, 82+5.2*k, 264, 121, "Docking skirt"); s.note(242-6.6*k, 82+4.2*k, 176, 118, "28 t drop ballast"); s.note(242+11.1*k, 82-2.3*k, 312, 53, "Lateral thruster"); s.note(242-38.9*k, 82-1.7*k, 60, 58, "Main propulsor")
s.view(sub, "plan", -.3, 242, 178, k, "Deck plan, cut 0.7 m above the deck"); s.bar(24, 252, k, 5)
for i, (a, c) in enumerate(model.SUB_ROOMS): s.t(150 + (i % 3)*84, 246 + (i//3)*6.5, f"S{i+1}  {a}", 3)
S.append(s)
s = Sheet("O-102", "Submarine: outside views", 200); lo, hi = s.outside(sub, (0, 1, 0), (0, 0, 1), 242, 75, 5, "Starboard side", OUTER); s.dim(lo[0], hi[0], 32, f"{(hi[0]-lo[0])/5:.1f} m")
lo, hi = s.outside(sub, (0, 0, -1), (0, 1, 0), 242, 170, 5, "From above", OUTER); s.vdim(lo[1], hi[1], 392, f"{(hi[1]-lo[1])/5:.1f} m"); s.bar(24, 252, 5, 5); S.append(s)
s = Sheet("O-103", "Submarine: cross-sections and end views", 125); k = 8
s.view(sub, "section-x", .001, 82, 82, k, "Docking lock, S4"); s.view(sub, "section-x", 18.5, 214, 82, k, "Vertical thrusters, forward"); s.view(sub, "section-x", 11.1, 346, 82, k, "Lateral thruster, forward")
s.outside(sub, (-1, 0, 0), (0, 0, 1), 120, 200, k, "From ahead", OUTER); s.outside(sub, (1, 0, 0), (0, 0, 1), 300, 200, k, "From astern", OUTER); s.bar(24, 262, k, 2); S.append(s)
s = Sheet("O-104", "Submarine: weight, trim and flooding")
y = s.table(20, 26, ["Weights at 6,000 m", "Mass t", "Displaces t", "x m", "z m"], [(a, f0(m), f0(d), f"{x:+.1f}", f"{z:+.1f}") for a, m, d, x, z in b["items"]] + [("Total, neutral", f0(b["mass"]), f0(b["disp"]), "", "")], [72, 22, 26, 18, 18])
s.table(20, y+12, ["Result", "Value", "Limit"], [("Foam used of the room available", f"{b['foam_use']*100:.0f}%", "85%"), ("Trim, level running", f"{b['trim_deg']:+.1f} deg", "1 deg"), ("Buoyancy above weight", f"{b['BG']:.2f} m", "over 0.30 m"), ("One sphere flooded", f"{f0(fl['flood'])} t heavier", ""), ("Ballast and pods released", f"{f0(fl['drop']+fl['pods'])} t lighter", ""), ("Net lift after flooding", f"{f0(fl['net'])} t up", "over 5 t"), ("Trim if an end sphere floods", f"{fl['end_sphere_trim']:.0f} deg", "OPEN ISSUE")], [72, 44, 40])
y = s.table(200, 26, ["Pressure vessel", "Depth", "Material", "Yield factor", "Buckling"], [(v["name"], f"{v['depth']:,} m", v["mat"], f"{v['sf']:.2f}", f"{v['buckling_sf']:.1f}") for v in n.vessel_checks()], [52, 24, 42, 32, 28])
for i, l in enumerate(["Minimum factor 1.5 on yield and on buckling.", "Spheres: thick-wall formula at the bore; classical buckling with a 0.3 knock-down.", "Tubes: long unstiffened tube with a 0.5 knock-down, which is severe for the short trunks.", "Hatches, windows, joints and fatigue are not covered. They need finite-element analysis,", "model collapse tests and a classification society."]): s.t(200, y+8+i*5.4, l, 2.9)
S.append(s)
s = Sheet("O-105", "Submarine: handling and protection", 250); k = 4
s.view(sub, "plan", -1.8, 196, 70, k, "Thrusters and guards, cut at the battery pods", labels=False)
for nm, p, d, F in n.THRUSTERS:
    x, y = 196+p[0]*k, 70-p[1]*k
    if d[2]: s.b.append(f'<circle cx="{x}" cy="{y}" r="2" fill="#e2572b"/>')
    else: L = 9 if nm != "main" else 15; s.b.append(f'<path d="M{x},{y}l{d[0]*L},{-d[1]*L}m{-3*d[0]-1.4*d[1]},{3*d[1]-1.4*d[0]}L{x+d[0]*L},{y-d[1]*L}l{-3*d[0]+1.4*d[1]},{3*d[1]+1.4*d[0]}" stroke="#e2572b" stroke-width="1" fill="none"/>')
s.t(300, 60, "Arrows push along the hull or sideways.", 2.8); s.t(300, 65, "Dots push up or down.", 2.8)
s.table(20, 128, ["Speed", "Power", "Time", "Range"], [(f"{r['kn']} knots", f"{f0(r['kw'])} kW", f"{f0(r['h'])} h", f"{f0(r['km'])} km") for r in n.range_table()], [26, 28, 24, 26])
s.table(20, 170, ["Handling", "Value"], [("Top speed", f"{top:.1f} knots"), (f"Standstill to {sp['to_kn']:.0f} knots", f"{f0(sp['seconds'])} s"), ("Holds position across a current of", f"{hv['side_current_kn']:.1f} knot"), ("Quarter turn on the spot, no drag", f"{f0(hv['quarter_turn_s'])} s"), ("Control kept with any one thruster lost", "all six directions")], [72, 34])
rows = [("Fish or whale strike", "Windows are 200 mm acrylic behind clear shields; 45 mm bow bars"), ("", f"One bar absorbs {n.guard_bar():.1f} kJ; an Alvin-type swordfish at 10 m/s carries {n.swordfish():.1f} kJ"), ("Animals near blades", "Guards on every duct and tunnel; dim lights when idle"), ("Nets and ropes", "Smooth skin, folding mast, shaft line cutter, pods can be dropped"), ("Fouling growth", "Copper-nickel coolers; ultraviolet lamps at windows and sensors"), ("Boats and vehicles", "Hear them early on flank sonar, go deeper, leave quietly"), ("Trawling", "Station and work sites lie far below trawling depth"), ("Tampering at the station", "Six listening posts, separate cable routes, hatches open from inside"), ("Not included", "No weapons, shocks or loud sound against animals or people")]
s.table(150, 128, ["Risk", "Answer in the design"], rows, [44, 200]); S.append(s)
near = lambda g, nm: True
s = Sheet("B-101", "Station: site plan", 500, "Benthos"); k = 2
s.outside(dock, (0, 0, -1), (0, 1, 0), 175, 138, k, "Site plan, north up", lambda g, nm: nm not in ("Surface raft tether", "Riser float"))
for x, y, tx, ty, l in ((8, 51, 260, 30, "Reactor module A"), (-46, -33, 60, 236, "Reactor module B"), (-24, 43, 60, 40, "Compute vessels"), (1, -29, 200, 238, "Oxygen and fresh water"), (2.2, 30, 268, 62, "Power yard A"), (-34, -25, 40, 205, "Power yard B"), (-43, 0, 40, 138, "Cargo crawler"), (18, 44, 268, 46, "AUV garages"), (30, -36, 270, 215, "Ondine at Dock 1"), (-10, 53, 100, 30, "Surface raft anchor"), (55.7, 5.6, 316, 105, "Perimeter sonar post")): s.note(175+x*k, 138-y*k, tx, ty, l)
s.bar(320, 250, k, 10); s.t(384, 34, "N", 5, 700, "middle"); s.path([[(384, 14), (387, 28), (384, 25), (381, 28)]], "#16262c")
for i, l in enumerate(["Seabed at 4,000 m, level clay.", "A and B power, air and data routes", "never share a trench or a yard.", "Reactors stand 30 m or more", "from any crewed space."]): s.t(316, 150+i*5.6, l, 2.9)
S.append(s)
core = lambda g, nm: "yard" not in nm and "riser" not in nm and "leg" not in nm and "Pad" not in nm and "charging" not in nm and g in ("pressure", "collar", "hatch", "deck", "fitout", "plant", "dock", "power", "powerb", "supply_o2", "supply_w", "frame")
def names(s, lv, y0):
    R = [(r[1], r[0]) for r in sta.rooms if (r[1].endswith(lv) or (lv == "A" and r[1].startswith("D")))]
    for i, (a, c) in enumerate(R): s.t(24 + (i % 3)*128, y0 + (i//3)*6.4, f"{a}  {c}", 3)
s = Sheet("B-102", "Station: main deck plan", 200, "Benthos"); lo, hi = s.view(sta, "plan", 11.35, 210, 116, 5, "Cut 1.2 m above the main deck", core); s.dim(210-30*5, 210+30*5, 20, "60.0 m between locks"); s.dim(210, 210+15*5, 28, "15.0 m"); names(s, "A", 246); s.bar(300, 236, 5, 5); S.append(s)
s = Sheet("B-103", "Station: lower deck plan", 200, "Benthos"); s.view(sta, "plan", 9.3, 210, 116, 5, "Cut 1.3 m above the lower deck", core); names(s, "B", 246); s.bar(300, 236, 5, 5); S.append(s)
s = Sheet("B-201", "Station: section along the main aisle", 200, "Benthos"); k = 5
s.view(dock, "section-y", .001, 210, 200, k, "Looking north, submarine at Dock 1", lambda g, nm: nm not in ("Surface raft tether", "Cargo crawler", "Cargo canister")); s.line(20, 200, 400, 200, .5, "#8a7a5c"); s.t(22, 205, "Seabed", 2.8)
for z, l in ((8.0, "Lower deck +8.00"), (10.15, "Main deck +10.15"), (16.5, "Docking seat +16.50")): s.line(11, 200-z*k, 42, 200-z*k, .13, "#3b93d6", "2 1"); s.t(11, 199-z*k, l, 2.4)
s.bar(24, 252, k, 5); S.append(s)
s = Sheet("B-202", "Station: section through Dock 1", 200, "Benthos"); s.view(dock, "section-x", 30.001, 235, 200, k, "Looking west, submarine on the seat and saddles"); s.line(20, 200, 400, 200, .5, "#8a7a5c"); s.bar(24, 252, k, 5)
for i, l in enumerate([f"Seawater clamps the seal with {ck['MN']:.0f} MN, about {f0(ck['t'])} t.", "Flood the lock to release. The flood valve must open without power."]): s.t(150, 246+i*5.6, l, 2.9)
S.append(s)
def box(s, x, y, w, h, a, c="", fill="#fff"): s.rect(x, y, w, h, fill, r=1.5); s.t(x+w/2, y+h/2+(-.6 if c else 1.2), a, 3.1, 700, "middle"); c and s.t(x+w/2, y+h/2+4, c, 2.6, 400, "middle")
def arrow(s, pts, c="#16262c", w=.6):
    s.b.append(f'<polyline points="{" ".join(f"{x},{y}" for x, y in pts)}" fill="none" stroke="{c}" stroke-width="{w}"/>'); (x0, y0), (x, y) = pts[-2:]; L = max(abs(x-x0), abs(y-y0)); dx, dy = (x-x0)/L, (y-y0)/L; s.path([[(x, y), (x-3*dx-1.3*dy, y-3*dy+1.3*dx), (x-3*dx+1.3*dy, y-3*dy-1.3*dx)]], c, 0, c)
A, B_ = "#4a9331", "#8e44ad"
s = Sheet("M-101", "Power: one-line diagram")
for x, c, L, two in ((20, A, "A", ("Surface raft", "Wave and solar, about 60 kW")), (290, B_, "B", ("Shore cable", "1,000 kW, 10 kV DC"))):
    box(s, x, 24, 50, 18, f"Reactor {L}", "1,000 kW electric", "#f1ead2"); box(s, x+58, 24, 52, 18, *two); box(s, x+24, 62, 62, 16, f"Switchgear and converter {L}", "1 kV DC"); box(s, x+92, 86, 18, 18, "Battery", "20 MWh", "#d7ecd0"); arrow(s, [(x+25, 42), (x+25, 52), (x+45, 52), (x+45, 62)], c); arrow(s, [(x+84, 42), (x+84, 52), (x+70, 52), (x+70, 62)], c)
    arrow(s, [(x+86, 70), (x+101, 70), (x+101, 86)], c); s.rect(x, 112, 110, 5, c, c); s.t(x+55, 110, f"Ring main {L}, closed loop", 3, 700, "middle"); arrow(s, [(x+55, 78), (x+55, 104)], c); box(s, x, 62, 20, 16, "Bypass", "60 kW", "#f9dcbf"); arrow(s, [(x+10, 42), (x+10, 62)], c, .4); arrow(s, [(x+10, 78), (x+10, 112)], c, .4)
for i, (a, c) in enumerate((("Hub", "Command, air plant A"), ("R1 to R6", "Labs, cabins, air plant B"), ("Compute vessels", "200 kW"), ("Charging pads", "500 kW, or 300 on one source"), ("Life safety", "60 kW, last to drop"))):
    y = 134+i*18; box(s, 160, y, 100, 13, a, c); arrow(s, [(75+i*7, 117), (75+i*7, y+6.5), (160, y+6.5)], A, .45); arrow(s, [(345-i*7, 117), (345-i*7, y+6.5), (260, y+6.5)], B_, .45)
s.t(210, 100, "No tie between A and B. Each load picks a side.", 2.9, 400, "middle")
L = n.LOADS; s.t(20, 236, f"Any one source carries {L['hotel']+L['compute']+L['charge_single']} kW: ship services {L['hotel']}, compute {L['compute']}, charging held to {L['charge_single']}.", 3); s.t(20, 243, f"With every source gone, 40 MWh of batteries hold life safety for {n.BATT_KWH*.8/L['safety']/24:.0f} days.", 3); s.t(20, 250, "The bypass is thermoelectric. It has no moving parts, but needs the core running at part power.", 3); S.append(s)
s = Sheet("M-102", "Cooling, air and water diagrams")
s.t(20, 24, "Cooling, one of two identical loops", 3.6, 700); box(s, 20, 34, 60, 18, "Room and equipment coils", "Inside the sphere"); box(s, 130, 34, 60, 18, "Hull penetrators", "Stop valve just inside"); box(s, 240, 34, 60, 18, "Outside cooler", "Fresh water in, sea around", "#d4e8f7"); box(s, 330, 34, 60, 18, "Open sea at 2 C", "Natural convection", "#d4e8f7")
for x in (80, 190): arrow(s, [(x, 40), (x+50, 40)], "#d0472c"); arrow(s, [(x+50, 47), (x, 47)], "#3b93d6")
arrow(s, [(300, 43), (330, 43)], "#d0472c"); s.t(20, 62, "Seawater never enters a crewed sphere. The station has four coolers and needs three.", 2.9)
s.t(20, 84, "Air, plant A or B alone carries everyone", 3.6, 700)
for i, (a, c) in enumerate((("Cabin air", "28 people at most"), ("Filter and dryer", "Water recovered"), ("Amine scrubber", "Removes carbon dioxide"), ("Burner", "Removes CO and hydrogen"), ("Oxygen added", "23.5 kg a day"))): box(s, 20+i*76, 94, 60, 18, a, c); i < 4 and arrow(s, [(80+i*76, 103), (96+i*76, 103)])
arrow(s, [(354, 112), (354, 122), (50, 122), (50, 112)]); s.t(120, 120, "Back to the cabin", 2.8, 400, "middle"); box(s, 324, 134, 60, 18, "Electrolyser", "Oxygen from fresh water"); arrow(s, [(366, 134), (366, 112)]); box(s, 172, 134, 60, 18, "Compress and discharge", "Carbon dioxide overboard"); arrow(s, [(202, 112), (202, 134)])
s.t(20, 174, "Fresh water", 3.6, 700)
for i, (a, c) in enumerate((("Seawater still", "Runs on reactor waste heat"), ("Yard tanks", "Pressure-balanced"), ("Ring main", "Fed from both ends"), ("Sphere day tank", "Isolated when closed up"), ("Reuse and waste tanks", "Leave with the cargo lander"))): box(s, 20+i*76, 184, 60, 18, a, c, "#e3eefb"); i < 4 and arrow(s, [(80+i*76, 193), (96+i*76, 193)], "#3b93d6")
s.t(20, 224, "Emergency: every sphere holds four days of oxygen candles and carbon dioxide absorbent, so a closed hatch does not start a race.", 2.9); S.append(s)
s = Sheet("C-101", "Build sequence", None, "Benthos"); dur = (20, 45, 20, 30, 45, 60, 75, 40, 40, 10); t = 0
s.table(20, 28, ["Step", "Work", "Days"], [(str(i+1), a, dur[i]) for i, a in enumerate(model.PHASES)], [16, 76, 20], lh=11)
for i, d in enumerate(dur): s.rect(136+t*.66, 34+i*11, d*.66, 6, "#e2572b" if i in (1, 5, 6) else "#8fb3b5"); s.t(136+(t+d)*.66+2 if i < 7 else 136+t*.66-2, 38.5+i*11, f"Day {t+1} to {t+d}", 2.7, 400, "start" if i < 7 else "end"); t += d
for i, l in enumerate(["Placeholder durations. Orange marks the steps most likely to set the finish date.", f"Heaviest module: {(n.ball(4.2)-n.ball(4))*7.85+40:.0f} t in air, {n.module_net():.0f} t under water. The lift through the surface picks the ship.", "Seven identical spheres and two identical lock spheres, so tooling, tests and rigging repeat.", "Hub first, then the straight aisle, then the ring. Each new sphere lands beside a finished one, never over it.", "Pressure-test every trunk before the next sphere arrives."]): s.t(20, 172+i*7, l, 3.1)
S.append(s)

# ---------- services sheets: every line is read from the IFC networks ----------
class Svc:
    """The networks of one model as centre lines and footprints."""
    def __init__(s, m):
        import ifcopenshell.util.placement as up; s.m, s.L, s.E = m, [], []; mesh = {g: q for g, c, q in m.bake}
        for g, tag in m.g.items():
            e = m.f.by_guid(g)
            if tag not in sv.MEP and tag != "plant" : continue
            z = ue.get_psets(e); q = z.get("Pset_Massing_MEPSizing"); own = (INSIDE.match(e.Name) or [0, ""])[1]
            if q: M_ = up.get_local_placement(e.ObjectPlacement); a = M_[:3, 3]; s.L.append((own, tag, a, a + M_[:3, 2]*q["Length_m"], q["NominalSize_mm"], e, q.get("FlowRate")))
            elif "Fitting" not in e.is_a() and g in mesh: s.E.append((own, tag, mesh[g], e))
SUBX = {f"S{i+1}": np.array((22.2 - 7.4*i, 0, 0)) for i in range(7)}
STAC = {k_: np.array(((0, 0) if i == 0 else (15*np.cos(np.pi/3*(i-1)), 15*np.sin(np.pi/3*(i-1)))) + (11,)) for i, k_ in enumerate(("Hub", "R1", "R2", "R3", "R4", "R5", "R6"))}; STAC["D1"] = np.array((30, 0, 11.))
SYM = {"mist head": "M", "smoke detector": "S", "gas sensor (O2, CO2, CO, H2)": "G", "siren and strobe": "A", "manual alarm": "P", "outlet": "O"}
def cell(s, net, own, c, cx, cy, k, tags, lo, hi, cut, dash, rad, names=()):
    """One sphere in plan: pale background cut, then the chosen systems between heights lo and hi. Lines under a floor are dashed."""
    P = lambda q: (cx + (q[0]-c[0])*k, cy - (q[1]-c[1])*k)
    s.b.append(f'<circle cx="{cx}" cy="{cy}" r="{rad*k:.2f}" fill="#fbfcfc" stroke="#b9c4c7" stroke-width=".5"/>')
    for g, cl, me in net.m.bake:
        if net.m.g[g] not in ("pressure", "fitout", "plant", "hatch", "collar") or abs(me.bounds.mean(0)[0]-c[0]) > rad+3 or abs(me.bounds.mean(0)[1]-c[1]) > rad+3: continue
        if net.m.g[g] in ("fitout", "plant", "hatch") and np.hypot(*(me.bounds.mean(0)[:2]-c[:2])) > rad: continue
        R_ = [[P(v) for v in q if np.hypot(*(np.array(v)-c[:2])) < rad + .55] for q in net.cuts(g, me, cut)]; R_ = [q for q in R_ if len(q) > 2]
        if R_: s.path(R_, {"pressure": "#d5dcde", "collar": "#e2e7e8", "hatch": "#f0dfae"}.get(net.m.g[g], "#eef0ea"), .08, "#aab6b9")
    near = lambda o, z0, z1: o == own and max(z0, z1) >= lo and min(z0, z1) <= hi
    for o, tag, me, e in net.E:
        b = me.bounds
        if tag == "plant" and np.hypot(*(b.mean(0)[:2]-c[:2])) < rad and lo <= b.mean(0)[2] <= hi: o = own
        if tag not in tags + ("plant",) or not near(o, b[0][2], b[1][2]) or tag == "plant": continue
        nm = INSIDE.sub("", e.Name); h = Polygon([P(v) for v in me.vertices[:, :2]] if len(me.vertices) > 2 else []).convex_hull if False else __import__("shapely").geometry.MultiPoint([P(v) for v in me.vertices[:, :2]]).convex_hull; sm = SYM.get(nm)
        x, y = h.centroid.x, h.centroid.y
        if sm: s.b.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="1.5" fill="#fff" stroke="{FILL_MEP[tag]}" stroke-width=".35"/>'); s.t(x, y+.75, sm, 2.1, 700, "middle", FILL_MEP[tag])
        elif h.geom_type == "Polygon": s.path([list(h.exterior.coords)], FILL_MEP[tag] + "55", .2, FILL_MEP[tag])
    big = {}
    for o, tag, a, b, d, e, q in net.L:
        if tag not in tags or not near(o, a[2], b[2]): continue
        (x1, y1), (x2, y2) = P(a), P(b); L = np.hypot(x2-x1, y2-y1); w = max(d/1000*k, .3)
        if L < .4: s.b.append(f'<circle cx="{x1:.2f}" cy="{y1:.2f}" r="{max(w/2, .35):.2f}" fill="#fff" stroke="{FILL_MEP[tag]}" stroke-width=".25"/>'); continue
        under = (a[2]+b[2])/2 < dash; s.b.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{FILL_MEP[tag]}" stroke-width="{w:.2f}" stroke-linecap="butt" opacity="{.55 if w > 1 else .95}"' + (' stroke-dasharray="1.6 .9"' if under else "") + "/>")
        if tag in names and L > 8 and (tag, d) not in big: big[(tag, d)] = (x1, y1, x2, y2)
    put = []
    for (tag, d), (x1, y1, x2, y2) in sorted(big.items(), key=lambda q: -q[0][1]):
        x, y = (x1+x2)/2, (y1+y2)/2
        if any(abs(x-u) < 7 and abs(y-v) < 3 for u, v in put): continue
        put.append((x, y)); s.rect(x-3, y-1.4, 6, 2.6, "#fff", "none", 0); s.t(x, y+.7, f"{d:.0f}", 2.1, 700, "middle", FILL_MEP[tag])
    room = [r_ for r_ in net.m.rooms if r_[1] == own or (r_[1][:-1] == own and r_[1].endswith("A" if hi > 10.6 else "B"))]; s.t(cx, cy + rad*k + 4.6, f"{own}  {room[0][0] if room else ''}", 2.9, 700, "middle")
def cuts(net, g, me, z):
    c_ = net.__dict__.setdefault("cache", {}); 
    if (g, z) not in c_:
        c_[(g, z)] = []
        if me.bounds[0][2] < z < me.bounds[1][2]:
            sec = me.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1))
            if sec is not None: c_[(g, z)] = [d_[:, :2] for d_ in sec.discrete]
    return c_[(g, z)]
Svc.cuts = lambda s, g, me, z: cuts(s, g, me, z)
KEY = {"air": "Supply air", "ret": "Return air", "chw": "Cooling water, A and B", "o2": "Oxygen, A and B", "ea": "Power A", "eb": "Power B", "lamp": "Light", "cw": "Cold and fresh water", "hw": "Hot water", "waste": "Drain and waste", "fixture": "Fixture", "mist": "Water mist", "alarm": "Fire alarm and air sensors", "ahu": "Air handler"}
def legend(s, tags, y, extra, syms=()):
    x = 20
    for t_ in tags: s.line(x, y-1, x+9, y-1, 1.1, FILL_MEP[t_]); s.t(x+11, y, KEY[t_], 2.8); x += 15 + len(KEY[t_])*1.75
    for a_, b_ in syms: s.b.append(f'<circle cx="{x+2}" cy="{y-1}" r="1.7" fill="#fff" stroke="#16262c" stroke-width=".3"/>'); s.t(x+2, y-.2, a_, 2.2, 700, "middle"); s.t(x+5.5, y, b_, 2.8); x += 10 + len(b_)*1.75
    for i, l in enumerate(extra): s.t(20, y+5.4*(i+1), l, 2.8)
N1, N2 = Svc(sub), Svc(sta); LV = {"main deck": (10.1, 15, 11.35), "lower deck": (6.9, 10.08, 9.0)}
SETS = [("ventilation", "M", ("air", "ret", "ahu")), ("cooling water and oxygen", "M", ("chw", "o2", "ahu")), ("power and lighting", "E", ("ea", "eb", "lamp")), ("plumbing", "P", ("cw", "hw", "waste", "fixture")), ("water mist and fire alarm", "F", ("mist", "alarm"))]
SAY = {"ventilation": ["Numbers are duct sizes in mm. Each sphere cleans and cools its own air. Fans beside the hatches trade air with the next sphere and stop when a hatch shuts."], "cooling water and oxygen": ["Loops A and B enter apart and feed separate coils, so either one can carry the sphere. Every line has a stop valve just inside the hull. Oxygen feeds the air handler."],
       "power and lighting": ["Boards A and B are fed from different headers. Alternate lights are on A and B, and each light has a two-hour battery. The wide ladder lines are cable trays."], "plumbing": ["Numbers are pipe sizes in mm. Water arrives from outside, waits in a day tank and is pumped. Drains fall to a waste tank below, which is pumped out through its own valve."],
       "water mist and fire alarm": ["Mist runs on stored water and nitrogen, with no power. The gas sensors watch oxygen, carbon dioxide, carbon monoxide and hydrogen."]}
num = collections.Counter()
for title, L_, tags in SETS:
    num[L_ + "2"] += 1; s = Sheet(f"{L_}-20{num[L_+'2']}", f"Submarine: {title}", 75); k = 1000/75; nm = tags if title in ("ventilation", "plumbing") else ()
    for i, (o, c) in enumerate(SUBX.items()): cell(s, N1, o, c, 60 + (i % 4)*98 + (49 if i > 3 else 0), 60 + (i//4)*104, k, tags, -3, 3, 0.05, -1.0, 2.98, nm)
    syms = [("M", "Mist head"), ("S", "Smoke"), ("G", "Gas"), ("A", "Siren"), ("P", "Manual alarm")] if L_ == "F" else [("O", "Outlet")] if L_ == "E" else []
    legend(s, tags, 230, ["Solid lines are above the deck, dashed lines are under the deck plates. Bow is to the right."] + SAY[title], syms); s.bar(330, 238, k, 1); S.append(s)
for title, L_, tags in SETS:
    for lv, (lo, hi, cut) in LV.items():
        num[L_ + "3"] += 1; s = Sheet(f"{L_}-30{num[L_+'3']}", f"Station {lv}: {title}", 100, "Benthos"); k = 10; nm = tags if title in ("ventilation", "plumbing") else (); G_ = [x for x in STAC.items() if x[0] != "D1" or (lv == "main deck" and L_ in "EF")]
        for i, (o, c) in enumerate(G_): cell(s, N2, o, c, 60 + (i % 4)*98 + (49 if i > 3 and len(G_) == 7 else 0), 60 + (i//4)*104, k, tags, lo, hi, cut, 7.95, 3.15 if o == "D1" else 4.2, nm)
        syms = [("M", "Mist head"), ("S", "Smoke"), ("G", "Gas"), ("A", "Siren"), ("P", "Manual alarm")] if L_ == "F" else [("O", "Outlet")] if L_ == "E" else []
        legend(s, tags, 230, [("Dashed lines run under the lower deck. " if lv == "lower deck" else "") + "North is up." + (" Dock 2 mirrors Dock 1." if len(G_) == 8 else "")] + SAY[title], syms); s.bar(330, 238, k, 1); S.append(s)
def side(s, net, own, c, cx, cy, k, ax, rad, title):
    """Section through one sphere with all of its services projected on it."""
    P = lambda q: (cx + (q[ax]-c[ax])*k, cy - (q[2]-c[2])*k); o_ = 1 - ax
    for g, cl, me in net.m.bake:
        if net.m.g[g] not in ("pressure", "fitout", "plant", "deck", "hatch", "collar") or np.hypot(*(me.bounds.mean(0)[:2]-c[:2])) > rad + 2: continue
        sec = me.section(plane_origin=c + np.eye(3)[o_]*.03, plane_normal=np.eye(3)[o_]) if me.bounds[0][o_] < c[o_]+.03 < me.bounds[1][o_] else None
        if sec is not None:
            R_ = [[P(v) for v in d_ if np.linalg.norm(v-c) < rad+.8] for d_ in sec.discrete]; R_ = [q for q in R_ if len(q) > 2]
            if R_: s.path(R_, FILL.get(net.m.g[g], "#ddd") + ("" if net.m.g[g] in ("pressure", "deck") else "88"), .1)
    from shapely.geometry import MultiPoint
    for o, tag, me, e in net.E:
        if o == own and tag in sv.MEP:
            h = MultiPoint([P(v) for v in me.vertices]).convex_hull
            if h.geom_type == "Polygon": s.path([list(h.exterior.coords)], FILL_MEP[tag] + "55", .18, FILL_MEP[tag])
    for o, tag, a, b, d, e, q in net.L:
        if o != own: continue
        (x1, y1), (x2, y2) = P(a), P(b); w = max(d/1000*k, .3); s.b.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{FILL_MEP[tag]}" stroke-width="{w:.2f}" opacity="{.5 if w > 1.2 else .95}"/>')
    s.cap(cx, cy + rad*k + 7, title)
s = Sheet("M-203", "Services sections: submarine S3 and S7", 40); side(s, N1, "S3", SUBX["S3"], 112, 98, 25, 1, 2.98, "S3 wet lab, looking along the hull"); side(s, N1, "S7", SUBX["S7"], 300, 98, 25, 0, 2.98, "S7 machinery and washplace, looking across")
legend(s, [t_ for t_ in KEY if t_ not in ("ahu", "fixture", "lamp")][:6], 200, []); legend(s, ["cw", "hw", "waste", "mist", "alarm"], 208, ["All services in the sphere are shown, those behind the cut included. Nothing hangs lower than 2.2 m above the deck in the middle of a sphere."]); s.bar(330, 238, 25, .5); S.append(s)
s = Sheet("M-311", "Services sections: station R5 and hub", 50, "Benthos"); side(s, N2, "R5", STAC["R5"], 112, 106, 20, 0, 4.2, "R5 cabins over washrooms, looking north"); side(s, N2, "Hub", STAC["Hub"], 300, 106, 20, 1, 4.2, "Hub, looking west")
legend(s, ["air", "ret", "chw", "o2", "ea", "eb"], 206, []); legend(s, ["cw", "hw", "waste", "mist", "alarm"], 214, ["All services in the sphere are shown, those behind the cut included."]); s.bar(330, 238, 20, .5); S.append(s)
s = Sheet("M-312", "Station: services outside the spheres", 250, "Benthos"); ex = lambda g, nm: not INSIDE.match(nm) and (g in ("pressure",) + sv.MEP + ("power", "powerb", "supply_o2", "supply_w", "cool", "data", "battery", "reactor", "plant"))
s.outside(sta, (0, 0, -1), (0, 1, 0), 150, 128, 4 * .52, "Ring mains, hub and lock feeders, coolers and yards, north up", lambda g, nm: ex(g, nm) and "tether" not in nm)
s.table(282, 30, ["Line", "Level", "Feeds"], [(a, f"+{z:.1f} m", b_) for a, z, b_ in (("Waste water ring", 8.0, "Out to the holding tank"), ("Oxygen ring A", 8.7, "Every sphere"), ("Power ring A", 9.2, "Every sphere, both locks"), ("Cooling ring A", 7.9, "Every sphere, inner side"), ("Power ring B", 12.6, "Every sphere, both locks"), ("Oxygen ring B", 13.1, "Every sphere"), ("Fresh water ring", 13.6, "Every sphere"), ("Cooling ring B", 14.1, "Every sphere, inner side"))], [44, 20, 50])
for i, l in enumerate(["A lines run below the trunks, B lines above them,", "so one accident cannot reach both.", "The hub is fed by six radial lines between the trunks.", "Seawater stays outside. The coolers give heat to the sea", "through fresh-water loops with no opening to the ocean."]): s.t(282, 92+i*5.6, l, 2.9)
s.scale = 480; S.append(s)
# schedules and checks
from aec_data import mep, mep_sizing, mep_graph
def sched(m):
    c_ = collections.OrderedDict()
    for e in sorted(m.f.by_type("IfcDistributionElement"), key=lambda e: e.Name or ""):
        if m.g.get(e.GlobalId) not in sv.MEP or not INSIDE.match(e.Name) or any(q in e.is_a() for q in ("Segment", "Fitting")): continue
        nm = INSIDE.sub("", e.Name); nm = re.sub(r" [AB]$", " A or B", nm).replace(" a stop", " A stop").replace(" b stop", " B stop"); q = c_.setdefault(nm[:1].upper() + nm[1:], [0, 0]); q[0] += 1; q[1] += ue.get_psets(e)["Massing_Subsea"].get("Watts", 0) or 0
    return c_
def runs(m):
    c_ = collections.Counter()
    for e in m.f.by_type("IfcFlowSegment"):
        q = ue.get_psets(e).get("Pset_Massing_MEPSizing"); t_ = m.g.get(e.GlobalId)
        if q and t_ in KEY: c_[(KEY[t_].split(",")[0], {"IfcDuctSegment": "duct", "IfcPipeSegment": "pipe", "IfcCableSegment": "cable", "IfcCableCarrierSegment": "tray"}[e.is_a()], int(q["NominalSize_mm"]))] += q["Length_m"]
    return c_
q1, q2 = sched(sub), sched(sta); names_ = sorted(set(q1) | set(q2)); s = Sheet("M-401", "Services: equipment and device schedule"); rows = [(a, q1.get(a, [0])[0] or "", q2.get(a, [0])[0] or "") for a in names_]; h_ = (len(rows)+1)//2
for j in (0, 1): s.table(20 + j*195, 24, ["Item", "Submarine", "Station"], rows[j*h_:(j+1)*h_], [120, 30, 30], 2.8, 5.6)
s.t(20, 256, "Counted from the IFC models.", 2.8); S.append(s)
r1, r2 = runs(sub), runs(sta); s = Sheet("M-402", "Services: duct, pipe, cable and tray lengths"); rows = [(a, b_, f"{d} mm", f"{r1.get((a, b_, d), 0):.0f} m", f"{r2.get((a, b_, d), 0):.0f} m") for a, b_, d in sorted(set(r1) | set(r2))]; h_ = (len(rows)+1)//2
for j in (0, 1): s.table(20 + j*195, 24, ["System", "Kind", "Size", "Submarine", "Station"], rows[j*h_:(j+1)*h_], [66, 24, 26, 32, 30], 2.8, 5.4)
s.t(20, 258, "Lines modelled one by one, inside the hulls and just outside. Outside headers and ring mains are not included.", 2.8); S.append(s)
s = Sheet("M-403", "Services: design sums and Massing checks"); C_ = []
for m_, nm in ((sub, "Submarine"), (sta, "Station")):
    a, z, p_, t_, h_, g_, th = mep.connectivity(m_.f), mep_sizing.sizing_check(m_.f), mep_sizing.pressure_loss(m_.f), mep_sizing.tray_fill(m_.f), mep.sprinkler_coverage(m_.f, "light"), mep.mep_summary(m_.f), mep_sizing.thermal_loads(m_.f)
    kw = sum(v for q, v in sv.AIR_KW.items() if (q[0] == "S") == (nm == "Submarine")); C_.append([f"{g_['total_systems']}", f"{f0(a['ports_connected'])} of {f0(a['ports_total'])}", f"{f0(z['checked'])} checked, {z['failed']} fail", f"{f0(p_['checked'])} checked, {p_['failed']} fail", f"{t_['checked']} checked, {t_['failed']} fail; fullest {max(q['fill_ratio'] for q in t_['trays'])*100:.0f}%", f"{h_['sprinkler_heads']} fitted, {h_['required_heads']} needed", f"{kw*3.412:.0f} thousand BTU/h in this design; {th['total_btuh']/1e3:.0f} in Massing's screen"])
s.table(20, 26, ["Massing check on the IFC file", "Submarine", "Station"], list(zip(["Systems", "Ports connected", "Air and water speed, 2,500 fpm and 8 ft/s", "Friction, 0.1 in. and 4 ft per 100 ft", "Cable tray fill, NEC 392.22", "Mist heads against NFPA 13 light-hazard area", "Cooling load"], *C_)), [84, 146, 146], 2.9, 6.6)
W1, W2 = (sum(v[1] for v in q.values())/1e3 for q in (q1, q2))
s.table(20, 92, ["Design sum", "Submarine", "Station"], [("Air through each sphere", f"{min(sv.airflow(v) for q, v in sv.AIR_KW.items() if q[0]=='S')*sv.CFM:.0f} to {max(sv.airflow(v) for q, v in sv.AIR_KW.items() if q[0]=='S')*sv.CFM:.0f} CFM", f"{min(sv.airflow(v) for q, v in sv.AIR_KW.items() if q[0]!='S')*sv.CFM:.0f} to {max(sv.airflow(v) for q, v in sv.AIR_KW.items() if q[0]!='S')*sv.CFM:.0f} CFM"),
    ("Stored mist water, minutes at full flow", f"{sv.MIST['sub_l']/(3*sv.MIST['head'])/60:.0f} min a sphere", f"{sv.MIST['sta_l']/(5*sv.MIST['head'])/60:.0f} min a sphere, {sv.MIST['dock_l']/(2*sv.MIST['head'])/60:.0f} in a lock"), ("Fresh water inside", f"{f0(sv.WATER['sub_tanks']*sv.WATER['sub_l'])} L, {sv.water_days():.0f} days at {sv.WATER['per_day']} L a person", f"{f0(sv.WATER['sta_tanks']*sv.WATER['sta_l'])} L, topped up from the yard tanks"),
    ("Pumping waste out against the sea", "At the dock only", f"{sv.transfer_kw(4000):.1f} kW for 200 L an hour"), ("Connected electrical load, services only", f"{W1:.0f} kW against a {n.HOTEL} kW ship-service budget", f"{W2:.0f} kW against {n.LOADS['hotel']} kW"), ("Weight of these services in the hulls", f"about {sv.sub_mass():.0f} t of the 56 t interior allowance", "Not critical; the station must stay heavy")], [84, 146, 146], 2.9, 6.6)
for i, l in enumerate(["Limits of these checks", "Massing's rules are written for buildings on land. They catch sizing and connection mistakes; they are not a design to a submarine or diving-system standard.", "Its friction check adds straight runs only. Fittings, valves and coils are not counted.", "NFPA 13 areas are for ordinary sprinklers. Water mist needs fire tests of the real space before the spacing can be trusted.", "The sea chills the hull, so the locks have heaters and real cooling loads will be lower than shown. Condensation on the hull still needs a design.", "Not modelled: wiring to thrusters, sonar and arms, gas bottles for the closed-hatch case, controls, supports, insulation and slopes on drains.", "A licensed engineer and a classification society would have to design and approve the real thing."]): s.t(20, 150+i*6.2, l, 3.4 if i == 0 else 2.9, 700 if i == 0 else 400)
S.append(s)
cover = Sheet("G-001", "Cover and drawing index"); cover.t(20, 34, "Ondine and Benthos Station", 11, 700); cover.t(20, 44, "A 6,000 m research submarine and the 4,000 m station it docks at", 4.4)
im = pathlib.Path("tools/cover.b64")
if im.exists(): cover.b.append(f'<image x="20" y="54" width="236" height="177" href="data:image/jpeg;base64,{im.read_text()}"/>')
ALL = [("G-001", cover.title)] + [(x.no, x.title) for x in S]; cover.table(268, 24, ["Sheet", "Title"], ALL, [18, 116], 2.7, 240/(len(ALL)+2)); cover.t(20, 242, "Cuts and networks are taken from the IFC models with Massing. Tables come from the tested sums.", 2.9)
S.insert(0, cover); idx = []
for x in S:
    v = x.svg(); cairosvg.svg2pdf(bytestring=v.encode(), write_to=str(OUT / f"{x.no}.pdf")); cairosvg.svg2png(bytestring=v.encode(), write_to=f"/tmp/{x.no}.png", output_width=1500); idx.append(dict(no=x.no, title=x.title, scale=x.scale))
json.dump(idx, open(OUT / "index.json", "w")); subprocess.run(["qpdf", "--empty", "--pages", *[str(OUT / f"{x.no}.pdf") for x in S], "--", str(OUT / "drawing-set.pdf")], check=True); print(len(S), "sheets")

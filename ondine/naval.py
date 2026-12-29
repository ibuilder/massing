"""Weight, trim, buoyancy, speed, control and station checks for Ondine and Benthos Station.

First-principles estimates, not class calculations. Tonnes, metres, kW, seconds; x forward, z up from
the sphere axis amidships. Nothing here is written by hand into the page: tests and drawings read it.
"""
import math
import numpy as np

G = 9.81
def pressure(depth): return 1028 * G * depth * (1 + 2.2e-6 * depth) / 1e6        # MPa gauge
def rho_sea(depth): return 1.028 + 4.5e-6 * depth                                # t/m3 in situ
ball = lambda r: 4 / 3 * math.pi * r**3
def sphere_stress(p, ri, t): ro = ri + t; return 1.5 * p * ro**3 / (ro**3 - ri**3)
def cyl_stress(p, ri, t): ro = ri + t; return 2 * p * ro**2 / (ro**2 - ri**2)
def sphere_buckling(ri, t, E, nu=.3, knock=.3): r = ri + t / 2; return knock * 2 * E * t**2 / (r * r * math.sqrt(3 * (1 - nu * nu)))
def cyl_buckling(ri, t, E, nu=.3, knock=.5): return knock * E / (4 * (1 - nu * nu)) * (t / (ri + t / 2))**3   # long tube, no stiffeners
YIELD = {"Ti-6Al-4V": 828., "HY-100 steel": 690.}; MODULUS = {"Ti-6Al-4V": 114e3, "HY-100 steel": 205e3}
FOAM = .68

# name, depth m, inside radius, wall, material, shape
VESSELS = [("Ondine sphere", 6000, 2.8, .18, "Ti-6Al-4V", "sphere"), ("Ondine trunk", 6000, .6, .12, "Ti-6Al-4V", "tube"),
           ("Station sphere", 4000, 4.0, .20, "HY-100 steel", "sphere"), ("Lock sphere", 4000, 3.0, .15, "HY-100 steel", "sphere"),
           ("Station trunk", 4000, .8, .12, "HY-100 steel", "tube"), ("Lock riser", 4000, .6, .10, "HY-100 steel", "tube"),
           ("Reactor sphere", 4000, 2.6, .13, "HY-100 steel", "sphere"), ("Compute vessel", 4000, 1.2, .17, "HY-100 steel", "tube"),
           ("Escape pod", 4000, 1.35, .10, "Ti-6Al-4V", "sphere"), ("Cargo lander", 4000, 1.5, .11, "Ti-6Al-4V", "sphere")]
def vessel_checks():
    out = []
    for n, d, ri, t, mat, sh in VESSELS:
        p = pressure(d); s = sphere_stress(p, ri, t) if sh == "sphere" else cyl_stress(p, ri, t)
        b = sphere_buckling(ri, t, MODULUS[mat]) if sh == "sphere" else cyl_buckling(ri, t, MODULUS[mat])
        out.append(dict(name=n, depth=d, p=p, stress=s, sf=YIELD[mat] / s, buckling_sf=b / p, mat=mat))
    return out

# ---- hull form ----
BOW, STERN = 23.7, -38.0
def hull_r(x):
    if x > 12: return 5 - 1.9 * ((x - 12) / 11.7) ** 2.2
    if x < -14: return 5 - 3.7 * ((-14 - x) / 24) ** 1.8
    return 5.0
_x = np.linspace(STERN, BOW, 400); _r = np.array([hull_r(v) for v in _x])
ENVELOPE = float(np.trapezoid(np.pi * _r**2, _x)) + 2 * math.pi * 1.5**2 * 30            # hull + pods, m3
WETTED = float(np.trapezoid(2 * np.pi * _r, _x)) + 2 * 2 * math.pi * 1.5 * 33 + 90

# ---- weight and buoyancy ----
def crown_area(R=4.7, zc=3.05): q = 2 * math.acos(zc / R); return R * R / 2 * (q - math.sin(q))
def flank_area(z0=-1.0, z1=3.0): z = np.linspace(z0, z1, 200); return float(np.trapezoid(np.sqrt(4.7**2 - z*z) - 3.08, z))
FOAM_ROOM = crown_area() * 27.6 + flank_area() * 38.0
FOAM_X, BATT_X, BALLAST, PODS = -3.6, 8.2, 56.0, 125.0                      # crown foam shift; battery centre; iron t; battery t
def items(depth=6000):
    w = rho_sea(depth); shell = (ball(2.98) - ball(2.8)) * 4.43 * 7
    I = [("Seven titanium spheres", shell, None, 0, 0, ball(2.98) * 7), ("Interior outfit, crew, stores", 56, None, 0, -.7, 0),
         ("Trunks, collars, hatches", 26, 4.43, 0, 0, None), ("Mating trunk and skirt", 8, 4.43, 0, -4.3, None),
         ("Batteries, 20 MWh", PODS, 2.0, BATT_X, -1.8, None), ("Skin, frames, fins, guards", 66, 2.2, -5.0, .2, None),
         ("Main motor and propulsor", 24, 5.0, -36.0, 0, None), ("Pod motors and vanes", 8, 5.0, -16.5, -1.8, None),
         ("Six tunnel thrusters", 6, 4.0, 0, 1.0, None), ("Arms, basket, bow gear", 12, 2.5, 22.5, -2.8, None),
         ("Vehicles, hydraulics, coolers", 33, 2.5, 0, -3.9, None), ("Drop ballast, cast iron", BALLAST, 7.2, 0, -4.2, None)]
    return [(n, m, (V if V is not None else m / rho) * w, x, z) for n, m, rho, x, z, V in I]
def balance(depth=6000, margin=.08):
    """Foam to float the boat with a weight margin, then trim and stability in the submerged state."""
    w = rho_sea(depth); I = items(depth); M = sum(i[1] for i in I); B = sum(i[2] for i in I); mg = margin * M
    foam = (M + mg - B) / (w - FOAM); zc, zf = 3.72, 1.0; Vc = min(foam, crown_area() * 27.6); Vf = foam - Vc; xfoam = Vc * FOAM_X / foam; zfoam = (Vc * zc + Vf * zf) / foam
    I = I + [("Weight margin, held as trim lead", mg, 0, 0, -3.5), ("Syntactic foam", foam * FOAM, foam * w, xfoam, zfoam)]
    W = sum(i[1] for i in I); D = sum(i[2] for i in I)
    xg, zg = sum(i[1]*i[3] for i in I)/W, sum(i[1]*i[4] for i in I)/W; xb, zb = sum(i[2]*i[3] for i in I)/D, sum(i[2]*i[4] for i in I)/D
    return dict(items=I, mass=W, disp=D, foam_need=foam, foam_room=FOAM_ROOM, foam_use=foam / FOAM_ROOM, BG=zb - zg, trim_lever=xg - xb, trim_deg=math.degrees(math.atan2(xg - xb, zb - zg)))
def flooding(depth=6000):
    w = rho_sea(depth); b = balance(depth); f = ball(2.8) * w; drop = BALLAST * (1 - w / 7.2); pods = PODS * (1 - w / 2.0)
    M = f * 22.2; rest = lambda dW: b["mass"] * b["BG"]
    return dict(flood=f, drop=drop, pods=pods, net=drop + pods - f, end_sphere_trim=math.degrees(math.atan2(M, rest(0))))

# ---- speed ----
MAIN_KW, POD_KW, HOTEL, USABLE = 2000, 500, 70, 16e3
def resistance(kn, L=61.7):
    v = kn * .5144; Re = v * L / 1.6e-6; cf = .075 / (math.log10(Re) - 2)**2
    return .5 * 1050 * v * v * WETTED * (cf * 1.25 + .0004) * 1.40, v          # N; 1.25 form, 1.40 appendages and openings
def propulsion(kn):
    F, v = resistance(kn); A = math.pi * 1.75**2 + 2 * math.pi * .95**2
    ideal = 2 / (1 + math.sqrt(1 + F / (.5 * 1050 * A * v * v))); eta = ideal * .80 * .94       # actuator disk x blade x motor
    return F * v / eta / 1e3, eta
def top_speed():
    kn = 5.
    while propulsion(kn)[0] < MAIN_KW + 2 * POD_KW: kn += .05
    return kn
def range_table(speeds=(3, 5, 8, 14)):
    out = []
    for kn in speeds: p = propulsion(kn)[0] + HOTEL; h = USABLE / p; out.append(dict(kn=kn, kw=p, h=h, km=h * kn * 1.852))
    return out
MASS_DYN = ENVELOPE * 1.05                                     # everything inside the envelope moves with it
def sprint(target_frac=.9, dt=.5):
    P = (MAIN_KW + 2 * POD_KW) * 1e3 * .7; vt = top_speed() * target_frac; v = .5; t = x = 0
    while v / .5144 < vt: T = min(P / v, 4.2e5); v += (T - resistance(v / .5144)[0]) / (MASS_DYN * 1e3 * 1.08) * dt; t += dt; x += v * dt
    return dict(to_kn=vt, seconds=t, metres=x)
# ---- control: columns are thrusters, rows surge sway heave roll pitch yaw ----
THRUSTERS = [("main", (-38, 0, 0), (1, 0, 0), 420), ("pod port", (-16, 6.6, -1.8), (1, 0, 0), 90), ("pod starboard", (-16, -6.6, -1.8), (1, 0, 0), 90),
             ("lateral bow", (11.1, 0, 2.3), (0, 1, 0), 22), ("lateral stern", (-11.1, 0, 2.3), (0, 1, 0), 22),
             ("vertical bow port", (18.5, 2.5, 0), (0, 0, 1), 16), ("vertical bow starboard", (18.5, -2.5, 0), (0, 0, 1), 16),
             ("vertical stern port", (-18.5, 2.5, 0), (0, 0, 1), 16), ("vertical stern starboard", (-18.5, -2.5, 0), (0, 0, 1), 16)]   # kN
def control_matrix(skip=None): return np.array([np.r_[d, np.cross(p, d)] * f for n, p, d, f in THRUSTERS if n != skip], float).T
def hover():
    A = _x[-1] - _x[0]; area = float(np.trapezoid(2 * _r, _x)); v = lambda F, a, cd: math.sqrt(2 * F / (1050 * cd * a))
    Izz = MASS_DYN * 1e3 * 1.9 * (A**2 / 16 + 25); N = 2 * 90e3 * 6.6 + 2 * 22e3 * 11.1
    return dict(side_current_kn=v(44e3, area, .6) / .5144, heave_ms=v(64e3, area, .6), yaw_accel=math.degrees(N / Izz), quarter_turn_s=2 * math.sqrt(math.pi / 2 / (N / Izz)))
# ---- animal strike on a guard bar ----
def swordfish(mass=91, speed=10): return .5 * mass * speed**2 / 1e3                                  # kJ; mass from the 1967 Alvin report, speed assumed
def guard_bar(d=.045, span=.5, bend=.05): return 4 * (828e6 * d**3 / 6) / span * bend / 1e3           # plastic work of one titanium bar, kJ

# ---- station ----
LOADS = dict(hotel=300, compute=200, charge=500, charge_single=300, safety=60); SOURCES = dict(reactor_a=1000, reactor_b=1000, cable=1000, raft=60)
LINKS = [(0, i) for i in range(1, 7)] + [(i, i % 6 + 1) for i in range(1, 7)]; BATT_KWH = 40e3
def ring_survives():
    """Remove each sphere in turn: everyone else must still reach each other."""
    bad = []
    for k in range(7):
        N = set(range(7)) - {k}; seen = {min(N)}; st = list(seen)
        while st:
            a = st.pop()
            for e in LINKS:
                for p, q in (e, e[::-1]):
                    if p == a and q in N and q not in seen: seen.add(q); st.append(q)
        if seen != N: bad.append(k)
    return bad
def clamp(depth=4000, r=.85): F = math.pi * r * r * pressure(depth); return dict(MN=F, t=F * 1e3 / G, trunk_stress=F / (math.pi * (.72**2 - .6**2)))
def module_net(depth=4000): return (ball(4.2) - ball(4)) * 7.85 + 40 - ball(4.2) * rho_sea(depth)
def charge_hours(kw=500): return USABLE / (kw * .9)
if __name__ == "__main__":
    for v in vessel_checks(): print({k: round(x, 2) if isinstance(x, float) else x for k, x in v.items()})
    b = balance(); print([(n, round(m), round(d), x, z) for n, m, d, x, z in b.pop("items")]); print({k: round(v, 3) for k, v in b.items()}, flooding())
    print(top_speed(), sprint(), range_table(), [round(propulsion(k)[1], 2) for k in (3, 5, 8, 14)], ENVELOPE, WETTED)
    for n in [None] + [t[0] for t in THRUSTERS]:
        s = np.linalg.svd(control_matrix(n) / np.array([[1, 1, 1, 10, 10, 10]]).T, compute_uv=False); print(n, len(s), round(s.min(), 2))
    print(hover(), swordfish(), guard_bar(), ring_survives(), clamp(), module_net())

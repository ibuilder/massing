"""GROUND-USE: a shop, cafe or office at street level under apartments.

What this proves, and what each mutation would have let through:
  1. the lift and the stair stand in the SAME place at grade as on every floor above
  2. the apartments are shared over the floors ABOVE the shop, not over the whole building
  3. the commercial area is the shop plus its stockroom, and it is what the model draws
  4. a building that cannot hold the use is refused, with a reason, instead of drawn badly
  5. the taller shop storey is spent out of the height limit rather than added on top of it
  6. the model carries the taller storey, the shopfront and both street doors
Run: PYTHONPATH=src ./.venv/bin/python test_ground_layout.py"""
import copy
import os
import tempfile
import warnings

warnings.filterwarnings("ignore")

import ifcopenshell  # noqa: E402

from aec_data import floor_layout as fl  # noqa: E402
from aec_data import ground_layout as gl  # noqa: E402
from aec_data import massing  # noqa: E402

PLATES = [(12.0, 15.0), (15.0, 18.0), (18.0, 18.0), (20.0, 19.8), (24.0, 19.8),
          (30.0, 19.8), (36.0, 19.8), (45.0, 19.8), (60.0, 19.8)]
KEYS = ("cx", "cy", "w", "d")


def _aligned(plans):
    """True when the ground floor's core and second stair sit exactly where the floor above has them."""
    g, above = plans[0], plans[1]
    return (g["core"] == above["core"]
            and {k: g["stair2"][k] for k in KEYS} == {k: above["stair2"][k] for k in KEYS})


# --- 1. the core and the stair come down in the same place --------------------------------------
checked = 0
for fw, fd in PLATES:
    m = {"plate_w": fw, "plate_d": fd, "floors": 6, "units": 30, "net_sellable_m2": 30 * 70.0}
    plans = fl.plan_floors(m, core=True, ground_use="retail")
    assert len(plans) == 6 and plans[0]["ground_use"] == "retail", (fw, fd)
    assert _aligned(plans), f"{fw}x{fd}: a lift cannot move sideways between storeys"
    checked += 1
assert checked == len(PLATES)

# MUTATION: nudge the ground floor's core half a metre. The alignment test must refuse it, or it is
# asserting nothing — a core that drifts between storeys is the one defect this plan exists to avoid.
moved = copy.deepcopy(fl.plan_floors({"plate_w": 24.0, "plate_d": 19.8, "floors": 6, "units": 30,
                                      "net_sellable_m2": 2100.0}, core=True, ground_use="retail"))
moved[0]["core"]["cx"] += 0.5
assert not _aligned(moved), "a core moved between storeys must NOT read as aligned"

# --- 2. the apartments go on the floors ABOVE ----------------------------------------------------
m = {"plate_w": 24.0, "plate_d": 19.8, "floors": 8, "units": 40, "net_sellable_m2": 3000.0}
plain = fl.plan_floors(dict(m), core=True)
shop = fl.plan_floors(dict(m), core=True, ground_use="retail")
assert not shop[0]["units"], "the shop floor holds no apartments"
assert sum(len(p["units"]) for p in shop) < sum(len(p["units"]) for p in plain), \
    "giving a floor to a shop must cost apartments"
# every apartment floor still carries units; only the ground floor is empty
assert all(p["units"] for p in shop[1:]), "no apartment floor may come back empty"

# MUTATION: share the program over ALL the floors, the ground floor included. The drawn total then
# differs from the one above, which is how a proforma comes to price units the model never drew.
as_if_all = fl._split(40, 8)
assert as_if_all != fl._split(40, 7), "sharing over 8 floors must differ from sharing over 7"

# --- 3. the commercial area is the shop plus its stockroom, and the model draws it ----------------
for fw, fd in PLATES:
    p = gl.plan_ground(fw, fd)
    want = round(p["shop"]["area_m2"] + (p["boh"]["area_m2"] if p["boh"] else 0.0), 1)
    assert abs(p["commercial_m2"] - want) < 0.05, (fw, fd, p["commercial_m2"], want)
    assert p["shop"]["w"] >= gl.MIN_SHOP_W and p["shop"]["area_m2"] >= gl.MIN_SHOP_M2, (fw, fd)
    # the shop, the lobby and the core never overlap: the shop and lobby stop at the core's front face
    assert p["shop"]["cy"] + p["shop"]["d"] / 2 <= p["core"]["cy"] - p["core"]["d"] / 2 + 1e-9
    assert p["lobby"]["cy"] + p["lobby"]["d"] / 2 <= p["core"]["cy"] - p["core"]["d"] / 2 + 1e-9
    assert p["shop"]["cx"] - p["shop"]["w"] / 2 >= p["lobby"]["cx"] + p["lobby"]["w"] / 2 - 1e-9
    # and both reach the street, which is what makes the shopfront and the lobby door real
    assert abs((p["shop"]["cy"] - p["shop"]["d"] / 2) - (p["lobby"]["cy"] - p["lobby"]["d"] / 2)) < 1e-9

# --- 4. a building that cannot hold the use is refused, with a reason -----------------------------
assert gl.problem(6.0, 18.0, "retail"), "a 6 m frontage cannot hold a shop and the way in"
assert gl.problem(24.0, 19.8, "warehouse"), "an unknown use must be refused by name"
assert gl.problem(5.5, 15.0, "retail", walkup=True), "an 18 ft walk-up has no frontage for a shop"
assert gl.problem(10.0, 15.0, "retail", walkup=True) is None, "a 33 ft walk-up does"
assert gl.problem(24.0, 19.8, "retail") is None, "and an ordinary plate is not refused"
for bad in [(6.0, 18.0, "retail"), (24.0, 19.8, "warehouse")]:
    assert fl.plan_floors({"plate_w": bad[0], "plate_d": bad[1], "floors": 6, "units": 30,
                           "net_sellable_m2": 2100.0}, core=True, ground_use=bad[2]) == [], bad
# one floor cannot be both the shop and the apartments
assert fl.plan_floors({"plate_w": 24.0, "plate_d": 19.8, "floors": 1, "units": 6,
                       "net_sellable_m2": 420.0}, core=True, ground_use="retail") == []

# --- 5. the taller storey is spent OUT OF the height limit ----------------------------------------
lot = {"lot_width": 30.0, "lot_depth": 30.0, "far": 12.0, "coverage_max": 0.95, "side_setback": 2.0,
       "floor_to_floor": 3.2, "avg_unit_m2": 75.0}
# Swept densely rather than at a handful of round limits: at a limit that is an exact multiple of the
# residential height the two rules AGREE (and float division makes 16.0 // 3.2 == 4.0, not 5), so a
# sparse set of round numbers measures almost nothing. 51 limits, 0.5 m apart.
LIMITS = [round(15.0 + 0.5 * i, 1) for i in range(51)]
over = 0
for limit in LIMITS:
    got = massing.compute_massing({**lot, "height_limit": limit, "ground_use": "retail"})
    assert got["building_height_m"] <= limit + 1e-6, (limit, got["building_height_m"])
    assert got["ground_floor_to_floor"] == gl.GROUND_F2F
    # MUTATION: the old arithmetic divided the WHOLE limit by the residential height. Count the floors
    # that way and measure the building it describes — where that is taller than the limit, the old
    # rule was describing an ILLEGAL building, which is the defect this fix exists for.
    as_if_uniform = int(limit // lot["floor_to_floor"])
    if gl.GROUND_F2F + (as_if_uniform - 1) * lot["floor_to_floor"] > limit + 1e-6:
        over += 1
        assert got["floors"] < as_if_uniform, (limit, got["floors"], as_if_uniform)
# 16 of 51 when this was written. Floored well under that so an unrelated change to the plate or the
# FAR does not red the build, but high enough that a silent return to uniform arithmetic cannot pass.
assert over >= 10, f"the uniform rule must be shown over the limit on many cases, not {over}"
# and the apartments programmed exclude the floor the shop takes
a = massing.compute_massing({**lot, "height_limit": 25.6})
b = massing.compute_massing({**lot, "height_limit": 25.6, "ground_use": "retail"})
assert b["units"] < a["units"], "a shop must cost programmed apartments, not come free"

# --- 6. the model: the taller storey, the shopfront, both street doors, the three rooms -----------
mm = massing.compute_massing({**lot, "height_limit": 30.0, "ground_use": "retail"})
fl.reconcile_units(mm, units=True, unit_layout="corridor", core=True, ground_use="retail")
# mkdtemp, not mktemp: mktemp hands back a name without creating it, and CodeQL rightly flags
# the create-after-name race (py/insecure-temporary-file). A private directory has no window.
out = os.path.join(tempfile.mkdtemp(prefix="ground_use_"), "ground_use.ifc")
massing.generate_ifc(mm, out, "Ground use", frame=True, units=True, envelope=True, core=True,
                     unit_layout="corridor", ground_use="retail")
s = ifcopenshell.open(out)
levels = sorted(x.Elevation for x in s.by_type("IfcBuildingStorey"))
assert abs(levels[1] - gl.GROUND_F2F) < 1e-6, f"level 2 sits on the taller shop storey: {levels[1]}"
assert all(abs((levels[i + 1] - levels[i]) - mm["floor_to_floor"]) < 1e-6
           for i in range(1, len(levels) - 1)), "every floor above is the residential height"
ground = {x.LongName for x in s.by_type("IfcSpace") if (x.Name or "").startswith("L1 ")}
assert ground == {"Shop", "Residential lobby", "Stockroom"}, ground
doors = [d.Name for d in s.by_type("IfcDoor") if d.Name]
assert "Residential street door" in doors and "Shop street door" in doors, doors
plans = fl.plan_floors({**mm, "units": mm["units_program"]}, core=True, ground_use="retail")
front = [w for w in s.by_type("IfcWindow")
         if w.OverallWidth and abs(w.OverallWidth - plans[0]["shop"]["w"] * 0.95) < 0.01]
assert len(front) == 1, f"exactly one shopfront, got {len(front)}"
assert abs(front[0].OverallHeight - (min(gl.STOREFRONT_HEAD, gl.GROUND_F2F - 0.4)
                                    - gl.STOREFRONT_SILL)) < 1e-6, front[0].OverallHeight
# the drawing reads the same plan the model and the price do
o = fl.outline(mm["plate_w"], mm["plate_d"], plans[0])
assert [r["name"] for r in o["rooms"]] == ["Shop", "Residential lobby", "Stockroom"], o["rooms"]
assert not o["units"], "a shop floor has no apartments to draw"

print(f"GROUND-USE OK - {checked} plate shapes keep the core and stair aligned at grade; the shop is "
      f"refused where it does not fit; the taller storey comes out of the height limit, and the uniform rule it replaces "
      f"describes an over-height building on {over} of {len(LIMITS)} "
      "limits tested; the model carries it, the shopfront and both street doors")

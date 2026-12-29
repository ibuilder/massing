"""Engineering limits. If a dimension changes and breaks the boat, this is where it shows."""
import numpy as np, pytest
from ondine import naval as n

@pytest.mark.parametrize("v", n.vessel_checks(), ids=lambda v: v["name"])
def test_pressure_vessel(v):
    assert v["sf"] >= 1.5, "yield"; assert v["buckling_sf"] >= 1.5, "buckling"
def test_formula_matches_a_real_hull():
    # Limiting Factor: 90 mm titanium, certified for full depth and tested to 14,000 m equivalent
    assert n.sphere_stress(n.pressure(14000), .75, .09) < 828
def test_foam_fits(): assert n.balance()["foam_use"] <= .85
def test_floats_level_and_upright():
    b = n.balance(); assert abs(b["trim_deg"]) < 1; assert b["BG"] > .3
def test_one_flooded_sphere_still_rises(): assert n.flooding()["net"] > 5
def test_speed(): assert n.top_speed() >= 14; assert n.sprint()["seconds"] < 180
@pytest.mark.parametrize("lost", [None] + [t[0] for t in n.THRUSTERS])
def test_full_control_after_losing_any_thruster(lost): assert np.linalg.matrix_rank(n.control_matrix(lost), tol=1) == 6
def test_holds_position_across_a_current(): assert n.hover()["side_current_kn"] >= .5
def test_guard_bar_stops_a_swordfish(): assert n.guard_bar() >= n.swordfish()
def test_station_runs_on_any_one_source():
    L, S = n.LOADS, n.SOURCES; need = L["hotel"] + L["compute"] + L["charge_single"]
    for s in ("reactor_a", "reactor_b", "cable"): assert S[s] >= 1.1 * need
    assert n.BATT_KWH * .8 / L["safety"] > 24 * 14
def test_ring_stays_connected(): assert n.ring_survives() == []
def test_station_stays_down(): assert n.module_net() > 20
def test_mating_trunk_carries_the_clamp(): assert n.clamp()["trunk_stress"] < 828 / 1.5

from ondine import services as sv
def test_mist_lasts(): assert sv.MIST["sub_l"] / (3 * sv.MIST["head"]) > 300 and sv.MIST["sta_l"] / (5 * sv.MIST["head"]) > 300 and sv.MIST["dock_l"] / (2 * sv.MIST["head"]) > 240
def test_water_lasts_a_mission(): assert sv.water_days() >= 10
def test_services_fit_the_interior_weight(): assert sv.sub_mass() < .25 * 56

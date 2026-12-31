"""GROUND-USE, the API half: what the sentence is read as, what the shop is priced at, and the code
checks the street level gets that an apartment floor does not.

The geometry is gated in `services/data/test_ground_layout.py`. This file gates the three places the
ground floor meets the rest of the product, each with the mutation that would have let it through:

  1. the brief reads "over a cafe" as a cafe to DRAW, and still refuses parking
  2. the shop is priced as a second income stream on the area the model draws, and costs its own rate
  3. the street level is screened on its own occupancy, exits and separation — not as apartments

Run: cd services/api && PYTHONPATH="src:../data/src" ./.venv/bin/python test_ground_use.py
"""
import copy
import sys

sys.path.insert(0, "src")
sys.path.insert(0, "../data/src")

from aec_api import nyc_code_screen as ncs
from aec_api.conceptual_estimate import COST_PER_SF
from aec_api.quickstart import GROUND_HEARD, read_brief
from aec_api.routers.generate import M2_TO_SF, MassingIn, _proforma_seed
from aec_data.floor_layout import plan_floors, reconcile_units
from aec_data.massing import compute_massing

LOT = {"lot_width": 30.0, "lot_depth": 30.0, "far": 5.0, "coverage_max": 0.75, "side_setback": 2.0,
       "front_setback": 0.0, "rear_setback": 0.0, "height_limit": 30.0, "floor_to_floor": 3.2,
       "avg_unit_m2": 75.0}


def built(use: str) -> tuple[dict, list[dict]]:
    m = compute_massing({**LOT, **({"ground_use": use} if use else {})})
    reconcile_units(m, units=True, unit_layout="corridor", core=True, ground_use=use)
    return m, plan_floors({**m, "units": m["units_program"]}, core=True, ground_use=use)


# --- 1. the sentence ------------------------------------------------------------------------------
cases = {"20 apartments over a cafe": "cafe", "30 apartments with a shop on the ground floor": "retail",
         "12 apartments above a coworking office": "office", "40 units over a bodega": "retail",
         "18 apartments over a restaurant": "cafe", "25 apartments with a roof deck": ""}
for text, want in cases.items():
    got = read_brief(text)
    assert got["ground_use"] == want, (text, got["ground_use"], want)
    if want:
        assert GROUND_HEARD[want] in got["heard"], (text, got["heard"])
        assert not got["not_drawn"], f"{text}: a use that IS drawn must leave the refusal list"
# a restaurant is a cafe and not a shop: assembly, not mercantile, and the difference is the exits
assert read_brief("18 apartments over a restaurant")["ground_use"] == "cafe", \
    "the cafe pattern must be matched BEFORE the retail one"
# what is still not drawn still says so — the list was never meant to be empty, only true
parked = read_brief("40 units over ground-floor retail and parking")
assert parked["ground_use"] == "retail" and parked["not_drawn"] == ["parking"], parked

# --- 2. the money ----------------------------------------------------------------------------------
base = MassingIn(**{**LOT, "units": True, "core": True, "unit_layout": "corridor", "envelope": True})
plain_m, _ = built("")
plain = _proforma_seed(base, plain_m)["assumptions"]["operations"]
assert plain["commercial_income_annual"] == 0, "no shop, no commercial rent"

for use, key in (("retail", "retail"), ("cafe", "retail"), ("office", "office")):
    body = base.model_copy(update={"ground_use": use})
    m, _ = built(use)
    ops = _proforma_seed(body, m)["assumptions"]["operations"]
    want = round(m["commercial_m2"] * M2_TO_SF * body.rent_psf_year)
    # COMMERCIAL-OCC: base rent on a lease, so it seeds `commercial_income_annual`. It was seeded
    # into `other_income_annual` until 2026-12-31, where three consumers multiplied it by the
    # RESIDENTIAL occupancy curve.
    assert ops["commercial_income_annual"] == want, (use, ops["commercial_income_annual"], want)
    assert ops["commercial_income_annual"] > 0, use
    assert ops.get("other_income_annual", 0) == 0, (use, "the shop is not ancillary income")
    assert ops["commercial_occ"] == 1.0, (use, "one shop on one lease is let or it is not")
    # the apartment rent is unchanged by the shop: it is a second stream, not a redefinition
    assert ops["potential_rent_annual"] == m["units"] * body.rent_per_unit_month * 12, use
    # opex follows BOTH streams, because a shop has running costs too
    assert ops["opex_annual"] == round((ops["potential_rent_annual"] + ops["commercial_income_annual"])
                                      * body.opex_ratio), use
    # and the shop is built at its own rate, taken from this repo's own cost table
    lines = {ln["name"]: ln["amount"] for ln in _proforma_seed(body, m)["assumptions"]["cost_lines"]}
    flat = m["buildable_gfa_sf"] * body.hard_cost_psf
    ratio = COST_PER_SF[key] / COST_PER_SF["multifamily"]
    comm_sf = m["commercial_m2"] * M2_TO_SF
    want_hard = round((m["buildable_gfa_sf"] - comm_sf) * body.hard_cost_psf + comm_sf * body.hard_cost_psf * ratio)
    assert lines["Hard costs"] == want_hard, (use, lines["Hard costs"], want_hard)
    # MUTATION: a flat rate over the whole building. It must DIFFER, or the ratio is doing nothing.
    assert abs(lines["Hard costs"] - round(flat)) > 1, f"{use}: the shop must not cost the apartment rate"

# --- 3. the code checks ------------------------------------------------------------------------------
IDS = {"ground_separation", "ground_exits", "ground_ceiling", "ground_egress_separate", "ground_use_zoning"}
for use in ("retail", "cafe", "office"):
    m, plans = built(use)
    r = ncs.screen(m, plans, wwr=0.4, envelope=True, slab_m=0.3, ground_use=use)
    ids = {c["id"] for c in r["checks"]}
    assert IDS <= ids, (use, IDS - ids)
    by = {c["id"]: c for c in r["checks"]}
    assert by["ground_egress_separate"]["status"] == "ok", use
    assert by["ground_ceiling"]["status"] == "ok", use
    assert by["ground_separation"]["status"] == "verify" and by["ground_separation"]["value"] == 1, use
    assert by["ground_use_zoning"]["status"] == "verify", use
    # every check still names the section it was read from
    assert all(c["section"] for c in r["checks"] if c["id"] in IDS), use
    # the standing note that the ground floor is not modelled stops being printed once it IS
    assert "its use, its exits" in r["assumes"][1], r["assumes"]
# with no ground floor, none of them appear and the old note comes back
m0, p0 = built("")
r0 = ncs.screen(m0, p0, wwr=0.4, envelope=True, slab_m=0.3)
assert not (IDS & {c["id"] for c in r0["checks"]}), "no shop, no shop checks"
assert "are not modelled" in r0["assumes"][1], r0["assumes"]

# a cafe is assembly and a shop is mercantile: four times the people out of the same floor
m, plans = built("retail")
shop_n = next(c for c in ncs._ground(plans[0], 4.3, 0.3) if c["id"] == "ground_exits")["value"]
cafe_n = next(c for c in ncs._ground({**plans[0], "ground_use": "cafe", "use_name": "Cafe"}, 4.3, 0.3)
              if c["id"] == "ground_exits")["value"]
assert cafe_n > shop_n * 2, (shop_n, cafe_n)

# MUTATION A: count the occupant load on the shop ALONE. The code's mercantile factor is GROSS and
# takes in the stockroom, so a shop-only area under-counts. On the plate above it only changes the
# number — both readings are over 49 — so the flip is asserted where it is real: measured over the
# plates the planner produces, four of nine cross the 49-occupant line between the two bases, and
# they are 24 to 30 m of frontage, which is an ordinary mid-block site rather than an edge case.
from aec_data import ground_layout as gl  # noqa: E402

flipped = []
for fw, fd in [(12.0, 15.0), (15.0, 18.0), (18.0, 18.0), (20.0, 19.8), (24.0, 19.8), (26.0, 19.8),
               (28.0, 19.8), (30.0, 19.8), (36.0, 19.8)]:
    pl = gl.plan_ground(fw, fd)
    gross = next(c for c in ncs._ground(pl, 4.3, 0.3) if c["id"] == "ground_exits")
    thin = copy.deepcopy(pl); thin["commercial_m2"] = thin["shop"]["area_m2"]
    only = next(c for c in ncs._ground(thin, 4.3, 0.3) if c["id"] == "ground_exits")
    assert only["value"] <= gross["value"], (fw, fd)      # the stockroom can only add people
    if only["status"] == "ok" and gross["status"] == "fail":
        flipped.append((fw, fd, only["value"], gross["value"]))
assert len(flipped) >= 4, \
    f"the gross basis must change the VERDICT on several ordinary plates, not just the number: {flipped}"
assert all(24.0 <= fw <= 30.0 for fw, _, _, _ in flipped), flipped

# MUTATION B: pull the lobby back off the street. The apartments then reach the pavement only through
# the shop, which is the one thing this plan is arranged to avoid, and the check must say so.
cut = copy.deepcopy(plans[0]); cut["lobby"]["cy"] += 1.0; cut["lobby"]["d"] -= 2.0
blocked = next(c for c in ncs._ground(cut, 4.3, 0.3) if c["id"] == "ground_egress_separate")
assert blocked["status"] == "fail", "a lobby that does not reach the street must NOT read as ok"

# --- 4. the building the API refuses -----------------------------------------------------------------
from fastapi import HTTPException  # noqa: E402

from aec_api.routers.generate import _structure_and_units  # noqa: E402

narrow = {**LOT, "lot_width": 10.0, "lot_depth": 20.0, "coverage_max": 0.95, "side_setback": 2.0}
body = MassingIn(**{**narrow, "units": True, "core": True, "unit_layout": "corridor", "ground_use": "retail"})
mm = compute_massing(body.model_dump())
try:
    _structure_and_units(mm, body)
    refused = ""
except HTTPException as exc:
    refused = str(exc.detail)
assert refused and ("frontage" in refused or "two floors" in refused), \
    f"a lot too narrow for a shop must be refused with a reason, got {refused!r}"

print("GROUND-USE API OK - the brief reads a shop, cafe or office as something to draw and still "
      "refuses parking; the shop is a second income stream priced on the drawn area at its own build "
      "rate; the street level is screened on its own occupancy, with the gross-area and lobby "
      "mutations both red")

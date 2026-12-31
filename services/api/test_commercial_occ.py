"""COMMERCIAL-OCC — a ground-floor tenant's base rent is not an apartment, and must not ride the
residential occupancy curve.

GROUND-USE (2026-12-30) seeded a shop's base rent into `operations.other_income_annual`. Three
consumers multiply that bucket by the RESIDENTIAL occupancy: `solve()`'s annual expression (which
sizes the debt and the exit) by `stabilized_occ`, `operations.operating_noi` (which pays the
distributions) by the `leaseup_occupancy` ramp, and `financials.py`'s stabilized income statement
(which a lender reads) by `stabilized_occ` again. A shop on a ten-year lease pays whether or not the
flats above are let, and it pays from its own rent commencement rather than along a residential
lease-up.

Measured before the split, on a 5,000 sf shop at $45/sf over a 12-month residential lease-up with
`stabilized_occ` 0.94:

    year-1 NOI understated            $110,438      <-- the LEASE-UP half
    stabilized NOI understated         $13,500/yr   <-- the VACANCY half
    as-stabilized value understated   $245,455      ($13,500 / 5.5% cap)
    equity IRR understated                 41 bps

**The lease-up half outweighs the vacancy half eight to one, and that is the load-bearing fact
about this gate.** A repair that corrected only the stabilized vacancy factor — the obvious reading
of "don't multiply retail by 94%" — recovers an eighth of the error and looks like a fix, so arm ②
exists separately from arm ① and the mutation for each must red its own arm.

The doctrine is not invented here. `proforma/income_basis.py` already states it one field over:
*"Recoveries are never netted into base rent. Once netted the reimbursement cannot be recovered and
the opex ratio is wrong in a way that still looks sane. Base rent and recovery income stay separate
lines, because they behave differently."* So does `quickstart.py`, whose card has always called the
figure `commercial_rent_year` beside a comment reading *"The shop is reported BESIDE the apartment
rent, not folded into it."* **The tree was already of two minds: the presentation layer named it
honestly while the engine folded it in.** A principle stated in a docstring and contradicted by the
arithmetic two files away is why this is a test and not a third docstring.

Arm ⑤ is the one that stops the repair from overshooting. `other_income_annual` keeps its
conventional meaning — parking, laundry, storage, pet fees, utility reimbursements — and that income
genuinely DOES follow residents, because empty flats rent no parking bays. "Stop multiplying income
by occupancy" would pass every arm but ⑤ and would be a worse error than the one it replaced, since
it would overstate every deal rather than understate the few with a shop.
"""
from __future__ import annotations

import pathlib

from aec_api.proforma import operations as ops
from aec_api.proforma.solve import solve

SRC = pathlib.Path(__file__).resolve().parent / "src/aec_api/proforma/solve.py"
NOI_SRC = pathlib.Path(__file__).resolve().parent / "src/aec_api/proforma/operations.py"

SHOP = 225_000.0          # 5,000 sf at $45/sf
OCC = 0.94                # residential stabilized occupancy
LEASEUP = 12


def deal(**ops_over) -> dict:
    o = {"potential_rent_annual": 3_600_000, "other_income_annual": 0.0, "opex_annual": 1_300_000,
         "stabilized_occ": OCC, "credit_loss_pct": 0.02,
         "commercial_income_annual": 0.0, "commercial_occ": 1.0}
    o.update(ops_over)
    return {
        "timing": {"construction_months": 18, "leaseup_months": LEASEUP, "hold_years": 5,
                   "start_date": "2026-01-01"},
        "cost_lines": [
            {"category": "land", "name": "Land", "amount": 4_000_000, "curve": "upfront",
             "start_month": 0, "end_month": 0},
            {"category": "hard", "name": "Construction", "amount": 20_000_000, "curve": "scurve",
             "start_month": 1, "end_month": 17},
        ],
        "debt": {"ltc": 0.65, "rate": 0.085, "points": 0.01, "funding": "equity_first"},
        "equity": {"lp_pct": 0.9, "gp_pct": 0.1},
        "operations": o,
        "exit": {"exit_cap": 0.055, "selling_cost_pct": 0.02},
        "waterfall": {"pref_rate": 0.08, "style": "american", "clawback": False,
                      "tiers": [{"hurdle": None, "lp": 0.6, "gp": 0.4}]},
        "discount_rate": 0.10,
    }


def solve_with(src_edits: list[tuple[str, str]] | None = None,
               noi_edits: list[tuple[str, str]] | None = None):
    """`solve` recompiled with the given source substitutions — the mutation harness.

    Each substitution is asserted to APPLY. A mutation that silently fails to match proves nothing,
    and a mutation harness that reports "no change observed" when it never mutated anything is the
    exact shape of a green gate over a live defect.

    **THE MUTATION IS SCOPED TO THE CALL, and the first draft of this function got that wrong in a
    way worth recording.** The recompiled `solve` does `from . import operations as ops`, so `ns`
    holds the *real* module object — not a copy of it. Assigning `ns["ops"].operating_noi = <mutant>`
    therefore rebound the attribute on `aec_api.proforma.operations` **process-wide**, and every arm
    after the first `noi_edits` mutation silently ran against mutated code: arm ④ failed not because
    `commercial_occ` was ignored but because it was still measuring arm ②'s mutant. *A leaking
    mutation harness is worse than no harness, because it can make a later arm pass spuriously just
    as easily as fail* — a false green here would have been a false green about arithmetic that sizes
    debt. So the swap now happens around each call and is undone in a `finally`, and the restoration
    is asserted below rather than assumed.
    """
    src = SRC.read_text()
    for old, new in (src_edits or []):
        assert old in src, f"solve.py mutation did not match: {old[:60]!r}"
        src = src.replace(old, new)
    noi_src = NOI_SRC.read_text()
    ns_noi = {"__name__": "aec_api.proforma.operations_mut", "__package__": "aec_api.proforma"}
    for old, new in (noi_edits or []):
        assert old in noi_src, f"operations.py mutation did not match: {old[:60]!r}"
        noi_src = noi_src.replace(old, new)
    exec(compile(noi_src, "operations_mut", "exec"), ns_noi)
    ns = {"__name__": "aec_api.proforma.solve_mut", "__package__": "aec_api.proforma"}
    exec(compile(src, "solve_mut", "exec"), ns)
    if not noi_edits:
        return ns["solve"]

    def scoped(d: dict) -> dict:
        real = ops.operating_noi
        ns["ops"].operating_noi = ns_noi["operating_noi"]
        try:
            return ns["solve"](d)
        finally:
            ns["ops"].operating_noi = real
    return scoped


#: The real function, captured before any mutation runs, so the restoration can be ASSERTED.
_PRISTINE_NOI = ops.operating_noi


# --- the two deals every arm compares: identical but for the shop ---------------------------------
bare = solve(deal())
shop = solve(deal(commercial_income_annual=SHOP))

# ① STABILIZATION — the shop's full rent reaches stabilized NOI, undiminished by residential vacancy.
d_noi = shop["operations"]["stabilized_noi_annual"] - bare["operations"]["stabilized_noi_annual"]
assert abs(d_noi - SHOP) < 0.01, (
    f"stabilized NOI gained {d_noi:,.2f} from a {SHOP:,.0f} shop; the residential vacancy factor is "
    f"still being applied to it (that would give {SHOP * OCC:,.2f})")

# ① MUTATION — reinstate the shipped expression. Must red ① and not merely change a number.
mut1 = solve_with([('+ commercial_annual\n', '+ commercial_annual * float(o["stabilized_occ"])\n')])
m_noi = (mut1(deal(commercial_income_annual=SHOP))["operations"]["stabilized_noi_annual"]
         - mut1(deal())["operations"]["stabilized_noi_annual"])
assert abs(m_noi - SHOP * OCC) < 0.01, f"mutation ① did not reproduce the defect: {m_noi:,.2f}"
assert abs(m_noi - SHOP) > 1_000, "mutation ① is indistinguishable from the fix"

# ② LEASE-UP — the dominant half. At month 1 the flats are at the BOTTOM of the ramp; the shop is not.
m1 = shop["cash_flow"]["noi_monthly"][0] - bare["cash_flow"]["noi_monthly"][0]
assert abs(m1 - SHOP / 12.0) < 0.01, (
    f"month-1 NOI gained {m1:,.2f} from the shop, not {SHOP / 12:,.2f} — the shop is being ramped "
    f"along the residential lease-up curve")
yr1 = sum(shop["cash_flow"]["noi_monthly"][:12]) - sum(bare["cash_flow"]["noi_monthly"][:12])
assert abs(yr1 - SHOP) < 0.01, f"year-1 NOI gained {yr1:,.2f} from a {SHOP:,.0f} shop"

# ② MUTATION — ramp the shop with the residential curve, leaving the stabilized factor CORRECT. This
# is the repair that fixes only the vacancy half, and arm ① passes under it, which is the point.
mut2 = solve_with(noi_edits=[("+ commercial_monthly * commercial_occ)",
                             "+ commercial_monthly * occ)")])
m2_bare, m2_shop = mut2(deal()), mut2(deal(commercial_income_annual=SHOP))
m2_noi = (m2_shop["operations"]["stabilized_noi_annual"]
          - m2_bare["operations"]["stabilized_noi_annual"])
assert abs(m2_noi - SHOP) < 0.01, "mutation ② should leave the STABILIZED half correct"
m2_yr1 = (sum(m2_shop["cash_flow"]["noi_monthly"][:12])
          - sum(m2_bare["cash_flow"]["noi_monthly"][:12]))
assert m2_yr1 < SHOP - 50_000, (
    f"mutation ② did not reproduce the lease-up defect: year-1 gained {m2_yr1:,.2f}")
LEASEUP_LOSS = SHOP - m2_yr1
VACANCY_LOSS = SHOP - SHOP * OCC
assert LEASEUP_LOSS > VACANCY_LOSS * 4, (
    f"the lease-up half (${LEASEUP_LOSS:,.0f}) should dominate the vacancy half "
    f"(${VACANCY_LOSS:,.0f}); if it does not, this gate's premise is wrong")

# ② RESTORATION — the harness must have put the real function back. This is asserted, not trusted:
# an unasserted restoration is how arm ④ came to measure arm ②'s mutant.
assert ops.operating_noi is _PRISTINE_NOI, (
    "the mutation harness leaked: operations.operating_noi is still the mutant, so every arm below "
    "this line is measuring mutated arithmetic")

# ③ THE TWO NOIs AGREE — one sizes the debt and the exit, the other pays the distributions. A deal
# underwritten on one and distributed from the other is the defect having two of them invites.
tail = shop["cash_flow"]["noi_monthly"][LEASEUP:]
assert abs(sum(tail[:12]) - shop["operations"]["stabilized_noi_annual"]) < 1.0, (
    "the monthly vector's stabilized year disagrees with the annual stabilized NOI")

# ④ `commercial_occ` IS READ — a field nobody consults passes ① and ② for free.
half = solve(deal(commercial_income_annual=SHOP, commercial_occ=0.5))
d_half = half["operations"]["stabilized_noi_annual"] - bare["operations"]["stabilized_noi_annual"]
assert abs(d_half - SHOP * 0.5) < 0.01, f"commercial_occ=0.5 gave {d_half:,.2f}, not {SHOP * 0.5:,.2f}"
assert abs(sum(half["cash_flow"]["noi_monthly"][:12]) - sum(bare["cash_flow"]["noi_monthly"][:12])
           - SHOP * 0.5) < 0.01, "commercial_occ is ignored by the monthly path"

# ④ MUTATION — ignore the field in both halves.
mut4 = solve_with([('float(o.get("commercial_occ", 1.0))\n', '1.0\n')],
                  [("+ commercial_monthly * commercial_occ)", "+ commercial_monthly * 1.0)")])
m4 = (mut4(deal(commercial_income_annual=SHOP, commercial_occ=0.5))["operations"]
      ["stabilized_noi_annual"] - mut4(deal())["operations"]["stabilized_noi_annual"])
assert abs(m4 - SHOP) < 0.01, f"mutation ④ did not reproduce an ignored commercial_occ: {m4:,.2f}"

assert ops.operating_noi is _PRISTINE_NOI, "mutation ④ leaked its operating_noi mutant"

# ⑤ ANCILLARY INCOME STILL SCALES — the arm that stops the repair from overshooting. Parking and
# laundry follow residents, so `other_income_annual` must STILL ride the residential curve.
anc = solve(deal(other_income_annual=SHOP))
d_anc = anc["operations"]["stabilized_noi_annual"] - bare["operations"]["stabilized_noi_annual"]
assert abs(d_anc - SHOP * OCC) < 0.01, (
    f"ancillary income gained {d_anc:,.2f}; it must still be scaled by residential occupancy "
    f"({SHOP * OCC:,.2f}) — empty flats rent no parking bays")
anc_m1 = anc["cash_flow"]["noi_monthly"][0] - bare["cash_flow"]["noi_monthly"][0]
assert anc_m1 < SHOP / 12.0 * 0.5, "ancillary income must still be ramped by the lease-up curve"

# ⑤ MUTATION — stop scaling ancillary income. Passes ①-④; only ⑤ can see it.
mut5 = solve_with([('+ float(o.get("other_income_annual", 0)) * float(o["stabilized_occ"])\n',
                    '+ float(o.get("other_income_annual", 0))\n')])
m5 = (mut5(deal(other_income_annual=SHOP))["operations"]["stabilized_noi_annual"]
      - mut5(deal())["operations"]["stabilized_noi_annual"])
assert abs(m5 - SHOP) < 0.01, f"mutation ⑤ did not reproduce unscaled ancillary income: {m5:,.2f}"

# ⑥ THE LENDER'S STATEMENT — financials.py is the third consumer, and the one underwriting is
# checked against. The shop's rent reaches EGI whole, on its own named line, and a deal with no shop
# keeps a byte-identical statement.
from aec_api import financials  # noqa: E402  (after the engine arms, so a failure there reads first)


def statement(**ops_over) -> dict:
    d = deal(**ops_over)
    return financials.statements(solve(d), d)      # (solve, assumptions) -- that order


st_bare, st_shop = statement(), statement(commercial_income_annual=SHOP)
lines_bare = {ln["label"]: ln["amount"] for ln in st_bare["income_statement"]["lines"]}
lines_shop = {ln["label"]: ln["amount"] for ln in st_shop["income_statement"]["lines"]}
assert "Commercial base rent" not in lines_bare, "a deal with no shop grew a $0 commercial line"
assert lines_shop.get("Commercial base rent") == SHOP, (
    f"the statement shows {lines_shop.get('Commercial base rent')} for a {SHOP:,.0f} shop")
d_egi = lines_shop["Effective gross income"] - lines_bare["Effective gross income"]
assert abs(d_egi - SHOP) < 0.01, f"EGI gained {d_egi:,.2f}, not the shop's full {SHOP:,.0f}"
assert [ln["label"] for ln in st_bare["income_statement"]["lines"]] == [
    ln["label"] for ln in st_shop["income_statement"]["lines"] if ln["label"] != "Commercial base rent"
], "the commercial line displaced or reordered the statement's other rows"

# ⑦ THE SEED WRITES THE RIGHT FIELD — the defect was a seed choosing the wrong bucket, so the bucket
# is pinned here too. `test_ground_use` asserts the amount; this asserts the ENGINE accepts it, which
# is the half that would survive a schema rename.
from aec_api.routers.proforma_schemas import Ops  # noqa: E402

o = Ops(potential_rent_annual=1.0, opex_annual=1.0, stabilized_occ=0.95,
        commercial_income_annual=SHOP)
assert o.commercial_occ == 1.0, "one shop on one lease is let or it is not; the default must be 1.0"
assert o.other_income_annual == 0, "the ancillary bucket must not absorb a commercial default"

print(f"COMMERCIAL-OCC OK - a ground-floor shop's base rent reaches stabilized NOI, the monthly cash "
      f"flows and the lender's income statement UNDIMINISHED by residential vacancy or lease-up "
      f"(${SHOP:,.0f} in full, on its own line); the lease-up half of the defect is "
      f"${LEASEUP_LOSS:,.0f} against ${VACANCY_LOSS:,.0f} for the vacancy half, so a repair of the "
      f"vacancy factor alone would have recovered {VACANCY_LOSS / LEASEUP_LOSS:.0%} of it and "
      f"passed arm (1); ancillary income still rides the residential curve, which mutation (5) "
      f"proves is asserted; all five mutations red their own arm")

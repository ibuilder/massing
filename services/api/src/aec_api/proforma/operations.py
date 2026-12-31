"""Operating proforma (lease-up → stabilized NOI) and reversion (sale at exit cap)."""
from __future__ import annotations

import numpy as np


def leaseup_occupancy(months: int, leaseup_months: int, stabilized_occ: float) -> np.ndarray:
    """Linear lease-up from 0 to stabilized over leaseup_months, then flat."""
    occ = np.full(months, stabilized_occ)
    n = min(leaseup_months, months)
    if n > 0:
        occ[:n] = np.linspace(stabilized_occ / n, stabilized_occ, n)
    return occ


def operating_noi(months: int, potential_rent_monthly: float, other_income_monthly: float,
                  opex_monthly: float, leaseup_months: int, stabilized_occ: float,
                  credit_loss_pct: float = 0.0, commercial_monthly: float = 0.0,
                  commercial_occ: float = 1.0) -> np.ndarray:
    """Monthly NOI vector over the operating period.

    THREE income streams, and the third one does NOT ride the residential curve. `potential_rent`
    and `other_income` are both multiplied by `leaseup_occupancy` — correct for apartments and for
    the ancillary income that follows residents, since empty flats rent no parking bays.
    `commercial_monthly` is multiplied by its own flat `commercial_occ` instead, because a
    ground-floor tenant's obligation is a lease, not a lease-up: the shop pays from its own rent
    commencement whether or not the flats above are let.

    COMMERCIAL-OCC. Measured before the split, on a 5,000 sf shop at $45/sf over a 12-month
    residential lease-up: **year-1 NOI understated $110,438** and stabilized NOI $13,500/yr, which is
    $245,455 of as-stabilized value at a 5.5% cap. The lease-up half dominates the stabilization
    half by eight to one, which is why the fix is the CURVE and not just the vacancy factor — a
    change that only corrected `stabilized_occ` would have recovered an eighth of the error and
    looked like a fix.

    Credit loss is deliberately NOT applied to the commercial stream here, matching the treatment
    `other_income` has always had. Tenant default is real and belongs in this model eventually, but
    it is a second correction, and one correction at a time is how a correction stays checkable.
    """
    occ = leaseup_occupancy(months, leaseup_months, stabilized_occ)
    egi = (potential_rent_monthly * occ * (1 - credit_loss_pct) + other_income_monthly * occ
           + commercial_monthly * commercial_occ)
    return egi - opex_monthly


def reversion(stabilized_noi_annual: float, exit_cap: float, selling_cost_pct: float,
              loan_payoff: float) -> dict:
    gross = stabilized_noi_annual / exit_cap if exit_cap else 0.0
    selling = gross * selling_cost_pct
    net = gross - selling - loan_payoff
    return {"gross_sale": gross, "selling_costs": selling, "loan_payoff": loan_payoff,
            "net_proceeds": net}

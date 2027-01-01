"""Proforma input contract — the Pydantic models that validate a development deal and double as the
OpenAPI schema. Split out of the router so the endpoints stay focused on wiring; the pure engine
(`aec_api.proforma`) consumes the `Assumptions.model_dump()` these produce."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _StrictModel(BaseModel):
    """Base for every proforma input: an unknown field is a 400, not a silent default.

    Pydantic's default for unknown keys is `extra="ignore"` — it drops them and returns 200. On a money
    contract that is the worst possible behaviour, and it was demonstrable rather than theoretical:

        Waterfall(pref_rat=0.10, clawbck=True)   ->   accepted, HTTP 200
                                                      pref_rate = 0.08   (the default)
                                                      clawback  = False  (the default)

    The caller asked for a 10% pref with clawback ON and the engine priced an 8% pref with clawback
    OFF, with no exception, no warning and no field in the response saying so. A typo in an API client,
    a renamed field on one side of a deploy, or a hand-written cURL is enough.

    `extra="forbid"` turns each of those into a 422 naming the offending key. A rejected request is
    visible and gets fixed in minutes; a silently-defaulted one is priced, exported into a memo, and
    never questioned. Same reasoning as `clawback.status = unavailable` — refuse rather than invent.
    """

    model_config = ConfigDict(extra="forbid")


class Timing(_StrictModel):
    construction_months: int = Field(gt=0)
    leaseup_months: int = 0
    hold_years: float = Field(gt=0)
    start_date: str | None = None


class CostLine(_StrictModel):
    category: Literal["land", "hard", "soft", "contingency", "fee"]
    name: str
    amount: float = 0
    curve: Literal["scurve", "linear", "upfront"] = "scurve"
    start_month: int = 0
    # None = "runs to the end of construction", which is what the engine's own default has always
    # meant (`monthly_uses` reads `ln.get("end_month", total_months - 1)`). This used to default to 0,
    # so the two defaults for one field disagreed and the schema's won for every API caller: a line
    # posted with start_month=3 and no end_month got end_month=0, spread_line saw e < s and returned
    # zeros, and the whole line vanished from the uses vector, total_uses, the loan sizing and every
    # return metric — with nothing reporting it. Same line as a raw dict scheduled correctly.
    end_month: int | None = None
    csi_code: str | None = None


class Debt(_StrictModel):
    ltc: float = Field(ge=0, le=1)
    rate: float = Field(ge=0)
    points: float = 0.0
    funding: Literal["equity_first", "pari_passu", "loan_first"] = "equity_first"
    # optional debt-sizing constraints; the loan is sized to the lesser of LTC and any of these
    max_ltv: float | None = Field(default=None, ge=0, le=1)        # loan ≤ ltv × stabilized value
    min_dscr: float | None = Field(default=None, gt=0)             # NOI / (loan × rate) ≥ dscr
    min_debt_yield: float | None = Field(default=None, gt=0)       # NOI / loan ≥ debt yield


class Equity(_StrictModel):
    lp_pct: float = Field(ge=0, le=1)
    gp_pct: float = Field(ge=0, le=1)


class Ops(_StrictModel):
    potential_rent_annual: float
    other_income_annual: float = 0         # ancillary: parking, laundry, storage, pet, utility reimb.
    opex_annual: float
    reserves_annual: float = 0.0           # capital reserves, deducted above NOI (U2)
    stabilized_occ: float = Field(gt=0, le=1)
    credit_loss_pct: float = 0.0
    # --- COMMERCIAL-OCC: a ground-floor tenant is not an apartment --------------------------------
    # Commercial BASE RENT is its own income stream and must not ride the residential occupancy
    # curve: a shop on a ten-year lease pays whether or not the flats above are let, and it pays from
    # ITS rent commencement, not along a residential lease-up ramp. `other_income_annual` above keeps
    # its conventional meaning -- ancillary income that genuinely does scale with residents, because
    # empty flats rent no parking bays and run no washing machines.
    #
    # The doctrine is not invented here. `proforma/income_basis.py` already states it one field over:
    # *"Recoveries are never netted into base rent. Once netted the reimbursement cannot be recovered
    # and the opex ratio is wrong in a way that still looks sane. Base rent and recovery income stay
    # separate lines, because they behave differently."* GROUND-USE broke that rule for a third kind
    # of income by folding a shop's base rent into the ancillary bucket.
    commercial_income_annual: float = 0
    #: Its OWN occupancy. Defaults to 1.0 because one shop is let or it is not -- there is no
    #: 6%-vacant single tenant. An underwriter with several suites lowers it; nothing infers it.
    commercial_occ: float = Field(default=1.0, ge=0, le=1)


class Exit(_StrictModel):
    exit_cap: float = Field(gt=0)
    selling_cost_pct: float = 0.0


class Tier(_StrictModel):
    hurdle: float | None = None
    lp: float
    gp: float


class Waterfall(_StrictModel):
    pref_rate: float = 0.08
    style: Literal["american", "european"] = "american"
    clawback: bool = False
    # Whether unpaid preferred return itself earns pref. Both are real deal terms and the difference
    # is money — over three unpaid periods at 10% it is ~10% more owed to the LP — so it is stated
    # rather than assumed. Defaults to the behaviour the waterfall has always documented.
    pref_accrual: Literal["compounding", "simple"] = "compounding"
    # WF-SPLIT's whole point is that the split basis is a PROJECT term, and this model is
    # `extra=forbid`, so without this field `Waterfall(..., split_basis="contributed")` raised
    # "Extra inputs are not permitted" and the setting could not be saved at all. Only the
    # per-request override worked — and the card told the reader "this project sets it with
    # waterfall.split_basis", which the API refused. *A setting the UI names and the schema forbids
    # is worse than an absent one: the reader believes it took.* The tests covered the override and
    # so never attempted a save, which is why nothing went red.
    split_basis: Literal["commitment", "contributed"] = "commitment"
    tiers: list[Tier]


class Tax(_StrictModel):
    income_tax_rate: float = Field(default=0.25, ge=0, le=1)     # ordinary rate on operating income
    depreciation_years: float = Field(default=27.5, gt=0)        # 27.5 residential · 39 commercial
    capital_gains_rate: float = Field(default=0.20, ge=0, le=1)  # long-term capital gains
    niit_rate: float = Field(default=0.038, ge=0, le=1)          # net investment income tax
    recapture_rate: float = Field(default=0.25, ge=0, le=1)      # §1250 depreciation recapture (≤25%)


class Assumptions(_StrictModel):
    timing: Timing
    cost_lines: list[CostLine]
    debt: Debt
    equity: Equity
    operations: Ops
    exit: Exit
    waterfall: Waterfall
    discount_rate: float = 0.10
    tax: Tax | None = None        # optional; financial statements use institutional defaults if absent
    #: R22-PROVENANCE — where each assumption CAME FROM, keyed by the same dotted path
    #: `sensitivity._set_path` and `monte_carlo` already use (`operations.potential_rent_annual`,
    #: `exit.exit_cap`, …), so a deal has ONE addressing scheme rather than two.
    #:
    #: This field has to exist for the citations to survive at all. Pydantic v2 defaults to
    #: `extra="ignore"`, so a `sources` block POSTed against the previous model was accepted with a
    #: 200 and then **silently dropped by `model_dump()`** before the scenario was stored — the
    #: caller had no way to tell their provenance had been discarded. Verified before this was added:
    #: `Assumptions(**deal_with_sources).model_dump()` did not contain the key.
    #:
    #: Values are `cited_answer` citation dicts (`cite_doc` / `cite_record` / `cite_rule` / `cite_ifc`),
    #: not a new shape — file, page and revision are already modelled there.
    sources: dict[str, list[dict]] | None = None

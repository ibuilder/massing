"""Distribution / equity-waterfall scenarios on the live investor cap table. Reuses the proforma
waterfall engine (pref -> return of capital -> IRR-hurdle promote tiers) at the LP/GP class level,
then allocates each side's take pro-rata across the actual `investor` records by commitment. Lets a
sponsor model "if we distribute $X (or this series), who gets what." Pure read-side; no writes."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .proforma.waterfall import run_waterfall

# sensible JV defaults when the proforma scenario has no waterfall block
_DEFAULT_TIERS = [{"hurdle": 0.08, "lp": 0.9, "gp": 0.1}, {"hurdle": None, "lp": 0.8, "gp": 0.2}]
_DEFAULT_PREF = 0.08


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _parse(s: Any, fallback: date) -> date:
    if not s:
        return fallback
    try:
        return datetime.fromisoformat(str(s)[:10]).date()
    except ValueError:
        return fallback


def _is_gp(cls: str) -> bool:
    return "GP" in (cls or "").upper()


#: The two bases a distribution can follow. WF-SPLIT asked whether `per_investor` should follow
#: contributed capital, follow commitments always, or become a per-project setting; this is the
#: third, which is the only one that does not re-decide somebody's operating agreement. The default
#: is `commitment` because that is what shipped, so no existing project's figures move.
#:
#: A third real structure exists and is deliberately NOT here: a separate return-of-capital tier on
#: contributions with the promote split on commitments. That is a different WATERFALL SHAPE, not a
#: different denominator, and offering it as a third value of this setting would be a name that does
#: not do what it says. *An enum is a promise that the values are alternatives of the same kind.*
_SPLIT_BASES = ("commitment", "contributed")
_DEFAULT_SPLIT = "commitment"
#: `lp_basis`/`gp_basis` spell the same two readings differently. One map, so the two
#: vocabularies meet in exactly one place.
#:
#: **The `committed` key is unreachable by construction today, and is kept deliberately.** A side
#: only enters `basis_split` when somebody on it holds differing shares of the two bases, which
#: requires capital CALLED on that side, which makes that side's basis `contributed` — so only the
#: second entry is ever looked up. It is not dead weight: `lp_basis` is a published field with two
#: values, the conjunction below is a product judgement that could be loosened, and a map missing
#: the other value would then silently classify it as a disagreement. Asserted as an invariant in
#: `test_distwaterfall.py`, which is also where the reasoning for the deleted prefix mutation is.
_WF_BASIS_AS_SPLIT = {"committed": "commitment", "contributed": "contributed"}


def _applied_split(requested: str, called: float, present: bool = True) -> tuple[str, str | None]:
    """The basis that can actually be applied to one class, and why it is not the one asked for.

    `contributed` over a class that has called nothing has no denominator. Returning the commitment
    share silently is precisely the defect WF-BASIS closed one level up — `lp_contrib = lp_called or
    lp_commit`, where the `or` made an unfunded deal indistinguishable from a funded one. So the
    substitution still happens, because there is no other number to divide by, and it is NAMED.

    `present` is whether the class has any investors, and it decides whether there is anything to
    SAY. An EMPTY class and an UNFUNDED one both have a zero denominator and take the same applied
    basis, and they are not the same fact: measured on an LP-only deal asking for `contributed`,
    this returned *"GP: nothing has been called on this class"* — a warning about a class the cap
    table does not have. That is the failure this item's own entry is about, arriving from the
    other direction: a sentence that is literally true, on a screen whose warnings have to stay
    worth reading. *A substitution nobody asked for needs no explanation.*"""
    if requested == "contributed" and not called:
        if not present:
            return _DEFAULT_SPLIT, None
        return _DEFAULT_SPLIT, ("nothing has been called on this class, so there is no contributed "
                                "share to allocate by and the commitment share was used instead")
    return requested, None


def _wf_params(db, pid: str, overrides: dict | None) -> dict:
    """Pull pref_rate / tiers / style / clawback / split_basis from the latest proforma scenario,
    then apply overrides."""
    from .marketing import _latest_scenario
    params = {"pref_rate": _DEFAULT_PREF, "tiers": _DEFAULT_TIERS, "style": "american",
              "clawback": False, "split_basis": _DEFAULT_SPLIT}
    s = _latest_scenario(db, pid)
    wf = (s.assumptions or {}).get("waterfall") if s else None
    if isinstance(wf, dict):
        if wf.get("pref_rate") is not None:
            params["pref_rate"] = _num(wf["pref_rate"])
        if wf.get("tiers"):
            params["tiers"] = wf["tiers"]
        if wf.get("style"):
            params["style"] = wf["style"]
        params["clawback"] = bool(wf.get("clawback", False))
        if wf.get("split_basis") in _SPLIT_BASES:
            params["split_basis"] = wf["split_basis"]
    for k in ("pref_rate", "tiers", "style", "clawback"):
        if overrides and overrides.get(k) is not None:
            params[k] = overrides[k]
    # Validated rather than passed through, on BOTH paths: an unrecognised value must not reach
    # `_slice` as a denominator selector, and it must not be echoed in the response either, where a
    # reader would take it for the basis that was used. A stored typo keeps the documented default.
    if overrides and overrides.get("split_basis") in _SPLIT_BASES:
        params["split_basis"] = overrides["split_basis"]
    return params


def scenario(db, pid: str, body: dict | None = None) -> dict[str, Any]:
    """Run a distribution scenario through the equity waterfall and allocate to investors.

    body: { distributable: [..], dates: [contribution_date, d1, d2, ...] }  (dates len = distributable+1)
          or { exit_amount, contribution_date, exit_date }  (single distribution).
    Optional waterfall overrides: pref_rate, tiers, style, clawback."""
    from . import capital
    from . import modules as me
    body = body or {}
    investors = me.list_records(db, "investor", pid, limit=100000) if "investor" in me.TABLES else []
    ct = capital.cap_table(investors)
    rows = ct["rows"]
    # Honour `cap_table`'s ownership rule rather than re-deriving one. A prospect drew a real
    # distribution share here — `share = lp_total * (commitment / lp_commit)` off a commitment nobody
    # had committed to — because these rows were filtered by CLASS and never by state.
    owning = [r for r in rows if r["counts_toward_ownership"]]
    lp = [r for r in owning if not _is_gp(r["investor_class"])]
    gp = [r for r in owning if _is_gp(r["investor_class"])]
    lp_commit = sum(r["commitment"] for r in lp)
    gp_commit = sum(r["commitment"] for r in gp)
    # no cap table -> nothing to allocate; return a clean zeroed scenario rather than a phantom split
    if lp_commit + gp_commit <= 0:
        return {
            "total_distributable": 0.0, "lp_contrib": 0.0, "gp_contrib": 0.0,
            "lp_distributions": 0.0, "gp_distributions": 0.0, "lp_irr": None, "gp_irr": None,
            "lp_equity_multiple": 0, "gp_equity_multiple": 0, "lp_unreturned": 0.0,
            "pref_rate": _DEFAULT_PREF, "style": "american", "periods": [], "per_investor": [],
            # `None`, not "committed": with no cap table there is no basis, and naming one would
            # describe a waterfall that did not run. Same rule as the zeroed figures beside it.
            "lp_basis": None, "gp_basis": None,
            "lp_commitment": 0.0, "gp_commitment": 0.0,
            "split_basis": _DEFAULT_SPLIT, "lp_split_basis": _DEFAULT_SPLIT,
            "gp_split_basis": _DEFAULT_SPLIT, "split_basis_notes": [],
            "split_mismatch": [], "basis_split": [],
            "note": "No investors with a commitment in the cap table — add investors to model distributions.",
        }
    # WHICH CAPITAL BASE THE WHOLE WATERFALL RUNS ON — and until WF-BASIS nothing said.
    #
    # The pref accrues on this figure, the return-of-capital tier returns it, and both IRRs and both
    # equity multiples are computed against it. The `or` falls back to the COMMITMENT when nothing
    # has been called, which is a defensible default and a silent one: measured on an $8m LP / $2m GP
    # cap table at a $20m exit, a deal with **nothing contributed** returns LP $18,302,056 / IRR
    # 17.99% / GP $1,697,944 — **byte-identical to the fully funded deal**. Half called gives LP
    # $17,151,028 / IRR 33.78% / GP $2,848,972: the same exit, $1.15m more promote.
    #
    # The two sides also fall back INDEPENDENTLY, so a cap table where the LPs have funded and the
    # GP has not produces one waterfall on two different bases. `lp_basis`/`gp_basis` are published
    # for exactly the reason `proforma/waterfall.run_waterfall` publishes `pref_accrual`: *"this used
    # to be unstated and unselectable … so it is now an explicit input, defaulted to the documented
    # behaviour and echoed in the result."* Same unstated deal term, one layer up.
    lp_called = sum(r["contributed"] for r in lp)
    gp_called = sum(r["contributed"] for r in gp)
    lp_contrib = lp_called or lp_commit
    gp_contrib = gp_called or gp_commit
    lp_basis = "contributed" if lp_called else "committed"
    gp_basis = "contributed" if gp_called else "committed"

    today = date.today()
    if body.get("distributable"):
        distributable = [_num(x) for x in body["distributable"]]
        raw_dates = body.get("dates") or []
        dates = [_parse(d, today) for d in raw_dates]
        if len(dates) < len(distributable) + 1:
            # synthesize annual periods from a contribution date if dates are short
            base = dates[0] if dates else _parse(body.get("contribution_date"), today)
            dates = [date(base.year + i, base.month, min(base.day, 28)) for i in range(len(distributable) + 1)]
    else:
        amt = _num(body.get("exit_amount"))
        c0 = _parse(body.get("contribution_date"), date(today.year - 5, today.month, min(today.day, 28)))
        d1 = _parse(body.get("exit_date"), today)
        distributable = [amt]
        dates = [c0, d1]

    params = _wf_params(db, pid, body)
    wf = run_waterfall(distributable, dates, lp_contrib, gp_contrib,
                       params["pref_rate"], params["tiers"], params["style"], params["clawback"])

    lp_total = wf["lp_distributions"]
    gp_total = wf["gp_distributions"]
    # THE SPLIT IS BY COMMITMENT, and the waterfall above may have run on CONTRIBUTED capital.
    #
    # That is two bases in one answer, and it is money: measured on LP Big ($8m committed, $1m
    # funded) and LP Small ($2m committed, $2m funded) at a $20m exit, the waterfall ran on
    # `lp_contrib` = $3m and then allocated the result 8:2, so **the LP who funded $1m takes
    # $13,490,617 and the one who funded $2m takes $3,372,654.**
    #
    # WF-SPLIT, 2027-01-01: the allocation now FOLLOWS A STATED TERM instead of a hardcoded one.
    #
    # The entry asked for one of three things — follow contributed capital when the waterfall does,
    # follow commitments always, or make it a per-project setting — and said the third is "the most
    # honest and the most work". It is also the only one that does not re-decide somebody's
    # operating agreement, which is the reason this sat open: *an arithmetic defect gets fixed; a
    # term gets chosen by the person whose agreement it is.* So the term is now readable from the
    # project's own waterfall assumptions, **defaulted to `commitment`, which is what shipped**, so
    # no existing project's figures move until somebody states otherwise.
    #
    # What has NOT changed: both shares are still published on every row and the disagreement is
    # still named. The warning's MEANING has, and that is the load-bearing half of this change. It
    # used to be "the figure rests on the share the waterfall did not use", which was true because
    # the split was always by commitment. Once the split can follow contributed capital, two shares
    # that differ no longer imply the allocation is on the wrong footing — the footing is what
    # `split_basis` says and whether it matches the basis the waterfall ran on. Flagging the shares
    # alone would now warn about deals that are correctly configured, and *a warning that fires on
    # the right answer is how a reader learns to dismiss it.*
    lp_split, lp_split_note = _applied_split(params["split_basis"], lp_called, bool(lp))
    gp_split, gp_split_note = _applied_split(params["split_basis"], gp_called, bool(gp))

    def _slice(r: dict, total: float, commit: float, called: float, basis: str) -> dict[str, Any]:
        """One investor's row. Shared by both classes so the two cannot drift apart — which is the
        defect one level up in this same function, where the money total and the schedule total had
        come to treat the same refusal differently.

        `basis` is the class's APPLIED basis, never the requested one: `_applied_split` has already
        resolved a `contributed` request over an uncalled class, so this function cannot be handed
        a denominator of zero by that route."""
        # FULL PRECISION for the arithmetic, rounded only for PUBLICATION. The first draft of
        # this divided by the published 6-dp share and `test_distwaterfall`'s existing
        # "Alpha == 2 x Beta" arm caught it: 600k/900k publishes as 0.666667, and over a $1.86m
        # LP pot that rounding moved $1.86 of somebody's money. *A figure rounded for a screen is
        # not the figure to compute with* — the shipped engine divided by the raw ratio and the
        # rounding only ever reached the displayed share.
        commit_raw = (r["commitment"] / commit) if commit else 0.0
        contrib_raw = (r["contributed"] / called) if called else None
        # `None`, not the commitment share, when nothing has been called on this side: there is
        # no contributed share to compare against, and substituting the other one would make
        # the two look agreed.
        commit_share = round(commit_raw, 6)
        contrib_share = round(contrib_raw, 6) if contrib_raw is not None else None
        share = contrib_raw if basis == "contributed" else commit_raw
        return {
            "id": r["id"], "investor": r["investor"], "investor_class": r["investor_class"],
            # The DERIVED side, published so no consumer has to re-derive it from the class string.
            # `waterfallRead.ts` did exactly that -- `sides.has(p.investor_class)` -- so a Co-GP row
            # lost its warning tone on the screen for the same reason the server lost it in
            # `basis_split`. *One defect in two places because one derivation lived in neither.*
            "side": "GP" if _is_gp(r["investor_class"]) else "LP",
            "commitment": r["commitment"], "contributed": r["contributed"],
            "distribution": round(total * share, 2) if share is not None else 0.0,
            "commitment_share": commit_share,
            "contributed_share": contrib_share,
            # Which of the two shares above this row's own dollars were computed from. Per ROW and
            # not only per response, because the LP and GP classes resolve independently: a deal
            # where the LPs have funded and the sponsor has not splits one side by contribution and
            # the other by commitment, and a single response-level field would describe one of them.
            "split_basis": basis,
        }

    per_investor = [_slice(r, lp_total, lp_commit, lp_called, lp_split) for r in lp]
    per_investor += [_slice(r, gp_total, gp_commit, gp_called, gp_split) for r in gp]
    # Investors whose two shares differ by more than a rounding tick. This list is a FACT about the
    # cap table, not a verdict about the allocation, and that distinction is new: before WF-SPLIT
    # the split was always by commitment, so "the shares differ" and "the figure rests on the share
    # the waterfall did not use" were the same statement and one list served both. They have come
    # apart. A deal whose agreement says contributed, on a funded cap table, has differing shares
    # and a perfectly sound allocation.
    split_mismatch = [
        {"investor": x["investor"], "commitment_share": x["commitment_share"],
         "contributed_share": x["contributed_share"]}
        for x in per_investor
        if x["contributed_share"] is not None
        and abs(x["contributed_share"] - x["commitment_share"]) > 1e-4
    ]
    # The verdict the screen actually needs: does the basis the money was SPLIT by match the basis
    # the waterfall RAN on? `lp_basis`/`gp_basis` are what `run_waterfall` priced the pref and the
    # return of capital against. When these disagree, the per-investor dollars and the pot they come
    # out of rest on two different readings of the same cap table -- which is the defect WF-SPLIT was
    # filed about, and is now a configuration a firm can correct rather than a fact of the engine.
    # A side is only listed when the disagreement can MOVE MONEY on that side — i.e. somebody on it
    # holds different shares of the two bases. Measured, and this is the THIRD time in this one
    # change that the rule the item is about had to be applied to something the change itself
    # added: on a fully funded deal ($8m/$8m LP + $2m/$2m GP) the split basis is `commitment` and
    # the waterfall basis is `contributed`, so the configuration genuinely disagrees — and every
    # share is 1.0 either way, so the dollars are byte-identical under both ($18,302,056.21 /
    # $1,697,943.79, measured under each). Listing that side warned about a difference that cannot
    # change a cent, on the ordinary fully-funded deal, which is the most common shape there is.
    #
    # So the verdict is the CONJUNCTION of the two facts this response publishes, and neither alone
    # is it: `split_mismatch` alone warns on a correctly configured contributed deal, and a bare
    # basis comparison warns on every funded deal. *Two sound facts do not make a sound verdict
    # until somebody says which question the verdict answers*, and the question here is "could the
    # footing this figure rests on be the wrong one", not "are the two names different".
    # Through `_is_gp`, not the raw class. `investor_class` options are LP, GP and **Co-GP**, and
    # this set was compared against the literals "LP"/"GP" below, so every Co-GP investor fell
    # through both arms and lost the warning — a regression against main, which classified the same
    # investor correctly. Measured: LP 8m/8m with two Co-GPs (1.5m committed/0.5m funded and
    # 0.5m/0.5m) on a $20m exit listed both in `split_mismatch` and returned `basis_split: []`;
    # re-spelling one as "GP" brought the GP side back. *A third option added to an enum is not
    # covered by a test of the first two, and the side is a derived fact, not a spelling.*
    _mismatched_sides = {"GP" if _is_gp(x["investor_class"]) else "LP" for x in per_investor
                         if x["contributed_share"] is not None
                         and abs(x["contributed_share"] - x["commitment_share"]) > 1e-4}
    basis_split = [
        {"side": side, "split_basis": split, "waterfall_basis": ran}
        for side, split, ran in (("LP", lp_split, lp_basis), ("GP", gp_split, gp_basis))
        if side in _mismatched_sides
        # Mapped, NOT compared on a prefix. `committed`/`contributed` from the waterfall and
        # `commitment`/`contributed` from the split are two spellings of one distinction, in fields
        # written months apart, and renaming either breaks the wire. The first draft of this line
        # sliced `[:7]` off both — and `"commitment"[:7]` is `"commitm"` while `"committed"[:7]` is
        # `"committ"`: they share only SIX letters, so a correctly configured committed deal was
        # reported as a disagreement with itself. *A prefix comparison between two words nobody
        # counted the letters of is a correctness bug wearing the costume of a convenience.*
        # `.get` rather than `[...]`, and an unknown value counts as a DISAGREEMENT: a basis this
        # function does not recognise is exactly when a reader should be told to look, and a
        # `KeyError` here would be a 500 on the money screen instead.
        if split != _WF_BASIS_AS_SPLIT.get(ran, "")
    ]

    return {
        "total_distributable": round(sum(distributable), 2),
        "lp_contrib": round(lp_contrib, 2), "gp_contrib": round(gp_contrib, 2),
        # `"contributed"` or `"committed"` — the one thing that distinguishes a deal nobody has
        # funded from one fully funded, whose outputs are otherwise identical.
        "lp_basis": lp_basis, "gp_basis": gp_basis,
        "lp_commitment": round(lp_commit, 2), "gp_commitment": round(gp_commit, 2),
        # The term as CONFIGURED, then as APPLIED per class. `lp_split_basis`/`gp_split_basis`
        # mirror `lp_basis`/`gp_basis` deliberately: the two classes resolve independently, and a
        # single response-level string would describe only one of them.
        "split_basis": params["split_basis"],
        "lp_split_basis": lp_split, "gp_split_basis": gp_split,
        # Present only when a class could not honour the configured term. A note rather than a flag,
        # because the reader's next question is "why", and the answer is not derivable from a bool.
        "split_basis_notes": [f"{side}: {note}" for side, note in
                              (("LP", lp_split_note), ("GP", gp_split_note)) if note],
        "split_mismatch": split_mismatch,
        "basis_split": basis_split,
        "lp_distributions": lp_total, "gp_distributions": gp_total,
        "lp_irr": wf["lp_irr"], "gp_irr": wf["gp_irr"],
        "lp_equity_multiple": wf["lp_equity_multiple"], "gp_equity_multiple": wf["gp_equity_multiple"],
        "lp_unreturned": wf["lp_unreturned"],
        "pref_rate": params["pref_rate"], "style": params["style"],
        "periods": wf["periods"],
        "per_investor": sorted(per_investor, key=lambda x: -x["distribution"]),
    }

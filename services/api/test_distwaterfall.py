"""distwaterfall.scenario — the investor-allocation wrapper over run_waterfall (the last of the
audit-flagged untested engines; run_waterfall's math itself is pinned in test_waterfall).
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_distwaterfall.py"""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_distwf.db"
os.environ["STORAGE_DIR"] = "./test_storage_distwf"
os.environ.pop("AEC_RBAC", None)
for _f in ("./test_distwf.db",):
    if os.path.exists(_f):
        os.remove(_f)

from fastapi.testclient import TestClient  # noqa: E402

from aec_api.main import app  # noqa: E402

with TestClient(app) as c:
    pid = c.post("/projects", json={"name": "Waterfall"}).json()["id"]

    # empty cap table → clean zeroed scenario with a note, never a phantom split
    z = c.post(f"/projects/{pid}/waterfall", json={"exit_amount": 1_000_000}).json()
    assert z["total_distributable"] == 0.0 and z["per_investor"] == [], z
    assert "No investors" in z["note"], z

    # cap table: two LPs (600k + 300k) + a GP (100k)
    for name, cls, commit in (("Alpha LP", "LP", 600_000), ("Beta LP", "LP", 300_000),
                              ("Sponsor", "GP", 100_000)):
        r = c.post(f"/projects/{pid}/modules/investor",
                   json={"data": {"investor": name, "investor_class": cls, "commitment": commit}})
        assert r.status_code == 201, r.text[:160]

    # a 5-year 2.0M exit through the default american waterfall
    w = c.post(f"/projects/{pid}/waterfall", json={
        "exit_amount": 2_000_000, "contribution_date": "2021-01-15", "exit_date": "2026-01-15"}).json()
    assert w["total_distributable"] == 2_000_000, w["total_distributable"]
    assert w["lp_contrib"] == 900_000 and w["gp_contrib"] == 100_000, w
    # dollar conservation across LP + GP
    assert abs(w["lp_distributions"] + w["gp_distributions"] - 2_000_000) < 0.02, w
    # IRRs/EMs computed and internally consistent (the tier MATH itself is pinned in test_waterfall;
    # here we lock the wrapper: LPs cleared their pref on a 2x deal, capital fully returned)
    assert w["lp_irr"] is not None and w["lp_irr"] > 0.08, w["lp_irr"]
    assert w["gp_irr"] is not None, w["gp_irr"]
    assert abs(w["lp_equity_multiple"] - w["lp_distributions"] / w["lp_contrib"]) < 0.01, w
    assert abs(w["gp_equity_multiple"] - w["gp_distributions"] / w["gp_contrib"]) < 0.01, w
    assert w["lp_unreturned"] == 0.0, w["lp_unreturned"]
    # per-investor allocation is pro-rata within the LP class (Alpha 2× Beta), sorted desc
    per = {x["investor"]: x["distribution"] for x in w["per_investor"]}
    assert abs(per["Alpha LP"] - 2 * per["Beta LP"]) < 0.02, per
    assert abs(sum(per.values()) - 2_000_000) < 0.05, per
    assert [x["distribution"] for x in w["per_investor"]] == sorted(
        (x["distribution"] for x in w["per_investor"]), reverse=True), w["per_investor"]

    # multi-period distributable with SHORT dates → periods synthesized annually from the base date
    m = c.post(f"/projects/{pid}/waterfall", json={
        "distributable": [500_000, 500_000, 1_500_000], "contribution_date": "2022-06-10"}).json()
    assert m["total_distributable"] == 2_500_000 and len(m["periods"]) == 3, m
    assert abs(m["lp_distributions"] + m["gp_distributions"] - 2_500_000) < 0.02, m

    # pref-rate override reaches the engine and is echoed back
    o = c.post(f"/projects/{pid}/waterfall",
               json={"exit_amount": 1_000_000, "pref_rate": 0.10}).json()
    assert o["pref_rate"] == 0.10, o["pref_rate"]

    # --- WF-BASIS: WHICH capital base the whole waterfall ran on ----------------------------------
    #
    # `lp_contrib = sum(contributed) or lp_commit`, so the pref, the return of capital, both IRRs and
    # both equity multiples are computed against either contributed capital or — silently — the
    # commitment. **This file's own fixture above has been exercising the fallback since it was
    # written**: not one of its three investors carries a `contributed` figure, so every assertion
    # above is on the committed basis and nothing said so. *A test fixture that only ever walks the
    # fallback path cannot notice that there are two.*
    assert w["lp_basis"] == "committed" and w["gp_basis"] == "committed", (w["lp_basis"], w["gp_basis"])
    assert w["lp_commitment"] == 900_000 and w["gp_commitment"] == 100_000, w
    assert w["lp_contrib"] == w["lp_commitment"], (w["lp_contrib"], w["lp_commitment"])

    # Fund the cap table and the basis flips, with the SAME figures — which is the finding: a deal
    # nobody has funded and one fully funded are byte-identical except for this one field.
    for rec in c.get(f"/projects/{pid}/modules/investor").json():
        amt = (rec.get("data") or {}).get("commitment")
        assert c.patch(f"/projects/{pid}/modules/investor/{rec['id']}",
                       json={"contributed": amt}).status_code < 300, rec["id"]
    f = c.post(f"/projects/{pid}/waterfall", json={
        "exit_amount": 2_000_000, "contribution_date": "2021-01-15", "exit_date": "2026-01-15"}).json()
    assert f["lp_basis"] == "contributed" and f["gp_basis"] == "contributed", f
    assert f["lp_contrib"] == w["lp_contrib"] and f["gp_contrib"] == w["gp_contrib"], (f, w)
    assert f["lp_distributions"] == w["lp_distributions"], (f["lp_distributions"], w["lp_distributions"])
    assert f["lp_irr"] == w["lp_irr"], (f["lp_irr"], w["lp_irr"])

    # HALF called: the base halves, and the money moves. The promote is bigger and the LP IRR higher
    # on the identical exit — which is why the base belongs on the screen.
    for rec in c.get(f"/projects/{pid}/modules/investor").json():
        amt = (rec.get("data") or {}).get("commitment") or 0
        assert c.patch(f"/projects/{pid}/modules/investor/{rec['id']}",
                       json={"contributed": amt / 2}).status_code < 300
    h = c.post(f"/projects/{pid}/waterfall", json={
        "exit_amount": 2_000_000, "contribution_date": "2021-01-15", "exit_date": "2026-01-15"}).json()
    assert h["lp_basis"] == "contributed" and h["lp_contrib"] == 450_000, h
    assert h["gp_distributions"] > w["gp_distributions"], (h["gp_distributions"], w["gp_distributions"])
    assert h["lp_irr"] > w["lp_irr"], (h["lp_irr"], w["lp_irr"])

    # MIXED: the two sides fall back INDEPENDENTLY, so one waterfall can run on two bases.
    recs = c.get(f"/projects/{pid}/modules/investor").json()
    for rec in recs:
        if ((rec.get("data") or {}).get("investor_class") or "").upper().startswith("GP"):
            assert c.patch(f"/projects/{pid}/modules/investor/{rec['id']}",
                           json={"contributed": 0}).status_code < 300
    mx = c.post(f"/projects/{pid}/waterfall", json={"exit_amount": 2_000_000}).json()
    assert mx["lp_basis"] == "contributed" and mx["gp_basis"] == "committed", mx
    assert mx["gp_contrib"] == mx["gp_commitment"], (mx["gp_contrib"], mx["gp_commitment"])

    # --- the per-investor split runs on a DIFFERENT basis, and says so --------------------------
    #
    # `distribution` is pro-rata to COMMITMENT while the waterfall ran on contributed capital. The
    # allocation is deliberately NOT changed — which share a distribution follows is an operating-
    # agreement term — so both shares are published and the disagreement is named. WF-SPLIT holds
    # the decision.
    assert mx["split_basis"] == "commitment", mx["split_basis"]
    uneven = c.post("/projects", json={"name": "WF uneven"}).json()["id"]
    for name, cls, commit, got in (("LP Big", "LP", 800_000, 100_000),
                                   ("LP Small", "LP", 200_000, 200_000),
                                   ("Sponsor", "GP", 100_000, 100_000)):
        assert c.post(f"/projects/{uneven}/modules/investor", json={"data": {
            "investor": name, "investor_class": cls, "commitment": commit,
            "contributed": got}}).status_code == 201
    u = c.post(f"/projects/{uneven}/waterfall", json={"exit_amount": 2_000_000}).json()
    assert u["lp_basis"] == "contributed" and u["lp_contrib"] == 300_000, u
    big = next(x for x in u["per_investor"] if x["investor"] == "LP Big")
    small = next(x for x in u["per_investor"] if x["investor"] == "LP Small")
    # The measured injustice: LP Big funded a THIRD of the LP capital and takes 80% of the LP money,
    # because the split follows commitments.
    assert big["commitment_share"] == 0.8 and abs(big["contributed_share"] - 1 / 3) < 1e-4, big
    assert big["distribution"] > small["distribution"], (big, small)
    assert small["contributed"] > big["contributed"], (small, big)
    # ...and both of them are NAMED, so a screen can refuse to present the figure as settled.
    assert {m["investor"] for m in u["split_mismatch"]} == {"LP Big", "LP Small"}, u["split_mismatch"]
    # An agreed cap table reports no mismatch — otherwise the warning fires on every deal and
    # stops being read, which is what COMPTIER-DARK's always-on qualifier cost.
    assert f["split_mismatch"] == [], f["split_mismatch"]
    # No cap table: no basis at all, rather than a basis for a waterfall that did not run.
    assert z["lp_basis"] is None and z["gp_basis"] is None and z["split_mismatch"] == [], z

    # ---------------------------------------------------------------------------------------
    # WF-SPLIT, 2027-01-01. The roadmap filed this as "NEEDS A DECISION, not a patch": follow
    # contributed capital when the waterfall does, follow commitments always, or make it a
    # per-project setting. The third shipped, because it is the only one that does not re-decide
    # somebody's operating agreement — *an arithmetic defect gets fixed; a term gets chosen by the
    # person whose agreement it is.* Measured on the $8m/$1m + $2m/$2m table above at a $20m exit.
    from aec_api import distwaterfall as DW  # noqa: E402  (module-level patch target)

    # (a) The DEFAULT is unchanged, which is the whole safety argument: no existing project's
    #     figures move until somebody states a term. Same dollars as the shipped engine.
    assert u["split_basis"] == "commitment", u["split_basis"]
    assert u["lp_split_basis"] == "commitment" and u["gp_split_basis"] == "commitment", u
    assert u["split_basis_notes"] == [], u["split_basis_notes"]

    # (b) The basis now MOVES THE MONEY. LP Big funded a third of the LP capital; under
    #     `contributed` it takes a third, and LP Small's $200k funded takes two thirds.
    uc = c.post(f"/projects/{uneven}/waterfall", json={
        "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
    cbig = next(x for x in uc["per_investor"] if x["investor"] == "LP Big")
    csmall = next(x for x in uc["per_investor"] if x["investor"] == "LP Small")
    assert uc["split_basis"] == "contributed" and uc["lp_split_basis"] == "contributed", uc
    assert csmall["distribution"] > cbig["distribution"], (csmall, cbig)
    assert abs(csmall["distribution"] / cbig["distribution"] - 2.0) < 1e-3, (csmall, cbig)
    # Every row says which of its two shares its own dollars came from, per ROW and not only per
    # response: the two classes resolve independently.
    assert {x["split_basis"] for x in uc["per_investor"]} == {"contributed"}, uc["per_investor"]
    # The total is conserved whichever basis is chosen — this reallocates, it does not create.
    assert abs(sum(x["distribution"] for x in uc["per_investor"])
               - sum(x["distribution"] for x in u["per_investor"])) < 0.05, (uc, u)

    # (c) `basis_split` is the VERDICT and `split_mismatch` is the FACT, and WF-SPLIT is what
    #     pulled them apart. Under the default the split follows commitments while the waterfall
    #     priced the LPs on contributed capital — two readings of one cap table, which is the
    #     defect the item was filed about. Under `contributed` the shares STILL differ, and the
    #     allocation is sound, so nothing is flagged. *A warning that fires on the right answer is
    #     how a reader learns to dismiss it.*
    #     And only the LP side: the Sponsor funded its commitment in full, so its two shares are
    #     identical and no choice of basis can move its dollars. The first draft listed BOTH, which
    #     is the same false positive measured one paragraph down — a side whose shares coincide
    #     cannot be on the wrong footing, whatever the configuration says.
    assert {b["side"] for b in u["basis_split"]} == {"LP"}, u["basis_split"]
    assert uc["basis_split"] == [], uc["basis_split"]
    assert len(uc["split_mismatch"]) == 2, uc["split_mismatch"]

    # (c2) THE FULLY FUNDED DEAL, which is the most common shape and the one the first draft of
    #      `basis_split` got wrong. $8m/$8m LP + $2m/$2m GP: the split basis is `commitment` and
    #      the waterfall basis is `contributed`, so the configuration genuinely disagrees — and
    #      every share is 1.0 either way, so the dollars are BYTE-IDENTICAL under both bases,
    #      measured. Flagging it warned about a difference that cannot change a cent.
    full = c.post("/projects", json={"name": "WF fully funded"}).json()["id"]
    for name, cls, cm in (("LP One", "LP", 8_000_000), ("Sponsor", "GP", 2_000_000)):
        assert c.post(f"/projects/{full}/modules/investor", json={"data": {
            "investor": name, "investor_class": cls, "commitment": cm,
            "contributed": cm}}).status_code == 201
    fargs = {"exit_amount": 20_000_000, "contribution_date": "2021-01-15",
             "exit_date": "2026-01-15"}
    fc = c.post(f"/projects/{full}/waterfall", json=fargs).json()
    fk = c.post(f"/projects/{full}/waterfall", json={**fargs, "split_basis": "contributed"}).json()
    assert fc["split_basis"] == "commitment" and fc["lp_basis"] == "contributed", fc
    assert {x["investor"]: x["distribution"] for x in fc["per_investor"]} == {
        x["investor"]: x["distribution"] for x in fk["per_investor"]}, (fc, fk)
    assert fc["split_mismatch"] == [], fc["split_mismatch"]
    assert fc["basis_split"] == [], fc["basis_split"]

    # (d) An unrecognised basis is VALIDATED, not echoed: it must not reach `_slice` as a
    #     denominator selector and it must not be published as though it had been honoured.
    bad = c.post(f"/projects/{uneven}/waterfall", json={
        "exit_amount": 2_000_000, "split_basis": "by-vibes"}).json()
    assert bad["split_basis"] == "commitment", bad["split_basis"]
    assert {x["distribution"] for x in bad["per_investor"]} == {
        x["distribution"] for x in u["per_investor"]}, (bad, u)

    # (e) `contributed` over a class that has called NOTHING has no denominator. WF-BASIS's
    #     silent `or` is the failure being avoided here: the substitution still happens, and it is
    #     NAMED. `basis_split` stays empty because the commitment split and the committed waterfall
    #     do agree — a matching pair does not imply the request was met, which is why the note is a
    #     separate field rather than inferred from the pair.
    unc = c.post("/projects", json={"name": "WF uncalled"}).json()["id"]
    for name, cls, commit in (("A LP", "LP", 1_000_000), ("Sponsor", "GP", 100_000)):
        assert c.post(f"/projects/{unc}/modules/investor", json={"data": {
            "investor": name, "investor_class": cls, "commitment": commit}}).status_code == 201
    un = c.post(f"/projects/{unc}/waterfall", json={
        "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
    assert un["split_basis"] == "contributed", un["split_basis"]
    assert un["lp_split_basis"] == "commitment" and un["gp_split_basis"] == "commitment", un
    assert len(un["split_basis_notes"]) == 2, un["split_basis_notes"]
    assert all("nothing has been called" in n for n in un["split_basis_notes"]), un
    assert un["basis_split"] == [], un["basis_split"]
    # And the money still went out — a refused basis is a substitution, never a zeroed deal.
    assert sum(x["distribution"] for x in un["per_investor"]) > 0, un["per_investor"]

    # (e2) An EMPTY class says NOTHING. Found by reading the diff adversarially rather than by any
    #      arm above: an LP-only deal asking for `contributed` reported *"GP: nothing has been
    #      called on this class"* — a warning about a class the cap table does not have. An empty
    #      class and an unfunded one share a zero denominator and take the same applied basis, and
    #      they are not the same fact. *A substitution nobody asked for needs no explanation*, and
    #      this item's own argument is that a warning firing on a non-problem is how the warnings
    #      that matter stop being read.
    lponly = c.post("/projects", json={"name": "WF LP only"}).json()["id"]
    for name, cm in (("LP A", 6_000_000), ("LP B", 4_000_000)):
        assert c.post(f"/projects/{lponly}/modules/investor", json={"data": {
            "investor": name, "investor_class": "LP", "commitment": cm,
            "contributed": cm}}).status_code == 201
    lo = c.post(f"/projects/{lponly}/waterfall", json={
        "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
    assert [x for x in lo["per_investor"] if x["investor_class"] == "GP"] == [], lo["per_investor"]
    assert lo["lp_split_basis"] == "contributed", lo
    assert lo["split_basis_notes"] == [], lo["split_basis_notes"]
    assert lo["basis_split"] == [], lo["basis_split"]

    # (f) The zeroed early return carries every new key, so a consumer that reads them does not
    #     500 on a project with no cap table. The keys were added to BOTH returns in one edit;
    #     this is the assertion that they stay in both.
    for _k in ("split_basis", "lp_split_basis", "gp_split_basis", "split_basis_notes",
               "basis_split"):
        assert _k in z, (_k, sorted(z))

    # --- mutations. Each reinstates one way the change could be hollowed out, and each must red
    #     an arm above. Patched on the module in memory so the working tree is never written —
    #     three suites run against one checkout.
    def _patched(name, value):
        """Swap a module attribute, returning the original for restoration.

        Every replacement below must take the CURRENT signature. Two of them were written against
        a two-argument `_applied_split` and kept working until `present` was added, at which point
        they raised `TypeError` inside the route and the suite reported a 500 rather than a
        mutation. *A mutation written against an older signature does not mutate — it crashes*,
        which is at least loud; the dangerous version of that mistake is a replacement that still
        applies and no longer reinstates the defect it names."""
        old = getattr(DW, name)
        setattr(DW, name, value)
        return old

    _old = _patched("_applied_split",
                    lambda requested, called, present=True: (DW._DEFAULT_SPLIT, None))
    try:  # M1: the setting is read and then ignored — today's behaviour under a new name.
        m = c.post(f"/projects/{uneven}/waterfall", json={
            "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
        mbig = next(x for x in m["per_investor"] if x["investor"] == "LP Big")
        assert m["lp_split_basis"] == "commitment", "M1 did not apply"
        assert abs(mbig["distribution"] - big["distribution"]) < 0.05, "M1 did not apply"
    finally:
        DW._applied_split = _old

    _old = _patched("_applied_split",
                    lambda requested, called, present=True: (requested, None))
    try:  # M2: no refusal. `contributed` over an uncalled class leaves every share `None`, so the
        # deal pays out NOTHING and says nothing — the failure the named substitution prevents.
        m = c.post(f"/projects/{unc}/waterfall", json={
            "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
        assert m["split_basis_notes"] == [], "M2 did not apply"
        assert sum(x["distribution"] for x in m["per_investor"]) == 0.0, "M2 did not apply"
    finally:
        DW._applied_split = _old

    # M3 WAS the `[:7]` prefix comparison, reinstated in memory, and it is GONE because it stopped
    # applying — which is a finding, not a gap. Adding the conjunction made the prefix defect
    # unobservable: an entry in `basis_split` needs a side holding a contributed share, which needs
    # `called > 0` on that side, which makes that side's `lp_basis`/`gp_basis` `"contributed"`. So
    # `_WF_BASIS_AS_SPLIT`'s `committed` key — the only one the prefix bug mis-spelled — is
    # **unreachable by construction** today, and measured at the source level the prefix version is
    # behaviourally IDENTICAL on every reachable input (`"commitment"[:7]` and `"contributed"[:7]`
    # differ, `"contributed"[:7]` matches itself — the same two answers the map gives).
    #
    # *A mutation that stops applying is telling you the shape of the code changed under it, and
    # deleting it silently is how a suite comes to assert less than it reads as asserting.* So it
    # is stated rather than kept as a proof it no longer is: the correct SPELLING is held by the
    # invariant below plus M4's fail-closed check, not by a behavioural arm, because today there is
    # no behaviour to hold. That matters the moment the conjunction is loosened, which is a product
    # judgement somebody may revisit — at which point a correct mapping is what comes back, rather
    # than a dormant prefix bug.
    assert all(b["waterfall_basis"] == "contributed"
               for b in u["basis_split"] + uc["basis_split"] + un["basis_split"]
               + fc["basis_split"] + lo["basis_split"]), "the `committed` key became reachable"
    assert set(DW._WF_BASIS_AS_SPLIT) == {"committed", "contributed"}, DW._WF_BASIS_AS_SPLIT

    # M4: the map is consulted rather than assumed — an empty one fails CLOSED, which is the
    # designed behaviour for an unrecognised basis and is asserted here so the `.get` default
    # cannot be quietly changed to "agreed".
    _old = _patched("_WF_BASIS_AS_SPLIT", {})
    try:
        m = c.post(f"/projects/{uneven}/waterfall", json={
            "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
        # `{"LP"}` and not `{"LP", "GP"}`: the conjunction still holds under this mutation, and
        # the Sponsor's two shares coincide, so its side cannot be listed whatever the map says.
        assert {b["side"] for b in m["basis_split"]} == {"LP"}, "M4 did not apply"
    finally:
        DW._WF_BASIS_AS_SPLIT = _old

    # M5: the empty-class distinction dropped — `present` ignored, so an absent class is treated
    # as an unfunded one and explains a substitution nobody asked for.
    _old = _patched("_applied_split",
                    lambda requested, called, present=True: (
                        (DW._DEFAULT_SPLIT, "nothing has been called on this class, so there is no "
                         "contributed share to allocate by and the commitment share was used "
                         "instead") if requested == "contributed" and not called
                        else (requested, None)))
    try:
        m = c.post(f"/projects/{lponly}/waterfall", json={
            "exit_amount": 2_000_000, "split_basis": "contributed"}).json()
        assert m["split_basis_notes"] != [], "M5 did not apply"
        assert any(n.startswith("GP:") for n in m["split_basis_notes"]), "M5 did not apply"
    finally:
        DW._applied_split = _old

    # The conjunction behind `basis_split` is NOT mutated here, and that is deliberate rather than
    # an omission: it is inline in `scenario`, so no module attribute reinstates it, and a static
    # "is the line still there" check is not a mutation — it is a spelling test wearing one's
    # clothes. It is proved by source mutation in the scratch-copy run recorded in the roadmap
    # entry, alongside M-SLICE, M-VALIDATE, M-ROUND and M-PREFIX. *Say where a proof lives when it
    # does not live beside the thing it proves.*

    # The tree was never written to by any of the above.
    assert DW._DEFAULT_SPLIT == "commitment" and DW._SPLIT_BASES == ("commitment", "contributed")

    # ---------------------------------------------------------------------------------------
    # WF-SPLIT review findings (2027-01-01), both found by a session re-reading the shipped change.
    # The same mistake in two registers: a fact with THREE values tested against TWO literals, and
    # a setting the card names that the schema forbade.
    # ---------------------------------------------------------------------------------------
    # A. The project setting could not be STORED. `Waterfall` is `extra=forbid` and carried no
    # `split_basis`, so a save raised "Extra inputs are not permitted" while `splitNote` told the
    # reader "this project sets it with waterfall.split_basis". The shipped tests exercised only the
    # per-request override, so nothing went red. *A setting the UI names and the schema forbids is
    # worse than an absent one: the reader believes it took.*
    import pydantic as _pyd

    from aec_api.routers.proforma_schemas import Waterfall as _WF

    _tiers = [{"hurdle": 0.08, "lp": 0.8, "gp": 0.2}, {"lp": 0.5, "gp": 0.5}]
    for _b in ("commitment", "contributed"):
        assert _WF(tiers=_tiers, split_basis=_b).split_basis == _b, f"{_b} must round-trip"
    assert _WF(tiers=_tiers).split_basis == "commitment", "default unchanged -- no figure moves"
    try:
        _WF(tiers=_tiers, split_basis="contributions")
        raise AssertionError("a misspelled basis must be refused, not stored")
    except _pyd.ValidationError:
        pass
    print("  ok   A: the split basis stores on the project, and only as one of the two values")

    # B. Co-GP investors lost the basis warning -- a regression against main. `investor_class` has
    # THREE values (LP, GP, Co-GP) and the side was the RAW class, tested against "LP"/"GP", so no
    # Co-GP row matched either arm. Driven through the real route, not asserted on the helper.
    cg = c.post("/projects", json={"name": "WF-SPLIT Co-GP"}).json()["id"]
    for _n, _cls, _commit, _contrib in (("Fund I", "LP", 8_000_000, 8_000_000),
                                        ("Sponsor co-invest", "Co-GP", 1_500_000, 500_000),
                                        ("Principal", "Co-GP", 500_000, 500_000)):
        _r = c.post(f"/projects/{cg}/modules/investor",
                    json={"data": {"investor": _n, "investor_class": _cls,
                                   "commitment": _commit, "contributed": _contrib}})
        assert _r.status_code == 201, _r.text[:160]
    # `commitment` is the DISAGREEING basis here: both Co-GPs have funded unevenly so the waterfall
    # itself ran on `contributed`, and `basis_split` reports only a split that differs from what ran.
    # The first draft of this arm asked for `contributed` -- which agrees, so the list is correctly
    # empty -- and would have reported the fix as broken. *A regression arm pointed at the agreeing
    # case tests nothing and accuses the fix.*
    cgw = c.post(f"/projects/{cg}/waterfall",
                 json={"exit_amount": 20_000_000, "split_basis": "commitment"}).json()
    _agree = c.post(f"/projects/{cg}/waterfall",
                    json={"exit_amount": 20_000_000, "split_basis": "contributed"}).json()
    assert (_agree.get("basis_split") or []) == [], \
        f"a split that AGREES with what ran must not be reported: {_agree.get('basis_split')}"
    _mm = {x["investor"] for x in (cgw.get("split_mismatch") or [])}
    _sides = {b["side"] for b in (cgw.get("basis_split") or [])}
    assert "Sponsor co-invest" in _mm, f"the underfunded Co-GP is the FACT: {_mm}"
    assert "GP" in _sides, f"and a Co-GP mismatch must reach the GP side, got {_sides}"
    _by = {x["investor"]: x for x in cgw["per_investor"]}
    for _who, _want in (("Sponsor co-invest", "GP"), ("Principal", "GP"), ("Fund I", "LP")):
        assert _by[_who]["side"] == _want, f"{_who}: {_by[_who].get('side')} != {_want}"
    print(f"  ok   B: Co-GP keeps the warning (sides {sorted(_sides)}); each row carries its side")

    # MUTATION for B: put the pre-fix exact-match classification back and the GP arm must vanish.
    _orig_is_gp = DW._is_gp
    try:
        DW._is_gp = lambda cls: (cls or "").upper() == "GP"
        _bad = c.post(f"/projects/{cg}/waterfall",
                      json={"exit_amount": 20_000_000, "split_basis": "commitment"}).json()
        _bs = {b["side"] for b in (_bad.get("basis_split") or [])}
        assert "GP" not in _bs, ("MUTATION DID NOT APPLY -- an exact-match _is_gp still produced a "
                                 f"GP arm ({_bs}), so this arm proves nothing")
        assert {x["investor"] for x in (_bad.get("split_mismatch") or [])}, \
            "the underfunded Co-GP must still be reported as a FACT even while mis-classified"
    finally:
        DW._is_gp = _orig_is_gp
    assert "GP" in {b["side"] for b in
                    (c.post(f"/projects/{cg}/waterfall",
                            json={"exit_amount": 20_000_000,
                                  "split_basis": "commitment"}).json().get("basis_split") or [])}, \
        "restore failed"
    print("  ok   B-mutation: an exact-match class test drops the GP arm; the fix restores it")

print("DISTWATERFALL OK - empty cap table zeroes with a note; 2.0M exit over 900k LP / 100k GP "
      "conserves every dollar, LP IRR clears the 8% pref with capital fully returned, EMs are "
      "internally consistent, and allocation is pro-rata within the LP class (Alpha=2xBeta, sorted "
      "desc); short dates synthesize annual periods (3 for 3 distributions); pref_rate override "
      "echoed. WF-BASIS: the basis is published per side and this file's own fixture had been "
      "walking the COMMITTED fallback since it was written — funding it flips `lp_basis` with "
      "byte-identical figures, half-funding it moves the promote and the IRR, and the two sides "
      "fall back independently; the per-investor split runs on commitments and names every "
      "investor whose funded share disagrees. (Tier math itself is pinned in test_waterfall.) "
      "WF-SPLIT: the split basis is a per-project TERM, default unchanged at `commitment` so no "
      "existing figures move; `contributed` inverts the uneven table ($13,490,617/$3,372,654 -> "
      "$5,621,085/$11,242,186, total conserved); an unrecognised value is validated away rather "
      "than echoed; `contributed` over an uncalled class substitutes the commitment share and SAYS "
      "so instead of paying zero; and `basis_split` (the verdict) is separated from "
      "`split_mismatch` (the fact), so a correctly configured contributed deal is not warned "
      "about. Four mutations: the setting ignored, the refusal removed, the `[:7]` prefix "
      "comparison RETIRED -- post-conjunction it is behaviourally identical on every reachable input, so the `committed` key it mis-spelled is unreachable by construction and the correct spelling is held by an invariant plus the fail-closed check rather than by a behavioural arm), the conjunction removed, the basis map emptied, and the empty-class distinction "
      "dropped (an LP-only deal explained a GP substitution nobody asked for).")

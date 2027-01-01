"""Generative design (Phase 6+): turn a municipal zoning envelope into a real IFC model + a
basic acquisition proforma. IFC-native generative feasibility — the output is openBIM, so the same
model flows into the viewer, drawings, QTO, the estimate, and the proforma underwriting (areas →
hard cost / rent). One click goes lot → building → deal.

Math lives in aec_data.massing (pure, unit-tested); this router wires it to a project: generate
the IFC, set it as the project's source of truth, publish (convert→.frag + reindex) off-thread,
and solve a starter acquisition proforma seeded from the generated program."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit, design_phase, pid_lock, soft_costs
from ..apppaths import add_data_src_to_path
from ..db import get_db
from ..models import Project
from ..proforma.solve import solve
from ..rbac import authorize_pid, current_user, require_role
from .authoring import _ifc_path, _publish_bg
from .authoring_shared import publish_source_ifc, staged_ifc

add_data_src_to_path()

router = APIRouter()

M2_TO_SF = 10.7639
MAX_STOREYS = 250
# Controlled 422 detail for an invalid zoning envelope — returned instead of the raw ValueError string so
# no exception text flows to the response (py/stack-trace-exposure).
_ENVELOPE_422 = ("invalid or incomplete zoning envelope — provide lot_area, lot_width × lot_depth, "
                 "or a lot_polygon")


class MassingIn(BaseModel):
    """Zoning envelope (metres) + acquisition assumptions for the starter proforma."""
    name: str = "Massing Study"
    use_type: str = "residential"          # residential | commercial
    shape: str = "box"                     # box | dome (monolithic / earth dome house)
    dome_radius: float = Field(default=8.0, gt=0)   # hemisphere radius (m), for shape="dome"
    # --- zoning envelope ---
    lot_width: float | None = Field(default=None, gt=0)
    lot_depth: float | None = Field(default=None, gt=0)
    lot_area: float | None = Field(default=None, gt=0)        # use if width/depth unknown
    lot_polygon: list[list[float]] | None = Field(default=None)  # real parcel [[x,y],…] in metres
    far: float = Field(default=2.0, gt=0)
    coverage_max: float = Field(default=0.6, gt=0, le=1)
    front_setback: float = Field(default=6.0, ge=0)
    rear_setback: float = Field(default=6.0, ge=0)
    side_setback: float = Field(default=3.0, ge=0)
    height_limit: float | None = Field(default=None, gt=0)
    walls_inside_lot: bool = Field(default=False)             # setbacks run to the outside walls' outer face, not their centre line
    floor_to_floor: float = Field(default=3.5, gt=0)
    efficiency: float = Field(default=0.82, gt=0, le=1)       # GFA → net sellable/leasable
    avg_unit_m2: float = Field(default=75.0, ge=0)            # for unit count (residential)
    frame: bool = Field(default=False)                        # also generate a concrete structural frame
    steel: bool = Field(default=False)                        # make that frame steel, with the order it goes up in when `logistics` is on
    bay_m: float = Field(default=7.5, gt=2)                   # column-grid bay spacing (m)
    units: bool = Field(default=False)                        # subdivide floors into per-unit spaces
    envelope: bool = Field(default=False)                     # wrap floors in facade walls + windows
    wwr: float = Field(default=0.4, gt=0, le=0.95)            # window-to-wall ratio
    core: bool = Field(default=False)                         # service core: shafts + stair + MEP risers
    unit_layout: str = Field(default="grid")                  # "grid" | "corridor" (double-loaded) | "walkup" (one stair) | "compact" (NYC, core mid-floor)
    rooms: bool = Field(default=False)                        # lay out rooms in each corridor, walk-up or compact apartment
    foundation: bool = Field(default=False)                   # footings, foundation walls, elevator pit, roof, parapet, bulkheads
    logistics: bool = Field(default=False)                    # fence, shed, pump and crane, fire access and utility lines, on an assumed street
    systems: bool = Field(default=False)                      # pipes, sprinklers, ducts and feeders to every apartment, with a ground-floor lobby and service room
    soil_tsf: float = Field(default=3.0, ge=0.5, le=60)       # assumed soil bearing, tons per sq ft (3 = medium sand, NYC BC Table 1806.1)
    parking: int = Field(default=0, ge=0, le=2000)            # surface parking stalls as real IfcSpaces (A2)
    ground_use: Literal["", "retail", "cafe", "office"] = ""  # a shop, cafe or office at street level
    jurisdiction: Literal["", "nyc"] = ""                     # "nyc" adds metrics.code_screen (cited checks)
    # --- acquisition proforma seed ---
    land_cost: float = Field(default=2_500_000.0, ge=0)
    hard_cost_psf: float = Field(default=225.0, ge=0)         # $/sf GFA
    soft_cost_pct: float = Field(default=0.15, ge=0)          # of hard
    contingency_pct: float = Field(default=0.05, ge=0)        # of hard
    rent_per_unit_month: float = Field(default=3000.0, ge=0)  # residential
    #: monthly rent by drawn bedrooms, used when `rooms` lays the apartments out. "Open" is one left without
    #: rooms. A kind that is missing earns `rent_per_unit_month`.
    rent_by_beds: dict[Literal["Studio", "1BR", "2BR", "3BR", "Open"], Annotated[float, Field(ge=0, le=1e6)]] = Field(default_factory=dict)
    rent_psf_year: float = Field(default=38.0, ge=0)          # commercial $/sf/yr
    opex_ratio: float = Field(default=0.35, ge=0, le=1)       # of effective gross income
    exit_cap: float = Field(default=0.05, gt=0)
    ltc: float = Field(default=0.6, ge=0, le=1)
    rate: float = Field(default=0.075, ge=0)


def _commercial_basis(p: MassingIn, m: dict, comm_sf: float, unpriced: bool) -> dict:
    """How the shop's rent was arrived at, or why it could not be. Three states, never two.

    A shop that is asked for and a shop that is priced are different facts, and before GROUND-SILENT
    the seed reported both as the same `commercial_income_annual: 0`. The caller gets the state, the
    area the rent was charged on, and -- when it could not be charged -- what to do about it.
    """
    if not p.ground_use:
        return {"state": "none", "note": "no street-level shop was asked for."}
    if comm_sf:
        return {"state": "priced", "ground_use": p.ground_use,
                "leasable_m2": float(m.get("commercial_m2") or 0),
                "gross_m2": float(m.get("commercial_gross_m2") or 0),
                "rent_psf_year": p.rent_psf_year,
                "note": (f"rent is charged on {float(m.get('commercial_m2') or 0):,.1f} m2 of leasable "
                         f"floor at ${p.rent_psf_year:,.2f}/sf/yr, and assumes the shop is let from "
                         "the first month of operation. The gross ground floor is larger; its lobby, "
                         "core and stair are not rentable.")}
    if unpriced:
        return {"state": "unpriced", "ground_use": p.ground_use,
                "leasable_m2": None, "gross_m2": float(m.get("commercial_gross_m2") or 0),
                "rent_psf_year": p.rent_psf_year,
                "note": (f"the ground floor was taken out of the apartment program for a "
                         f"{p.ground_use}, but no floor plan was drawn, so the leasable area is "
                         "unknown and NO shop rent is in these returns. The apartment count and the "
                         "yield are therefore both understated. Draw the plan (units with a corridor "
                         "layout) to price it.")}
    # ground_use asked for and nothing deducted -- a single-storey building, where the shop IS the
    # building and `resi_gfa` was never reduced. Nothing is missing from the returns.
    #
    # UNREACHABLE FROM EVERY CALLER TODAY, and said plainly rather than left to look live: both doors
    # into this function run `_structure` first, which refuses `floors < 2` with a ground use, so no
    # route can hand us a deducted-nothing shop. It is kept because the deduction's condition
    # (`ground_use and floors > 1`) and the refusal live in two different services, and if the
    # refusal is ever relaxed this branch is what stops the function inventing a missing shop. The
    # gate calls it DIRECTLY to prove the branch behaves, and separately pins the refusal -- so a
    # change that makes this live reds the build with the reason, instead of silently promoting a
    # branch nobody has run.
    return {"state": "not_deducted", "ground_use": p.ground_use,
            "note": "the building is one storey, so no apartment floor was given up for the shop."}


def _proforma_seed(p: MassingIn, m: dict) -> dict:
    """Build a starter Assumptions payload from the generated program, then solve it. Numbers are
    transparent defaults the underwriter overrides — the point is an instant lot→deal first cut."""
    gfa_sf = m["buildable_gfa_sf"]
    hard = gfa_sf * p.hard_cost_psf
    commercial_income = 0.0
    # Bound BEFORE the branch, because both returns read them unconditionally. GROUND-SILENT
    # assigned these inside the residential `else:` only, so every `use_type="commercial"` request
    # raised `UnboundLocalError: comm_sf` -- a 500 on a path none of my own probes took, found by
    # CI's fragment-conversion tests and not by any of the twelve arms I had written. *A variable
    # introduced inside one branch of a pre-existing split is bound on that branch alone, and a
    # reader three screens down cannot see which branch it came from.*
    #
    # `0.0` and `False` are also the right VALUES here, not just placeholders: a wholly commercial
    # building has no street-level shop deducted from an apartment program, so there is no
    # ground-floor shop to price and nothing unpriced to report. `_commercial_basis` reads that pair
    # as "none", which is what such a building should say.
    comm_sf, shop_unpriced = 0.0, False
    if p.use_type == "commercial":
        net_lsf = m["net_sellable_m2"] * M2_TO_SF
        pgi = net_lsf * p.rent_psf_year
    else:
        mix = p.rent_by_beds and m.get("mix")
        month = sum(n * p.rent_by_beds.get(k, p.rent_per_unit_month) for k, n in mix.items()) if mix else m["units"] * p.rent_per_unit_month
        pgi = month * 12
        # A shop at street level is a SECOND income stream, not a different building: the apartments
        # above still pay apartment rent. Its area is `commercial_m2`, which `reconcile_units` set to
        # what the model DRAWS, so the rent is charged on the floor area a tenant could lease rather
        # than on the ground floor's whole plate — the lobby, core and stair are not rentable.
        comm_sf = float(m.get("commercial_m2") or 0) * M2_TO_SF
        # GROUND-SILENT. `compute_massing` takes the ground floor out of the apartment program
        # whenever `ground_use` is set -- on EVERY path -- but `commercial_m2` is set only by
        # `plan_floors`, which runs only when a corridor plan with units is being drawn. On the
        # DEFAULT path (`units=False`, `unit_layout="grid"`) and on `shape="dome"` the apartments
        # went and no shop rent replaced them: 29 units -> 24 and yield on cost 5.71% -> 4.73% on a
        # 30x30 m lot at FAR 3. Nothing failed and nothing said so.
        #
        # The repair is NOT to price `commercial_gross_m2`. That is the ground floor's whole plate,
        # lobby, core and stair included -- 432.0 m2 against 249.8 m2 a tenant could lease on the
        # same lot, so charging rent on it would overstate the shop by 73% and swap a quiet
        # understatement for a loud overstatement. The rent stays on the DRAWN area, and when no
        # plan exists the seed says the shop is unpriced instead of implying it is worthless.
        shop_unpriced = bool(p.ground_use) and not comm_sf and bool(m.get("commercial_gross_m2"))
        if comm_sf:
            # COMMERCIAL-OCC: this is BASE RENT on a lease, so it seeds `commercial_income_annual`
            # and not the ancillary bucket. GROUND-USE put it in the ancillary one, where three
            # consumers multiply it by the RESIDENTIAL occupancy curve -- measured at $110,438 of
            # year-1 NOI on a 5,000 sf shop. The ancillary field keeps meaning parking, laundry and
            # storage, which genuinely do follow residents.
            commercial_income = comm_sf * p.rent_psf_year
            # and it costs a different amount to build. The ratio comes from this repo's own
            # `conceptual_estimate.COST_PER_SF` table rather than a figure invented here, so the two
            # estimates cannot quietly disagree about what a square foot of shop costs.
            from ..conceptual_estimate import COST_PER_SF
            ratio = COST_PER_SF.get("retail" if p.ground_use in ("retail", "cafe") else "office",
                                    COST_PER_SF["multifamily"]) / COST_PER_SF["multifamily"]
            hard = (gfa_sf - comm_sf) * p.hard_cost_psf + comm_sf * p.hard_cost_psf * ratio
    assumptions = {
        "timing": {"construction_months": 18, "leaseup_months": 6, "hold_years": 5},
        "cost_lines": [
            {"category": "land", "name": "Land acquisition", "amount": p.land_cost, "curve": "upfront"},
            {"category": "hard", "name": "Hard costs", "amount": round(hard), "curve": "scurve"},
            # itemized soft costs (A/E design fee, permits, legal, financing, insurance, developer fee,
            # FF&E, marketing, soft contingency) — totals hard × soft_cost_pct, phase-aware A/E fee.
            *soft_costs.proforma_cost_lines(hard, p.soft_cost_pct * 100),
            {"category": "contingency", "name": "Contingency", "amount": round(hard * p.contingency_pct), "curve": "scurve"},
        ],
        "debt": {"ltc": p.ltc, "rate": p.rate},
        "equity": {"lp_pct": 0.9, "gp_pct": 0.1},
        "operations": {
            "potential_rent_annual": round(pgi),
            "commercial_income_annual": round(commercial_income),
            # Stated rather than left to the schema default, so the seeded deal carries an occupancy
            # the underwriter can SEE and lower. 1.0 is right for one shop on one lease; a landlord
            # letting four suites sets it down, and nothing here infers that for them.
            "commercial_occ": 1.0,
            # unchanged in VALUE -- opex has always followed both streams, because a shop has running
            # costs too, and this is the same figure under its proper name.
            "opex_annual": round((pgi + commercial_income) * p.opex_ratio),
            "stabilized_occ": 0.95,
            "credit_loss_pct": 0.02,
        },
        "exit": {"exit_cap": p.exit_cap, "selling_cost_pct": 0.02},
        "waterfall": {"pref_rate": 0.08, "style": "american",
                      "tiers": [{"hurdle": None, "lp": 0.8, "gp": 0.2}]},
        "discount_rate": 0.10,
    }
    try:
        result = solve(assumptions)
    except Exception:  # noqa: BLE001 — proforma is a bonus; never fail the generate
        # don't surface the raw exception text to the client (py/stack-trace-exposure); the proforma is a
        # best-effort seed, so a fixed note is enough — the caller still gets the assumptions to edit.
        return {"assumptions": assumptions, "solve_error": "the starter proforma could not be solved",
                "commercial_basis": _commercial_basis(p, m, comm_sf, shop_unpriced)}
    return {"assumptions": assumptions, "commercial_basis": _commercial_basis(p, m, comm_sf, shop_unpriced),
            "returns": result.get("returns"), "sources_uses": result.get("sources_uses")}


def _seed_dev_budget(body: MassingIn, m: dict) -> dict:
    """A starter B1 cost budget from the generated program, so Sources & Uses / Finance show the real
    deal immediately after generate (land + hard from GFA×$/sf + soft) instead of a $0 template."""
    hard = float(m.get("buildable_gfa_sf", 0)) * body.hard_cost_psf
    return {"lines": [
        {"category": "acquisition", "description": "Land acquisition", "unit_cost": float(body.land_cost), "quantity": 1, "cost_code": ""},
        {"category": "hard", "description": "Hard costs (GFA × $/sf)", "unit_cost": round(hard), "quantity": 1, "cost_code": ""},
        # itemized soft costs (A/E fee, permits, legal, financing, insurance, developer fee, FF&E, …)
        *soft_costs.budget_lines(hard, body.soft_cost_pct * 100),
    ]}


def _seed_gc_portal(db, pid: str, body: MassingIn, m: dict, actor: str, facts: dict) -> dict:
    """Seed the GC portal so a generated project is complete across all three pillars (model · GC ·
    deal), not just the proforma: CSI cost codes, a hard-cost-allocated budget, a GMP prime contract
    (value = hard cost, so it reconciles in-sync with the underwriting), and a cost-loaded schedule
    of structure activities by floor. Idempotent — skips if cost codes already exist."""
    from datetime import date, timedelta

    from .. import modules as me
    if "cost_code" not in me.TABLES or me.list_records(db, "cost_code", pid, limit=1):
        return {"seeded": False}
    hard = round(float(m.get("buildable_gfa_sf", 0)) * body.hard_cost_psf)
    if hard <= 0:
        return {"seeded": False}
    # CSI divisions and their share of hard cost (sums to 1.0)
    divisions = [("01-0000", "General Requirements", "01", 0.10), ("03-3000", "Concrete", "03", 0.28),
                 ("05-1000", "Structural Steel", "05", 0.18), ("23-0000", "HVAC", "23", 0.12),
                 ("26-0000", "Electrical", "26", 0.13), ("09-0000", "Finishes", "09", 0.19)]
    cc = {}
    cc_budget = {}
    # the whole seed batches into ONE transaction (commit=False + the single commit below) — this
    # path was a per-record commit storm (~20-40 commits per generate), and atomicity is better:
    # a mid-seed failure leaves no half-seeded GC portal behind.
    for code, desc, div, frac in divisions:
        r = me.create_record(db, "cost_code", pid, {"data": {"code": code, "description": desc, "division": div}}, actor, "GC", commit=False)
        cc[code] = r["id"]
        cc_budget[code] = round(hard * frac)
        me.create_record(db, "budget", pid, {"data": {"cost_code": r["id"], "description": desc, "revised": cc_budget[code]}}, actor, "GC", commit=False)
    # one bid package per trade, each tied to its clauses, spec sections and (where there is one) its cost
    # code, so the project is traceable discipline -> specs -> package -> budget from the first save
    scopes = {"created": []}
    if "bid_package" in me.TABLES and "spec_section" in me.TABLES:
        from .. import trade_scopes
        scopes = trade_scopes.create(db, pid, facts, actor, new_cost_codes=True)
    me.create_record(db, "prime_contract", pid, {"data": {
        "name": "GMP w/ Owner", "type": "GMP", "value": hard,
        "overhead_pct": 5, "fee_pct": 4, "contingency_pct": 3}}, actor, "GC", commit=False)
    # cost-loaded structure activities, one per floor, spread over the build
    floors = max(1, int(m.get("floors") or 1))
    struct_budget = hard * 0.46                         # concrete + steel
    start, per = date.today(), 21
    acts = 0
    for f in range(1, floors + 1):
        s = start + timedelta(days=(f - 1) * per)
        me.create_record(db, "schedule_activity", pid, {"data": {
            "name": f"Structure L{f}", "trade": "Structure", "start": s.isoformat(),
            "finish": (s + timedelta(days=per + 7)).isoformat(),
            "budget": round(struct_budget / floors), "cost_code": cc["03-3000"], "percent": 0}}, actor, "GC", commit=False)
        acts += 1
    db.commit()
    return {"seeded": True, "cost_codes": len(divisions), "activities": acts, "gmp": hard,
            "trade_scopes": len(scopes["created"])}


def _finalize_generated(db, p: Project, pid: str, body: MassingIn, metrics: dict, staged,
                        actor: str) -> dict:
    """The shared tail of every massing generate (box AND dome): durable copy → source-of-truth
    pointer → Finance/GC seeds → audit → off-thread publish → response. One implementation so the
    two shape branches cannot drift apart (they were byte-for-byte clones)."""
    # LOCK-BOUNDARY. The pointer swap is a PLAIN WRITE -- it reads nothing -- so `test_rmw_sweep`,
    # which derives read-modify-writes, never had it in its population. It still destroys the version
    # a concurrent `bake_layers` is deriving from: that route reads `source_ifc`, spends a recipe
    # applying to it, and writes the result back. Whichever commits last wins and the other's work is
    # orphaned.
    #
    # The generator wrote a STAGED path, so the rename, the durable copy and the pointer all happen
    # together inside `publish_source_ifc` -- locking the pointer alone would have left a reader able
    # to open the published path mid-generate.
    final = _ifc_path(pid, "source.ifc")
    # ONE interval covering the publication AND the budget seed. They were two: `publish_source_ifc`
    # took the lock and RELEASED it, then a second `with` re-took it -- and the comment there claimed
    # "`mutating` is reentrant, so this nests safely", which described a nesting that did not exist.
    # `publish_source_ifc` had already returned. **A comment can assert the exact safety property the
    # code lacks, and it reads as the reasoning rather than as the claim it is.**
    #
    # The interleaving that gap allows: generations A and B publish in order A, B — so the model is
    # B's — and then A, still to seed, finds `dev_budget` empty and seeds it from A's metrics. The
    # project ends up with model B priced by budget A, and nothing anywhere reports it.
    # `mutating` IS reentrant (test_pid_lock_xproc asserts three-deep nesting), so the publisher
    # re-entering this lock is safe; what was missing was an outer interval for it to nest in.
    with pid_lock.mutating(pid):
        publish_source_ifc(db, p, pid, staged, final)
        db.refresh(p)
        if not p.dev_budget:                                   # seed Finance so it isn't $0 after generate
            p.dev_budget = _seed_dev_budget(body, metrics)
            db.commit()
        from .. import logistics
        saved = p.site_logistics or {}
        if not saved.get("resources") or logistics.untouched(saved):      # never over a plan somebody drew or changed
            from aec_data import site_logistics  # type: ignore
            made = site_logistics.resources(metrics["logistics"]) if metrics.get("logistics") else []
            if made or saved.get("resources"):                # the old building's own plan goes with the old building
                p.site_logistics = {"resources": made, "axes": logistics.AXES, "generated": logistics.fingerprint(made)}
                db.commit()
    audit.record(db, action="ifc.generate", actor=actor, method="POST",
                 path=f"/projects/{pid}/generate/massing", detail=metrics)
    db.commit()
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import trade_scopes
    facts = trade_scopes.building_facts(open_model(str(final)))
    gc_seed = _seed_gc_portal(db, pid, body, metrics, actor, facts)    # complete the GC pillar too
    design_phase.seed_phases(db, pid, actor)                   # lay the 8 RIBA/AIA design phases
    _publish_bg(pid)                                            # convert→.frag + reindex off-thread
    return {"metrics": metrics, "proforma": _proforma_seed(body, metrics), "gc_seed": gc_seed,
            "source_ifc": str(final), "publish": "running"}


class BlankModelIn(BaseModel):
    """Create a blank authoring model — the from-scratch start for the in-browser modeler."""
    name: str = "New Model"
    storeys: int = Field(default=3, ge=1, le=80)
    storey_height: float = Field(default=3.5, gt=2.0, le=10.0)


@router.post("/projects/{pid}/model/blank")
def create_blank_model(pid: str, body: BlankModelIn, db: Session = Depends(get_db),
                       actor: str = Depends(require_role("editor"))):
    """Create a **blank authoring model** for the project — base IFC + `storeys` levels + a
    ground-reference datum, no building geometry — set it as the project's source IFC and publish it.
    The from-scratch starting point for the modeler; everything else is authored via the edit recipes
    (add_wall, add_column, add_family, …). Unblocks authoring without generating a whole massing first."""
    from aec_data.massing import generate_blank_ifc  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    _ifc_path(pid).mkdir(parents=True, exist_ok=True)
    ifc_path = _ifc_path(pid, "source.ifc")
    # LOCK-BOUNDARY. Generate into a UNIQUE staged path, then promote under the lock. Generating
    # straight onto the published `source.ifc` -- even inside the lock -- still exposes a partial
    # file to any reader that does not take the lock, and the fixed filename means two concurrent
    # blank creates write the same path rather than merely racing on the column.
    with staged_ifc(ifc_path) as staged:
        generate_blank_ifc(str(staged), name=body.name, storeys=body.storeys,
                           storey_height=body.storey_height)
        publish_source_ifc(db, p, pid, staged, ifc_path)
    audit.record(db, action="ifc.blank", actor=actor, method="POST",
                 path=f"/projects/{pid}/model/blank", detail={"storeys": body.storeys})
    db.commit()
    _publish_bg(pid)
    return {"storeys": body.storeys, "storey_height": body.storey_height,
            "source_ifc": str(ifc_path), "publish": "running"}


@router.post("/projects/{pid}/generate/massing")
def generate_massing(pid: str, body: MassingIn, db: Session = Depends(get_db),
                     actor: str = Depends(require_role("editor"))):
    """Generate an IFC massing model from a zoning envelope, set it as the project's source IFC,
    publish it (off-thread), and return the buildable program + a starter acquisition proforma."""
    from aec_data.massing import compute_massing, dome_metrics, generate_dome_ifc  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")

    _ifc_path(pid).mkdir(parents=True, exist_ok=True)
    # LOCK-BOUNDARY. Generate into a UNIQUE staged path; `_finalize_generated` promotes it to the
    # published `source.ifc` under the project lock. Generating onto the published path directly
    # let a reader open the model mid-write, and two concurrent generates share one filename.
    with staged_ifc(_ifc_path(pid, "source.ifc")) as staged:
        if body.shape == "dome":
            # monolithic / earth dome — hemispherical shell (no zoning math; sized by radius)
            metrics = dome_metrics(body.dome_radius, body.efficiency, body.avg_unit_m2)
            generate_dome_ifc(str(staged), name=body.name, radius=body.dome_radius)
            metrics["framed"] = metrics["unitized"] = metrics["enclosed"] = metrics["cored"] = False
            metrics["structure"] = {"system": "Monolithic dome shell", "rationale":
                                    "A thin reinforced shell carries load in compression — no separate frame."}
            return _finalize_generated(db, p, pid, body, metrics, staged, actor)

        try:
            metrics = compute_massing(body.model_dump())
        except ValueError:
            raise HTTPException(422, _ENVELOPE_422) from None

        rec = _structure_and_units(metrics, body)
        _write_ifc(metrics, rec, body, str(staged), body.name)
        _slim(metrics)
        walkup = body.units and body.unit_layout == "walkup"       # one stair, no lift, no columns
        compact = body.units and body.unit_layout == "compact"     # its own walls, columns and lift
        metrics["framed"] = body.frame and not walkup and not compact
        metrics["unitized"] = body.units
        metrics["enclosed"] = body.envelope
        metrics["cored"] = compact or body.core and not walkup
        metrics["parking_stalls"] = body.parking
        metrics["structure"] = rec
        return _finalize_generated(db, p, pid, body, metrics, staged, actor)


class StructureIn(BaseModel):
    """Structural-system advice for a given scale."""
    height_m: float = Field(gt=0)
    floors: int = Field(default=1, ge=1)
    span_m: float = Field(default=7.5, gt=0)
    use_type: str = "residential"


@router.post("/structure/recommend")
def structure_recommend(body: StructureIn):
    """Recommend a structural system + rough member sizes + load path for a building's scale (R3,
    Salvadori). Stateless; the same advisor drives the generated frame's member sizing."""
    from .. import structure as st
    return st.recommend(body.height_m, body.floors, body.span_m, body.use_type)


# standard comparison schemes used when the caller passes none (and, with with_defaults, alongside a
# caller's custom mix so a user-defined unit mix is ranked against the familiar presets)
_DEFAULT_SCHEMES = [
    {"name": "Efficient (more 1BR)", "unit_types": [
        {"name": "Studio", "target_sf": 480, "mix_pct": 0.3},
        {"name": "1BR", "target_sf": 720, "mix_pct": 0.55},
        {"name": "2BR", "target_sf": 1000, "mix_pct": 0.15}], "parking_ratio": 1.0},
    {"name": "Balanced", "unit_types": None, "parking_ratio": 1.2},
    {"name": "Family (more 2BR)", "unit_types": [
        {"name": "1BR", "target_sf": 780, "mix_pct": 0.35},
        {"name": "2BR", "target_sf": 1100, "mix_pct": 0.45},
        {"name": "3BR", "target_sf": 1400, "mix_pct": 0.2}], "parking_ratio": 1.5},
]


class TestFitIn(BaseModel):
    """Fit a unit mix to a floor plate and compare schemes (TestFit-style)."""
    plate_w: float = Field(gt=0)
    plate_d: float = Field(gt=0)
    floors: int = Field(default=1, ge=1)
    schemes: list[dict] = Field(default_factory=list)   # [{name, unit_types?, parking_ratio?, parking_kind?}]
    with_defaults: bool = False                          # also rank the preset schemes (A1b custom-mix compare)


@router.post("/test-fit/compare")
def test_fit_compare(body: TestFitIn):
    """Compare unit-mix schemes on a floor plate — yield metrics (units, efficiency, NSF/GSF, mix)
    + parking — ranked so you can find the scheme that pencils. Stateless; the rects also feed the
    IFC massing generator (unit_layout='corridor')."""
    from .. import test_fit as tf
    schemes = body.schemes or _DEFAULT_SCHEMES
    if body.schemes and body.with_defaults:          # rank the custom mix against the presets
        schemes = body.schemes + _DEFAULT_SCHEMES
    return tf.compare(body.plate_w, body.plate_d, body.floors, schemes)


class OptimizeIn(BaseModel):
    """Generative design: sweep schemes and rank by an objective, filtered by targets."""
    plate_w: float = Field(gt=0)
    plate_d: float = Field(gt=0)
    floors: int = Field(default=1, ge=1)
    targets: dict = Field(default_factory=dict)   # min_units, min_efficiency, max_parking_ratio, min_yoc, objective
    econ: dict = Field(default_factory=dict)       # rent_psf_yr, hard_psf, stall_cost, opex_ratio, land
    pid: str | None = None                         # if set, pull live project land + hard $/sf (U6)
    depths: list[float] | None = None              # sweep these plate depths (m); or targets.sweep_depth


def _is_hard_psf_line(ln: dict) -> bool:
    """A budget line that keys hard cost per square foot: category 'hard', a priced unit cost, a
    nonzero quantity, and 'sf' somewhere in the description (how the seed + importers label it)."""
    return bool(ln.get("category") == "hard" and ln.get("unit_cost") and ln.get("quantity", 1)
                and "sf" in (ln.get("description") or "").lower())


def _authorize_optimize_pid(body: OptimizeIn, db: Session = Depends(get_db),
                            user: str = Depends(current_user)) -> str:
    """Authorise `body.pid` — a DEPENDENCY, so the route-authz guards can see it.

    The policy lives in `rbac.authorize_pid`; this is only the shape that makes it visible. An
    equivalent call in the function body works at runtime and is **invisible to
    `test_global_authz`**, which walks the route's dependency chain for a `_role_gate` tag — so the
    first version of this fix left the guard still reporting the route as unguarded. It was right to:
    a reviewer reading the signature would have seen `Depends(current_user)` and nothing else, which
    is precisely the "looks guarded, only identifies" mistake this repo has shipped twice.

    **A fix the guard cannot see is a fix that will be removed by someone who trusts the guard.**

    Declaring `OptimizeIn` here as well as on the endpoint is deliberate and costs nothing: FastAPI
    parses the request body once and resolves both from the same parsed object.
    """
    if body.pid:
        authorize_pid(db, user, body.pid, "viewer")
    return user


_authorize_optimize_pid._role_gate = "viewer"   # the tag the authz guards look for


@router.post("/test-fit/optimize", dependencies=[Depends(_authorize_optimize_pid)])
def test_fit_optimize(body: OptimizeIn, db: Session = Depends(get_db)):
    """Generative design — sweep unit-mix × parking presets, filter by targets, rank by yield-on-cost
    (or another objective). With `pid`, seed the econ from the project's real land price + cost budget
    so the ranking reflects the actual deal, not a generic proxy (U6).

    **`pid` arrives in the BODY**, so it is authorised by `_authorize_optimize_pid` above rather than
    by `require_role` (whose dependency resolves `pid` from the path or query and structurally cannot
    reach a body field). Without `pid` this is a pure calculator over caller-supplied numbers and
    stays open, like its four siblings in this file. With `pid` it reads another project's
    `purchase_price` and hard $/sf,
    which is confidential deal data and needs the same gate a `/projects/{pid}` route would carry.

    It had none. `require_role`'s inner signature is `dep(pid: str, ...)`, so FastAPI resolves that
    `pid` from the path or query and it cannot cover a body field; `test_route_authz` only walks
    `/projects/{pid}` routes; `/test-fit` is not in `main._PROTECTED_PREFIXES`; and the route sat in
    `test_global_authz`'s frozen baseline labelled "stateless compute" — **the only one of the five
    routes under that label that takes a `Session`**. Four independent mechanisms, none of which
    could see it, and an exemption list that had absorbed it.

    Seeding is also not the whole exposure: the seeded values are not echoed back, but the caller
    controls `plate_w`, `plate_d`, `floors` and the rest of `econ`, so the ranking is invertible —
    vary the inputs, observe the yield, solve for the seed. "Not returned verbatim" would have been
    the comfortable reading rather than the correct one.
    """
    from .. import test_fit as tf
    econ = dict(body.econ)
    if body.pid:
        from ..models import Project as _P
        p = db.get(_P, body.pid)
        if p:
            prop = (p.dev_property or {})
            if prop.get("purchase_price"):
                econ.setdefault("land", float(prop["purchase_price"]))
            # hard $/sf from the cost budget's hard line, if the user keyed one
            for ln in ((p.dev_budget or {}).get("lines") or []):
                if _is_hard_psf_line(ln):
                    econ.setdefault("hard_psf", float(ln["unit_cost"])); break
    depths = [d for d in (body.depths or []) if d and d > 0] or None
    return tf.optimize(body.plate_w, body.plate_d, body.floors, body.targets, econ, depths=depths)


@router.post("/generate/massing/preview")
def preview_massing(body: MassingIn):
    """Compute the program + proforma WITHOUT writing an IFC or touching a project — for the
    'what would this lot yield?' form before committing to a model. Stateless, instant."""
    try:
        metrics = compute_massing_only(body)
    except ValueError:
        # compute_massing raises a single, controlled validation message; return it as a fixed 422 detail
        # rather than flowing the exception string to the response (py/stack-trace-exposure).
        raise HTTPException(422, _ENVELOPE_422) from None
    return {"metrics": metrics, "proforma": _proforma_seed(body, metrics)}


class MassingOptioneerIn(BaseModel):
    """MASSING-OPT — the zoning envelope + econ to optimise, plus the sweep controls."""
    envelope: MassingIn
    levers: dict[str, list[float]] | None = Field(default=None)     # override any default lever list
    objective: str = Field(default="yield_on_cost")                 # yield_on_cost|profit|units|net_sellable
    limit: int = Field(default=24, ge=1, le=120)


@router.post("/massing/optioneer")
def massing_optioneer(body: MassingOptioneerIn):
    """MASSING-OPT (R16) — the layout optioneer: sweep the massing levers (floor-to-floor, core
    efficiency, coverage strategy, unit size) over the zoning envelope, score each option for developer
    yield, and return the ranked set + a Pareto (cost vs. profit) frontier. Deterministic + stateless —
    no IFC is written (author the winner via the recipe chain); feeds a 🧮-style comparison panel."""
    from .. import layout_options as lo

    try:
        return lo.optioneer(body.envelope.model_dump(), body.levers,
                            objective=body.objective, limit=body.limit)
    except ValueError:
        raise HTTPException(422, _ENVELOPE_422) from None


class MassingRecipesIn(MassingOptioneerIn):
    option: str = Field(default="", description="the scenario id to author (empty = the best option)")


@router.post("/massing/optioneer/recipes")
def massing_option_recipes(body: MassingRecipesIn):
    """MASSING-OPT phase 2 — emit ONE ranked option as the executable authoring chain: the blank-model
    bootstrap (levels at the option's floor-to-floor) + a GUID-stable edit-recipe step list (slab +
    perimeter walls + core box per storey) ready for POST /projects/{pid}/edit/batch. The optioneer is
    re-run server-side (deterministic), so the emitted chain is authoritative for the given envelope +
    levers; unknown option id → 404."""
    from .. import layout_options as lo

    try:
        result = lo.optioneer(body.envelope.model_dump(), body.levers,
                              objective=body.objective, limit=body.limit)
    except ValueError:
        raise HTTPException(422, _ENVELOPE_422) from None
    want = body.option or result.get("best")
    scen = next((s for s in result.get("scenarios", []) if s["id"] == want), None)
    if scen is None:
        raise HTTPException(404, f"option {want!r} not in the ranked set (see /massing/optioneer)")
    try:
        return lo.emit_recipes(scen, body.envelope.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


def _structure_and_units(metrics: dict, body: MassingIn) -> dict:
    """The structure and the unit count, and the foundation under them when it was asked for."""
    rec, plans = _structure(metrics, body)
    if body.foundation:
        add_foundation(metrics, plans, rec, body)
    if body.logistics:
        add_logistics(metrics, plans, rec, body)
    if body.systems:
        add_systems(metrics, plans, rec, body)
    return rec


def add_logistics(metrics: dict, plans: list | None, rec: dict, body: MassingIn) -> None:
    """Plan how the building goes up on its lot and put it in `metrics`. Only a rectangular lot has a known street side."""
    if not body.lot_width or not body.lot_depth or body.lot_polygon:
        raise HTTPException(422, "Site logistics needs a rectangular lot: give its width and depth.")
    from aec_data import foundation_layout, ground_layout, site_logistics  # type: ignore
    fw, fd, slab = float(metrics["plate_w"]), float(metrics["plate_d"]), rec["members_mm"]["slab"] / 1000
    narrow = bool(plans and (plans[0].get("walkup") or plans[0].get("compact")))
    front = body.front_setback + (foundation_layout.EXT_WALL / 2 if body.walls_inside_lot else 0.0)
    found = metrics.get("foundation")
    extra = ground_layout.taller(plans, float(metrics["floor_to_floor"]))
    roof = metrics["floors"] * float(metrics["floor_to_floor"]) + extra
    house = bool(found and found["bulkheads"])
    try:
        metrics["logistics"] = site_logistics.plan(
            fw=fw, fd=fd, floors=metrics["floors"], f2f=float(metrics["floor_to_floor"]), slab_m=slab, wall=foundation_layout.EXT_WALL,
            room={"side": max(0.0, (body.lot_width - fw) / 2), "front": front, "rear": max(0.0, body.lot_depth - front - fd)},
            framed=body.frame and not narrow, steel=bool(metrics.get("steel")), nyc=body.jurisdiction == "nyc", ground_extra=extra,
            top_m=roof + slab + foundation_layout.ROOFING + foundation_layout.BULKHEAD + 0.2 if house else None,
            mat_m3=max((f["volume"] for f in found["footings"]), default=0.0) if found else 0.0)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if metrics.get("steel"):
        from aec_data import steel_erection  # type: ignore
        at = {s["kind"]: s["rect"] for s in metrics["logistics"]["shapes"] if s["kind"] in ("lot", "building")}
        try:
            metrics["erection"] = steel_erection.plan(metrics["steel"], crane=metrics["logistics"]["crane"], lot=at["lot"], bldg=at["building"])
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
    if metrics["units"]:                                   # fixtures and loads are only known for homes
        try:
            _add_services(metrics, plans, roof + slab + foundation_layout.ROOFING + foundation_layout.PARAPET, body.jurisdiction == "nyc")
        except ValueError as e:
            raise HTTPException(422, str(e)) from None


def _add_services(metrics: dict, plans: list | None, top_m: float, nyc: bool) -> None:
    """Fire access and the lines to the street, on the lot and building the logistics plan has just drawn."""
    from aec_data import ground_layout, site_services  # type: ignore
    from aec_data.floor_layout import unit_area  # type: ignore
    rects = {s["kind"]: s["rect"] for s in metrics["logistics"]["shapes"] if s["kind"] in ("lot", "building")}
    homes = [u for p in plans or [] for u in p["units"]]
    found = metrics.get("foundation") or {}
    metrics["services"] = site_services.plan(
        lot=rects["lot"], bldg=rects["building"], floors=metrics["floors"], f2f=float(metrics["floor_to_floor"]), nyc=nyc, top_m=top_m,
        units=len(homes) or metrics["units"], baths=sum((u.get("rooms") or {}).get("baths") or 1 for u in homes) or metrics["units"],
        homes_m2=sum(unit_area(u) for u in homes) or float(metrics["net_sellable_m2"]), gross_m2=float(metrics["buildable_gfa_m2"]),
        lift=not (plans and plans[0].get("walkup")), bulkheads=found.get("bulkheads"), footings=found.get("footings"),
        ground_extra=ground_layout.taller(plans, float(metrics["floor_to_floor"])),
        room=tuple(plans[0]["service"]["front"]) if plans and (plans[0].get("service") or {}).get("front") else None)
    if screen := metrics.get("code_screen"):
        from .. import nyc_code_screen
        nyc_code_screen.add_services(screen, metrics["services"])


def _slim(metrics: dict) -> dict:
    """The routed systems and the steel without their thousands of pieces, which are in the model: a reply and an audit row need the counts."""
    if s := metrics.get("systems"):
        metrics["systems"] = {k: v for k, v in s.items() if k not in ("runs", "gear")}
    if s := metrics.get("steel"):
        metrics["steel"] = {k: v for k, v in s.items() if k != "pieces"}
    if s := metrics.get("erection"):
        metrics["erection"] = {k: v for k, v in s.items() if k != "lifts"}
    return metrics


def add_systems(metrics: dict, plans: list | None, rec: dict, body: MassingIn) -> None:
    """Route the pipes, sprinklers, ducts and feeders and put them in `metrics`, where the model writer reads them. They
    start where the utility lines come in, so the logistics plan comes first."""
    from aec_data import frame_layout, ground_layout, systems_layout  # type: ignore
    s, found = metrics.get("services"), metrics.get("foundation") or {}
    if not s or not body.rooms or not plans or not (plans[0].get("walkup") or plans[0].get("compact") or plans[0].get("core")):
        raise HTTPException(422, "Building systems need planned apartments with rooms, a service core and the site logistics plan. "
                                 "Turn on units, rooms, core and logistics.")
    if not any("rooms" in u for p in plans for u in p["units"]):
        plans = _with_rooms(metrics, plans, rec, body)
    columns: list = []
    fw, fd = float(metrics["plate_w"]), float(metrics["plate_d"])
    if body.frame and not plans[0].get("walkup") and not plans[0].get("compact"):
        side = max(c["side_mm"] for c in rec["column_schedule"]) / 1000
        columns = frame_layout.column_boxes(frame_layout.plan_frame(fw, fd, plans, bay=body.bay_m, side=side), side)
    steel = metrics.get("steel")
    if steel:
        from aec_data import steel_frame  # type: ignore
    metrics["systems"] = systems_layout.design(
        plans, fw=fw, fd=fd, f2f=float(metrics["floor_to_floor"]), slab_m=rec["members_mm"]["slab"] / 1000,
        lines={n["kind"]: n["x"] for n in s["lines"]}, columns=columns, bulkheads=found.get("bulkheads"),
        roof_paths=[tuple(p) for p in (s["roof"] or {}).get("paths") or [] if p], amps=s["electric"]["amps"], standpipe=bool(s["fire"]["standpipe"]),
        beams=steel_frame.flanges(steel) if steel else None, ground_extra=ground_layout.taller(plans, float(metrics["floor_to_floor"])))
    if steel:
        runs = metrics["systems"]["runs"]
        metrics["systems"]["beams"] = steel_frame.pierce(steel, runs, [systems_layout.box(r) for r in runs])


def add_foundation(metrics: dict, plans: list | None, rec: dict, body: MassingIn) -> None:
    """Size the foundation the building stands on and put it in `metrics`, where the model writer reads it."""
    from aec_data import foundation_layout, frame_layout, ground_layout  # type: ignore
    from aec_data.massing import _open_core, _open_stair2  # type: ignore
    fw, fd, lat = float(metrics["plate_w"]), float(metrics["plate_d"]), rec["lateral_core"]
    side = max(s["side_mm"] for s in rec["column_schedule"]) / 1000
    narrow = bool(plans and (plans[0].get("walkup") or plans[0].get("compact")))
    core, stair2, columns = None, None, []
    edge = foundation_layout.EXT_WALL / 2 if body.walls_inside_lot else 0.0       # the lot starts this far past the plate, which ends mid-wall
    if body.core and not narrow:
        c = plans[0]["core"] if plans else None
        w, d, cx, cy = (c["w"], c["d"], c["cx"], c["cy"]) if c else _open_core(fw, fd, lat)
        core = (cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2)
        if not c:
            x, y, long = _open_stair2(fw, fd, d, side)
            stair2 = (x - 1.3, y - long / 2, x + 1.3, y + long / 2)
    if body.frame and not narrow:
        t = lat["wall_mm"] / 2000
        layout = frame_layout.plan_frame(fw, fd, plans, bay=body.bay_m, side=side) if plans else frame_layout.grid_frame(
            fw, fd, body.bay_m, side, (core[0] - t, core[1] - t, core[2] + t, core[3] + t) if core else None)
        columns = layout["columns"]
    try:
        found = foundation_layout.design(
            fw=fw, fd=fd, floors=metrics["floors"], f2f=float(metrics["floor_to_floor"]), slab_m=rec["members_mm"]["slab"] / 1000,
            plan=plans[0] if plans else None, columns=columns, column_m=side, core=core, core_wall=lat["wall_mm"] / 1000, stair2=stair2,
            room={"side": body.side_setback + edge, "front": body.front_setback + edge, "rear": body.rear_setback + edge}, soil_tsf=body.soil_tsf,
            ground_extra=ground_layout.taller(plans, float(metrics["floor_to_floor"])))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if found is None:
        raise HTTPException(422, "A foundation needs something standing on it. Turn on the structural frame or the service core.")
    metrics["foundation"] = found
    if screen := metrics.get("code_screen"):
        from .. import nyc_code_screen
        nyc_code_screen.add_foundation(screen, found)


def _structure(metrics: dict, body: MassingIn) -> tuple[dict, list | None]:
    """R3 structural system for the building's scale, then the unit count the floor plans can hold.
    One function for both doors: the core size decides how much frontage is left for apartments, so a
    preview that skipped it would quote more units than the generated model draws."""
    from aec_data.floor_layout import plan_floors, reconcile_units, uses_corridor  # type: ignore

    if metrics["floors"] > MAX_STOREYS:      # a sliver of coverage turns any FAR into millions of floors
        raise HTTPException(422, f"this envelope needs more than {MAX_STOREYS} storeys; raise the coverage or "
                                 "lower the FAR")
    from .. import structure as st
    if body.steel and (not body.frame or body.units and body.unit_layout in ("walkup", "compact")):
        raise HTTPException(422, "A steel frame needs `frame`, and a layout with columns: walk-up and compact buildings stand on their side walls.")
    if body.unit_layout == "walkup" and body.units:
        return _walkup(metrics, body)
    if body.unit_layout == "compact" and body.units:
        return _compact(metrics, body)
    rec = st.recommend(metrics["building_height_m"], metrics["floors"], body.bay_m, body.use_type)
    # lateral core sized on the REAL footprint (recommend() used a nominal plate); the generator
    # extrudes it as thickened shear walls per floor
    rec["lateral_core"] = st.lateral_core(metrics["building_height_m"], metrics["floors"],
                                          float(metrics["plate_w"]), float(metrics["plate_d"]),
                                          rec["lateral_system"])
    if body.ground_use:
        # Asked BEFORE the units are reconciled, not after. A plate too narrow for a shop makes
        # `plan_floors` return nothing, which collapses the drawn unit count to zero and then skips
        # the block below entirely — so a refusal placed there never fired, and the caller got a
        # building with no apartments and no shop instead of a sentence saying why.
        from aec_data import ground_layout  # type: ignore
        why = ground_layout.problem(float(metrics["plate_w"]), float(metrics["plate_d"]), body.ground_use)
        if why or metrics["floors"] < 2:
            raise HTTPException(422, why or f"{ground_layout.phrase(body.ground_use)} at street level needs at least two floors")
    reconcile_units(metrics, units=body.units, unit_layout=body.unit_layout, core=body.core,
                    lat_core=rec["lateral_core"], ground_use=body.ground_use)
    plans = None
    if body.units and metrics["units"] and uses_corridor(body.unit_layout, body.core):
        lat = rec["lateral_core"]
        plans = plan_floors({**metrics, "units": metrics["units_program"]}, core=body.core, lat_core=lat,
                            core_wall=lat["wall_mm"] / 1000, ground_use=body.ground_use)
        if body.ground_use and not plans:
            from aec_data import ground_layout  # type: ignore
            raise HTTPException(422, ground_layout.problem(float(metrics["plate_w"]), float(metrics["plate_d"]), body.ground_use)
                                or f"{ground_layout.phrase(body.ground_use)} at street level needs at least two floors")
    if plans and body.frame:
        # columns follow the plan, so a bay can run longer than asked for: size for the span it really is
        from aec_data.frame_layout import plan_frame  # type: ignore
        frame = plan_frame(float(metrics["plate_w"]), float(metrics["plate_d"]), plans, bay=body.bay_m,
                           side=max(s["side_mm"] for s in rec["column_schedule"]) / 1000)
        if frame["max_span_m"] > body.bay_m:
            rec = {**st.recommend(metrics["building_height_m"], metrics["floors"], frame["max_span_m"], body.use_type),
                   "lateral_core": rec["lateral_core"]}
    if body.steel:
        _steel(metrics, plans, rec, body)
    _screen(metrics, plans, rec, body)
    return rec, plans


def _steel(metrics: dict, plans: list | None, rec: dict, body: MassingIn) -> None:
    """Swap the concrete frame for a steel one. The columns have to clear the doors with their fireproofing on, so the
    column lines are laid out again until the widest section fits the space kept for it."""
    from aec_data import frame_layout, ground_layout, steel_frame  # type: ignore
    fw, fd, f2f = float(metrics["plate_w"]), float(metrics["plate_d"]), float(metrics["floor_to_floor"])
    if body.use_type == "commercial" or not plans or not plans[0].get("core") or not plans[0].get("stair2"):
        # its loads are for apartments, and only a planned floor has walls round the second stair for beams to bear on
        raise HTTPException(422, "A steel frame needs planned apartments along a corridor, with a core whose walls brace it. Turn on units and core.")
    blocks = [frame_layout._rect(plans[0]["core"], plans[0]["core"]["wall"] / 2), frame_layout._rect(plans[0]["stair2"])]
    try:
        for side in (0.35, 0.4, 0.45, 0.5, 0.55, 0.6):
            frame = frame_layout.plan_frame(fw, fd, plans, bay=body.bay_m, side=side)
            steel = steel_frame.design(frame, blocks, plate=(fw, fd), floors=metrics["floors"], f2f=f2f, ground_extra=ground_layout.taller(plans, f2f))
            if steel["column_m"] + steel_frame.FINISH <= side + 1e-9:
                break
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    mm = round(side * 1000)
    rec.update(system="Steel frame with composite deck", lateral_system="Concrete core and stair walls", flags=[], base_column_mm=mm, top_column_mm=mm,
               rationale="Steel columns and beams carry the floors, and the concrete core braces them.", load_path="Gravity: slab on deck → beams → columns → foundation. Lateral: core walls → foundation.",
               members_mm={**rec["members_mm"], "slab": round(steel_frame.SLAB_M * 1000), "beam_depth": round(steel["deepest_m"] * 1000), "column": mm, "uses_beams": True},
               column_schedule=[{**s, "side_mm": mm} for s in rec["column_schedule"]])
    metrics["steel"] = steel


def _with_rooms(metrics: dict, plans: list, rec: dict, body: MassingIn) -> list:
    """The floor plans with rooms laid out around the columns `_write_ifc` will draw."""
    from aec_data import frame_layout, room_layout  # type: ignore
    columns = []
    if plans and body.frame and not plans[0].get("walkup"):
        side = max(s["side_mm"] for s in rec["column_schedule"]) / 1000
        columns = frame_layout.column_boxes(frame_layout.plan_frame(
            float(metrics["plate_w"]), float(metrics["plate_d"]), plans, bay=body.bay_m, side=side), side)
    return [room_layout.add_rooms(p, columns) for p in plans]


def _screen(metrics: dict, plans: list | None, rec: dict, body: MassingIn) -> None:
    """The bedroom mix as drawn, when rooms were asked for, and the code screen for a New York lot."""
    if plans and body.rooms:
        from aec_data import room_layout  # type: ignore

        plans = _with_rooms(metrics, plans, rec, body)
        metrics["mix"] = room_layout.mix(plans)
    if body.jurisdiction == "nyc" and body.use_type != "commercial":
        from aec_data.floor_layout import EXT_WALL  # type: ignore

        from .. import nyc_code_screen
        metrics["code_screen"] = nyc_code_screen.screen(
            metrics, plans, wwr=body.wwr, envelope=body.envelope,
            front_setback_m=max(0.0, body.front_setback - (0.0 if body.walls_inside_lot else EXT_WALL / 2)),      # to the wall's outer face
            slab_m=rec["members_mm"]["slab"] / 1000, ground_use=body.ground_use)


def _walkup(metrics: dict, body: MassingIn) -> tuple[dict, list]:
    """The one-stair walk-up's structure and units. Its side walls carry floors that span the full width, so it
    has no columns or central core whatever `frame` and `core` say."""
    from aec_data import floor_layout, walkup_layout  # type: ignore

    from .. import structure as st
    width = float(metrics["plate_w"])
    if why := walkup_layout.problem(width, float(metrics["plate_d"]), metrics["floors"]):
        raise HTTPException(422, why)
    metrics["units"] = max(1, metrics["units"])
    floor_layout.reconcile_units(metrics, units=True, unit_layout="walkup")
    rec = st.recommend(metrics["building_height_m"], metrics["floors"], width, body.use_type)
    rec["lateral_core"] = st.lateral_core(metrics["building_height_m"], metrics["floors"], width,
                                          float(metrics["plate_d"]), "bearing walls")
    rec.update(system="Bearing walls", lateral_system="Side walls and stair walls", flags=[],
               rationale="A narrow building: concrete floors span between the side walls, with no columns.",
               load_path="Gravity: floors → side walls → foundation. Lateral: side walls and stair walls → foundation.")
    plans = floor_layout.plan_floors({**metrics, "units": metrics["units_program"]}, walkup=True)
    _screen(metrics, plans, rec, body)
    return rec, plans


def _compact(metrics: dict, body: MassingIn) -> tuple[dict, list]:
    """A compact elevator building's structure and units. Side walls and the stair and lift shafts carry the floors,
    with a few columns where apartments meet. New York only: it relies on that city's rules for one stair and for
    two interlocking ones."""
    from aec_data import compact_layout, floor_layout  # type: ignore

    from .. import structure as st
    if body.jurisdiction != "nyc":
        raise HTTPException(422, "The compact elevator layout follows New York City's stair rules. Set the jurisdiction to nyc.")
    width, depth = float(metrics["plate_w"]), float(metrics["plate_d"])
    if why := compact_layout.problem(width, depth, metrics["floors"], float(metrics["floor_to_floor"])):
        raise HTTPException(422, why)
    metrics["units"] = max(1, metrics["units"])
    floor_layout.reconcile_units(metrics, units=True, unit_layout="compact")
    plans = floor_layout.plan_floors({**metrics, "units": metrics["units_program"]}, compact=True)
    span = width if not plans[-1]["columns"] else width / 2
    rec = st.recommend(metrics["building_height_m"], metrics["floors"], span, body.use_type)
    rec["lateral_core"] = st.lateral_core(metrics["building_height_m"], metrics["floors"], width, depth, "bearing walls")
    rec.update(system="Bearing walls with a few columns" if plans[-1]["columns"] else "Bearing walls",
               lateral_system="Side walls, stair and elevator shafts", flags=[],
               rationale="A narrow building: concrete floors span between the side walls and the stair and elevator shafts.",
               load_path="Gravity: floors → side walls, shafts and columns → foundation. Lateral: side walls and shafts → foundation.")
    _screen(metrics, plans, rec, body)
    return rec, plans


def _write_ifc(metrics: dict, rec: dict, body: MassingIn, path: str, name: str) -> None:
    """Write the sized building to `path`. The project route and the start page's package share it, so a
    building saved as a project is the one that was downloaded."""
    from aec_data.massing import generate_ifc  # type: ignore
    mm = rec["members_mm"]
    members = {"slab_m": mm["slab"] / 1000, "column_m": mm["column"] / 1000,
               "beam_depth_m": mm["beam_depth"] / 1000, "beam_width_m": max(0.3, mm["beam_depth"] / 1000 * 0.6),
               "column_schedule_mm": [s["side_mm"] for s in rec["column_schedule"]],
               "lateral_core": rec["lateral_core"]}
    generate_ifc(metrics, path, name=name, frame=body.frame, bay=body.bay_m, units=body.units,
                 envelope=body.envelope, wwr=body.wwr, core=body.core, unit_layout=body.unit_layout,
                 members=members, rooms=body.rooms, foundation=metrics.get("foundation"),
                 systems=metrics.get("systems"), steel=metrics.get("steel"),
                 erection=metrics.get("erection"), parking=body.parking,
                 parcel_polygon=metrics.get("buildable_polygon"), ground_use=body.ground_use)


def compute_massing_only(body: MassingIn) -> dict:
    from aec_data.massing import compute_massing  # type: ignore
    metrics = compute_massing(body.model_dump())
    if body.shape != "dome":
        _structure_and_units(metrics, body)
    return _slim(metrics)


@router.post("/projects/{pid}/model/ensure")
def ensure_model(pid: str, storeys: int = 3, storey_height: float = 3.5,
                 db: Session = Depends(get_db), actor: str = Depends(require_role("editor"))):
    """R28-UNIFY — opening a project guarantees there is something to draw on.

    Creating a blank model already existed as `POST /model/blank`, but only as an explicit user
    action, so a project with no model still opened into an empty viewer with nothing to author
    against. This is the same capability made **idempotent** so an open path can call it every time.

    Three outcomes, and they are deliberately distinct because two of them look identical from the
    outside and only one is safe to act on:

    * `found` — a readable model is already there. **Nothing is written.** Idempotence is the whole
      safety property: an ensure that could overwrite is a data-loss endpoint wearing a helpful name.
    * `created` — the project had no model, and a blank authorable one now exists.
    * `broken_reference` — `source_ifc` is SET but the file is not readable. **Refused.** This is the
      dangerous case: it is not "no model", it is a model that has gone missing, and quietly replacing
      it with an empty one would destroy the only pointer to something that may be recoverable — and
      would report success while doing it. The caller is told what path is missing so somebody can go
      and look for it.
    """
    import os.path

    from aec_data.massing import generate_blank_ifc  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")

    # LOCK-BOUNDARY. This is a CHECK-THEN-ACT, not a read-modify-write: it reads `source_ifc`,
    # concludes from its emptiness that no model exists, and installs one. Unlocked, two
    # concurrent calls both read empty, both run `generate_blank_ifc` over the SAME fixed path,
    # and both report `created: True` — and a call concurrent with a bake or an undo overwrites
    # that version's pointer with a blank model. The lock has to span the DECISION, not just the
    # write, which is why the early returns sit inside it: a lock taken after the branch protects
    # nothing this route does.
    with pid_lock.mutating(pid):
        db.refresh(p)
        if p.source_ifc:
            if os.path.exists(p.source_ifc):
                return {"status": "found", "created": False, "source_ifc": p.source_ifc,
                        "note": "the project already has a readable model; nothing was written"}
            return {"status": "broken_reference", "created": False, "source_ifc": p.source_ifc,
                    "note": "this project points at a model that is not readable. Refusing to replace it "
                            "with a blank one: that would destroy the only reference to a model which may "
                            "still be recoverable, and would report success while doing it. Restore the "
                            "file, or clear source_ifc first if the loss is accepted."}

        _ifc_path(pid).mkdir(parents=True, exist_ok=True)
        ifc_path = _ifc_path(pid, "source.ifc")
        # Staged here too, even though the generate already sits inside the lock: a reader that does
        # NOT take the lock (a future one, or an operator tool) can still observe the published path
        # mid-write. `publish_source_ifc` re-enters the lock reentrantly.
        with staged_ifc(ifc_path) as staged:
            generate_blank_ifc(str(staged), name=p.name or "Model", storeys=storeys,
                               storey_height=storey_height)
            created_path = publish_source_ifc(db, p, pid, staged, ifc_path)
    audit.record(db, action="ifc.ensure", actor=actor, method="POST",
                 path=f"/projects/{pid}/model/ensure", detail={"storeys": storeys})
    db.commit()
    _publish_bg(pid)
    return {"status": "created", "created": True, "source_ifc": created_path,
            "storeys": storeys, "storey_height": storey_height,
            "note": "the project had no model; a blank authorable one was created so drawing can "
                    "start immediately"}

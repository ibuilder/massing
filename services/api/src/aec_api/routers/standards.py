"""ISO 19650 / openBIM standards endpoints — CDE container discipline + requirements register."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy import delete, func
from sqlalchemy.orm import Session

from .. import (
    bim_kpi,
    bsdd,
    cde,
    ids_authoring,
    mcp_tools,
    models,
    openbim,
    openbim_quality,
    soft_clash,
    standards_expert,
)
from ..db import get_db
from ..models import Project
from ..rbac import current_user, require_identified, require_platform_admin, require_role

router = APIRouter()


def _project(db: Session, pid: str) -> Project:
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    return p


@router.get("/projects/{pid}/bep")
def bep_generate(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """BEP-GEN: the **BIM Execution Plan** generated from the project's live configuration (ISO 19650) —
    standards + classification, information requirements (EIR/BEP/AIR + IDS), the RACI responsibility
    matrix, CDE container state, the model's exchange formats, and the model-quality acceptance gates.
    Always current — it reflects present state, not a stale point-in-time document. 404 if no project."""
    from .. import bep
    _project(db, pid)
    return bep.generate(db, pid)


@router.get("/projects/{pid}/cde/status")
def cde_status(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """CDE container rollup (ISO 19650): state distribution WIP/Shared/Published/Archived,
    suitability spread, and CDE-discipline metrics (revision control, approval-status coverage,
    metadata completeness)."""
    _project(db, pid)
    return cde.status(db, pid)


@router.get("/projects/{pid}/info-requirements/register")
def requirements_register(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The information-requirements register (OIR/AIR/PIR/EIR/BEP/MIDP/TIDP) with issued/draft
    counts and core-document coverage (EIR, BEP, AIR)."""
    _project(db, pid)
    return cde.requirements(db, pid)


@router.get("/projects/{pid}/info-requirements/cascade")
def requirements_cascade(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The ISO 19650 requirement flow-down — OIR → PIR/AIR → EIR → MIDP/TIDP linked by each record's
    `derives_from` — as a tiered tree plus cascade health (orphans that don't trace up to
    organizational intent; links pointing the wrong way)."""
    _project(db, pid)
    return cde.cascade(db, pid)


@router.get("/projects/{pid}/info-requirements/delivery-plan")
def requirements_delivery_plan(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The MIDP/TIDP delivery plan — information requirements against their programme dates with
    overdue / due-soon status, a per-month roll-up, the next deliverable, and LOIN-specification
    coverage (EN 17412 Level of Information Need)."""
    _project(db, pid)
    return cde.delivery_plan(db, pid)


@router.get("/projects/{pid}/cde/exchange-acceptance")
def cde_exchange_acceptance(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """ISO 19650-6 information-exchange acceptance — each exchanged (non-WIP) container reviewed against
    completeness / suitability / authorization / traceability, with the non-conforming ones flagged."""
    _project(db, pid)
    return cde.exchange_acceptance(db, pid)


@router.get("/projects/{pid}/openbim/quality")
def openbim_quality_scan(pid: str, use_case: str | None = None, db: Session = Depends(get_db),
                         _: str = Depends(require_role("viewer"))):
    """openBIM quality of the loaded model: LOIN per element, IFC export health, bSDD alignment, and
    (when ?use_case= names an IDS use case) IDS rule-compliance scoring. Needs a loaded model."""
    _project(db, pid)
    from .properties import _INDEX, _ensure_loaded
    _ensure_loaded(pid)
    idx = _INDEX.get(pid)
    if not idx:
        raise HTTPException(404, "no properties index for project — load a model first")
    specs = ids_authoring.specs_for_use_case(use_case) if use_case else None
    out = openbim_quality.summary(idx, specs)
    out["use_case"] = use_case
    return out


@router.get("/projects/{pid}/lod/matrix")
def lod_matrix(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The target LOD matrix (stage x discipline x element category -> LOD 100..500), or the RIBA/AIA
    stage defaults when the register carries none."""
    _project(db, pid)
    from .. import lod
    return lod.matrix(db, pid)


@router.get("/projects/{pid}/lod/assessment")
def lod_assessment(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Achieved-LOD assessment of the loaded model (inferred from LOIN facet completeness) against the
    target matrix. Returns targets only when no model is loaded."""
    _project(db, pid)
    from .. import lod
    from .properties import _INDEX, _ensure_loaded
    try:
        _ensure_loaded(pid)
    except Exception:                     # noqa: BLE001 — no model loaded is a valid (targets-only) state
        pass
    return lod.assess(db, pid, _INDEX.get(pid))


@router.get("/projects/{pid}/lod/handover-readiness")
def lod_handover_readiness(pid: str, limit: int = 200, db: Session = Depends(get_db),
                           _: str = Depends(require_role("viewer"))):
    """LOD 500 handover readiness as a **work list**, not a percentage.

    LOD 500 is a field-verified as-built assertion — it is earned by someone going and looking, never
    by adding geometry. This reports which elements are short of it and what to do about each:
    unverified, verified-but-outside-tolerance (a finding, not a handover), verified with no stated
    accuracy, or thin on information for turnover.
    """
    _project(db, pid)
    from .. import lod
    from .properties import _INDEX, _ensure_loaded
    try:
        _ensure_loaded(pid)
    except Exception:                     # noqa: BLE001 — no model loaded is a valid (empty) state
        pass
    return lod.handover_readiness(db, pid, _INDEX.get(pid), limit=max(1, min(limit, 2000)))


@router.get("/projects/{pid}/naming/conventions")
def naming_conventions(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The document/container filename + drawing sheet-ID naming conventions the validator enforces."""
    _project(db, pid)
    from .. import naming
    return naming.conventions()


@router.get("/projects/{pid}/naming/validate")
def naming_validate(pid: str, name: str, kind: str = "container",
                    db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Validate a single name against the convention. kind = container | sheet."""
    _project(db, pid)
    from .. import naming
    return naming.validate(name, kind)


@router.get("/projects/{pid}/naming/audit")
def naming_audit(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Audit the CDE containers + drawing register for naming-convention compliance."""
    _project(db, pid)
    from .. import naming
    return naming.audit(db, pid)


def _idx_for(pid: str):
    from .properties import _INDEX, _ensure_loaded
    try:
        _ensure_loaded(pid)
    except Exception:                     # noqa: BLE001 — no model is a valid (empty-result) state
        pass
    return _INDEX.get(pid)


@router.get("/projects/{pid}/model/query/views")
def model_query_views(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The saved model-analytics views (count by discipline / class / storey / type)."""
    _project(db, pid)
    from .. import model_query
    return {"views": model_query.saved_views()}


@router.get("/projects/{pid}/model/query")
def model_query_run(pid: str, view: str | None = None, group_by: str = "ifc_class", agg: str = "count",
                    quantity: str | None = None, db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """Analytics query over the loaded model — a saved ?view=, or ad-hoc group_by / agg=sum&quantity=."""
    _project(db, pid)
    from .. import model_query
    idx = _idx_for(pid)
    return model_query.run_saved(idx, view) if view else model_query.query(idx, group_by, agg, quantity)


@router.get("/projects/{pid}/model/select")
def model_select(pid: str, q: str, limit: int = 5000, db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """QUERY-DSL — select elements with a selector string (`IfcWall & Pset_WallCommon.FireRating=2HR &
    storey=L3`) → matching GUIDs + the parsed predicates. One grammar scopes clash runs, view filters,
    schedules, bulk edits, and MCP tools. Bad query → 422."""
    from fastapi import HTTPException

    from .. import query_dsl
    _project(db, pid)
    try:
        return query_dsl.select(_idx_for(pid), q, limit=min(max(limit, 1), 20000))
    except query_dsl.QueryError as e:
        raise HTTPException(422, str(e))


@router.post("/projects/{pid}/model/load-timing")
def record_load_timing(pid: str, body: dict = Body(...), db: Session = Depends(get_db),
                       user: str = Depends(current_user),
                       _: str = Depends(require_role("viewer"))):
    """R39-VIEWER-OBS — record one viewer model-load. Best-effort; the client drops the promise.

    `require_role` is not optional here even though the payload is uninteresting: this is a
    `/projects/{pid}` route, and a project-scoped route without a role check takes its project from
    whoever calls it. That is the exact shape of the privilege side-door this repo has already found.

    Every field is clamped rather than trusted. The client is a browser and its numbers are
    attacker-controlled: an unclamped `total_ms` poisons every percentile this table exists to
    report, which is a quiet way to make the instrument lie.
    """
    _project(db, pid)

    def _ms(key: str) -> int | None:
        v = body.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return None
        # NaN/inf never compare into range, so they fall out here rather than reaching the column.
        return int(v) if 0 <= v <= 86_400_000 else None

    outcome = str(body.get("outcome") or "ok")
    row = models.ViewerLoadTiming(
        project_id=pid, actor=user,
        model_id=str(body.get("modelId") or "")[:200] or None,
        outcome=outcome if outcome in ("ok", "invisible", "stalled", "failed") else "ok",
        bucket=str(body.get("bucket") or "unknown")[:20],
        bytes=_ms("bytes"), fetch_ms=_ms("fetchMs"), parse_ms=_ms("parseMs"),
        first_frame_ms=_ms("firstFrameMs"), total_ms=_ms("totalMs"),
        canvas_w=_ms("canvasW"), canvas_h=_ms("canvasH"),
    )
    db.add(row)
    # Retention, so a table written on every model load cannot grow without bound. Time-based rather
    # than row-based: one indexed DELETE that matches nothing on almost every call, versus a COUNT on
    # every insert. `error_log` caps rows because an operator reads it as a list; this is read as an
    # aggregate, where "the last 90 days" is the meaningful window anyway.
    db.execute(delete(models.ViewerLoadTiming).where(
        models.ViewerLoadTiming.ts < datetime.now(timezone.utc) - timedelta(days=90)))
    db.commit()
    return {"recorded": True}


@router.get("/projects/{pid}/model/load-timings")
def load_timings(pid: str, days: int = 30, db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """R39-VIEWER-OBS — p50/p95 of the load journey, by model-size band.

    Percentiles are computed in Python, not SQL: SQLite has no `percentile_cont`, and this runs on
    both dialects. The row cap below bounds that in memory.

    **`ok_rate` is reported beside every percentile on purpose.** Percentiles are computed over the
    loads that finished, so a band whose loads mostly stall would otherwise show an excellent p95
    drawn from its handful of survivors. The rate is what stops that reading as good news.
    """
    since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))
    # ONE statement for both numbers. `count(*) OVER ()` is evaluated across the whole filtered
    # set before `LIMIT` applies, so `total` is the population and `rows` is the window — from a
    # single snapshot. Two separate queries would be read under READ COMMITTED at two different
    # instants, and a concurrent write between them can make `total < len(rows)`: `truncated` then
    # reads False on a result that WAS truncated, which is exactly the disclosure this endpoint
    # was changed to make. A cap disclosure has to be atomic with the thing it discloses.
    # `db.query(...)`, not `db.execute(select(...))`: this is a GET, and `test_mutating_get.py`
    # reports a GET that reaches `db.execute` unless a reason is written into its baseline. The
    # baseline is deliberately not an allowlist that grows, and there is nothing to justify here —
    # the read expresses itself perfectly well through the Query API.
    hits = (db.query(models.ViewerLoadTiming, func.count().over().label("scoped_total"))
            .filter(models.ViewerLoadTiming.project_id == pid,
                    models.ViewerLoadTiming.ts >= since)
            .order_by(models.ViewerLoadTiming.ts.desc())
            .limit(20_000).all())
    rows = [h[0] for h in hits]
    total = int(hits[0][1]) if hits else 0

    def pct(vals: list[int], q: float) -> int | None:
        if not vals:
            return None
        vs = sorted(vals)
        # Nearest-rank. The index is clamped because ceil(q*n)-1 lands on n for q=1.0.
        return vs[min(len(vs) - 1, max(0, math.ceil(q * len(vs)) - 1))]

    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r.bucket, []).append(r)
    out = []
    for bucket, rs in sorted(by.items()):
        done = [r.total_ms for r in rs if r.outcome in ("ok", "invisible") and r.total_ms is not None]
        out.append({
            "bucket": bucket, "loads": len(rs),
            "ok_rate": round(sum(1 for r in rs if r.outcome == "ok") / len(rs), 3),
            "invisible": sum(1 for r in rs if r.outcome == "invisible"),
            "stalled": sum(1 for r in rs if r.outcome == "stalled"),
            "failed": sum(1 for r in rs if r.outcome == "failed"),
            "p50_ms": pct(done, 0.50), "p95_ms": pct(done, 0.95),
        })
    # `loads` is what this window holds, `load_total` what the period recorded. The cap above
    # bounds the in-memory percentile computation; before this it also silently bounded the
    # ANSWER, so a busy month reported 20,000 loads whatever the real figure was — and every
    # percentile below was computed from the newest slice while being labelled as the period's.
    return {"days": days, "loads": len(rows), "load_total": total,
            "truncated": total > len(rows), "buckets": out}


@router.post("/projects/{pid}/answer/cited-query")
def answer_cited_query(pid: str, payload: dict = Body(...), db: Session = Depends(get_db),
                       _: str = Depends(require_role("viewer"))):
    """CITED-ANSWER — a deterministic model query that returns a **CitedAnswer**: every claim traces to the
    GUIDs it is derived from, with a coverage %, an uncited-claim guard, and source-conflict surfacing. The
    first producer of the provenance contract shared by the AI command bar / RFI-QA / KG answers. Body:
    `{query: <QUERY-DSL>, property?: <Pset.Prop>}`. Bad query → 422."""
    from .. import cited_answer, persona_answer, query_dsl
    _project(db, pid)
    q = str(payload.get("query") or "").strip()
    if not q:
        raise HTTPException(422, "query is required")
    try:
        out = cited_answer.cited_query(_idx_for(pid), q, prop=payload.get("property") or None,
                                       model_id=pid)
    except query_dsl.QueryError as e:
        raise HTTPException(422, str(e))
    if payload.get("persona"):
        out = persona_answer.shape(out, str(payload["persona"]))
    return out


@router.get("/projects/{pid}/model/fill-matrix")
def model_fill_matrix(pid: str, min_count: int = 1, db: Session = Depends(get_db),
                      _: str = Depends(require_role("viewer"))):
    """FILL-MATRIX — a category × property fill-rate pivot over the model: per IFC class, which pset field is
    systematically blank, with the **blank GUIDs** per property (feed them + a value to a bulk edit — the
    analytics → selection → bulk-write loop) + the worst partially-filled fields. Empty result without a
    loaded model."""
    from .. import fill_matrix as fm
    _project(db, pid)
    return fm.matrix(_idx_for(pid), min_count=max(1, min_count))


@router.post("/projects/{pid}/progress/rollup")
def progress_rollup(pid: str, payload: dict = Body(...), db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """PROGRESS-ROLLUP — percent-complete from as-built element presence: given the design element set and
    the installed GUIDs, roll up % complete by IFC class · discipline · level · overall, **by count and by
    value**. Body: `{installed_guids, elements?}`; when `elements` is omitted the design set is derived from
    the model's property index."""
    from .. import progress_rollup as pr
    _project(db, pid)
    elements = payload.get("elements")
    if not elements:
        idx = _idx_for(pid) or {}
        elements = [{"guid": g, "ifc_class": e.get("ifc_class"), "storey": e.get("storey")}
                    for g, e in idx.items()]
    return pr.rollup(elements, payload.get("installed_guids") or [])


@router.post("/projects/{pid}/progress/capture-diff")
def progress_capture_diff(pid: str, payload: dict = Body(...), db: Session = Depends(get_db),
                          _: str = Depends(require_role("viewer"))):
    """SCAN-4D — the diff between two capture timestamps: newly installed per class/level, elements that
    *disappeared* (re-scan/rework flag), the progress delta and a daily rate. Body: `{installed_t1,
    installed_t2, t1?, t2?, elements?}`; elements derive from the model's property index when omitted.

    CAPTURE-SESSION: `{"derive": "field_verification", "t1": …, "t2": …}` fills both installed sets
    from the Field Verification register instead — every element observed on or before each date.
    **A capture derived this way is CUMULATIVE**, so `removed` is structurally empty and this call
    cannot raise a rework flag; `derived.note` says so and `derived.undated` counts the verifications
    no date could place. Opt-in rather than a fallback: an empty `installed_t1` means *the caller
    sent nothing*, and silently answering a different question than the one asked is how a screen
    comes to show a diff over a set nobody chose.
    """
    from .. import modules as me
    from .. import progress_rollup as pr
    _project(db, pid)
    elements = payload.get("elements")
    if not elements:
        idx = _idx_for(pid) or {}
        elements = [{"guid": g, "ifc_class": e.get("ifc_class"), "storey": e.get("storey")}
                    for g, e in idx.items()]
    t1, t2 = payload.get("t1"), payload.get("t2")
    set1, set2 = payload.get("installed_t1") or [], payload.get("installed_t2") or []
    derived: dict | None = None
    if str(payload.get("derive") or "") == pr.DERIVED_FIELD_VERIFICATION:
        recs = me.list_records(db, "field_verification", pid, limit=200_000) \
            if "field_verification" in me.TABLES else []
        a, b = pr.installed_as_of(recs, t1), pr.installed_as_of(recs, t2)
        set1, set2 = a["guids"], b["guids"]
        # The provenance of both sides, in one object rather than two flat key families: a caller
        # that reads `derived` at all has to read which date each count belongs to, and a pair of
        # `derived_t1_count` / `derived_t2_count` invites reading one and not the other.
        derived = {"source": a["source"], "note": a["note"],
                   "t1": {"as_of": t1, "count": a["count"]},
                   "t2": {"as_of": t2, "count": b["count"]},
                   "undated": a["undated"],
                   "register_earliest": a["earliest"], "register_latest": a["latest"],
                   # Structurally, not incidentally: a cumulative set cannot shrink. Published so a
                   # consumer can suppress the rework half rather than render an empty table that
                   # reads as "no rework found".
                   "cumulative": True}
    out = pr.capture_diff(elements, set1, set2, t1, t2)
    out["derived"] = derived
    return out


@router.get("/projects/{pid}/rules")
def rules_get(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """RULE-LIB — the project's user-authored parametric rule library (falls back to the starter set
    until one is saved). Each rule = a scope selector + a require selector + a severity."""
    from .. import rule_library
    _project(db, pid)
    stored = rule_library.load(pid)
    return {"rules": stored or rule_library.STARTER_RULES, "seeded": not stored}


@router.put("/projects/{pid}/rules")
def rules_put(pid: str, rules: list[dict] = Body(..., embed=True),
              db: Session = Depends(get_db), _: str = Depends(require_role("editor"))):
    """Replace the project's rule library. Every rule's selectors are validated (QUERY-DSL) before
    anything is written — a bad selector rejects the whole save with 422."""
    from .. import rule_library
    _project(db, pid)
    try:
        saved = rule_library.save(pid, rules)
    except rule_library.QueryError as e:
        raise HTTPException(422, str(e))
    return {"saved": len(saved), "rules": saved}


@router.get("/firm/rules")
def firm_rules_get(_: str = Depends(require_identified)):
    """R27-FIRM-MEMORY — the firm's standard rules, the ones that do not change per project.

    Not project-scoped, deliberately: a firm's standards are precisely what survives a job. Today they
    get re-authored per project, which turns one standard into forty slightly different ones with no
    way to say which is the standard.
    """
    from .. import firm_standards
    return {"rules": firm_standards.load_rules(), "scope": firm_standards.FIRM_SCOPE}


@router.put("/firm/rules")
def firm_rules_put(rules: list[dict] = Body(..., embed=True),
                   _: str = Depends(require_platform_admin)):
    """Replace the firm library. **Platform**-admin only, not project-admin.

    This route was gated `require_role("admin")`, which on a path with no `{pid}` turns `pid` into a
    caller-supplied QUERY parameter — so the caller picked which project's role was checked. Any user
    could register, create a throwaway project they own, and `PUT /firm/rules?pid=<that project>`;
    verified returning `200 {"saved": 1}`. Since this replaces the library, it also deleted the firm's
    real standards, leaving every project's rule-check to pass against nothing.

    A project editor may override a firm standard on their
    own job (that is legitimate and stays visible), but changing what the firm stands for is not a
    per-project act — which is exactly what the old gate made it. Validated by the same QUERY-DSL check a project save uses: a rule invalid on a
    project must not be accepted merely because it was authored at the firm level."""
    from .. import firm_standards, rule_library
    try:
        saved = firm_standards.save_rules(rules)
    except rule_library.QueryError as e:
        raise HTTPException(422, str(e))
    return {"saved": len(saved), "rules": saved}


@router.get("/projects/{pid}/rules/effective")
def rules_effective(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The rules that actually apply here: the firm's, with this project's layered over them by rule id.

    Every rule reports its `source`, and a project rule that displaces a firm one carries the version
    it replaced under `overrides`. Overriding is legitimate — a client standard differing from the
    firm's is normal — but it has to be **visible**, because the failure mode is not a wrong answer,
    it is a firm discovering its standards were quietly optional.
    """
    from .. import firm_standards
    _project(db, pid)
    return firm_standards.effective_rules(pid)


@router.get("/projects/{pid}/rules/space-pack")
def space_pack_get(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """RULE-PACK FOLD — the project's per-IfcSpace rule pack (dimensional thresholds · needs-daylight ·
    needs-wet-wall), stored beside the rule library and folded into /rules/run. Empty until saved."""
    from .. import rule_library
    _project(db, pid)
    return {"pack": rule_library.load_space_pack(pid)}


@router.put("/projects/{pid}/rules/space-pack")
def space_pack_put(pid: str, pack: dict = Body(..., embed=True),
                   db: Session = Depends(get_db), _: str = Depends(require_role("editor"))):
    """Replace the space rule pack. Validated (sections, severities, numeric ranges, type caps)
    before anything is written — a bad pack rejects the whole save with 422."""
    from .. import rule_library
    _project(db, pid)
    try:
        saved = rule_library.save_space_pack(pid, pack)
    except rule_library.QueryError as e:
        raise HTTPException(422, str(e))
    return {"pack": saved}


@router.get("/projects/{pid}/rules/run")
def rules_run(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Check the loaded model against the rule library → per-rule pass/fail + offending GUIDs + a
    by-severity rollup. When a space rule pack is stored and the project has a source IFC, the
    geometric space checks (dimensional / daylight / wet-wall, via the adjacency engine) run too and
    fold into the SAME rollup as `space:*` rows — one rule spine for elements AND spaces."""
    from .. import firm_standards, rule_library
    _project(db, pid)
    # FIRM-RULES-OPTIONAL. This was `rule_library.load(pid) or STARTER_RULES`: the project's own
    # rules and nothing else, so a firm standard a project inherits was never evaluated, and a
    # project with no library was checked against three samples with nothing in the response saying
    # so. `applicable_rules` answers both, and returns the provenance in the same dict so a caller
    # cannot take the rules and drop where they came from.
    app = firm_standards.applicable_rules(pid)
    out = firm_standards.attach_provenance(rule_library.run(_idx_for(pid), app["rules"]),
                                           app["rules"])
    out["provenance"] = app["provenance"]
    pack = rule_library.load_space_pack(pid)
    if pack:
        try:
            from ..deps import open_source_ifc
            space_rows = rule_library.run_space_pack(open_source_ifc(db, pid), pack)
        except HTTPException:
            out["space_rules_note"] = "space pack stored but no source IFC is loaded — space checks skipped"
        else:
            # Labelled, not left with a null source: these come from the space pack, not from any
            # rule library, and an unlabelled row beside labelled ones reads as "nobody knows".
            for row in space_rows:
                row["source"] = "space-pack"
                row["overrides"] = None
            out["rules"] = (out.get("rules") or []) + space_rows
            out["total_rules"] = len(out["rules"])
            for row in space_rows:
                if row["status"] == "fail":
                    out["failing_rules"] = out.get("failing_rules", 0) + 1
                    out["total_violations"] = out.get("total_violations", 0) + row["failed"]
                    bs = out.setdefault("by_severity", {})
                    bs[row["severity"]] = bs.get(row["severity"], 0) + 1
    return out


# VIEW-TEMPLATES (R18) — reusable layered view presets: class visibility + isolate scope + stacked
# color rules, deterministically resolvable.
@router.get("/projects/{pid}/view-templates")
def view_templates_get(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The project's saved view templates (empty until saved)."""
    from .. import view_templates as vt
    _project(db, pid)
    return {"templates": vt.load(pid)}


@router.put("/projects/{pid}/view-templates")
def view_templates_put(pid: str, templates: list[dict] = Body(..., embed=True),
                       db: Session = Depends(get_db), _: str = Depends(require_role("editor"))):
    """Replace the project's view templates. Every template is validated (selectors parse, colors are
    #rrggbb, caps hold) before anything is written — a bad template rejects the whole save with 422."""
    from .. import view_templates as vt
    _project(db, pid)
    try:
        saved = vt.save(pid, templates)
    except vt.QueryError as e:
        raise HTTPException(422, str(e))
    return {"saved": len(saved), "templates": saved}


@router.get("/projects/{pid}/view-templates/{tid}/resolve")
def view_template_resolve(pid: str, tid: str, db: Session = Depends(get_db),
                          _: str = Depends(require_role("viewer"))):
    """Resolve one template against the loaded model → the deterministic visible GUID list + color map
    (later rules win) — the one answer the viewer AND the drawing generators consume. 404 unknown id."""
    from .. import view_templates as vt
    _project(db, pid)
    t = next((x for x in vt.load(pid) if x["id"] == tid), None)
    if t is None:
        raise HTTPException(404, f"view template {tid!r} not found")
    return vt.resolve(_idx_for(pid), t)


@router.get("/projects/{pid}/view-templates/{tid}/graphics")
def view_template_graphics(pid: str, tid: str, cut: str = "", guids: str = "", detail: bool = False,
                           db: Session = Depends(get_db),
                           _: str = Depends(require_role("viewer"))):
    """R21-VG-OVERRIDES — the graphic state of a view template: weight, colour, pattern and halftone,
    resolved SEPARATELY for the cut side and the projection side.

    Cut lines are heavier than projection lines; that weight difference — not colour — is how a reader
    reads depth off a flat sheet, and it is what makes output look like a drawing rather than a dump.
    Overrides layer as partials, so a rule that names only a colour never flattens the weights beneath
    it. `cut` is an optional comma-separated GUID list naming what the view plane actually cuts.

    **VG-DARK: this used to return the per-element map unconditionally, and that is not a payload.**
    Measured on a 50,000-element index: 42,857 entries, **8.9 MB in a viewer-role GET**, on every call
    — and read by nothing, because the only client declaration for this route named two top-level keys
    (`cut`, `projection`) the server has never sent. What a screen asks is *what weight does each
    category draw at*, which `styles` answers in a handful of rows; the per-element map is now opt-in:

    - default — counts plus `styles`, the distinct resolved states and how many elements carry each;
    - `?guids=a,b,c` — those elements only, with anything not visible named in `graphics_unknown`;
    - `?detail=true` — the whole map, bounded at `max_graphics` with `graphics_truncated` set.

    `graphics_mode` says which of the three you got, and `graphics_count` is the full visible
    population in all three — *the length of what shipped is never the size of the answer* (TRUNC-COUNTED).
    """
    from .. import view_templates as vt
    _project(db, pid)
    t = next((x for x in vt.load(pid) if x["id"] == tid), None)
    if t is None:
        raise HTTPException(404, f"view template {tid!r} not found")
    cut_guids = {g.strip() for g in cut.split(",") if g.strip()} or None
    out = vt.graphics(_idx_for(pid), t, cut_guids)
    full: dict[str, dict] = out.pop("graphics")
    want = {g.strip() for g in guids.split(",") if g.strip()}
    if want:
        mode, shown = "guids", {g: full[g] for g in sorted(want) if g in full}
        unknown, truncated = sorted(want - set(full)), False
    elif detail:
        keys = sorted(full)[:vt.MAX_DETAIL]
        mode, shown = "all", {g: full[g] for g in keys}
        unknown, truncated = [], len(keys) < len(full)
    else:
        mode, shown = "none", {}
        unknown, truncated = [], False
    out["styles"] = vt.style_summary(full)
    out["style_count"] = len(out["styles"])
    out["graphics"] = shown
    out["graphics_count"] = len(full)
    out["graphics_mode"] = mode
    out["graphics_truncated"] = truncated
    out["graphics_unknown"] = unknown
    out["max_graphics"] = vt.MAX_DETAIL
    return out


# SMART-VIEWS — user-authored saved view presets (name + QUERY-DSL selector + isolate/color/hide).
@router.get("/projects/{pid}/smart-views")
def smart_views_get(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The project's saved smart views (property-driven view presets for the viewer)."""
    from .. import smart_views
    _project(db, pid)
    views = smart_views.load(pid)
    return {"views": views, "count": len(views)}


@router.put("/projects/{pid}/smart-views")
def smart_views_put(pid: str, views: list[dict] = Body(..., embed=True),
                    db: Session = Depends(get_db), _: str = Depends(require_role("editor"))):
    """Replace the project's smart views. Every view's selector is validated (QUERY-DSL) before
    anything is written — a bad selector rejects the whole save with 422."""
    from .. import smart_views
    _project(db, pid)
    try:
        saved = smart_views.save(pid, views)
    except smart_views.QueryError as e:
        raise HTTPException(422, str(e))
    return {"saved": len(saved), "views": saved}


@router.get("/projects/{pid}/smart-views/{vid}/run")
def smart_views_run(pid: str, vid: str, db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """Resolve a saved view's selector to the matching GUIDs (the viewer isolates / colours / hides
    them). 404 if the view id isn't saved."""
    from .. import smart_views
    _project(db, pid)
    view = next((v for v in smart_views.load(pid) if v["id"] == vid), None)
    if not view:
        raise HTTPException(404, f"no smart view '{vid}'")
    return smart_views.run(_idx_for(pid), view)


# RULE-LIB-2: the geometric checks a property selector can't express. Starter set when no checks
# are posted — clearance rows are derived from `soft_clash.CLEARANCE_RULES` (doors stay high;
# the other six enter at medium so existing projects do not light up high).
_GEO_DEFAULTS = [
    *soft_clash.geometry_clearance_checks(),
    {"kind": "clear_width", "name": "Accessible door clear width", "scope": "IfcDoor",
     "min_m": 0.815, "severity": "medium"},
    {"kind": "escape_distance", "name": "Space within reach of a door", "scope": "IfcSpace",
     "exits": "IfcDoor", "max_m": 60.0, "severity": "medium"},
]
_GEO_MAX_CHECKS = 20


@router.post("/projects/{pid}/rules/geometry/run")
def rules_geometry_run(pid: str, payload: dict = Body(default={}), db: Session = Depends(get_db),
                       _: str = Depends(require_role("editor"))):
    """Geometric/relational rule checks over the model's baked AABBs (the clash broad-phase path):
    `clearance` (approach space along the thin axis), `escape_distance` (straight-line to the
    nearest exit), `clear_width` (accessible opening width). Body `{checks: [{kind, scope, …}]}`
    with QUERY-DSL selector strings for scope/exits/obstructions; omit for the starter set.
    Editor role — this bakes geometry, like /clash."""
    from aec_data import geometric_rules  # type: ignore

    from .. import query_dsl
    from ..deps import source_ifc_path

    checks = payload.get("checks") or _GEO_DEFAULTS
    if not isinstance(checks, list) or len(checks) > _GEO_MAX_CHECKS:
        raise HTTPException(422, f"checks must be a list of at most {_GEO_MAX_CHECKS}")
    idx = _idx_for(pid)

    def _sel(q) -> set[str] | None:
        if q is None:
            return None
        try:
            return set(query_dsl.select(idx, str(q), limit=20000)["guids"])
        except query_dsl.QueryError as e:
            raise HTTPException(422, f"bad selector: {e}")

    resolved = []
    for c in checks:
        if c.get("kind") not in geometric_rules.KINDS:
            raise HTTPException(422, f"kind must be one of {geometric_rules.KINDS}")
        if c.get("kind") == "clearance":
            try:
                c = soft_clash.fill_clearance_check(c)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
        for p in ("distance_m", "max_m", "min_m"):
            if c.get(p) is not None:
                try:
                    ok = 0 < float(c[p]) <= 1000
                except (TypeError, ValueError):
                    ok = False
                if not ok:
                    raise HTTPException(422, f"{p} must be a number in (0, 1000]")
        resolved.append({**c, "scope": _sel(c.get("scope") or ""),
                         "exits": _sel(c.get("exits")) if c.get("exits") is not None else set(),
                         "obstructions": _sel(c.get("obstructions"))})
    boxes = geometric_rules.bake_boxes(source_ifc_path(db, pid))
    return geometric_rules.run(boxes, resolved)


@router.get("/projects/{pid}/model/roundtrip.csv")
def roundtrip_export(pid: str, props: str, db: Session = Depends(get_db),
                     _: str = Depends(require_role("viewer"))):
    """XLSX-ROUNDTRIP — the GUID-keyed property table for editing in Excel/Sheets: one row per
    element, columns = guid, ifc_class, name + the requested `Pset.Prop` columns (comma-separated).
    Re-import via POST /model/roundtrip/diff → the set_props_by_guid recipe."""
    import csv
    import io

    from .. import model_query
    _project(db, pid)
    fields = [p.strip() for p in (props or "").split(",") if p.strip()][:20]
    if not fields:
        raise HTTPException(422, "name at least one Pset.Prop column via ?props=")
    idx = _idx_for(pid) or {}

    # CSV formula-injection guard: Excel executes =+-@ leads; the diff parser strips one "'".
    # Lifted to `modules_query.csv_cell` so the module export uses the SAME one — two spellings of a
    # security guard is how one of them stops being applied.
    from ..modules_query import csv_cell as _cell

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["guid", "ifc_class", "name", *fields])
    for g, e in idx.items():
        w.writerow([g, e.get("ifc_class", ""), _cell(e.get("name")),
                    *[_cell(model_query._val(e, f.replace(".", "::", 1))) for f in fields]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="properties.csv"'})


def _sheet_rows(raw: bytes, filename: str) -> list[list[str]]:
    """An uploaded property sheet as rows of strings — .xlsx via openpyxl, else CSV (BOM-tolerant)."""
    import csv
    import io
    if filename.endswith(".xlsx"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        return [["" if c is None else str(c) for c in r] for r in wb.active.iter_rows(values_only=True)]
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))))


def _diff_row(guid: str, e: dict, row: list, prop_cols: list[tuple[int, str]]) -> tuple[list[dict], int]:
    """Diff ONE sheet row against its live index entry → (cell changes, unchanged-cell count).
    A blank cell means "no edit intended"; a leading "'" is the export's formula-injection guard
    being shed; `dtype` comes from the OLD value's type so numerics don't flip to strings."""
    from .. import model_query
    changes: list[dict] = []
    unchanged = 0
    for i, h in prop_cols:
        new = str(row[i]).strip() if i < len(row) else ""
        if new.startswith("'"):
            new = new[1:]
        if new == "":
            continue
        old = model_query._val(e, h.replace(".", "::", 1))
        old_s = "" if old is None else str(old)
        if new == old_s:
            unchanged += 1
            continue
        pset, prop = h.split(".", 1)
        dtype = ("bool" if isinstance(old, bool) else "int" if isinstance(old, int)
                 else "float" if isinstance(old, float) else "str")
        changes.append({"guid": guid, "pset": pset, "prop": prop,
                        "old": old_s or None, "new": new, "dtype": dtype})
    return changes, unchanged


@router.post("/projects/{pid}/model/roundtrip/diff")
async def roundtrip_diff(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                         _: str = Depends(require_role("viewer"))):
    """XLSX-ROUNDTRIP — DRY-RUN diff of an edited CSV/XLSX against the live property index: which
    cells would change (`{guid, pset, prop, old, new, dtype}`), which GUIDs are unknown. Nothing is
    written — apply the returned `changes` via the `set_props_by_guid` edit recipe (which republishes).
    Sheet parsing lives in `_sheet_rows`, the per-row cell diff in `_diff_row`."""
    _project(db, pid)
    idx = _idx_for(pid) or {}
    rows = _sheet_rows(await file.read(), (file.filename or "").lower())
    if not rows or "guid" not in [h.strip().lower() for h in rows[0]]:
        raise HTTPException(422, "first row must be a header containing a 'guid' column")
    header = [h.strip() for h in rows[0]]
    gcol = [h.lower() for h in header].index("guid")
    prop_cols = [(i, h) for i, h in enumerate(header)
                 if "." in h and i != gcol and h.lower() not in ("ifc_class", "name")]
    changes: list[dict] = []
    unknown: list[str] = []
    unchanged = 0
    checked = 0
    for row in rows[1:5001]:                          # bounded: a sheet, not a bulk-import channel
        if gcol >= len(row) or not str(row[gcol]).strip():
            continue
        guid = str(row[gcol]).strip()
        e = idx.get(guid)
        checked += 1
        if e is None:
            unknown.append(guid)
            continue
        row_changes, row_unchanged = _diff_row(guid, e, row, prop_cols)
        changes += row_changes
        unchanged += row_unchanged
    return {"checked": checked, "changes": changes[:1000], "truncated": len(changes) > 1000,
            # EVERY bound in this function is now reported, because a caller applies `changes`
            # verbatim through `set_props_by_guid`: a sheet with more changes than the cap was
            # applied in part and reported as whole. `change_count` is the number a screen should
            # print; `len(changes)` is the size of the page it was handed.
            "change_count": len(changes),
            "unknown_guids": unknown[:100], "unknown_count": len(unknown),
            "rows_read": max(0, len(rows) - 1), "rows_cap": 5000,
            "rows_truncated": len(rows) - 1 > 5000,
            "unchanged": unchanged}


@router.post("/projects/{pid}/ci/run")
def ci_run(pid: str, create_topics: bool = False, db: Session = Depends(get_db),
           actor: str = Depends(require_role("editor"))):
    """MODEL-CI — run the model check pack (rule library, completeness, clash, pinned IDS, quantity
    drift) → a pass/warn/fail report + badge, persisted as the project's latest CI result. With
    `create_topics=true`, each FAILING check becomes an open coordination Topic (BCF-model), so a CI
    failure round-trips to Solibri / ACC / BIMcollab like any other issue."""
    from .. import audit, model_ci
    from ..models import Topic
    _project(db, pid)
    rep = model_ci.run(db, pid, _idx_for(pid))
    created = 0
    if create_topics:
        for chk in rep["checks"]:
            if chk["status"] == "fail":
                db.add(Topic(project_id=pid, type="issue", status="open", author=actor,
                             title=f"Model CI: {chk['label']} failing",
                             description=f"{chk['summary']} (check `{chk['key']}`, run {rep['ran_at']})"))
                created += 1
        if created:
            audit.record(db, action="model_ci.create_topics", actor=actor, method="POST",
                         path=f"/projects/{pid}/ci/run", detail={"created": created})
        db.commit()
    return {**rep, "created_topics": created}


@router.get("/projects/{pid}/ci/latest")
def ci_latest(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The project's last MODEL-CI report (the badge source)."""
    from .. import model_ci
    _project(db, pid)
    return model_ci.latest(pid)


@router.get("/projects/{pid}/model/export.csv")
def model_export_csv(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Export the model element table as CSV (columnar, one row per element)."""
    _project(db, pid)
    from .. import model_query
    return Response(model_query.to_csv(_idx_for(pid)), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="model-{pid}.csv"'})


@router.get("/projects/{pid}/model/export.jsonld")
def model_export_jsonld(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Export the model elements as a JSON-LD graph (bSDD-style vocab, GlobalId as @id)."""
    _project(db, pid)
    from .. import model_query
    return model_query.to_jsonld(_idx_for(pid))


def _index_shape(pid: str) -> dict:
    """Adapt the in-memory columnar index ({guid: record}) to the element-index shape the IFC5 writer
    consumes (the same shape ifc5_reader produces). Empty but well-formed when no model is loaded."""
    idx = _idx_for(pid) or {}
    elements = []
    for rec in idx.values():
        elements.append({
            "guid": rec.get("guid"), "ifc_class": rec.get("ifc_class"), "name": rec.get("name"),
            "type_name": rec.get("type_name"), "storey": rec.get("storey"),
            "psets": rec.get("psets") or {}, "qtos": rec.get("qtos") or {},
        })
    classes = sorted({e["ifc_class"] for e in elements if e["ifc_class"]})
    storeys = sorted({e["storey"] for e in elements if e["storey"]})
    from ..model_index import get_meta  # per-project {schema, project, counts, facets}
    meta = get_meta(pid) or {}
    return {
        "schema": "IFC5", "project": meta.get("project") or {"guid": None, "name": None},
        "counts": {"elements": len(elements), "classes": len(classes), "storeys": len(storeys)},
        "facets": {"classes": classes, "storeys": storeys}, "elements": elements,
    }


@router.get("/projects/{pid}/model/export.ifcx")
def model_export_ifcx(pid: str, flavor: str = "ifcjson", db: Session = Depends(get_db),
                      _: str = Depends(require_role("viewer"))):
    """Export the model's element+property layer as IFC5 JSON. `flavor`: `ifcjson` (buildingSMART
    ifcJSON, default, full-fidelity round-trip) or `ifcx` (OpenUSD-style IFCX node list). Geometry is
    out of scope until web-ifc / Fragments add IFC5 upstream — this is the data write path."""
    _project(db, pid)
    from .. import licensing
    licensing.require_export("ifcx", "IFC5 / ifcJSON")   # openBIM data-out — Commercial+ when enforced
    from ..apppaths import add_data_src_to_path
    add_data_src_to_path()
    from aec_data import ifc5_writer  # type: ignore
    fl = "ifcx" if flavor == "ifcx" else "ifcjson"
    data = ifc5_writer.to_bytes(_index_shape(pid), fl, indent=2)
    return Response(data, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="model-{pid}.{fl}.ifcx"'})


@router.get("/projects/{pid}/model/export.parquet")
def model_export_parquet(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Export the model element table as Apache Parquet (columnar analytics — DuckDB / pandas / Polars).

    Needs the optional `pyarrow` dependency; returns 503 with a clear message when it isn't installed."""
    _project(db, pid)
    from .. import model_query
    try:
        data = model_query.to_parquet(_idx_for(pid))
    except RuntimeError as exc:  # pyarrow not installed
        raise HTTPException(503, str(exc))
    return Response(data, media_type="application/vnd.apache.parquet",
                    headers={"Content-Disposition": f'attachment; filename="model-{pid}.parquet"'})


@router.get("/projects/{pid}/model/columnar/stats")
def model_columnar_stats(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Interning/columnar efficiency stats for the loaded model — dedup ratio + estimated RAM saved by
    the BimOpenSchema-style string-interned columnar form vs the per-element JSON index."""
    _project(db, pid)
    from .. import bim_columns
    return bim_columns.interning_stats(_idx_for(pid))


@router.get("/projects/{pid}/model/columnar/aggregate")
def model_columnar_aggregate(pid: str, group_by: str = "ifc_class",
                             db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Columnar count group-by over the element table via pyarrow compute (vectorised, no row loop)."""
    _project(db, pid)
    from .. import bim_columns
    try:
        return bim_columns.aggregate(_idx_for(pid), group_by)
    except RuntimeError as exc:      # pyarrow absent
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/projects/{pid}/model/export/params.parquet")
def model_export_params_parquet(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Export the model's property/quantity set as an EAV Parquet table (the analytics-friendly store —
    query in DuckDB/pandas). Needs pyarrow; 503 if absent."""
    _project(db, pid)
    from .. import bim_columns
    try:
        data = bim_columns.params_parquet(_idx_for(pid))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    return Response(data, media_type="application/vnd.apache.parquet",
                    headers={"Content-Disposition": f'attachment; filename="model-{pid}-params.parquet"'})


@router.get("/projects/{pid}/bim-kpi/scorecard")
def bim_kpi_scorecard(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """The 10-category BIM KPI scorecard, graded from the CDE, model quality and the issue / asset /
    closeout records (categories with no inputs show 'n/a')."""
    _project(db, pid)
    return bim_kpi.scorecard(db, pid)


@router.get("/projects/{pid}/handover/acceptance")
def handover_acceptance(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Handover data-drop acceptance gate — the owner's checklist against the AIR (requirements,
    asset tags, as-builts, O&M, accepted completion certificate)."""
    _project(db, pid)
    return bim_kpi.handover_acceptance(db, pid)


@router.get("/projects/{pid}/standards/check")
def standards_check(pid: str, standard: str = "iso19650", db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """Standards-compliance check (iso19650 | cobie | ids | uniclass) against the project's own data:
    findings with the clause each references, recommendations, and a 0–100 readiness score."""
    _project(db, pid)
    return standards_expert.check(db, pid, standard)


@router.get("/bsdd/search")
def bsdd_search(q: str, dictionary: str | None = None, limit: int = 20,
                _: str = Depends(current_user)):
    """Free-text search the buildingSMART Data Dictionary for classes matching `q`
    (optionally scoped to one ?dictionary= URI). Reference-data lookup, not
    project-scoped. A bSDD outage surfaces as 502, not 500."""
    try:
        return {"classes": bsdd.search_classes(q, dictionary_uri=dictionary, limit=limit)}
    except RuntimeError as exc:
        raise HTTPException(502, "bSDD unavailable") from exc


@router.get("/bsdd/class")
def bsdd_class(uri: str, _: str = Depends(current_user)):
    """Fetch one bSDD class (with its properties) by full `uri`. 404 when the class
    isn't found; 502 when bSDD is unreachable."""
    try:
        cls = bsdd.get_class(uri)
    except RuntimeError as exc:
        raise HTTPException(502, "bSDD unavailable") from exc
    if cls is None:
        raise HTTPException(404, "class not found")
    return cls


@router.get("/openbim/capabilities")
def openbim_capabilities(_: str = Depends(current_user)):
    """The openBIM standards + version matrix this platform speaks — for each standard (IFC, BCF, IDS,
    bSDD, COBie, ISO 19650 CDE), which versions we can read and write. Derived from the live engines
    (BCF versions, IFC schemas), so it never drifts from what's actually implemented; a consumer/agent
    can ask 'do you read BCF 3.0?' without guessing."""
    return openbim.capabilities()


@router.get("/mcp/tools")
def mcp_tool_catalog(_: str = Depends(current_user)):
    """The tool catalog the MCP server exposes to external AI agents (name, description, input
    schema). The stdio server (services/api/mcp_server.py) drives these against a project."""
    return {"tools": mcp_tools.catalog(), "server": "services/api/mcp_server.py",
            "note": "Run the stdio MCP server and point Claude Desktop / Cursor at it to drive the "
                    "project by natural language. The MCP SDK (pip install -r services/api/requirements-mcp.txt) is optional."}


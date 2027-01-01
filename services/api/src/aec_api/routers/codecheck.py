"""Code-compliance endpoints — applicable code sections from a project description (LLM/rules), and a
computed occupancy-load + egress-capacity pre-check over the model (W9-2)."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import audit, codecheck, storage
from ..db import get_db
from ..models import Project, Topic
from ..rbac import current_user, require_role
from ..throttle import rate_limited

router = APIRouter()
_throttle = rate_limited("draft", 30)          # LLM call when a key is set


@router.get("/codes/families")
def code_families(_: str = Depends(current_user)):
    """CODE-1: the model-code family + edition catalog (IBC/IRC/IECC/… on their 3-year cycle) plus the
    documented national baseline. Reference facts — not jurisdiction-specific."""
    from aec_data import codes  # type: ignore

    return codes.families()


@router.get("/codes/adoptions")
def code_adoptions(jurisdiction: str = "", _: str = Depends(current_user)):
    """CODE-1: resolve a jurisdiction (USPS state code, e.g. `CA`) to its adopted code editions — falls
    back to the national baseline when not seeded. Always carries a 'verify with the AHJ' note; adoption
    facts change each cycle. Pass no jurisdiction for the baseline; the seed list is at `/codes/seeded`."""
    from aec_data import codes  # type: ignore

    return codes.resolve(jurisdiction)


@router.get("/codes/seeded")
def code_seeded(_: str = Depends(current_user)):
    """CODE-1: the USPS state codes that have a specific adoption seed (everything else → baseline)."""
    from aec_data import codes  # type: ignore

    return {"jurisdictions": codes.seeded_jurisdictions()}


@router.get("/codes/ids")
def codes_ids(description: str = "", edition: str = "", title: str = "", download: bool = False,
              _: str = Depends(current_user)):
    """CODE-5: the applicable code requirements as a buildingSMART **IDS 1.0** file (the machine-checkable
    subset) from a project description — validate an IFC against it in any IDS checker. `download=true`
    returns the `.ids` XML attachment; otherwise JSON with the fired code topics + `ids_xml`."""
    out = codecheck.code_ids(description, edition or None, title)
    if download:
        from fastapi import Response
        return Response(out["ids_xml"], media_type="application/xml",
                        headers={"Content-Disposition": 'attachment; filename="code-requirements.ids"'})
    return out


@router.post("/projects/{pid}/codecheck")
async def code_check(pid: str, description: str = Body("", embed=True),
                     context: str | None = Body(None, embed=True),
                     _: str = Depends(require_role("viewer")), __: None = Depends(_throttle)):
    """Applicable IBC/ADA/IECC provisions (code + section + requirement) for the described project.
    Claude when an API key is set; a deterministic IBC checklist otherwise. Always confirm with the AHJ."""
    return await run_in_threadpool(codecheck.check, description, context)


@router.get("/projects/{pid}/codecheck/egress")
def codecheck_egress(pid: str, sprinklered: bool | None = None, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """W9-2: COMPUTED occupancy load (IBC 1004) + egress capacity (IBC 1005) from the model's
    IfcSpaces/IfcDoors — the depth layer above the presence-only /elements/code-check. Reads spaces
    straight from the source IFC (they aren't in the physical-element index). CODE-3: the IBC
    **edition auto-resolves from the project's jurisdiction** (set it via PATCH /projects/{pid});
    unset → national baseline. Pre-check assist with cited IBC sections; NOT a certified review."""
    from aec_data.ifc_loader import open_model  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — occupancy/egress needs a model with IfcSpaces")
    edition = _project_ibc_edition(p)
    out = codecheck.egress_from_model(open_model(p.source_ifc), edition=edition,
                                      sprinklered=sprinklered)
    out["jurisdiction"] = p.jurisdiction
    if edition:
        out["ibc_edition"] = edition
    return out


def _amendments_key(pid: str) -> str:
    return f"{pid}/code/amendments.json"


def _stored_amendments(pid: str | None) -> list[dict]:
    """The project's recorded local amendments (CODE-4), or [] when none are stored."""
    import json

    from .. import storage
    if not pid:
        return []
    key = _amendments_key(pid)
    if not storage.exists(key):
        return []
    try:
        data = json.loads(storage.get(key))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 — a corrupt overlay must never break code checks
        return []


def _project_code_context(p) -> dict:
    """CODE-3/4: the project's resolved code context — jurisdiction adoption overlaid with any
    stored local amendments (a local edition override beats the statewide adoption)."""
    from aec_data import codes  # type: ignore

    ctx = codes.resolve(getattr(p, "jurisdiction", None))
    return codes.apply_amendments(ctx, _stored_amendments(getattr(p, "id", None)))


def _project_ibc_edition(p) -> int | None:
    """CODE-3/4: the project's adopted IBC edition — jurisdiction resolve + local-amendment overlay
    (an IBC amendment applies even when no jurisdiction is set; both unset → baseline default)."""
    try:
        ams = _stored_amendments(getattr(p, "id", None))
        if not getattr(p, "jurisdiction", None) and not ams:
            return None
        ed = next((c.get("edition") for c in _project_code_context(p).get("codes", [])
                   if c.get("family") == "IBC"), None)
        return int(ed) if ed else None
    except Exception:  # noqa: BLE001 — an unseeded/odd jurisdiction falls back to the baseline
        return None


@router.get("/projects/{pid}/code/amendments")
def get_code_amendments(pid: str, db: Session = Depends(get_db),
                        _: str = Depends(require_role("viewer"))):
    """CODE-4: the project's local-amendment overlay + the resolved code context with it applied —
    edition overrides show `source: "amendment"`, recorded section amendments ride along so sheets
    and citations can flag locally-amended sections. Set via PUT; empty when none recorded."""
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    return {"amendments": _stored_amendments(pid), "context": _project_code_context(p)}


@router.put("/projects/{pid}/code/amendments")
def put_code_amendments(pid: str, amendments: list[dict] = Body(...),
                        db: Session = Depends(get_db), user: str = Depends(require_role("editor"))):
    """CODE-4: record the AHJ's local amendments for this project. Each entry: `family` (required —
    IBC/IECC/…), optional `edition` (a published edition year — overrides the statewide adoption for
    every code check), optional `section` + `note` (a recorded section amendment). Validated hard —
    422 lists every problem. An empty list clears the overlay."""
    import json

    from aec_data import codes  # type: ignore

    from .. import storage

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    errors = codes.validate_amendments(amendments)
    if errors:
        raise HTTPException(422, "; ".join(errors))
    key = _amendments_key(pid)
    if amendments:
        storage.put(key, json.dumps(amendments).encode())
    elif storage.exists(key):
        storage.delete(key)
    audit.record(db, action="code.amendments", actor=user, method="PUT",
                 path=f"/projects/{pid}/code/amendments",
                 detail={"count": len(amendments)})
    db.commit()
    return {"amendments": amendments, "context": _project_code_context(p)}


@router.get("/projects/{pid}/codecheck/analysis")
def code_analysis(pid: str, occupancy_group: str = "", construction_type: str = "",
                  sprinklered: bool | None = None, jurisdiction: str = "",
                  db: Session = Depends(get_db),
                  _: str = Depends(require_role("viewer"))):
    """W11 D1: the IBC **code-analysis summary** for the G-series code sheet — occupancy classification,
    construction type, gross area + stories, computed occupant load + egress, and the governing sections
    for allowable area/height and fire ratings. Pre-check assist; verify allowable area with the AHJ.

    `sprinklered` is **tri-state**: omit it and the model answers (any fire-suppression element →
    sprinklered; none → `null`, meaning the IFC does not say — NOT "no"). That premise moves the
    IBC 1007.1.1 exit-separation threshold by 50% and decides the §506/§504 area increase, so the
    old silent `false` default was a wrong answer on every call rather than a missing one."""
    from aec_data.ifc_loader import open_model  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the code analysis needs a model with IfcSpaces")
    return codecheck.code_analysis(open_model(p.source_ifc), occupancy_group, construction_type,
                                   sprinklered, jurisdiction)


@router.get("/projects/{pid}/codecheck/approvability")
def approvability(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """W11 D8: a **plan-reviewer pre-flight checklist** — egress traced, doors at clear width, occupancy
    classified, fire-rated assemblies substantiated — with a readiness score. Pre-check assist; NOT a
    certified review. Needs a source IFC."""
    from aec_data.ifc_loader import open_model  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the approvability check needs a model")
    return codecheck.approvability(open_model(p.source_ifc))


@router.get("/projects/{pid}/permit/readiness")
def permit_readiness(pid: str, occupancy_group: str = "", construction_type: str = "",
                     sprinklered: bool | None = None, jurisdiction: str = "",
                     db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """PERMIT-CHECK: permit-submission readiness — the intake report a permit tech would produce.
    Composes the computed egress check (rejection-grade), the approvability pre-flight, the code-analysis
    summary (jurisdiction edition), and the drawing register's required sheet series into one checklist +
    ranked deficiency list with a READY / NOT-READY verdict. Pre-check assist; the AHJ rules."""
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import permit_check
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — permit readiness needs a model")
    return permit_check.readiness(db, pid, open_model(p.source_ifc),
                                  occupancy_group=occupancy_group,
                                  construction_type=construction_type,
                                  sprinklered=sprinklered, jurisdiction=jurisdiction)


@router.get("/projects/{pid}/rfi/readiness")
def rfi_readiness(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """RFI-0: the **decision-readiness audit** — the proactive inverse of the RFI. Scans the model for the
    information gaps a builder would have to ask about (failed code checks, missing details/keynotes,
    model-data gaps, open clashes), ranked, as one resolve-before-issue list. Composes the approvability
    pre-flight + detail-rule validator + model-hygiene + clash coordination. Needs a source IFC."""
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import rfi_prevention
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the readiness audit needs a model")
    return rfi_prevention.decision_readiness(db, pid, open_model(p.source_ifc))


@router.post("/projects/{pid}/ai/audit")
def ai_audit(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """NL-QA "audit + suggest fixes": the ranked decision-readiness gaps with an **executable fix
    step** attached to every gap a deterministic recipe can close — the returned `fix_steps` drop
    straight into `POST /projects/{pid}/edit/batch` (one version, one undo). Read-only: nothing is
    applied here. Needs a source IFC."""
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import rfi_qa
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the audit needs a model")
    return rfi_qa.audit(db, pid, open_model(p.source_ifc))


@router.post("/projects/{pid}/rfi/qa")
def rfi_qa_ask(pid: str, body: dict, db: Session = Depends(get_db),
               _: str = Depends(require_role("viewer"))):
    """RFI-0 NL-QA: ask a plain-language question and get a **cited** answer from the model's own data —
    'what governs <element>?', 'what's blocking approval?', 'what is spec section 05 12 00?'. Routes to
    the doc-graph / decision-readiness; every claim carries a citation (GUID · spec section · document
    sheet). Body: {question}. Needs a source IFC."""
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import rfi_qa
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — NL-QA needs a model")
    question = (body or {}).get("question", "")
    if not str(question).strip():
        raise HTTPException(400, "a 'question' is required")
    return rfi_qa.ask(db, pid, open_model(p.source_ifc), str(question))


@router.post("/projects/{pid}/doctext")
async def doctext_ingest(pid: str, request: Request, db: Session = Depends(get_db),
                         actor: str = Depends(require_role("editor"))):
    """W9-4: **ingest a spec/code document's text** for cited NL answers. Send JSON
    `{name, text}`, or a raw PDF body with `?name=` (extracted via pypdf). Chunks split at
    spec-section headers / numbered headings with page tracking; re-ingesting a name replaces it."""
    from .. import doc_text

    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    name = request.query_params.get("name", "")
    # R31-CITE-HIGHLIGHT: `?source=` names a document already in the system, so a citation opens the
    # record everyone else sees instead of a second copy. Optional — without it a posted PDF is
    # stored beside its chunks, and a text-only ingest honestly has no document at all.
    source = request.query_params.get("source") or None
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "application/pdf" in ctype:
            entry = doc_text.ingest(pid, name or "document.pdf", pdf_bytes=await request.body(),
                                    source=source)
        else:
            body = await request.json()
            entry = doc_text.ingest(pid, str(body.get("name") or name or ""),
                                    text=str(body.get("text") or ""),
                                    source=str(body.get("source") or "") or source)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001 — an unreadable PDF is a clean 400, not a 500
        raise HTTPException(400, f"could not read the document: {e}") from e
    audit.record(db, action="doctext.ingest", actor=actor, method="POST",
                 path=f"/projects/{pid}/doctext", detail=entry)
    db.commit()
    return entry


@router.get("/projects/{pid}/doctext")
def doctext_catalog(pid: str, db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """The project's ingested documents (chunk + section counts)."""
    from .. import doc_text

    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    return doc_text.catalog(pid)


@router.get("/projects/{pid}/doctext/{doc_id}/source")
def doctext_source(pid: str, doc_id: str, db: Session = Depends(get_db),
                   _: str = Depends(require_role("viewer"))):
    """R31-CITE-HIGHLIGHT — fetch the document a citation cites, so the citation can be a link.

    Serves only the copy this module stored (`source_kind == "doctext-pdf"`). A `file` source is a
    key into the document manager and is served by ITS route with ITS permissions — resolving one
    here would be a second door onto the same object with a gate this router maintains separately,
    which is the shape that has produced authz drift twice in this repo. A text-only ingest has no
    document and gets a 404 that says so rather than an empty PDF.
    """
    from .. import doc_text

    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    entry = next((e for e in doc_text.catalog(pid)["documents"]
                  if e.get("doc_id") == doc_id), None)
    if not entry:
        raise HTTPException(404, "no such ingested document")
    kind, key = entry.get("source_kind"), entry.get("source")
    if kind is None:
        raise HTTPException(404, "this document was ingested as text — there is no source file")
    if kind != "doctext-pdf":
        raise HTTPException(409, {"error": "source_elsewhere", "source_kind": kind, "source": key,
                                  "message": "the source is a stored file — fetch it from the "
                                             "document route that owns it"})
    if not key or not storage.exists(key):
        raise HTTPException(404, "the stored source is missing")
    return Response(content=storage.get(key), media_type="application/pdf",
                    headers={"Content-Disposition":
                             f'inline; filename="{doc_id}.pdf"'})


@router.get("/projects/{pid}/doctext/search")
def doctext_search(pid: str, q: str, k: int = 5, db: Session = Depends(get_db),
                   _: str = Depends(require_role("viewer"))):
    """Top-k cited chunks across the ingested documents (token overlap; section numbers boosted)."""
    from .. import doc_text

    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    return {"query": q, "hits": doc_text.search(pid, q, k=max(1, min(20, k)))}


@router.post("/projects/{pid}/doctext/ask")
def doctext_ask(pid: str, body: dict = Body(...), db: Session = Depends(get_db),
                _: str = Depends(require_role("viewer"))):
    """W9-4: a **cited, extractive answer** from the ingested documents' own text — the answer IS the
    source's words (document · section · page named), never a paraphrase; no match says so honestly."""
    from .. import doc_text

    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    q = str((body or {}).get("question") or "").strip()
    if not q:
        raise HTTPException(400, "a 'question' is required")
    return doc_text.answer(pid, q)


@router.get("/codes/ebc/pathways")
def ebc_pathways(_: str = Depends(current_user)):
    """CODE-EBC: the IEBC existing-building reference catalog — the three compliance methods and the
    Work-Area classifications (Repair · Alteration 1/2/3 · Change of Occupancy · Addition) with citations.
    Facts of law; verify the edition + classification with the AHJ."""
    from aec_data import ebc  # type: ignore

    return ebc.pathways()


@router.get("/projects/{pid}/codecheck/ebc")
def codecheck_ebc(
    pid: str,
    jurisdiction: str = "",
    infer: bool = False,
    adds_area: bool | None = None,
    changes_occupancy: bool | None = None,
    reconfigures_space: bool | None = None,
    alters_openings: bool | None = None,
    alters_systems: bool | None = None,
    adds_equipment: bool | None = None,
    replaces_same_purpose: bool | None = None,
    repair_only: bool | None = None,
    work_area_pct: float | None = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_role("viewer")),
):
    """CODE-EBC: classify an existing-building scope under the IEBC Work Area Compliance Method →
    Repair · Alteration Level 1/2/3 · Change of Occupancy · Addition, with the driving citations and the
    jurisdiction's adopted IEBC edition. Pass explicit scope flags; with `infer=true` the scope is
    first-guessed from the model's phasing (existing vs new/demolish) and any flags you pass override the
    guess. Preliminary classification — the AHJ makes the determination."""
    from aec_data import ebc  # type: ignore

    scope = {k: v for k, v in {
        "adds_area": adds_area, "changes_occupancy": changes_occupancy,
        "reconfigures_space": reconfigures_space, "alters_openings": alters_openings,
        "alters_systems": alters_systems, "adds_equipment": adds_equipment,
        "replaces_same_purpose": replaces_same_purpose, "repair_only": repair_only,
        "work_area_pct": work_area_pct,
    }.items() if v is not None}

    if infer:
        from aec_data.ifc_loader import open_model  # type: ignore

        p = db.get(Project, pid)
        if not p:
            raise HTTPException(404, "project not found")
        if not p.source_ifc:
            raise HTTPException(409, "no source IFC — phasing inference needs a model (or pass infer=false)")
        return ebc.from_model(open_model(p.source_ifc), jurisdiction=(jurisdiction or None), **scope)

    return ebc.classify(jurisdiction=(jurisdiction or None), **scope)


@router.post("/projects/{pid}/codecheck/egress/bcf")
def egress_to_bcf(pid: str, db: Session = Depends(get_db), actor: str = Depends(require_role("editor"))):
    """W9-2b: promote the computed egress/code findings to **BCF topics** — so a below-min door or an
    egress shortfall becomes a trackable issue that round-trips with clashes/RFIs (keyed by GlobalId).
    Idempotent-ish: re-running adds fresh topics, so run once per review."""
    from aec_data.ifc_loader import open_model  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC")
    model = open_model(p.source_ifc)
    r = codecheck.egress_from_model(model)

    # a GUID -> world XYZ (metres) lookup so topics get a 3D anchor and appear in the Issues panel
    import ifcopenshell.util.placement as up  # type: ignore
    import ifcopenshell.util.unit as uu  # type: ignore
    scale = uu.calculate_unit_scale(model)

    def _anchor(guid: str) -> dict | None:
        try:
            el = model.by_guid(guid)
            m = up.get_local_placement(el.ObjectPlacement)
            return {"x": float(m[0][3]) * scale, "y": float(m[2][3]) * scale, "z": float(-m[1][3]) * scale}
        except Exception:  # noqa: BLE001
            return None

    center = None
    for s in r["spaces"]:
        if s.get("load"):
            center = _anchor(s["guid"])
            if center:
                break

    # idempotent refresh: clear prior code-check topics so re-running doesn't pile up duplicates
    db.query(Topic).filter(Topic.project_id == pid, Topic.type == "codecheck").delete()

    created: list[Topic] = []
    for guid in r["doors"]["fail_guids"]:
        created.append(Topic(
            project_id=pid, type="codecheck", status="open", priority="high",
            title="Egress door below 32 in clear width (IBC 1010.1.1)",
            description="Door clear width is below the 32 in (0.81 m) minimum required for egress.",
            element_guids=[guid], anchor=_anchor(guid) or center, labels=["code", "egress"], author=actor))
    if r["egress"]["adequate"] is False:
        created.append(Topic(
            project_id=pid, type="codecheck", status="open", priority="high",
            title=f"Egress width short — {r['egress']['provided_width_in']} in provided "
                  f"< {r['egress']['required_width_in']} in required (IBC 1005.3)",
            description=f"Building occupant load {r['building']['occupant_load']} requires "
                        f"{r['egress']['required_width_in']} in of egress width; the model provides "
                        f"{r['egress']['provided_width_in']} in of egress-capable doors.",
            anchor=center, labels=["code", "egress"], author=actor))
    for s in r["spaces"]:
        if s.get("needs_2_exits"):
            created.append(Topic(
                project_id=pid, type="codecheck", status="open",
                title=f"Two exits required — {s.get('name') or 'space'} load {s['load']} > 49 (IBC 1006.2)",
                description=f"Occupant load {s['load']} exceeds 49; two exits/exit accesses are required.",
                element_guids=[s["guid"]], anchor=_anchor(s["guid"]) or center,
                labels=["code", "egress"], author=actor))
    for t in created:
        db.add(t)
    audit.record(db, action="codecheck.create_topics", actor=actor, method="POST",
                 path=f"/projects/{pid}/codecheck/egress/bcf", detail={"created": len(created)})
    db.commit()
    return {"created": len(created), "topics": [t.id for t in created]}


@router.post("/projects/{pid}/codecheck/approvability/bcf")
def approvability_to_bcf(pid: str, db: Session = Depends(get_db),
                         actor: str = Depends(require_role("editor"))):
    """D8: promote every **failed approvability check** (egress, occupancy classification, fire-rated
    substantiation, the COMcheck WWR/U-value layer, accessible entrance) to a **BCF topic** — the
    plan-review punchlist becomes trackable, GUID-anchored issues that round-trip with clashes/RFIs.
    Idempotent: re-running clears prior approvability topics first. `info` checks ride along at
    normal priority (they need a documented answer, not a fix)."""
    from aec_data.ifc_loader import open_model  # type: ignore

    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the approvability pre-flight needs a model")
    model = open_model(p.source_ifc)
    a = codecheck.approvability(model)

    import ifcopenshell.util.placement as up  # type: ignore
    import ifcopenshell.util.unit as uu  # type: ignore
    scale = uu.calculate_unit_scale(model)

    def _anchor(guid: str) -> dict | None:
        try:
            el = model.by_guid(guid)
            m = up.get_local_placement(el.ObjectPlacement)
            return {"x": float(m[0][3]) * scale, "y": float(m[2][3]) * scale, "z": float(-m[1][3]) * scale}
        except Exception:  # noqa: BLE001
            return None

    db.query(Topic).filter(Topic.project_id == pid, Topic.type == "approvability").delete()
    created: list[Topic] = []
    for c in a["checks"]:
        if c["status"] not in ("fail", "info"):
            continue
        guids = [g for g in (c.get("guids") or []) if g]
        created.append(Topic(
            project_id=pid, type="approvability", status="open",
            priority="high" if c["status"] == "fail" else "normal",
            title=f"{c['check']} — {'FAILS' if c['status'] == 'fail' else 'verify'} ({c['citation']})"[:200],
            description=c.get("detail", ""),
            element_guids=guids or None,
            anchor=(_anchor(guids[0]) if guids else None),
            labels=["code", "approvability"], author=actor))
    for t in created:
        db.add(t)
    audit.record(db, action="approvability.create_topics", actor=actor, method="POST",
                 path=f"/projects/{pid}/codecheck/approvability/bcf", detail={"created": len(created)})
    db.commit()
    return {"created": len(created), "topics": [t.id for t in created],
            "summary": a["summary"]}


@router.post("/projects/{pid}/rfi/readiness/bcf")
def readiness_to_bcf(pid: str, db: Session = Depends(get_db), actor: str = Depends(require_role("editor"))):
    """RFI-0: promote the **decision-readiness gaps** to BCF topics — every information gap a builder would
    otherwise have to raise an RFI about (failed code checks, missing details, model-data holes, open
    clashes) becomes a trackable, GUID-anchored issue that round-trips with clashes/RFIs. One topic per gap,
    priority from the gap's severity. Idempotent: re-running clears prior readiness topics first."""
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import rfi_prevention
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    if not p.source_ifc:
        raise HTTPException(409, "no source IFC — the readiness audit needs a model")
    model = open_model(p.source_ifc)
    audit_r = rfi_prevention.decision_readiness(db, pid, model)

    import ifcopenshell.util.placement as up  # type: ignore
    import ifcopenshell.util.unit as uu  # type: ignore
    scale = uu.calculate_unit_scale(model)

    def _anchor(guid: str) -> dict | None:
        try:
            el = model.by_guid(guid)
            m = up.get_local_placement(el.ObjectPlacement)
            return {"x": float(m[0][3]) * scale, "y": float(m[2][3]) * scale, "z": float(-m[1][3]) * scale}
        except Exception:  # noqa: BLE001
            return None

    # idempotent refresh: clear prior readiness topics so re-running doesn't pile up duplicates
    db.query(Topic).filter(Topic.project_id == pid, Topic.type == "readiness").delete()

    created: list[Topic] = []
    for g in audit_r["gaps"]:
        guids = [x for x in (g.get("guids") or []) if x]
        detail = g.get("detail", "") or ""
        fix = g.get("fix", "") or ""
        cite = g.get("citation")
        desc = detail + (f"  Fix: {fix}." if fix else "") + (f"  ({cite})" if cite else "")
        labels = ["readiness", g["category"]]
        created.append(Topic(
            project_id=pid, type="readiness", status="open",
            priority="high" if g["severity"] == "high" else "normal",
            title=g["title"][:200],
            description=desc.strip(),
            element_guids=guids or None,
            anchor=(_anchor(guids[0]) if guids else None),
            labels=labels, author=actor))
    for t in created:
        db.add(t)
    audit.record(db, action="readiness.create_topics", actor=actor, method="POST",
                 path=f"/projects/{pid}/rfi/readiness/bcf",
                 detail={"created": len(created), "ready": audit_r.get("ready")})
    db.commit()
    return {"created": len(created), "topics": [t.id for t in created],
            "ready": audit_r.get("ready"), "high_severity": audit_r.get("high_severity")}


@router.get("/projects/{pid}/golden-thread")
def golden_thread_summary(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """GOLDEN-THREAD — the compliance **evidence ledger** rollup: how complete the requirement→evidence
    →sign-off thread is (signed-off %), the outcome/category spread, and the **broken-thread list** —
    requirements still missing evidence or a sign-off (a failed/pending item with no evidence ranks
    highest). Rolls up the `compliance_evidence` records; extends the point-in-time preflight/code
    checks into an auditable, sign-off-tracked record."""
    from .. import golden_thread
    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    return golden_thread.summary(db, pid)


@router.post("/projects/{pid}/golden-thread/seed")
def golden_thread_seed(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("editor"))):
    """GOLDEN-THREAD seed — populate the evidence ledger from the latest **model-CI** report: each check
    becomes a tracked ``compliance_evidence`` requirement (outcome mapped from its status), so the thread
    starts from the checks already run instead of a blank slate. Idempotent — requirements already in the
    ledger are skipped, so re-seeding after a fresh CI run only adds what's new. Each seeded row still
    needs evidence + a sign-off to close."""
    from .. import golden_thread
    if not db.get(Project, pid):
        raise HTTPException(404, "project not found")
    reqs = golden_thread._ci_requirements(db, pid)
    return golden_thread.seed(db, pid, reqs, actor="system")

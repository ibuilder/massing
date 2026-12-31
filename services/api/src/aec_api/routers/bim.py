"""Project, Topic (RFI/punch/clash/info), Comment, Viewpoint, Attachment, Pin, and BCF
endpoints (guide §7). Modeled on BCF-API so issues round-trip with other BIM tools."""
from __future__ import annotations

import os
import re

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import audit, bcf_io, rbac, signing, source_paths, storage, topic_lifecycle
from ..db import get_db
from ..models import Attachment, Comment, DrawingMarkup, Project, ProjectMember, Topic, Viewpoint
from ..rbac import current_user, require_identified, require_role
from ..schemas import (
    MAX_TOPIC_ATTACHMENTS,
    AttachmentOut,
    CommentIn,
    CommentOut,
    ProjectIn,
    ProjectOut,
    ProjectPatch,
    TopicAttachmentsOut,
    TopicIn,
    TopicOut,
    TopicPatch,
    ViewpointIn,
    ViewpointOut,
)
from ..serving import range_response

router = APIRouter()

# IFC defines a few hundred entity classes; this bounds a client-supplied filter list.
MAX_LOD_CLASSES = 500


# --- projects ----------------------------------------------------------------
@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, db: Session = Depends(get_db),
                   actor: str = Depends(current_user)):
    # A project that does not exist yet cannot own a file, so there is no path a caller could name here.
    if body.source_ifc:
        raise HTTPException(400, "source_ifc cannot be set on create: upload the model to "
                                 "POST /projects/{pid}/source-ifc")
    p = Project(name=body.name, origin=body.origin)
    db.add(p)
    db.flush()
    rbac.grant(db, p.id, actor, "admin", party_role="GC")  # creator: admin + GC party
    audit.record(db, action="project.create", actor=actor, method="POST",
                 path="/projects", detail={"name": body.name})
    db.commit()
    return p


# --- members (RBAC) ----------------------------------------------------------
class MemberIn(BaseModel):
    user: str
    role: str
    party_role: str | None = None
    company: str | None = None


@router.get("/projects/{pid}/me")
def my_membership(pid: str, db: Session = Depends(get_db), user: str = Depends(current_user)):
    """The caller's own effective role on this project — drives UI capability gating. No role
    required (a non-member gets role=null). `rbac` tells the client whether gating is enforced;
    when it's off the client should treat the user as fully capable (matching the open API)."""
    return {"user": user, "role": rbac.role_for(db, pid, user),
            "party_role": rbac.party_role_for(db, pid, user), "rbac": rbac.RBAC_ON}


@router.post("/projects/{pid}/presence")
def heartbeat(pid: str, viewpoint: dict | None = Body(default=None, embed=True),
              user: str = Depends(require_role("reviewer"))):
    """Heartbeat presence (optionally sharing the current camera viewpoint) and get the live
    roster of other users viewing this project."""
    from .. import presence
    presence.touch(pid, user, viewpoint)
    return {"user": user, "active": presence.active(pid, exclude=user)}


@router.get("/projects/{pid}/presence")
def presence_roster(pid: str, user: str = Depends(require_role("viewer"))):
    """Other users currently viewing this project (heartbeat within the TTL)."""
    from .. import presence
    return {"active": presence.active(pid, exclude=user)}


@router.get("/projects/{pid}/collab")
def collab_snapshot(pid: str, user: str = Depends(require_role("viewer")),
                    db: Session = Depends(get_db)):
    """COLLAB-1: the live co-editing picture — the current model signature (bumps on every publish) plus
    the roster of other users present. A second client polls/streams this to know when to reload the
    model and who else is in the session."""
    from .. import collab
    snap = collab.snapshot(db, pid, user)
    if snap is None:
        raise HTTPException(404, "project not found")
    return snap


@router.get("/projects/{pid}/model/stream")
async def model_stream(pid: str, request: Request, user: str = Depends(require_role("viewer"))):
    """COLLAB-1: server-sent events that re-emit the collab snapshot whenever the model version OR the
    presence roster changes — so an open viewer live-reloads the geometry after another user publishes an
    edit, and shows who's in the session. Polls a change signature server-side; fresh DB session per poll
    (the generator outlives the request)."""
    import asyncio
    import json as _json

    from fastapi.responses import StreamingResponse
    from starlette.concurrency import run_in_threadpool

    from .. import collab
    from ..db import SessionLocal

    # The DB poll runs in a THREAD, not on the event loop — see `modules.notifications_stream`.
    def _poll():
        with SessionLocal() as db:
            return collab.snapshot(db, pid, user)

    async def gen():
        last = None
        while not await request.is_disconnected():
            snap = await run_in_threadpool(_poll)
            if snap is None:
                break
            sig = collab.stream_signature(snap)
            if sig != last:
                last = sig
                yield f"data: {_json.dumps(snap)}\n\n"
            await asyncio.sleep(4)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- drawing markup (2D sheet pins/redlines + takeoff markups; promotable to RFIs) ------
class MarkupIn(BaseModel):
    sheet_id: str
    x: float
    y: float
    note: str | None = None
    kind: str = "pin"
    data: dict | None = None


class MarkupItemIn(BaseModel):
    """One markup within a bulk save — the sheet_id comes from the parent, not each item."""
    x: float
    y: float
    note: str | None = None
    kind: str = "pin"
    data: dict | None = None


class MarkupBulkIn(BaseModel):
    """Persist a whole sheet's markup scene from the 2D editor. `replace` clears the caller's own prior
    markups for that sheet first (kept: any already promoted to an RFI)."""
    sheet_id: str
    replace: bool = True
    markups: list[MarkupItemIn]


def _markup_out(m: DrawingMarkup) -> dict:
    return {"id": m.id, "sheet_id": m.sheet_id, "x": m.x, "y": m.y, "note": m.note,
            "author": m.author, "topic_id": m.topic_id, "kind": m.kind or "pin",
            "data": m.data, "created_at": m.created_at}


def _sheet_rev(db: Session, pid: str, sheet_id: str) -> str | None:
    """MARKUP-2a (slip-sheet): the drawing register's CURRENT revision for the sheet backing a markup
    sheet_id (base = the part before any '#pdf' suffix). None when the register doesn't carry the
    sheet — generated/SVG-only sheets are fine unversioned. Best-effort: a register hiccup must never
    block saving a markup."""
    base = sheet_id.split("#", 1)[0].strip()
    if not base:
        return None
    try:
        from .. import modules as me
        from ..drawingset import _rev_key
        best: str | None = None
        for r in me.list_records(db, "drawing", pid, limit=2000):
            d = r.get("data") or {}
            num = str(d.get("sheet_number") or d.get("number") or r.get("ref") or "").strip()
            if num == base and d.get("revision") not in (None, ""):
                rev = str(d["revision"])
                if best is None or _rev_key(rev) > _rev_key(best):
                    best = rev
        return best
    except Exception:                                # noqa: BLE001 — stamping is best-effort
        return None


@router.get("/projects/{pid}/drawings/markup")
def list_markup(pid: str, sheet: str | None = None, db: Session = Depends(get_db),
                _: str = Depends(require_role("viewer"))):
    """Markup pins for a project, optionally filtered to one sheet."""
    q = db.query(DrawingMarkup).filter(DrawingMarkup.project_id == pid)
    if sheet:
        q = q.filter(DrawingMarkup.sheet_id == sheet)
    return [_markup_out(m) for m in q.order_by(DrawingMarkup.created_at).all()]


@router.post("/projects/{pid}/drawings/markup", status_code=201)
def add_markup(pid: str, body: MarkupIn, db: Session = Depends(get_db),
               actor: str = Depends(require_role("reviewer"))):
    # MARKUP-2a: stamp the sheet's current register revision so slip-sheet can tell which rev the
    # markup was made against (carried-forward detection on revise).
    data = dict(body.data or {})
    rev = _sheet_rev(db, pid, body.sheet_id)
    if rev is not None and "rev" not in data:
        data["rev"] = rev
    m = DrawingMarkup(project_id=pid, sheet_id=body.sheet_id, x=body.x, y=body.y,
                      note=body.note, author=actor, kind=body.kind or "pin", data=data or None)
    db.add(m)
    db.commit()
    return _markup_out(m)


@router.post("/projects/{pid}/drawings/markup/bulk", status_code=201)
def save_markup_bulk(pid: str, body: MarkupBulkIn, db: Session = Depends(get_db),
                     actor: str = Depends(require_role("reviewer"))):
    """Save the 2D editor's whole markup scene for a sheet. With `replace`, the caller's own prior
    markups for that sheet are cleared first — but markups promoted to an RFI (topic_id set) are kept,
    so a located issue is never silently dropped."""
    if body.replace:
        (db.query(DrawingMarkup)
           .filter(DrawingMarkup.project_id == pid, DrawingMarkup.sheet_id == body.sheet_id,
                   DrawingMarkup.author == actor, DrawingMarkup.topic_id.is_(None))
           .delete(synchronize_session=False))
    rev = _sheet_rev(db, pid, body.sheet_id)         # MARKUP-2a: one register lookup for the batch
    def _stamp(d: dict | None) -> dict | None:
        if rev is None:
            return d
        out = dict(d or {})
        out.setdefault("rev", rev)
        return out
    rows = [DrawingMarkup(project_id=pid, sheet_id=body.sheet_id, x=mk.x, y=mk.y, note=mk.note,
                          author=actor, kind=mk.kind or "pin", data=_stamp(mk.data)) for mk in body.markups]
    db.add_all(rows)
    db.commit()
    return {"saved": len(rows), "sheet_id": body.sheet_id}


@router.get("/projects/{pid}/drawings/markup/stream")
async def markup_stream(pid: str, request: Request, _: str = Depends(require_role("viewer"))):
    """MARKUP-2d (live co-markup): server-sent events for the shared sheet — polls a cheap signature
    (markup row count + latest created_at for the project) every few seconds and pushes it on change,
    so every open sheet live-refreshes the moment anyone saves a markup. Fresh DB session per poll
    (the generator outlives the request scope — mirrors the pull-plan/notifications streams)."""
    import asyncio
    import json as _json

    from fastapi.responses import StreamingResponse
    from sqlalchemy import func as _f
    from starlette.concurrency import run_in_threadpool

    from ..db import SessionLocal

    # The DB poll runs in a THREAD, not on the event loop. See `modules.notifications_stream` for the
    # full reasoning: an `async` generator executes its synchronous statements on the loop, so a
    # per-tick query blocks every other request for its duration — which presents as a wedged server
    # rather than as a slow endpoint.
    def _poll():
        with SessionLocal() as db:
            return db.query(_f.count(DrawingMarkup.id), _f.max(DrawingMarkup.created_at)) \
                     .filter(DrawingMarkup.project_id == pid).one()

    async def gen():
        last = None
        while not await request.is_disconnected():
            n, latest = await run_in_threadpool(_poll)
            key = (int(n or 0), latest.isoformat() if latest else None)
            if key != last:
                last = key
                yield f"data: {_json.dumps({'count': key[0], 'latest': key[1]})}\n\n"
            await asyncio.sleep(4)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/projects/{pid}/drawings/markup/{mid}")
def delete_markup(pid: str, mid: str, db: Session = Depends(get_db),
                  _: str = Depends(require_role("reviewer"))):
    m = db.get(DrawingMarkup, mid)
    if not m or m.project_id != pid:
        raise HTTPException(404, "no such markup")
    db.delete(m)
    db.commit()
    return {"ok": True}


@router.post("/projects/{pid}/drawings/markup/{mid}/promote", status_code=201)
def promote_markup(pid: str, mid: str, db: Session = Depends(get_db),
                   actor: str = Depends(require_role("reviewer"))):
    """Promote a markup pin to an RFI Topic (Fieldlens/PlanGrid: a located issue on the sheet)."""
    m = db.get(DrawingMarkup, mid)
    if not m or m.project_id != pid:
        raise HTTPException(404, "no such markup")
    if m.topic_id:
        raise HTTPException(409, "markup already linked to an RFI")
    detail = m.note or ""
    if m.data and m.data.get("value"):                       # takeoff markup — include the measurement
        detail = f"{detail}\n{m.kind}: {m.data.get('value')} {m.data.get('unit', '')}".strip()
    guid = None
    if isinstance(m.data, dict):
        raw = m.data.get("guid")
        if isinstance(raw, str) and raw.strip():
            guid = raw.strip()
    if guid:
        detail = f"{detail}\nGlobalId: {guid}".strip()
    t = Topic(project_id=pid, type="rfi", status="open", author=actor,
              title=(m.note or f"Drawing {m.kind or 'RFI'}")[:80],
              description=f"Raised from a {m.kind or 'pin'} markup on sheet '{m.sheet_id}'.\n\n{detail}",
              element_guids=[guid] if guid else None)
    db.add(t)
    db.flush()
    # The `m.topic_id` check above cannot be the last word, and this route is the shape
    # `modules.promote_comment` had before PR #434 -- found by RMW-SWEEP's ORM derivation (PR #552,
    # gap G-12) rather than by anyone looking here. Two requests each hold their own session, each
    # read a null back-link, and a plain `m.topic_id = t.id` lets the later commit overwrite the
    # earlier one: one markup yields TWO RFI Topics, the first orphaned because no markup points at
    # it any more, and both callers get 201. *A double-click on a "promote" button is the ordinary
    # way to produce this, not a load test.*
    #
    # The claim is therefore a conditional UPDATE. Under Postgres read-committed the loser blocks on
    # the winner's row lock, re-evaluates `topic_id IS NULL` against the committed row and matches
    # nothing; under SQLite the writes serialize to the same effect. Rolling back discards the Topic
    # flushed a moment ago, so a losing promote leaves nothing behind.
    if not db.execute(update(DrawingMarkup)
                      .where(DrawingMarkup.id == mid, DrawingMarkup.topic_id.is_(None))
                      .values(topic_id=t.id)).rowcount:
        db.rollback()
        raise HTTPException(409, "markup already linked to an RFI")
    audit.record(db, action="markup.promote", actor=actor, method="POST", topic_id=t.id,
                 path=f"/projects/{pid}/drawings/markup/{mid}/promote", detail={"sheet": m.sheet_id})
    db.commit()
    # The Core UPDATE bypassed the ORM and `SessionLocal` is `expire_on_commit=False`, so `m` still
    # carries the null `topic_id` it was loaded with. Without this the response would report the
    # markup as unpromoted in the very call that promoted it.
    db.refresh(m)
    return {"markup": _markup_out(m), "topic": {"id": t.id, "type": t.type, "title": t.title,
                                                "status": t.status, "element_guids": t.element_guids}}


@router.get("/projects/{pid}/members")
def list_members(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    rows = db.query(ProjectMember).filter(ProjectMember.project_id == pid).all()
    return [{"user": m.user, "role": m.role, "party_role": m.party_role, "company": m.company}
            for m in rows]


@router.post("/projects/{pid}/members", status_code=201)
def add_member(pid: str, body: MemberIn, db: Session = Depends(get_db),
               actor: str = Depends(require_role("admin"))):
    _project(db, pid)
    m = rbac.grant(db, pid, body.user, body.role, party_role=body.party_role)
    if body.company is not None:
        m.company = body.company
    audit.record(db, action="member.grant", actor=actor, method="POST", path=f"/projects/{pid}/members",
                 detail={"user": body.user, "role": body.role, "party_role": body.party_role})
    db.commit()
    return {"user": m.user, "role": m.role, "party_role": m.party_role}


@router.delete("/projects/{pid}/members/{member}")
def remove_member(pid: str, member: str, db: Session = Depends(get_db),
                  actor: str = Depends(require_role("admin"))):
    """Remove a member from the project. Won't remove the last admin (avoids an orphaned project)."""
    m = db.query(ProjectMember).filter(
        ProjectMember.project_id == pid, ProjectMember.user == member).first()
    if not m:
        raise HTTPException(404, "not a member of this project")
    if m.role == "admin":
        others = db.query(ProjectMember).filter(
            ProjectMember.project_id == pid, ProjectMember.role == "admin",
            ProjectMember.user != member).count()
        if others == 0:
            raise HTTPException(400, "cannot remove the last project admin")
    db.delete(m)
    audit.record(db, action="member.remove", actor=actor, method="DELETE",
                 path=f"/projects/{pid}/members/{member}", detail={"user": member})
    db.commit()
    return {"ok": True}


def _model_kind(p: Project) -> str | None:
    """What loadable geometry a project has — drives the picker's type tag.
    'frag' = a published Fragments tile (opens in the 3D viewer); 'ifc' = a source IFC on disk
    (drawings render, can be published to frag); None = no model yet."""
    from pathlib import Path
    if storage.exists(f"{p.id}/model.frag"):
        return "frag"
    if p.source_ifc and Path(p.source_ifc).exists():
        return "ifc"
    return None


def _with_kind(p: Project) -> Project:
    from pathlib import Path
    p.model_kind = _model_kind(p)               # set the (non-column) fields ProjectOut reads
    p.has_source_ifc = bool(p.source_ifc and Path(p.source_ifc).exists())
    return p


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(limit: int = 500, offset: int = 0, db: Session = Depends(get_db),
                  user: str = Depends(current_user)):
    """Projects the caller can see. Membership is filtered in SQL (one query, not one role lookup
    per project) and the result is paginated — the previous shape loaded every project then ran a
    per-project role query, an N+1 that also briefly materialized other tenants' names."""
    limit = max(1, min(int(limit or 500), 1000))
    q = db.query(Project)
    # when RBAC is on, only surface projects the caller is a member of (don't leak others' names);
    # the api-key actor is role_for's one global pass and still sees everything.
    if rbac.RBAC_ON and user != "api-key":
        from ..models import ProjectMember
        q = q.join(ProjectMember, ProjectMember.project_id == Project.id) \
             .filter(ProjectMember.user == user)
    projects = q.order_by(Project.name).offset(max(0, int(offset or 0))).limit(limit).all()
    return [_with_kind(p) for p in projects]


@router.get("/projects/{pid}", response_model=ProjectOut)
def get_project(pid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    return _with_kind(_project(db, pid))


@router.delete("/projects/{pid}")
def delete_project(pid: str, db: Session = Depends(get_db),
                   actor: str = Depends(require_role("admin"))):
    """Delete a project and everything it owns (rows + geometry + attachment blobs)."""
    from .. import bundle as bundle_io
    p = _project(db, pid)
    audit.record(db, action="project.delete", actor=actor, method="DELETE",
                 path=f"/projects/{pid}", detail={"id": pid, "name": p.name})
    return bundle_io.delete_project(db, pid)


@router.get("/projects/{pid}/versions")
def list_versions(pid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """Model version history — one snapshot per publish (version, element count, +N/-N note)."""
    from .. import versions
    return versions.history(db, pid)


@router.post("/projects/{pid}/versions/{version}/review")
def review_version(pid: str, version: int, body: dict = Body(default={}),
                   db: Session = Depends(get_db), actor: str = Depends(require_role("editor"))):
    """MODEL-PUBLISH (R18) — the review gate over the model's publish history: `submit` a draft
    snapshot for review, `approve` or `reject` it (reject returns it to draft), with who/when and an
    optional note. The model file pointer is never touched — this is the QA record teams gate issuance
    on ("issue drawings only from approved versions"). Illegal transition → 409; unknown version → 404.
    Body: `{action: submit|approve|reject, note?}`.

    **`approve` is refused for the `api-key` identity.** Not a permission tidy-up — `approved` is a
    TERMINAL state (`_REVIEW_ACTIONS` has no transition out of it), so `reviewed_by` is a permanent
    answer to "who approved the model this drawing set was issued from", and "api-key" is not a who.
    The api-key is a machine credential with no person behind it, which is the same argument
    `/auth/step-up` makes and the reason it refuses that identity outright.

    Deliberately NOT a full step-up. A seal is a per-document legal attestation carrying personal
    liability, so it is worth a password per document; this is an internal QA record, and demanding a
    re-authentication on every model approval would be a contract change for every human caller in
    exchange for a much smaller claim. What the step-up thinking actually yields here is narrower:
    the *record* must name a person, so only the identity that cannot be one is refused.

    `submit` and `reject` stay open to the api-key — neither is terminal, both are reversible by the
    next action, and blocking automation from moving a draft into review buys nothing.
    """
    from .. import rbac as _rbac
    from .. import versions
    # Mirrors the seal route's carve-out exactly: a single-operator desktop build has one human and
    # no identity provider, so the api-key IS the person there. Gating it would break local mode for
    # a distinction that does not exist in it.
    if (str(body.get("action") or "").strip().lower() == "approve"
            and _rbac.RBAC_ON and not _rbac.LOCAL_MODE and actor == "api-key"):
        raise HTTPException(403, "approving a model version requires a personal account; the API key "
                                 "has no person behind it and approval is a permanent record of who "
                                 "approved. Submit and reject remain available.")
    try:
        out = versions.review(db, pid, version, body.get("action"), actor, body.get("note"))
    except KeyError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    audit.record(db, action=f"model_version.{body.get('action')}", actor=actor, method="POST",
                 path=f"/projects/{pid}/versions/{version}/review",
                 detail={"version": version, "status": out["review_status"]})
    db.commit()
    return out


@router.get("/projects/{pid}/versions/diff")
def diff_versions(pid: str, a: int, b: int, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """Changed elements between two model versions — added / removed GUIDs + unchanged count."""
    from .. import versions
    return versions.diff(db, pid, a, b)


@router.get("/projects/{pid}/versions/cost-delta")
def version_cost_delta(pid: str, a: int, b: int, db: Session = Depends(get_db),
                       _sec: str = Depends(require_role("viewer"))):
    """REVISION-DELTA: the conceptual **cost impact** of the revision a→b. ADDED elements (present in the
    current model) are priced from the live takeoff; REMOVED elements are counted by IFC class (prior
    quantities aren't stored, so not priced); quantity-modified elements are flagged for re-estimate.
    A change-management aid, not a change order. 409 if the project has no source IFC."""
    from aec_data import qto  # type: ignore
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import revision_delta, versions
    from ..deps import source_ifc_path as _src
    from ..models import ModelVersion

    diff_res = versions.diff(db, pid, a, b)
    rows = qto.takeoff(open_model(_src(db, pid)), force_geometry=True)   # 409 if no source IFC
    va = (db.query(ModelVersion)
          .filter(ModelVersion.project_id == pid, ModelVersion.version == a).first())
    prev_fp = (va.fingerprints or {}) if va else {}
    return revision_delta.delta(diff_res, rows, prev_fp)


@router.get("/projects/{pid}/coordination/stale")
def coordination_stale(pid: str, a: int, b: int, db: Session = Depends(get_db),
                       _sec: str = Depends(require_role("viewer"))):
    """SMART-VIEWS (clash freshness): open clash/coordination issues whose referenced elements changed
    between versions a→b — the ones likely resolved (or worsened) and worth a re-check."""
    from .. import coordination_fresh
    _project(db, pid)
    return coordination_fresh.stale_clashes(db, pid, a, b)


@router.post("/projects/{pid}/coordination/stale/recheck")
def coordination_stale_recheck(pid: str, a: int = Body(..., embed=True), b: int = Body(..., embed=True),
                               db: Session = Depends(get_db), actor: str = Depends(require_role("reviewer"))):
    """Flag each stale clash topic with a `model-changed` label + a re-verify comment (idempotent;
    never auto-closes — the coordinator decides)."""
    from .. import coordination_fresh
    _project(db, pid)
    return coordination_fresh.recheck(db, pid, a, b, actor)


@router.get("/asset-rights/status")
def asset_rights_status(_user: str = Depends(current_user)) -> dict:
    """Whether sealing a `.mass` with a release manifest is available on this deployment.

    The client needs this to decide whether to *offer* the option at all — an inert checkbox that
    silently does nothing is worse than no checkbox. `signing` distinguishes the two honest states:
    with a key the release is signed and a third party can verify it; without one it is hashed and
    tamper-evident but carries no attribution, and the UI must not imply otherwise.

    Deliberately **not** `require_role`: that dependency resolves its `pid` from the path *or the
    query string*, so on a route with no `{pid}` a caller supplies their own — the hazard recorded
    on `authorize_pid`. Nothing here is project-scoped, so an authenticated user is the right gate.

    **Returns the PUBLIC key, and never the private one.** This docstring used to say "never the key
    itself", which read as a rule against publishing any key and left a signed release unverifiable:
    `public_key_b64`'s own docstring says the public half is *"safe to publish; this is what
    verifiers need"*. Withholding it did not protect anything — the same key is embedded in every
    signed manifest we emit — it just meant a third party had to trust the document's own copy of it,
    which is the one an attacker who rewrote the manifest would have replaced. Empty when signing is
    unavailable, so a caller can tell "no key here" from "key withheld"."""
    from .. import asset_rights as ar
    return {"enabled": ar.enabled(), "signing": ar.signing_available(),
            "issuer": os.environ.get(ar.ISSUER_ENV) or "",
            "public_key": ar.public_key_b64() if ar.signing_available() else ""}


@router.post("/asset-rights/verify")
def asset_rights_verify(manifest: dict = Body(..., embed=True),
                        public_key: str | None = Body(default=None, embed=True),
                        _user: str = Depends(require_identified)) -> dict:
    """Check a release manifest — the `asset_rights.json` from inside a `.mass` container.

    **The half the feature exists for.** Sealing a release was reachable and checking one was not,
    which gives a file nobody can verify; a manifest's whole purpose is that *someone else* can
    confirm a release is authentic and unaltered. Findings are reported separately rather than as one
    boolean, because "the content was altered" and "it carries no signature" call for different
    responses — see `verify_release`.

    **`public_key` is the caller's to supply, and is NOT defaulted to this deployment's.** That was
    the first design here and it was wrong: a manifest signed by anyone else would then be checked
    against our key, fail, and be reported as `signature_ok: false` — a valid third-party release
    described as a bad signature. Omit it and the signature is checked against the key **embedded in
    the document**, which proves the manifest is internally consistent and proves nothing about who
    wrote it; that is exactly what `trusted_key: false` means. A verifier who already trusts a key
    passes it — ours is on `/asset-rights/status`.

    **Do not read the key out of the manifest and pass it back here.** `trusted_key` reports that the
    signature verified against a key *you* supplied, and it cannot see where you got it: echo the
    document's own `verification.public_key` back and the identical evidence that honestly reads
    `trusted_key: false` will read `true`. The API has no trust anchor to check yours against —
    trusting a key is the one part of this a verifier has to do out of band, from the issuer's
    published key or a channel independent of the file.

    Not project-scoped and not `require_role`, for the same reason as the status route above: the
    manifest is the input, and the caller may be verifying a release from another deployment
    entirely. It is **`require_identified` and not `current_user`**, though — `current_user`
    *identifies* and does not *authorise*, returning the literal string `"anonymous"` with RBAC on
    and no credential, which would leave this POST reachable unauthenticated. `SEC-GLOBAL-AUTHZ`
    caught that here; three `/jurisdiction/packs` routes shipped that way once."""
    from .. import asset_rights as ar
    if not isinstance(manifest, dict):
        raise HTTPException(422, "manifest must be an object")
    return ar.verify_release(manifest, public_key=(public_key or None))


@router.get("/projects/{pid}/bundle")
def export_bundle(pid: str, asset_rights: bool = False, db: Session = Depends(get_db),
                  _sec: str = Depends(require_role("viewer"))):
    """Download the whole project as a portable **`.mass` container** (geometry + all data +
    blobs). It is a ZIP that documents itself: a README inside explains the layout, and the
    manifest inventories every entry and names what was deliberately excluded.

    `asset_rights=true` additionally seals the container with a signed release manifest
    (`asset_rights.json`). It is **off by default** and is a choice made when the file is created:
    a container exported without it is unchanged from what this endpoint has always produced, and
    the project gains no `asset_id`. The option is inert unless an operator has switched the
    capability on (`AEC_ASSET_RIGHTS_ENABLED`)."""
    from .. import bundle as bundle_io
    p = _project(db, pid)
    data = bundle_io.export_bundle(db, pid, asset_rights_opt_in=asset_rights)
    # latin-1-safe (HTTP headers can't carry CJK/emoji — see exports.safe_filename)
    safe = "".join(c if (c.isalnum() and ord(c) < 128) or c in "-_ " else "_" for c in p.name).strip() or "project"
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.mass"'})


@router.get("/projects/{pid}/scene/manifest")
def scene_manifest(pid: str, db: Session = Depends(get_db),
                   _sec: str = Depends(require_role("viewer"))):
    """SCENE-PKG: the model's semantic half as a portable manifest — GlobalId-keyed nodes, property
    sets, typed relationships, and **precomputed by-class / by-level indexes** — with geometry left out.

    This is the engine-facing view. Our own web client already receives class and storey per element
    from `/elements`, so **this endpoint makes nothing in this app load faster** and no such claim is
    made for it. What it serves is every consumer that is not this app — an engine importer, a Blender
    addon, a CI check, a native viewer — whose only alternative today is parsing the IFC themselves,
    which is the one thing this platform tells people not to do.

    Deterministic: `generatedAt` comes from the source IFC's own mtime, not the clock, so an unchanged
    model yields a byte-identical manifest and its content hash means what the format says it means.

    Products IFC declares but that hang outside the spatial hierarchy are reported in `_warnings`
    rather than silently omitted — a package quietly containing fewer elements than the model reads
    as a complete answer. 409 if the project has no accessible source IFC."""
    from .. import scene_package
    _project(db, pid)
    return scene_package.manifest(db, pid)


@router.get("/projects/{pid}/scene/package")
def scene_package_zip(pid: str, db: Session = Depends(get_db),
                      _sec: str = Depends(require_role("viewer"))):
    """SCENE-PKG: the manifest above plus the `.frag` payload it names, as one zip.

    Geometry is carried as **Fragments**, not re-encoded — re-encoding would mean decoding geometry
    the engine decodes better and discarding the per-element addressing Fragments already has. The
    payload is referenced by id and hash from the manifest, so a consumer parses a small JSON document
    first and streams the bytes only if it is going to draw them.

    If the pipeline has not produced a `.frag` yet the package is still valid and simply names no
    payload — a manifest referencing bytes the archive does not carry would be a promise the caller
    cannot keep, and the writer rejects that rather than shipping it. 409 if there is no source IFC."""
    from .. import scene_package
    p = _project(db, pid)
    data, report = scene_package.package(db, pid)
    safe = "".join(c if (c.isalnum() and ord(c) < 128) or c in "-_ " else "_" for c in p.name).strip() or "scene"
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{safe}-scene.zip"',
        "X-Scene-Nodes": str(report["nodes"]),
        "X-Scene-Unreachable": str(report["warning_count"]),
    })


@router.post("/projects/preview-bundle")
async def preview_bundle(file: UploadFile = File(...), _sec: str = Depends(rbac.current_user)):
    """R28-BUNDLE — what a container holds, WITHOUT importing it.

    Export has always stated what it leaves behind; import had no counterpart, so the only way to
    learn a bundle's contents was to import it — which creates a project. "Open it to find out what
    is in it" is not a choice a user can decline.

    Reads the manifest only: no extraction, no writes, no project. It reuses the importer's own
    validation, so a container that previews cleanly is one that will import, and one written by a
    newer build is refused HERE — before the user commits — rather than at import.

    The response repeats what will NOT arrive (accounts, audit log, settings, connections), because
    that is the part a user is most likely to assume travelled, and the moment to say so is before
    the import rather than in a manifest they may never open.
    """
    from .. import bundle as bundle_io
    data = await file.read()
    return await run_in_threadpool(bundle_io.preview_bundle, data)


@router.post("/projects/import-bundle", response_model=ProjectOut, status_code=201)
async def import_bundle(file: UploadFile = File(...), name: str | None = Form(None),
                        db: Session = Depends(get_db),
                        # This route carried NO authorisation of its own: being under `/projects` put
                        # it inside `_PROTECTED_PREFIXES`, and the middleware refusing anonymous
                        # callers was the whole control. That is the middleware doing its job, but it
                        # is the wrong place for this to be decided — the protection then depends on a
                        # prefix list this route never mentions, and removing `/projects` from that
                        # tuple would silently open an endpoint that unpacks an uploaded archive.
                        # `/samples/{id}/open` runs the SAME import through the same code and states
                        # its bar explicitly; the two now agree. Identity, not a project role: this
                        # creates a new project, so there is no project to hold a role on — matching
                        # `create_project`.
                        _: str = Depends(require_identified)):
    """Open a **`.mass`** container as a new project (fresh id) — geometry, data and blobs
    restored. Legacy `.mmproj` files (format v1) are still accepted; a container written by a
    NEWER build is refused rather than imported partially."""
    from .. import bundle as bundle_io
    data = await file.read()
    new_pid = await run_in_threadpool(bundle_io.import_bundle, db, data, new_name=name)   # zip unpack off-loop
    return _with_kind(_project(db, new_pid))


@router.get("/samples")
def list_samples():
    """The showcase library — packaged `.mass` containers, each described from its own manifest.

    Not project-scoped, and deliberately unauthenticated: this is the content a first-time visitor
    sees before they have an account, and it is the same content we ship in the repo. Nothing here
    reads the database."""
    from .. import samples as samples_io
    return {"samples": samples_io.catalog()}


@router.post("/samples/{sample_id}/open", response_model=ProjectOut, status_code=201)
async def open_sample(sample_id: str, name: str | None = Form(None),
                      db: Session = Depends(get_db),
                      # This route carried NO identity dependency at all — not even
                      # current_user — and `/samples` is outside _PROTECTED_PREFIXES, so an
                      # anonymous caller could create projects (201) and materialise a
                      # bundle into storage on each call, with no actor recorded.
                      _: str = Depends(require_identified)):
    """Open a library sample as a new project.

    Runs through `import_bundle` — the identical path a user's own `.mass` takes — so a sample can
    never demonstrate behaviour the product does not actually have. A separate "load the demo" code
    path is how a demo drifts away from the thing it is demonstrating."""
    from .. import bundle as bundle_io
    from .. import samples as samples_io
    data = samples_io.read(sample_id)              # resolved by enumeration; no path is built
    if data is None:
        raise HTTPException(404, "no such sample")
    new_pid = await run_in_threadpool(bundle_io.import_bundle, db, data, new_name=name)
    return _with_kind(_project(db, new_pid))


@router.patch("/projects/{pid}", response_model=ProjectOut)
def patch_project(pid: str, body: ProjectPatch, db: Session = Depends(get_db),
                  actor: str = Depends(require_role("admin"))):
    # LOCK-BOUNDARY. `ProjectPatch` declares `source_ifc`, so this admin PATCH can swap the pointer
    # that `bake_layers`, `edit` and every other authoring route read, spend a recipe on, and write
    # back -- the exact race the rest of this pull request closes, reached through a route nobody
    # had looked at. It was invisible to `test_lock_boundary` for a structural reason rather than an
    # oversight: the write is `setattr(p, k, v)`, which carries no `Store` and no `Attribute` node,
    # so an analyser asking the grammar for attribute writes cannot see it at all. The gate now
    # models dynamic writes and reports this one; see `dynamic_writes` there.
    #
    # The lookup, the refresh and the commit are all inside, not just the loop: a lock taken after
    # the read protects nothing, and `db.get` can answer from the session identity map, so the
    # waiter would otherwise write onto a pre-image the winner had already replaced.
    from .. import pid_lock
    changes = body.model_dump(exclude_unset=True)
    if changes.get("source_ifc") and not source_paths.owns(pid, changes["source_ifc"]):
        raise HTTPException(400, "source_ifc must be this project's own model: upload it to "
                                 "POST /projects/{pid}/source-ifc")
    with pid_lock.mutating(pid):
        p = _project(db, pid)
        db.refresh(p)
        for k, v in changes.items():
            setattr(p, k, v)
        audit.record(db, action="project.update", actor=actor, method="PATCH",
                     path=f"/projects/{pid}", detail=changes)
        db.commit()
    return p


# --- topics ------------------------------------------------------------------
@router.post("/projects/{pid}/topics", response_model=TopicOut, status_code=201)
def create_topic(pid: str, body: TopicIn, db: Session = Depends(get_db),
                 actor: str = Depends(require_role("reviewer"))):
    _project(db, pid)
    t = Topic(project_id=pid, **body.model_dump())
    db.add(t)
    db.flush()
    audit.record(db, action="topic.create", actor=actor, method="POST", topic_id=t.id,
                 path=f"/projects/{pid}/topics", detail={"type": t.type, "title": t.title})
    db.commit()
    return t


@router.get("/projects/{pid}/topics", response_model=list[TopicOut])
def list_topics(pid: str, type: str | None = None, status: str | None = None,
                limit: int = 500, offset: int = 0,
                db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    # PERF-4 (PAYLOAD-CAPS): bound the response — on a mega-project the issue/clash log can be tens of
    # thousands of rows; an unbounded serialize was the growth driver. Default 500, hard cap 2000.
    # HARDEN-2 (B1): page from the NEWEST rows (desc + limit), else the cap silently drops every topic
    # created after row N — the worst truncation for an issue log. The page is then re-sorted ascending
    # so under-cap projects see exactly the previous response order.
    limit = max(1, min(int(limit), 2000))
    offset = max(0, int(offset))
    q = db.query(Topic).filter(Topic.project_id == pid)
    if type:
        q = q.filter(Topic.type == type)
    if status:
        q = q.filter(Topic.status == status)
    rows = q.order_by(Topic.created_at.desc()).offset(offset).limit(limit).all()
    rows.reverse()
    return rows


@router.get("/projects/{pid}/topics/board")
def topics_board(pid: str, group_by: str = "status", filter: str | None = None,
                 db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """TOPIC-BOARD — a kanban board over the BCF topics: columns by `status` / `priority` / `assignee` /
    `type` in stable workflow order, newest-modified first within a column; `filter` reuses the QUERY-DSL
    grammar over topic fields (`status=open & priority=High`, `title~duct`). Bad group/filter → 422.
    (Declared before /topics/{tid} so 'board' isn't captured as an id.)"""
    from .. import query_dsl, topic_board

    rows = (db.query(Topic).filter(Topic.project_id == pid)
            .order_by(Topic.created_at.desc()).limit(2000).all())
    dicts = [{"id": t.id, "guid": t.guid, "type": t.type, "title": t.title, "status": t.status,
              "priority": t.priority, "assignee": t.assignee, "author": t.author,
              "labels": t.labels, "element_guids": t.element_guids,
              "due_date": t.due_date.isoformat() if t.due_date else None,
              "created_at": t.created_at.isoformat() if t.created_at else None,
              "modified_at": t.modified_at.isoformat() if t.modified_at else None} for t in rows]
    try:
        return topic_board.board(dicts, group_by, filter)
    except (ValueError, query_dsl.QueryError) as e:
        raise HTTPException(422, str(e)) from None


@router.get("/projects/{pid}/topics/{tid}", response_model=TopicOut)
def get_topic(pid: str, tid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    return _topic(db, pid, tid)


@router.patch("/projects/{pid}/topics/{tid}", response_model=TopicOut)
def patch_topic(pid: str, tid: str, body: TopicPatch, db: Session = Depends(get_db),
                actor: str = Depends(require_role("reviewer"))):
    t = _topic(db, pid, tid)
    changes = body.model_dump(exclude_unset=True)
    if "status" in changes:                      # TOPIC-LIFE: enforce the canonical state machine
        err = topic_lifecycle.validate_transition(t.status, changes["status"])
        if err:
            raise HTTPException(422, err)
    for k, v in changes.items():
        setattr(t, k, v)
    audit.record(db, action="topic.update", actor=actor, method="PATCH", topic_id=t.id,
                 path=f"/projects/{pid}/topics/{tid}", detail=changes)
    db.commit()
    return t


@router.get("/projects/{pid}/topics/{tid}/timeline")
def topic_timeline(pid: str, tid: str, db: Session = Depends(get_db),
                   _sec: str = Depends(require_role("viewer"))):
    """TOPIC-LIFE — the topic's merged history (creation, status moves, edits, threaded comments,
    viewpoints, attachments) assembled from the audit trail + comment rows, oldest→newest, plus the
    canonical status list and this topic's allowed next transitions."""
    return topic_lifecycle.timeline(db, _topic(db, pid, tid))


# --- pins (topics with a 3D anchor) -----------------------------------------
@router.get("/projects/{pid}/pins", response_model=list[TopicOut])
def list_pins(pid: str, limit: int = 2000, db: Session = Depends(get_db),
              _sec: str = Depends(require_role("viewer"))):
    # PERF-4 (PAYLOAD-CAPS): the viewer loads every pin to render markers — hard-cap so a runaway
    # issue log can't ship an unbounded payload (2000 markers is already beyond usefully renderable).
    # HARDEN-2 (B1): cap keeps the NEWEST pins (desc), re-sorted ascending for stable display order.
    rows = (db.query(Topic).filter(Topic.project_id == pid, Topic.anchor.isnot(None))
            .order_by(Topic.created_at.desc()).limit(max(1, min(int(limit), 5000))).all())
    rows.reverse()
    return rows


@router.get("/projects/{pid}/pins/all")
def list_all_pins(pid: str, db: Session = Depends(get_db),
                  _sec: str = Depends(require_role("viewer"))):
    """Every pin, however it was attached — the union the sheet already draws.

    `GET /pins` above returns only Topics with an explicit anchor, which is what the viewer has always
    consumed. It misses the case a user is most likely to create: an RFI raised in the register and
    tied to a wall. That record has the workflow and reaches `closed`; it just never had a position,
    so nothing showed it. Here it does.

    Positions for element-tied issues are derived from the model, so a pin follows its element instead
    of pointing at where the element used to be. `unlocated` counts what could not be placed, because
    a list that silently returns fewer pins than exist is the failure this endpoint was added to end.
    """
    from aec_data.ifc_loader import open_model  # type: ignore

    from .. import pins as pin_engine
    from ..deps import source_ifc_path
    model = None
    try:
        model = open_model(source_ifc_path(db, pid))
    except Exception:   # noqa: BLE001 — no model: anchored pins still resolve, element-tied ones report unlocated
        model = None
    env = pin_engine.resolve_pins(db, pid, model=model)
    rows = env["pins"]
    placed = pin_engine.located(rows)
    # `total` is the PROJECT's pin count, not the length of what came back. It used to be
    # `len(rows)` — the capped list — so an overlay showing its ceiling reported that ceiling as
    # the whole, and no caller could tell. `shown` is the window; `truncated` says the two differ.
    return {"pins": placed, "shown": len(rows), "total": env["pin_total"],
            "total_counts_candidates": env["total_counts_candidates"], "truncated": env["truncated"],
            "unlocated": len(rows) - len(placed), "model_available": model is not None}


# --- comments ----------------------------------------------------------------
@router.post("/projects/{pid}/topics/{tid}/comments", response_model=CommentOut, status_code=201)
def add_comment(pid: str, tid: str, body: CommentIn, db: Session = Depends(get_db),
                _: str = Depends(require_role("reviewer"))):
    _topic(db, pid, tid)
    err = topic_lifecycle.validate_reply(db, tid, body.reply_to)   # TOPIC-LIFE threading
    if err:
        raise HTTPException(422, err)
    c = Comment(topic_id=tid, **body.model_dump())
    db.add(c)
    audit.record(db, action="comment.create", method="POST", topic_id=tid,
                 path=f"/projects/{pid}/topics/{tid}/comments")
    db.commit()
    return c


@router.get("/projects/{pid}/topics/{tid}/comments", response_model=list[CommentOut])
def list_comments(pid: str, tid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    _topic(db, pid, tid)
    return db.query(Comment).filter(Comment.topic_id == tid).order_by(Comment.created_at).all()


# --- viewpoints --------------------------------------------------------------
@router.post("/projects/{pid}/topics/{tid}/viewpoints", response_model=ViewpointOut, status_code=201)
def add_viewpoint(pid: str, tid: str, body: ViewpointIn, db: Session = Depends(get_db),
                  _: str = Depends(require_role("reviewer"))):
    _topic(db, pid, tid)
    v = Viewpoint(topic_id=tid, **body.model_dump())
    db.add(v)
    audit.record(db, action="viewpoint.create", method="POST", topic_id=tid,
                 path=f"/projects/{pid}/topics/{tid}/viewpoints")
    db.commit()
    return v


@router.get("/projects/{pid}/topics/{tid}/viewpoints", response_model=list[ViewpointOut])
def list_viewpoints(pid: str, tid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    _topic(db, pid, tid)
    return db.query(Viewpoint).filter(Viewpoint.topic_id == tid).all()


# --- attachments (drawings, photos, PDFs) -----------------------------------
@router.post("/projects/{pid}/topics/{tid}/attachments", response_model=AttachmentOut, status_code=201)
async def add_attachment(pid: str, tid: str, kind: str = Form("file"),
                         file: UploadFile = File(...), db: Session = Depends(get_db),
                         _: str = Depends(require_role("reviewer"))):
    _topic(db, pid, tid)
    # the stored key must never carry path separators / traversal from the client filename; keep the
    # original name for display only. (storage._p also guards containment as a backstop.)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(file.filename or "file")).lstrip(".") or "file"
    safe_name = safe_name.replace("..", "_")     # belt: no traversal sequences even inside the name
    key = f"{pid}/{tid}/{safe_name}"
    # R41-UPLOAD-WARK: streamed straight to storage — this route needs no local working copy, so
    # there is nothing to read the bytes FOR. `size` now comes from what was actually written
    # rather than from `len(data)`, which is strictly better: it is the length of the object that
    # exists, not the length of what we intended to write.
    size = await run_in_threadpool(storage.put_stream, key, storage.upload_chunks(file))
    a = Attachment(topic_id=tid, filename=file.filename, content_type=file.content_type,
                   size=size, kind=kind, storage_key=key)
    db.add(a)
    audit.record(db, action="attachment.create", method="POST", topic_id=tid,
                 path=f"/projects/{pid}/topics/{tid}/attachments", detail={"filename": file.filename})
    db.commit()
    return a


@router.get("/projects/{pid}/topics/{tid}/attachments", response_model=TopicAttachmentsOut)
def list_attachments(pid: str, tid: str, db: Session = Depends(get_db),
                     _sec: str = Depends(require_role("viewer"))):
    """A topic's attachments, newest first, capped, with the topic's real total beside the page.

    Was `.all()` in no order at all: SQLite and PostgreSQL are both free to return an unordered
    query's rows however they like, so the same punch item could list its photos differently on two
    requests, and nothing bounded the list for an item photographed daily for a year.
    """
    _topic(db, pid, tid)
    q = db.query(Attachment).filter(Attachment.topic_id == tid)
    total = q.count()
    rows = (q.order_by(Attachment.created_at.desc(), Attachment.id.desc())
             .limit(MAX_TOPIC_ATTACHMENTS).all())
    # A DICT LITERAL rather than `TopicAttachmentsOut(...)`, though `response_model` validates it
    # either way: `services/api/response_keys.py` follows a route body to a dict literal to learn
    # what the response carries, and a model constructor is a hop it cannot take. Returning the
    # literal keeps this route inside the population of
    # `apps/web/src/api/responseUndeclared.test.ts` instead of raising its unreadable-route ceiling
    # -- *a route the audit can read is worth more than a route exempted from it.*
    return {"attachments": rows, "total": total, "truncated": total > len(rows)}


def attachment_pid(db: Session, a: Attachment) -> str | None:
    """The project a BCF attachment belongs to, resolved THROUGH ITS TOPIC.

    ATTACH-SEALED. `Attachment` has no `project_id` column — it is keyed to a topic, and the topic
    carries the project. Both guards below used to ask for one with `getattr(a, "project_id", None)`,
    which is not a lenient read of a field that is sometimes absent: it is a **constant None**, so
    `_download_allowed` took its RBAC branch with `pid is None` and refused everybody. Measured
    against a project's own `admin`: upload 201, list 200, signed-url 403, download 403, with the
    detail "not a member of this attachment's project" — said to a member. A topic attachment was
    therefore WRITE-ONLY in production: a site photo could be put on a punch item and its bytes could
    never be fetched by anyone, ever.

    Two things kept it invisible. `getattr` with a default turns a missing column into a plausible
    value, where `a.project_id` would have raised `AttributeError` on the first request and been
    fixed in an hour — *a defensive default converted a loud failure into a silent permanent 403*.
    And `RBAC_ON` is false in the suite, so every test of these routes exercised the
    `not rbac.RBAC_ON` short-circuit: **the guard was asserted only in the configuration where it
    does nothing.**

    The same expression one file away is sound, which is the sharpest part of it:
    `modules.py`'s record-attachment download reads `getattr(att, "project_id", None)` off
    `RecordAttachment`, which DOES carry the column, and its comment says it gates "like bim.py's
    attachment download" — so the pattern was copied FROM the broken site to one where the model
    happens to make it correct. *One expression, correct in one place and vacuous in the other, and
    the `getattr` default is what makes the difference unreadable.*

    Returns None only when the topic row is genuinely gone (a deleted topic), which is a real
    "no project" rather than a missing attribute, and the callers below still refuse that.
    """
    t = db.get(Topic, a.topic_id)
    return t.project_id if t is not None else None


def _download_allowed(request: Request, db: Session, pid: str | None, user: str) -> bool:
    """A download is allowed by a valid signed URL OR (when RBAC is on) project membership."""
    qp = request.query_params
    if signing.verify_path(request.scope.get("path") or request.url.path, qp.get("sig"), qp.get("exp")):
        return True
    return not rbac.RBAC_ON or (pid is not None and rbac.role_for(db, pid, user) is not None)


@router.get("/attachments/{aid}/download")
def download_attachment(aid: str, request: Request, db: Session = Depends(get_db),
                        user: str = Depends(current_user)):
    a = db.get(Attachment, aid)
    if not a:
        raise HTTPException(404, "attachment not found")
    # IDOR guard: attachments are reachable by opaque id, so allow only a valid signed URL or a
    # member of the attachment's project (else any id could be downloaded across projects).
    if not _download_allowed(request, db, attachment_pid(db, a), user):
        raise HTTPException(403, "not a member of this attachment's project")
    return range_response(request, a.storage_key, a.content_type or "application/octet-stream",
                          filename=a.filename, disposition="attachment")


@router.get("/attachments/{aid}/signed-url")
def sign_attachment(aid: str, db: Session = Depends(get_db), user: str = Depends(current_user)):
    """Mint a short-lived signed download URL for an attachment (caller must be a project member)."""
    a = db.get(Attachment, aid)
    if not a:
        raise HTTPException(404, "attachment not found")
    pid = attachment_pid(db, a)
    if rbac.RBAC_ON and (pid is None or rbac.role_for(db, pid, user) is None):
        raise HTTPException(403, "not a member of this attachment's project")
    return signing.sign_path(f"/attachments/{aid}/download")


@router.get("/projects/{pid}/model.frag")
def model_frag(pid: str, request: Request, db: Session = Depends(get_db),
               user: str = Depends(require_role("viewer"))):
    """Serve the published Fragments tile with HTTP range support + ETag revalidation. The URL is
    stable across republishes, so we revalidate (not immutable): unchanged → 304 (instant re-open),
    republished → fresh bytes. Access: a valid signed URL or (RBAC on) project membership."""
    if not _download_allowed(request, db, pid, user):
        raise HTTPException(403, "forbidden")
    return range_response(request, f"{pid}/model.frag", "application/octet-stream",
                          filename="model.frag", immutable=False)


@router.get("/projects/{pid}/model.frag/signed-url")
def sign_model_frag(pid: str, _sec: str = Depends(require_role("viewer"))):
    """Mint a short-lived signed URL for the model tile (e.g. QR share / worker fetch without a session)."""
    return signing.sign_path(f"/projects/{pid}/model.frag")


@router.get("/projects/{pid}/source.ifc")
def source_ifc_download(pid: str, db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """Download the project's source IFC (Save → Export IFC)."""
    from pathlib import Path

    from fastapi.responses import FileResponse

    from .. import licensing
    licensing.require_export("ifc", "IFC")   # Commercial+ when enforcement is on; no-op in open mode
    p = _project(db, pid)
    src = source_paths.readable(p)
    if not src:
        raise HTTPException(409, "project has no accessible source IFC")
    return FileResponse(src, filename=Path(src).name,
                        media_type="application/octet-stream")


@router.get("/projects/{pid}/export/subset.ifc")
def export_subset_ifc(pid: str, query: str = Query(..., min_length=1, max_length=500),
                      db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """SUBSET-EXPORT: download a standalone IFC of just the elements matching a QUERY-DSL selector
    (e.g. `IfcDuctSegment | IfcPipeSegment` or `discipline=Structural`) — the discipline / scope slice
    you hand a consultant. The spatial skeleton (project/site/building/storey/space) and shared
    units/contexts are preserved so the slice is a valid, correctly-contained IFC with GUIDs unchanged.
    409 without a source IFC; 422 on a bad selector or an empty match."""
    import tempfile

    from fastapi.responses import FileResponse

    from .. import licensing, query_dsl
    from ..deps import source_ifc_path as _src
    from .properties import _INDEX, _ensure_loaded

    licensing.require_export("ifc", "IFC")   # Commercial+ when enforcement is on; no-op in open mode
    ifc_path = _src(db, pid)                  # 409 if the project has no accessible source IFC
    _ensure_loaded(pid)
    try:
        keep = set(query_dsl.select(_INDEX.get(pid), query, limit=200000)["guids"])
    except query_dsl.QueryError as e:
        raise HTTPException(422, f"bad selector: {e}")
    if not keep:
        raise HTTPException(422, "selector matched no elements")

    import ifcopenshell  # type: ignore

    from aec_data import ifcpatch_lib  # type: ignore

    model = ifcopenshell.open(ifc_path)       # UNCACHED throwaway — extract_subset mutates it; never
    res = ifcpatch_lib.extract_subset(model, keep)  # the shared open_model() cache other endpoints use
    if not res["available"] or res["kept"] == 0:
        raise HTTPException(422, "selector matched no physical elements to export")
    from starlette.background import BackgroundTask

    fd, out = tempfile.mkstemp(suffix=".ifc", prefix="subset-")  # server-chosen path — no user input in it
    os.close(fd)
    model.write(out)
    # FileResponse streams but never deletes — attach a cleanup task so the throwaway subset doesn't leak in /tmp
    return FileResponse(out, filename=f"subset-{pid}.ifc", media_type="application/octet-stream",
                        background=BackgroundTask(os.unlink, out))


# --- BCF interoperability ----------------------------------------------------
@router.get("/projects/{pid}/bcf/export")
def bcf_export(pid: str, version: str = Query("2.1", pattern="^(2\\.1|3\\.0)$"),
               db: Session = Depends(get_db), _sec: str = Depends(require_role("viewer"))):
    """Export the project's topics as a .bcfzip. `version` = 2.1 (default) or 3.0."""
    _project(db, pid)
    data = bcf_io.export_bcfzip(db, pid, version=version)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{pid}.bcfzip"'})


@router.post("/projects/{pid}/bcf/import")
async def bcf_import(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                     _: str = Depends(require_role("editor"))):
    _project(db, pid)
    data = await file.read()
    # zip+XML parse off the event loop
    created, updated = await run_in_threadpool(bcf_io.import_bcfzip, db, pid, data)
    audit.record(db, action="bcf.import", method="POST", path=f"/projects/{pid}/bcf/import",
                 detail={"created": created, "updated": updated})
    db.commit()
    # `imported` keeps its name and now means NEW topics; a re-import of an unchanged file reports
    # 0 imported and N updated, which is the truth the old shape could not express — it counted
    # every topic in the file as an import while quietly creating a second copy of each one.
    return {"imported": created, "updated": updated}


@router.post("/projects/{pid}/coordination/import-xlsx")
async def coordination_import_xlsx(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                                   actor: str = Depends(require_role("editor"))):
    """Import a Solibri / Navisworks (or any tabular) clash report XLSX -> one coordination_issue per
    row (GUIDs anchor it on the model; each round-trips to BCF). Sniffs the header + maps aliases."""
    from .. import clash_import
    data = await file.read()
    res = await run_in_threadpool(clash_import.import_clash_xlsx, db, pid, data, actor)   # XLSX parse off-loop
    audit.record(db, action="coordination.import_xlsx", method="POST",
                 path=f"/projects/{pid}/coordination/import-xlsx", detail={"imported": res.get("imported", 0)})
    db.commit()
    return res


@router.post("/projects/{pid}/coordination/import-xml")
async def coordination_import_xml(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db),
                                  actor: str = Depends(require_role("editor"))):
    """CLASH-TRIAGE: import a **native Navisworks clash-report XML** export → one coordination_issue per
    clash (name → subject, its clash test → discipline, type/distance/status → description; GUIDs anchor
    it on the model and each round-trips to BCF). Untrusted XML parsed with defusedxml.

    Enterprise-entitled when enforcement is on, no-op in open mode. `TIER_FEATURES` has marked
    `navisworks` Enterprise-only since the tiers were written and the Settings panel renders that
    table, but nothing consulted the entitlement — the same defect as `sso` in v0.3.1118. The sibling
    `/coordination/import-xlsx` is deliberately NOT gated: it reads Solibri and any tabular clash
    report, so it is not the Navisworks capability the table is selling."""
    from .. import clash_import, licensing
    licensing.require("navisworks", "Native Navisworks clash-report (XML) import")
    data = await file.read()
    res = await run_in_threadpool(clash_import.import_clash_xml, db, pid, data, actor)   # XML parse off-loop
    audit.record(db, action="coordination.import_xml", method="POST",
                 path=f"/projects/{pid}/coordination/import-xml", detail={"imported": res.get("imported", 0)})
    db.commit()
    return res


# --- helpers -----------------------------------------------------------------
def _project(db: Session, pid: str) -> Project:
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "project not found")
    return p


def _topic(db: Session, pid: str, tid: str) -> Topic:
    t = db.get(Topic, tid)
    if not t or t.project_id != pid:
        raise HTTPException(404, "topic not found")
    return t


@router.get("/projects/{pid}/model/lod/census")
def model_lod_census(pid: str, max_elements: int = 5000, db: Session = Depends(get_db),
                     _sec: str = Depends(require_role("viewer"))):
    """R23-STOREY-LOD — where this model's triangle budget actually goes, and what a proxy would save.

    The archived Phase-2 audit says frustum culling means no custom LOD is needed. That is accurate
    about geometry which is OFF-SCREEN and says nothing about density that is on-screen — a whole
    building in view, every element in frustum. This answers the question with a measurement instead:
    on `school_str.ifc`, `IfcReinforcingBar` alone is **55.2%** of the triangles from a class nobody
    can resolve at building scale.

    `max_elements` caps the mesh pass and the cap is REPORTED — a saving measured under a cap is a
    LOWER BOUND, because the classes that dominate a model may sort late in iteration order. A small
    number here is not evidence that a proxy is not worth building.
    """
    from aec_data import lod  # type: ignore

    from ..deps import open_source_ifc

    # The shared resolve-then-open path (A3): 409 when unset/missing, 4xx when unreadable rather than
    # a 500, and it routes through the (path, mtime, size) LRU so a census does not re-parse a model
    # the authoring endpoints already have in memory.
    model = open_source_ifc(db, pid)
    result = lod.census(model, max_elements=max_elements)
    return {**result, "plan": lod.proxy_plan(result)}


@router.post("/projects/{pid}/model/lod/proxy")
def model_lod_proxy(pid: str, classes: list[str] | None = Body(default=None, embed=True),
                    db: Session = Depends(get_db),
                    actor: str = Depends(require_role("editor"))):
    """Generate the coarse per-storey proxy and store it beside the model as `model.lod.ifc`.

    An ordinary IFC, so it reaches the viewer through the converter we already ship — which is why the
    recorded "no Fragments writer" blocker does not apply to a server-side proxy.

    **Every box declares itself** by name prefix and by an `AEC_LOD` pset saying it is not authored
    geometry and must not be measured, scheduled or priced: a stand-in mistaken for real geometry is
    worse than no stand-in. **Nothing to proxy stores nothing** — an empty artefact would read as a
    successful export of nothing — and the response says so rather than returning a 200 over silence.
    """
    import os
    import tempfile

    from aec_data import lod  # type: ignore

    from ..deps import open_source_ifc

    # `classes` is a FILTER, not a stored collection — unlike the amendment overlay it is spent on this
    # one call. Bounded anyway because it is a client-supplied list: IFC defines a few hundred entity
    # classes, so this refuses only input that could never be a real selection.
    if classes is not None and len(classes) > MAX_LOD_CLASSES:
        raise HTTPException(422, f"at most {MAX_LOD_CLASSES} classes (got {len(classes)})")
    model = open_source_ifc(db, pid)
    workdir = tempfile.mkdtemp(prefix="lod_proxy_")    # mkdtemp: mktemp leaves a create-after-name race
    out = os.path.join(workdir, "model.lod.ifc")
    try:
        report = lod.build_storey_proxy(model, out, classes=tuple(classes) if classes else None)
        if not report.get("written"):
            # A refusal, reported as one. Returning 200 with no artefact and no explanation is how a
            # "successful" export of nothing gets believed.
            return {**report, "stored": False}
        key = f"{pid}/model.lod.ifc"
        with open(out, "rb") as fh:
            storage.put(key, fh.read())
        audit.record(db, action="model.lod.proxy", actor=actor, method="POST",
                     path=f"/projects/{pid}/model/lod/proxy",
                     detail={"elements_replaced": report.get("elements_replaced"),
                             "storeys": report.get("storeys_proxied")})
        db.commit()
        return {**report, "stored": True, "key": key,
                "next": "convert this IFC to fragments with services/converter to serve it as a "
                        "coarse tier; it is an ordinary IFC and needs no new writer"}
    finally:
        for f in (out,):
            if os.path.exists(f):
                os.unlink(f)
        if os.path.isdir(workdir):
            os.rmdir(workdir)

@router.get("/projects/{pid}/model/connections")
def model_connections(pid: str, include_assemblies: bool = True, db: Session = Depends(get_db),
                      _sec: str = Depends(require_role("viewer"))):
    """R21-4D-CLASH phase 2 — what the model STATES about which elements are joined.

    Install-before-support needs to know that B holds up A. This reports only what the IFC actually
    encodes, graded by what it licenses you to conclude, and **refuses to infer support from
    geometry**: two elements touching says nothing about load path — a ceiling touches a wall it does
    not rest on. Proximity would produce confident findings a structural engineer would reject, on
    the question where being wrong is dearest.

    `connected` edges carry `direction: "unstated"`, because IFC's Relating/Related pair is an
    authoring order and not a load direction. Only `structural` edges, which come from an analysis
    model, claim a direction. A model with no connection relations returns `stated: false` rather
    than an empty graph — an absence of DATA, not an absence of conflicts.
    """
    from aec_data import support_graph  # type: ignore

    from ..deps import open_source_ifc

    return support_graph.connection_graph(open_source_ifc(db, pid),
                                          include_assemblies=include_assemblies)

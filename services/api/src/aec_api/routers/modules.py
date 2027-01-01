"""GC portal module endpoints — config-driven CRUD + role-gated workflow + model pins.

One set of routes serves every module (RFIs, Submittals, the change-order chain, …). The
acting user's *party role* gates workflow transitions; the *capability role* gates writes."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import ai, audit, auth, mailer, rbac, ref_backfill, rooms
from .. import modules as mod_engine
from .. import sync as sync_engine
from ..db import get_db
from ..models import Connection, Project, ProjectMember, SyncSchedule, User
from ..modules_query import MAX_FILTERS, VIEW_SCOPES, validate_view_config
from ..rbac import current_user, require_role
from .authoring_shared import safe_filename

router = APIRouter()


def _party(pid: str, db: Session, user: str) -> str | None:
    return rbac.party_role_for(db, pid, user)


def _digest_body(project_name: str, user: str, items: list[dict]) -> tuple[str, str]:
    """Plain-text + HTML body for a user's work-queue digest."""
    lines = [f"{it['icon']} [{it['module_name']}] {it['ref']} — {it['title']}"
             f"  ({it['state']}, {it['reason']})" for it in items]
    text = (f"Hi {user},\n\nYou have {len(items)} open item(s) on {project_name}:\n\n"
            + "\n".join(lines) + "\n\n— Massing")
    rows = "".join(
        f"<li><b>{it['ref']}</b> — {it['title']} "
        f"<span style='color:#777'>({it['module_name']} · {it['state']} · {it['reason']})</span></li>"
        for it in items)
    html = (f"<p>Hi {user},</p><p>You have <b>{len(items)}</b> open item(s) on "
            f"<b>{project_name}</b>:</p><ul>{rows}</ul><p style='color:#999'>— Massing</p>")
    return text, html


@router.get("/modules")
def list_modules():
    """Module catalog (drives dynamic UI). Returns each module.json."""
    return [
        {"key": m["key"], "name": m["name"], "section": m.get("section"), "revisable": m.get("revisable", False),
         "workspace": m.get("workspace", "construction"),
         "icon": m.get("icon"), "pinnable": m.get("pinnable", False),
         "title_field": m.get("title_field"), "ref_prefix": m.get("ref_prefix"),
         "fields": m.get("fields", []), "workflow": m.get("workflow", {}),
         # MOD-COMPLETE ③: `relations` was REMOVED here, not wired. It dates from Modules Phase 1
         # (`324105d2`, "cross-module relations"), and since then nothing has declared it: 0 of 133
         # `module.json` files, no definition in `module_schema.py`, no population by the loader, no
         # reader in the web app. It was served as `[]` to every client, forever.
         #
         # It is not a missing feature — the capability shipped under a different mechanism. 85 modules
         # express cross-module links as `"type": "reference"` FIELDS, which carry the target module
         # and render as a picker. A second, empty relations list beside a working one is worse than no
         # list: a field that is always empty teaches every client to ignore it, which is exactly how a
         # real value later goes unnoticed.
         "list_columns": m.get("list_columns"),
         # R30-TOOLS: the destinations that operate on this register. Without this the register can
         # only render itself — a table, a form and a status chip, which is a paper form — while the
         # engine that makes it a tool sits one unlinked screen away.
         "tools": m.get("tools", []),
         # MOD-COMPLETE: both of these were declared by modules and dropped by this projection.
         # `close_requires_attachment` is ENFORCED server-side (`modules.py`, the transition guard),
         # so a client that cannot see it cannot warn before the action — the user learns the rule by
         # having their transition rejected. `help` is the module's own explanatory text and existed
         # to be shown. `test_modules_response_complete` now fails on any declared key this drops.
         "close_requires_attachment": m.get("close_requires_attachment", []),
         "help": m.get("help"),
         # R26-MODULE-HOME: the ONE canonical room this module lives in. Derived from its section by
         # a single table so a module cannot end up in two rooms, and served here so the shell never
         # has to invent its own taxonomy — which is how four different rails came to exist.
         "room": rooms.room_of(m)}
        for m in mod_engine.REGISTRY.values()
    ]


@router.post("/projects/{pid}/modules/backfill-references")
def backfill_references(pid: str, module: str | None = None, apply: bool = False,
                        db: Session = Depends(get_db),
                        _: str = Depends(require_role("admin"))):
    """MOD-BACKFILL — fill empty reference fields from the text twin already on the record.

    The field sweep added 54 references BESIDE their text fields rather than converting in place;
    this populates them. Exact match after normalisation, unique matches only, existing values never
    overwritten — and **`apply` defaults to False**, so the default call is a report.

    A wrong auto-link is worse than an empty one: it resolves, opens a real record and shows a
    plausible name, so nobody questions it. An empty reference is visibly empty and gets filled by
    the next person to look. Every skip is returned with its reason rather than left as a silent
    shortfall.

    `admin` because it writes across every register in the project in one call.
    """
    return ref_backfill.backfill(db, pid, module_keys=[module] if module else None, apply=apply)


@router.get("/rooms")
def list_rooms():
    """R26 — the five-room spine, and the allocation of every module to exactly one room.

    Constant for every role: a workspace *weights* the spine, it never replaces it. `unplaced` must
    always be empty — a module with no room is one a user can no longer reach, which is the failure an
    IA restructure is most likely to cause and least likely to notice (`test_module_rooms` gates it).
    """
    return rooms.allocate([
        {"key": m["key"], "name": m.get("name"), "section": m.get("section")}
        for m in mod_engine.REGISTRY.values()
    ])


@router.get("/modules/graph")
def modules_graph(workspace: str | None = None):
    """The module-relations graph: one node per module, one edge per cross-module link (reference +
    rollup fields). Optionally scope to a `workspace` (keeps its modules + the targets they reference).
    Drives a node-canvas relations view — see how the ~180 config modules actually wire together."""
    from .. import module_graph
    return module_graph.build(mod_engine.REGISTRY, workspace=workspace)


@router.post("/projects/{pid}/sync/procore")
def sync_procore(pid: str, connection_id: str = Body(..., embed=True),
                 procore_project_id: str = Body(..., embed=True),
                 kinds: list[str] = Body(default=["rfi", "submittal", "change_event"], embed=True),
                 db: Session = Depends(get_db), user: str = Depends(require_role("editor"))):
    """Import a Procore project's RFIs / submittals / change events into the matching modules
    (idempotent). Uses a saved Procore connection's token. Editor+ (it writes records)."""
    c = db.get(Connection, connection_id)
    if not c or c.type != "procore":
        raise HTTPException(400, "connection_id must reference a Procore connection")
    token = (c.config or {}).get("access_token")
    if not token:
        raise HTTPException(400, "Procore connection has no access token")
    return sync_engine.sync_procore(db, pid, token, str(procore_project_id), kinds, user,
                                    _party(pid, db, user), (c.config or {}).get("mappings"))


@router.post("/projects/{pid}/sync/procore/push")
def push_procore(pid: str, connection_id: str = Body(..., embed=True),
                 procore_project_id: str = Body(..., embed=True),
                 kinds: list[str] = Body(default=["rfi"], embed=True),
                 db: Session = Depends(get_db), user: str = Depends(require_role("editor"))):
    """Two-way: push locally-resolved records (v1: RFI status + answer) back to Procore. Only
    records imported from Procore are pushed; idempotent."""
    c = db.get(Connection, connection_id)
    if not c or c.type != "procore":
        raise HTTPException(400, "connection_id must reference a Procore connection")
    token = (c.config or {}).get("access_token")
    if not token:
        raise HTTPException(400, "Procore connection has no access token")
    return sync_engine.push_procore(db, pid, token, str(procore_project_id), kinds, user)


class ScheduleIn(BaseModel):
    connection_id: str
    procore_project_id: str
    kinds: list[str] = ["rfi", "submittal", "change_event"]
    interval_minutes: int = 60
    enabled: bool = True
    push: bool = False


def _sched_public(s: SyncSchedule) -> dict:
    return {"id": s.id, "connection_id": s.connection_id, "procore_project_id": s.procore_project_id,
            "kinds": s.kinds or [], "interval_minutes": s.interval_minutes,
            "enabled": s.enabled is not False, "push": bool(s.push), "last_run": s.last_run,
            "last_result": s.last_result}


@router.get("/projects/{pid}/sync/schedules")
def list_schedules(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("admin"))):
    """Auto-sync schedules for this project (Procore → modules on an interval)."""
    return [_sched_public(s) for s in db.query(SyncSchedule).filter(SyncSchedule.project_id == pid).all()]


@router.post("/projects/{pid}/sync/schedules", status_code=201)
def create_schedule(pid: str, body: ScheduleIn, db: Session = Depends(get_db),
                    _: str = Depends(require_role("admin"))):
    c = db.get(Connection, body.connection_id)
    if not c or c.type != "procore":
        raise HTTPException(400, "connection_id must reference a Procore connection")
    s = SyncSchedule(project_id=pid, connection_id=body.connection_id,
                     procore_project_id=str(body.procore_project_id), kinds=body.kinds,
                     interval_minutes=max(5, body.interval_minutes), enabled=body.enabled, push=body.push)
    db.add(s)
    db.commit()
    return _sched_public(s)


@router.put("/projects/{pid}/sync/schedules/{sid}")
def update_schedule(pid: str, sid: str, enabled: bool | None = Body(default=None, embed=True),
                    interval_minutes: int | None = Body(default=None, embed=True),
                    kinds: list[str] | None = Body(default=None, embed=True),
                    push: bool | None = Body(default=None, embed=True),
                    db: Session = Depends(get_db), _: str = Depends(require_role("admin"))):
    s = db.get(SyncSchedule, sid)
    if not s or s.project_id != pid:
        raise HTTPException(404, "no such schedule")
    if enabled is not None:
        s.enabled = enabled
    if interval_minutes is not None:
        s.interval_minutes = max(5, interval_minutes)
    if kinds is not None:
        s.kinds = kinds
    if push is not None:
        s.push = push
    db.commit()
    return _sched_public(s)


@router.delete("/projects/{pid}/sync/schedules/{sid}")
def delete_schedule(pid: str, sid: str, db: Session = Depends(get_db),
                    _: str = Depends(require_role("admin"))):
    s = db.get(SyncSchedule, sid)
    if not s or s.project_id != pid:
        raise HTTPException(404, "no such schedule")
    db.delete(s)
    db.commit()
    return {"ok": True}


@router.post("/projects/{pid}/sync/schedules/{sid}/run-now")
def run_schedule_now(pid: str, sid: str, db: Session = Depends(get_db),
                     user: str = Depends(require_role("editor"))):
    from datetime import datetime, timezone
    s = db.get(SyncSchedule, sid)
    if not s or s.project_id != pid:
        raise HTTPException(404, "no such schedule")
    res = sync_engine.run_schedule(db, s, actor=user)
    s.last_run = datetime.now(timezone.utc)
    s.last_result = res
    db.commit()
    return res


@router.post("/projects/{pid}/ai/draft-rfi")
def draft_rfi(pid: str, element: dict = Body(default={}, embed=True),
              note: str | None = Body(default=None, embed=True),
              _: str = Depends(require_role("reviewer"))):
    """Draft an RFI (subject/question/discipline/priority) from a selected element's IFC context.
    Uses Claude when ANTHROPIC_API_KEY is set; otherwise returns a deterministic template draft.
    Reviewer+ (same gate as creating RFIs; avoids anonymous LLM-token burn)."""
    draft = ai.draft_rfi(element or {}, note)
    return {"ai_enabled": ai.ai_enabled(), **draft}


@router.post("/projects/{pid}/ai/triage-rfi")
def triage_rfi(pid: str, rid: str | None = Body(default=None, embed=True),
               rfi: dict = Body(default={}, embed=True),
               db: Session = Depends(get_db), _: str = Depends(require_role("reviewer"))):
    """Triage an RFI — auto-categorize (discipline / category / urgency), name the ball-in-court party,
    and draft a response. Pass `rid` to triage an existing RFI record, or `rfi` data directly. Uses
    Claude when configured; a deterministic template otherwise."""
    data = rfi or {}
    if rid:
        try:
            data = mod_engine.get_record(db, "rfi", pid, rid).get("data") or {}
        except HTTPException:
            pass
    return {"ai_enabled": ai.ai_enabled(), **ai.triage_rfi(data)}


@router.get("/projects/{pid}/my-work")
def my_work(pid: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """Cross-module work queue for the current user (assigned + ball-in-court)."""
    return mod_engine.my_work(db, pid, user, _party(pid, db, user))


@router.get("/projects/{pid}/work-queue")
def work_queue(pid: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """R26-WORK-QUEUE — `my-work`, dated, bucketed by urgency, with the actions this caller can run.

    Built ON `my_work` rather than beside it: a second definition of "in my court" is how two screens
    come to disagree. `undated` is a bucket of its own, above `later`, because an item nobody dated is
    a gap somebody should close, not a low priority.
    """
    from .. import work_queue as wq
    return wq.queue(db, pid, user, _party(pid, db, user))


@router.get("/projects/{pid}/notifications")
def notifications(pid: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """Recent activity relevant to the caller (assigned / ball-in-court), newest first."""
    return mod_engine.notifications(db, pid, user, _party(pid, db, user))


@router.get("/projects/{pid}/due-feed")
def due_feed(pid: str, days: int = 7, db: Session = Depends(get_db),
            _: str = Depends(require_role("viewer"))):
    """Cross-module SLA feed — open records past or near their due date (overdue / due-soon)."""
    return mod_engine.due_feed(db, pid, soon_days=days)


@router.get("/projects/{pid}/escalations")
def escalations_scan(pid: str, db: Session = Depends(get_db),
                     _: str = Depends(require_role("viewer"))):
    """WORKFLOW-ENGINE — read-only escalation preview: every overdue record with its computed
    escalation level, the level already applied, and whether it still needs escalating."""
    from .. import escalation
    return escalation.scan(db, pid)


@router.post("/projects/{pid}/escalations/run")
def escalations_run(pid: str, db: Session = Depends(get_db),
                    user: str = Depends(require_role("admin"))):
    """Apply the overdue-escalation pass now: each record past its due rung gets an `escalation:L{n}`
    activity that surfaces to its ball-in-court party + assignee. Idempotent (level-guarded)."""
    from .. import escalation
    # escalations are attributed to "system" (the default actor) so they surface in EVERY relevant
    # party's notification feed — the feed hides a viewer's own actions, and the human who triggered
    # the run is captured in the audit row below, not on each record's timeline.
    res = escalation.run(db, pid)
    audit.record(db, action="escalation.run", actor=user, method="POST",
                 path=f"/projects/{pid}/escalations/run",
                 detail={"escalated": res["escalated"], "by_level": res["by_level"]})
    db.commit()
    return res


def _build_digests(db: Session, pid: str) -> list[dict]:
    """Per-member work-queue digests for everyone on the project who has open items."""
    project = db.get(Project, pid)
    pname = project.name if project else pid
    out = []
    for mem in db.query(ProjectMember).filter(ProjectMember.project_id == pid).all():
        items = mod_engine.my_work(db, pid, mem.user, mem.party_role)
        if not items:
            continue
        u = db.get(User, mem.user)
        text, html = _digest_body(pname, mem.user, items)
        out.append({"user": mem.user, "email": (u.email if u else None), "count": len(items),
                    "subject": f"[{pname}] {len(items)} open item(s) need your attention",
                    "text": text, "html": html})
    return out


@router.get("/projects/{pid}/notifications/digest/preview")
def digest_preview(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("admin"))):
    """Preview the per-member digests (no send) — also reports whether SMTP is configured."""
    digests = _build_digests(db, pid)
    return {"smtp_configured": mailer.smtp_configured(),
            "recipients": [{"user": d["user"], "email": d["email"], "count": d["count"],
                            "subject": d["subject"], "text": d["text"]} for d in digests]}


@router.post("/projects/{pid}/notifications/digest")
def send_digest(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("admin"))):
    """Send each member with open items a work-queue digest email. No-op-but-logged per
    recipient when SMTP is unconfigured (status 'disabled'); members without an email are
    skipped. Returns a per-recipient result summary."""
    results: dict[str, list[str]] = {}
    skipped: list[str] = []
    for d in _build_digests(db, pid):
        if not d["email"]:
            skipped.append(d["user"])
            continue
        status = mailer.send_email(d["email"], d["subject"], d["text"], d["html"])
        results.setdefault(status, []).append(d["user"])
    return {"smtp_configured": mailer.smtp_configured(), "results": results, "skipped_no_email": skipped}


@router.get("/projects/{pid}/notifications/stream")
async def notifications_stream(pid: str, request: Request, user: str = Depends(require_role("viewer"))):
    """Server-sent events: pushes the notification feed to the client and re-pushes when
    the relevant activity count changes (polled server-side every few seconds). Uses a
    fresh DB session per poll since the generator outlives the request scope."""
    import asyncio
    import json as _json

    from fastapi.responses import StreamingResponse
    from starlette.concurrency import run_in_threadpool

    from ..db import SessionLocal

    # THE POLL RUNS IN A THREAD, NOT ON THE EVENT LOOP. This generator is `async`, so every
    # synchronous statement inside it executes *on the loop* — and `mod_engine.notifications` opens a
    # session and queries across every module the party can see. For the duration of that query the
    # loop cannot serve anything else: not another request, not another stream, not the health check.
    # With a couple of tabs open the server spends most of its time blocked and every endpoint times
    # out, which reads as "the dev server is wedged" rather than as a bug in one handler. That is the
    # preview stall this repo has been working around for weeks. `run_in_threadpool` puts the blocking
    # work where blocking work belongs; the `await` genuinely yields.
    def _poll():
        with SessionLocal() as db:
            party = _party(pid, db, user)
            return mod_engine.notifications(db, pid, user, party)

    async def gen():
        last = None
        while not await request.is_disconnected():
            items = await run_in_threadpool(_poll)
            sig = len(items), (items[0]["ts"] if items else None)
            if sig != last:
                last = sig
                yield f"data: {_json.dumps({'count': len(items), 'items': items[:8]})}\n\n"
            await asyncio.sleep(5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- saved views (server-side, per user+module) -----------------------------
@router.get("/projects/{pid}/modules/{key}/views")
def list_views(pid: str, key: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """My saved views for this module, plus the ones shared with the project.

    R22-REPORT-BUILDER item 4 — this used to return `SavedView.user == user` and nothing else, which
    is what made the builder a personal filter rather than a report. A `project`-scoped view is
    readable by anyone who can already read this project's registers (`require_role("viewer")`, and
    every clause below is bounded by `pid`), so sharing shows nobody a row they could not already
    list.

    `mine` is returned per row rather than inferred from `owner == me` by the client, because the two
    can disagree the moment a display name is not the identity key — and the UI uses it to decide
    whether to offer Delete, which must match what the server will actually allow.
    """
    from sqlalchemy import or_

    from ..models import SavedView
    rows = (db.query(SavedView)
            .filter(SavedView.project_id == pid, SavedView.module == key,
                    or_(SavedView.user == user, SavedView.scope == "project"))
            .order_by(SavedView.created_at).all())
    return [{"id": v.id, "name": v.name, "config": v.config, "scope": v.scope or "private",
             "owner": v.user, "mine": v.user == user} for v in rows]


@router.post("/projects/{pid}/modules/{key}/views", status_code=201)
def save_view(pid: str, key: str, name: str = Body(..., embed=True),
              config: dict = Body(default={}, embed=True),
              scope: str = Body(default="private", embed=True),
              db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Create or replace one of MY saved views for this module.

    R22-REPORT-BUILDER item 3 — `config` is VALIDATED and normalised before it is stored. It used to
    be written verbatim, so a saved view was whatever a client happened to POST: a schema change
    broke views silently, a typo in a key was indistinguishable from a feature, and nothing could
    migrate what nothing had defined. `validate_view_config` resolves every field name through
    `_resolve_field` and every operator through `FILTER_OPS` — the same two the list route uses,
    because a second validator would be a second answer to "what is a field".
    """
    from ..models import SavedView
    config = validate_view_config(key, config)
    if scope not in VIEW_SCOPES:
        raise HTTPException(422, f"unknown view scope {scope!r} (expected one of {sorted(VIEW_SCOPES)})")
    # Ownership is still (project, module, user, name): sharing a view does not move it, and two
    # people may hold same-named views without colliding. Only the owner's row is ever written here,
    # so this route cannot edit somebody else's shared report.
    # Seeding race on the natural key this route claims to own. `.first()` never raised on a
    # duplicate, so a lost race did not fail — it FORKED the view: two rows, the user editing one
    # and running the other, with no error anywhere to say so. `uq_saved_views_owner_name` now
    # refuses the second insert and the helper folds this request into the winner's row.
    v, _created = auth.get_or_create_by_key(
        db, SavedView,
        (SavedView.project_id == pid, SavedView.module == key,
         SavedView.user == user, SavedView.name == name),
        lambda: SavedView(project_id=pid, module=key, user=user, name=name,
                          config=config, scope=scope))
    v.config = config
    v.scope = scope
    db.commit()
    return {"id": v.id, "name": v.name, "config": v.config, "scope": v.scope,
            "owner": v.user, "mine": True}


@router.get("/projects/{pid}/views/alerts")
def view_alerts(pid: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """Saved-search alert feed: each of my saved views with its total + new-since-last-seen counts."""
    return mod_engine.view_alerts(db, pid, user)


@router.post("/projects/{pid}/modules/{key}/views/{vid}/seen")
def mark_view_seen(pid: str, key: str, vid: str, db: Session = Depends(get_db),
                   user: str = Depends(require_role("viewer"))):
    """Mark a saved view as seen **by this user** now — clears their 'new' alert count.

    Per-viewer since v0.3.1109. Marking a shared view seen used to require being its author, so the
    only person who could clear an alert was the one person the feed showed it to. Now anyone who may
    READ the view may record their own visit, and doing so touches nobody else's count.

    **`viewer`, matching the alert feed that shows the view.** This was `reviewer` while
    `/views/alerts` was `viewer`, a mismatch that stayed unreachable as long as a viewer's feed only
    ever held their own views. Per-viewer alerts made it reachable: a viewer-role member would see
    shared views in their feed and get a 403 trying to clear them, leaving a permanent "N new" badge.
    The row written here is a private note about *this* user's own reading — it grants no access and
    changes nobody else's number — so it belongs at the level that can see the feed.
    """
    from datetime import datetime, timezone

    from sqlalchemy import case
    from sqlalchemy.exc import IntegrityError

    from ..models import SavedView, SavedViewSeen
    v = db.get(SavedView, vid)
    # Readable means: mine, or shared with the project I am already a `reviewer` on. The same test
    # the list route applies — a second answer to "may I see this view" is how the two start
    # disagreeing about a row.
    if not v or v.project_id != pid or v.module != key or (v.user != user and v.scope != "project"):
        raise HTTPException(404, "view not found")
    now = datetime.now(timezone.utc)

    def advance() -> None:
        """Move this viewer's timestamp FORWARD only, in one statement.

        Read-then-write let a slow request rewind a newer one: A captures `t1`, B captures a later
        `t2` and commits, then A commits `t1` — and every record created between the two is counted
        as new all over again, which is an alert reappearing after you cleared it. The `CASE` keeps
        the comparison and the write in a single UPDATE, so there is no window between them.
        """
        db.query(SavedViewSeen).filter(
            SavedViewSeen.view_id == vid, SavedViewSeen.user == user,
        ).update({SavedViewSeen.last_seen_at: case(
            (SavedViewSeen.last_seen_at < now, now), else_=SavedViewSeen.last_seen_at)},
            synchronize_session=False)
        db.commit()
        # `synchronize_session=False` leaves the identity map holding the PRE-update value, and the
        # row is already in it because the existence check above loaded it. Without this, the read
        # back below returns the session's cache rather than the database — so a request that did not
        # move the timestamp would still report `now`, which is the same confident-wrong-number this
        # whole change is about. Caught by mutating the CASE away and watching the test still pass.
        db.expire_all()

    row = db.query(SavedViewSeen).filter(SavedViewSeen.view_id == vid,
                                         SavedViewSeen.user == user).one_or_none()
    if row is None:
        db.add(SavedViewSeen(view_id=vid, user=user, last_seen_at=now))
        try:
            db.commit()
        except IntegrityError:
            # Check-then-insert races the unique constraint on (view_id, user): two tabs, or a
            # double-click, and the second insert loses. The constraint is doing its job — a 500 here
            # would report failure for an operation that in fact succeeded — so the loser rolls back
            # and advances the row the winner wrote.
            db.rollback()
            advance()
    else:
        advance()
    # The PERSISTED value, re-read rather than assumed: when a later visit already won, this request
    # legitimately did not move it, and saying `now` would report a write that did not happen.
    saved = db.query(SavedViewSeen).filter(SavedViewSeen.view_id == vid,
                                           SavedViewSeen.user == user).one().last_seen_at
    return {"ok": True, "last_seen_at": saved.isoformat()}


@router.delete("/projects/{pid}/modules/{key}/views/{vid}")
def delete_view(pid: str, key: str, vid: str, db: Session = Depends(get_db),
                user: str = Depends(require_role("editor"))):
    """Delete one of MY saved views. `deleted` reports what actually happened.

    It previously returned `bool(v)` — truthy whenever the row EXISTED, including when it belonged to
    somebody else and was therefore not deleted. A caller asking to remove another user's view was
    told "deleted: true" and the view stayed, which is the worst kind of answer: confidently wrong,
    and it trains a UI to stop re-reading. Nothing asserted it because no test covered this route.

    Not-mine and doesn't-exist both return `deleted: false` rather than different statuses —
    distinguishing them would confirm the existence of another user's view id to someone who cannot
    read it.

    SCOPED TO `pid` AND `key`, AND THE SECOND HALF WAS MISSED THE FIRST TIME. The `pid` check landed
    on its own, copied from `mark_view_seen` — which does not check `key` either, so copying it
    inherited the same gap. Both segments of the path addressed the row and only one of them was
    verified: a view saved under `rfi` really was deletable through `/modules/submittal/views/{vid}`,
    and `mark_view_seen` really would clear the alert on a view belonging to another module.

    Same user, same project, so nothing crosses a privilege boundary — this is a correctness fix, not
    a second security one. What it costs is smaller and duller: the module segment of the URL meant
    nothing, so any id typo that happened to name a real view of yours resolved instead of 404ing.
    """
    from ..models import SavedView, SavedViewSeen
    v = db.get(SavedView, vid)
    deleted = bool(v and v.user == user and v.project_id == pid and v.module == key)
    if deleted:
        # Take the per-viewer reading times with it. `SavedViewSeen.view_id` declares
        # `ondelete="CASCADE"` and Postgres honours it, but SQLite ignores foreign keys unless
        # `PRAGMA foreign_keys=ON` and this app never issues it — so relying on the constraint alone
        # would delete these rows in production and leave them behind in the desktop build. They hold
        # who read the view and when, which is not data to keep after the view is gone.
        db.query(SavedViewSeen).filter(SavedViewSeen.view_id == vid).delete()
        db.delete(v)
        db.commit()
    return {"deleted": deleted}


@router.get("/projects/{pid}/enum-options")
def list_enum_options(pid: str, db: Session = Depends(get_db), user: str = Depends(require_role("viewer"))):
    """E1 — project-level custom select options, nested {module: {field: [values]}}."""
    return mod_engine.list_enum_options(db, pid)


@router.post("/projects/{pid}/modules/{key}/enum/{field}", status_code=201)
def add_enum_option(pid: str, key: str, field: str, value: str = Body(..., embed=True),
                    db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """E1 — add a custom option to a module field's select enum (no JSON edit)."""
    return mod_engine.add_enum_option(db, pid, key, field, value, user)


@router.get("/projects/{pid}/search")
def search(pid: str, q: str, limit: int = 50, db: Session = Depends(get_db),
           _: str = Depends(require_role("viewer"))):
    """Cross-module full-text search (ref / title / field data)."""
    # clamp like the record-list route — an unbounded limit fans out an oversized SQL LIMIT per module
    return mod_engine.search_all(db, pid, q, max(1, min(int(limit or 50), 200)))


@router.post("/projects/{pid}/modules/{key}/bulk")
def bulk_action(pid: str, key: str, ids: list[str] = Body(..., embed=True),
                action: str = Body(..., embed=True), value: str | None = Body(None, embed=True),
                db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Apply transition / assign / delete to many records at once."""
    res = mod_engine.bulk(db, key, pid, ids, action, user, _party(pid, db, user), value)
    # the engine already committed; audit.record only adds a row, so commit it too (get_db doesn't)
    audit.record(db, action=f"module.bulk:{key}:{action}", actor=user, method="POST",
                 path=f"/projects/{pid}/modules/{key}/bulk",
                 detail={"module": key, "action": action, "count": len(ids), "value": value})
    db.commit()
    return res


@router.post("/projects/{pid}/modules/{key}/calc")
def calc_records(pid: str, key: str, body: dict = Body(default={}), db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """SCHED-CALC (R18): **calculated fields over module records** — deterministic formula columns
    evaluated against each record's field map (+ `ref`/`title`/`workflow_state`), e.g.
    `qty * unit_cost`, `text(ref) + " — " + status`. Body: `{calcs: [{name, expr}, …], state?, q?,
    limit?}`. AST-whitelist evaluation only (no attribute access, no scripting); a bad expression
    422s; a bad record yields an empty cell. Returns `{columns, rows:[{id, ref, values}]}`."""
    from fastapi import HTTPException

    from .. import calc_fields

    try:
        calcs = calc_fields.check_calcs(body.get("calcs") or [])
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    limit = max(1, min(int(body.get("limit") or 500), 2000))
    recs = mod_engine.list_records(db, key, pid, body.get("state"), body.get("q"), limit, 0)
    rows = []
    for r in recs:
        row = {**(r.get("data") or {}), "ref": r.get("ref"), "title": r.get("title"),
               "workflow_state": r.get("workflow_state")}
        rows.append({"id": r["id"], "ref": r.get("ref"),
                     "values": {c["name"]: calc_fields.evaluate(c["expr"], row) for c in calcs}})
    return {"columns": [c["name"] for c in calcs], "rows": rows, "record_count": len(rows),
            "note": "Deterministic calculated fields over the records' own values — field names are "
                    "normalized data keys (plus ref/title/workflow_state)."}


#: MOD-FILTER — how many per-field filters one request may carry. A bound, because each one is a
#: separate WHERE over a JSON extraction and an unbounded list is a cheap way to make the server work
#: hard on someone else's behalf.


def _parse_filters(qp) -> list[tuple[str, str, str]]:
    """`?f.discipline=Structural&f.amount.gte=1000` -> [("discipline","eq","Structural"),
    ("amount","gte","1000")].

    A prefixed key rather than a JSON blob: it stays readable in a log and a bookmark, and each filter
    survives being edited by hand. The FIELD NAME IS NOT VALIDATED HERE — `modules_query._resolve_field`
    checks it against the module's declared fields and raises, which is the single place that decision
    belongs. Doing it in both would let the two drift.
    """
    out: list[tuple[str, str, str]] = []
    for raw, value in qp.multi_items():
        if not raw.startswith("f."):
            continue
        spec = raw[2:]
        if not spec:
            continue
        name, _, op = spec.partition(".")
        if not name:
            continue
        out.append((name, op or "eq", value))
        if len(out) > MAX_FILTERS:
            raise HTTPException(400, f"too many filters (max {MAX_FILTERS})")
    return out


@router.get("/projects/{pid}/modules/{key}")
def list_records(request: Request, pid: str, key: str, state: str | None = None, q: str | None = None,
                 limit: int = 200, offset: int = 0, sort: str | None = None,
                 sort_dir: str | None = None, db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """List a module's records, narrowed by state, full text, and any number of per-field filters.

    MOD-FILTER: before this, a register could be narrowed by `q` and `workflow_state` and nothing else,
    and sorting happened in the browser over whichever page had been fetched — so "sort by amount" on a
    500-row register ordered 200 rows and presented it as the answer. Filtering and sorting now happen
    in SQL, before the limit."""
    # clamp the caller-supplied page size — an unbounded ?limit= materializes the whole module
    limit = max(1, min(int(limit or 200), 1000))
    rows = mod_engine.list_records(db, key, pid, state, q, limit, max(0, int(offset or 0)),
                                   filters=_parse_filters(request.query_params),
                                   sort=sort, sort_dir=sort_dir)
    # COURT-SPLIT — ball-in-court travels WITH the row, so the register renders the same answer the
    # reports do instead of recomputing it by a different rule. It was computed twice: `court_party`
    # took the primary transition, `register.ts` unioned every outgoing transition's parties, and 10
    # states in 9 modules disagreed — an open RFI showed the GC on screen purely because the GC can
    # `void` it.
    #
    # Enriched HERE rather than in `mod_engine.list_records`, which has **274 call sites** — a BCF
    # export, CSV writers, a dozen analytics engines, several of which build their output from the
    # row's keys. Widening the engine's row would have changed all of them to fix one screen. *The
    # narrowest place that can carry a fact is where it belongs.*
    #
    # Resolved through `workflow_config.effective`, NOT the bare registry: `transition` computes the
    # court from the project's EFFECTIVE workflow, so reading the shipped one here would have the
    # screen and the engine disagree again — the same defect, entered by a different door. Resolved
    # once per request rather than per row. (An override replaces the transition list wholesale, so
    # it carries its own `primary` flags or falls back to the first transition; `resting` lives on
    # the workflow and survives.)
    from .. import workflow_config
    mod = workflow_config.effective(mod_engine.REGISTRY.get(key) or {}, pid)
    for row in rows:
        row["ball_in_court"] = mod_engine.court_party(mod, row.get("workflow_state"))
    return rows


@router.get("/projects/{pid}/modules/{key}/aggregate")
def aggregate_records(request: Request, pid: str, key: str, group_by: str, agg: str = "count",
                      agg_field: str | None = None, state: str | None = None,
                      join: str | None = None,
                      db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """R22-REPORT-BUILDER — count/sum/avg/min/max a module's records, grouped by a declared field.

    `?group_by=discipline&agg=sum&agg_field=amount`, with the SAME `?f.<field>[.<op>]=` filters the
    list route takes, parsed by the same `_parse_filters` — so a report and the register it came from
    cannot disagree about which rows they describe.

    This is the difference between a saved list and a report. Until now the only `group_by` anywhere
    in the module path was hardcoded to `workflow_state`, so "cost by discipline" or "RFIs by month"
    had no expression and the answer was an export into a spreadsheet."""
    return mod_engine.aggregate(db, key, pid, group_by=group_by, agg=agg, agg_field=agg_field,
                                state=state, filters=_parse_filters(request.query_params),
                                join=join)


@router.post("/projects/{pid}/modules/{key}", status_code=201)
def create_record(pid: str, key: str, body: dict = Body(...), db: Session = Depends(get_db),
                  user: str = Depends(require_role("reviewer"))):
    return mod_engine.create_record(db, key, pid, body, user, _party(pid, db, user))


@router.get("/projects/{pid}/modules/{key}/export.csv")
def export_csv(pid: str, key: str, db: Session = Depends(get_db),
               _: str = Depends(require_role("viewer"))):
    from fastapi.responses import StreamingResponse
    if key not in mod_engine.TABLES:
        raise HTTPException(404, "unknown module")
    # stream page-by-page — a 200k-record module never sits in memory as one string
    return StreamingResponse(mod_engine.iter_csv(db, key, pid), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{key}.csv"'})


@router.get("/projects/{pid}/modules/{key}/import-template.csv")
def import_template(pid: str, key: str, _: str = Depends(require_role("viewer"))):
    """A header-only CSV of the module's importable fields — fill it in and re-upload to bulk-import."""
    from .. import imports
    if key not in mod_engine.TABLES:
        raise HTTPException(404, "unknown module")
    return Response(imports.template_csv(key), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{key}-import-template.csv"'})


@router.post("/projects/{pid}/modules/{key}/import/preview")
async def import_preview(pid: str, key: str, file: UploadFile = File(...),
                         db: Session = Depends(get_db), _: str = Depends(require_role("reviewer"))):
    """Step 1 of a generic Excel/CSV import: parse the sheet, auto-suggest a column->field mapping,
    coerce a sample, and flag unmapped required fields. No records are created."""
    from starlette.concurrency import run_in_threadpool

    from .. import imports
    if key not in mod_engine.TABLES:
        raise HTTPException(404, "unknown module")
    data = await file.read()
    # PERF-1: openpyxl parse off the event loop (a large workbook would block every request)
    return await run_in_threadpool(imports.preview, key, data, file.filename)


@router.post("/projects/{pid}/modules/{key}/import")
async def import_records(pid: str, key: str, file: UploadFile = File(...), mapping: str = Form("{}"),
                         db: Session = Depends(get_db), user: str = Depends(require_role("editor"))):
    """Step 2: import the sheet using a column->field mapping (JSON {source_header: field_name}).
    Validates required fields + coerces types per row; one bad row never aborts the batch."""
    import json

    from starlette.concurrency import run_in_threadpool

    from .. import imports
    if key not in mod_engine.TABLES:
        raise HTTPException(404, "unknown module")
    try:
        m = json.loads(mapping or "{}")
        if not isinstance(m, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "mapping must be a JSON object {source_header: field_name}")
    data = await file.read()
    party = _party(pid, db, user)
    # PERF-1: openpyxl parse + row coercion off the event loop
    res = await run_in_threadpool(imports.do_import, db, key, pid, data, file.filename, m, user, party)
    audit.record(db, action="module.import", actor=user, method="POST",
                 path=f"/projects/{pid}/modules/{key}/import",
                 detail={"module": key, "project_id": pid, "filename": file.filename,
                         "imported": res.get("imported", 0),
                         "error_count": res.get("error_count", 0)})
    db.commit()
    return res


@router.get("/projects/{pid}/modules/{key}/log.pdf")
def module_log(pid: str, key: str, db: Session = Depends(get_db),
               _: str = Depends(require_role("viewer"))):
    """Printable register (log) of every record in a module — the RFI log, submittal log,
    change-order log, etc., all from the same engine."""
    from .. import report
    from ..models import Project
    if key not in mod_engine.TABLES:
        raise HTTPException(404, "unknown module")
    p = db.get(Project, pid)
    pdf = report.module_log_pdf(db, pid, key, p.name if p else pid)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{key}_log.pdf"'})


# NOTE: must precede the /{rid} route so "board" isn't captured as a record id.
@router.get("/projects/{pid}/modules/{key}/board")
def module_board(pid: str, key: str, db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """Records grouped by workflow state — kanban board."""
    return mod_engine.board(db, key, pid)


@router.get("/projects/{pid}/modules/{key}/attachment-counts")
def module_attachment_counts(pid: str, key: str, db: Session = Depends(get_db),
                             _: str = Depends(require_role("viewer"))):
    """Attachment count per record, for a register that needs to know which rows carry a file.

    Registered HERE, with the other literal paths and ABOVE `/{rid}`, deliberately: Starlette
    matches the first route whose regex accepts the path, so this placed after `/{rid}` would be
    swallowed whole -- `rid="attachment-counts"` -- and answer 404 "record not found" for ever.
    `services/api/test_route_shadow.py` exists because four such collisions shipped.
    """
    return mod_engine.attachment_counts(db, key, pid)


@router.get("/projects/{pid}/modules/{key}/{rid}")
def get_record(pid: str, key: str, rid: str, db: Session = Depends(get_db),
               _: str = Depends(require_role("viewer"))):
    from .. import workflow_config
    rec = mod_engine.get_record(db, key, pid, rid)
    # WFE-3: the actions offered must be the ones the ENGINE will honour, or the UI shows a button
    # that 409s. Same effective workflow on both sides.
    mod = workflow_config.effective(mod_engine.get_module(key), pid)
    rec["available_actions"] = mod_engine.available_actions(
        mod, rec["workflow_state"], _party(pid, db, _))
    # COURT-SPLIT — same value, same rule, same effective workflow as the list route and the engine.
    # The detail view rendered its own ball-in-court from the module definition; sending it keeps one
    # computation rather than two that agree until a module adds a transition.
    rec["ball_in_court"] = mod_engine.court_party(mod, rec["workflow_state"])
    if mod.get("workflow_overridden"):
        rec["workflow_overridden"] = True
    return rec


@router.patch("/projects/{pid}/modules/{key}/{rid}")
def update_record(pid: str, key: str, rid: str, data: dict = Body(...),
                  expected_modified_at: str | None = None,
                  db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Partial-update a record. Pass ?expected_modified_at=<the modified_at you loaded> to opt into the
    optimistic lock: a concurrent edit returns 409 (with the current modified_at) instead of a silent
    overwrite."""
    return mod_engine.update_record(db, key, pid, rid, data, user, _party(pid, db, user),
                                    expected_modified_at=expected_modified_at)


@router.delete("/projects/{pid}/modules/{key}/{rid}")
def delete_record(pid: str, key: str, rid: str, db: Session = Depends(get_db),
                  user: str = Depends(require_role("editor"))):
    """Delete a record (editor+). Removes its activity/comments too."""
    res = mod_engine.delete_record(db, key, pid, rid, user, _party(pid, db, user))
    audit.record(db, action=f"module.delete:{key}", actor=user, method="DELETE",
                 path=f"/projects/{pid}/modules/{key}/{rid}", topic_id=rid, detail={"module": key})
    db.commit()  # engine committed the delete; persist the audit row too (get_db doesn't auto-commit)
    return res


@router.get("/projects/{pid}/modules/{key}/{rid}/related")
def related_records(pid: str, key: str, rid: str, db: Session = Depends(get_db),
                    _: str = Depends(require_role("viewer"))):
    """Outgoing references + incoming records that point at this one."""
    return mod_engine.related_records(db, key, pid, rid)


@router.post("/projects/{pid}/modules/{key}/{rid}/revise", status_code=201)
def revise_record(pid: str, key: str, rid: str, db: Session = Depends(get_db),
                  user: str = Depends(require_role("reviewer"))):
    """Create a tracked revision of a record (revisable modules only); re-opens the workflow."""
    return mod_engine.revise(db, key, pid, rid, user, _party(pid, db, user))


@router.post("/projects/{pid}/modules/{key}/{rid}/transition")
def transition(pid: str, key: str, rid: str, action: str = Body(..., embed=True),
               note: str | None = Body(default=None, embed=True),
               db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    res = mod_engine.transition(db, key, pid, rid, action, user, _party(pid, db, user), note)
    # workflow transitions are the contractual state changes (RFI answered, CO approved) — audit them.
    # the engine committed the transition; commit the audit row too (get_db doesn't auto-commit).
    audit.record(db, action=f"module.transition:{key}:{action}", actor=user, method="POST",
                 path=f"/projects/{pid}/modules/{key}/{rid}/transition", topic_id=rid,
                 detail={"module": key, "action": action,
                         "state": res.get("workflow_state") if isinstance(res, dict) else None})
    db.commit()
    return res


@router.post("/projects/{pid}/modules/{key}/{rid}/link")
def link_record(pid: str, key: str, rid: str, target: dict = Body(...),
                db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    return mod_engine.link_record(db, key, pid, rid, target, user, _party(pid, db, user))


@router.post("/projects/{pid}/modules/{key}/{rid}/comments", status_code=201)
def add_comment(pid: str, key: str, rid: str, text: str = Body(..., embed=True),
                db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    return mod_engine.add_comment(db, key, pid, rid, text, user)


@router.post("/projects/{pid}/modules/{key}/{rid}/comments/{cid}/promote", status_code=201)
def promote_comment(pid: str, key: str, rid: str, cid: str, kind: str = Body("rfi", embed=True),
                    db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """R22-ENTITLEMENT ⑤ — promote a review comment into an RFI (or punch item) somebody owns.

    An agency's review comment is the one input that must leave the thread: it has to be assigned,
    tracked and closed. Mints a Topic carrying the comment text, the source record's ref and its
    `element_guids`, and writes a back-link so a second promote 409s rather than minting a duplicate.
    Mirrors `POST /projects/{pid}/drawings/markup/{mid}/promote` rather than inventing a second idiom.
    """
    return mod_engine.promote_comment(db, key, pid, rid, cid, user, kind)


@router.post("/projects/{pid}/modules/{key}/{rid}/assign")
def assign_record(pid: str, key: str, rid: str, assignee: str | None = Body(None, embed=True),
                  db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Set (or clear) the record's assignee — drives the cross-module work queue."""
    return mod_engine.set_assignee(db, key, pid, rid, assignee, user, _party(pid, db, user))


@router.post("/projects/{pid}/modules/{key}/{rid}/elements")
def tag_elements(pid: str, key: str, rid: str, guids: list[str] = Body(..., embed=True),
                 mode: str = Body("add", embed=True), db: Session = Depends(get_db),
                 user: str = Depends(require_role("reviewer"))):
    """Tie model elements (IFC GlobalIds) to a record (mode: add | remove | set). For a schedule
    activity this hard-ties the exact elements it builds, so the 4D scrub is precise (not trade-based)."""
    return mod_engine.set_element_guids(db, key, pid, rid, guids, user, mode)


@router.post("/projects/{pid}/modules/{key}/{rid}/attachments", status_code=201)
async def upload_attachment(pid: str, key: str, rid: str, file: UploadFile = File(...),
                            db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Attach a file to a record (stored in object storage / MinIO)."""
    from starlette.concurrency import run_in_threadpool

    from .. import storage
    # R39-UPLOAD-CAP-APP: stream instead of `await file.read()`. Site photos and marked-up PDFs are
    # the common case here and neither is small. `add_attachment` is synchronous and commits, so the
    # whole call goes to the threadpool rather than iterating chunks on the event loop.
    return await run_in_threadpool(
        lambda: mod_engine.add_attachment(db, key, pid, rid, file.filename or "file",
                                          file.content_type, None, user,
                                          chunks=storage.upload_chunks(file)))


@router.post("/projects/{pid}/modules/{key}/{rid}/attachments/bulk", status_code=201)
async def upload_attachments_bulk(pid: str, key: str, rid: str,
                                  files: list[UploadFile] = File(...),
                                  db: Session = Depends(get_db),
                                  user: str = Depends(require_role("reviewer"))):
    """Attach **many** files at once — the field reality (a super dumps a batch of site photos rather
    than uploading them one by one). Each is stored like a single upload; returns all created + a count."""
    from starlette.concurrency import run_in_threadpool

    from .. import storage
    out = []
    for f in files:
        # Streamed one at a time on purpose: the batch is the reason this route exists, so holding
        # every file of a photo dump in memory at once is precisely what to avoid.
        out.append(await run_in_threadpool(
            lambda f=f: mod_engine.add_attachment(db, key, pid, rid, f.filename or "file",
                                                  f.content_type, None, user,
                                                  chunks=storage.upload_chunks(f))))
    return {"count": len(out), "attachments": out}


@router.get("/projects/{pid}/modules/{key}/bcf/export")
def export_module_bcf(pid: str, key: str, version: str = Query("2.1", pattern="^(2\\.1|3\\.0)$"),
                      db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Export a module's records as a BCF .bcfzip (coordination issues round-trip with Solibri / ACC /
    BIMcollab). Pinned / element-tied records carry a viewpoint (components + camera). `version` = 2.1
    (default) or 3.0."""
    from .. import bcf_io
    # list_records already returns every column BCF needs (title/ref/workflow_state/assignee/data/
    # anchor/element_guids) — the old per-row get_record was a pure N+1 that also pulled
    # comments/timeline/rollups BCF never uses (~12s on an 8k-issue module). One query now.
    cap = 25_000
    recs = mod_engine.list_records(db, key, pid, limit=cap + 1)
    truncated = len(recs) > cap
    if truncated:
        recs = recs[:cap]
        logging.getLogger("aec.bcf").warning(
            "BCF export of %s truncated to %d records (project %s)", key, cap, pid)
    data = bcf_io.export_records_bcfzip(recs, topic_type="Clash" if key == "coordination_issue" else "Issue",
                                        version=version)
    headers = {"Content-Disposition": f'attachment; filename="{key}.bcfzip"'}
    if truncated:
        headers["X-Truncated"] = f"{cap}"
    return Response(data, media_type="application/octet-stream", headers=headers)


@router.post("/projects/{pid}/modules/{key}/bcf/import", status_code=201)
async def import_module_bcf(pid: str, key: str, file: UploadFile = File(...),
                            db: Session = Depends(get_db), user: str = Depends(require_role("reviewer"))):
    """Import a BCF .bcfzip from another BIM tool as records in this module (each topic → a record,
    carrying its pinned components + camera). Returns the count created."""
    from .. import bcf_io
    parsed = bcf_io.parse_records_bcfzip(await file.read())
    party = _party(pid, db, user)
    created = []
    for p in parsed:
        body = {"data": p["data"], "anchor": p.get("anchor"), "element_guids": p.get("element_guids") or []}
        created.append(mod_engine.create_record(db, key, pid, body, user, party)["id"])
    return {"count": len(created), "ids": created}


# NOTE: distinct path from bim.py's /attachments/{id}/download — that route (registered first) serves
# the `Attachment` table, while module-record attachments live in `RecordAttachment`. Sharing the path
# meant bim.py shadowed this handler and returned 404 for every module-record attachment (broken image
# thumbnails in the portal). `inline` disposition so <img> renders it rather than forcing a download.
@router.get("/module-attachments/{att_id}/download")
def download_attachment(att_id: str, request: Request, db: Session = Depends(get_db),
                        user: str = Depends(current_user)):
    # no `pid` in the path, so gate like bim.py's attachment download (require_role needs a path pid,
    # which is why the old shared route 422'd): current_user + the attachment's own project + a valid
    # signed URL. Works for <img> in open mode and supports short-lived signed URLs under RBAC.
    from .bim import _download_allowed
    att, data = mod_engine.get_attachment(db, att_id)
    if not _download_allowed(request, db, getattr(att, "project_id", None), user):
        raise HTTPException(403, "not a member of this attachment's project")
    # SECURITY: only serve INLINE (renders in the browser on the API origin) for a safe raster-image
    # allowlist — thumbnails are the only inline use case. Everything else (text/html, image/svg+xml
    # with embedded <script>, PDFs, arbitrary blobs) is forced to `attachment` so a malicious upload
    # can't execute JS on the API origin against a lured victim's session (stored-XSS). The declared
    # type is also normalized to octet-stream for the download path so `nosniff` fully applies.
    ctype = (att.content_type or "").split(";")[0].strip().lower()
    inline_ok = ctype in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")
    disposition = "inline" if inline_ok else "attachment"
    media = ctype if inline_ok else "application/octet-stream"
    # CORP so an <img> can embed the (image-only) inline path cross-origin: the SPA is COEP-isolated
    # (require-corp, for the viewer's SharedArrayBuffer WASM), which otherwise blocks cross-origin
    # image subresources.
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f'{disposition}; filename="{safe_filename(att.filename)}"',
                             "Cross-Origin-Resource-Policy": "cross-origin",
                             "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "sandbox; default-src 'none'"})


@router.get("/projects/{pid}/modules/{key}/{rid}/pdf")
def record_pdf(pid: str, key: str, rid: str, db: Session = Depends(get_db),
               _: str = Depends(require_role("viewer"))):
    import io

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    mod = mod_engine.get_module(key)
    r = mod_engine.get_record(db, key, pid, rid)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    w, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, f"{mod['name']} — {r['ref']}")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 68, f"Status: {r['workflow_state']}    Party: {r['party_owner'] or '-'}    By: {r['created_by'] or '-'}")
    y = h - 100
    for f in mod.get("fields", []):
        v = r["data"].get(f["name"])
        if v in (None, ""):
            continue
        c.setFont("Helvetica-Bold", 10); c.drawString(40, y, f"{f['label']}:")
        c.setFont("Helvetica", 10)
        for i, line in enumerate(str(v)[:600].split("\n")):
            c.drawString(170, y - i * 13, line[:70])
            y -= 13 if i else 0
        y -= 16
        if y < 80:
            c.showPage(); y = h - 60
    if r.get("activity"):
        c.setFont("Helvetica-Bold", 11); c.drawString(40, y - 6, "Activity"); y -= 22
        c.setFont("Helvetica", 9)
        for a in r["activity"]:
            c.drawString(50, y, f"{(a['ts'] or '')[:16]}  {a['actor'] or ''}  {a['action']}")
            y -= 12
            if y < 60:
                c.showPage(); y = h - 60
    c.showPage(); c.save()
    return Response(buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{r["ref"]}.pdf"'})


@router.get("/projects/{pid}/module-pins")
def module_pins(pid: str, db: Session = Depends(get_db), _: str = Depends(require_role("viewer"))):
    """Every anchored GC record across pinnable modules — for the 3D viewer overlay."""
    return mod_engine.project_pins(db, pid)


@router.get("/projects/{pid}/workflow/{key}")
def get_workflow(pid: str, key: str, db: Session = Depends(get_db),
                 _: str = Depends(require_role("viewer"))):
    """WFE-3 — this project's effective workflow for a module: the shipped transitions, or its own
    override. `overridden` says which you're looking at, and `record_counts` shows where records
    actually sit, because that is what constrains any change you make."""
    from .. import workflow_config
    mod = mod_engine.get_module(key)
    eff = workflow_config.effective(mod, pid)
    return {"module": key, "overridden": bool(eff.get("workflow_overridden")),
            "states": (eff.get("workflow") or {}).get("states") or [],
            "initial": (eff.get("workflow") or {}).get("initial"),
            "transitions": (eff.get("workflow") or {}).get("transitions") or [],
            "shipped_transitions": (mod.get("workflow") or {}).get("transitions") or [],
            "record_counts": mod_engine.state_counts(db, key, pid)}


@router.put("/projects/{pid}/workflow/{key}")
def put_workflow(pid: str, key: str, transitions: list = Body(..., embed=True),
                 db: Session = Depends(get_db), actor: str = Depends(require_role("admin"))):
    """Replace this project's workflow for a module. **Refused** (422) when the override would strand
    records that already exist — a state holding live records with no transition out. Rewiring which
    of the module's *declared* states connect is allowed; inventing new states is not."""
    from .. import audit, workflow_config
    from ..query_dsl import QueryError
    try:
        result = workflow_config.save(db, pid, key, transitions)
    except QueryError as e:
        raise HTTPException(422, str(e)) from None
    audit.record(db, action="workflow.override", actor=actor, method="PUT",
                 path=f"/projects/{pid}/workflow/{key}",
                 detail={"module": key, "transitions": len(result["transitions"])})
    db.commit()
    return {"module": key, "saved": len(result["transitions"]), **result}


@router.delete("/projects/{pid}/workflow/{key}")
def delete_workflow(pid: str, key: str, db: Session = Depends(get_db),
                    actor: str = Depends(require_role("admin"))):
    """Drop the override — back to the shipped workflow."""
    from .. import audit, workflow_config
    removed = workflow_config.clear(pid, key)
    if removed:
        audit.record(db, action="workflow.reset", actor=actor, method="DELETE",
                     path=f"/projects/{pid}/workflow/{key}", detail={"module": key})
        db.commit()
    return {"module": key, "removed": removed, "overridden": False}

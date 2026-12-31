"""GC portal module engine.

Every business process (RFIs, Submittals, PCO Requests, Change Orders, …) is a *module*
described by a single `module.json` and stored in its **own table** (`mod_<key>`), created
automatically. One shared engine renders CRUD and drives a **role-gated workflow state
machine**. Records can be anchored to the model (pins) and linked into chains (the
change-order process). Every transition is written to the record activity timeline.

Implements the patent-described system (provisional 514712205), modernised on FastAPI.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import (
    Float,
    case,
    cast,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session

from . import audit, auth, fin_gov, module_schema, rbac
from .models import EnumOption, RecordActivity, RecordComment, Topic

# the read + workflow-evaluation base is a leaf over the registry (no writes, no cycles); re-exported
# so every existing `modules.list_records` / `.available_actions` / … caller keeps working.
from .modules_query import (  # noqa: F401
    _json_text,
    _transition,
    active_records,
    aggregate,
    available_actions,
    count_records,
    court_party,
    csv_cell,
    list_records,
    resolve_titles,
    state_counts,
    state_counts_all,
    view_filters,
)

# the registry + table foundation is a leaf (imports only db.Base); re-exported so modules.get_module /
# .TABLES / .load_registry etc. keep working.
from .modules_registry import (  # noqa: F401
    MODULES_DIR,
    REGISTRY,
    REVERSE_REFS,
    TABLES,
    _now,
    _table,
    get_module,
    input_fields,
    load_registry,
    reference_fields,
    rollup_fields,
)

# full-text search is a pure leaf (functions take the Table as an arg); this module injects TABLES.
# Re-exported (not all used here): tests and other engines reach them as `modules._pg_document` etc.
from .modules_search import _is_postgres, _pg_document, _pg_tsquery  # noqa: F401
from .modules_search import index_ddl as _index_ddl
from .modules_search import search_filter as _search_filter  # noqa: F401

# --- workflow ---------------------------------------------------------------


# --- CRUD -------------------------------------------------------------------
def _log(db: Session, project_id: str, key: str, rid: str, actor: str,
         party: str | None, action: str, detail: dict | None = None) -> None:
    db.add(RecordActivity(project_id=project_id, module=key, record_id=rid,
                          actor=actor, party=party, action=action, detail=detail))


def _validate_fields(mod: dict, data: dict) -> None:
    missing = [f["name"] for f in mod.get("fields", [])
               if f.get("required") and not data.get(f["name"])]
    if missing:
        raise HTTPException(422, f"missing required field(s): {', '.join(missing)}")


def apply_defaults(mod: dict, data: dict) -> dict:
    """MOD-FIELDATTRS — fill declared defaults on a NEW record, and only where the caller said nothing.

    Create-only, deliberately. Applying a default on update would re-fill a field the user had just
    cleared, making "empty" unreachable and the clearing look like it failed.

    Only fills a key that is ABSENT or empty-string. A caller that sent `0` or `false` meaning "no" has
    expressed an intent, and a default that overrode it would be the config out-voting the user — which
    is the whole risk of defaults: the value is invisible precisely because it looks like something
    somebody chose. Note `0` and `false` survive this because neither equals `""` in Python; if that
    test is ever rewritten as a truthiness check (`if not cur`), **both start being overridden** and a
    deliberate zero silently becomes the default. `test_field_attrs` pins that.

    `""` IS filled, and that is the one case where the create-only scope is doing the work: on a NEW
    record an empty string is a form field nobody typed in, not a value someone cleared. On update the
    function does not run at all, so a cleared field stays cleared.
    """
    for f in mod.get("fields", []):
        d = f.get("default")
        if d is None:
            continue
        cur = data.get(f["name"])
        if cur is None or cur == "":
            data[f["name"]] = _resolve_default(d)
    return data


#: Defaults that are computed rather than literal. Only one so far, and it earns its keep: a daily
#: report, a T&M ticket and a manpower log are all filed for the day they happened, so "today" is a
#: fact about the record. A literal date in config would be wrong the day after it was written.
def _resolve_default(d):
    if d == "@today":
        from .timeutil import utc_today
        return utc_today().isoformat()
    return d


def apply_table_totals(mod: dict, merged: dict) -> dict:
    """MOD-TOTALS — a `table` field with `totals_into` writes its sum into the named numeric field.

    Line items and the number the engines read were two separate facts a user had to keep in
    agreement by hand. `tm.summarize` reads `eticket.labor_total`; the labour rows live in
    `labor_lines`; nothing connected them, so itemising a ticket meant typing the total again and
    every later edit could silently disagree with its own lines.

    Declared rather than inferred. A convention like "`<table>_total`" would be invisible in the
    config and would surprise the first module whose field happens to be named that way, so the table
    says where its sum goes and `validate_module` checks the target exists and is numeric.

    Computed over the MERGED record, not the incoming patch: a PATCH that touches only the lines must
    still update the total, and one that touches only the total must not be able to contradict its
    lines — the lines win, because they are the evidence and the total is the summary.
    """
    for f in mod.get("fields", []):
        if f.get("type") != "table" or not f.get("totals_into"):
            continue
        rows = merged.get(f["name"])
        if not isinstance(rows, list):
            continue                      # legacy free text, or the field was never filled in
        col = f.get("total_column")
        if not col:
            continue
        total = 0.0
        for r in rows:
            if not isinstance(r, dict):
                continue
            try:
                total += float(r.get(col) or 0)
            except (TypeError, ValueError):
                continue                  # a bad cell is already reported by validate_record
        merged[f["totals_into"]] = round(total, 2)
    return merged


def _validate_values(mod: dict, data: dict) -> None:
    """Reject clearly-invalid field values (select outside options, non-numeric numbers) before a
    write — so bad data can't slip into the JSON `data` blob. Partial (present-only) so PATCH works."""
    from . import module_schema
    problems = module_schema.validate_record(mod, data)
    if problems:
        raise HTTPException(422, "; ".join(problems))


def next_counter(db: Session, project_id: str, counter_key: str,
                 seed: Callable[[], int] = lambda: 0) -> int:
    """Atomically allocate the next integer from the per-(project, `counter_key`) `ref_counters` row.

    Extracted from `_next_ref` in PAY-APP so that anything needing a per-project sequence uses this
    primitive instead of growing its own. The one that prompted it was a pay application's number,
    which had been `1 + len(records)` — the COUNT(*) scheme `RefCounter`'s own docstring says it
    exists to replace, reintroduced on a money register a year later. *A retired scheme is not gone
    while the primitive that replaced it is private to its first caller.*

    `seed` is a CALLABLE on purpose. It is consulted ONLY when the counter row does not exist yet,
    so the ordinary path stays a single atomic UPDATE and no caller pays for a COUNT it will not
    use — which is what a plain `int` parameter would have cost on every allocation.

    `counter_key` is the module key for refs. Any other caller must pass a key no module can hold:
    module keys are directory names under `services/api/modules/` (139 of them), so a ':' is
    unavailable to them and is what the non-module keys use.
    """
    from sqlalchemy import update as sa_update
    from sqlalchemy.exc import IntegrityError

    from .models import RefCounter

    # The increment is a single atomic `UPDATE … SET n = n + 1 … RETURNING n`. This replaced a
    # read-modify-write under `with_for_update()`, which was correct on exactly one backend:
    # Postgres honours the row lock, but **SQLite treats FOR UPDATE as a no-op**, so two threads
    # both read n=1, both wrote n=2, and both minted "RFI-002" — measured, not theorised;
    # test_race_conditions caught it with four concurrent creates the first time it ran. A lock the
    # backend ignores is worse than no lock, because the code reads as protected. The atomic UPDATE
    # is serialised by the write path itself on both backends, so there is nothing left to ignore.
    for _ in range(2):
        n = db.execute(
            sa_update(RefCounter)
            .where(RefCounter.project_id == project_id, RefCounter.module == counter_key)
            .values(n=RefCounter.n + 1)
            .returning(RefCounter.n)
        ).scalar()
        if n is not None:
            return n

        # No counter row yet — seed it. SEEDING is the one moment no row-level mechanism can
        # protect (there is no row), so two concurrent FIRST creates can both get here; the
        # composite PK refuses the second, which used to surface as a 500 on an ordinary create.
        # The refusal is the database working — the bug was treating it as a crash. It runs in a
        # SAVEPOINT so the loser's refusal stays local (the same pattern, for the same reason, as
        # `rbac.consume_stepup`), and the loser simply loops back into the atomic increment against
        # the winner's row.
        try:
            with db.begin_nested():
                db.add(RefCounter(project_id=project_id, module=counter_key, n=seed()))
        except IntegrityError:
            pass                                    # another writer seeded first — use their row
    raise RuntimeError("ref counter neither existed nor could be seeded")   # unreachable


def raise_counter(db: Session, project_id: str, counter_key: str, at_least: int,
                  seed: Callable[[], int] = lambda: 0) -> None:
    """Raise the counter to at least `at_least`, so a number chosen EXPLICITLY by a caller cannot be
    handed out again later by `next_counter`.

    An allocator and an explicit choice draw from the same namespace, and only the allocator was
    moving the mark: create application 1, then an explicit 7, and the next allocation was 2 — not a
    duplicate yet, which is what makes it easy to miss. The collision arrives later, when the counter
    climbs back to 7 and names an application that already exists. *An off-by-one you can see is
    safer than a collision you have to wait for.*

    `case` rather than `GREATEST`/`MAX`: Postgres spells the scalar maximum `GREATEST` while SQLite
    has no such function, and SQLite's `MAX` is the aggregate — so the portable atomic form is a
    single `UPDATE ... SET n = CASE WHEN n < :v THEN :v ELSE n END`.
    """
    from sqlalchemy import update as sa_update
    from sqlalchemy.exc import IntegrityError

    from .models import RefCounter

    for _ in range(2):
        n = db.execute(
            sa_update(RefCounter)
            .where(RefCounter.project_id == project_id, RefCounter.module == counter_key)
            .values(n=case((RefCounter.n < at_least, at_least), else_=RefCounter.n))
            .returning(RefCounter.n)
        ).scalar()
        if n is not None:
            return
        try:                                        # same seed-once-then-retry shape as next_counter
            with db.begin_nested():
                db.add(RefCounter(project_id=project_id, module=counter_key,
                                  n=max(seed(), at_least)))
        except IntegrityError:
            pass                                    # another writer seeded first — raise theirs
    raise RuntimeError("ref counter neither existed nor could be seeded")   # unreachable


def _next_ref(db: Session, key: str, project_id: str, mod: dict) -> str:
    """The human ref (RFI-001, …), allocated from the shared atomic counter above. On first use the
    counter seeds from the current row count so existing data keeps its sequence."""
    n = next_counter(db, project_id, key,
                     lambda: db.execute(select(func.count()).select_from(TABLES[key])
                                        .where(TABLES[key].c.project_id == project_id)).scalar() or 0)
    return f"{mod.get('ref_prefix', key.upper())}-{n:03d}"


def create_record(db: Session, key: str, project_id: str, body: dict, actor: str,
                  party: str | None, *, commit: bool = True) -> dict:
    """Validate + insert one module record (and its audit-log row). `commit=False` lets a seed loop
    batch many creates into ONE transaction instead of a commit per record (the generate-massing
    seeds were issuing ~20-40 commits per request) — the caller then owns the final ``db.commit()``,
    and a mid-loop failure rolls the whole seed back atomically. Refs stay sequential either way:
    ``_next_ref`` reads through the session, which sees the uncommitted rows."""
    mod = get_module(key)
    t = TABLES[key]
    data = body.get("data", {})
    title_field = mod.get("title_field") or (mod["fields"][0]["name"] if mod.get("fields") else None)
    # `subject` is a universal title alias: modules name their title field differently
    # (title/name/number/system); if it's absent but `subject` was supplied, fill it — so callers,
    # scripts and integrations don't have to special-case each module's field name.
    if title_field and title_field != "subject" and not data.get(title_field) and data.get("subject"):
        data[title_field] = data["subject"]
    apply_defaults(mod, data)            # MOD-FIELDATTRS: before the required check, so a defaulted
                                         # field satisfies `required` rather than failing it
    _validate_fields(mod, data)
    _validate_values(mod, data)
    apply_table_totals(mod, data)        # MOD-TOTALS: line items drive the total the engines read
    if (why := fin_gov.locked_reason(key, project_id, data)):     # FIN-GOV period lock
        raise HTTPException(409, why)
    rid = str(uuid.uuid4())
    row = {
        "id": rid, "project_id": project_id,
        "ref": _next_ref(db, key, project_id, mod),
        "title": data.get(title_field) if title_field else None,
        "workflow_state": mod.get("workflow", {}).get("initial", "open"),
        "party_owner": party, "assignee": body.get("assignee"),
        "created_by": actor, "created_at": _now(), "modified_at": _now(),
        # MOD-GUID: the union of what the caller anchored and what the record's own GlobalId fields
        # name, so the canonical column can never be a subset of the record's own data.
        #
        # **`or None` on both, for the reason `revise()` gives below -- and this site is where the
        # empty values actually came from.** `e4a7c2b81f60` said two write sites here had been
        # normalised in PR #492 "so no new rows carry them"; `revise()` was one, and THIS WAS NOT.
        # Measured through the route: `POST` with `anchor: {}, element_guids: []` stored exactly
        # that. So the backfill was cleaning up behind a source that kept refilling, and PIN-ANCHOR
        # made it permanent rather than legacy -- a `{}` anchor on a register is now a pin CANDIDATE
        # that fails the exact test, so `pin_total` overstates for as long as the row exists.
        # *A sweep is only a backfill if the source has actually stopped.*
        #
        # The old `or body.get("element_guids")` fallback could only ever restore a falsy value:
        # when the union is empty the body's list was empty or None to begin with. Blank GUIDs are
        # filtered for the same reason -- `[""]` is non-NULL, and `pin_fields` rejects it.
        "anchor": body.get("anchor") or None,
        "element_guids": sorted({g for g in (*(body.get("element_guids") or []),
                                             *module_schema.guids_from_fields(data)) if g}) or None,
        "links": body.get("links") or [], "data": data,
        # R41-SCHEMA-STALE: record the shape these values were validated against, so a later
        # rename/removal/retype is a fact about this row rather than a guess at read time.
        "schema_version": module_schema.schema_stamp(mod),
    }
    db.execute(insert(t).values(**row))
    _log(db, project_id, key, rid, actor, party, "create", {"ref": row["ref"]})
    if commit:
        db.commit()
    return get_record(db, key, project_id, rid)


def revise(db: Session, key: str, project_id: str, rid: str, actor: str, party: str | None) -> dict:
    """Create a tracked revision of a record (e.g. reissue a closed RFI). The revision copies
    the source's data, carries a `<ref>.N` ref, re-opens the workflow, and links back via
    data.revises; the source is marked data.superseded_by. Revision metadata lives in the data
    JSON (no schema migration). Only for modules with `revisable: true`."""
    mod = get_module(key)
    if not mod.get("revisable"):
        raise HTTPException(400, f"{key} records are not revisable")
    t = TABLES[key]
    src = get_record(db, key, project_id, rid)          # 404 if missing
    if (src.get("data") or {}).get("superseded_by"):
        raise HTTPException(409, "record already revised")
    base = src["ref"].split(".")[0]
    rev_n = int((src.get("data") or {}).get("revision") or 0) + 1
    roll = {f["name"] for f in rollup_fields(mod)}
    data = {k: v for k, v in (src.get("data") or {}).items()
            if k not in roll and k not in ("revises", "superseded_by", "revision")}
    data["revision"] = rev_n
    data["revises"] = rid
    new_id = str(uuid.uuid4())
    db.execute(insert(t).values(
        id=new_id, project_id=project_id, ref=f"{base}.{rev_n}", title=src.get("title"),
        workflow_state=mod.get("workflow", {}).get("initial", "open"),
        party_owner=party, assignee=src.get("assignee"), created_by=actor,
        # `or None`: an empty `{}` / `[]` is not a pin but IS non-NULL, so it passes the SQL
        # candidate predicate in `pins._topic_pin_where` and then gets dropped in Python —
        # spending the overlay's budget on a row that draws nothing. Normalise at the source
        # rather than teaching every reader to distinguish empty from absent.
        created_at=_now(), modified_at=_now(), anchor=src.get("anchor") or None,
        element_guids=src.get("element_guids") or None, links=[], data=data,
        # a revision is a NEW record written now, so it carries today's shape — not the source's.
        schema_version=module_schema.schema_stamp(mod)))
    def supersede(rec):
        # Re-checked against the row the swap is about to happen on, NOT against the `src` read at
        # the top of this function. Two concurrent revises both passed that check, both minted a
        # revision row, and the second supersede write erased the first's `superseded_by` -- leaving
        # two live revisions of one record, each believing it is the only one, and only one of them
        # findable from the source. The CAS refuses the second.
        if (rec.get("data") or {}).get("superseded_by"):
            raise HTTPException(409, "record already revised")
        return {"data": {**(rec.get("data") or {}), "superseded_by": new_id}}

    # RMW-SWEEP, and `retries=1` is load-bearing rather than cautious: `base`, `rev_n` and the copied
    # `data` above are all derived from the row read at the top, so a retry would insert a revision
    # numbered from a row that has since moved. A 409 telling the caller to re-read is both the
    # honest answer and the smaller change; the rollback discards the INSERT with it.
    _cas_row_edit(db, t, key, project_id, rid, supersede, "revising", retries=1)
    _log(db, project_id, key, new_id, actor, party, "revise", {"revises": src["ref"], "revision": rev_n})
    _log(db, project_id, key, rid, actor, party, "superseded", {"by": f"{base}.{rev_n}"})
    db.commit()
    return get_record(db, key, project_id, new_id)


def fts_index_ddl(key: str) -> str:
    """CREATE INDEX DDL for a module's FTS GIN index — injects the `TABLES` registry into the pure
    `modules_search.index_ddl`, preserving the old `fts_index_ddl(key)` signature its callers/tests use."""
    return _index_ddl(key, TABLES[key])


def ensure_fts_indexes(engine) -> None:
    """Postgres-only: create the GIN index behind list_records()'s `@@` search for every module — so
    full-text search is index-backed instead of a per-row seq scan recomputing to_tsvector (brutal at
    100k+ records). No-op on SQLite (dev/CI use the LIKE fallback). Idempotent (CREATE INDEX IF NOT EXISTS)."""
    if engine.dialect.name != "postgresql":
        return
    import logging

    from sqlalchemy import text
    log = logging.getLogger("aec_api.modules")
    for key in TABLES:
        try:
            with engine.begin() as conn:
                conn.execute(text(fts_index_ddl(key)))
        except Exception:            # noqa: BLE001 — an index backfill must never block startup
            log.warning("FTS GIN index for module %r could not be created", key)


def view_alerts(db: Session, project_id: str, user: str) -> list[dict]:
    """Saved-search alerts: for each view this user can read, the total matches + how many are NEW
    since **they** last opened it (a never-opened view counts all matches as new). Powers the 🔔 feed.

    Covers the user's own views AND every `project`-scoped view in the project, each counted from the
    viewer's own last visit via `SavedViewSeen`. Until v0.3.1109 this filtered on `SavedView.user`
    alone, so a shared view alerted nobody but its author — sharing shipped for reading and stopped at
    the feed. The reason it stopped is recorded on the model: `saved_views.last_seen_at` was one
    column on one row, so a second person's "new since" would have been computed from the AUTHOR's
    last visit, which is the same confidently-wrong number the filter miscount produced one layer
    down. The per-viewer table is what makes this safe rather than merely possible.

    `mine` distinguishes a user's own views from views shared with them, because a feed that mixes
    them silently makes "why am I being told about this?" unanswerable.
    """
    from .models import SavedView, SavedViewSeen
    views = db.query(SavedView).filter(
        SavedView.project_id == project_id,
        or_(SavedView.user == user, SavedView.scope == "project"),
    ).order_by(SavedView.created_at).all()
    # One query for every seen-row this user has on these views, rather than one per view.
    seen: dict[str, datetime] = {}
    if views:
        for row in db.query(SavedViewSeen).filter(
                SavedViewSeen.user == user,
                SavedViewSeen.view_id.in_([v.id for v in views])).all():
            seen[row.view_id] = row.last_seen_at
    out = []
    for v in views:
        cfg = v.config or {}
        state, q = cfg.get("state"), cfg.get("q")
        # R22-REPORT-BUILDER item 3 — THE FILTERS COUNT TOO, and until now they did not.
        #
        # `count_records` has taken `filters` since MOD-FILTER, and its docstring names this caller:
        # *"a count that ignores a filter the list applied reports a total the page cannot account
        # for, and a total is exactly the number a user trusts without checking."* The parameter was
        # built for saved-view alerts and the saved-view alert path never passed it.
        #
        # Measured on two RFIs differing by one declared field, with a view saved as
        # `{"filters": [["discipline","eq","Structural"]]}` — which the write route accepted, because
        # nothing validated a config: **the feed said 2 and the view showed 1.** A notification that
        # over-counts trains people to stop opening it, and it is the same confident-wrong-number
        # shape `aggregate` refuses `sum` over text to avoid.
        #
        # The shipped web register only ever saved `{q, state, sort}`, so no browser produced this —
        # but the API accepted filters from anything else, and item 3's schema now *invites* them.
        # Fixing the count is what makes storing them safe.
        # `ValueError` — the stored `filters` are not readable at all. `HTTPException` — they are
        # readable but name a field this module no longer declares, which `_apply_filters` refuses
        # at count time. Both mean the same thing to a reader of the feed: this view's number cannot
        # be computed, so it must not be guessed.
        try:
            filters = view_filters(cfg)
            if filters:
                count_records(db, v.module, project_id, filters=filters)
        except (ValueError, HTTPException):
            filters = None
        if filters is None:
            # Uncountable rather than counted wrong: a view whose stored config cannot be read is
            # reported with `total: None` and a reason, so the UI can say "this view needs re-saving"
            # instead of showing a number that describes different rows than the view does.
            out.append({"id": v.id, "name": v.name, "module": v.module,
                        "total": None, "new": None, "config": cfg,
                        "scope": v.scope, "owner": v.user, "mine": v.user == user,
                        "error": "saved before view configs were validated; re-save to enable alerts"})
            continue
        total = count_records(db, v.module, project_id, state=state, q=q, filters=filters)
        # THIS viewer's last visit, not the view's. A view nobody has opened counts everything as new,
        # which is right for each reader independently: a shared view is new to me the first time I
        # see it however long its author has had it.
        mine_seen = seen.get(v.id)
        new = count_records(db, v.module, project_id, state=state, q=q, since=mine_seen,
                            filters=filters) if mine_seen else total
        out.append({"id": v.id, "name": v.name, "module": v.module, "total": total, "new": new,
                    "config": cfg, "scope": v.scope, "owner": v.user, "mine": v.user == user,
                    "last_seen_at": mine_seen.isoformat() if mine_seen else None})
    return out


#: How far back the comment thread walks a revision chain. Revisions are shallow in practice
#: (a submittal at rev 5 is unusual), so this is a loop guard rather than a policy: `data.revises`
#: is caller-writable JSON, and a cycle there would otherwise spin `get_record` forever.
_REVISION_WALK_MAX = 32


def _revision_ancestry(db: Session, key: str, project_id: str, rid: str) -> list[tuple[str, str]]:
    """`(id, ref)` of every earlier revision of `rid`, oldest first.

    `revise()` writes a NEW record and links it to its source by `data.revises`, so anything keyed
    by `record_id` — comments, above — stops at the revision in hand. Walking the chain is what lets
    a resubmittal show the review that asked for it.
    """
    t = TABLES[key]
    out: list[tuple[str, str]] = []
    seen = {rid}
    cur = rid
    for _ in range(_REVISION_WALK_MAX):
        row = db.execute(select(t.c.data, t.c.ref).where(
            t.c.id == cur, t.c.project_id == project_id)).first()
        if not row:
            break
        prev = ((row._mapping["data"] or {}) or {}).get("revises")
        if not prev or prev in seen:            # unlinked, or a cycle in caller-written JSON
            break
        seen.add(prev)
        prow = db.execute(select(t.c.ref).where(
            t.c.id == prev, t.c.project_id == project_id)).first()
        if not prow:                            # source deleted; the chain simply ends
            break
        out.append((prev, prow._mapping["ref"]))
        cur = prev
    out.reverse()
    return out


def get_record(db: Session, key: str, project_id: str, rid: str) -> dict:
    t = TABLES[key]
    r = db.execute(select(t).where(t.c.id == rid, t.c.project_id == project_id)).first()
    if not r:
        raise HTTPException(404, "record not found")
    rec = dict(r._mapping)
    rec["activity"] = [
        {"ts": a.ts.isoformat() if a.ts else None, "actor": a.actor, "party": a.party,
         "action": a.action, "detail": a.detail}
        for a in db.query(RecordActivity).filter(
            RecordActivity.module == key, RecordActivity.record_id == rid)
        .order_by(RecordActivity.ts).all()
    ]
    # R22-ENTITLEMENT ④ — the thread spans the REVISION CHAIN, not just this record.
    #
    # `revise()` writes a new record with a new id, so comments keyed by `record_id` stayed behind:
    # a reviewer who returned SUB-001 "Revise & Resubmit — anchor spacing does not match detail
    # 5/A-501" opened SUB-001.1 and saw an empty list, with no way to check whether the resubmittal
    # addressed anything. Fifteen modules are `revisable`, so the same held for every reissued RFI.
    #
    # Inherited comments are LABELLED rather than merged flat. A comment written against rev 0 is
    # evidence about rev 0; showing it as though it were written about the revision in hand would be
    # a confident wrong answer — worse than the omission, because it reads as current.
    ancestry = _revision_ancestry(db, key, project_id, rid)
    ref_by_id = dict(ancestry)
    ids = [aid for aid, _ in ancestry] + [rid]
    rec["comments"] = sorted(
        ({"id": cm.id, "author": cm.author, "text": cm.text,
          "created_at": cm.created_at.isoformat() if cm.created_at else None,
          # R22-ENTITLEMENT ⑤: present ONLY when promoted, so a caller cannot read `None` as "not
          # yet" on a build that predates the column. `id` is exposed for the same reason promotion
          # needs it — a comment nobody can address is a comment nobody can act on.
          **({"topic_id": cm.topic_id} if cm.topic_id else {}),
          **({"inherited": True, "on_ref": ref_by_id[cm.record_id]}
             if cm.record_id != rid else {})}
         for cm in db.query(RecordComment).filter(
             RecordComment.module == key, RecordComment.record_id.in_(ids)).all()),
        key=lambda cm: (cm["created_at"] or ""))
    rec["attachments"] = list_attachments(db, key, project_id, rid)
    # resolve reference fields to a clickable brief {module, id, ref, title}
    mod = get_module(key)
    data = rec.get("data") or {}
    refs: dict[str, dict] = {}
    for f in reference_fields(mod):
        tid = data.get(f["name"])
        if tid:
            b = _brief(db, f["module"], project_id, tid)
            if b:
                refs[f["name"]] = b
    rec["data_refs"] = refs
    # R41-SCHEMA-STALE: does this record's payload still mean what the current schema says it means?
    # Reported on every read rather than only when wrong, so a caller can tell "checked and fine"
    # from "not checked" — a key that appears only on failure is indistinguishable from a key the
    # server forgot to send, which is the shape of bug this whole item is about.
    rec["schema"] = module_schema.schema_status(mod, rec.get("schema_version"), data)
    # revision chain (revisable modules): prior/next revision briefs + this record's number
    if data.get("revision") or data.get("revises") or data.get("superseded_by"):
        rec["revision"] = {
            "number": data.get("revision", 0),
            "revises": _brief(db, key, project_id, data["revises"]) if data.get("revises") else None,
            "superseded_by": _brief(db, key, project_id, data["superseded_by"]) if data.get("superseded_by") else None,
        }
    # computed rollup fields: aggregate a numeric field across incoming related records
    rolls = rollup_fields(mod)
    if rolls:
        for f in rolls:
            rec.setdefault("data", {})[f["name"]] = _rollup(db, key, project_id, rid, f)
    return rec


def sum_field(db: Session, key: str, project_id: str, field: str,
              states: list[str] | None = None,
              exclude_states: list[str] | None = None) -> float:
    """SQL `SUM` of a numeric JSON field across a project's records — no full-table load into Python.
    Portable: casts the Postgres `->>` text to float; SQLite `json_extract` is already numeric. NULL /
    missing values are skipped by SUM. Optional `states` narrows to those workflow states;
    `exclude_states` drops them (NULL states are kept, matching a Python `not in` check). Use for
    aggregate-only reads (e.g. billed-to-date, open trade AP) instead of
    `list_records(limit=100000)` + a Python sum."""
    if key not in TABLES:
        return 0.0
    t = TABLES[key]
    col = _json_text(db, t.c.data, field)
    expr = func.sum(cast(col, Float)) if _is_postgres(db) else func.sum(col)
    stmt = select(expr).where(t.c.project_id == project_id)
    if states:
        stmt = stmt.where(t.c.workflow_state.in_(states))
    if exclude_states:
        stmt = stmt.where(or_(t.c.workflow_state.is_(None),
                              t.c.workflow_state.notin_(exclude_states)))
    val = db.execute(stmt).scalar()
    return float(val or 0.0)


def count_field_in(db: Session, key: str, project_id: str, field: str, values: list[str]) -> int:
    """SQL `COUNT` of a project's records whose JSON `field` is one of `values` — the classification
    tallies (e.g. OSHA-recordable incidents) without materializing every row into Python."""
    if key not in TABLES or not values:
        return 0
    t = TABLES[key]
    col = _json_text(db, t.c.data, field)
    val = db.execute(select(func.count()).where(t.c.project_id == project_id,
                                                col.in_(values))).scalar()
    return int(val or 0)


def find_id_by_field(db: Session, key: str, project_id: str, field: str, value: str) -> str | None:
    """Id of the first record whose JSON `field` (or the title column) equals `value`
    case-insensitively — one SQL probe selecting only the id column, instead of materializing full
    rows into Python to search (the previous name→id resolutions scanned the table per lookup)."""
    if key not in TABLES or not value:
        return None
    t = TABLES[key]
    want = str(value).strip().lower()
    col = _json_text(db, t.c.data, field)
    return db.execute(
        select(t.c.id).where(t.c.project_id == project_id,
                             or_(func.lower(func.trim(col)) == want,
                                 func.lower(func.trim(t.c.title)) == want))
        .limit(1)).scalar()


def _rollup(db: Session, key: str, project_id: str, rid: str, f: dict) -> float | int:
    """Aggregate f['source_field'] over incoming records of f['source_module'] that point here."""
    src_key, field = f.get("source_module"), f.get("source_field")
    if not src_key or src_key not in TABLES:
        return 0
    # which reference field in the source module points at *this* module
    ref_field = next((fn for (sk, fn, _) in REVERSE_REFS.get(key, []) if sk == src_key), None)
    if not ref_field:
        return 0
    t = TABLES[src_key]
    # filter the reference match in SQL (JSON extraction) so only the matching rows are fetched — the
    # source table is no longer fully scanned + shipped to Python on every get_record/rollup.
    total, count = 0.0, 0
    for r in db.execute(select(t.c.data).where(t.c.project_id == project_id,
                                               _json_text(db, t.c.data, ref_field) == rid)):
        d = r._mapping["data"] or {}
        count += 1
        try:
            total += float(d.get(field) or 0)
        except (TypeError, ValueError):
            pass
    op = f.get("op", "sum")
    if op == "count":
        return count
    if op == "avg":
        return round(total / count, 2) if count else 0
    return round(total, 2)


def set_assignee(db: Session, key: str, project_id: str, rid: str, assignee: str | None,
                 actor: str, party: str | None) -> dict:
    t = TABLES[key]
    rec = get_record(db, key, project_id, rid)  # 404 if missing
    # Not a compare-and-swap -- `assignee` is the caller's whole intent, derived from nothing this
    # function read, so there is no update to lose. It still stamps through `_next_stamp`, because
    # the token it advances is the one OTHER writers swap on.
    db.execute(update(t).where(t.c.id == rid, t.c.project_id == project_id)
               .values(assignee=assignee, modified_at=_next_stamp(rec.get("modified_at"))))
    _log(db, project_id, key, rid, actor, party, "assign", {"assignee": assignee})
    db.commit()
    return get_record(db, key, project_id, rid)


#: How many times a row edit re-reads and retries after losing a race. Small on purpose: a contested
#: row resolves in one or two rounds, and an unbounded loop turns a hot row into a spin.
_CAS_RETRIES = 4


def _next_stamp(prev) -> datetime:
    """The next `modified_at` for a register row: now, but STRICTLY LATER than what was there.

    Raised in review on PR #552, and it is the difference between a token and a lock that looks like
    one. `_now()` has microsecond resolution and nothing guarantees the clock advanced since the
    previous write -- two writes inside one microsecond, or an NTP step backwards, and the new
    `modified_at` EQUALS the old one. A concurrent writer still holding that pre-image then matches
    the CAS predicate and overwrites the winner: the swap succeeded and protected nothing.

    Rare is not the same as impossible, and a concurrency control that is correct except under
    contention is wrong exactly where it is load-bearing. One microsecond of nudge is invisible to
    every reader of this column and makes the value monotonic per row, which is all the predicate
    needs.

    **Every register-row writer uses this, not `_now()` directly** -- `_cas_row_edit`, `set_assignee`
    and `transition`. A single writer stamping with a bare `_now()` would reopen the hole for all
    of them, because the collision that matters is between ANY two writes to one row, not between
    two that happen to share a code path. `test_rmw_sweep.py` asserts the population rather than
    trusting this paragraph.
    """
    now = _now()
    if isinstance(prev, datetime):
        if prev.tzinfo is None:                 # SQLite hands back naive datetimes
            prev = prev.replace(tzinfo=timezone.utc)
        if now <= prev:
            return prev + timedelta(microseconds=1)
    return now


def _cas_row_edit(db: Session, t, key: str, project_id: str, rid: str,
                  recompute, what: str, *, retries: int = _CAS_RETRIES):
    """Apply a READ-MODIFY-WRITE edit to a record row, safely.

    RMW-SWEEP. `transition` was one instance of a class, not a one-off. Four more sat on the register
    row: `set_element_guids`, `link_record`, `update_record` and `revise` each read a column, derived
    a new value FROM what they read, and wrote it back under `where(id == rid)` — so two concurrent
    callers both read the old value and the second write erased the first. Reproduced, not theorised:
    two `add` calls on `["GUID-A"]` left `["GUID-A", "GUID-C"]` and GUID-B was gone, with BOTH callers
    given a success. *A lost update that refuses one caller is nearly fixed; one that tells both they
    succeeded has to be found twice* — the same severity inversion the seeding sweep recorded, where a
    primary key refuses the loser but a non-unique index refuses nothing.

    The swap is on `modified_at`, NOT on the column being edited. `element_guids` is a `JSON` column
    and JSON equality is not comparable the same way across backends — the sort of mechanism that
    works on the one you tested and silently matches nothing on the other, which is the trap
    `next_counter` documents for `FOR UPDATE`. `modified_at` is a plain timestamp on both, and it is
    already this codebase's concurrency token: `update_record`'s `expected_modified_at` lock compares
    exactly this value. **Every writer of a register row sets it** — asserted in
    `test_rmw_sweep.py` rather than assumed, because the dynamic register table declares
    `modified_at` with no `onupdate=`, so the coverage is a property of the call sites and not of the
    schema. One writer that forgot it would make this predicate match a row somebody else had just
    changed, which is the failure mode of a lock that looks present.

    **It RETRIES rather than refusing, and the difference is deliberate.** A lost `transition` race
    means the action is genuinely no longer available, so a 409 is the honest answer. "Add GUID-C" is
    still the caller's intent after somebody else adds GUID-B — it is recomputable from a fresh read,
    so re-reading and re-applying gives the user what they asked for instead of an error they would
    only answer by retrying by hand.

    **`retries` MUST be 1 when the caller does not own the transaction** (`update_record(commit=False)`
    is the only such caller today). Retrying rolls back, and a rollback inside a multi-row edit would
    discard the rows the caller staged *before* this call and then report success for the one row it
    did land — a partial edit, reported as whole, which is the very shape of bug this function exists
    to remove. Refusing instead lets the 409 abort the caller's whole edit, which is what it wants.

    `recompute(rec)` is handed the row as just read and returns the `values()` dict for the update. It
    may also RAISE, and two callers rely on that: `revise` re-checks "already revised" there and
    `update_record` re-checks the period lock and the opt-in `expected_modified_at`, each against the
    row the swap is about to happen on rather than against an earlier read. **Returns the record as it
    was read in the winning round — the PRE-image, not the result**; a caller that needs the
    post-image re-reads after committing.
    Raises 409 only if the row stays contested for `retries` rounds.
    """
    for _ in range(retries):
        rec = get_record(db, key, project_id, rid)           # 404s if missing
        vals = recompute(rec)
        stamp = rec.get("modified_at")
        vals["modified_at"] = _next_stamp(stamp)
        res = db.execute(update(t).where(t.c.id == rid, t.c.project_id == project_id,
                                         t.c.modified_at == stamp).values(**vals))
        if res.rowcount == 1:
            return rec
        # Someone else wrote between our read and our write. Discard the attempt and recompute
        # against what they left, rather than overwriting it with a value derived from a stale read.
        # The rollback is also what releases the write transaction the zero-row UPDATE opened --
        # without it the next read deadlocks against our own session on SQLite.
        db.rollback()
    raise HTTPException(409, f"{what} on this record kept losing to concurrent edits; try again")


def set_element_guids(db: Session, key: str, project_id: str, rid: str, guids: list[str],
                      actor: str, mode: str = "add") -> dict:
    """Tie model elements (IFC GlobalIds) to a record. `mode`: add | remove | set. Used to hard-tie
    a schedule activity to the exact elements it builds (so the 4D scrub is precise, not trade-based)."""
    t = TABLES[key]
    incoming = {g for g in guids if g}
    final: list[str] = []

    def recompute(rec):
        nonlocal final
        cur = set(rec.get("element_guids") or [])
        final = sorted(cur | incoming if mode == "add"
                       else cur - incoming if mode == "remove" else incoming)
        # `or None` for the same reason as the revision copier above: untagging every element must
        # leave NULL, not `[]`, or the row stays a pin candidate that resolves to no pin.
        return {"element_guids": final or None}

    # RMW-SWEEP: the union/difference is derived from what we just read, so the write has to swap on
    # that read. Before this it was `where(id == rid)` alone and a concurrent `add` silently erased
    # the other caller's tag -- on the IFC GlobalId tie, which is what the 4D scrub selects on.
    _cas_row_edit(db, t, key, project_id, rid, recompute, "tagging elements")
    _log(db, project_id, key, rid, actor, None, "tag-elements", {"count": len(final), "mode": mode})
    db.commit()
    return {"element_guids": final, "count": len(final)}


# --- attachments (bytes live in storage/MinIO) ------------------------------
def add_attachment(db: Session, key: str, project_id: str, rid: str, filename: str,
                   content_type: str | None, data: bytes | None, actor: str, *,
                   chunks=None) -> dict:
    """Attach a file to a record.

    R39-UPLOAD-CAP-APP. Same widening as `docmanager.upload`: pass EITHER `data` (bytes in hand) or
    `chunks` (an iterable from `storage.upload_chunks`), never both and never neither. The routes
    pass `chunks` — Starlette has already spooled the upload to disk, so `await file.read()` was
    copying a file that existed.

    `size` is `put_stream`'s return value on the streaming path — the count actually WRITTEN — so
    the row cannot record a size the stored object does not have. It is used twice below (the row and
    the response) and both now read the same variable rather than re-deriving it.
    """
    from . import serving, storage
    from .models import RecordAttachment

    if (data is None) == (chunks is None):
        raise ValueError("pass exactly one of `data` or `chunks`")
    get_record(db, key, project_id, rid)  # 404 if missing
    # The multipart filename is attacker-controlled and is BOTH persisted for display and spliced
    # into the storage key. `storage.validate_key` already refuses `..`/absolute/NUL keys; this
    # normalises the value that gets stored and rendered back to other users. Escaping stays the
    # renderer's job -- an XSS fixed by input filtering stays fixed only until the next sink.
    filename = serving.stored_filename(filename)
    aid = str(uuid.uuid4())
    skey = f"records/{project_id}/{key}/{rid}/{aid}_{filename}"
    if chunks is not None:
        size = storage.put_stream(skey, chunks)
    else:
        storage.put(skey, data)
        size = len(data)
    att = RecordAttachment(id=aid, project_id=project_id, module=key, record_id=rid,
                           filename=filename, content_type=content_type, size=size,
                           storage_key=skey, uploaded_by=actor)
    db.add(att)
    _log(db, project_id, key, rid, actor, None, "attach", {"filename": filename})
    db.commit()
    return {"id": aid, "filename": filename, "size": size, "content_type": content_type}


def list_attachments(db: Session, key: str, project_id: str, rid: str) -> list[dict]:
    from .models import RecordAttachment
    # project_id predicate is defense-in-depth: record ids are UUIDs today, but a cross-project row
    # must never surface even if an id is ever reused or a non-UUID id is introduced.
    return [{"id": a.id, "filename": a.filename, "size": a.size,
             "content_type": a.content_type, "uploaded_by": a.uploaded_by,
             "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in db.query(RecordAttachment).filter(
                RecordAttachment.project_id == project_id,
                RecordAttachment.module == key, RecordAttachment.record_id == rid)
            .order_by(RecordAttachment.created_at).all()]


def attachment_counts(db: Session, key: str, project_id: str) -> dict[str, object]:
    """How many attachments each record of one module holds, in ONE query.

    Exists because the LIST route carries no attachments while the DETAIL route does (`rec
    ["attachments"]`), so a caller wanting the counts across a register had to fetch every record
    one at a time. A photo timeline needs exactly this and nothing more, and widening the list row
    to carry it was refused: `list_records` has 274 call sites and COURT-SPLIT is the record of what
    widening that row costs.

    Records with no attachment are ABSENT from `counts` rather than present as 0 -- the caller knows
    its own record set, and enumerating the zeros states the same thing twice. `records` is the
    number of DISTINCT records carrying at least one, so a reader can say "44 of 47 carry an image"
    without summing the map and without assuming the map covers every record.

    Same `project_id` + `module` predicates as `list_attachments`, for the same defence-in-depth
    reason stated there.
    """
    from sqlalchemy import func

    from .models import RecordAttachment
    rows = (db.query(RecordAttachment.record_id, func.count(RecordAttachment.id))
            .filter(RecordAttachment.project_id == project_id, RecordAttachment.module == key)
            .group_by(RecordAttachment.record_id).all())
    counts = {rid: int(n) for rid, n in rows}
    return {"module": key, "counts": counts, "records": len(counts),
            "attachments": sum(counts.values())}


def get_attachment(db: Session, att_id: str):
    from . import storage
    from .models import RecordAttachment
    a = db.get(RecordAttachment, att_id)
    if not a:
        raise HTTPException(404, "attachment not found")
    return a, storage.get(a.storage_key)


def _brief(db: Session, key: str, project_id: str, rid: str) -> dict | None:
    """Lightweight record summary for relation links (no activity/comments)."""
    t = TABLES.get(key)
    if t is None:
        return None
    r = db.execute(select(t.c.id, t.c.ref, t.c.title, t.c.workflow_state)
                   .where(t.c.id == rid, t.c.project_id == project_id)).first()
    if not r:
        return None
    m = r._mapping
    return {"module": key, "module_name": REGISTRY.get(key, {}).get("name", key),
            "id": m["id"], "ref": m["ref"], "title": m["title"], "state": m["workflow_state"]}


def related_records(db: Session, key: str, project_id: str, rid: str) -> dict:
    """Outgoing (this record's reference fields) + incoming (records pointing here)."""
    mod = get_module(key)
    rec = get_record(db, key, project_id, rid)
    data = rec.get("data") or {}
    outgoing = []
    for f in reference_fields(mod):
        tid = data.get(f["name"])
        b = _brief(db, f["module"], project_id, tid) if tid else None
        if b:
            outgoing.append({"label": f["label"], **b})
    incoming = []
    for src_key, field, src_name in REVERSE_REFS.get(key, []):
        t = TABLES[src_key]
        # filter the reverse-reference match in SQL (JSON extraction) so only the matching source rows
        # are fetched — the source table is no longer fully scanned + shipped to Python on the
        # per-record detail view (mirrors _rollup).
        for r in db.execute(select(t.c.id, t.c.ref, t.c.title, t.c.workflow_state)
                            .where(t.c.project_id == project_id,
                                   _json_text(db, t.c.data, field) == rid)):
            m = r._mapping
            incoming.append({"module": src_key, "module_name": src_name, "id": m["id"],
                             "ref": m["ref"], "title": m["title"], "state": m["workflow_state"]})
    return {"outgoing": outgoing, "incoming": incoming}


def delete_record(db: Session, key: str, project_id: str, rid: str, actor: str,
                  party: str | None) -> dict:
    """Delete a record (and its activity/comments). Returns {deleted, ref}."""
    t = TABLES[key]
    rec = get_record(db, key, project_id, rid)  # 404 if missing
    if (why := fin_gov.locked_reason(key, project_id, rec.get("data"))):  # FIN-GOV period lock
        raise HTTPException(409, why)
    db.execute(t.delete().where(t.c.id == rid, t.c.project_id == project_id))
    db.query(RecordActivity).filter(RecordActivity.module == key,
                                    RecordActivity.record_id == rid).delete()
    db.query(RecordComment).filter(RecordComment.module == key,
                                   RecordComment.record_id == rid).delete()
    db.commit()
    return {"deleted": True, "ref": rec["ref"]}


def board(db: Session, key: str, project_id: str, per_state: int = 200) -> dict:
    """Records grouped by workflow state — drives the kanban board.

    Bounded: at most `per_state` cards per column (newest first) plus the TRUE per-state counts from
    `state_counts` (SQL GROUP BY), instead of materializing up to 100k full records per request — a
    memory/DoS vector on large modules. A column deeper than the cap shows count > len(cards).

    **BOARD-SHIPPED — this read the SHIPPED workflow while `transition` honours the CONFIGURED
    one.** `workflow_config.effective` is what every other workflow consumer routes through, and the
    single-record route says why in as many words: *"the actions offered must be the ones the ENGINE
    will honour, or the UI shows a button that 409s. Same effective workflow on both sides."* This
    function called `get_module` instead, so on a project with an overridden workflow the kanban
    board was INVERTED. Measured, with RFI overridden to `draft -> answered (fast_answer)`:

      * the board offered all five shipped transitions, and dragging `draft -> open` POSTed
        `submit` -> **409 "action 'submit' not allowed from state 'draft'"**;
      * `fast_answer`, the one the firm configured, returned **200** — and the board offered no drag
        for it, because no shipped transition goes `draft -> answered`;
      * `workflow_overridden`, the flag `effective` sets *"so a UI can say the states aren't the
        shipped ones"*, was absent from the response entirely.

    *Every drag the board offered failed, and the only one that worked it refused client-side* —
    which is exactly the door COURT-SPLIT warned about when it noted both of its routes resolve
    through `effective` "because `transition` does".

    `states` is the DECLARED order followed by any state the data actually holds. It used to be the
    declared list alone, while `columns` was keyed over the union — so a record in a state the
    module does not declare got a column that a consumer iterating `states` never rendered.
    Measured on three records with one moved to a `retired` state: the board drew **2 of 3**, and
    the third was invisible rather than merely uncounted. `extra_states` names them, the same shape
    `cx.matrix` uses for a phase outside its five.
    """
    from . import workflow_config
    mod = workflow_config.effective(get_module(key), project_id)
    states = mod.get("workflow", {}).get("states", [])
    counts = state_counts(db, key, project_id)
    extra = [s for s in sorted(counts) if s not in states]
    columns: dict[str, list] = {s: [] for s in states}
    for state in list(states) + extra:
        rows = list_records(db, key, project_id, state=state, limit=max(1, min(per_state, 500)))
        columns[state] = [{"id": r["id"], "ref": r["ref"], "title": r["title"],
                           "assignee": r.get("assignee"), "party_owner": r.get("party_owner")}
                          for r in rows]
    return {"states": (list(states) + extra) or list(columns.keys()),
            "declared_states": list(states), "extra_states": extra,
            "columns": columns, "counts": counts,
            "transitions": mod.get("workflow", {}).get("transitions", []),
            "workflow_overridden": bool(mod.get("workflow_overridden")),
            "per_state_cap": max(1, min(per_state, 500)),
            "counts_basis":
                "`counts` is the TRUE per-state total from a SQL GROUP BY; `columns[state]` is at "
                f"most {max(1, min(per_state, 500))} cards. A column deeper than the cap has "
                "count > len(cards), so a head rendering the card count prints a page length. "
                "`transitions` is the project's EFFECTIVE workflow, not the shipped one -- "
                "`workflow_overridden` says when those differ."}


def search_all(db: Session, project_id: str, q: str, limit: int = 50) -> list[dict]:
    """Cross-module full-text search (ref / title / data) across every module."""
    out = []
    for key, mod in REGISTRY.items():
        for r in list_records(db, key, project_id, q=q, limit=limit):
            out.append({"module": key, "module_name": mod.get("name", key),
                        "icon": mod.get("icon", "•"), "id": r["id"], "ref": r["ref"],
                        "title": r["title"], "state": r["workflow_state"]})
            if len(out) >= limit:
                return out
    return out


def bulk(db: Session, key: str, project_id: str, ids: list[str], action: str,
         actor: str, party: str | None, value: str | None = None) -> dict:
    """Apply an action to many records at once. action ∈ transition|assign|delete."""
    ok, failed = [], []
    for rid in ids:
        try:
            if action == "delete":
                delete_record(db, key, project_id, rid, actor, party)
            elif action == "assign":
                set_assignee(db, key, project_id, rid, value or None, actor, party)
            elif action == "transition":
                transition(db, key, project_id, rid, value or "", actor, party)
            else:
                raise HTTPException(400, f"unknown bulk action {action!r}")
            ok.append(rid)
        except HTTPException as e:
            failed.append({"id": rid, "error": e.detail})
    return {"ok": len(ok), "failed": failed}


def notifications(db: Session, project_id: str, user: str, party: str | None,
                  limit: int = 30) -> list[dict]:
    """Recent activity on records relevant to the user (assigned to them, or their party
    can act on), excluding their own actions — drives the bell feed + unread badge.

    **THE RELEVANCE PREDICATE RUNS IN SQL.** It used to read the newest 200 activity rows for the
    whole PROJECT and then ask, in Python, which of those concerned *this* user — so a person whose
    assigned work was older than the project's last 200 events saw an empty bell while holding open
    records. Measured: one RFI assigned to a user, buried under 250 newer activities by other
    people, and the feed went **1 item → 0**. It is the same shape as the project filter that ran
    after the limit in ``agent_packs.run_log``, one altitude up: the cap is applied to a population
    far wider than the question.

    ``my_work`` directly below already had the right shape — *"Filters in SQL … bounded on both
    axes"* — over the same registry and the same two conditions. The correct version was ten lines
    away the whole time, which is the argument for sweeping a class rather than fixing the instance
    someone happens to report.

    **Per-module cap = ``limit``, and that is lossless rather than a smaller guess.** The merged
    feed keeps the newest ``limit`` rows, so no single module can contribute more than ``limit`` of
    them; taking each module's newest ``limit`` therefore cannot drop a row the full scan would
    have kept. A cap applied *before* the predicate has no such property — that is precisely the
    defect being fixed, and the distinction is the whole point of the sweep.

    Two semantics are preserved deliberately, and both would have changed under a naive
    translation:

    * **A NULL actor is KEPT.** ``a.actor == user`` is False for ``None``, so unattributed activity
      reached the feed. A bare SQL ``actor != user`` is NULL-rejecting and would silently drop
      those rows while looking like a faithful rewrite. Mutation-checked: the bare form fails the
      assertion written for it.
    * **An activity whose record was deleted is dropped**, as the old ``if not rec: continue`` did.
      The join is INNER, but *that is not what drops it* — and the first draft of this docstring
      claimed it was. The relevance predicate reads the RECORD's own columns, so for a missing
      record both ``assignee == user`` and ``workflow_state IN (…)`` are NULL, the ``OR`` is NULL,
      and the row fails the WHERE clause whichever join is used. Switching to an outer join was
      mutated in and **survived**, which is how the wrong explanation was found. This is
      `AGG-OUTER`'s lesson running the other way: there, a predicate on the nullable side silently
      turned an outer join into an inner one and deleted rows; here the same effect is what makes
      the behaviour correct. The join stays INNER because it says what is meant, not because
      anything depends on it.
    """
    # Clamped, not because a caller supplies `limit` today (neither route does) but because this
    # is now a per-module fan-out: wiring it to a query parameter later would otherwise multiply an
    # attacker-chosen number by every module the project uses. `run_log` clamps for the same reason.
    limit = max(1, min(int(limit), 200))
    per_module = limit
    # Only modules that actually have activity here — bounds the query count to what the project
    # uses rather than to the ~139 registered registers.
    active = [m for m in db.scalars(
        select(RecordActivity.module).where(RecordActivity.project_id == project_id).distinct()
    ).all() if m in TABLES]

    rows: list[tuple] = []
    for key in active:
        t, mod = TABLES[key], REGISTRY.get(key, {})
        # states from which `party` has at least one available action — the set form of
        # `available_actions(mod, state, party)` being non-empty, computed without the DB.
        actionable_states = {tr["from"] for tr in mod.get("workflow", {}).get("transitions", [])
                             if rbac.party_allowed(party, tr.get("party", []))}
        conds = [t.c.assignee == user]
        if actionable_states:
            conds.append(t.c.workflow_state.in_(actionable_states))
        stmt = (select(RecordActivity.ts, RecordActivity.actor, RecordActivity.action,
                       RecordActivity.record_id, t.c.ref, t.c.title, t.c.assignee)
                .join(t, t.c.id == RecordActivity.record_id)
                .where(RecordActivity.project_id == project_id,
                       RecordActivity.module == key,
                       or_(RecordActivity.actor.is_(None), RecordActivity.actor != user),
                       or_(*conds))
                .order_by(RecordActivity.ts.desc()).limit(per_module))
        for r in db.execute(stmt):
            rows.append((key, r._mapping))

    rows.sort(key=lambda kr: kr[1]["ts"].isoformat() if kr[1]["ts"] else "", reverse=True)
    out = []
    for key, m in rows[:limit]:
        mine = m["assignee"] == user
        out.append({
            "module": key, "module_name": REGISTRY.get(key, {}).get("name", key),
            "icon": REGISTRY.get(key, {}).get("icon", "•"),
            "record_id": m["record_id"], "ref": m["ref"], "title": m["title"],
            "action": m["action"], "actor": m["actor"],
            "ts": m["ts"].isoformat() if m["ts"] else None,
            "reason": "assigned" if mine else "your move",
        })
    return out


MY_WORK_PER_MODULE = 100   # newest N actionable rows pulled per module before the global trim
MY_WORK_LIMIT = 500        # cap on the personal work feed (a to-do queue, not a data export)


def my_work(db: Session, project_id: str, user: str, party: str | None,
            limit: int = MY_WORK_LIMIT) -> list[dict]:
    """Cross-module: records assigned to me, plus those where my party can act now.

    Filters in SQL — assignee = me OR workflow_state in the set of states my party can act from
    (precomputed per module from the workflow). Bounded on both axes: each module contributes only
    its newest ``MY_WORK_PER_MODULE`` matches (indexed `(project_id, assignee)` / `(project_id,
    workflow_state)` + `ORDER BY modified_at`), and the merged feed is trimmed to ``limit`` — so a
    mega project with tens of thousands of open records returns a fast, bounded to-do queue instead
    of a multi-megabyte dump of every actionable row."""
    out = []
    for key, mod in REGISTRY.items():
        t = TABLES[key]
        # states from which `party` has at least one available action (no DB, just the workflow)
        actionable_states = {tr["from"] for tr in mod.get("workflow", {}).get("transitions", [])
                             if rbac.party_allowed(party, tr.get("party", []))}
        conds = [t.c.assignee == user]
        if actionable_states:
            conds.append(t.c.workflow_state.in_(actionable_states))
        stmt = (select(t.c.id, t.c.ref, t.c.title, t.c.workflow_state, t.c.assignee, t.c.modified_at)
                .where(t.c.project_id == project_id, or_(*conds))
                .order_by(t.c.modified_at.desc()).limit(MY_WORK_PER_MODULE))
        for r in db.execute(stmt):
            m = r._mapping
            mine = m["assignee"] == user
            out.append({"module": key, "module_name": mod.get("name", key),
                        "icon": mod.get("icon", "•"), "id": m["id"], "ref": m["ref"],
                        "title": m["title"], "state": m["workflow_state"],
                        "assignee": m["assignee"], "modified_at": m["modified_at"],
                        "reason": "assigned" if mine else "ball-in-court"})
    # newest-first across all modules, then cap. Sort on the ISO string (never mix datetime/None,
    # which would raise); assigned-to-me sorts ahead of ball-in-court at equal recency.
    def _key(x: dict) -> tuple[str, int]:
        ts = x["modified_at"]
        return (ts.isoformat() if ts else "", 0 if x["reason"] == "assigned" else 1)
    out.sort(key=_key, reverse=True)
    for x in out:
        x.pop("modified_at", None)
    return out[:limit]


_DUE_FIELDS = ("due_date", "response_due", "need_by", "due")


def _due_field_name(mod: dict) -> str | None:
    names = {f["name"] for f in mod.get("fields", [])}
    return next((c for c in _DUE_FIELDS if c in names), None)


def _terminal_states(mod: dict) -> set[str]:
    """States with no outgoing transition — a record there is done (closed/void/executed/…).

    DELEGATES to `workflow_config.terminal_states`, the one definition. DASH-TERMINAL found this
    computation written out FOUR times: here (correct, and feeding `due_feed`), inline in
    `workflow_config.validate` as `shipped_dead` (correct), in `submittals.terminal_states`
    (correct), and NOT AT ALL in `dashboard.build`, which hardcoded
    `{"closed", "answered", "verified", "done"}` for all 139 modules and was wrong in both
    directions. *The correct derivation was already in this very file, and the dashboard's own
    overdue KPI did not use it* — so the portal showed an `overdue` KPI from `dashboard.build`
    beside an overdue QUEUE from `due_feed` below, computed two different ways.

    Also fixes a latent `KeyError`: the old body read `t["from"]` with no guard, so a transition
    list carrying an entry without a `from` raised rather than being skipped.
    """
    from . import workflow_config
    return set(workflow_config.terminal_states(mod))


def due_feed(db: Session, project_id: str, soon_days: int = 7) -> dict:
    """Cross-module SLA feed: open records (not in a terminal state) past or near their due date,
    bucketed overdue / due-soon. Scans only modules that actually carry a due-date field. Drives the
    'overdue / due this week' dashboard queue — the project-wide deadline view emanager added."""
    from datetime import date, timedelta
    today = date.today()
    soon = today + timedelta(days=max(0, soon_days))
    overdue: list[dict] = []
    due_soon: list[dict] = []
    # Only rows due on/before the horizon can be overdue or due-soon; rows with no due date or due
    # later than `soon` (the whole soon day → < soon+1) are filtered in SQL, so we no longer read every
    # module row + its JSON blob into Python (P0.1 perf). ISO dates compare correctly as text.
    horizon = (soon + timedelta(days=1)).isoformat()
    for key, mod in REGISTRY.items():
        df = _due_field_name(mod)
        if not df or key not in TABLES:
            continue
        terminal = _terminal_states(mod)
        t = TABLES[key]
        duecol = _json_text(db, t.c.data, df)
        q = (select(t.c.id, t.c.ref, t.c.title, t.c.workflow_state, t.c.assignee, duecol.label("due"))
             .where(t.c.project_id == project_id)
             .where(duecol.isnot(None)).where(duecol != "").where(duecol < horizon))
        if terminal:
            q = q.where(t.c.workflow_state.notin_(list(terminal)))
        for r in db.execute(q):
            m = r._mapping
            try:
                d = date.fromisoformat(str(m["due"])[:10])
            except (ValueError, TypeError):
                continue
            item = {"module": key, "module_name": mod.get("name", key), "icon": mod.get("icon", "•"),
                    "id": m["id"], "ref": m["ref"], "title": m["title"], "state": m["workflow_state"],
                    "assignee": m["assignee"], "due_date": d.isoformat(), "days": (d - today).days}
            if d < today:
                overdue.append(item)
            elif d <= soon:
                due_soon.append(item)
    overdue.sort(key=lambda x: x["due_date"])
    due_soon.sort(key=lambda x: x["due_date"])
    return {"overdue": overdue, "due_soon": due_soon,
            "counts": {"overdue": len(overdue), "due_soon": len(due_soon)},
            "as_of": today.isoformat(), "horizon_days": soon_days}


def add_comment(db: Session, key: str, project_id: str, rid: str, text: str,
                author: str) -> dict:
    get_record(db, key, project_id, rid)  # 404 if missing
    db.add(RecordComment(project_id=project_id, module=key, record_id=rid,
                         author=author, text=text))
    _log(db, project_id, key, rid, author, None, "comment", {"text": text[:80]})
    db.commit()
    return get_record(db, key, project_id, rid)


def promote_comment(db: Session, key: str, project_id: str, rid: str, cid: str,
                    author: str, kind: str = "rfi") -> dict:
    """R22-ENTITLEMENT ⑤ — turn a review comment into an RFI/issue Topic somebody owns.

    **The gap this closes.** `RecordComment` had no outward link of any kind, so an agency's review
    comment on an `entitlement` or `permit` was a text blob at the end of a thread: readable, and
    impossible to assign, track or close. The ring's own remainder called this "comment-response
    round-tripping into RFI/issue records", and the round trip was missing in the *outbound*
    direction — ④ had already made comments survive a revision, which is the inbound half.

    Follows `promote_markup` exactly rather than inventing a second idiom: mint a `Topic`, carry the
    source's identity into the description, copy the record's `element_guids` so the RFI lands on the
    model, write the back-link, and audit. **The back-link is the idempotency**: a second promote of
    the same comment 409s instead of minting a duplicate RFI, which is the failure mode a
    "promote" button produces on every double-click.
    """
    rec = get_record(db, key, project_id, rid)          # 404 if the record is missing
    cm = db.get(RecordComment, cid)
    if not cm or cm.project_id != project_id or cm.module != key or cm.record_id != rid:
        raise HTTPException(404, "no such comment on this record")
    if cm.topic_id:
        raise HTTPException(409, "comment already promoted")
    if kind not in ("rfi", "issue"):
        raise HTTPException(422, "kind must be rfi or issue")

    ref = rec.get("ref") or rid
    # `splitlines()` on stripped whitespace-only text yields [], so `[0]` raised IndexError — a 500
    # on a comment the comment route itself accepts (`text: str = Body(...)` has no min-length). The
    # fallback title below was written for exactly this case and was unreachable until now: when the
    # list is non-empty its first element is never blank, so the `or` arm could never fire.
    lines = (cm.text or "").strip().splitlines()
    title = lines[0][:80] if lines else f"{key} {ref} review comment"
    guids = rec.get("element_guids") or None
    t = Topic(project_id=project_id, type=("rfi" if kind == "rfi" else "punch"), status="open",
              author=author, title=title,
              description=(f"Raised from a review comment on {key} {ref}"
                           + (f" by {cm.author}" if cm.author else "") + ".\n\n" + (cm.text or "")),
              element_guids=guids)
    db.add(t)
    db.flush()
    # The `cm.topic_id` check above cannot be the last word: two requests each hold their own session,
    # each read a null back-link, and a plain assignment lets the later commit overwrite the earlier
    # one — minting a duplicate RFI *and* orphaning the first, whose Topic no comment then points at.
    # The claim is therefore a conditional UPDATE. Under Postgres read-committed the loser blocks on
    # the winner's row lock, then re-evaluates `topic_id IS NULL` against the committed row and
    # matches nothing; under SQLite the writes serialize to the same effect. Rolling back discards
    # the Topic flushed a moment ago, so a losing promote leaves nothing behind.
    if not db.execute(update(RecordComment)
                      .where(RecordComment.id == cid, RecordComment.topic_id.is_(None))
                      .values(topic_id=t.id)).rowcount:
        db.rollback()
        raise HTTPException(409, "comment already promoted")
    _log(db, project_id, key, rid, author, None, "comment.promote",
         {"comment": cid, "topic": t.id, "kind": kind})
    audit.record(db, action="record.comment.promote", actor=author, method="POST", topic_id=t.id,
                 path=f"/projects/{project_id}/modules/{key}/{rid}/comments/{cid}/promote",
                 detail={"module": key, "record": rid, "comment": cid})
    db.commit()
    return {"comment_id": cid, "topic": {"id": t.id, "type": t.type, "title": t.title,
                                         "status": t.status, "element_guids": t.element_guids},
            "record": get_record(db, key, project_id, rid)}


def iter_csv(db: Session, key: str, project_id: str, page: int = 1000):
    """Module record list → CSV, streamed in pages so a 200k-record module never materializes in one
    request (the previous single limit=100000 load was a memory/DoS vector). Yields CSV chunks."""
    import csv
    import io

    mod = get_module(key)
    fields = mod.get("fields", [])
    field_names = [f["name"] for f in fields]
    # REF-LABEL — a reference column exports the uuid it stores, so the spreadsheet somebody forwards
    # to accounting reads `730b6f2e-38ec-…` where a firm name belongs. Each reference field therefore
    # gains a READ-ONLY companion column carrying the referenced record's title.
    #
    # **Additive, never a replacement**, and that is the whole of the judgement. `imports.py` maps a
    # sheet's headers back onto fields, so export -> edit -> re-import is a supported round-trip;
    # writing the title into the reference column itself would look better and silently break the
    # link on the way back in, turning a linked record into loose text. The `__label` suffix survives
    # `imports._norm` (which strips non-alphanumerics) as `…label`, so it matches no field name and
    # the importer ignores it rather than mis-mapping it — asserted in `test_ref_label.py`, because
    # a header that DID collide would be silently mapped rather than refused.
    ref_targets = {f["name"]: f.get("module") for f in fields
                   if f.get("type") == "reference" and f.get("module")}
    headers = ["ref", "title", "workflow_state", "party_owner", "created_by"]
    for fn in field_names:
        headers.append(fn)
        if fn in ref_targets:
            headers.append(f"{fn}__label")
    offset = 0
    while True:
        buf = io.StringIO()
        w = csv.writer(buf)
        if offset == 0:
            w.writerow(headers)
        rows = list_records(db, key, project_id, limit=page, offset=offset)
        # One lookup per referenced module per PAGE, not per row: a 200k export must not become
        # 200k queries, and the page bound is what keeps each `IN (...)` list finite.
        labels: dict[str, dict[str, str]] = {}
        for fn, target in ref_targets.items():
            ids = {str(v) for r in rows if (v := (r.get("data") or {}).get(fn))}
            labels[fn] = resolve_titles(db, target, ids, project_id)
        for r in rows:
            d = r.get("data") or {}
            # EVERY cell goes through `csv_cell`, not just the new label. The review that found this
            # scoped it to the label column, but the exposure was measured wider: `title`,
            # `description` and any text field already carried `=1+1` and `+SUM(A1)` straight into
            # the sheet, so this export was injectable before the label existed. Guarding one column
            # and leaving twelve beside it would be worse than not guarding at all — it reads as
            # though the file is safe.
            cells: list = [csv_cell(x) for x in (r["ref"], r["title"], r["workflow_state"],
                                                 r["party_owner"], r["created_by"])]
            for fn in field_names:
                v = d.get(fn, "")
                cells.append(csv_cell(v))
                if fn in ref_targets:
                    cells.append(csv_cell(labels[fn].get(str(v), "")) if v else "")
            w.writerow(cells)
        if offset == 0 or rows:
            yield buf.getvalue()
        if len(rows) < page:
            break
        offset += page


def to_csv(db: Session, key: str, project_id: str) -> str:
    """Whole-module CSV as one string (tests / small modules); prefer iter_csv for responses."""
    return "".join(iter_csv(db, key, project_id))


def update_record(db: Session, key: str, project_id: str, rid: str, data: dict,
                  actor: str, party: str | None, expected_modified_at: str | None = None,
                  *, commit: bool = True) -> dict:
    """Partial-update one record (and its audit-log row).

    ``commit=False`` is the same contract `create_record` already offers, for the same reason: a
    caller changing MANY rows as one logical edit owns the final ``db.commit()``, so a failure
    part-way rolls the whole edit back instead of leaving the earlier rows written. `responsibility`
    renames a role column across every row this way — half of that applied is worse than none of it,
    because the rows left behind carry a role name that is no longer a column."""
    t = TABLES[key]
    _validate_values(get_module(key), data)         # partial: only the fields being changed

    def recompute(rec):
        # optimistic lock (opt-in): if the caller passes the modified_at it loaded and the record has
        # since changed, reject with 409 rather than silently overwriting a concurrent edit. The
        # response carries the current modified_at so the client can nudge "changed by someone else —
        # reload".
        #
        # RMW-SWEEP moved this INSIDE the retry, which is not a relocation but a second answer: on a
        # re-read the row demonstrably changed, so a caller that asked to be refused on a concurrent
        # edit gets refused instead of quietly winning the next round. The two locks say different
        # things and both are wanted — this one is "refuse if it moved since I opened the form", the
        # CAS below is "do not erase a field I never read".
        if expected_modified_at is not None:
            cur = rec.get("modified_at")
            cur_iso = cur.isoformat() if hasattr(cur, "isoformat") else (str(cur) if cur else None)
            if cur_iso != expected_modified_at:
                raise HTTPException(409, {"error": "stale_write",
                                          "message": "This record changed since you opened it — reload to see the latest.",
                                          "modified_at": cur_iso})
        merged = apply_table_totals(get_module(key), {**(rec.get("data") or {}), **data})
        # FIN-GOV period lock: a record already in a closed month is frozen, and an open-month record
        # can't be re-dated INTO a closed month — both sides of the merge are checked.
        if (why := fin_gov.locked_reason(key, project_id, rec.get("data"))
                or fin_gov.locked_reason(key, project_id, merged)):
            raise HTTPException(409, why)
        # MOD-GUID: keep `element_guids` in step with the record's own GlobalId fields. Create-only
        # mirroring would have missed the ordinary case — file the record, add the GlobalId when you
        # get back from the field — and left the two stores disagreeing exactly when someone CORRECTS
        # a mistyped id: the old value would sit in the column forever.
        #
        # Not a blind union. Subtract what this record's fields contributed BEFORE, then add what they
        # contribute now, so a correction moves the anchor while a GlobalId set by another route (a
        # pin, a BCF import, anchor-to-selection) is untouched — those were never ours to remove.
        # R41-SCHEMA-STALE: an edit re-validates the whole merged payload against today's schema, so
        # the stamp advances to today's shape. Leaving the old stamp would keep flagging a record the
        # user has just corrected — the flag has to be clearable BY the action that fixes it, or it
        # is noise.
        vals = {"data": merged, "schema_version": module_schema.schema_stamp(get_module(key))}
        was = module_schema.guids_from_fields(rec.get("data") or {})
        now = module_schema.guids_from_fields(merged)
        if was != now:
            col = (set(rec.get("element_guids") or []) - set(was)) | set(now)
            vals["element_guids"] = sorted(col) or None
        return vals

    # RMW-SWEEP — the highest-traffic instance of the class, and the one the threat model already
    # claims is covered. `merged` is `{**what we read, **what the caller sent}`, written under
    # `where(id == rid)` alone: two people editing DIFFERENT fields of the same record from the
    # register's inline cells both merged onto the same pre-image, and the second write erased the
    # first person's field. Both were told it saved. `expected_modified_at` was the documented
    # control and it is opt-in — one of five web call sites passes it — so the default path, which is
    # the one people actually use, had none.
    #
    # `retries=1` under `commit=False` is not an optimisation. A retry rolls back, and this function's
    # multi-row callers (`responsibility` renaming a role column across every row) have already staged
    # rows in this transaction: rolling those back and then succeeding here would commit a partial
    # edit and report it as whole.
    _cas_row_edit(db, t, key, project_id, rid, recompute, "editing this record",
                  retries=_CAS_RETRIES if commit else 1)
    _log(db, project_id, key, rid, actor, party, "update", {"fields": list(data.keys())})
    if commit:
        db.commit()
    return get_record(db, key, project_id, rid)


def transition(db: Session, key: str, project_id: str, rid: str, action: str,
               actor: str, party: str | None, note: str | None = None) -> dict:
    # WFE-3: evaluate the project's own workflow, not just the shipped default. `effective` returns
    # the module unchanged when there is no override, so the common path is untouched.
    from . import workflow_config
    mod = workflow_config.effective(get_module(key), project_id)
    t = TABLES[key]
    rec = get_record(db, key, project_id, rid)
    tr = _transition(mod, rec["workflow_state"], action)
    if not tr:
        raise HTTPException(409, f"action {action!r} not allowed from state {rec['workflow_state']!r}")
    if not rbac.party_allowed(party, tr.get("party", [])):
        raise HTTPException(403, f"party {party or 'none'} cannot {action} "
                                 f"(requires {tr.get('party')})")
    # field gate: a transition can declare `requires: [field, …]` that must be filled before it fires
    # (e.g. an RFI can't be Answered without an answer; a COR can't be Approved without an amount).
    # Generalizes the attachment gate below; surfaced to the UI via available_actions(... include_requires).
    # An entry may name ALTERNATIVES with `|` — satisfied when ANY of them is filled. That exists for
    # the MOD-SWEEP additive pattern: a reference is added BESIDE its text field and the text is
    # retired later, so a gate naming only the text half blocks the very migration the pattern is for.
    # `entitlement.submit` hit this the moment `agency_company` was added — its help text tells the
    # user to pick a company instead of typing a name, and then submit demanded the typed name.
    required = tr.get("requires") or []
    if required:
        data = rec.get("data") or {}
        def _filled(f: str) -> bool:
            return data.get(f) not in (None, "", [], {})
        missing = [r for r in required if not any(_filled(f) for f in r.split("|"))]
        if missing:
            labels = {fl["name"]: fl.get("label", fl["name"]) for fl in mod.get("fields", [])}
            def _label(r: str) -> str:
                return " or ".join(labels.get(f, f) for f in r.split("|"))
            raise HTTPException(400, f"{action!r} requires: {', '.join(_label(m) for m in missing)}")
    # evidence gate: modules can require a photo/attachment before entering a sign-off state
    if tr["to"] in (mod.get("close_requires_attachment") or []):
        from .models import RecordAttachment
        n = db.query(RecordAttachment).filter(
            RecordAttachment.project_id == project_id, RecordAttachment.module == key,
            RecordAttachment.record_id == rid).count()
        if not n:
            raise HTTPException(400, f"{action!r} requires at least one attachment (photo/evidence) first")
    # move the record AND its ball-in-court: party_owner now tracks whose court the new state is in
    # (WORKFLOW-ENGINE — it was set once at create and then went stale). Terminal states have no next
    # court, so we leave the last owner in place there rather than blanking it.
    vals: dict = {"workflow_state": tr["to"], "modified_at": _next_stamp(rec.get("modified_at"))}
    new_court = court_party(mod, tr["to"])
    if new_court:
        vals["party_owner"] = new_court
    # TRANSITION-CAS: the UPDATE carries the state we DECIDED from as a predicate, making it a
    # compare-and-swap rather than a blind write. `_transition` above proved the move is legal
    # *from the state this session read* — and nothing held the row still in between, so two
    # callers can both read `draft`, both pass that check, and under a write keyed on `id` alone
    # both commit. This is the ONLY place a record's workflow_state moves after creation (`revise`
    # inserts a new row; everything else that names the column reads it), so one predicate here
    # covers all 139 modules and all 342 declared transitions rather than one route at a time.
    #
    # Deliberately NOT `with_for_update()`: Postgres honours the row lock and **SQLite treats it
    # as a no-op**, so it would read as protected on the backend this suite runs on while
    # protecting nothing — the identical trap `next_counter` above had to be dug out of. A
    # predicate inside the UPDATE is serialised by the write path itself on both backends.
    #
    # `rowcount != 1` is unambiguous because no declared transition is a self-loop (0 of 342,
    # asserted in `test_transition_cas.py` so a future `from == to` cannot land unnoticed).
    res = db.execute(update(t)
                     .where(t.c.id == rid, t.c.workflow_state == rec["workflow_state"])
                     .values(**vals))
    if res.rowcount != 1:
        # Release the write transaction the zero-row UPDATE opened. `transition` commits on the
        # success path, so it owns this boundary either way; leaving it to the request teardown
        # would hold a SQLite write lock for the rest of the handler and make the function unsafe
        # to call outside a request at all -- which the gate for this does.
        db.rollback()
        # A DIFFERENT message from the sequential 409 above, on purpose: that one means the action
        # is not available from the state the caller can see, this one means the record moved under
        # a decision already taken. Identical text would make the fix indistinguishable from the bug
        # in any test that only reads the status code.
        raise HTTPException(409, f"{action!r} lost a race on this record: it is no longer in state "
                                 f"{rec['workflow_state']!r}. Re-read it and retry.")
    _log(db, project_id, key, rid, actor, party, f"transition:{action}",
         {"from": rec["workflow_state"], "to": tr["to"], "note": note, "court": new_court})
    db.commit()
    # fire an outbound webhook (opt-in, fail-open) so external automation can react — include the
    # record's resolved distribution (CC) emails so a listener can notify them.
    from . import distribution as _dist
    from . import webhooks
    try:
        recipients = _dist.record_emails(db, project_id, key, rec.get("data"))
    except Exception:                              # noqa: BLE001 — never block a transition
        recipients = []
    webhooks.record_transition(project_id, key, rid, rec.get("ref"),
                               rec["workflow_state"], tr["to"], action, actor, distribution=recipients)
    return get_record(db, key, project_id, rid)


def link_record(db: Session, key: str, project_id: str, rid: str, target: dict,
                actor: str, party: str | None) -> dict:
    """Link this record to another (change-order chain). target = {module, id}."""
    t = TABLES[key]
    tmod, tid = target["module"], target["id"]
    tref = get_record(db, tmod, project_id, tid)["ref"]        # 404s if the target is missing

    def recompute(rec):
        # RMW-SWEEP: appending to what we read is a lost update unless the write swaps on the read.
        # Two concurrent links both appended to the same base list and the second erased the first.
        return {"links": (rec.get("links") or []) + [{"module": tmod, "id": tid, "ref": tref}]}

    _cas_row_edit(db, t, key, project_id, rid, recompute, "linking")
    _log(db, project_id, key, rid, actor, party, "link", {"to": f"{tmod}:{tref}"})
    db.commit()
    return get_record(db, key, project_id, rid)


# --- E1: project-level custom enum options ----------------------------------
def list_enum_options(db: Session, project_id: str) -> dict[str, dict[str, list[str]]]:
    """All custom options for a project, nested {module: {field: [values]}}."""
    out: dict[str, dict[str, list[str]]] = {}
    rows = db.execute(select(EnumOption).where(EnumOption.project_id == project_id)
                      .order_by(EnumOption.created_at))
    for (o,) in rows:
        out.setdefault(o.module, {}).setdefault(o.field, []).append(o.value)
    return out


def add_enum_option(db: Session, project_id: str, module: str, field: str, value: str,
                    actor: str | None) -> dict:
    """Add a custom option to a module field's enum. Validates the field is a real
    select/multiselect, and is idempotent against the JSON options + existing customs."""
    mod = get_module(module)
    f = next((x for x in mod.get("fields", []) if x["name"] == field), None)
    if not f or f.get("type") not in ("select", "multiselect"):
        raise HTTPException(422, f"{module}.{field} is not a select field")
    value = (value or "").strip()
    if not value:
        raise HTTPException(422, "value required")
    existing = set(f.get("options", [])) | set(
        list_enum_options(db, project_id).get(module, {}).get(field, []))
    if value not in existing:
        # The docstring above promises idempotence, and this read-decide-insert could not deliver
        # it under concurrency: two people adding the same option both saw `not in existing` and
        # both inserted. `list_enum_options` APPENDS, so the value then showed up twice in the
        # dropdown and stayed. Same class as the verification and saved-view races, milder in
        # effect and identical in shape; `uq_enum_options_project_module_field_value` now refuses
        # the second insert and the helper folds this request into the winner's row.
        auth.get_or_create_by_key(
            db, EnumOption,
            (EnumOption.project_id == project_id, EnumOption.module == module,
             EnumOption.field == field, EnumOption.value == value),
            lambda: EnumOption(project_id=project_id, module=module, field=field,
                               value=value, created_by=actor))
        db.commit()
    return {"module": module, "field": field, "value": value,
            "options": list_enum_options(db, project_id).get(module, {}).get(field, [])}


def project_pins(db: Session, project_id: str) -> list[dict]:
    """Every anchored module record, as a pin for the 3D viewer overlay."""
    pins = []
    for key, mod in REGISTRY.items():
        if not mod.get("pinnable"):
            continue
        t = TABLES[key]
        # Prune un-anchored rows in SQL (most records have no pin). (P0.1 perf)
        #
        # **That prune did nothing until PIN-ANCHOR**, and the comment that used to be here named
        # the reason while calling it an edge case: a `JSON` column without `none_as_null=True`
        # stores a Python `None` as the JSON scalar `null`, which is not SQL NULL. That was not an
        # edge case, it was EVERY un-anchored row -- so this fetched the whole register, every
        # column, and the Python line below did all of the work. The column now declares
        # `none_as_null=True` (see `modules_registry._table`) and `b3c9e42d18a5` converts the rows
        # written before it, so the SQL half finally narrows.
        rows = db.execute(select(t).where(t.c.project_id == project_id, t.c.anchor.isnot(None)))
        for r in rows:
            m = r._mapping
            # Still here, and still load-bearing: a legacy `{}` that a sweep has not reached is
            # non-NULL and is not a pin. The SQL predicate is a superset by design.
            if not m["anchor"]:
                continue
            pins.append({
                "module": key, "module_name": mod["name"], "icon": mod.get("icon", "•"),
                "id": m["id"], "ref": m["ref"], "title": m["title"],
                "status": m["workflow_state"], "anchor": m["anchor"],
                "element_guids": m["element_guids"],
            })
    return pins

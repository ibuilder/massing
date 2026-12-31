"""BCF-shaped ORM models (guide §7). Elements are referenced by IFC GlobalId (GUID),
never transient viewer IDs, so links survive re-conversion and model updates."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # working origin / georeferencing offset, persisted per project (guide §6)
    origin: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # server-side path to the source IFC, used by the data-export endpoints (guide §8)
    source_ifc: Mapped[str | None] = mapped_column(String, nullable=True)
    # developer cost budget: line-item hard/soft/acquisition costs + contingencies (dev_budget.py)
    dev_budget: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # specialty assets: on-site energy + vertical-farm (PFAL) revenue params (specialty.py)
    dev_specialty: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # property & tax assumptions: parcel/areas/purchase/taxes (dev_property.py)
    dev_property: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # W9-3: IFC5-style non-destructive property-override layer stack {"layers": [...]} — composes over
    # the model without mutating the IFC until baked. See layers.py.
    prop_layers: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # W9-5: site-logistics resources {"resources": [...]} — temporary cranes/laydown/gates with a
    # schedule window, time-phased on the 4D timeline. See logistics.py.
    site_logistics: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # COST-DB: the cost-database vintage this project's estimate is pinned to (reproducibility).
    # NULL = use the latest installed vintage. See cost_db.py + docs/internal/research/cost-db-import-plan.md.
    cost_dataset_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # CODE-1: USPS state code (e.g. "CA") — resolves the adopted code editions for every checker
    jurisdiction: Mapped[str | None] = mapped_column(String, nullable=True)
    # ASSET-RIGHTS: a stable identity for the design *lineage*, as distinct from `id`, which
    # identifies a database row. Import deliberately mints a fresh `id` on every `.mass` import so a
    # container can be cloned into the same database without collisions (see bundle.import_bundle) —
    # which means `id` cannot carry provenance: export, re-import, and the project a release was
    # attested against no longer exists under that name.
    #
    # `asset_id` is therefore PRESERVED across import rather than regenerated, and is deliberately
    # NOT unique: cloning a container into the same database yields two rows that really are the
    # same asset, and a uniqueness constraint would force the import to lie about one of them.
    # Nullable — projects created before this column stay NULL until something needs an identity,
    # and `_ensure_columns` backfills the column itself on existing DBs.
    asset_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    topics: Mapped[list[Topic]] = relationship(back_populates="project", cascade="all, delete-orphan")


class CostDataset(Base):
    """COST-DB versioning backbone — one row per installed cost-database **vintage**. Every priced row
    (`CostItem`) hangs off a dataset, so a 2024 estimate stays reproducible after newer data lands and a
    project pins exactly one vintage. Populated offline from public benchmarks (`origin=public_local`) or,
    later, from the massing.cloud subscription API (`origin=cloud_api`). See docs/internal/research/cost-db-import-plan.md."""
    __tablename__ = "cost_datasets"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    vintage_year: Mapped[int] = mapped_column(Integer, nullable=False)
    quarter: Mapped[int | None] = mapped_column(Integer, nullable=True)         # 1-4, NULL = annual
    source_set: Mapped[str] = mapped_column(String, default="public")           # public | public+1build | enterprise
    tier: Mapped[str] = mapped_column(String, default="free")
    origin: Mapped[str] = mapped_column(String, default="public_local")         # public_local | cloud_api
    release_uuid: Mapped[str | None] = mapped_column(String, nullable=True)     # cloud release id
    checksum_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    is_latest: Mapped[bool] = mapped_column(Boolean, default=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (Index("ix_cost_dataset_vintage", "vintage_year", "quarter", "source_set", "origin",
                            unique=True),)


class CostItem(Base):
    """A priced line item within a cost-database vintage (MasterFormat/Uniformat keyed). Value fields are
    inlined here for the offline vintage; the plan's separate `cost_value` normalization + `location_factor`
    / `escalation_index` arrive with the location engine + cloud importer."""
    __tablename__ = "cost_items"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("cost_datasets.id", ondelete="CASCADE"), index=True)
    masterformat_code: Mapped[str] = mapped_column(String, nullable=False)
    uniformat_code: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str] = mapped_column(String, nullable=False)
    uom: Mapped[str] = mapped_column(String, nullable=False)
    ifc_class: Mapped[str | None] = mapped_column(String, nullable=True)        # link to the model takeoff
    material_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    labor_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    equipment_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost: Mapped[float] = mapped_column(Float, nullable=False)
    __table_args__ = (Index("ix_cost_item_ds_mf", "dataset_id", "masterformat_code"),)


class ProjectModel(Base):
    """An additional discipline model layered onto a project beyond its primary `source_ifc` —
    e.g. STR / MEP / ARCH IFCs — so federated (cross-discipline) clash can run across them."""
    __tablename__ = "project_models"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    discipline: Mapped[str] = mapped_column(String, default="Model")
    ifc_path: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Scenario(Base):
    """A modeled version of a development deal (Proforma). assumptions + last solved result
    stored as JSON so scenarios version/diff cheaply (guide §5)."""
    __tablename__ = "scenarios"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    assumptions: Mapped[dict] = mapped_column(JSON, nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_locked: Mapped[bool] = mapped_column(default=False)
    shared_with: Mapped[list | None] = mapped_column(JSON, nullable=True)  # LP read-access users
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    # FIN-GOV review workflow: draft → in_review → approved → published (fin_gov.REVIEW_ACTIONS).
    # Approved/published assumptions are immutable in place — clone a revision to iterate.
    review_status: Mapped[str] = mapped_column(String, server_default="draft")
    reviewed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String, nullable=True)


class ProjectMember(Base):
    """Project-scoped roles. Two dimensions (GC portal):
      - CRUD capability role: viewer < reviewer < editor < admin
      - party role (workflow gate): GC | Owner | OwnersRep | Consultant | Subcontractor"""
    __tablename__ = "project_members"
    #: ONE membership row per person per project. Until 2026-09-06 this table had only the two
    #: separate non-unique indexes below, and `rbac.grant` is a read-decide-insert on the pair — so
    #: two concurrent grants (a double-clicked "Add member", a SCIM sync racing a manual add) both
    #: read "not a member" and both INSERT. The consequence is not cosmetic: `remove_member` deletes
    #: `.first()`, i.e. ONE row, so the route returns 200, the member vanishes from the list, and the
    #: person still has the project. **Revocation reported success and did not happen.**
    #: A unique INDEX rather than a UniqueConstraint, for the reason recorded on ElementVerification:
    #: the two are different objects on Postgres and indistinguishable on SQLite, and `alembic check`
    #: drifts permanently if the migration and the model disagree about which one this is.
    __table_args__ = (Index("uq_project_members_project_user",
                            "project_id", "user", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    user: Mapped[str] = mapped_column(String, index=True)
    role: Mapped[str] = mapped_column(String, default="viewer")
    party_role: Mapped[str | None] = mapped_column(String, nullable=True)
    company: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RecordComment(Base):
    """Comments on any GC module record (shared table, keyed by module + record_id)."""
    __tablename__ = "record_comments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    module: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[str] = mapped_column(String, index=True)
    author: Mapped[str | None] = mapped_column(String, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # R22-ENTITLEMENT ⑤ — the RFI/issue this comment was promoted into, if any. An agency review
    # comment is the one input that has to LEAVE the thread: somebody must be assigned it and it must
    # close. Nullable because promotion is a deliberate act, and the back-link is what makes it
    # idempotent — a second promote 409s instead of minting a duplicate RFI for the same comment.
    topic_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    """An account for token auth. Identity only — per-project authorization stays in
    ProjectMember. `role` is a global hint (admin can register others / is the bootstrap)."""
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String, primary_key=True)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, default="user")   # admin | user
    # nullable so the additive schema sync can add it to existing tables; NULL = legacy-active.
    # Deactivated accounts can't log in and their existing tokens stop authenticating.
    active: Mapped[bool | None] = mapped_column(Boolean, default=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True)   # for digest emails
    # subscription tier seam — everyone is "free" today; gating lives in tiers.py so the
    # paid tiers are a one-place change later. Nullable for the additive schema sync; NULL = free.
    tier: Mapped[str | None] = mapped_column(String, default="free")
    # session-revocation watermark (unix seconds): tokens issued before this are rejected. Bumped
    # on password change / admin reset / "sign out everywhere". Nullable for the additive schema
    # sync; NULL = no revocation baseline (all unexpired tokens valid). See auth.create_token + rbac.
    token_epoch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # TOTP multi-factor auth (all nullable for the additive schema sync; NULL = MFA off). `mfa_secret`
    # is the base32 shared secret (kept even while pending-enable); `mfa_enabled` gates the login
    # challenge; `mfa_recovery` is a JSON list of salted one-time backup-code hashes. See totp.py.
    mfa_secret: Mapped[str | None] = mapped_column(String, nullable=True)
    mfa_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mfa_recovery: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # SCIM 2.0 provisioning: the IdP's stable opaque id for this user (RFC 7643 externalId), used to
    # correlate on rename. `provisioned` marks accounts created/managed by the IdP (SSO-only, no
    # usable password). Both nullable for the additive schema sync. See routers/scim.py.
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    provisioned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CloudIdentity(Base):
    """A user's link to their **massing.cloud** account (CLOUD-SSO — see [[massing_cloud_auth]]).

    A separate table rather than columns on `users` for two reasons. The link is optional and
    sparse — password and direct-IdP accounts never have one — and it holds *live credentials* that
    must be deletable on disconnect without touching the account itself: "unlink my cloud" is a row
    delete here, not a partial wipe of six nullable columns on `users`.

    `access_token` / `refresh_token` are the user's **cloud** credentials, not this app's session.
    They are stored so the app can call the Vault API on the user's behalf between requests, which is
    the entire reason the project library can exist server-side; they are never returned by any
    route, never logged, and never sent to the browser. `/auth/cloud/status` reports only whether a
    link exists and what it grants.

    `cloud_roles` is the raw role list as the broker reported it, kept verbatim so that a change in
    the mapping rules re-evaluates against what the site actually said rather than against a decision
    frozen at link time.
    """
    __tablename__ = "cloud_identities"
    # One cloud link per local account. The username is the FK into `users`.
    username: Mapped[str] = mapped_column(String, ForeignKey("users.username"), primary_key=True)
    # The broker's stable subject id (WordPress user id as a string). Indexed because a re-link from
    # a renamed/re-emailed account resolves by `sub`, not by address.
    cloud_sub: Mapped[str] = mapped_column(String, index=True, nullable=False)
    cloud_email: Mapped[str | None] = mapped_column(String, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # massing.cloud licence vocabulary: free | home | commercial | enterprise (licensing.TIER_ORDER),
    # NOT the three-value `tiers.TIERS` used by `User.tier`. See massing_cloud_auth.normalize_tier.
    cloud_tier: Mapped[str | None] = mapped_column(String, nullable=True)
    cloud_roles: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # PROVENANCE OF THE ADMIN BIT, and the reason three separate lockouts were possible without it.
    # Snapshotted at FIRST link, before role sync writes anything: was this account already a
    # platform admin before massing.cloud touched it? Role sync may then promote freely, but may
    # only demote an account it is itself responsible for elevating — and `disconnect` may only
    # strip an elevation this path granted. Without it the code could not tell "admin because of
    # the cloud" from "admin before the cloud", while three comments claimed it could.
    # NULL = legacy/unknown, treated as False (safe: the account is then subject to sync).
    local_admin_at_link: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    providers: Mapped[list | None] = mapped_column(JSON, nullable=True)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Unix seconds at which `access_token` expires; refreshed ahead of this by the route layer.
    expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProfessionalLicense(Base):
    """A PE/RA licence held by a user — the record a seal is drawn FROM, never typed into.

    A separate table rather than columns on `users` because the domain is genuinely one-to-many: a
    practising engineer is routinely licensed in several states, each with its own number and
    expiration, and seals in whichever jurisdiction the work sits in. Columns would have forced one
    licence per person and quietly mis-sealed the second project.

    `verified_by` / `verified_at` are the point of the table. A licence number is an assertion about
    a real credential issued by a state board, so the value of storing it is entirely in *who
    checked it*: rows are written by a platform admin, never self-served, and the seal endpoint
    records the row id so a sealed document can be traced to a specific verified licence instead of
    to a string the caller supplied.
    """
    __tablename__ = "professional_licenses"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user: Mapped[str] = mapped_column(String, index=True, nullable=False)
    # As it must appear on the seal — often not identical to the account name ("Jane Q. Smith, P.E.").
    name_on_seal: Mapped[str] = mapped_column(String, nullable=False)
    license_no: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, index=True, nullable=False)
    discipline: Mapped[str | None] = mapped_column(String, nullable=True)   # PE | RA | SE | ...
    # ISO date. Checked at seal time: an expired licence must refuse rather than seal, because a
    # document sealed under a lapsed licence is the specific thing a board disciplines.
    expiration: Mapped[str | None] = mapped_column(String, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StepUpSpent(Base):
    """A step-up assertion that has been used. Its presence is what makes the assertion single-use.

    Why a table and not an in-process set: the API runs multi-worker (SECURITY.md ships a Redis
    service precisely because per-process counters do not hold across workers). An in-memory set
    would refuse a replay only on the worker that saw the original, so a second seal issued from the
    same assertion would succeed roughly (n-1)/n of the time — a control that works often enough to
    look like it works.

    `jti` is the PRIMARY KEY, so the second insert of the same assertion violates the constraint and
    the replay is refused by the database rather than by a read-then-write in application code, which
    two concurrent requests can both pass.

    Rows are worthless once the assertion has expired (5 minutes) and are pruned opportunistically.
    """
    __tablename__ = "stepup_spent"
    jti: Mapped[str] = mapped_column(String, primary_key=True)
    sub: Mapped[str] = mapped_column(String, index=True, nullable=False)
    act: Mapped[str] = mapped_column(String, nullable=False)
    spent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class SavedView(Base):
    """A saved filter/sort/column config for a module's list (server-side, so it follows its author
    across devices). Owned by project + module + user + name; VISIBLE per `scope`.

    R22-REPORT-BUILDER item 4 — `user` used to be the whole story, so a view could never be a firm or
    project report: *"a builder whose output only its author can see is a personal filter."* `scope`
    separates **who owns a view** from **who can see it**, which is the distinction that was missing:
    ownership still decides who may edit or delete it, and scope decides who may read and run it.

    `private` (the default, and what every existing row is) means author-only. `project` means anyone
    who can already read that project's registers — the read route requires the `viewer` role on the
    project, and every query is filtered by `project_id`, so a shared view cannot cross a project
    boundary or show its holder rows they could not already list.

    **Alerts are PER VIEWER as of v0.3.1109 — see `SavedViewSeen`.** This entry used to read: *"a
    shared view has a single 'last opened' timestamp; showing it in a second person's 🔔 feed would
    compute their 'new since' from the author's last visit and hand them a confidently wrong number.
    Per-viewer alerts need a per-viewer timestamp, which is a table this item does not add."* That
    was right about the defect and right about the fix, and the table now exists — so the `last_seen_at`
    column is GONE rather than left in place unread. A column that still looks authoritative and is
    not read is how a future reader "fixes" something by reading it again.
    """
    __tablename__ = "saved_views"
    #: Ownership is (project, module, user, name) — the docstring above says so, and until
    #: 2026-09-06 nothing enforced it. `save_view` reads with `.first()`, so a lost seeding race did
    #: not fail: it wrote a second row and the user's saved report forked in two, edited on one and
    #: run from the other.
    #: A unique INDEX, matching the migration — see the note on ElementVerification.
    __table_args__ = (Index("uq_saved_views_owner_name",
                            "project_id", "module", "user", "name", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    module: Mapped[str] = mapped_column(String, index=True)
    user: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    #: "private" (author-only) or "project" (anyone who can read this project's registers).
    scope: Mapped[str] = mapped_column(String, default="private", server_default="private")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SavedViewSeen(Base):
    """When ONE person last opened ONE saved view — the per-viewer half of the 🔔 alert feed.

    R22-REPORT-BUILDER item 4 shipped sharing (`SavedView.scope`) and deliberately stopped short of
    per-viewer alerts, because `saved_views.last_seen_at` was a single column on a single row: a
    project-scoped view in a second person's feed would have computed *their* "new since" from **the
    author's** last visit. That is the same confidently-wrong-number shape as the alert miscount item
    3 removed one layer down, so faking it would have reintroduced the defect the item had just fixed.

    One row per (view, viewer). The unique constraint is the point rather than housekeeping — two
    rows for one pair would make "when did I last look at this" ambiguous, and the feed would answer
    with whichever the query happened to return first.

    The owner is not special here: their own visits are rows in this table like anybody else's, seeded
    from the column this replaces. A design where the author's timestamp lived somewhere different
    would be two sources of truth for one question.

    **Deleting the view deletes these rows**, and it takes BOTH mechanisms below because neither is
    sufficient alone. The `ondelete="CASCADE"` is the correct schema and Postgres enforces it; SQLite
    does not, because this app never issues `PRAGMA foreign_keys=ON` — so on the desktop build the
    constraint would be a rule that is true in production and quietly false in the shipped app.
    `delete_view` therefore removes them explicitly as well. Without either, a deleted view left its
    viewers' identities and reading times behind forever, which is data nobody asked to keep.
    """
    __tablename__ = "saved_view_seen"
    __table_args__ = (UniqueConstraint("view_id", "user", name="uq_saved_view_seen_view_user"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    view_id: Mapped[str] = mapped_column(
        String, ForeignKey("saved_views.id", ondelete="CASCADE"), index=True)
    user: Mapped[str] = mapped_column(String, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EnumOption(Base):
    """E1 — a project-level custom option added to a module field's `select`/`multiselect`
    enum (e.g. a firm's own discipline/trade/type), so users extend dropdowns without editing
    JSON. Merged with the module.json options at read time. Keyed by project + module + field."""
    __tablename__ = "enum_options"
    #: `add_enum_option`'s docstring promises it "is idempotent against the JSON options + existing
    #: customs", and until 2026-09-06 the table had only three NON-unique indexes — so two people
    #: adding the same option at once both read "not present" and both inserted, and
    #: `list_enum_options` APPENDS without de-duplicating, which put the same value in the dropdown
    #: twice. A unique INDEX (not a UniqueConstraint) for the reason given on ElementVerification.
    __table_args__ = (Index("uq_enum_options_project_module_field_value",
                            "project_id", "module", "field", "value", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    module: Mapped[str] = mapped_column(String, index=True)
    field: Mapped[str] = mapped_column(String, index=True)
    value: Mapped[str] = mapped_column(String, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RecordAttachment(Base):
    """File attached to any GC module record (object bytes live in storage/MinIO)."""
    __tablename__ = "record_attachments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    module: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[str] = mapped_column(String, index=True)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    size: Mapped[int] = mapped_column(default=0)
    storage_key: Mapped[str] = mapped_column(String, nullable=False)
    uploaded_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RecordActivity(Base):
    """Per-record activity timeline shared by all GC modules (create/update/transition/link)."""
    __tablename__ = "record_activity"
    # The notifications feed filters project_id then orders by ts desc — a composite index turns that
    # index-scan + filesort into a single ordered range scan (the feed is polled frequently).
    __table_args__ = (Index("ix_record_activity_proj_ts", "project_id", "ts"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    module: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[str] = mapped_column(String, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    party: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Topic(Base):
    """An RFI / punchlist item / clash / info note. A *pin* is a Topic with an anchor."""
    __tablename__ = "topics"
    # A BCF topic guid is the identity the file carries, so a re-import must find the same row rather
    # than make a second one. An INDEX rather than a UniqueConstraint, matching
    # `uq_element_verifications_project_guid`: on Postgres the two are different objects and
    # `alembic check` compares them, on SQLite they are indistinguishable.
    __table_args__ = (Index("uq_topics_project_guid", "project_id", "guid", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    guid: Mapped[str] = mapped_column(String, default=_uuid, index=True)  # BCF topic guid
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)

    type: Mapped[str] = mapped_column(String, default="info")  # rfi|punch|clash|info
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open")
    priority: Mapped[str | None] = mapped_column(String, nullable=True)
    assignee: Mapped[str | None] = mapped_column(String, nullable=True)
    author: Mapped[str | None] = mapped_column(String, nullable=True)
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    labels: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # pin overlay: 3D anchor + the element GUID(s) it references.
    #
    # `none_as_null=True` on both, for the reason spelled out beside the register columns in
    # `modules_registry.py`: without it a Python `None` is stored as the JSON scalar `null`, which
    # is not SQL NULL, so `anchor IS NOT NULL` matches every row and the SQL half of
    # `pins.pin_where` selects the whole table as pin candidates.
    anchor: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)  # {x,y,z}
    element_guids: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    project: Mapped[Project] = relationship(back_populates="topics")
    comments: Mapped[list[Comment]] = relationship(back_populates="topic", cascade="all, delete-orphan")
    viewpoints: Mapped[list[Viewpoint]] = relationship(back_populates="topic", cascade="all, delete-orphan")
    attachments: Mapped[list[Attachment]] = relationship(back_populates="topic", cascade="all, delete-orphan")


class Comment(Base):
    __tablename__ = "comments"
    # BCF-COMMENT-ID: a comment's identity in a .bcfzip, separate from our primary key so a
    # re-import can match one. Before this column the exporter wrote `Guid = c.id` and the importer
    # threw the file's Guid away entirely, so every re-import appended the same comments again. The
    # migration backfills `guid := id`, which keeps every ALREADY EXPORTED file matching.
    __table_args__ = (Index("uq_comments_topic_guid", "topic_id", "guid", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    guid: Mapped[str] = mapped_column(String, default=_uuid, index=True)
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"), index=True)
    author: Mapped[str | None] = mapped_column(String, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    viewpoint_id: Mapped[str | None] = mapped_column(ForeignKey("viewpoints.id"), nullable=True)
    # TOPIC-LIFE threading: the parent comment's id (same topic; validated in the route — plain String,
    # not a self-FK, so SQLite batch-alter stays trivial)
    reply_to: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    topic: Mapped[Topic] = relationship(back_populates="comments")


class Viewpoint(Base):
    """Camera + clipping + visibility + components[guid] — restored by the viewer (guide §6)."""
    __tablename__ = "viewpoints"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    guid: Mapped[str] = mapped_column(String, default=_uuid, index=True)
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"), index=True)

    camera: Mapped[dict | None] = mapped_column(JSON, nullable=True)        # {type, position, target, fov}
    clipping_planes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    visibility: Mapped[dict | None] = mapped_column(JSON, nullable=True)    # {default_visibility, exceptions[guid]}
    components: Mapped[list | None] = mapped_column(JSON, nullable=True)    # selected element GUIDs
    snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)       # data-uri png (optional)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    topic: Mapped[Topic] = relationship(back_populates="viewpoints")


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"), index=True)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    size: Mapped[int] = mapped_column(Float, default=0)
    kind: Mapped[str] = mapped_column(String, default="file")  # drawing|photo|pdf|file
    storage_key: Mapped[str] = mapped_column(String, nullable=False)  # object-storage key/path
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    topic: Mapped[Topic] = relationship(back_populates="attachments")


class Job(Base):
    """JOB-QUEUE — one durable background job (queued → running → done | error). Heavy operations
    (full-model COBie export, bundles, generative runs) run through this instead of the request thread,
    and a process restart loses nothing: orphaned `running` rows re-queue on worker start (handlers are
    idempotent by contract). See `jobs.py`."""
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    state: Mapped[str] = mapped_column(String, default="queued", index=True)   # queued|running|done|error
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: JOB-WORKER-SCALE — last sign of life from the process running this job.
    #:
    #: Orphan recovery re-queued EVERY `running` row in the database, which was correct while exactly
    #: one process ever ran the queue. `docker compose --scale worker=3` is now documented in the
    #: compose file, and under it a booting worker re-queued jobs its siblings were mid-execution on,
    #: so the same mutating job ran in two processes at once. The compare-and-swap in `_claim_next`
    #: cannot help: it arbitrates who claims a `queued` row, and a row reset to `queued` underneath a
    #: live worker is exactly what it hands out.
    #:
    #: A claim stamps this; the running worker refreshes it. A row whose heartbeat has stopped is an
    #: orphan, one whose heartbeat is current belongs to somebody — that is the distinction recovery
    #: needs and had no way to make.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Audit log on all write endpoints — RFIs/punchlist are contractual records (guide §10)."""
    __tablename__ = "audit_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)
    method: Mapped[str | None] = mapped_column(String, nullable=True)
    path: Mapped[str | None] = mapped_column(String, nullable=True)
    topic_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ErrorLog(Base):
    """Captured errors for the admin observability feed — unhandled server exceptions (source=
    'server') and reported client-side JS errors (source='web'). Distinct from AuditLog (which is a
    business/compliance trail of user writes); this is the "what broke" log an operator checks.
    Retention-capped by errorlog.prune so it can never grow unbounded on the read-only prod tree."""
    __tablename__ = "error_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    source: Mapped[str] = mapped_column(String, nullable=False, default="server", index=True)  # server | web
    level: Mapped[str] = mapped_column(String, nullable=False, default="error")  # error | warning
    kind: Mapped[str | None] = mapped_column(String, nullable=True)          # exception class / event name
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    method: Mapped[str | None] = mapped_column(String, nullable=True)
    path: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    traceback: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ViewerLoadTiming(Base):
    """R39-VIEWER-OBS — one row per viewer model-load, so "the viewer loads slowly" becomes a number.

    **Its own table rather than a level on ErrorLog, and the reason is retention.** `errorlog.prune`
    trims to the newest `max_rows` GLOBALLY, not per source. Timings are emitted on every load while
    errors are rare, so sharing the table would mean a busy afternoon in the viewer silently evicting
    real errors from the operator's feed — the observability channel degrading the thing it shares a
    store with.

    `outcome` is the column that earns the table. A load can arrive without being SEEN: in the
    CANVAS-RESIZE bug the fetch returned 200, the worker parsed and the meshes existed while the
    canvas was 0x493, so nothing appeared. `invisible` is that case, `stalled` is a load that never
    produced a frame at all, and both are rows rather than absences — an instrument that only records
    successes is survivorship-biased against exactly the loads worth investigating.
    """
    __tablename__ = "viewer_load_timing"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    model_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    #: ok | invisible | stalled | failed
    outcome: Mapped[str] = mapped_column(String, nullable=False, default="ok", index=True)
    #: Coarse size band ("<1MB" … ">200MB", or "unknown" when the load died before the size was known).
    #: Indexed because the question this table exists to answer is always "p95 for THIS band".
    bucket: Mapped[str] = mapped_column(String, nullable=False, default="unknown", index=True)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetch_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parse_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_frame_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    canvas_w: Mapped[int | None] = mapped_column(Integer, nullable=True)
    canvas_h: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AppSetting(Base):
    """Admin-configured server settings (integration keys for AI / email / SSO). A value here
    overrides the matching env var. Secrets are write-only over the API. See settings_store."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class Template(Base):
    """A reusable set of records for a module — e.g. a pre-pour checklist or an inspection
    template (Procore parity). Apply it to a project to instantiate one record per item. Global
    (cross-project); `items` is a list of data blobs."""
    __tablename__ = "templates"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    module: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    items: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ModelVersion(Base):
    """A snapshot of a project's model at each publish — the GUID set + count, so versions can be
    diffed (added/removed elements). GUID-stable authoring makes the diff meaningful."""
    __tablename__ = "model_versions"
    # `version` is ALLOCATED as max+1 after a read, so without this two concurrent publishes compute
    # the same number and both insert it. That is not merely a duplicate row: `turnover.py` stamps
    # `record_model_version` — a bare integer — into a signed substantial-completion certificate, and
    # `versions.review` approves whichever of the two `.first()` returns, so "the record model" and
    # "the approved version" both become whichever row the database felt like. An INDEX rather than a
    # UniqueConstraint, matching its siblings: the two are different objects on Postgres and
    # indistinguishable on SQLite.
    __table_args__ = (Index("uq_model_versions_project_version", "project_id", "version",
                            unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    version: Mapped[int] = mapped_column(default=1)
    element_count: Mapped[int] = mapped_column(default=0)
    guids: Mapped[list] = mapped_column(JSON, default=list)
    # MODEL-DIFF: per-element fingerprint {guid: [name, ifc_class, type, storey, pset_hash, qto_hash]} so a
    # diff can detect *modified* elements (not just added/removed). Nullable — versions before this stay
    # added/removed-only. (_ensure_columns backfills the column on existing DBs.)
    fingerprints: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    # MODEL-PUBLISH (R18): the review gate ON TOP of the publish history — every snapshot starts
    # 'draft' (unreviewed), moves draft → in_review → approved (or back to draft on reject), with
    # who/when/why. The file pointer is untouched; this is the QA record ("issue drawings only from
    # approved versions").
    review_status: Mapped[str] = mapped_column(String, server_default="draft")
    reviewed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DrawingMarkup(Base):
    """A pin/redline note on a 2D sheet (plan/elevation/section). Stored in the sheet's intrinsic
    coordinate space (x,y) so it pans/zooms with the drawing. Can be promoted to a Topic (RFI)."""
    __tablename__ = "drawing_markups"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    sheet_id: Mapped[str] = mapped_column(String, index=True)   # e.g. "plan:02 - Floor"
    x: Mapped[float] = mapped_column(Float, default=0.0)         # anchor (first point) — pin overlay uses this
    y: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(String, nullable=True)
    topic_id: Mapped[str | None] = mapped_column(String, nullable=True)   # set when promoted to an RFI
    # Convergence: the 2D takeoff editor persists richer markups here too. kind = pin | distance | area |
    # count | rect | text | stamp; data carries the full geometry {pts, value, unit, page, text}.
    kind: Mapped[str] = mapped_column(String, default="pin")
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RefCounter(Base):
    """Per-(project, module) monotonic counter for human refs (RFI-001, …). A dedicated counter row
    incremented under a row lock — so concurrent creates never collide, and deleting a record never
    causes a later create to reuse a ref (which a COUNT(*)-based scheme did)."""
    __tablename__ = "ref_counters"
    project_id: Mapped[str] = mapped_column(String, primary_key=True)
    module: Mapped[str] = mapped_column(String, primary_key=True)
    n: Mapped[int] = mapped_column(Integer, default=0)


class Connection(Base):
    """An admin-registered data-source connection (postgres / supabase / procore). Secrets in
    `config` (DSN password, access token) are masked on read. See connectors."""
    __tablename__ = "connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)        # postgres | supabase | procore
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {dsn} or {access_token}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SyncSchedule(Base):
    """A recurring import from a Procore connection into a project's modules (auto-sync). A
    background loop runs due schedules; `last_result` holds the most recent run summary."""
    __tablename__ = "sync_schedules"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    connection_id: Mapped[str] = mapped_column(String, nullable=False)
    procore_project_id: Mapped[str] = mapped_column(String, nullable=False)
    kinds: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # ["rfi","submittal","change_event"]
    interval_minutes: Mapped[int] = mapped_column(default=60)
    enabled: Mapped[bool | None] = mapped_column(Boolean, default=True)
    push: Mapped[bool | None] = mapped_column(Boolean, default=False)  # two-way: also push back to Procore
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ElementVerification(Base):
    """Field verification of a model element against design (Argyle-style spatial QA, photo-anchored).
    Keyed by IFC GlobalId so it survives re-conversion. status: pending | installed | verified |
    deviation. Drives the install-coverage dashboard and the deviation log handed to operations."""
    __tablename__ = "element_verifications"
    #: The route docstring has always said "upserts by (project, guid)" — until 2026-09-06 the table
    #: had only NON-unique indexes on those columns, so two concurrent writers for one element both
    #: inserted and `scalar_one_or_none()` raised `MultipleResultsFound` on every read afterwards.
    #: A permanent 500 on one element, where the primary-key seeding races cost one transient one.
    #: A unique INDEX rather than a UniqueConstraint, and the two are not interchangeable here:
    #: SQLite cannot ALTER TABLE ADD CONSTRAINT at all, so a constraint could only be added by a
    #: batch copy-and-move rebuild — and `saved_views` below has an inbound FK that a rebuild would
    #: put at risk. An index enforces uniqueness identically on both engines and rebuilds nothing.
    #: It must MATCH the migration: declare a constraint here against an index in the database and
    #: `alembic check` reports drift forever. (It did; CI's Postgres job caught it.)
    __table_args__ = (Index("uq_element_verifications_project_guid",
                            "project_id", "guid", unique=True),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String, index=True)
    guid: Mapped[str] = mapped_column(String, index=True)
    ifc_class: Mapped[str | None] = mapped_column(String, nullable=True)
    storey: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="installed", index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo_key: Mapped[str | None] = mapped_column(String, nullable=True)  # storage key for a field photo
    #: 64-bit dHash of `photo_key`'s image, as 16 hex chars — R37-TESTED-UNWIRED, so
    #: `photo_cv.duplicate_of` can see one photo submitted against many elements without re-reading
    #: every stored photo on every upload. Hex, not an integer column: the hash is UNSIGNED 64-bit
    #: and would overflow a signed BIGINT on Postgres for half its range. NULL means "not hashed" —
    #: a row written before this column, or a photo no codec here could decode (iPhone HEIC) — and
    #: is deliberately distinct from "hashed and unlike anything else".
    photo_phash: Mapped[str | None] = mapped_column(String, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ShareToken(Base):
    """CLIENT-PORTAL — a revocable, read-only share token that grants a non-authenticated external
    stakeholder access to a *curated* project digest (readiness only; no record-level data). The token
    string is a strong random secret and IS the credential; there is no per-token password. Revoking
    (soft) stops access immediately. See client_portal.digest for exactly what a token can read."""
    __tablename__ = "share_tokens"
    token: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    # PORTAL-TXN phase 2: OPT-IN per token — the default digest exposes NO financials; only a token
    # minted with show_payments=True carries the owner-invoice payment schedule (amounts/status).
    show_payments: Mapped[bool] = mapped_column(Boolean, default=False)
    # R22-PUBLIC-VIEWER: OPT-IN per token, same shape as show_payments and for the same reason. Only a
    # token minted with show_model=True can fetch `{pid}/model.frag`; the default token cannot see
    # geometry at all.
    #
    # WHAT THIS DOES AND DOES NOT GRANT, because this is the sentence that gets misread later. It
    # serves the converted **geometry fragment** — shapes and placements. It does NOT serve
    # `{pid}/source.ifc`, which carries every property set, classification and GlobalId in the model
    # and is a different disclosure entirely. "Share the model" is ambiguous between those two and the
    # ambiguity is the risk, so the column is named for the narrow one and the route reads only that
    # key.
    show_model: Mapped[bool] = mapped_column(Boolean, default=False)


class ClientDecision(Base):
    """PORTAL-TXN — a client decision recorded through a share token: a timestamped, token-stamped
    approve/acknowledge/decline on a shared item (an estimate version, a change order, a selection…).
    NOT a payment and NOT an e-signature of record — a recorded client decision with status. Inputs are
    whitelisted + length-capped at the engine (public endpoint), and each token carries a hard decision
    cap so an unauthenticated holder can't grow the table unbounded."""
    __tablename__ = "client_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String, index=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    item_type: Mapped[str] = mapped_column(String)     # whitelisted: estimate|change_order|selection|…
    item_ref: Mapped[str] = mapped_column(String)      # the shared item's label/ref (capped)
    action: Mapped[str] = mapped_column(String)        # approved | acknowledged | declined
    client_name: Mapped[str | None] = mapped_column(String, nullable=True)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StartOrder(Base):
    """One full building model sold from the public start page (`start_sales`). `status` is pending, paid, refunded or disputed.
    No card details: those stay with Stripe. The buyer's key is not here either, because it is worked out from the id."""
    __tablename__ = "start_orders"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    request: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String, default="pending", index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String, default="usd")
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    payment_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    live: Mapped[bool] = mapped_column(Boolean, default=True)                  # false: paid with a Stripe test card
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)      # when an unpaid one was last asked about
    package_key: Mapped[str | None] = mapped_column(String, nullable=True)
    downloads: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

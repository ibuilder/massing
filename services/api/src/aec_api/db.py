"""Database setup. SQLite for dev; set DATABASE_URL to a Postgres DSN for prod (guide §7)."""
from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./aec.db")

if DATABASE_URL.startswith("sqlite"):
    _connect_args: dict = {"check_same_thread": False}
else:
    # Bound how long DB I/O can block — without this a black-holed DB (network partition / paused
    # host) makes every request (and the /ready probe) hang forever instead of failing fast.
    # connect_timeout bounds new connections; TCP keepalives bound an already-open pooled
    # connection whose peer has gone away (libpq detects the dead socket instead of waiting forever).
    _ct = int(os.environ.get("AEC_DB_CONNECT_TIMEOUT", "5"))
    _connect_args = {"connect_timeout": _ct, "keepalives": 1, "keepalives_idle": 5,
                     "keepalives_interval": 2, "keepalives_count": 2}
if DATABASE_URL.startswith("sqlite"):
    # SQLite uses a single-file lock; the default pool is fine (and QueuePool sizing is moot).
    _pool_kw: dict = {}
else:
    # Default SQLAlchemy pool (5 + 10 overflow) starves a multi-worker API under mega-project
    # concurrency — every request that touches the DB queues behind 15 connections. Size it from
    # the environment (per worker) and recycle idle connections so a long-lived pool doesn't hold
    # stale sockets. pool_timeout fails fast instead of hanging a request forever on pool exhaustion.
    _pool_kw = {
        "pool_size": int(os.environ.get("AEC_DB_POOL_SIZE", "10")),
        "max_overflow": int(os.environ.get("AEC_DB_MAX_OVERFLOW", "20")),
        "pool_recycle": int(os.environ.get("AEC_DB_POOL_RECYCLE", "1800")),
        "pool_timeout": int(os.environ.get("AEC_DB_POOL_TIMEOUT", "30")),
    }
engine = create_engine(DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True,
                       future=True, **_pool_kw)
if DATABASE_URL.startswith("sqlite"):
    from sqlalchemy import event as _event

    @_event.listens_for(engine, "connect")
    def _register_lower(dbapi_conn, _rec):  # pragma: no cover - exercised via query tests
        """Give SQLite the Unicode lowercasing Postgres already has.

        PAIR-FILTER compares a typed party name to a linked record's title case-insensitively, and
        SQLite's own `lower()` folds ASCII ONLY — `Ångström` and `ångström` do not match, measured.
        Postgres `lower()` folds the full range, so without this the SAME filter returns DIFFERENT
        rows on the two backends: the API test gate runs SQLite and production runs Postgres, which
        means the tested behaviour would not be the shipped behaviour. That is worse than either
        result on its own, and it is exactly the class of defect a test cannot show you.

        **`str.lower`, NOT `str.casefold`, and the difference is the whole point.** The first draft
        used `casefold` and justified it as "stricter, which is what a name comparison wants" — but
        casefold folds ß to ss and Postgres `lower()` does not, so `Straße` matched `STRASSE` on
        SQLite and not on Postgres. That FIXED the Å divergence and INTRODUCED a ß one: the same
        defect, in the same function, in the commit that claimed to have removed it. Measured:
        `'Straße'.casefold() == 'STRASSE'.casefold()` is True while `.lower()` on both is False.
        Matching Postgres is the contract; being cleverer than it is what broke parity.

        `deterministic=True` lets SQLite use the function in an index or a WHERE clause; it is safe
        because `str.lower` is pure.
        """
        dbapi_conn.create_function(
            "aec_lower", 1, lambda x: None if x is None else str(x).lower(), deterministic=True)


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_columns() -> None:
    """Additive, dbDelta-style schema sync: create_all never ALTERs existing tables, so add
    any model columns missing from already-created tables. Additive only — never drops.
    Keeps SQLite (dev) and Postgres (prod) in sync as the models gain nullable columns."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    existing = set(insp.get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            coltype = col.type.compile(engine.dialect)
            with engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'))


def _ensure_indexes() -> None:
    """Create any index defined on the models that's missing from an already-created table —
    create_all() only makes indexes for *new* tables, so this backfills new indexes (e.g. the
    module (project_id, workflow_state) composite) on existing DBs. Idempotent (checkfirst)."""
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            try:
                index.create(bind=engine, checkfirst=True)
            except Exception:        # noqa: BLE001 — never block startup on an index backfill
                pass


@contextlib.contextmanager
def _one_at_a_time() -> Iterator[None]:
    """Hold off every other process that is starting against the same Postgres database.

    `create_all` looks for each table and then creates it, so workers that start together on a new database all
    find nothing and all create, and every one but the first dies: measured, 3 of 4. The lock belongs to the
    connection, so a worker that is killed while holding it lets go. SQLite is one process and needs none."""
    if engine.dialect.name != "postgresql":
        yield
        return
    from sqlalchemy import NullPool, text
    # a connection of its own: one from the pool would leave nothing to work with where the pool holds one
    with create_engine(DATABASE_URL, connect_args=_connect_args, poolclass=NullPool).connect().execution_options(isolation_level="AUTOCOMMIT") as held:
        held.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _SCHEMA_LOCK})
        try:
            yield
        finally:
            held.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _SCHEMA_LOCK})


#: any fixed number the per-project locks (`pid_lock.advisory_key`) are not going to land on
_SCHEMA_LOCK = 7_206_110_734_551_203


def init_db() -> None:
    with _one_at_a_time():
        _init_db()


def _init_db() -> None:
    from sqlalchemy import inspect

    from . import (
        models,  # noqa: F401  (register mappers)
        modules,  # GC portal: register one mod_<key> table per module.json
    )
    modules.load_registry()
    # PERF-4 (TEST-FASTPATH): reconciliation only matters on an EXISTING db that predates a model
    # change. On a brand-new db, create_all() builds every table + its indexes current, so the
    # column/index sync is a pure no-op — an inspect round-trip per ~130 tables + a checkfirst per
    # index. Detect "fresh" BEFORE create_all (no known table present) and skip it. Every test spins
    # up a fresh SQLite db, so this is the bulk of the suite's per-test startup cost.
    known = {t.name for t in Base.metadata.sorted_tables}
    pre_existing = set(inspect(engine).get_table_names()) & known
    Base.metadata.create_all(bind=engine)
    if pre_existing:                      # an upgrade path: some tables predate this build → reconcile
        _ensure_columns()
        _ensure_indexes()
    # Postgres-only: GIN index behind the module full-text search (`@@`). No-op on SQLite.
    modules.ensure_fts_indexes(engine)
    # load admin-configured integration settings into the in-process cache
    from . import settings_store
    with SessionLocal() as _s:
        settings_store.load(_s)

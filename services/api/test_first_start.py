"""Can the production stack start on an empty database?

`docker-compose.yml` runs the API with four workers. Each calls `init_db()`, which looks for every table and creates the missing
ones, so on a new Postgres they all found nothing, all created, and three of four died with "already exists". This starts four
real processes on a database that did not exist a moment ago, several times over, and then takes the lock away and requires the
crash to come back: without that, a machine slow enough to start them one after another would pass.

With no server it asserts that `.github/workflows/db-migrations.yml` still runs this file with `AEC_PG_REQUIRED`.
Run: PYTHONPATH=src:../data/src python test_first_start.py      with a server: PGHOST=... PGUSER=... AEC_PG_REQUIRED=1"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import uuid

import yaml

WORKERS, ROUNDS = 4, 3
steps = [s for job in yaml.safe_load(pathlib.Path("../../.github/workflows/db-migrations.yml").read_text(encoding="utf-8"))["jobs"].values() for s in job["steps"]]
mine = [s for s in steps if "test_first_start.py" in s.get("run", "")]
assert len(mine) == 1 and mine[0]["env"].get("AEC_PG_REQUIRED") == "1" and not mine[0].get("if") and not mine[0].get("continue-on-error"), "the workflow no longer runs this against a server"

if not os.environ.get("PGHOST"):
    assert not os.environ.get("AEC_PG_REQUIRED"), "a server was promised and PGHOST is not set"
    print("FIRST START: no server here; the workflow that has one still runs this")
    sys.exit(0)

import psycopg  # noqa: E402
from sqlalchemy import URL  # noqa: E402

_START = "import contextlib, sys\nfrom aec_api import db\n{}\nsys.stdin.readline()\ndb.init_db()\n"
_NO_LOCK = "db._one_at_a_time = contextlib.nullcontext"


def start_together(change: str = "") -> list[int]:
    """The exit codes of four processes let go at once on a new database."""
    name = f"first_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(dbname="postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
        try:
            url = URL.create("postgresql+psycopg", os.environ.get("PGUSER"), os.environ.get("PGPASSWORD"), os.environ["PGHOST"], int(os.environ.get("PGPORT", 5432)), name)
            env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False),
                   "AEC_DB_POOL_SIZE": "1", "AEC_DB_MAX_OVERFLOW": "0", "AEC_DB_POOL_TIMEOUT": "5"}      # the smallest pool there is
            made = [subprocess.Popen([sys.executable, "-c", _START.format(change)], env=env, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) for _ in range(WORKERS)]
            for p in made:
                p.stdin.write(b"go\n")
                p.stdin.flush()
            codes = [p.wait(timeout=180) for p in made]
            if not change:
                with psycopg.connect(dbname=name) as c:
                    assert c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'").fetchone()[0] > 100
            return codes
        finally:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


for _ in range(ROUNDS):
    assert start_together() == [0] * WORKERS, "a worker died starting on an empty database"
assert any(any(start_together(_NO_LOCK)) for _ in range(ROUNDS)), "without the lock nothing fails either, so this proves nothing"
print(f"FIRST START OK - {WORKERS} workers started together on an empty Postgres {ROUNDS} times; without the lock they crash")

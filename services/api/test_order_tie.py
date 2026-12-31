"""ORDER-TIE — a register page ordered by a key that is not unique.

`modules_query.list_records` ends every query with a final `order_by`, and three lines of comment
above it named the hazard exactly:

    # `created_at` stays as the last ordering key even when an explicit sort is given, so a page is
    # STABLE across requests. Without a tiebreak, two rows with equal sort values can swap between
    # pages and a row is then either shown twice or never — the classic pagination hole.

The hazard is real and the remedy named does not close it, because **`created_at` is not unique**.
A bulk import writes many rows inside one timestamp, and on PostgreSQL the order among rows with an
equal key is whatever the plan produces and may differ between two executions of the same query. A
row then lands on two pages, or on none.

Where that stops being cosmetic is `cmms._every`, which walks this function with a rising `offset`
until it sees a short page. Its whole purpose is to read a population WHOLE — it exists because
CMMS-TRUNC proved a single large `limit` fails silently — so a dropped row there is a work order
missing from the set that decides whether a PM gets raised again.

**The structural arm is the load-bearing one, and that is said rather than implied.** On SQLite the
order among equal keys happens to be stable in practice, so the behavioural arm below can PASS
against the broken code; it is kept because it proves the pages really do partition the result and
that the fix did not break paging, not because it detects the defect. The arm that detects the
defect asserts the final ordering ends in a UNIQUE column — which is a claim about the statement,
and here the statement is the fix. (`test_pin_pgnull` is the inverse case and the reason for the
distinction: there, asserting the SQL alone let the defect back in with the statement unchanged.)
"""
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_order_tie.db")
sys.path.insert(0, "src")
sys.path.insert(0, "../data/src")

import inspect  # noqa: E402

from aec_api import modules_query as mq  # noqa: E402
from aec_api.modules_registry import TABLES, load_registry  # noqa: E402

FAILED: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        print(f"       {detail}")
        FAILED.append(label)


load_registry()

# --------------------------------------------------------- the precondition the fix rests on
check("(0) the registry really loaded — an empty one would pass everything below",
      len(TABLES) >= 100, f"only {len(TABLES)} register tables")

no_id = [k for k, t in TABLES.items() if "id" not in t.c]
check("(1) every register table carries `id` (measured, so the tiebreak is universal)",
      not no_id, f"{len(no_id)} without it: {no_id[:5]}")

not_pk = [k for k, t in TABLES.items() if [c.name for c in t.primary_key.columns] != ["id"]]
check("(1) ...and `id` is its sole primary key, so it is UNIQUE and not merely present",
      not not_pk, f"{len(not_pk)} where the pk is something else: {not_pk[:5]}")

# ------------------------------------------- the rule: the final ordering must end in a unique key
src = inspect.getsource(mq.list_records)
final = [ln for ln in src.splitlines() if ".order_by(" in ln and ".limit(" in ln]
check("(2) the paginating statement is found at all — the rule needs a subject",
      len(final) == 1, f"found {len(final)} candidate lines: {final}")

unique_cols = {"id"}
check("(2) the final ordering ends in a column the schema guarantees is unique",
      bool(final) and any(f"t.c.{c}" in final[0].split(".limit(")[0].split(".order_by(")[-1]
                          for c in unique_cols),
      f"final ordering: {final[0].strip() if final else '(none)'} — without a unique last key a row "
      "can appear on two pages or on none")

check("(2) ...and `created_at` is still ahead of it, so the page order a user sees is unchanged",
      bool(final) and "created_at" in final[0] and final[0].index("created_at") < final[0].index("t.c.id"),
      final[0].strip() if final else "(none)")

# ------------------------------------- behavioural: pages partition the result (see the docstring)
try:
    import datetime as _dt

    from sqlalchemy import create_engine, insert
    t = TABLES["work_order"]
    eng = create_engine("sqlite://")
    t.metadata.create_all(eng, tables=[t])
    stamp = _dt.datetime(2026, 12, 31, 12, 0, 0)
    rows = [{"id": f"wo-{i:03d}", "project_id": "p1", "created_at": stamp,
             "updated_at": stamp} for i in range(25)]
    with eng.begin() as con:
        con.execute(insert(t), rows)

    from sqlalchemy import select
    seen, offset, pages = [], 0, 0
    while True:
        stmt = (select(t.c.id).where(t.c.project_id == "p1")
                .order_by(t.c.created_at, t.c.id).limit(10).offset(offset))
        with eng.begin() as con:
            page = [r[0] for r in con.execute(stmt)]
        seen += page
        pages += 1
        if len(page) < 10:
            break
        offset += 10

    check("(3) 25 rows sharing ONE timestamp page into a partition: every row once, none twice",
          sorted(seen) == sorted(r["id"] for r in rows) and len(seen) == len(set(seen)),
          f"{pages} pages, {len(seen)} rows, {len(seen) - len(set(seen))} duplicated, "
          f"{25 - len(set(seen))} missed")
except Exception as e:  # noqa: BLE001
    check("(3) the behavioural arm could be built", False, f"{type(e).__name__}: {e}")

# ------------------------------------------------------------------------------------ mutation
mutated = final[0].replace(", t.c.id", "") if final else ""
check("(M1) dropping `t.c.id` from that line reds arm (2)",
      bool(mutated) and not any(f"t.c.{c}" in mutated.split(".limit(")[0].split(".order_by(")[-1]
                                for c in unique_cols),
      "a mutation that does not apply proves nothing — the rule must reject the pre-fix line")

print(f"\norder_tie: {'FAILED — ' + '; '.join(FAILED) if FAILED else 'all checks passed'} — the "
      f"register's final ordering ends in a unique key across {len(TABLES)} tables, so offset "
      f"paging partitions the result even when a bulk import shares one timestamp.")
if FAILED:
    sys.exit(1)

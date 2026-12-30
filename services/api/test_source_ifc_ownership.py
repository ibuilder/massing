"""A client may not point `Project.source_ifc` at a file that is not that project's own model.

`source_ifc` is a server-side path. `POST /projects` and `PATCH /projects/{pid}` accepted any string for
it, and three routes return the file's raw bytes, so an authenticated user could create a project over
any file the API process can read and download it (CWE-73). Reported privately by Ugur Celik (@ucsurf).

Runs the real FastAPI + SQLAlchemy stack with AEC_RBAC=1. Two things are asserted beyond the report:

  * **"inside IFC_DIR" is not the rule.** Every tenant's model lives there, so a containment check alone
    still hands one project another project's IFC. The rule is that the path belongs to THIS project.
  * **a row written before the fix is still a row.** Refusing new values does nothing for a pointer
    already stored, so each door that returns or opens the file is driven with one planted in the database.

Run: PYTHONPATH="src:../data/src" python test_source_ifc_ownership.py
"""
import io
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

for _p in ("./test_source_own.db",):
    Path(_p).unlink(missing_ok=True)
for _d in ("./test_storage_source_own", "./test_ifc_source_own"):
    shutil.rmtree(_d, ignore_errors=True)
os.environ["DATABASE_URL"] = "sqlite:///./test_source_own.db"
os.environ["STORAGE_DIR"] = "./test_storage_source_own"
os.environ["IFC_DIR"] = "./test_ifc_source_own"
os.environ["AEC_RBAC"] = "1"
os.environ["AEC_TRUST_XUSER"] = "1"          # identify callers by header; RBAC itself stays enforced
os.environ["AEC_AUTOSYNC"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import source_paths  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.models import Project  # noqa: E402

FAILED = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"   {detail}" if detail and not ok else ""))
    if not ok:
        FAILED.append(label)


MARK = b"NOT-YOUR-FILE-7f3a"
tmp = Path(tempfile.mkdtemp())
secret = tmp / "service.env"
secret.write_bytes(MARK)
ALICE, MALLORY = {"X-User": "alice@example.com"}, {"X-User": "mallory@example.com"}


def plant(pid, path):
    """Store a pointer directly, as a row written before the fix would have it."""
    with SessionLocal() as db:
        db.get(Project, pid).source_ifc = str(path)
        db.commit()


def stored(pid):
    with SessionLocal() as db:
        return db.get(Project, pid).source_ifc


def leaks(resp):
    """True if the marker is in the body, looking inside zip members (which are deflated)."""
    if MARK in resp.content:
        return True
    if resp.content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            return any(MARK in z.read(n) for n in z.namelist())
    return False


with TestClient(app) as c:
    # Alice's project, with a real server-written model.
    a = c.post("/projects", json={"name": "Alice"}, headers=ALICE).json()["id"]
    r = c.post(f"/projects/{a}/model/ensure", headers=ALICE)
    check("the server can still create a project's model", r.status_code < 300, r.text[:200])
    alice_ifc = stored(a)
    r = c.get(f"/projects/{a}/source.ifc", headers=ALICE)
    check("and its owner can still download it", r.status_code == 200 and b"ISO-10303-21" in r.content[:200],
          f"{r.status_code}")
    check("and export it as a container",
          c.get(f"/projects/{a}/bundle", headers=ALICE).status_code == 200)

    # --- the reported path -------------------------------------------------------------------------
    r = c.post("/projects", json={"name": "x", "source_ifc": str(secret)}, headers=MALLORY)
    check("create refuses a caller-supplied source path", r.status_code == 400, f"{r.status_code}")
    if r.status_code == 201:
        got = c.get(f"/projects/{r.json()['id']}/source.ifc", headers=MALLORY)
        check("...and the file is not downloadable", not leaks(got), "EXPLOIT: file contents returned")

    m = c.post("/projects", json={"name": "Mallory"}, headers=MALLORY).json()["id"]
    sibling = Path("./test_ifc_source_own") / m
    link = sibling / "link.ifc"
    sibling.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(secret.resolve())
    except OSError:
        link = None                          # unprivileged Windows cannot create one
    bad = {"a file outside IFC_DIR": str(secret), "another project's model": alice_ifc,
           "a traversal out of its own directory": str(sibling / ".." / a / "source.ifc"),
           "IFC_DIR itself": "./test_ifc_source_own", "a NUL": "a\x00b"}
    if link:
        bad["a symlink out of its own directory"] = str(link)
    for what, value in bad.items():
        r = c.patch(f"/projects/{m}", json={"source_ifc": value}, headers=MALLORY)
        check(f"patch refuses {what}", r.status_code == 400 and stored(m) is None,
              f"{r.status_code} stored={stored(m)!r}")

    # --- what must keep working --------------------------------------------------------------------
    r = c.patch(f"/projects/{a}", json={"source_ifc": alice_ifc, "name": "Alice 2"}, headers=ALICE)
    check("patch accepts the project's own model", r.status_code == 200 and r.json()["name"] == "Alice 2",
          r.text[:200])
    r = c.patch(f"/projects/{m}", json={"name": "Mallory 2"}, headers=MALLORY)
    check("patch without source_ifc is untouched", r.status_code == 200, r.text[:200])
    data = c.get(f"/projects/{a}/bundle", headers=ALICE).content
    r = c.post("/projects/import-bundle", files={"file": ("a.mass", data)}, headers=ALICE)
    check("a container imports", r.status_code < 300, f"{r.status_code} {r.text[:200]}")
    if r.status_code < 300:
        r = c.get(f"/projects/{r.json()['id']}/source.ifc", headers=ALICE)
        check("and the imported project's model downloads (the `<pid>_<name>` layout)",
              r.status_code == 200, f"{r.status_code}")

    # --- rows already stored -----------------------------------------------------------------------
    for what, value in (("an outside file", secret), ("another project's model", alice_ifc)):
        plant(m, value)
        r = c.get(f"/projects/{m}/source.ifc", headers=MALLORY)
        check(f"stored pointer to {what}: download refuses", r.status_code == 409, f"{r.status_code}")
        for door in ("bundle", "closeout/package.zip"):
            r = c.get(f"/projects/{m}/{door}", headers=MALLORY)
            names = zipfile.ZipFile(io.BytesIO(r.content)).namelist() if r.status_code == 200 else []
            check(f"stored pointer to {what}: {door} omits it",
                  r.status_code == 200 and not leaks(r)
                  and not any(n.startswith("geometry/") and n != "geometry/model.frag" or n == "as-built/model.ifc"
                              for n in names), f"{r.status_code} {names}")
        r = c.get(f"/projects/{m}/export/subset.ifc?query=IfcProject", headers=MALLORY)
        check(f"stored pointer to {what}: subset export refuses", r.status_code == 409, f"{r.status_code}")
        r = c.get(f"/projects/{m}/drawings/schedules", headers=MALLORY)
        check(f"stored pointer to {what}: authoring reads refuse", r.status_code in (404, 409), f"{r.status_code}")
    with SessionLocal() as db:
        check("the startup audit names exactly the planted row", source_paths.unowned(db) == [m],
              str(source_paths.unowned(db)))
    r = c.patch(f"/projects/{m}", json={"source_ifc": None}, headers=MALLORY)
    check("a bad pointer can still be cleared", r.status_code == 200 and stored(m) is None)

shutil.rmtree(tmp, ignore_errors=True)
print()
if FAILED:
    print("FAILED:", ", ".join(FAILED))
    sys.exit(1)
print("source_ifc_ownership OK: a project can only point at, return or open its own model")

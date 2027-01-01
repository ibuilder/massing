"""ATTACH-SEALED — a BCF topic attachment was WRITE-ONLY in production, and no test could see it.

`Attachment` (the BCF topic attachment: the site photo or marked-up PDF that hangs off an RFI, a
punch item or a clash) has **no `project_id` column**. It is keyed to a topic, and the topic carries
the project. Both access guards in `routers/bim.py` asked the attachment for one anyway, with
`getattr(a, "project_id", None)` — which is not a lenient read of a sometimes-absent field. It is a
**constant None**, so `_download_allowed` reached its RBAC branch with `pid is None` and refused
every caller. Measured end to end against a project's own `admin`:

    POST attachment  201     list  200     signed-url  403     download  403
    detail: "not a member of this attachment's project"   <- said to a member

So a photo could be attached to a punch item and its bytes could never be retrieved by anybody, in
production, for ever. **The upload half worked, which is what made it look alive.**

THREE THINGS KEPT IT INVISIBLE, and they are the reusable part.

1. **`getattr` with a default turns a missing column into a plausible value.** A plain
   `a.project_id` raises `AttributeError` on the first request and is fixed within the hour. The
   defensive default converted a loud failure into a silent, permanent 403 — *a default is a claim
   that absence is normal, and nobody re-checked whether it was.*

2. **The guard was asserted only in the configuration where it does nothing.** `RBAC_ON` is
   `os.environ.get("AEC_RBAC") == "1"`, unset in the suite, so every existing test of these routes
   ran through `not rbac.RBAC_ON` and short-circuited to allowed. The same shape as
   `test_pid_lock_pgxproc`: a property exercised only where it is vacuous. This file therefore sets
   `AEC_RBAC=1` — the arms below are worth nothing without it.

3. **The route-reachability gate could not see the routes at all.** `_wired_probe` reduces a path to
   its last static segment when every earlier segment is a parameter, so
   `/projects/{pid}/topics/{tid}/attachments` and `/attachments/{aid}/download` produce the probes
   `attachments` and `download` — which are *also* the probes of the module-record routes that do
   have callers. Measured: neither BCF route is flagged, in `KNOWN_UNCALLED`, or in the derived
   blind spot. The blind-spot derivation exists precisely to catch what the leaf rule cannot see,
   and for an all-parameter path it shares the leaf rule's failure mode exactly. *A parity check
   between two derivations that share a failure mode is not a check.* Repaired in
   `test_route_reachability.py`; the arms for that live there, beside the rule.

**THE SHARPEST PART IS THAT THE SAME EXPRESSION IS CORRECT ONE FILE AWAY.**
`routers/modules.py`'s record-attachment download reads `getattr(att, "project_id", None)` off
`RecordAttachment`, which DOES carry the column, and its comment says it gates "like bim.py's
attachment download". The pattern was copied FROM the broken site to one where the model happens to
make it sound. One expression, vacuous in one place and correct in the other, and the `getattr`
default is what makes the difference unreadable from the call site. Arm ⑧ pins that asymmetry from
the metadata, because it is the entire reason the surviving instance is not this defect.

Run: PYTHONPATH=src:../data/src ./.venv/bin/python test_attach_sealed.py
"""
from __future__ import annotations

import io
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_attach_sealed.db"
os.environ["STORAGE_DIR"] = "./test_storage_attach_sealed"
os.environ["AEC_RBAC"] = "1"          # (2) above: without this every arm below is vacuous
os.environ["AEC_TRUST_XUSER"] = "1"   # act as a named user, so a 403 is about the ROUTE not identity
for _f in ("./test_attach_sealed.db",):
    if os.path.exists(_f):
        os.remove(_f)

import ast  # noqa: E402
import pathlib  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect as sa_inspect  # noqa: E402

from aec_api import models as M  # noqa: E402
from aec_api import rbac  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.routers import bim  # noqa: E402

FAILED: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    """One assertion, printing what was MEASURED beside a failure rather than the expectation."""
    print(("PASS  " if ok else "FAIL  ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        FAILED.append(name)


# --- the analyser: a mapped model asked for an attribute it does not have -----------------------
#
#: Resolved from `aec_api.models` rather than listed, so a new model is in the population the day it
#: is written.
MAPPED: dict[str, type] = {n: o for n, o in vars(M).items()
                           if isinstance(o, type) and hasattr(o, "__table__")}


def model_attrs(cls: type) -> set[str]:
    """Every name a read of `cls` could legitimately resolve: columns, relationships, hybrids, and
    plain Python attributes/properties. Deliberately generous — the finding is an attribute that
    exists NOWHERE on the class, so a false negative here is safer than a false positive."""
    return set(sa_inspect(cls).attrs.keys()) | {k for k in dir(cls) if not k.startswith("_")}


def _bound_models(fn: ast.AST, name: str) -> set[str]:
    """Which mapped class is local `name` bound to in this function?

    Only `db.get(Model, ...)` / `db.query(Model)` bindings resolve. **That narrowness is the whole
    reason this rule needs no exemption list.** There are 186 string-literal `getattr` calls under
    `src/aec_api`, and the great majority read ifcopenshell entities (`Name`, `GlobalId`,
    `Elevation`, `OverallWidth`), where a default is genuinely correct because IFC entities really do
    vary by schema. A rule over all of them would need a large exemption list, and *a rule that needs
    an exemption list is a rule whose population is wrong* (NO-RESPELLED-SHAPES paid for that).
    An unresolvable receiver is evidence it is not a mapped model, so it is SKIPPED rather than
    failed closed — the population is "reads against a mapped model", not "reads".
    """
    found: set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            targets = n.targets
        elif isinstance(n, ast.AnnAssign) and n.target is not None:
            targets = [n.target]
        else:
            continue
        if n.value is None:
            continue
        bound = [e.id for t in targets for e in ast.walk(t) if isinstance(e, ast.Name)]
        if name not in bound:
            continue
        for c in ast.walk(n.value):
            if isinstance(c, ast.Call):
                meth = c.func.attr if isinstance(c.func, ast.Attribute) else None
                if (meth in ("get", "query") and c.args and isinstance(c.args[0], ast.Name)
                        and c.args[0].id in MAPPED):
                    found.add(c.args[0].id)
    return found


def constant_default_reads(source: str, label: str) -> tuple[list[str], int]:
    """(findings, population) — getattr reads against a mapped model, and those asking for an
    attribute the model does not have, which therefore ALWAYS return the default."""
    findings: list[str] = []
    population = 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [f"{label}: does not parse"], 0
    for fn in [x for x in ast.walk(tree)
               if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for n in ast.walk(fn):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "getattr" and len(n.args) >= 2
                    and isinstance(n.args[0], ast.Name)
                    and isinstance(n.args[1], ast.Constant)
                    and isinstance(n.args[1].value, str)):
                continue
            attr = n.args[1].value
            for cls_name in _bound_models(fn, n.args[0].id):
                population += 1
                if attr not in model_attrs(MAPPED[cls_name]):
                    findings.append(f"{label}:{n.lineno}  "
                                    f"{n.args[0].id}:{cls_name}.{attr} is ALWAYS the default")
    return findings, population


_SRC = pathlib.Path(__file__).resolve().parent / "src" / "aec_api"

print("--- the capability, under the configuration production runs in -------------------------")
check("RBAC is actually ON for this file -- every arm below is vacuous without it",
      rbac.RBAC_ON is True, f"RBAC_ON={rbac.RBAC_ON}")

with TestClient(app) as c:
    OWNER = {"X-User": "alice"}       # creates the project, so is enrolled on it
    STRANGER = {"X-User": "bob"}      # a real user, on no project
    pid = c.post("/projects", json={"name": "attach-sealed"}, headers=OWNER).json()["id"]
    tid = c.post(f"/projects/{pid}/topics",
                 json={"type": "punch", "title": "Cracked slab at grid C4"},
                 headers=OWNER).json()["id"]
    up = c.post(f"/projects/{pid}/topics/{tid}/attachments",
                files={"file": ("slab.jpg", io.BytesIO(b"\xff\xd8\xff" + b"x" * 400), "image/jpeg")},
                data={"kind": "photo"}, headers=OWNER)
    check("a member can ATTACH a site photo to a punch item", up.status_code == 201, up.status_code)
    aid = up.json()["id"] if up.status_code == 201 else ""

    # ⑨ the list route's shape. It was `.all()` in NO ORDER with no cap, returning a bare list, so a
    #    screen could only ever print the length of the page it was handed. Two more photos go on,
    #    because order cannot be observed with one row.
    for _n in ("week2.jpg", "week3.jpg"):
        c.post(f"/projects/{pid}/topics/{tid}/attachments",
               files={"file": (_n, io.BytesIO(b"\xff\xd8\xff" + b"y" * 300), "image/jpeg")},
               data={"kind": "photo"}, headers=OWNER)
    lj = c.get(f"/projects/{pid}/topics/{tid}/attachments", headers=OWNER).json()
    check("(9) the list carries the topic's REAL total beside the page, not just the page",
          lj.get("total") == 3 and lj.get("truncated") is False,
          f"total={lj.get('total')} truncated={lj.get('truncated')} "
          f"page={len(lj.get('attachments', []))}")
    check("(9) newest first -- the photo somebody opened the item to see is at the top",
          [a["filename"] for a in lj["attachments"]] == ["week3.jpg", "week2.jpg", "slab.jpg"],
          [a["filename"] for a in lj.get("attachments", [])])

    # ⑨b the cap must keep the NEWEST rows. Proved by lowering the cap rather than uploading 201
    #     files: `order_by(asc).limit()` is the shape that silently hides everything after row N,
    #     and uploading past a 200-row cap would make this file slow without making it stronger.
    import aec_api.routers.bim as _bim_mod
    _cap = _bim_mod.MAX_TOPIC_ATTACHMENTS
    try:
        _bim_mod.MAX_TOPIC_ATTACHMENTS = 2
        cj = c.get(f"/projects/{pid}/topics/{tid}/attachments", headers=OWNER).json()
    finally:
        _bim_mod.MAX_TOPIC_ATTACHMENTS = _cap
    check("(9b) with the cap at 2 the page holds the TWO NEWEST and says it is truncated",
          [a["filename"] for a in cj.get("attachments", [])] == ["week3.jpg", "week2.jpg"]
          and cj.get("total") == 3 and cj.get("truncated") is True,
          f"{[a['filename'] for a in cj.get('attachments', [])]} total={cj.get('total')} "
          f"truncated={cj.get('truncated')}")

    # ① the half that was broken: can anyone get the bytes back out?
    sg = c.get(f"/attachments/{aid}/signed-url", headers=OWNER)
    dl = c.get(f"/attachments/{aid}/download", headers=OWNER)
    check("(1) a member can MINT a signed URL for it   [was 403 for everyone]",
          sg.status_code == 200, f"{sg.status_code} {sg.text[:90]}")
    check("(1) a member can DOWNLOAD it                [was 403 for everyone]",
          dl.status_code == 200, f"{dl.status_code} {dl.text[:90]}")
    signed = (sg.json() if isinstance(sg.json(), str) else
              (sg.json() or {}).get("url", "")) if sg.status_code == 200 else ""
    check("(1)   ...and the minted URL actually serves the bytes",
          bool(signed) and c.get(signed, headers=OWNER).status_code == 200, signed[:60])

    # ② the guard must still GUARD -- a fix that opens the door to everyone is worse than the bug
    sg_b = c.get(f"/attachments/{aid}/signed-url", headers=STRANGER)
    dl_b = c.get(f"/attachments/{aid}/download", headers=STRANGER)
    check("(2) a NON-member still cannot mint a signed URL",
          sg_b.status_code == 403, sg_b.status_code)
    check("(2) a NON-member still cannot download it", dl_b.status_code == 403, dl_b.status_code)
    with SessionLocal() as _s:
        _bob_role = rbac.role_for(_s, pid, "bob")
        _alice_role = rbac.role_for(_s, pid, "alice")
    check("(2)   ...and the two really are a member and a stranger, so (1) and (2) are about the "
          "guard rather than about identity",
          _bob_role is None and _alice_role is not None,
          f"alice={_alice_role!r} bob={_bob_role!r}")

    # ③ a valid signature is a BEARER capability by design (`_download_allowed`'s own docstring).
    #    Pinned so that "tighten the download guard" cannot silently break every signed link that
    #    an <a href> or an e-mail already carries, without someone deciding to.
    check("(3) a valid signature serves a non-member -- a signed URL is a bearer capability",
          bool(signed) and c.get(signed, headers=STRANGER).status_code == 200)

    # ④ MUTATION: reinstate the defect behaviourally. Without this, (1) could be passing because of
    #    something other than the pid resolution -- the arm would measure the harness, not the fix.
    _real = bim.attachment_pid
    try:
        bim.attachment_pid = lambda db, a: None          # exactly what the getattr used to yield
        m_sg = c.get(f"/attachments/{aid}/signed-url", headers=OWNER)
        m_dl = c.get(f"/attachments/{aid}/download", headers=OWNER)
    finally:
        bim.attachment_pid = _real
    check("(4) MUTATION pid->None reinstates the shipped defect: the MEMBER is refused again",
          (m_sg.status_code, m_dl.status_code) == (403, 403), (m_sg.status_code, m_dl.status_code))
    check("(4)   ...and the tree is restored afterwards",
          c.get(f"/attachments/{aid}/download", headers=OWNER).status_code == 200)

print("--- the class, derived rather than listed ----------------------------------------------")
_all_findings: list[str] = []
_population = 0
for _f in sorted(_SRC.rglob("*.py")):
    f, pop = constant_default_reads(_f.read_text(encoding="utf-8"),
                                    str(_f.relative_to(_SRC.parent.parent)))
    _all_findings += f
    _population += pop

# ⑦ FIRST, so a zero below is a measurement rather than an empty walk. A check whose expected
#    answer is zero is the easiest kind to break silently (NO-RESPELLED-SHAPES).
check("(7) the analyser still RESOLVES mapped-model reads in the real tree (floor 5)",
      _population >= 5, f"resolved {_population} read/s against a mapped model")
check("(5) no guard reads an attribute its mapped model does not have",
      not _all_findings, _all_findings[:4])

# ⑥ PROOF OF REACH -- the shipped defect's exact shape, frozen here rather than fetched from git
#    history (`test_gap_records` paid for a replay that depended on clone depth). The MODEL is live
#    on purpose: if somebody gives `Attachment` a real `project_id`, this stops being a defect and
#    the replay should stop finding it -- which is why its premise is asserted first.
check("(6) the replay's premise holds: Attachment still has no project_id column",
      "project_id" not in {c.name for c in M.Attachment.__table__.columns},
      "if this fails, the column was added -- retire the replay deliberately, do not delete it")
_PRE_FIX = '''
def download_attachment(aid, request, db, user):
    a = db.get(Attachment, aid)
    if not a:
        raise HTTPException(404, "attachment not found")
    if not _download_allowed(request, db, getattr(a, "project_id", None), user):
        raise HTTPException(403, "not a member of this attachment's project")
    return range_response(request, a.storage_key)
'''
_replay, _replay_pop = constant_default_reads(_PRE_FIX, "<shipped 2026-12-31>")
check("(6) the analyser RE-FINDS the shipped defect in its frozen pre-fix form",
      len(_replay) == 1 and "Attachment.project_id" in _replay[0], _replay or "found nothing")
check("(6)   ...and it is the SAME analyser that reported the tree clean (same population walk)",
      _replay_pop == 1, f"population in the replay: {_replay_pop}")

# ⑧ The surviving instance one file away is sound for a reason, not by luck -- and the reason is a
#    fact about the schema, so it is read from the schema.
print("--- the asymmetry that made the copy look safe ------------------------------------------")
check("(8) RecordAttachment DOES carry project_id, which is why modules.py's identical getattr is "
      "correct there", "project_id" in {c.name for c in M.RecordAttachment.__table__.columns})
check("(8)   ...and Attachment does NOT, which is why the identical expression was vacuous here",
      "project_id" not in {c.name for c in M.Attachment.__table__.columns})

print()
if FAILED:
    print(f"attach_sealed: {len(FAILED)} FAILED")
    for n in FAILED:
        print("   -", n)
    raise SystemExit(1)
print("attach_sealed: all checks passed — a topic attachment can be retrieved by a member, still "
      "cannot by a stranger, the pid-resolution mutation reds arm (1), and the constant-default "
      f"read is derived over {_population} mapped-model reads with the shipped defect re-found.")

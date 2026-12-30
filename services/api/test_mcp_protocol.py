"""The MCP server, driven over stdio by a real MCP client.

`test_mcp_standards.py` calls `dispatch` directly and `test_mcp_attribution.py` reads the call site's
syntax tree, so both stayed green while no agent could use the server at all: SDK 2.x had renamed the
import it needed, and under 1.x every tool was published with one bogus required field. A test of the
engine is not a test of the door. This one starts `mcp_server.py` as a process and talks to it.

The refusals that need no SDK run first, so an environment without it still checks them.

Run: PYTHONPATH="src:../data/src" python test_mcp_protocol.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
Path("./test_mcp_proto.db").unlink(missing_ok=True)
for _d in ("./test_storage_mcp_proto", "./test_ifc_mcp_proto"):
    shutil.rmtree(_d, ignore_errors=True)
os.environ["DATABASE_URL"] = "sqlite:///./test_mcp_proto.db"
os.environ["STORAGE_DIR"] = "./test_storage_mcp_proto"
os.environ["IFC_DIR"] = "./test_ifc_mcp_proto"
os.environ["AEC_RBAC"] = "1"
os.environ["AEC_TRUST_XUSER"] = "1"
os.environ["AEC_AUTOSYNC"] = "0"
os.environ.pop("AEC_MCP_USER", None)

from fastapi.testclient import TestClient  # noqa: E402

import mcp_server  # noqa: E402
from aec_api import mcp_tools  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.models import Project  # noqa: E402

FAILED: list[str] = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   ' + str(detail)) if detail and not ok else ''}")
    if not ok:
        FAILED.append(label)


def refused(name, args) -> str:
    try:
        mcp_tools.validate_args(name, args)
        return ""
    except ValueError as e:
        return str(e)


def pins(f):
    return [ln.split("#")[0].strip() for ln in (HERE / f).read_text(encoding="utf-8").splitlines()
            if ln.startswith("mcp")]


check("the SDK tested here is the one users are told to install",
      len(pins("requirements-mcp.txt")) == 1 and pins("requirements-mcp.txt") == pins("requirements-dev.txt"),
      f"{pins('requirements-mcp.txt')} {pins('requirements-dev.txt')}")

# --- arguments are untrusted ------------------------------------------------------------------------
R = {"project_id": "p", "module": "rfi"}
check("an unknown field is refused", "unknown argument" in refused("list_records", {**R, "x": 1}))
check("a missing required field is refused, by name", "module" in refused("list_records", {"project_id": "p"}))
check("a wrong type is refused", "type integer" in refused("list_records", {**R, "limit": "50"}))
check("a boolean is not an integer", "type integer" in refused("list_records", {**R, "limit": True}))
check("a value over the maximum is refused", "at most 500" in refused("list_records", {**R, "limit": 501}))
check("a value under the minimum is refused", "at least 1" in refused("list_records", {**R, "limit": 0}))
check("a value outside an enum is refused",
      "one of" in refused("standards_check", {"project_id": "p", "standard": "other"}))
check("NaN is refused where a number is expected",
      "type number" in refused("carbon_report", {"project_id": "p", "gfa_m2": float("nan")}))
check("a null required field counts as missing", "missing" in refused("cde_status", {"project_id": None}))
check("a null optional field counts as not sent",
      mcp_tools.validate_args("list_records", {**R, "limit": None}) == R)
check("every published type is one the validator knows",
      all(p["type"] in mcp_tools._JSON_TYPES for t in mcp_tools.TOOLS
          for p in t["input_schema"]["properties"].values()))

# --- full access has to be asked for ----------------------------------------------------------------
ident = mcp_server.transport_identity
check("RBAC on with no user refuses to start", mcp_server.startup_refusal(ident({}), True))
check("RBAC on with a user starts", mcp_server.startup_refusal(ident({"AEC_MCP_USER": "a@b.c"}), True) is None)
check("RBAC on with api-key named explicitly starts",
      mcp_server.startup_refusal(ident({"AEC_MCP_USER": "api-key"}), True) is None)
check("RBAC off starts, as before", mcp_server.startup_refusal(ident({}), False) is None)

# --- the real door ----------------------------------------------------------------------------------
if importlib.util.find_spec("mcp") is None:
    if os.environ.get("CI"):
        check("the MCP SDK is installed in CI (requirements-dev.txt pins it)", False)
    print("SKIP  the stdio checks: the MCP SDK is not installed (pip install -r requirements-mcp.txt)")
else:
    import anyio
    from mcp import Client, StdioServerParameters

    ENV = {k: v for k, v in os.environ.items() if k != "AEC_MCP_USER"}
    # Launched as docs/mcp.md says: PYTHONPATH is `src` alone, and the client picks the working directory.
    ENV["PYTHONPATH"] = str(HERE / "src")
    ENV["DATABASE_URL"] = f"sqlite:///{Path('test_mcp_proto.db').resolve().as_posix()}"
    for _k in ("STORAGE_DIR", "IFC_DIR"):
        ENV[_k] = str(Path(ENV[_k]).resolve())
    elsewhere = tempfile.mkdtemp()

    p = subprocess.run([sys.executable, str(HERE / "mcp_server.py")], env=ENV, input="", text=True,
                       capture_output=True, timeout=120)
    check("the process itself exits 2 with RBAC on and no user", p.returncode == 2 and "AEC_MCP_USER" in p.stderr,
          f"{p.returncode} {p.stderr[-300:]}")

    tmp = Path(tempfile.mkdtemp())
    outside = tmp / "outside.ifc"
    with TestClient(app) as c:
        def make(who):
            h = {"X-User": who}
            pid = c.post("/projects", json={"name": who}, headers=h).json()["id"]
            assert c.post(f"/projects/{pid}/model/ensure", headers=h).status_code < 300
            return pid
        mine, theirs, planted = make("sam@acme.com"), make("other@acme.com"), make("sam@acme.com")
    with SessionLocal() as db:
        shutil.copy(db.get(Project, theirs).source_ifc, outside)
        db.get(Project, planted).source_ifc = str(outside)     # a row stored before the write check existed
        db.commit()

    async def drive() -> dict:
        out: dict = {}
        params = StdioServerParameters(command=sys.executable, args=[str(HERE / "mcp_server.py")],
                                       env={**ENV, "AEC_MCP_USER": "sam@acme.com"}, cwd=elsewhere)
        async with Client(params, read_timeout_seconds=120) as client:
            out["tools"] = {t.name: t.input_schema for t in (await client.list_tools()).tools}

            async def call(key, name, args):
                r = await client.call_tool(name, args)
                out[key] = (bool(r.is_error), r.content[0].text)
            await call("projects", "list_projects", {})
            await call("rfi", "create_rfi", {"project_id": mine, "subject": "From agent", "question": "Advise?"})
            await call("records", "list_records", {"project_id": mine, "module": "rfi"})
            await call("author", "run_recipe", {"project_id": mine, "recipe": "add_wall", "params": {
                "start": [0, 0], "end": [5, 0]}})
            await call("quantities", "model_quantities", {"project_id": mine})
            await call("other", "cde_status", {"project_id": theirs})
            await call("bad", "list_records", {"project_id": mine, "module": "rfi", "limit": 10 ** 9})
            await call("planted", "model_quantities", {"project_id": planted})
            await call("planted_write", "run_recipe", {"project_id": planted, "recipe": "add_wall", "params": {}})
            await call("unknown", "no_such_tool", {})
            await call("after", "list_projects", {})
        return out

    before = sorted(f.name for f in tmp.iterdir())
    got = anyio.run(drive)
    check("the client sees every tool in the catalog", set(got["tools"]) == set(mcp_tools.TOOL_NAMES))
    check("each published with its own schema, not the wrapper's",
          got["tools"] == {t["name"]: t["input_schema"] for t in mcp_tools.TOOLS})
    err, text = got["projects"]
    check("the agent sees only the projects its user belongs to",
          not err and {p["id"] for p in json.loads(text)} == {mine, planted}, text)
    check("a write tool works", not got["rfi"][0], got["rfi"][1])
    check("and a read finds what it wrote", not got["records"][0] and len(json.loads(got["records"][1])) == 1,
          got["records"][1][:200])
    check("an authoring recipe works", not got["author"][0], got["author"][1])
    check("a model read works", not got["quantities"][0], got["quantities"][1][:200])
    check("another member's project is refused", got["other"][0] and "not a member" in got["other"][1], got["other"])
    check("an out-of-range argument is refused", got["bad"][0] and "at most 500" in got["bad"][1], got["bad"])
    check("a stored path outside the project's own models is not opened",
          got["planted"][0] and "no source IFC" in got["planted"][1], got["planted"])
    check("nor written beside", got["planted_write"][0] and sorted(f.name for f in tmp.iterdir()) == before,
          got["planted_write"])
    check("an unknown tool is refused", got["unknown"][0], got["unknown"])
    check("and the server is still serving after all of that", not got["after"][0])
    check("no reply names a server path",
          not any(s in v[1] for k, v in got.items() if k != "tools" and v[0] for s in (str(tmp), str(HERE))))
    with SessionLocal() as db:
        from aec_api.models import AuditLog
        rows = [r for r in db.query(AuditLog).all() if r.action.startswith("mcp.")]
        check("every run is audited against the user, refusals included",
              len(rows) == 11 and {r.actor for r in rows} == {"sam@acme.com"},
              f"{len(rows)} {sorted({r.actor for r in rows})}")
    # A filesystem PermissionError carries a path and must not be repeated; ours is a message to the agent.
    async def direct(exc) -> str:
        real, mcp_tools.dispatch = mcp_tools.dispatch, lambda *_a, **_k: (_ for _ in ()).throw(exc)
        try:
            async with Client(mcp_server.build_server(ident({"AEC_MCP_USER": "sam@acme.com"}))) as client:
                return (await client.call_tool("list_projects", {})).content[0].text
        finally:
            mcp_tools.dispatch = real
    said = anyio.run(direct, PermissionError(13, "Permission denied", "/srv/secret/history.json"))
    check("a filesystem permission error does not reach the agent verbatim", "/srv" not in said, said)
    check("while an access refusal does", anyio.run(direct, PermissionError("not a member")) == "not a member")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(elsewhere, ignore_errors=True)

print()
if FAILED:
    print("FAILED:", "; ".join(FAILED))
    sys.exit(1)
print("mcp_protocol OK")

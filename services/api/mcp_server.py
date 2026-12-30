"""MCP server — exposes a Massing project/model to an MCP client (Claude Desktop, Cursor, an agent).

Run it over stdio and point an MCP client at it; the client can then read a project's snapshot, records,
CDE / KPI / model-quality checks, run a standards-compliance check, and create an RFI — all against the
same engines the HTTP API uses. The Model Context Protocol SDK is an optional dependency (this platform
is offline-first and doesn't force it): if `mcp` isn't installed this prints how to enable it and exits.

    pip install -r requirements-mcp.txt
    PYTHONPATH=src python mcp_server.py            # stdio server

Claude Desktop config (claude_desktop_config.json):
    {"mcpServers": {"massing": {"command": "python",
        "args": ["/path/to/services/api/mcp_server.py"],
        "env": {"PYTHONPATH": "/path/to/services/api/src",
                "DATABASE_URL": "postgresql://...",
                "AEC_RBAC": "1", "AEC_MCP_USER": "you@firm.com"}}}}

Give it the same IFC_DIR and STORAGE_DIR as the API if you set those: the model tools open only files under
IFC_DIR. With AEC_RBAC=1 the server refuses to start until AEC_MCP_USER names the member it acts for.
"""
from __future__ import annotations

import json
import os
import sys

#: Environment the operator sets so MCP runs are attributable. `dispatch` audits every run, but it can
#: only record the identity it is GIVEN — and until this existed the stdio transport passed none, so
#: every row in the governance console read actor `mcp` with no user and no pack. The audit trail
#: answered "which tools ran" and could not answer "whose agent ran them", which is the half an
#: enterprise actually asks for, both before granting access and after an incident.
ENV_USER = "AEC_MCP_USER"
ENV_ACTOR = "AEC_MCP_ACTOR"
ENV_PACK = "AEC_MCP_PACK"

#: What `actor` becomes when the operator sets nothing. Deliberately not a person-shaped default: a
#: placeholder like "local" or the OS username would put an unverified name in an audit trail, and a
#: name nobody authenticated is worse than an honest "the transport ran this".
TRANSPORT_ACTOR = "mcp-stdio"


def transport_identity(env: dict[str, str] | None = None) -> dict[str, object]:
    """The identity this transport can honestly claim, from the operator's environment.

    Pure and env-injectable so it is testable without the MCP SDK — the SDK is an optional dependency,
    so anything that can only be reached through `main()` cannot be covered by the suite at all.

    `attributed` is the field a console must read before showing a name. The stdio server has no
    authentication of its own: whoever can run the process can set these variables, so a configured
    user is an *operator assertion*, not a verified identity, and this says which one it is rather
    than letting a configured string pass for a login.
    """
    e = os.environ if env is None else env
    user = (e.get(ENV_USER) or "").strip() or None
    actor = (e.get(ENV_ACTOR) or "").strip() or TRANSPORT_ACTOR
    pack = (e.get(ENV_PACK) or "").strip() or None
    return {"actor": actor, "user": user, "pack": pack, "attributed": user is not None}


def _warn_unattributed(ident: dict[str, object], write=None) -> bool:
    """Say plainly, once at startup, that runs will not be attributable. Returns whether it warned.

    An unattributed audit trail must announce itself. Silently recording every run against the
    transport looks identical to recording it against a user nobody checked, and a console reading
    those rows cannot tell the difference either.
    """
    if ident["attributed"]:
        return False
    (write or sys.stderr.write)(
        f"massing-mcp: runs will be audited as {ident['actor']!r} with no user.\n"
        f"  Set {ENV_USER} (and optionally {ENV_PACK}) so the governance console can answer\n"
        f"  'whose agent ran this'. Without it the audit trail records what ran, not who ran it.\n")
    return True


def startup_refusal(ident: dict[str, object], rbac_on: bool) -> str | None:
    """Why this server must not start, or None.

    With no user configured, `dispatch` falls back to the admin api-key identity, which sees and edits
    every project. That is the design when RBAC is off. With RBAC on it would hand an agent more access
    than any member has because a variable was forgotten, so full access has to be asked for by name.
    """
    if not rbac_on or ident["attributed"]:
        return None
    return (f"massing-mcp: AEC_RBAC=1 but {ENV_USER} is not set, so this agent would have full access to "
            f"every project.\n  Set {ENV_USER} to the member it acts for, or to 'api-key' if you do want "
            "full access.\n")


def _fail_no_sdk(found: str | None = None) -> None:
    sys.stderr.write(
        (f"The installed MCP SDK ({found}) is not one this server supports.\n" if found else
         "The Model Context Protocol SDK is not installed.\n")
        + "  pip install -r requirements-mcp.txt\n"
        "then re-run:  PYTHONPATH=src python mcp_server.py\n"
        "(The tool logic in aec_api.mcp_tools works without the SDK; only the stdio server needs it.)\n")
    raise SystemExit(2)


def _sdk_version() -> str | None:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("mcp")
    except PackageNotFoundError:
        return None


def load_platform() -> None:
    """Load what the API loads at startup and the tools read: the record modules and saved settings.

    The API does this in its lifespan, which this process never runs, so every record tool answered
    "unknown module". It only reads: creating or changing tables stays with the API and its migrations.
    """
    from aec_api.apppaths import add_data_src_to_path
    add_data_src_to_path()                       # the documented PYTHONPATH is `src` alone; modules needs aec_data
    from aec_api import modules, settings_store
    from aec_api.db import SessionLocal
    modules.load_registry()
    with SessionLocal() as db:
        settings_store.load(db)


#: Tool runs in flight at once. Each may open a model or run a clash pass.
MAX_CONCURRENT = 4


def build_server(ident: dict[str, object]):
    """The protocol server over the tool catalog.

    Built on the SDK's low-level `Server`, which publishes each tool's own `input_schema` and hands its
    arguments over as sent. The decorator-style API derives a schema from the Python signature instead,
    and a generic `**kwargs` wrapper gave every tool one bogus required field called `kwargs`: every
    call that followed the documented schema was refused. `dispatch` validates against the same schema.
    """
    import anyio
    import mcp_types as types  # type: ignore
    from fastapi import HTTPException
    from mcp.server.lowlevel import Server  # type: ignore

    from aec_api import mcp_tools
    from aec_api.db import SessionLocal

    limiter = anyio.CapacityLimiter(MAX_CONCURRENT)

    def _run(name: str, args: dict) -> str:
        db = SessionLocal()
        try:
            # Attribution is passed on EVERY run, not just write tools: "which tools did this agent
            # read from my project" is the question asked after an incident, and a read is exactly
            # what an exfiltration looks like.
            result = mcp_tools.dispatch(db, name, args, actor=ident["actor"],
                                        user=ident["user"], pack=ident["pack"])
            db.commit()
            return json.dumps(result, default=str)
        finally:
            db.close()

    async def on_list_tools(_ctx, _params):
        return types.ListToolsResult(tools=[
            types.Tool(name=t["name"], description=t["description"], input_schema=t["input_schema"])
            for t in mcp_tools.catalog()])

    async def on_call_tool(_ctx, params):
        def unexpected(e: Exception) -> str:        # may carry paths or SQL: the detail goes to the log only
            sys.stderr.write(f"massing-mcp: {params.name} failed: {type(e).__name__}: {e}\n")
            return f"{params.name} failed ({type(e).__name__}); see the server log"

        try:
            text = await anyio.to_thread.run_sync(_run, params.name, params.arguments or {}, limiter=limiter)
            failed = False
        except PermissionError as e:                    # ours has no errno; the filesystem's does, and a path
            text, failed = (str(e) if e.errno is None else unexpected(e)), True
        except ValueError as e:                         # worded for the caller
            text, failed = str(e), True
        except HTTPException as e:                      # an engine's own refusal, worded for the caller
            text, failed = str(e.detail), True
        except Exception as e:  # noqa: BLE001 - one failed run must not end the session
            text, failed = unexpected(e), True
        return types.CallToolResult(content=[types.TextContent(text=text)], is_error=failed)

    return Server("massing", on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def main() -> None:
    try:
        import anyio
        import mcp_types  # type: ignore  # noqa: F401 - only 2.x has it, so 1.x is refused here
        from mcp.server.stdio import stdio_server  # type: ignore
    except ImportError:
        _fail_no_sdk(_sdk_version())
        return

    os.environ.setdefault("DATABASE_URL", "sqlite:///./aec.db")
    from aec_api import rbac

    ident = transport_identity()
    refusal = startup_refusal(ident, rbac.RBAC_ON)
    if refusal:
        sys.stderr.write(refusal)
        raise SystemExit(2)
    _warn_unattributed(ident)
    load_platform()
    server = build_server(ident)

    async def _serve() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(_serve)


if __name__ == "__main__":
    main()

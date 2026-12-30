"""MCP tool catalog + dispatcher — the project/model surface external AI agents can drive.

The Model Context Protocol lets a client (Claude Desktop, Cursor, an agent) call a server's tools by
name. This module is the *pure* half: a catalog of tools an agent can run against a project (read the
snapshot and records, run the CDE / KPI / model-quality checks, run a standards-compliance check, and
create an RFI) and a dispatcher that executes one against a DB session. `mcp_server.py` wires this to
the protocol; keeping the logic here means it's testable without the MCP SDK and reuses the same engines
the HTTP API does — nothing is duplicated or fabricated."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

# Tool catalog. input_schema is JSON Schema (what the agent must pass).
TOOLS: list[dict[str, Any]] = [
    {"name": "list_projects", "description": "List projects (id + name).",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "project_snapshot",
     "description": "Cross-module status snapshot for a project: RFI/submittal/CO/punch/safety tallies, "
                    "schedule + budget KPIs and the risk headline.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "list_records",
     "description": "List records of a module (e.g. rfi, submittal, information_container) for a project.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "module": {"type": "string"},
         "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500}}, "required": ["project_id", "module"]}},
    {"name": "cde_status", "description": "ISO 19650 CDE container discipline for a project.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "bim_kpi_scorecard", "description": "The 10-category BIM KPI scorecard for a project.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "openbim_quality",
     "description": "openBIM model quality (LOIN, IDS compliance, export health, bSDD) — needs a loaded model.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "use_case": {"type": "string"}}, "required": ["project_id"]}},
    {"name": "standards_check",
     "description": "Run a standards-compliance check (iso19650 | cobie | ids | uniclass) against the "
                    "project's data; returns findings with clause references and recommendations.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"},
         "standard": {"type": "string", "enum": ["iso19650", "cobie", "ids", "uniclass"]}},
         "required": ["project_id", "standard"]}},
    {"name": "create_rfi",
     "description": "Create an RFI (Request for Information) on a project.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "subject": {"type": "string"},
         "question": {"type": "string"}, "discipline": {"type": "string"}},
         "required": ["project_id", "subject", "question"]}},
    # --- MCP-PACK: the authoring + analysis engines, so an agent is a first-class author, not just a reader.
    {"name": "list_recipes",
     "description": "The authoring-coverage matrix: every edit recipe an agent can drive with run_recipe, "
                    "grouped by category with the IFC class each emits. No project needed.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "run_recipe",
     "description": "Drive a GUID-stable authoring recipe (e.g. add_wall, add_column, set_pset) against the "
                    "project's IFC, saving a new audited version — the same server path the UI uses. Params "
                    "are validated by the authoring guardrails; the edit is undoable. Reconvert/publish "
                    "happens via the normal publish flow, not this tool. See list_recipes for names + params.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "recipe": {"type": "string"},
         "params": {"type": "object"}}, "required": ["project_id", "recipe"]}},
    {"name": "schedule_risk",
     "description": "Monte Carlo schedule forecast on the real network — every relation type, lag and "
                    "work calendar: P10/P50/P80/P90 completion dates, per-activity criticality index AND "
                    "duration sensitivity, and the odds of meeting the programme date; calibrated by the "
                    "team's pull-plan PPC.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "iterations": {"type": "integer", "default": 2000,
                                                                  "minimum": 100, "maximum": 5000}},
         "required": ["project_id"]}},
    {"name": "carbon_report",
     "description": "Embodied-carbon (A1–A3) inventory per element off the model index, plus Buy Clean limit "
                    "checks and a LEED material inventory. Needs a loaded model.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "gfa_m2": {"type": "number"}}, "required": ["project_id"]}},
    {"name": "permit_readiness",
     "description": "Submission-readiness report over the code engines + drawing register: egress, "
                    "approvability, code analysis, and sheet-series coverage. Needs a loaded model.",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"}, "occupancy_group": {"type": "string"},
         "construction_type": {"type": "string"}}, "required": ["project_id"]}},
    {"name": "drawing_qa",
     "description": "Drawing-set QA review: set integrity (duplicate/gap numbers, titleblock), issuance "
                    "hygiene, and model cross-checks — every finding cited to its sheet. Runs without a model "
                    "(register-only) and adds the cross-checks when one exists.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    # --- AI read tools (P2): the model's own numbers, readable by any agent ------------------------
    {"name": "model_quantities",
     "description": "Measured quantity takeoff rolled up by discipline: reinforcement tonnage, MEP "
                    "linear runs + fitting counts, structural volume, wall/slab areas. Needs a model.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "computed_schedules",
     "description": "The door / window / room schedules computed straight from the model (marks, "
                    "sizes, levels) — the same data the A-601 sheet prints. Needs a model.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "clash_results",
     "description": "Geometric clash detection over the source model (element-pair intersections with "
                    "volumes + GUIDs). Needs a model.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "code_violations",
     "description": "Computed occupancy-load + egress-capacity findings (IBC 1004/1005) from the "
                    "model's spaces and doors, citing sections — pre-check facts, not a certified "
                    "review. Needs a model with IfcSpaces.",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
]

for _t in TOOLS:
    _t["input_schema"]["additionalProperties"] = False      # what `validate_args` enforces, stated to the agent

TOOL_NAMES = frozenset(t["name"] for t in TOOLS)
_SCHEMAS: dict[str, dict[str, Any]] = {t["name"]: t["input_schema"] for t in TOOLS}
# Tools that mutate the project (write). These carry an editor-role gate in dispatch, mirroring the
# require_role("editor") their HTTP routes use — membership alone is not enough when RBAC is on.
_WRITE_TOOLS = frozenset({"create_rfi", "run_recipe"})


_JSON_TYPES: dict[str, Any] = {
    "string": lambda v: isinstance(v, str),
    "object": lambda v: isinstance(v, dict),
    "integer": lambda v: not isinstance(v, bool) and (isinstance(v, int) or isinstance(v, float) and v.is_integer()),
    "number": lambda v: not isinstance(v, bool) and isinstance(v, (int, float)) and v == v and abs(v) != float("inf"),
}


def validate_args(name: str, args: Any) -> dict[str, Any]:
    """Check a tool's arguments against its published `input_schema`. Raises ValueError naming the field.

    The arguments come from a model, which may be repeating text it read in a document, so they are
    untrusted however well-formed the client is. An optional field sent as null counts as not sent.
    """
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ValueError(f"unknown tool {name!r}")
    if not isinstance(args, dict):
        raise ValueError(f"{name}: arguments must be an object")
    props = schema["properties"]
    unknown = sorted(str(k) for k in args if k not in props)
    if unknown:
        raise ValueError(f"{name}: unknown argument(s) {', '.join(unknown)[:200]}")
    clean = {k: v for k, v in args.items() if v is not None}
    missing = [k for k in schema.get("required", []) if k not in clean]
    if missing:
        raise ValueError(f"{name}: missing required argument(s) {', '.join(missing)}")
    for k, v in clean.items():
        rule = props[k]
        if not _JSON_TYPES[rule["type"]](v):
            raise ValueError(f"{name}: {k} must be of type {rule['type']}")
        if "enum" in rule and v not in rule["enum"]:
            raise ValueError(f"{name}: {k} must be one of {', '.join(rule['enum'])}")
        if "minimum" in rule and v < rule["minimum"]:
            raise ValueError(f"{name}: {k} must be at least {rule['minimum']}")
        if "maximum" in rule and v > rule["maximum"]:
            raise ValueError(f"{name}: {k} must be at most {rule['maximum']}")
    return clean


def dispatch(db: Session, name: str, args: dict[str, Any], actor: str = "mcp",
             user: str | None = None, pack: str | None = None) -> Any:
    """Execute a tool by name against the DB session. Raises ValueError on an unknown tool.

    Defense-in-depth authorization: the MCP server is local/stdio today, but dispatch must not be the
    layer that trusts everyone if that ever changes. The effective identity is `user`, else the
    `AEC_MCP_USER` env var, else the admin api-key (the historical stdio behaviour). Under RBAC a
    non-admin identity is membership-scoped: `list_projects` returns only member projects, and any tool
    addressing a `project_id` outside the membership raises PermissionError.

    R22-AGENT-PACKS: **every dispatch is audited, success or failure.** Until this existed only
    `run_recipe` wrote an audit row (for the IFC edit it performed), so 16 of 18 tools ran with no
    trail and "which tools did this agent run against my project?" had no answer. A log of successes
    alone cannot answer what an agent *attempted*, which is the question asked after an incident, so
    the failure path records too and then re-raises. `pack` is recorded when the caller came in
    through a named pack — it is provenance, never permission."""
    from . import audit as _audit

    _t0_detail = {"tool": name, "pack": pack,
                  "project_id": args.get("project_id") if isinstance(args, dict) else None}
    try:
        _out = _dispatch_inner(db, name, args, actor=actor, user=user)
    except Exception as exc:
        try:
            _audit.record(db, action=f"mcp.{name}", actor=user or actor, method="MCP",
                          detail={**_t0_detail, "ok": False, "error": type(exc).__name__})
            db.commit()
        except Exception:                        # noqa: BLE001 — auditing must never mask the error
            db.rollback()
        raise
    try:
        _audit.record(db, action=f"mcp.{name}", actor=user or actor, method="MCP",
                      detail={**_t0_detail, "ok": True})
        db.commit()
    except Exception:                            # noqa: BLE001 — a tool result is not lost to an audit write
        db.rollback()
    return _out


def _dispatch_inner(db: Session, name: str, args: dict[str, Any], actor: str = "mcp",
                    user: str | None = None) -> Any:
    """The tool body. Split out so `dispatch` can audit every run without touching any decision."""
    import os as _os

    from . import bim_kpi, cde, standards_expert
    from . import modules as me
    from .models import Project
    from .rbac import member_project_ids
    a = validate_args(name, args or {})
    pid = a.get("project_id")

    from . import rbac

    ident = user or _os.environ.get("AEC_MCP_USER") or "api-key"
    allowed = member_project_ids(db, ident)          # None = unrestricted (RBAC off / admin)
    if allowed is not None and pid is not None and pid not in allowed:
        raise PermissionError(f"identity {ident!r} is not a member of project {pid!r}")

    # Write tools carry the same editor gate as their HTTP routes — membership alone isn't enough when
    # RBAC is on (a viewer-role member must not be able to author or create records over MCP).
    if name in _WRITE_TOOLS and rbac.RBAC_ON and ident != "api-key":
        role = rbac.role_for(db, pid, ident) if pid else None
        if rbac.ROLE_ORDER.get(role or "", -1) < rbac.ROLE_ORDER["editor"]:
            raise PermissionError(
                f"tool {name!r} requires editor on project {pid!r} (identity {ident!r} has "
                f"{role or 'no'} role)")

    if name == "list_projects":
        q = db.query(Project)
        if allowed is not None:
            q = q.filter(Project.id.in_(allowed))
        return [{"id": p.id, "name": p.name} for p in q.limit(500).all()]
    if name == "project_snapshot":
        from . import assistant
        return assistant.project_snapshot(db, pid)
    if name == "list_records":
        return me.list_records(db, a["module"], pid, limit=int(a.get("limit") or 50))
    if name == "cde_status":
        return cde.status(db, pid)
    if name == "bim_kpi_scorecard":
        return bim_kpi.scorecard(db, pid)
    if name == "openbim_quality":
        from . import ids_authoring, openbim_quality
        from .model_index import _INDEX, _ensure_loaded
        _ensure_loaded(pid)
        idx = _INDEX.get(pid)
        if not idx:
            return {"error": "no model loaded for this project"}
        uc = a.get("use_case")
        return openbim_quality.summary(idx, ids_authoring.specs_for_use_case(uc) if uc else None)
    if name == "standards_check":
        return standards_expert.check(db, pid, a["standard"])
    if name == "create_rfi":
        data = {"subject": a["subject"], "question": a["question"]}
        if a.get("discipline"):
            data["discipline"] = a["discipline"]
        return me.create_record(db, "rfi", pid, {"data": data}, actor, None)
    if name == "list_recipes":
        from . import authoring_matrix
        return authoring_matrix.matrix()
    if name == "run_recipe":
        return _run_recipe(db, pid, a["recipe"], a.get("params") or {}, user=ident)
    if name == "schedule_risk":
        # v0.3.972: one simulator. This assembled its own PPC lookup beside the route's identical
        # one, which is how two callers of "the same" forecast come to calibrate differently.
        from . import schedule_risk_mc
        return schedule_risk_mc.for_project(db, pid, iterations=int(a.get("iterations") or 2000))
    if name == "carbon_report":
        from . import carbon_compliance
        idx = _model_index(pid)
        if idx is None:
            return {"error": "no model loaded for this project"}
        result = carbon_compliance.element_carbon(idx, gfa_m2=a.get("gfa_m2"))
        return {**result, "buy_clean": carbon_compliance.buy_clean_check(result),
                "leed_inventory": carbon_compliance.leed_inventory(result)}
    if name == "permit_readiness":
        from . import permit_check
        model = _open_source(db, pid)
        if model is None:
            return {"error": "no model loaded for this project"}
        return permit_check.readiness(db, pid, model,
                                      occupancy_group=a.get("occupancy_group") or "",
                                      construction_type=a.get("construction_type") or "")
    if name == "drawing_qa":
        from . import drawing_qa
        return drawing_qa.review(db, pid, _open_source(db, pid))
    if name == "model_quantities":
        from aec_data import qto  # type: ignore
        return qto.discipline_summary(_require_model(db, pid))
    if name == "computed_schedules":
        from aec_data import drawing_schedules  # type: ignore
        return drawing_schedules.schedules(_require_model(db, pid))
    if name == "clash_results":
        from aec_data import clash  # type: ignore
        return clash.detect(_require_model(db, pid))
    if name == "code_violations":
        from . import codecheck_egress
        return codecheck_egress.egress_from_model(_require_model(db, pid))
    raise ValueError(f"unknown tool {name!r}")


def _require_model(db: Session, pid: str):
    """The opened source IFC for the read tools — a clear error instead of a stack trace without one."""
    m = _open_source(db, pid)
    if m is None:
        raise ValueError("project has no source IFC — load a model first")
    return m


def _model_index(pid: str) -> dict | None:
    """The loaded property/quantity index for a project (loading it if needed), or None if no model."""
    from .model_index import _INDEX, _ensure_loaded
    _ensure_loaded(pid)
    return _INDEX.get(pid)


def _open_source(db: Session, pid: str):
    """Open the project's source IFC for the model-file engines, or None if there isn't one / it fails."""
    from . import source_paths
    from .models import Project
    src = source_paths.readable(db.get(Project, pid))
    if not src:
        return None
    try:
        from aec_data.ifc_loader import open_model  # type: ignore
        return open_model(src)
    except Exception:  # noqa: BLE001 — no readable model → the caller falls back to register-only / error
        return None


def _run_recipe(db: Session, pid: str, recipe: str, params: dict[str, Any], user: str | None) -> Any:
    """Apply an authoring recipe to the project's IFC, saving a new audited, undoable version — the same
    path `POST /projects/{pid}/edit` uses (guardrail validation, edit_history push, audit). Reconvert /
    publish is intentionally left to the normal publish flow; this returns the recipe result."""
    import re
    from datetime import datetime, timezone
    from pathlib import Path

    from aec_data import edit as ed  # type: ignore

    from . import audit, edit_history, pid_lock, source_paths
    from .models import Project
    # Same per-project serialization as POST /edit: without it an MCP edit racing a UI edit would both
    # read the same source_ifc and the last pointer-swap commit silently orphans the other's version.
    with pid_lock.mutating(pid):
        p = db.get(Project, pid)
        if p is not None:
            db.refresh(p)                              # the pointer may have moved while we waited
        if not p or not source_paths.readable(p):
            raise ValueError("project has no source IFC to author against")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        base_stem = re.sub(r"(_\d{14,20})+$", "", Path(p.source_ifc).stem)
        out = str(Path(p.source_ifc).with_name(f"{base_stem}_{stamp}.ifc"))
        result = ed.apply_recipe(p.source_ifc, recipe, params, out)  # raises ValueError/KeyError on bad input
        edit_history.push(pid, p.source_ifc)
        p.source_ifc = out
        audit.record(db, action="ifc.edit", actor=user or "mcp", method="MCP",
                     path=f"/projects/{pid}/edit", detail=result)
        db.commit()
    return result


def catalog() -> list[dict[str, Any]]:
    """Tool catalog for discovery (name + description + input schema)."""
    return TOOLS

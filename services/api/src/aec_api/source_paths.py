"""Which file may a project's `source_ifc` name?

`Project.source_ifc` is a server-side path, normally composed by the server. Two doors also take it from
the client (`POST /projects`, `PATCH /projects/{pid}`), and it was stored unchecked, so an authenticated
user could point a project at any file the API process can read and then download it (CWE-73).

**The rule is ownership, not containment.** Every project's model lives under `IFC_DIR`, so "resolves
inside `IFC_DIR`" would still let one project name another project's file. The server writes two layouts:

    IFC_DIR/<pid>/...           upload, generate, edits
    IFC_DIR/<pid>_<name>.ifc    a project imported from a container (`bundle.import_bundle`)

The path is resolved first, so `..` and symlinks are judged by where they land.

Writes are checked in every mode. Reads are checked again when RBAC is on, because a row stored before
the write check existed is still there; with RBAC off the operator is the only user, and a model they
registered from elsewhere on their own disk keeps opening.
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.orm import Session

from . import rbac
from .models import Project


def owns(pid: str, path: str | None) -> bool:
    """True when `path` resolves to somewhere the server keeps THIS project's models."""
    if not pid or not path:
        return False
    try:
        root = Path(os.environ.get("IFC_DIR", "/app/ifc")).resolve()
        rel = Path(path).resolve().relative_to(root)
    except (ValueError, OSError, RuntimeError):      # outside, NUL, unresolvable, symlink loop
        return False
    if len(rel.parts) > 1 and rel.parts[0] == pid:
        return True
    return bool(rel.parts) and rel.parts[0].startswith(f"{pid}_")


def readable(p: Project | None) -> str | None:
    """The project's source IFC path if it exists and may be opened for this project, else None."""
    if p is None or not p.source_ifc:
        return None
    if rbac.RBAC_ON and not owns(p.id, p.source_ifc):
        return None
    return p.source_ifc if Path(p.source_ifc).exists() else None


def unowned(db: Session) -> list[str]:
    """Ids of projects whose stored pointer is not their own model: rows to review after upgrading."""
    rows = db.query(Project.id, Project.source_ifc).filter(Project.source_ifc.isnot(None))
    return [pid for pid, path in rows if path and not owns(pid, path)]

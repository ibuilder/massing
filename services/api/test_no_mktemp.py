"""Is any tracked Python asking for a temp path WITHOUT creating it?

`tempfile.mktemp` returns a name and creates nothing, so anything may take that name between the
call and the open — CodeQL's `py/insecure-temporary-file`, a HIGH. `mkdtemp` creates a private
directory first, so there is no window.

**This gate exists because the prose version failed.** Three files in this tree already carried a
comment saying to use `mkdtemp` and why — `routers/bim.py`, `test_lod_proxy.py` and
`test_stair_ramp.py`, two of them naming CodeQL by rule id — and `test_ground_layout.py` was
written with `mktemp` anyway and shipped. *A warning written beside the three places that got it
right is invisible at the fourth place, which is the only place it was needed.* Nothing went red
locally: `mktemp` works, the test passed, and the finding arrived from CodeQL a day later as a
review comment on a merged-in file.

It walks the AST rather than grepping, so the four prose comments that MENTION `mktemp` — the ones
that taught nobody — do not themselves trip it, and a call spelled `from tempfile import mktemp`
does not slip past a grep for the dotted form. Both spellings are proved caught by mutation before
it may report anything.

Run: cd services/api && PYTHONPATH="src:../data/src" ./.venv/bin/python test_no_mktemp.py
"""
import ast
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent


def _calls(tree: ast.AST) -> list[int]:
    """Lines calling tempfile.mktemp, by either spelling."""
    bare = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
            and n.module == "tempfile" for a in n.names if a.name == "mktemp"}
    hits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Attribute) and f.attr == "mktemp" and isinstance(f.value, ast.Name) \
                and f.value.id == "tempfile":
            hits.append(n.lineno)
        elif isinstance(f, ast.Name) and f.id in bare:
            hits.append(n.lineno)
    return hits


# --- the gate must find both spellings before it may report a clean tree -------------------------
DOTTED = "import tempfile\nout = tempfile.mktemp(suffix='.ifc')\n"
BARE = "from tempfile import mktemp\nout = mktemp(suffix='.ifc')\n"
# the shape the three prose comments use: names mktemp, calls mkdtemp. Must NOT trip.
PROSE = ("import os, tempfile\n"
         "# mkdtemp, not mktemp: mktemp hands back a name without creating it\n"
         "out = os.path.join(tempfile.mkdtemp(prefix='x_'), 'x.ifc')\n")
assert _calls(ast.parse(DOTTED)) == [2], "the dotted spelling must be found"
assert _calls(ast.parse(BARE)) == [2], "the bare spelling must be found"
assert _calls(ast.parse(PROSE)) == [], "a comment naming mktemp beside a mkdtemp call is not a call"

# --- the tree ------------------------------------------------------------------------------------
tracked = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.split()
assert len(tracked) > 500, f"the file walk found only {len(tracked)} tracked .py — ask again"

bad, read = [], 0
for rel in tracked:
    path = ROOT / rel
    try:
        src = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        continue
    try:
        tree = ast.parse(src)
    except SyntaxError:
        continue          # IronPython 2.7 under integrations/pyrevit/ — not run by any CI here
    read += 1
    bad += [f"{rel}:{ln}" for ln in _calls(tree)]

assert read > 500, f"only {read} files parsed of {len(tracked)} tracked — the walk is not reaching"
if bad:
    print("tempfile.mktemp returns a name without creating it (CodeQL py/insecure-temporary-file).")
    print("Use os.path.join(tempfile.mkdtemp(prefix='...'), '<name>') instead:")
    for b in bad:
        print(f"  {b}")
    sys.exit(1)

print(f"NO-MKTEMP OK - {read} of {len(tracked)} tracked Python files parsed, 0 call tempfile.mktemp; "
      f"both spellings proved caught and a mkdtemp call commented about mktemp proved clean")

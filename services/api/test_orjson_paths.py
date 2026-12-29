"""orjson's unfixed code paths stay unused.

orjson through 3.13.0 has two out-of-bounds writes in its COMPACT serializer (CVE-2026-111186,
CVE-2026-120506) and a `loads` key cache that trusts a hash match (CVE-2026-111182). Response bodies carry
record text any project member can write, so these are reachable, and no release fixes them. The indented
serializer is separate code, and the one reader uses the standard library. See
docs/internal/dependency-advisories.md, which also says when to undo this.

The options look like formatting, which is why they need a test: the obvious tidy-up is to delete them.

Run: PYTHONPATH=src ./.venv/bin/python -X utf8 test_orjson_paths.py
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
sys.path.insert(0, str(HERE.parent / "data" / "src"))

import orjson  # noqa: E402

ROOTS = (HERE / "src", HERE.parent / "data" / "src")


def _orjson_calls(tree: ast.AST) -> list[tuple[str, ast.Call]]:
    """Every `<alias>.dumps/loads(...)` where alias is however this file imported orjson."""
    names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
             for a in n.names if a.name == "orjson"}
    return [(n.func.attr, n) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr in ("dumps", "loads")
            and isinstance(n.func.value, ast.Name) and n.func.value.id in names]


def test_every_dumps_is_indented_and_nothing_loads() -> None:
    dumps = 0
    for root in ROOTS:
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "orjson" not in text:
                continue
            tree = ast.parse(text)
            assert not any(isinstance(n, ast.ImportFrom) and n.module == "orjson" for n in ast.walk(tree)), (
                f"{path.name}: `from orjson import ...` hides the call from this check; import the module")
            for name, _call in _orjson_calls(tree):
                assert name != "loads", f"{path.name}: orjson.loads trusts a hash match; use json.loads"
                dumps += 1
    assert dumps == 2, f"expected the two known dumps calls (main, model_index), found {dumps}: check the new one"


def test_the_live_options_carry_the_indent_flag() -> None:
    from aec_api import main, model_index
    for owner, opts in (("main", main._DefaultResponse._OPTS), ("model_index", model_index._OPTS)):
        assert opts & orjson.OPT_INDENT_2, f"{owner}: compact orjson output is the vulnerable serializer"
    body = {"rows": [["a" * 200, 1, 2.5, None], [[[]]]], "by_level": {3: 1}}
    want = json.loads(json.dumps(body))
    assert json.loads(main._DefaultResponse(body).body) == want
    assert model_index._loads(model_index._dumps(body)) == want


if __name__ == "__main__":
    test_every_dumps_is_indented_and_nothing_loads()
    test_the_live_options_carry_the_indent_flag()
    print("test_orjson_paths OK")

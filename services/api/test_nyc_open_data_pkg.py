"""The open-source connectors in packages/nyc-open-data: run their own suite, and hold them to the app's lookup.

The package stands alone so other people can install it without Massing, which means the address rules exist
twice (`aec_api.nyc_lots` has the other copy). Two copies drift, so this compares them on real spellings.
Run: PYTHONPATH="src:../data/src" python -X utf8 test_nyc_open_data_pkg.py"""
import ast
import json
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "packages" / "nyc-open-data"
r = subprocess.run([sys.executable, "-X", "utf8", str(PKG / "tests" / "test_nyc_open_data.py")],
                   capture_output=True, text=True, encoding="utf-8")
assert r.returncode == 0 and "NYC OPEN DATA OK" in r.stdout, r.stdout + r.stderr

sys.path.insert(0, str(PKG / "src"))
import nyc_open_data as nyc  # noqa: E402

from aec_api import nyc_lots  # noqa: E402

for text in ("3055 Perry Ave., Bronx, NY 10467", "11 W 42nd St, Manhattan", "350 Fifth Avenue, New York",
             "120 Broadway Manhattan", "31-72 30th St, Queens", "1 O'Brien Pl, Staten Island", "5 Ave", "", "x" * 500):
    assert nyc.parse_address(text) == nyc_lots.parse_address(text), text

row = json.loads((PKG / "tests" / "fixtures" / "rows.json").read_text(encoding="utf-8"))["64uk-42ks"][0]
ours = nyc_lots._normalize(row, "residential")
theirs = nyc.lot("2033340042", nyc.Client(transport=lambda *a: json.dumps([row]).encode()))
assert (ours["bbl"], ours["lot_area_sf"], ours["lot_front_ft"], ours["far"]["residential"], ours["zoning"]) == (
    theirs["bbl"], theirs["lot_area_sf"], theirs["lot_front_ft"], theirs["far_residential"], theirs["zoning_districts"])

# "nothing else to install" is a promise in its README
for f in (PKG / "src").rglob("*.py"):
    for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] if (
            isinstance(n, ast.ImportFrom) and not n.level) else []
        for name in names:
            assert name.split(".")[0] in sys.stdlib_module_names, f"{f.name} imports {name}, which is not standard library"
print("NYC OPEN DATA PACKAGE OK - own suite passes, address rules match the app, standard library only")

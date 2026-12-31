"""The unit count is one number: preview, generate, proforma rent and the written IFC all agree.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_generate_units.py"""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_generate_units.db"
os.environ["STORAGE_DIR"] = "./test_storage_generate_units"
os.environ["IFC_DIR"] = "./test_ifc_generate_units"
os.environ.pop("AEC_RBAC", None)
if os.path.exists("./test_generate_units.db"):
    os.remove("./test_generate_units.db")

import ifcopenshell  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from aec_api.main import app  # noqa: E402
from aec_api.routers import generate  # noqa: E402

generate._publish_bg = lambda *a, **k: None      # the .frag conversion is not under test

# a plate too small for its zoning-math program once a core, two stairs and a corridor take their share
BODY = {"lot_width": 24, "lot_depth": 24, "far": 3.0, "coverage_max": 0.7, "front_setback": 0,
        "rear_setback": 0, "side_setback": 0, "avg_unit_m2": 45, "units": True, "core": True,
        "envelope": True, "unit_layout": "corridor", "rent_per_unit_month": 3000}

with TestClient(app) as c:
    pid = c.post("/projects", json={"name": "Units"}).json()["id"]
    pre = c.post("/generate/massing/preview", json=BODY).json()
    gen = c.post(f"/projects/{pid}/generate/massing", json=BODY)
    assert gen.status_code == 200, gen.text
    gen = gen.json()
    n = gen["metrics"]["units"]
    assert pre["metrics"]["units"] == n, (pre["metrics"], gen["metrics"])
    assert 0 < n < gen["metrics"]["units_program"], "this case must exercise the reconcile"
    assert gen["proforma"]["assumptions"]["operations"]["potential_rent_annual"] == n * 3000 * 12, n
    drawn = [s for s in ifcopenshell.open(gen["source_ifc"]).by_type("IfcSpace")
             if (s.LongName or "").startswith("Unit")]
    assert len(drawn) == n, (len(drawn), n)
    # rent by bedrooms: each kind drawn earns its own figure, a kind left out earns the flat one, and without rooms it is unused
    beds = {**BODY, "rooms": True, "rent_by_beds": {"Studio": 2500, "2BR": 4400}}
    for got in (c.post("/generate/massing/preview", json=beds).json(), c.post(f"/projects/{pid}/generate/massing", json=beds).json()):
        mix = got["metrics"]["mix"]
        assert got["proforma"]["assumptions"]["operations"]["potential_rent_annual"] == 12 * sum(
            k * {"Studio": 2500, "2BR": 4400}.get(kind, 3000) for kind, k in mix.items()), mix
    assert mix.keys() & {"Studio", "2BR"}, mix
    flat = c.post("/generate/massing/preview", json={**beds, "rooms": False}).json()
    assert flat["proforma"]["assumptions"]["operations"]["potential_rent_annual"] == flat["metrics"]["units"] * 36000
    # not subdividing: there is nothing drawn to agree with, so the program figure stands untouched
    plain = c.post("/generate/massing/preview", json={**BODY, "units": False}).json()["metrics"]
    assert plain["units"] == gen["metrics"]["units_program"] and "units_program" not in plain, plain
    # a sliver of coverage must be refused, not planned storey by storey
    r = c.post("/generate/massing/preview", json={"lot_width": 50, "lot_depth": 40, "far": 2, "coverage_max": 1e-6})
    assert r.status_code == 422 and "storeys" in r.text, (r.status_code, r.text[:200])
print(f"GENERATE UNITS OK - preview == generate == proforma == IFC: {n} units")

"""Generative massing + family library endpoints (API gate).
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_generate.py"""
import os
import sys
import tempfile

# IFC_DIR is read at import time by the authoring router; point it at a temp dir before importing.
os.environ["IFC_DIR"] = tempfile.mkdtemp(prefix="gen_ifc_")

# DB-URL-BOOT: assignment BEFORE `aec_api` is imported. This file enters a `TestClient`,
# whose lifespan calls `init_db()` -> `Base.metadata.create_all`, so run directly with
# `DATABASE_URL` exported it would build the whole schema in whatever that names. No literal
# `create_all` appears here, which is exactly why `test_db_url_isolation` could not see it.
os.environ["DATABASE_URL"] = "sqlite:///./_generate.db"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "data", "src"))

import warnings  # noqa: E402

warnings.filterwarnings("ignore")

import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.unit as uunit  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from aec_api.main import app  # noqa: E402
from aec_data.ifc_loader import open_model  # noqa: E402

with TestClient(app) as c:  # context manager triggers startup -> create tables
    # --- site logistics: planned with the building, saved to the project, never over somebody's own plan -----
    lp = c.post("/projects", json={"name": "Logistics"}).json()["id"]
    ask = {"lot_width": 15.24, "lot_depth": 30.48, "far": 3, "coverage_max": 0.8, "front_setback": 0, "rear_setback": 9.144, "side_setback": 0,
           "height_limit": 16, "floor_to_floor": 3.1, "walls_inside_lot": True, "avg_unit_m2": 60, "frame": True, "core": True, "units": True,
           "foundation": True, "logistics": True}
    r = c.post(f"/projects/{lp}/generate/massing", json=ask)
    assert r.status_code == 200, r.text[:300]
    planned = r.json()["metrics"]["logistics"]
    got = c.get(f"/projects/{lp}/logistics").json()["resources"]
    assert {x["kind"] for x in got} == {"crane", "gate", "fence", "laydown"}, got
    assert [x["radius"] for x in got if x["kind"] == "crane"] == [round(planned["crane"]["radius_m"], 1)]
    assert c.get(f"/projects/{lp}/logistics/clash").json()["cranes"] == 1
    crane = next(x for x in got if x["kind"] == "crane")
    assert crane["position"][:2] == planned["crane"]["at"] and crane["position"][1] < -9, crane      # east, north: out in the street
    # a list that went to the browser and back is still the generator's, so a new building brings its own
    c.put(f"/projects/{lp}/logistics", json={"resources": [{**x, "position": [round(v, 9) + 0 for v in x["position"]]} for x in got]})
    r = c.post(f"/projects/{lp}/generate/massing", json={**ask, "height_limit": 13, "rear_setback": 12})
    now = r.json()["metrics"]["logistics"]["crane"]
    lower = next(x for x in c.get(f"/projects/{lp}/logistics").json()["resources"] if x["kind"] == "crane")
    assert lower["radius"] == round(now["radius_m"], 1) != crane["radius"], (lower, crane)
    assert c.post(f"/projects/{lp}/generate/massing", json={**ask, "logistics": False}).status_code == 200
    assert c.get(f"/projects/{lp}/logistics").json()["resources"] == [], "the old building's plan outlived it"
    assert c.post(f"/projects/{lp}/generate/massing", json=ask).status_code == 200
    c.put(f"/projects/{lp}/logistics", json={"resources": [{**crane, "label": "Ours"}]})
    assert c.post(f"/projects/{lp}/generate/massing", json=ask).status_code == 200
    assert [x["label"] for x in c.get(f"/projects/{lp}/logistics").json()["resources"]] == ["Ours"], "an edited plan was replaced"
    # what the panel saved before, east, up, north, is read the right way round
    # --- building systems: drawn in the model, counted in the reply, and refused without what they start from -----
    whole = {**ask, "rooms": True, "systems": True}
    r = c.post(f"/projects/{lp}/generate/massing", json=whole)
    assert r.status_code == 200, r.text[:300]
    inside = r.json()["metrics"]["systems"]
    assert inside["sprinklers"] > 20 and inside["feet"]["cold"] > 100 and "runs" not in inside and "gear" not in inside, inside
    for lacks in ("rooms", "logistics", "core"):
        r = c.post(f"/projects/{lp}/generate/massing", json={**whole, lacks: False})
        assert r.status_code == 422 and "Building systems need" in r.text, (lacks, r.status_code, r.text[:200])

    # --- a steel frame: with a plan for putting it up, and refused where nothing would brace it or hold it
    r = c.post(f"/projects/{lp}/generate/massing", json={**ask, "steel": True})
    assert r.status_code == 200, r.text[:300]
    got = r.json()["metrics"]
    assert got["structure"]["system"].startswith("Steel frame") and got["steel"]["tons"] > 5 and "pieces" not in got["steel"], got["steel"]
    assert got["erection"]["days"] >= 1 and "lifts" not in got["erection"], got["erection"]
    for lacks in ({"core": False}, {"frame": False}, {"units": False}, {"use_type": "commercial"}, {"unit_layout": "walkup"}):
        r = c.post("/generate/massing/preview", json={**ask, "steel": True, **lacks})
        assert r.status_code == 422 and "steel frame" in r.text, (lacks, r.status_code, r.text[:200])

    from aec_api import logistics
    old = [{"id": "old", "kind": "crane", "radius": 9, "position": [3, 0, 7]}]
    assert logistics.resources_of({"resources": old})[0]["position"] == [3, 7, 0]
    c.put(f"/projects/{lp}/logistics", json={"resources": old})                       # saved now, that is 7 m up, and stays so
    assert c.get(f"/projects/{lp}/logistics").json()["resources"][0]["position"] == [3, 0, 7]
    c.put(f"/projects/{lp}/logistics", json={"resources": [{"id": "mine", "kind": "trailer"}]})
    assert c.post(f"/projects/{lp}/generate/massing", json=ask).status_code == 200
    assert [x["id"] for x in c.get(f"/projects/{lp}/logistics").json()["resources"]] == ["mine"]
    bare = {k: v for k, v in ask.items() if k not in ("lot_width", "lot_depth")} | {"lot_area": 464}
    r = c.post("/generate/massing/preview", json=bare)
    assert r.status_code == 422 and "rectangular lot" in r.text, r.text[:200]
    r = c.post("/generate/massing/preview", json={"lot_width": 1e9, "lot_depth": 30, "far": 0.5, "coverage_max": 0.6, "logistics": True})
    assert r.status_code == 422 and "of street" in r.text, r.text[:200]
    # turned on or off, a lot's limits still bound the plate: a sliver of coverage is not rounded up to a metre
    thin = {"lot_width": 10, "lot_depth": 100, "far": 0.01, "coverage_max": 0.005, "front_setback": 0, "rear_setback": 0, "side_setback": 0, "height_limit": 7}
    assert c.post("/generate/massing/preview", json=thin).json()["metrics"]["plate_w"] == 0.71
    assert c.post("/generate/massing/preview", json={**thin, "walls_inside_lot": True}).status_code == 422

    # --- family catalog (static, no project) --------------------------------
    r = c.get("/families/catalog")
    assert r.status_code == 200, r.text
    cat = r.json()
    assert cat["count"] >= 12, cat["count"]
    assert {"Furniture", "Sanitary", "Appliance", "Plant"} <= set(cat["categories"]), cat["categories"]

    # --- stateless massing preview (pure math + proforma, no model written) --
    r = c.post("/generate/massing/preview", json={"lot_width": 50, "lot_depth": 40, "far": 3.0,
                                                  "use_type": "residential", "height_limit": 24})
    assert r.status_code == 200, r.text
    prev = r.json()
    assert prev["metrics"]["floors"] >= 1 and prev["metrics"]["units"] > 0, prev["metrics"]
    assert prev["metrics"]["building_height_m"] <= 24, "height limit must bind"
    assert "proforma" in prev
    assert c.post("/generate/massing/preview", json={"far": 3.0}).status_code == 422  # bad input

    # --- generate a model on a project, then furnish it ----------------------
    pid = c.post("/projects", json={"name": "Gen Test"}).json()["id"]
    r = c.post(f"/projects/{pid}/generate/massing",
               json={"lot_width": 40, "lot_depth": 30, "far": 2.5, "use_type": "residential", "land_cost": 5_000_000})
    assert r.status_code == 200, r.text
    g = r.json()
    floors = g["metrics"]["floors"]
    assert g["source_ifc"] and floors >= 1, g
    # generate seeds a dev_budget so Sources & Uses isn't $0 right after generating (was a gap)
    su = c.get(f"/projects/{pid}/sources-uses").json()
    assert su["total_uses"] > 5_000_000, su   # at least the land + hard costs flowed through

    # generate also completes the GC pillar: cost codes + budget + GMP + cost-loaded schedule
    assert g["gc_seed"]["seeded"] and g["gc_seed"]["activities"] == floors, g["gc_seed"]
    codes = {r["data"]["code"]: r["id"] for r in c.get(f"/projects/{pid}/modules/cost_code?limit=200").json()}
    assert {"01-0000", "03-3000", "05-1000", "23-0000", "26-0000", "09-0000"} <= set(codes), codes
    # the other trades get a code so their packages trace, and NO budget line: the split covers six
    budgeted = {r["data"]["cost_code"] for r in c.get(f"/projects/{pid}/modules/budget?limit=200").json()}
    assert len(budgeted) == 6 and len(codes) > 6, (len(budgeted), len(codes))
    assert len(c.get(f"/projects/{pid}/modules/schedule_activity").json()) == floors, "one structure activity per floor"
    gmp = c.get(f"/projects/{pid}/budget/gmp").json()
    assert gmp["gmp"]["computed"] > 0 and gmp["gmp"]["contract_value"] > 0, gmp["gmp"]
    # the GMP is relational to the developer's hard cost (reconciliation surfaces the delta to sync)
    recon = c.get(f"/projects/{pid}/dev-budget/gmp-reconciliation").json()
    assert recon["gc_gmp"] > 0 and recon["dev_hard_cost"] > 0, recon
    cf = c.get(f"/projects/{pid}/budget/cashflow").json()
    assert cf["loaded_activities"] == floors and cf["total"] > 0, cf   # the schedule is cost-loaded

    # the generated IFC is real: storeys + renderable slabs at metre scale
    src = c.get(f"/projects/{pid}").json()["source_ifc"]
    m = open_model(src)
    assert len(m.by_type("IfcBuildingStorey")) == floors, m.by_type("IfcBuildingStorey")
    assert len(m.by_type("IfcSlab")) == floors, "renderable floor plate per level"
    assert len(m.by_type("IfcSpace")) == floors
    assert abs(uunit.calculate_unit_scale(m) - 1.0) < 1e-9, "model must be in metres (mm regression)"

    # R3 structural advisor rode along: per-floor column taper + lateral core in the metrics
    stc = g["metrics"]["structure"]
    sched = stc["column_schedule"]
    assert len(sched) == floors and sched[0]["floors_carried"] == floors, sched
    assert sched[0]["side_mm"] >= sched[-1]["side_mm"], "columns taper base->top"
    assert "lateral_core" in stc and "provided" in stc["lateral_core"], stc["lateral_core"]

    # blank authoring model — the from-scratch start for the modeler (base IFC + levels + ground datum)
    bpid = c.post("/projects", json={"name": "Scratch"}).json()["id"]
    br = c.post(f"/projects/{bpid}/model/blank", json={"name": "From Scratch", "storeys": 4, "storey_height": 3.0})
    assert br.status_code == 200 and br.json()["storeys"] == 4, br.text
    bsrc = c.get(f"/projects/{bpid}").json()["source_ifc"]
    bm = open_model(bsrc)
    assert len(bm.by_type("IfcBuildingStorey")) == 4, "4 levels authored"
    assert len(bm.by_type("IfcSlab")) == 1 and len(bm.by_type("IfcWall")) == 0, "ground datum only, no building"
    assert bm.by_type("IfcProject") and bm.by_type("IfcBuilding"), "valid spatial structure to author into"
    assert abs(bm.by_type("IfcBuildingStorey")[1].Elevation - 3.0) < 1e-6, "levels at the requested height"

    # place a family via the add_family recipe (publish off; node not required in the gate)
    r = c.post(f"/projects/{pid}/edit",
               json={"recipe": "add_family", "params": {"family": "sofa", "position": [5.0, 5.0]},
                     "publish": False})
    assert r.status_code == 200, r.text
    src2 = c.get(f"/projects/{pid}").json()["source_ifc"]
    m2 = open_model(src2)
    furn = m2.by_type("IfcFurniture")
    assert len(furn) == 1 and m2.by_type("IfcFurnitureType"), m2.by_type("IfcFurniture")
    assert ue.get_type(furn[0]) is not None, "placed family has no type"

print(f"GENERATE OK - catalog {cat['count']} families; preview (height-bound {prev['metrics']['floors']}fl); "
      f"generated {floors}-floor metre-scale model (storeys+slabs+spaces); add_family -> IfcFurniture placed")

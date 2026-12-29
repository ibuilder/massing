"""NYC address lookup: right lot or a refusal, sourced zoning, and preview units == drawn units.
The two city feeds are mocked with rows copied from the live services on 2026-12-28.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_nyc_site.py"""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_nyc_site.db"
os.environ["STORAGE_DIR"] = "./test_storage_nyc_site"
os.environ["IFC_DIR"] = "./test_ifc_nyc_site"
os.environ.pop("AEC_RBAC", None)
if os.path.exists("./test_nyc_site.db"):
    os.remove("./test_nyc_site.db")

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import nyc_site, opendata  # noqa: E402
from aec_api.main import app  # noqa: E402

ROW = {"bbl": "3016410059.00000000", "address": "645 MADISON STREET", "zipcode": "11221", "zonedist1": "R6B",
       "lotarea": "6500", "lotfront": "65.0000000", "lotdepth": "100.0000000", "bldgarea": "0",
       "residfar": "2.00000000000", "commfar": "0.00000000000", "facilfar": "2.00000000000",
       "affresfar": "2.40000000000", "irrlotcode": False, "splitzone": False,
       "transitzone": "Inner Transit Zone", "version": "26v3"}


def feature(house, zipcode="11221", bbl="3016410059", match="exact"):
    return {"geometry": {"coordinates": [-73.93, 40.68]}, "properties": {
        "housenumber": house, "postalcode": zipcode, "label": f"{house} MADISON STREET, Brooklyn, NY, USA",
        "borough": "Brooklyn", "match_type": match, "confidence": 1, "addendum": {"pad": {"bbl": bbl}}}}


answers, asked = [], []
nyc_site._geosearch = lambda text: list(answers)


def fake_fetch(domain, dataset, where, q, order, limit):
    asked.append((domain, dataset, where))
    return [ROW]


opendata._fetch = fake_fetch
URL = "/parcels/nyc/lookup"

with TestClient(app) as c:
    answers[:] = [feature("645")]
    r = c.get(URL, params={"address": "645 Madison Street, Brooklyn 11221"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert asked == [("data.cityofnewyork.us", "64uk-42ks", "bbl=3016410059")], asked
    assert d["districts"] == ["R6B"] and d["far"]["residential"] == 2.0 and d["massing"]["far"] == 2.0, d
    assert abs(d["massing"]["lot_width"] - 19.812) < .001 and abs(d["massing"]["lot_area"] - 603.87) < .1, d
    assert d["match"]["exact"] is True and d["source"]["version"] == "26v3"
    # what the record cannot say is listed and is NOT quietly present in the massing inputs
    gaps = {g["field"] for g in d["needs_input"]}
    assert {"height_limit", "rear_setback", "coverage_max"} <= gaps and not gaps & set(d["massing"]), d

    # a best guess is not a match: wrong house number, wrong ZIP (Long Island), no lot id, nothing at all
    for wrong in ([feature("647")], [feature("645", "10001")], [feature("645", bbl="")], []):
        answers[:] = wrong
        r = c.get(URL, params={"address": "645 Madison Street 11221"})
        assert r.status_code == 404, (wrong, r.text)
    assert c.get(URL, params={"address": "Madison Street"}).status_code == 404
    assert c.get(URL, params={"address": "645 Madison Street", "use": "casino"}).status_code == 422
    # a later candidate can still be the right one; Queens hyphens compare equal; a fallback says so
    answers[:] = [feature("647"), feature("645", match="fallback")]
    assert c.get(URL, params={"address": "645 Madison St"}).json()["match"]["exact"] is False
    answers[:] = [feature("3710")]
    assert c.get(URL, params={"address": "37-10 30 St"}).status_code == 200

    # no floor area for the use -> blocked, no invented envelope
    answers[:] = [feature("645")]
    b = c.get(URL, params={"address": "645 Madison Street", "use": "commercial"}).json()
    assert b["massing"] is None and "commercial" in b["blocked"], b
    odd = nyc_site.zoning_inputs({**ROW, "irrlotcode": True, "splitzone": True, "bldgarea": "1200", "landmark": "X"})
    assert len(odd["flags"]) == 4, odd["flags"]

    def down(*a):
        raise opendata.OpendataError("secret upstream detail")
    opendata._fetch = down
    r = c.get(URL, params={"address": "645 Madison Street"})
    assert r.status_code == 502 and "secret" not in r.text, r.text

    # lookup -> preview -> generate: the pro forma prices exactly the units the model draws
    body = {**d["massing"], "front_setback": 0, "rear_setback": 9.144, "side_setback": 0, "coverage_max": .6,
            "height_limit": 16.7, "floor_to_floor": 3.1, "avg_unit_m2": 65, "units": True, "core": True,
            "envelope": True, "frame": True, "unit_layout": "corridor"}
    pv = c.post("/generate/massing/preview", json=body).json()
    m = pv["metrics"]
    assert m["layout"]["fitted"] and m["units"] == m["layout"]["units_per_floor"] * m["floors"], m
    rent = pv["proforma"]["assumptions"]["operations"]["potential_rent_annual"]
    assert rent == m["units"] * 3000 * 12, (rent, m["units"])
    pid = c.post("/projects", json={"name": "Madison"}).json()["id"]
    g = c.post(f"/projects/{pid}/generate/massing", json=body)
    assert g.status_code == 200, g.text
    import ifcopenshell

    from aec_api.routers.authoring import _ifc_path
    drawn = [s for s in ifcopenshell.open(str(_ifc_path(pid, "source.ifc"))).by_type("IfcSpace")
             if (s.LongName or "").startswith("Unit ")]
    assert len(drawn) == m["units"], (len(drawn), m["units"])
    print(f"NYC-SITE OK - 645 Madison St: R6B, FAR 2.0 -> {m['layout']['scheme']} plan, {m['units']} units "
          f"priced and drawn on {m['floors']} floors")

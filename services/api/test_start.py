"""START: the public page's three endpoints. A sentence is read or its gaps are listed, every building offered
really fits the lot it was offered for, and the package says the same thing as the option it came from.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_start.py"""
import io
import os
import zipfile

os.environ["DATABASE_URL"] = "sqlite:///./test_start.db"
os.environ["STORAGE_DIR"] = "./test_storage_start"
os.environ["IFC_DIR"] = "./test_ifc_start"
os.environ["AEC_THROTTLE_START_OPTIONS_RPM"] = "0"
os.environ["AEC_THROTTLE_START_PACKAGE_RPM"] = "0"      # back on for its own check at the end
os.environ["AEC_RBAC"] = "1"           # the page has no account behind it, so it must work with sign-in enforced
if os.path.exists("./test_start.db"):
    os.remove("./test_start.db")

import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from pypdf import PdfReader  # noqa: E402

from aec_api.main import app  # noqa: E402
from aec_api.quickstart import MAX_BAR_M, SIZE_BY_BEDS, read_brief  # noqa: E402
from aec_api.trade_scopes import building_facts  # noqa: E402

# --- reading a sentence
for text, units, floors, size in [
        ("24 apartments over a café, mostly two-bedrooms", 24, None, SIZE_BY_BEDS[2]),
        ("a 5 story condo", None, 5, None),
        ("twenty-four units on six floors", 24, 6, None),
        ("8 one-bedrooms and 4 two-bedrooms", 12, None, round((8 * SIZE_BY_BEDS[1] + 4 * SIZE_BY_BEDS[2]) / 12, 1)),
        ("12 studio apartments", 12, None, SIZE_BY_BEDS[0]),
        ("something nice", None, None, None), ("", None, None, None)]:
    got = read_brief(text)
    assert (got["units"], got["floors"], got["avg_unit_m2"]) == (units, floors, size), (text, got)
cafe = read_brief("24 apartments over a café with parking")
# GROUND-USE: the cafe is DRAWN now — its own floor, rent, cost and code checks — so it moves out of
# the refusal list and into `heard`. Parking at street level still is not drawn, and still says so:
# the point of that list was never that it was long.
# NOT additive with main's line here, which asserted `not_drawn == ["a ground-floor shop or cafe",
# "parking"]`: that is this file's PRE-GROUND-USE expectation, and `_NOT_DRAWN` no longer carries the
# shop/cafe entry at all, so keeping both assertions would have asserted two different behaviours of
# one call. Main's steel loop below IS additive and is kept whole.
assert cafe["ground_use"] == "cafe" and cafe["not_drawn"] == ["parking"], cafe
assert "a cafe at street level" in cafe["heard"], cafe["heard"]
for text, steel in (("40 apartments in steel", True), ("a steel-framed building", True), ("Steel frame, 5 floors", True), ("20 apartments", False),
                    ("20 apartments, no steel", False), ("concrete, not steel", False), ("concrete instead of steel", False),
                    ("20 units with steel windows", False), ("40 apartments without a steel frame", False), ("5 floors, not a steel frame", False),
                    ("we don't want steel", False), ("no more than 5 floors, in steel", True), ("not wood, a steel frame", True)):
    assert read_brief(text)["steel"] is steel, text
assert read_brief("a hotel")["other_use"] == "hotel" and read_brief("20 apartments")["other_use"] is None

LOT = {"lot_width": 30.48, "lot_depth": 30.48, "far": 3.0, "coverage_max": 0.6, "front_setback": 0, "rear_setback": 9.14,
       "side_setback": 0, "land_cost": 2.5e6, "hard_cost_psf": 400, "rent_psf_month": 4.5, "exit_cap": 0.05}
world = ifcopenshell.geom.settings()
world.set("use-world-coords", True)
with TestClient(app) as c:
    before = c.get("/projects").status_code
    assert before in (401, 403), before              # sign-in really is on, so the 200s below mean something
    assert c.post("/start/brief", json={"text": "10 units"}).json()["units"] == 10

    # --- every option fits the lot, the ratio and the height it was offered for
    for change in ({}, {"units": 24, "avg_unit_m2": 85}, {"height_limit": 12.0}, {"floors": 3}, {"far": 0.5}, {"lot_area": 700},
                   {"far": 15, "coverage_max": 1, "lot_width": 150, "lot_depth": 150},
                   {"lot_width": 60, "lot_depth": 90}, {"lot_width": 14}, {"lot_width": 60, "lot_depth": 40, "side_setback": 3}):
        ask = {**LOT, **change}
        found = c.post("/start/options", json=ask)
        assert found.status_code == 200, found.text
        opts = found.json()["options"]
        assert 1 <= len(opts) <= 3 and found.json()["reason"] is None, (change, opts)
        assert len({(o["floors"], o["units"], str(o["plate"])) for o in opts}) == len(opts), change
        lot_m2 = ask.get("lot_area") or ask["lot_width"] * ask["lot_depth"]
        for o in opts:
            w, d = o["plate"]
            assert sum(o["mix"].values()) == o["units"], o["mix"]
            assert o["floors"] * w * d <= ask["far"] * lot_m2 * 1.001, (change, o["id"], o["far_used"])
            assert w * d <= ask["coverage_max"] * lot_m2 * 1.001, (change, o["id"])
            assert w <= ask["lot_width"] - 2 * ask["side_setback"] + 0.01, (change, w)
            assert d <= ask["lot_depth"] - ask["front_setback"] - ask["rear_setback"] + 0.01, (change, d)
            assert d <= MAX_BAR_M + 0.01, (change, d)            # the corridor runs along the street
            assert o["height_ft"] * 0.3048 <= ask.get("height_limit", 80) + 0.2, (change, o["height_ft"])
            assert o["floors"] <= ask.get("floors", 25)
            assert o["pencils"] is (o["yield_on_cost"] > ask["exit_cap"])
            # drawn == counted, floor by floor: a building may hold one apartment more on some floors
            assert len(o["layout_of"]) == o["floors"], change
            drawn = [u for i in o["layout_of"] for u in o["layouts"][i]["units"]]
            assert len(drawn) == o["units"], (change, o["id"], len(drawn))
            for u in drawn:                                 # a bedroom is counted because it was drawn
                assert u["bedrooms"] == sum(r["name"] == "Bedroom" for r in u["rooms"]), (change, u)
            for beds, k in enumerate(("Studio", "1BR", "2BR", "3BR")):
                assert o["mix"].get(k, 0) == sum(bool(u["rooms"]) and u["bedrooms"] == beds for u in drawn), (change, o["mix"])
            assert abs(sum(u["area_m2"] for u in drawn) * 10.7639 / o["units"] - o["avg_unit_sf"]) < 3, change
            for plan in o["layouts"]:                       # nothing drawn over anything else, or off the floor
                rects = [plan["core"], plan["corridor"], plan["stairs"][1], *[u["rect"] for u in plan["units"]]]
                assert all(-w / 2 - 0.01 <= x0 < x1 <= w / 2 + 0.01 and -d / 2 - 0.01 <= y0 < y1 <= d / 2 + 0.01
                           for x0, y0, x1, y1 in rects), (change, rects)
                for i, a in enumerate(rects):
                    for b in rects[i + 1:]:
                        lap = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
                        assert min(lap) <= 0.01, (change, a, b)
                lift, stair = plan["lift"], plan["stairs"][0]
                assert min(lift[0], stair[0]) >= plan["core"][0] and max(lift[2], stair[2]) <= plan["core"][2]
                assert lift[2] <= stair[0] and sum(len(wl["doors"]) for wl in plan["walls"]) == len(plan["units"]) + 3 + 2 * bool(plan["service"])          # the lobby, and the meter room off it

    # --- a third building offered for comparison is still near the number of homes asked for
    for change in ({"units": 60}, {"units": 24, "lot_width": 18}, {"units": 60, "lot_width": 45, "ground_use": "retail"}):
        near, *others = c.post("/start/options", json={**LOT, "height_limit": 24, **change}).json()["options"]
        assert near["id"] == "idea" and others, change
        assert all(o["units"] >= near["units"] / 2 for o in others if o["id"] in ("larger", "smaller")), (change, others)

    # --- rent follows the bedrooms: a size with its own figure earns that, the rest earn their area
    def roll(o):
        return {r["kind"]: r for r in o["rents"]}
    MIXED = {**LOT, "units": 24}                 # the closest building holds more than one size
    plain = c.post("/start/options", json=MIXED).json()["options"]
    for o in plain:
        assert {k: r["units"] for k, r in roll(o).items()} == o["mix"] and not any(r["given"] for r in o["rents"])
        assert all(abs(r["rent_month"] - 4.5 * r["avg_sf"]) < 3 for r in o["rents"]), o["rents"]
        assert o["rent_year"] == sum(r["units"] * r["rent_month"] for r in o["rents"]) * 12
        assert abs(o["rent_year"] / (o["units"] * o["avg_unit_sf"] * 54) - 1) < 0.002      # the same as one rent per sq ft
    ask = {"Studio": 2900, "2BR": 4300, "3BR": 5200}
    priced = c.post("/start/options", json={**MIXED, "rent_by_beds": ask}).json()["options"]
    kinds = set()
    for o in priced:
        for k, r in roll(o).items():
            assert r["given"] is (k in ask) and (r["rent_month"] == ask[k] if k in ask else abs(r["rent_month"] - 4.5 * r["avg_sf"]) < 3), r
            kinds.add(k)
        assert o["rent_year"] == sum(r["units"] * r["rent_month"] for r in o["rents"]) * 12
    assert "1BR" in kinds and kinds & set(ask), kinds            # one left to its area, and one priced
    best = max(o["yield_on_cost"] for o in priced)
    assert roll(max(plain, key=lambda o: o["yield_on_cost"])).keys() != roll(next(o for o in priced if o["yield_on_cost"] == best)).keys()
    for bad in ({"4BR": 1}, {"Studio": 0}, {"Studio": 1e9}, {"Open": 5}):
        assert c.post("/start/options", json={**LOT, "rent_by_beds": bad}).status_code == 422, bad
    # the same count on the same footprint can hold different sizes, and the better-paying one must not be dropped
    small = {**LOT, "lot_width": 15.24, "far": 1.0, "coverage_max": 0.8, "jurisdiction": "nyc", "floors": 1,
             "rent_by_beds": {"Studio": 2000, "1BR": 4000}}
    top = max(c.post("/start/options", json=small).json()["options"], key=lambda o: o["yield_on_cost"])
    assert (top["units"], roll(top)["1BR"]["units"], top["rent_year"]) == (3, 3, 12_000 * 12), top["rents"]      # the fourth place is the meter room
    # the workbook and a saved project price it the same way
    o = priced[0]
    assert {r["given"] for r in o["rents"]} == {True, False}, o["rents"]
    z = zipfile.ZipFile(io.BytesIO(c.post("/start/package", json={"request": o["request"]}).content))
    book = load_workbook(io.BytesIO(z.read("pro-forma.xlsx")))
    rows = [r for r in book["Rent"].iter_rows(min_row=2, values_only=True) if r[0] != "Total"]
    assert [(r[1], r[2], r[3]) for r in rows] == [(r["units"], r["avg_sf"], r["rent_month"]) for r in o["rents"]], rows
    assert sum(r[1] * r[3] for r in rows) * 12 == book["Summary"]["B7"].value == o["rent_year"]

    # some of these buildings must have floors that differ, or the per-floor check above proves nothing
    big = c.post("/start/options", json={**LOT, "lot_width": 60, "lot_depth": 40}).json()["options"]
    mixed = next(o for o in big if len(o["layouts"]) > 1)

    # --- a New York lot carries its code screen, and only what fails is spelled out
    nyc = c.post("/start/options", json={**LOT, "jurisdiction": "nyc", "front_setback": 0}).json()["options"]
    assert all(any("NYC code checks need a person" in n for n in o["notes"]) for o in nyc), nyc[0]["notes"]
    assert not any("NYC" in n for o in opts for n in o["notes"])
    assert c.post("/start/options", json={**LOT, "jurisdiction": "london"}).status_code == 422

    # --- a lot that takes nothing says why, and a silly one is refused
    tiny = c.post("/start/options", json={**LOT, "lot_width": 4.5, "lot_depth": 20}).json()
    assert tiny["options"] == [] and "one stair" in tiny["reason"], tiny
    for bad in ({"lot_width": 1000}, {"far": 0}, {"exit_cap": 0}, {"rent_psf_month": -1}, {"floors": 90}):
        assert c.post("/start/options", json={**LOT, **bad}).status_code == 422, bad

    # --- a narrow lot gets a one-stair walk-up: every size from 18 to 30 ft, and no taller than one stair allows
    ROW = {**LOT, "coverage_max": 0.8, "far": 4.0, "height_limit": 22.9}
    walk = None
    for feet in (18, 20, 22, 25, 30):
        for place, top in (("nyc", 4), ("", 3)):
            opts = c.post("/start/options", json={**ROW, "lot_width": feet * 0.3048, "jurisdiction": place}).json()["options"]
            assert opts and (place or all(o["walkup"] for o in opts)), (feet, place, opts)     # the elevator kind is New York's
            opts = [o for o in opts if o["walkup"]]
            assert max((o["floors"] for o in opts), default=0) <= top, (feet, place, opts)
            for o in opts:
                w, d = o["plate"]
                assert o["walkup"] and w * d <= 232.3 and w <= feet * 0.3048 + 0.01, (feet, o["plate"])
                assert any("one stair" in n for n in o["notes"]) and not any(n.startswith("Fails") for n in o["notes"]), o["notes"]
                assert sum(len(o["layouts"][i]["units"]) for i in o["layout_of"]) == o["units"]
                assert all(p["lift"] is None and len(p["stairs"]) == 1 for p in o["layouts"])
                assert [bool(o["layouts"][i]["entry"]) for i in o["layout_of"]] == [True] + [False] * (o["floors"] - 1)
                walk = o if o["units"] > o["floors"] else walk
    both = c.post("/start/options", json={**ROW, "lot_width": 10.06, "jurisdiction": "nyc"}).json()["options"]
    assert {o["walkup"] for o in both} == {True, False} or any(o["compact"] for o in both), "where several kinds fit, they compete"

    # --- NARROW-LOT: elevator buildings on New York lots of 20 to 55 ft, with the stairs its code asks for
    kinds, lifted = set(), None
    for feet, far, floors in ((20, 3.0, 6), (25, 3.9, 9), (37, 3.9, 7), (50, 2.4, 6), (55, 4.0, 8)):
        ask = {**ROW, "lot_width": feet * 0.3048, "far": far, "height_limit": 29.0, "jurisdiction": "nyc"}
        found = [o for want in ({}, {"floors": floors}) for o in c.post("/start/options", json={**ask, **want}).json()["options"] if o["compact"]]
        assert found, feet
        for o in found:
            w, d = o["plate"]
            assert o["stairs"] == (1 if o["floors"] <= 6 and w * d <= 185.9 else 2), (feet, o["floors"], w * d, o["stairs"])
            assert o["units"] <= int(feet * 100 * far / 680 + 0.25), (feet, o["units"], "more homes than ZR 23-52 allows")
            assert o["floors"] * w * d <= far * feet * 100 * 0.092903 * 1.001 and not o["walkup"]
            assert sum(len(o["layouts"][i]["units"]) for i in o["layout_of"]) == o["units"] == sum(o["mix"].values())
            assert all(p["lift"] and len(p["stairs"]) == o["stairs"] for p in o["layouts"])
            assert [bool(o["layouts"][i]["entry"]) for i in o["layout_of"]] == [True] + [False] * (o["floors"] - 1)
            assert not any(n.startswith("Fails") for n in o["notes"]), o["notes"]
            assert any("has to confirm it" in n for n in o["notes"])
            kinds.add(o["stairs"])
            lifted = o if o["stairs"] == 2 and feet == 50 else lifted
    assert kinds == {1, 2} and lifted
    z = zipfile.ZipFile(io.BytesIO(c.post("/start/package", json={"request": lifted["request"]}).content))
    facts = building_facts(ifcopenshell.file.from_string(z.read("model.ifc").decode()))
    assert (facts["units"], facts["elevators"], facts["stairs"]) == (lifted["units"], lifted["floors"], 2 * lifted["floors"]), facts
    assert any("Elevator" in n for n in z.namelist()) and "interlocking" in z.read("decide-first.txt").decode()
    assert len(PdfReader(io.BytesIO(z.read("drawings.pdf"))).pages) >= 2
    for bad in ({"jurisdiction": ""}, {"lot_width": 30.0}, {"lot_width": 5.0, "side_setback": 0}):
        got = c.post("/start/package", json={"request": {**lifted["request"], **bad}})
        assert got.status_code == 422, (bad, got.status_code, got.text[:200])
    assert not any(o["walkup"] for o in c.post("/start/options", json=LOT).json()["options"])
    r = c.post("/start/package", json={"request": walk["request"]})
    assert r.status_code == 200, r.text[:300]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    row = ifcopenshell.file.from_string(z.read("model.ifc").decode())
    facts = building_facts(row)
    assert (facts["units"], facts["elevators"], facts["stairs"]) == (walk["units"], 0, walk["floors"]), facts
    assert not row.by_type("IfcColumn") and not any("Elevator" in n for n in z.namelist())
    assert len(PdfReader(io.BytesIO(z.read("drawings.pdf"))).pages) == 8 + len(walk["layouts"])
    assert "no elevator" in z.read("decide-first.txt").decode()
    for bad in ({"height_limit": 15.6}, {"lot_width": 14.0}, {"lot_width": 5.0}):      # five floors, too wide, too narrow
        got = c.post("/start/package", json={"request": {**walk["request"], "far": 9, "side_setback": 0, **bad}})
        assert got.status_code == 422 and "walk-up" in got.text, (bad, got.status_code, got.text[:200])

    # --- the package agrees with the option
    o = c.post("/start/options", json={**LOT, "units": 24, "avg_unit_m2": 85}).json()["options"][0]
    r = c.post("/start/package", json={"name": "Main St <b>\n= 1", "request": o["request"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip", r.text[:300]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"README.txt", "model.ifc", "drawings.pdf", "pro-forma.xlsx", "decide-first.txt"} <= names, names
    scopes = [n for n in names if n.startswith("trade-scopes/") and n.endswith(".docx")]
    assert len(scopes) >= 10, scopes
    assert not any(n.startswith("/") or ".." in n for n in names)
    model = ifcopenshell.file.from_string(z.read("model.ifc").decode())
    assert len(model.by_type("IfcBuildingStorey")) >= o["floors"]
    assert building_facts(model)["units"] == o["units"]             # the model holds the apartments that were priced
    pages = PdfReader(io.BytesIO(z.read("drawings.pdf"))).pages
    sheets = [*(f"A-10{k + 1}" for k in range(len(o["layouts"]))), "A-201", "S-101", "L-101", "L-102", "P-101", "FP-101", "M-101", "E-101"]
    assert [n in p.extract_text() for n, p in zip(sheets, pages, strict=True)] == [True] * len(sheets)
    # what it stands on: the page draws the footings the model and the schedule hold, and says the soil is a guess
    under = o["foundation"]
    assert under["soil_tsf"] == 3 and under["boxes"] and under["bulkheads"] and all(b[4] < b[5] <= 0 for b in under["boxes"])
    assert any("guess until somebody drills" in n for n in o["notes"])
    marks = [ln.split(",")[0] for ln in z.read("footings.csv").decode().splitlines() if ln.startswith("F") and ln[1].isdigit()]
    footed = [e.Name.split()[0] for e in [*model.by_type("IfcFooting"), *model.by_type("IfcSlab")] if e.Name[0] == "F" and e.Name[1].isdigit()]
    assert marks and sorted(marks) == sorted(footed), (marks, footed)
    assert "Confirm what soil" in z.read("decide-first.txt").decode() and any(n.startswith("trade-scopes/07") for n in names)
    # outside walls stay on the lot, and the site plan puts the same building on it
    site = {s["kind"]: s for s in o["site"]["shapes"]}
    lot_box, wall_box = site["lot"]["rect"], site["building"]["rect"]
    assert abs(lot_box[2] - lot_box[0] - LOT["lot_width"]) < 0.02 and abs(lot_box[3] - lot_box[1] - LOT["lot_depth"]) < 0.02, lot_box
    for wall in model.by_type("IfcWall"):
        shape = ifcopenshell.geom.create_shape(world, wall)
        v = list(shape.geometry.verts)
        assert min(v[0::3]) >= lot_box[0] - 0.011 and max(v[0::3]) <= lot_box[2] + 0.011 and min(v[1::3]) >= lot_box[1] - 0.011, (wall.Name, lot_box)
    assert wall_box[0] >= lot_box[0] - 0.011 and wall_box[1] >= lot_box[1] - 0.011
    said = z.read("site-logistics.txt").decode()
    assert all(n in said for n in (*o["site"]["notes"], *o["site"]["needs"], *o["site"]["unknown"])), said
    assert dict(walk["services"]["key"])["bulkhead"] == "Stair on the roof", "a walk-up has no elevator"
    line = o["services"]                                     # fire access and utilities say the same on the page and in the package
    said = z.read("fire-and-utilities.txt").decode()
    assert all(n in said for n in (*line["notes"], *line["needs"], *line["unknown"])), said
    assert {k for k, _ in line["key"]} >= {s["kind"] for s in line["shapes"]} - {"road", "sidewalk", "lot", "building", "truck"}
    assert any(f"for {o['units']} apartments with" in n for n in line["notes"]) and any("standpipe" in n or "sprinklers" in n for n in line["notes"])
    assert any("Concrete pump" in n for n in o["site"]["notes"]) and any("street is assumed" in n for n in o["site"]["unknown"])
    # the pipes, ducts and feeders: the same ones on the page, in the notes and in the model, in place of the stand-in boxes
    inside, said = o["systems"], z.read("building-systems.txt").decode()
    assert all(n in said for n in (*inside["notes"], *inside["unknown"])), said
    drawn = sum(len(g["runs"]) * len(g["floors"]) for g in inside["groups"])
    runs = [e for cls in ("IfcPipeSegment", "IfcDuctSegment", "IfcCableCarrierSegment") for e in model.by_type(cls)]
    assert 0 < drawn <= len(runs) and len(runs) - drawn < 0.02 * len(runs), (drawn, len(runs))      # two runs a hair apart are one to the page
    assert not any(e.Name in ("Supply riser", "Plumbing riser", "Diffuser") for e in model.by_type("IfcDistributionElement"))
    grouped = {s.PredefinedType: len(s.IsGroupedBy[0].RelatedObjects) for s in model.by_type("IfcDistributionSystem")}
    assert set(grouped) == {"FIREPROTECTION", "ELECTRICAL", "REFRIGERATION", "DOMESTICCOLDWATER", "DOMESTICHOTWATER", "VENTILATION", "AIRCONDITIONING", "WASTEWATER"}, grouped
    assert len([e for e in model.by_type("IfcElectricDistributionBoard") if e.Name.endswith(" panel")]) == o["units"]
    heads = list(model.by_type("IfcFireSuppressionTerminal"))
    assert any(n.startswith(f"{len(heads):,} sprinklers") for n in inside["notes"]), (len(heads), inside["notes"])
    # drawn the right way round: a pipe is as long as it says, and stays inside the building and under its roof
    w, d = o["plate"]
    for e in runs[::7]:
        shape = ifcopenshell.geom.create_shape(world, e)      # held, because its points go when it does
        v = list(shape.geometry.verts)
        assert max(map(abs, v[0::3])) < w / 2 + 0.2 and max(map(abs, v[1::3])) < d / 2 + 0.2 and -1.5 < min(v[2::3]) and max(v[2::3]) < o["floors"] * o["floor_height_m"] + 1.5, e.Name
    facts = building_facts(model)["counts"]
    assert facts["IfcPipeSegment"] < len(model.by_type("IfcPipeSegment")) and facts["IfcFireSuppressionTerminal"] > len(heads), "sprinkler pipe is the sprinkler trade's"
    from aec_data import drawings
    plain, shown = (len(drawings._view_for_spec(drawings.bake(model), {"kind": "plan", "fixtures": f})[0]) for f in (False, True))
    laid = o["layouts"][0]["units"]
    assert shown - plain == sum(len(u["fixtures"]) for u in laid) > 0, (plain, shown)      # this floor's, and only this floor's
    # the model puts every fixture where the page drew it, and no column stands in one
    def boxes(cls):
        out = []
        for e in model.by_type(cls):
            at, prof = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement), e.Representation.Representations[0].Items[0].SweptArea
            out.append((at[0][3], at[1][3], prof.XDim / 2, prof.YDim / 2))
        return out
    fixed = boxes("IfcSanitaryTerminal") + boxes("IfcFurniture")
    seen = [f["rect"] for i in o["layout_of"] for u in o["layouts"][i]["units"] for f in u["fixtures"]]
    placed = [(x - hx, y - hy, x + hx, y + hy) for x, y, hx, hy in fixed]
    assert len(placed) == len(seen)
    for rect in seen:
        near = min(placed, key=lambda b: max(abs(p - q) for p, q in zip(rect, b, strict=True)))
        assert max(abs(p - q) for p, q in zip(rect, near, strict=True)) < 0.002, (rect, near)
        placed.remove(near)
    posts = boxes("IfcColumn")
    assert posts and not [(p, f) for p in posts for f in fixed
                          if abs(p[0] - f[0]) < p[2] + f[2] - 1e-3 and abs(p[1] - f[1]) < p[3] + f[3] - 1e-3]
    book = load_workbook(io.BytesIO(z.read("pro-forma.xlsx")))
    total = sum(row[2] for row in book["Costs"].iter_rows(min_row=2, values_only=True))
    assert abs(total - o["cost"]) <= 2, (total, o["cost"])          # the sheet adds up to the page's figure
    assert book["Summary"]["B3"].value == o["units"]

    # a building whose floors differ gets a plan of each, and the same count in the model
    r = c.post("/start/package", json={"request": mixed["request"]})
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert len(PdfReader(io.BytesIO(z.read("drawings.pdf"))).pages) == 8 + len(mixed["layouts"])
    assert building_facts(ifcopenshell.file.from_string(z.read("model.ifc").decode()))["units"] == mixed["units"]

    # --- the same lot in steel: the frame in the model is the one the lift list puts up, piece by piece
    made = c.post("/start/options", json={**LOT, "units": 24, "avg_unit_m2": 85, "steel": True}).json()["options"]
    s = next(x for x in made if x["steel"])
    assert not any(x["steel"] for x in opts) and any(n.startswith("Steel frame:") for n in s["notes"]), s["notes"]
    z = zipfile.ZipFile(io.BytesIO(c.post("/start/package", json={"request": s["request"]}).content))
    assert "steel-lifts.csv" in z.read("README.txt").decode() and "S-102" in " ".join(p.extract_text() for p in PdfReader(io.BytesIO(z.read("drawings.pdf"))).pages)
    said = z.read("steel-erection.txt").decode()
    assert all(n in said for n in (*s["steel"]["notes"], *s["steel"]["needs"], *s["steel"]["unknown"])), said
    rows = [ln.split(",") for ln in z.read("steel-lifts.csv").decode().splitlines()[1:]]
    model = ifcopenshell.file.from_string(z.read("model.ifc").decode())
    iron = {e.Tag: e for e in [*model.by_type("IfcBeam"), *model.by_type("IfcColumn")] if e.Tag}
    assert len(rows) == len(s["steel"]["lifts"]) == len(iron) and {r[5] for r in rows} == set(iron)
    assert [ln[11] for ln in s["steel"]["lifts"]] == [int(r[1]) for r in rows], "the page and the list give a lift different days"
    assert [int(r[0]) for r in rows] == list(range(1, len(rows) + 1))
    for r in rows[::9]:                                      # the right section, the right size and the right way up
        e = iron[r[5]]
        shape = ifcopenshell.geom.create_shape(world, e)
        v = list(shape.geometry.verts)
        box = sorted(max(v[k::3]) - min(v[k::3]) for k in range(3))
        assert abs(box[2] / 0.3048 - float(r[8])) < 0.1 and e.Name.startswith(r[7]), (r, box)
        facts = ifcopenshell.util.element.get_pset(e, "Pset_Massing_Erection")
        assert facts["LiftNumber"] == int(r[0]) and facts["WorkingDay"] == int(r[1]) and facts["Section"] == r[7], (r, facts)
        if e.is_a("IfcBeam"):
            assert max(v[2::3]) - min(v[2::3]) > 0.29, (r, "a beam lying on its side")
    assert building_facts(model)["steel_frame"] and "lists every hole in steel-holes.csv" in z.read("building-systems.txt").decode()
    cut = [ln.split(",") for ln in z.read("steel-holes.csv").decode().splitlines()[1:]]
    assert cut and {r[0] for r in cut} <= set(iron) and "steel-holes.csv" in z.read("README.txt").decode()
    assert c.post("/start/package", json={"request": {**walk["request"], "steel": True}}).status_code == 200, "a walk-up has no frame to make of steel"

    # --- only what the page can offer, so the route is not a way to order an enormous model
    for bad in ({"height_limit": None}, {"height_limit": 500}, {"lot_width": 900}, {"far": 40}, {"avg_unit_m2": 1},
                {"bay_m": 0.5}, {"floor_to_floor": 0.5}, {"shape": "dome"},
                {"lot_width": 7.0}, {"use_type": "commercial"}):
        got = c.post("/start/package", json={"request": {**o["request"], **bad}})
        assert got.status_code == 422, (bad, got.status_code)
    del os.environ["AEC_THROTTLE_START_PACKAGE_RPM"]
    # the same question again is answered from memory, a different one is not, and a caller cannot ask without end
    from aec_api.routers import start as door
    was = c.post("/start/options", json=LOT).json()
    kept, door.quickstart.options = door.quickstart.options, lambda *a: [{"fresh": True}]
    try:
        assert c.post("/start/options", json=LOT).json() == was
        assert c.post("/start/options", json={**LOT, "land_cost": 12_345}).json()["options"] == [{"fresh": True}]
        os.environ.pop("AEC_THROTTLE_START_OPTIONS_RPM", None)
        for _ in range(40):
            c.post("/start/options", json={**LOT, "land_cost": 7})
        assert c.post("/start/options", json={**LOT, "land_cost": 7}).status_code == 429 and len(door._ANSWERS) <= door._KEEP
    finally:
        door.quickstart.options = kept
    codes = [c.post("/start/package", json={"request": {**o["request"], "far": 40}}).status_code for _ in range(14)]
    assert 429 in codes, codes          # a package is seconds of CPU, so one caller cannot ask without end

# --- a name that looks like a formula stays text, whoever calls the workbook writer
# a candidate too thin to stand between its own outside walls is passed over, not an error
from aec_api.quickstart import options  # noqa: E402

assert options({"lot_width": 10, "lot_depth": 30, "far": 1, "coverage_max": 0.6, "front_setback": 0, "rear_setback": 0, "side_setback": 4.45,
                "height_limit": 12, "floor_to_floor": 3.1}, {}, 5.0) == []

from aec_api.quickstart import _workbook  # noqa: E402
from aec_api.routers.generate import MassingIn, _proforma_seed, compute_massing_only  # noqa: E402

body = MassingIn(**o["request"])
sized = compute_massing_only(body)
top = load_workbook(io.BytesIO(_workbook('=HYPERLINK("x")', body, sized, _proforma_seed(body, sized))))["Summary"]["A1"]
assert top.data_type == "s" and not str(top.value).startswith("="), top.value

# --- nothing was kept
from aec_api import models  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402

with SessionLocal() as s:
    assert s.query(models.Project).count() == 0
assert not any(files for _, _, files in os.walk("./test_ifc_start"))
print("PASS start: briefs read, options fit their lot, package matches its option, nothing stored")

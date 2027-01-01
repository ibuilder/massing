"""NYC address -> lot + zoning -> massing inputs. The city feed is mocked with real PLUTO rows
(26v3) so the suite is offline. Run: PYTHONPATH=src ./.venv/Scripts/python.exe test_nyc_lots.py"""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_nyc_lots.db"
os.environ["STORAGE_DIR"] = "./test_storage_nyc_lots"
os.environ.pop("AEC_RBAC", None)
if os.path.exists("./test_nyc_lots.db"):
    os.remove("./test_nyc_lots.db")

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import nyc_lots, opendata  # noqa: E402
from aec_api.main import app  # noqa: E402

BROADWAY = {"bbl": "1000477501.00000000", "address": "120 BROADWAY", "borough": "MN", "zipcode": "10005",
            "zonedist1": "C5-5", "spdist1": "LM", "lotarea": "49614", "lotfront": "167.9200000",
            "lotdepth": "310.0800000", "irrlotcode": True, "residfar": "10.00000000000",
            "commfar": "15.00000000000", "facilfar": "15.00000000000", "builtfar": "30.07",
            "landmark": "INDIVIDUAL LANDMARK", "splitzone": False, "version": "26v3"}
EAST19 = {"bbl": "3051500041.00000000", "address": "251 EAST 19 STREET", "borough": "BK", "zipcode": "11226",
          "zonedist1": "R3X", "zonedist2": "R7A", "lotarea": "6058", "lotfront": "50.0", "lotdepth": "121.17",
          "irrlotcode": False, "residfar": "0.75", "commfar": "0", "facilfar": "1", "splitzone": True}

calls: list[str] = []
answer: list[list[dict]] = []


def fake_fetch(domain, dataset, where, q, order, limit):
    assert (domain, dataset) == (nyc_lots.DOMAIN, nyc_lots.DATASET)
    calls.append(where)
    return answer.pop(0)


_real_fetch = opendata._fetch                  # LOT-LIVE's probe puts this back
opendata._fetch = fake_fetch

for text, want in {
    "120 Broadway, New York, NY 10005": ("120 BROADWAY", None, "10005"),
    "120 broadway manhattan": ("120 BROADWAY", "MN", None),
    "251 E. 19th St., Brooklyn, NY 11226": ("251 EAST 19 STREET", "BK", "11226"),
    "120 Broadway New York": ("120 BROADWAY", None, None),
    "120 Grand Concourse The Bronx": ("120 GRAND CONCOURSE", "BX", None),
    "350 Fifth Ave": ("350 5 AVENUE", None, None),
    "30-10 41st Ave, Queens": ("30-10 41 AVENUE", "QN", None),
    "10 W 42nd St 10036": ("10 WEST 42 STREET", None, "10036"),
}.items():
    assert nyc_lots.parse_address(text) == want, (text, nyc_lots.parse_address(text))

with TestClient(app) as c:
    answer[:] = [[BROADWAY]]
    lot = c.get("/opendata/nyc-lot", params={"address": "120 Broadway, Manhattan"}).json()["lot"]
    assert calls[-1] == "address='120 BROADWAY' and borough='MN'", calls[-1]
    assert lot["bbl"] == "1000477501" and lot["borough"] == "Manhattan" and lot["zoning"] == ["C5-5"], lot
    assert lot["massing_inputs"] == {"lot_width": 51.18, "lot_depth": 94.51, "lot_area": 4609.3, "far": 10.0}, lot
    said = " ".join(lot["notes"])
    assert "Height limit" in said and "LM" in said and "irregular" in said and "LANDMARK" in said, said
    assert "height_limit" not in lot["massing_inputs"], "a commercial district's height must not be invented"

    # the inputs go straight into the massing engine, which must size FAR on the lot's true area
    m = c.post("/generate/massing/preview", json={**lot["massing_inputs"], "height_limit": 60}).json()["metrics"]
    assert m["lot_area_m2"] == 4609.3 and m["far"] == 10.0, m

    # commercial use takes the commercial FAR; a zero in the file means "none", not "FAR 0"
    answer[:] = [[BROADWAY], [EAST19]]
    assert c.get("/opendata/nyc-lot", params={"bbl": "1-00047-7501", "use_type": "commercial"}).json()[
        "lot"]["massing_inputs"]["far"] == 15.0
    assert calls[-1] == "bbl=1000477501", calls[-1]
    split = c.get("/opendata/nyc-lot", params={"bbl": "3051500041", "use_type": "commercial"}).json()["lot"]
    assert "far" not in split["massing_inputs"] and any("split between" in n for n in split["notes"]), split
    assert any("allows no commercial floor area" in n for n in split["notes"]), split["notes"]
    park = {**EAST19, "zonedist1": "PARK", "zonedist2": None, "residfar": "0", "commfar": "0", "facilfar": "0"}
    answer[:] = [[park], [{**EAST19, "commfar": None}]]
    for _ in range(2):      # all zeros is a lot with no ratios to read, and a blank is a gap: neither is "not allowed"
        notes = c.get("/opendata/nyc-lot", params={"bbl": "3051500041", "use_type": "commercial"}).json()["lot"]["notes"]
        assert any("is recorded for this lot" in n for n in notes) and not any("allows no" in n for n in notes), notes

    # a district that settles its own height and yards fills them; one that depends on the street does not
    r7a = {**EAST19, "zonedist1": "R7A", "zonedist2": None, "splitzone": False, "residfar": "4"}
    answer[:] = [[r7a], [{**r7a, "lotfront": "25"}], [{**r7a, "zonedist1": "R8"}]]
    got = [c.get("/opendata/nyc-lot", params={"bbl": "3051500041"}).json()["lot"] for _ in range(3)]
    i = got[0]["massing_inputs"]
    assert (i["height_limit"], i["rear_setback"], i["coverage_max"], i["far"]) == (25.91, 9.14, 0.8, 4.0), i
    assert got[1]["massing_inputs"]["rear_setback"] == 9.14, "a lot under 40 ft wide needs the 30 ft yard"
    assert "height_limit" not in got[2]["massing_inputs"] and any("wide street" in n for n in got[2]["notes"]), got[2]

    # two lots share a street line: list them, choose neither
    answer[:] = [[BROADWAY, {**BROADWAY, "bbl": "3000000001", "borough": "BK"}]]
    r = c.get("/opendata/nyc-lot", params={"address": "120 Broadway"}).json()
    assert r["lot"] is None and len(r["candidates"]) == 2, r
    # no exact match: even a single near miss is offered, not selected
    answer[:] = [[], [EAST19]]
    r = c.get("/opendata/nyc-lot", params={"address": "251 E 19 St"}).json()
    assert r["lot"] is None and len(r["candidates"]) == 1, r

    # input cannot reach the query as syntax
    assert r["near"] is True, r

    # the number is inside a lot filed under another one: 350 5 Avenue is on the lot the city calls 338
    row = lambda no, bbl, area="9000": {**BROADWAY, "address": f"{no} 5 AVENUE", "bbl": bbl, "lotarea": area}   # noqa: E731
    answer[:] = [[], [], [row(330, "1008340048"), row(338, "1008350041"), row(349, "1008630081"), row(352, "1", "0"),
                          row(358, "1008360035")]]
    r = c.get("/opendata/nyc-lot", params={"address": "350 5th Ave, Manhattan"}).json()
    assert calls[-1] == "address like '3__ 5 AVENUE' and borough='MN'", calls[-1]
    assert r["lot"] is None and r["near"] and [x["address"][:3] for x in r["candidates"]] == ["338", "358", "330"], r
    answer[:] = [[], [], []]
    r = c.get("/opendata/nyc-lot", params={"address": "83-28 268th St, Queens"}).json()
    assert calls[-1] == "address like '83-__ 268 STREET' and borough='QN'" and not r["near"], (calls[-1], r)
    # a second row with no land (319 5 Avenue has one) does not make the address ambiguous
    answer[:] = [[row(319, "1008629001", "0"), row(319, "1008620001")]]
    assert c.get("/opendata/nyc-lot", params={"address": "319 5 Avenue"}).json()["lot"]["bbl"] == "1008620001"

    answer[:] = [[], [], []]
    c.get("/opendata/nyc-lot", params={"address": "1 O'Brien%_ St' or 1=1 --"})
    assert all("%_" not in w and "1=1" not in w for w in calls[-3:-1]) and "O''BRIEN" in calls[-1], calls[-3:]

    answer[:] = [[], [], []]
    c.get("/opendata/nyc-lot", params={"address": "123 " + "A" * 35 + "'S STREET"})
    assert all(w.count("'") % 2 == 0 for w in calls[-3:]), ("unterminated literal", calls[-1])
    # a lot split between two residence districts takes neither one's height or yards
    answer[:] = [[{**EAST19, "zonedist1": "R8A", "zonedist2": "R6B"}]]
    two = c.get("/opendata/nyc-lot", params={"bbl": "3051500041"}).json()["lot"]
    assert not {"height_limit", "rear_setback", "coverage_max"} & set(two["massing_inputs"]), two

    for bad in ({}, {"address": "Broadway"}, {"bbl": "123"}, {"bbl": "9000477501"}):
        assert c.get("/opendata/nyc-lot", params=bad).status_code == 422, bad

    def down(*a):
        raise opendata.OpendataError("secret upstream detail")
    opendata._fetch = down
    r = c.get("/opendata/nyc-lot", params={"address": "120 Broadway"})
    assert r.status_code == 502 and "secret" not in r.text, r.text

# ---------------------------------------------------------------------------------------------
# LOT-LIVE — the live probe. OPT-IN, and it must stay that way.
#
# Everything above mocks the feed, which is right: the suite must not depend on a city server
# being up, and `run_tests.py` passes no environment, so none of this runs there. But an offline
# suite cannot notice the one thing that actually breaks this module — PLUTO renaming a column.
# Until 2026-12-30 nothing here had ever met the real service, and the fixtures above were
# *believed* to be real 26v3 rows rather than known to be.
#
# They were right. Measured that day against data.cityofnewyork.us/64uk-42ks (PLUTO 26v3), every
# column this module reads existed and `120 BROADWAY` came back bbl 1000477501, C5-5, special
# district LM, 49,614 sf, 167.92 x 310.08 ft, FAR 10/15/15, built 30.07, INDIVIDUAL LANDMARK —
# the BROADWAY fixture above, field for field. **Zero differences**, so there was nothing to fix
# in `nyc_lots.py`; what was missing was any way to ask the question again.
#
# So: `NYC_LOT_LIVE=1 python test_nyc_lots.py` asks it. The column set is DERIVED from
# `nyc_lots.py` by AST rather than listed here, because a hand list is a list somebody stopped
# widening — a field added to `_normalize` tomorrow is probed without anyone remembering to add
# it. What the probe cannot do is run itself; that is the honest limit of an offline suite, and
# naming it is better than a green tick that means "nobody has looked since December".
# ---------------------------------------------------------------------------------------------
def _columns_read() -> set[str]:
    """Every PLUTO column `nyc_lots` reads, from its source. `row.get("x")`, `_num(row, "x")`,
    and the `row[k] for k in (...)` tuples."""
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(nyc_lots.__file__).read_text(encoding="utf-8"))
    cols: set[str] = set()
    for n in ast.walk(tree):
        # row.get("x") / row.get("x") or ...
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "row"
                and n.args and isinstance(n.args[0], ast.Constant)
                and isinstance(n.args[0].value, str)):
            cols.add(n.args[0].value)
        # _num(row, "x")
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_num"
                and len(n.args) == 2 and isinstance(n.args[1], ast.Constant)
                and isinstance(n.args[1].value, str)):
            cols.add(n.args[1].value)
        # [row[k] for k in ("zonedist1", ...) if row.get(k)]
        if isinstance(n, ast.comprehension) and isinstance(n.iter, (ast.Tuple, ast.List)):
            for e in n.iter.elts:
                if isinstance(e, ast.Constant) and isinstance(e.value, str):
                    cols.add(e.value)
    return cols


if os.environ.get("NYC_LOT_LIVE") == "1":                 # never in the suite; see the note above
    import json
    import urllib.request
    opendata._fetch = _real_fetch                          # put the real client back

    want = _columns_read()
    assert len(want) >= 18, f"the AST walk found only {len(want)} columns — it stopped reaching them"
    assert {"lotarea", "residfar", "zonedist1", "bbl"} <= want, sorted(want)

    url = (f"https://{nyc_lots.DOMAIN}/resource/{nyc_lots.DATASET}.json"
           f"?$limit=1&$where=bbl=1000477501")
    with urllib.request.urlopen(url, timeout=30) as fh:    # noqa: S310 — fixed https host above
        live_row = json.load(fh)[0]
    # Socrata omits a column that is null on the sampled row, so absence is only evidence when the
    # value would have been present: ask for each column explicitly and let the server reject it.
    missing = []
    for col in sorted(want):
        probe = (f"https://{nyc_lots.DOMAIN}/resource/{nyc_lots.DATASET}.json"
                 f"?$limit=1&$select={col}")
        try:
            with urllib.request.urlopen(probe, timeout=30) as fh:
                json.load(fh)
        except Exception as e:                             # noqa: BLE001 — the message is the finding
            missing.append(f"{col} ({e})")
    assert not missing, ("PLUTO no longer serves column(s) this module reads — fix nyc_lots.py: "
                         + "; ".join(missing))

    ordinary = nyc_lots.lookup(address="120 Broadway, Manhattan")
    assert ordinary["lot"] and ordinary["lot"]["bbl"] == "1000477501", ordinary
    ambiguous = nyc_lots.lookup(address="100 Broadway")    # Brooklyn and Manhattan both have one
    assert ambiguous["lot"] is None and len(ambiguous["candidates"]) >= 2, ambiguous
    by_bbl = nyc_lots.lookup(bbl="4087790057")
    assert by_bbl["lot"] and by_bbl["lot"]["borough"] == "Queens", by_bbl
    print(f"NYC LOTS LIVE OK - {len(want)} columns served, PLUTO "
          f"{live_row.get('version')}; ordinary/ambiguous/bbl all behaved")

print("NYC LOTS OK - address parsing, unit conversion, FAR by use, ambiguity, near misses, input safety, feed down")

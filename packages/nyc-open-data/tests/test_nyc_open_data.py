"""Run with `python tests/test_nyc_open_data.py`. No network and no test framework.

The rows in fixtures/rows.json were read from the live portal on 2026-12-30. The query text pinned below was
sent to the portal that day and answered."""
import contextlib
import email.message
import http.client
import io
import json
import sys
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import nyc_open_data as nyc  # noqa: E402
from nyc_open_data import cli, connectors  # noqa: E402
from nyc_open_data.client import _SameHost  # noqa: E402

ROWS = json.loads((HERE / "fixtures" / "rows.json").read_text(encoding="utf-8"))


class Portal:
    """Stands in for the city: canned rows by dataset, and a record of what was asked."""

    def __init__(self, rows=None, fail=()):
        self.rows, self.fail, self.asked, self.headers = ROWS if rows is None else rows, fail, [], []

    def __call__(self, url, headers, timeout):
        parts = urllib.parse.urlsplit(url)
        assert (parts.scheme, parts.hostname) == ("https", "data.cityofnewyork.us")
        ds = parts.path.split("/")[-1].removesuffix(".json")
        q = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        self.asked.append((ds, q))
        self.headers.append(headers)
        if ds in self.fail:
            raise urllib.error.HTTPError(url, 400, "Bad Request", email.message.Message(), io.BytesIO(b'{"message":"no"}'))
        rows = self.rows.get(ds, [])
        rows = rows(q) if callable(rows) else rows
        return json.dumps(rows).encode()

    def client(self, **kw):
        return nyc.Client(transport=self, **kw)


def raises(kind, fn, *a, **k):
    try:
        fn(*a, **k)
    except kind as e:
        return str(e)
    raise AssertionError(f"{kind.__name__} was not raised")


def test_bbl():
    for v in ("2033340042", 2033340042, "2033340042.00000000", "2-03334-0042", "2-3334-42"):
        assert nyc.normalize_bbl(v) == "2033340042", v
    for v in ("", "6033340042", "203334004", "2033340042 OR 1=1", "2-3334", "2-33 42"):
        raises(ValueError, nyc.normalize_bbl, v)


def test_addresses_match_the_city_spelling():
    assert nyc.parse_address("3055 Perry Ave., Bronx, NY 10467") == ("3055 PERRY AVENUE", "BX", "10467")
    assert nyc.parse_address("11 W 42nd St, Manhattan")[0] == "11 WEST 42 STREET"
    assert nyc.parse_address("350 Fifth Avenue, New York")[:2] == ("350 5 AVENUE", None)
    for a, b in (("W  34 ST", "WEST 34 STREET"), ("5 AVE", "5 AVENUE"), ("PERRY AVE", "Perry Avenue")):
        assert nyc.street_name(a) == nyc.street_name(b), a


def test_lot():
    p = Portal()
    r = nyc.lot("2-3334-42", p.client())
    assert p.asked[0][1]["$where"] == "bbl=2033340042"
    assert (r["bbl"], r["lot_area_sf"], r["lot_front_ft"], r["far_residential"], r["far_affordable"]) == (
        "2033340042", 7500, 75, 2.0, 2.4)
    assert r["corner"] is False and r["parking_zone"] == "Outer Transit Zone"
    assert r["year_built"] is None, "the city writes 0 for not recorded"
    assert r["far_commercial"] == 0, "R6B allows no commercial floor area, and that is an answer"
    assert "ownername" not in r
    assert nyc.lot("2033340042", Portal({}).client()) is None


def test_zero_is_kept_only_where_the_city_means_it():
    def got(**row):
        return nyc.lot("2033340042", Portal({"64uk-42ks": [{"bbl": "2033340042", **row}]}).client())
    m1 = got(zonedist1="M1-1", residfar="0", affresfar="0", commfar="1", facilfar="2.4")
    assert (m1["far_residential"], m1["far_affordable"], m1["far_commercial"]) == (0, 0, 1), "no housing in M1-1"
    park = got(zonedist1="PARK", residfar="0", affresfar="0", commfar="0", facilfar="0")
    assert park["far_residential"] is None and park["far_commercial"] is None, "a park has no ratio to read"
    assert got(residfar="2")["far_commercial"] is None, "a blank stays unknown"
    assert got(numbldgs="0", bldgarea="0", builtfar="0")["far_built"] == 0, "nothing is built on an empty lot"
    assert got(numbldgs="1", bldgarea="0", builtfar="0")["far_built"] is None, "a building of unknown size"
    assert got(numbldgs="1", bldgarea="900", builtfar="0.45")["far_built"] == 0.45


def test_searches_do_not_stop_at_a_limit():
    def many(n, **row):
        def rows(q):
            assert q["$order"] == ":id", "pages need a unique order"
            o = int(q.get("$offset", 0))
            return [{"physicalid": i, "bin": i, **row} for i in range(o, min(o + int(q["$limit"]), n))]
        return rows
    at = (40.8727749, -73.8797160)
    assert len(nyc.streets_near(*at, client=Portal({"inkn-q76z": many(1201)}).client())) == 1201
    assert len(nyc.buildings_near(*at, client=Portal({"5zhs-2jue": many(1001)}).client())) == 1001
    assert len(nyc.buildings_on("2033340042", Portal({"5zhs-2jue": many(1001)}).client())) == 1001


def test_find_lots_never_passes_a_neighbour_off_as_the_answer():
    p = Portal()
    assert [x["bbl"] for x in nyc.find_lots("3055 Perry Ave, Bronx", p.client())["exact"]] == ["2033340042"]
    assert p.asked[0][1]["$where"] == "address='3055 PERRY AVENUE' AND borough='BX'"

    def fifth(q):
        if " like " not in q["$where"]:
            return []
        assert q["$where"] == "address like '3__ 5 AVENUE' AND borough='MN'"
        return [{"bbl": f"100835{n:04d}", "address": f"{n} 5 AVENUE", "lotarea": "5000"} for n in (302, 338, 351, 362)]
    r = nyc.find_lots("350 5th Ave, Manhattan", Portal({"64uk-42ks": fifth}).client())
    assert r["exact"] == [] and [x["address"][:3] for x in r["nearby"]] == ["338", "362", "302"], "same side, closest first"
    p = Portal({})
    nyc.find_lots("1 O'Brien Pl, Bronx", p.client())
    assert "address='1 O''BRIEN PLACE'" in p.asked[0][1]["$where"], "a quote in a name can't end the text early"
    raises(ValueError, nyc.find_lots, "Broadway", Portal().client())


def test_streets_and_frontage():
    p = Portal()
    f = nyc.frontage(nyc.lot("2033340042", p.client()), p.client())
    assert (f["street"], f["roadway_width_ft"]) == ("PERRY AVENUE", 30), f
    where = p.asked[-1][1]["$where"]
    assert where.startswith("intersects(the_geom, 'POLYGON ((-73.88") and where.endswith("))') AND rw_type=1")
    assert nyc.frontage({"address": None, "lat": 40.7, "lon": -74.0}, p.client())["roadway_width_ft"] is None
    raises(ValueError, nyc.streets_near, -73.88, 40.87, client=p.client())
    raises(ValueError, nyc.streets_near, 40.87, -73.88, 5000, p.client())


def test_buildings():
    b = nyc.buildings_near(40.8727749, -73.8797160, client=Portal().client())[0]
    assert (b["bin"], b["roof_height_ft"], b["year_built"]) == ("2017978", 37.31, 1915)
    p = Portal()
    nyc.buildings_on(2033340046, p.client())
    assert p.asked[0][1]["$where"] == "mappluto_bbl='2033340046' OR base_bbl='2033340046'"


def test_filings():
    p = Portal()
    r = nyc.filings(near=(40.8727749, -73.8797160), new_buildings_only=True, since=date(2024, 1, 1), client=p.client())[0]
    where = p.asked[0][1]["$where"]
    assert "latitude::number between 40.8" in where and "longitude::number between -73.8" in where, where
    assert where.endswith("job_type='New Building' AND job_filing_number like '%-I1' AND filing_date >= '2024-01-01'")
    assert (r["homes"], r["floors"], r["floor_area_sf"], r["permitted"]) == (26, 4, 21709.5, "2026-08-31")
    assert r["filed_cost"] is None, "a $0 filing is not a free building"
    assert not any("owner" in k or "applicant" in k for k in r)
    assert not any(x in p.asked[0][1]["$select"] for x in ("owner", "applicant", "phone"))
    raises(ValueError, nyc.filings, client=p.client())
    raises(ValueError, nyc.filings, "2033340042", (40.87, -73.88), client=p.client())


def test_sales():
    p = Portal()
    r = nyc.sales("10467", vacant_land_only=True, client=p.client())[0]
    assert p.asked[0][1]["$where"] == ("zip_code='10467' AND sale_price >= 10000 AND "
                                       "building_class_category like '%VACANT LAND%'")
    assert (r["bbl"], r["land_sf"], r["price_per_land_sf"], r["building_sf"]) == ("2046490026", 3325, 299.25, None)
    nyc.sales("10467", min_price=10000.5, client=p.client())
    assert p.asked[1][1]["$where"].endswith("sale_price >= 10001"), "rounding down would admit a cheaper sale"
    raises(ValueError, nyc.sales, "10467' OR 1=1", client=p.client())


def test_site_names_a_failed_feed():
    r = nyc.site("2033340042", Portal(fail=("ncre-qhxs",)).client())
    assert r["landmarks"] is None and "400" in r["errors"]["landmarks"], "an outage must not look like no landmarks"
    assert r["zoning"]["zoning_districts"] == ["R6B"] and list(r["errors"]) == ["landmarks"]
    assert nyc.site("2033340042", Portal().client())["errors"] == {}
    raises(LookupError, nyc.site, "2033340042", Portal({}).client())
    p, cut = Portal(), []

    def cuts_off(url, headers, timeout):
        if "ncre-qhxs" in url:
            cut.append(url)
            raise http.client.IncompleteRead(b"[{")
        return p(url, headers, timeout)
    r = nyc.site("2033340042", nyc.Client(transport=cuts_off, retries=1))
    assert list(r["errors"]) == ["landmarks"] and r["zoning"] and len(cut) == 2, "tried again, then only that feed is lost"


def test_client():
    p = Portal()
    c = p.client(app_token="t0k")
    c.query("64uk-42ks")[0]["bbl"] = "changed"
    assert c.query("64uk-42ks")[0]["bbl"] != "changed" and len(p.asked) == 1, "cached, and safe to edit"
    assert p.headers[0]["X-App-Token"] == "t0k"
    n = Portal({"5zhs-2jue": [{"the_geom": {"coordinates": [1, 2]}}]}).client()
    n.query("5zhs-2jue")[0]["the_geom"]["coordinates"][0] = 9
    assert n.query("5zhs-2jue")[0]["the_geom"]["coordinates"] == [1, 2], "an outline is nested, and still safe to edit"
    raises(ValueError, c.query, "../secrets")
    raises(ValueError, c.query, "64uk-42ks", limit=5000)

    def book(q):
        o = int(q.get("$offset", 0))
        return [{"n": i} for i in range(o, min(o + 2, 5))]
    assert [r["n"] for r in Portal({"64uk-42ks": book}).client().pages("64uk-42ks", order="bbl", page=2)] == [0, 1, 2, 3, 4]

    calls = []

    def flaky(url, headers, timeout):
        calls.append(url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 503, "busy", email.message.Message(), io.BytesIO(b""))
        return b"[]"
    assert nyc.Client(transport=flaky, retries=1).query("64uk-42ks") == [] and len(calls) == 2
    raises(nyc.OpenDataError, nyc.Client(transport=lambda *a: b"<html>", retries=0).query, "64uk-42ks")
    raises(nyc.OpenDataError, nyc.Client(transport=lambda *a: b'{"a":1}', retries=0).query, "64uk-42ks")
    raises(nyc.OpenDataError, nyc.Client(transport=lambda *a: b"[null]", retries=0).query, "64uk-42ks")
    raises(nyc.OpenDataError, _SameHost().redirect_request, None, None, 302, "", {}, "https://example.com/x")


def test_command_line():
    old = connectors.Client
    try:
        connectors.Client = lambda: Portal().client()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli.main(["site", "3055 Perry Ave, Bronx"]) == 0
        assert json.loads(out.getvalue())["frontage"]["roadway_width_ft"] == 30
        for bbl in ("2033340042", "2-3334-42", "2033340042.00000000"):
            with contextlib.redirect_stdout(io.StringIO()):
                assert cli.main(["lot", bbl]) == 0, bbl
        connectors.Client = lambda: Portal({}).client()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert cli.main(["lot", "3055 Perry Ave, Bronx"]) == 2
            assert cli.main(["lot", "2033340042"]) == 1
    finally:
        connectors.Client = old


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"NYC OPEN DATA OK - {len(tests)} tests")

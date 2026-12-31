"""One function per city dataset. Each returns plain dictionaries with units in the key names.

Two rules hold throughout. A value the city did not record is `None`: the lot file writes 0 for "unknown", and a
0 ft lot is not a fact. A 0 that comes back is a real one, such as no homes or a use the zoning does not allow. And a feed that fails raises; it never looks like "nothing found".
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

from .address import BOROUGHS, normalize_bbl, parse_address, street_name
from .client import Client, OpenDataError, quote

DATASETS = {
    "lots": "64uk-42ks",        # PLUTO, Dept. of City Planning, quarterly
    "zoning": "fdkv-4t4z",      # Zoning Tax Lot Database, City Planning, monthly
    "streets": "inkn-q76z",     # Street centerline, Technology and Innovation, weekly
    "buildings": "5zhs-2jue",   # Building footprints, Technology and Innovation, weekly
    "filings": "w9ak-ipjd",     # DOB NOW job filings, Dept. of Buildings, daily
    "sales": "usep-8jbt",       # Rolling sales, Dept. of Finance, monthly, last 12 months
    "landmarks": "ncre-qhxs",   # Landmarks Preservation Commission, as needed
}
_BORO = {"MN": "Manhattan", "BX": "Bronx", "BK": "Brooklyn", "QN": "Queens", "SI": "Staten Island"}


def _num(v: Any) -> float | None:
    try:
        n = float(str(v).replace(",", "").replace("$", ""))
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def _pos(v: Any) -> float | None:
    n = _num(v)
    return n if n and n > 0 else None


def _int(v: Any) -> int | None:
    n = _num(v)
    return None if n is None else int(n)


def _fars(r: dict) -> dict[str, float | None]:
    """Allowed floor area ratios. In a mapped district 0 means the use is not allowed (housing in M1-1). When all
    are 0 there is no such rule to read: a park, no district, or Battery Park City. Those come back as None."""
    out = {"far_residential": _num(r.get("residfar")), "far_affordable": _num(r.get("affresfar")),
           "far_commercial": _num(r.get("commfar")), "far_community_facility": _num(r.get("facilfar"))}
    return out if any(out.values()) else dict.fromkeys(out)


def _built(r: dict) -> float | None:
    """0 only on a lot with no buildings. With a building on it, 0 means its floor area was not recorded."""
    empty = _num(r.get("numbldgs")) == 0 and not _pos(r.get("bldgarea"))
    return _pos(r.get("builtfar")) or (0.0 if empty else None)


def _day(v: Any) -> str | None:
    return str(v)[:10] if v else None


def _yes(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "y", "yes")


def _some(row: dict, *keys: str) -> list[str]:
    return [str(row[k]) for k in keys if row.get(k)]


def _point(lat: float, lon: float, radius_m: float, most: float) -> None:
    if not (40.4 <= lat <= 41.0 and -74.3 <= lon <= -73.6):
        raise ValueError("that point is outside New York City (latitude first, then longitude)")
    if not 0 < radius_m <= most:
        raise ValueError(f"radius_m must be above 0 and at most {most:g}")


def _box(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    dy, dx = radius_m / 111_320, radius_m / (111_320 * math.cos(math.radians(lat)))
    return lat - dy, lat + dy, lon - dx, lon + dx


# ---- lots -------------------------------------------------------------------------------------------

def _lot(r: dict) -> dict[str, Any]:
    return {
        "bbl": normalize_bbl(r["bbl"]), "address": r.get("address"), "borough": _BORO.get(str(r.get("borough"))),
        "zip": r.get("zipcode"), "lat": _num(r.get("latitude")), "lon": _num(r.get("longitude")),
        "lot_area_sf": _pos(r.get("lotarea")), "lot_front_ft": _pos(r.get("lotfront")),
        "lot_depth_ft": _pos(r.get("lotdepth")), "irregular": _yes(r.get("irrlotcode")),
        "corner": str(r.get("lottype")) == "3" if r.get("lottype") not in (None, "", "0") else None,
        "zoning_districts": _some(r, "zonedist1", "zonedist2", "zonedist3", "zonedist4"),
        "commercial_overlays": _some(r, "overlay1", "overlay2"),
        "special_districts": _some(r, "spdist1", "spdist2", "spdist3"), "split_zone": _yes(r.get("splitzone")),
        **_fars(r), "far_built": _built(r),
        "inclusionary_options": _some(r, "mih_opt1", "mih_opt2", "mih_opt3", "mih_opt4"),
        "parking_zone": r.get("transitzone"), "in_preliminary_floodplain": _yes(r.get("pfirm15_flag")),
        "in_2007_floodplain": _yes(r.get("firm07_flag")), "environmental_designation": r.get("edesignum"),
        "landmark": r.get("landmark"), "historic_district": r.get("histdist"),
        "building_class": r.get("bldgclass"), "building_area_sf": _pos(r.get("bldgarea")),
        "floors": _pos(r.get("numfloors")), "homes": _int(r.get("unitsres")), "year_built": _int(_pos(r.get("yearbuilt"))),
        "source": f"PLUTO {r.get('version') or ''}".strip(),
    }


def lot(bbl: str | int, client: Client | None = None) -> dict[str, Any] | None:
    """The tax lot with this number, or None if the lot file has no such lot."""
    rows = (client or Client()).query(DATASETS["lots"], f"bbl={normalize_bbl(bbl)}", limit=1)
    return _lot(rows[0]) if rows else None


def find_lots(address: str, client: Client | None = None) -> dict[str, Any]:
    """`{"exact": [...], "nearby": [...]}`. The lot file gives each lot ONE address, so a real building can be
    filed under a neighbouring number (the Empire State Building, 350 5 Avenue, is filed as 338). Those come back
    as `nearby`: show them and let a person choose. Never treat a nearby lot as the answer."""
    c = client or Client()
    line, borough, zipcode = parse_address(address)
    if not re.match(r"^\d[\dA-Z\-]* \S", line):
        raise ValueError("enter a house number and street, for example 120 Broadway, Manhattan")
    extra = f" AND borough={quote(borough)}" if borough else f" AND zipcode={quote(zipcode)}" if zipcode else ""
    rows = c.query(DATASETS["lots"], f"address={quote(line)}{extra}", limit=20)
    rows = [r for r in rows if _pos(r.get("lotarea"))] or rows      # air-rights rows have no land
    if rows:
        return {"exact": [_lot(r) for r in rows], "nearby": []}
    m = re.match(r"^((?:\d+-)?)(\d+)[A-Z]? (.+)$", line)
    if not m:
        return {"exact": [], "nearby": []}
    block, digits, street = m.groups()
    wild = digits[:-2] + "__" if len(digits) > 2 else "_" * len(digits)
    found = []
    for r in c.pages(DATASETS["lots"], ":id", where=f"address like {quote(f'{block}{wild} {street}')}{extra}"):
        h = re.match(r"^(?:\d+-)?(\d+) ", str(r.get("address") or ""))
        if h and int(h[1]) % 2 == int(digits) % 2 and _pos(r.get("lotarea")):       # same side of the street
            found.append((abs(int(h[1]) - int(digits)), int(h[1]) > int(digits), r))
    found.sort(key=lambda f: f[:2])
    return {"exact": [], "nearby": [_lot(r) for _, _, r in found[:5]]}


def zoning(bbl: str | int, client: Client | None = None) -> dict[str, Any] | None:
    """Zoning districts from the monthly file, which picks up a rezoning before the quarterly lot file does."""
    rows = (client or Client()).query(DATASETS["zoning"], f"bbl={normalize_bbl(bbl)}", limit=1)
    if not rows:
        return None
    r = rows[0]
    return {"bbl": normalize_bbl(r["bbl"]), "zoning_districts": _some(r, *(f"zoning_district_{i}" for i in range(1, 5))),
            "commercial_overlays": _some(r, "commercial_overlay_1", "commercial_overlay_2"),
            "special_districts": _some(r, *(f"special_district_{i}" for i in range(1, 4))),
            "limited_height_district": r.get("limited_height_district"), "zoning_map": r.get("zoning_map_number")}


# ---- streets and buildings ----------------------------------------------------------------------------

def streets_near(lat: float, lon: float, radius_m: float = 60, client: Client | None = None) -> list[dict[str, Any]]:
    """Street segments that cross a square around a point. `roadway_width_ft` is curb to curb. It is NOT the
    mapped width that decides a zoning "wide street" (75 ft or more), which is on the City Map."""
    _point(lat, lon, radius_m, 1000)
    s, n, w, e = _box(lat, lon, radius_m)
    ring = ", ".join(f"{x:.7f} {y:.7f}" for x, y in ((w, s), (e, s), (e, n), (w, n), (w, s)))
    # `intersects`, not `within_circle`: that one only returns lines lying wholly inside the circle
    rows = (client or Client()).pages(
        DATASETS["streets"], ":id", where=f"intersects(the_geom, 'POLYGON (({ring}))') AND rw_type=1",
        select="physicalid,full_street_name,streetwidth,trafdir,l_low_hn,l_high_hn,r_low_hn,r_high_hn")
    return [{"segment_id": str(r.get("physicalid")), "street": street_name(str(r.get("full_street_name") or "")),
             "roadway_width_ft": _pos(r.get("streetwidth")),
             "one_way": {"TW": False, "FT": True, "TF": True}.get(str(r.get("trafdir"))),
             "house_numbers": [[r.get("l_low_hn"), r.get("l_high_hn")], [r.get("r_low_hn"), r.get("r_high_hn")]]}
            for r in rows]


def frontage(lot: dict[str, Any], client: Client | None = None) -> dict[str, Any]:
    """The street a lot is addressed on, with its narrowest recorded roadway width nearby. A corner lot has
    another frontage, and this does not look for it."""
    name = street_name(re.sub(r"^\S+ ", "", str(lot.get("address") or "")))
    if lot.get("lat") is None or lot.get("lon") is None or not name:
        return {"street": name or None, "roadway_width_ft": None, "segments": []}
    segs = [s for s in streets_near(lot["lat"], lot["lon"], client=client) if s["street"] == name]
    widths = [s["roadway_width_ft"] for s in segs if s["roadway_width_ft"]]
    return {"street": name, "roadway_width_ft": min(widths) if widths else None, "segments": segs}


def _building(r: dict) -> dict[str, Any]:
    return {"bin": str(r["bin"]).split(".")[0] if r.get("bin") else None, "bbl": r.get("mappluto_bbl") or r.get("base_bbl"),
            "roof_height_ft": _pos(r.get("height_roof")), "ground_elevation_ft": _num(r.get("ground_elevation")),
            "year_built": _int(_pos(r.get("construction_year"))), "feature_code": str(r.get("feature_code") or "") or None,
            "status": r.get("last_status_type"), "footprint": r.get("the_geom")}


def buildings_on(bbl: str | int, client: Client | None = None) -> list[dict[str, Any]]:
    """Buildings standing on a lot, with roof height and outline (GeoJSON, longitude first)."""
    b = quote(normalize_bbl(bbl))
    return [_building(r) for r in (client or Client()).pages(
        DATASETS["buildings"], ":id", where=f"mappluto_bbl={b} OR base_bbl={b}")]


def buildings_near(lat: float, lon: float, radius_m: float = 60, client: Client | None = None) -> list[dict[str, Any]]:
    """Buildings that touch a square around a point, for neighbours' heights."""
    _point(lat, lon, radius_m, 500)
    s, n, w, e = _box(lat, lon, radius_m)
    ring = ", ".join(f"{x:.7f} {y:.7f}" for x, y in ((w, s), (e, s), (e, n), (w, n), (w, s)))
    return [_building(r) for r in (client or Client()).pages(
        DATASETS["buildings"], ":id", where=f"intersects(the_geom, 'POLYGON (({ring}))')")]


# ---- permits, sales, landmarks ------------------------------------------------------------------------

_FILING = ("job_filing_number,job_type,filing_status,house_no,street_name,borough,bbl,bin,proposed_no_of_stories,"
           "proposed_height,proposed_dwelling_units,total_construction_floor_area,initial_cost,filing_date,"
           "approved_date,first_permit_date,signoff_date,job_description,latitude,longitude")


def filings(bbl: str | int | None = None, near: tuple[float, float] | None = None, radius_m: float = 400,
            new_buildings_only: bool = False, since: date | None = None, limit: int = 100,
            client: Client | None = None) -> list[dict[str, Any]]:
    """Dept. of Buildings job filings on a lot or near a point, newest first. Names and contact details of owners
    and applicants are left out on purpose; `Client.query` can still read them. `filed_cost` is rarely usable:
    most recent new-building filings record $0, which comes back as None."""
    if (bbl is None) == (near is None):
        raise ValueError("give a bbl or a point, not both")
    if bbl is not None:
        where = [f"bbl={quote(normalize_bbl(bbl))}"]
    else:
        _point(*near, radius_m, 2000)
        s, n, w, e = _box(*near, radius_m)
        # this file stores coordinates as text; without the cast the portal refuses the query
        where = [f"latitude::number between {s:.7f} and {n:.7f}", f"longitude::number between {w:.7f} and {e:.7f}"]
    if new_buildings_only:      # -I1 is the first filing; later ones repeat the same building's figures
        where += ["job_type='New Building'", "job_filing_number like '%-I1'"]
    if since:
        where.append(f"filing_date >= {quote(since.isoformat())}")
    rows = (client or Client()).query(DATASETS["filings"], " AND ".join(where), _FILING,
                                      "filing_date DESC, job_filing_number", limit)
    return [{"filing": r.get("job_filing_number"), "type": r.get("job_type"), "status": r.get("filing_status"),
             "address": " ".join(_some(r, "house_no", "street_name", "borough")), "bbl": r.get("bbl"), "bin": r.get("bin"),
             "floors": _pos(r.get("proposed_no_of_stories")), "height_ft": _pos(r.get("proposed_height")),
             "homes": _int(r.get("proposed_dwelling_units")), "floor_area_sf": _pos(r.get("total_construction_floor_area")),
             "filed_cost": _pos(r.get("initial_cost")), "filed": _day(r.get("filing_date")),
             "approved": _day(r.get("approved_date")), "permitted": _day(r.get("first_permit_date")),
             "signed_off": _day(r.get("signoff_date")), "description": r.get("job_description"),
             "lat": _num(r.get("latitude")), "lon": _num(r.get("longitude"))} for r in rows]


def sales(zipcode: str, vacant_land_only: bool = False, min_price: float = 10_000, limit: int = 100,
          client: Client | None = None) -> list[dict[str, Any]]:
    """Sales in a zip code over the last 12 months, newest first. `min_price` drops the $0 and token transfers
    between related owners, which are not market prices."""
    if not re.fullmatch(r"1[01]\d{3}", str(zipcode)):
        raise ValueError("enter a five-digit New York City zip code")
    where = f"zip_code={quote(zipcode)} AND sale_price >= {math.ceil(min_price)}"
    if vacant_land_only:
        where += " AND building_class_category like '%VACANT LAND%'"
    out = []
    for r in (client or Client()).query(DATASETS["sales"], where, order="sale_date DESC, block, lot", limit=limit):
        price, land = _pos(r.get("sale_price")), _pos(r.get("land_square_feet"))
        b = str(r.get("borough"))
        out.append({"bbl": normalize_bbl(f"{b}-{r['block']}-{r['lot']}"), "address": r.get("address"),
                    "borough": BOROUGHS.get(b), "neighborhood": r.get("neighborhood"), "category": r.get("building_class_category"),
                    "sold": _day(r.get("sale_date")), "price": price, "land_sf": land,
                    "building_sf": _pos(r.get("gross_square_feet")),
                    "price_per_land_sf": round(price / land, 2) if price and land else None})
    return out


def landmarks(bbl: str | int, client: Client | None = None) -> list[dict[str, Any]]:
    """Landmark and historic-district records on a lot, including sites only calendared for a hearing."""
    rows = (client or Client()).pages(DATASETS["landmarks"], ":id", where=f"bbl={quote(normalize_bbl(bbl))}")
    return [{"name": r.get("lm_name"), "type": r.get("lm_type"), "status": r.get("status"),
             "designated": _day(r.get("desdate")), "report": r.get("lp_number")} for r in rows]


def site(bbl: str | int, client: Client | None = None) -> dict[str, Any]:
    """Everything above for one lot. A feed that fails is named in `errors` and its section is None, so an
    outage can't be mistaken for "no landmarks here"."""
    c = client or Client()
    this = lot(bbl, c)
    if this is None:
        raise LookupError(f"the lot file has no lot {normalize_bbl(bbl)}")
    out: dict[str, Any] = {"lot": this, "errors": {}}
    for name, call in (("zoning", lambda: zoning(bbl, c)), ("frontage", lambda: frontage(this, c)),
                       ("buildings", lambda: buildings_on(bbl, c)), ("filings", lambda: filings(bbl, client=c)),
                       ("landmarks", lambda: landmarks(bbl, c))):
        try:
            out[name] = call()
        except OpenDataError as e:
            out[name], out["errors"][name] = None, str(e)
    return out

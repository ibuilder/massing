"""NYC address -> tax lot -> zoning inputs for the massing engine, from the City's public records.

Two free lookups, no key: City Planning's GeoSearch turns an address into a BBL (borough-block-lot),
and PLUTO on NYC Open Data gives that lot's size, zoning district and published floor-area ratios.

**What PLUTO does not hold is reported, never filled in.** Yards, height limits, lot coverage and
parking follow from the Zoning Resolution, not from a column, so they come back in `needs_input`.
A wrong lot is worse than no lot: GeoSearch answers almost any text with its best guess, so a result
whose house number or ZIP disagrees with the request is refused instead of returned.

Online and opt-in, like the permit feed (`opendata`); nothing here is on the viewer's path.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any

from . import opendata
from .net import safe_urlopen

GEOSEARCH = "https://geosearch.planninglabs.nyc/v2/search"
SOCRATA = "data.cityofnewyork.us"
PLUTO = "64uk-42ks"
FT = 0.3048

#: use -> PLUTO's published maximum FAR column
FAR_FIELDS = {"residential": "residfar", "commercial": "commfar", "facility": "facilfar"}


class SiteNotFound(ValueError):
    """The address did not resolve to one NYC tax lot. The message is ours and safe to show."""


def _geosearch(address: str) -> list[dict]:
    url = f"{GEOSEARCH}?{urllib.parse.urlencode({'text': address, 'size': 5})}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Massing/nyc-site"})
    try:
        with safe_urlopen(req, timeout=12, require_https=True, label="NYC GeoSearch") as r:
            return json.loads(r.read().decode("utf-8")).get("features") or []
    except Exception as e:    # noqa: BLE001 — any network/parse failure is a clean upstream error
        raise opendata.OpendataError(f"NYC GeoSearch unavailable: {e}") from e


def _num(v: Any) -> float | None:
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _house(v: Any) -> str:
    """House number in comparable form: '37-10' and '3710' are the same Queens address."""
    return re.sub(r"[^0-9A-Z]", "", str(v or "").upper()).lstrip("0")


def resolve(address: str) -> dict[str, Any]:
    """Address -> `{bbl, label, exact, ...}`. Raises SiteNotFound rather than returning a near miss."""
    text = " ".join((address or "").split())[:200]
    lead = re.match(r"\d[\dA-Za-z-]*", text)
    if not lead:
        raise SiteNotFound("Start the address with a house number, for example 120 Broadway, Manhattan.")
    zips = re.findall(r"\b\d{5}\b", text[lead.end():])
    for f in _geosearch(text):
        p = f.get("properties") or {}
        bbl = str(((p.get("addendum") or {}).get("pad") or {}).get("bbl") or "")
        if not re.fullmatch(r"[1-5]\d{9}", bbl) or _house(p.get("housenumber")) != _house(lead.group()):
            continue
        if zips and str(p.get("postalcode") or "") != zips[-1]:
            continue
        xy = (f.get("geometry") or {}).get("coordinates") or [None, None]
        return {"bbl": bbl, "label": p.get("label"), "borough": p.get("borough"),
                "lon": _num(xy[0]), "lat": _num(xy[1]), "exact": p.get("match_type") == "exact",
                "confidence": _num(p.get("confidence"))}
    raise SiteNotFound("No New York City tax lot matches that house number, street and ZIP. "
                       "Check the address; only the five boroughs are covered.")


def lot(bbl: str) -> dict:
    if not re.fullmatch(r"[1-5]\d{9}", bbl):
        raise SiteNotFound("A BBL is ten digits: borough, block, lot.")
    rows = opendata._fetch(SOCRATA, PLUTO, f"bbl={bbl}", None, None, 1)
    if not rows:
        raise SiteNotFound("City Planning has no lot record for that address.")
    return rows[0]


def zoning_inputs(row: dict, use: str = "residential") -> dict[str, Any]:
    """PLUTO row -> what the massing engine can be told, what it cannot, and why. Pure."""
    if use not in FAR_FIELDS:
        raise ValueError("use must be residential, commercial or facility")
    area, front, depth = (_num(row.get(k)) or 0.0 for k in ("lotarea", "lotfront", "lotdepth"))
    fars = {k: _num(row.get(c)) for k, c in FAR_FIELDS.items()}
    irregular = str(row.get("irrlotcode")).lower() in ("true", "y", "1")
    split = str(row.get("splitzone")).lower() in ("true", "y", "1")
    flags: list[str] = []
    if irregular or (area and front and depth and abs(front * depth - area) > area * 0.05):
        flags.append("Irregular lot: the rectangle used for the building is a simplification. Get a survey.")
    if split:
        flags.append("The lot is split between zoning districts; one floor-area ratio does not cover it.")
    if (_num(row.get("bldgarea")) or 0) > 0:
        flags.append(f"The lot has an existing building of about {_num(row.get('bldgarea')):,.0f} sq ft.")
    for col, what in (("histdist", "Historic district"), ("landmark", "Landmark"),
                      ("spdist1", "Special zoning district"), ("overlay1", "Commercial overlay"),
                      ("edesignum", "Environmental (E) designation")):
        if row.get(col):
            flags.append(f"{what}: {row[col]}.")
    if str(row.get("pfirm15_flag") or row.get("firm07_flag") or "") == "1":
        flags.append("The lot touches a mapped flood zone.")

    far = fars[use]
    massing: dict[str, Any] | None = None
    blocked = None
    if not area:
        blocked = "The lot record has no lot area."
    elif not far:
        blocked = f"The lot record shows no {use} floor area allowed."
    else:
        massing = {"lot_area": round(area * FT * FT, 2), "far": far,
                   "use_type": "commercial" if use == "commercial" else "residential"}
        if front and depth:
            massing.update(lot_width=round(front * FT, 3), lot_depth=round(depth * FT, 3))
    return {
        "bbl": str(row.get("bbl") or "").split(".")[0], "address": row.get("address"),
        "zip": row.get("zipcode"), "lot_area_sf": area, "frontage_ft": front, "depth_ft": depth,
        "districts": [row[k] for k in ("zonedist1", "zonedist2", "zonedist3", "zonedist4") if row.get(k)],
        "far": fars, "far_affordable_residential": _num(row.get("affresfar")),
        "transit_zone": row.get("transitzone"), "flags": flags, "massing": massing, "blocked": blocked,
        "needs_input": [
            {"field": "height_limit", "why": "Set by the zoning district rules and street width."},
            {"field": "front_setback", "why": "Set by the zoning district rules."},
            {"field": "rear_setback", "why": "Set by the zoning district rules and lot type."},
            {"field": "side_setback", "why": "Set by the zoning district rules and building type."},
            {"field": "coverage_max", "why": "Set by the zoning district rules and lot type."},
            {"field": "parking", "why": "Depends on the district, the use and the transit zone."},
        ],
        "source": {"dataset": f"https://{SOCRATA}/d/{PLUTO}", "name": "NYC Planning PLUTO",
                   "version": row.get("version")},
        "note": "Preliminary public-record data, not a zoning determination. An architect must confirm it.",
    }


def lookup(address: str, use: str = "residential") -> dict[str, Any]:
    match = resolve(address)
    return {"match": match, **zoning_inputs(lot(match["bbl"]), use)}

"""NYC lot lookup — a street address or BBL to the lot and zoning figures the massing form needs.

Reads the city's PLUTO tax-lot file (Dept. of City Planning) through the same Socrata client as the
permit feeds, so it shares the cache, app token, outbound guard and failure mode in `opendata`.

What it returns is a STARTING POINT and says so. PLUTO's FAR columns are the base district maximums:
they know nothing of special districts, overlays, affordable-housing bonuses or lots split between
districts, and PLUTO carries no height limit or setbacks at all. Height, rear yard and coverage come
from the Zoning Resolution (`nyc_code_screen.zoning_envelope`) and only where the district alone
settles them; where the answer depends on the street, the options come back as `notes`.
"""
from __future__ import annotations

import re
from typing import Any

from . import nyc_code_screen, opendata

DOMAIN, DATASET = "data.cityofnewyork.us", "64uk-42ks"
FT, SF = 0.3048, 0.09290304
MAX_CANDIDATES = 8

_BOROUGHS = {"MANHATTAN": "MN", "NEW YORK": "MN", "BRONX": "BX", "THE BRONX": "BX", "BROOKLYN": "BK",
             "QUEENS": "QN", "STATEN ISLAND": "SI"}
_BOROUGH_NAMES = {"MN": "Manhattan", "BX": "Bronx", "BK": "Brooklyn", "QN": "Queens", "SI": "Staten Island"}
_SUFFIX = {"ST": "STREET", "STR": "STREET", "AVE": "AVENUE", "AV": "AVENUE", "BLVD": "BOULEVARD",
           "RD": "ROAD", "PL": "PLACE", "DR": "DRIVE", "LN": "LANE", "CT": "COURT", "TER": "TERRACE",
           "PKWY": "PARKWAY", "SQ": "SQUARE", "HWY": "HIGHWAY", "TPKE": "TURNPIKE", "EXPY": "EXPRESSWAY"}
_DIRECTION = {"E": "EAST", "W": "WEST", "N": "NORTH", "S": "SOUTH"}
_ORDINAL = {"FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5", "SIXTH": "6",
            "SEVENTH": "7", "EIGHTH": "8", "NINTH": "9", "TENTH": "10", "ELEVENTH": "11", "TWELFTH": "12"}


def parse_address(text: str) -> tuple[str, str | None, str | None]:
    """(street line spelled PLUTO's way, borough code, zip). PLUTO writes '11 WEST 42 STREET' and
    '350 5 AVENUE': no ordinals, no abbreviations."""
    raw = re.sub(r"\s+", " ", (text or "")[:200].upper().replace(".", "")).strip()
    head, _, tail = raw.partition(",")
    zip_m = re.search(r"\b(1[01]\d{3})\b", tail) or re.search(r" (1[01]\d{3})$", head)
    head = re.sub(r" (NY )?1[01]\d{3}$", "", head).strip()
    borough = next((code for name, code in _BOROUGHS.items()
                    if name != "NEW YORK" and re.search(rf"\b{name}\b", tail)), None)
    if borough is None:
        for name, code in sorted(_BOROUGHS.items(), key=lambda kv: -len(kv[0])):     # "120 Broadway Manhattan", no comma
            if head.endswith(" " + name):
                head, borough = head[: -len(name)].strip(), None if name == "NEW YORK" else code
                break
    # a bare "New York" is the mailing city for Manhattan, but people type it for all five boroughs,
    # so it does not narrow the search — a same-named street elsewhere comes back as a candidate
    toks = re.sub(r"[^A-Z0-9 '\-/]", "", head).split()
    out: list[str] = []
    for i, t in enumerate(toks):
        t = _ORDINAL.get(t, t) if i else t
        t = re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", t) if i else t
        if i and i == len(toks) - 1:
            t = _SUFFIX.get(t, t)
        elif i == 1:
            t = _DIRECTION.get(t, t)
        out.append(t)
    return " ".join(out), borough, zip_m.group(1) if zip_m else None


def _num(row: dict, key: str) -> float | None:
    v = opendata._f(row.get(key))
    return v if v is not None and v > 0 else None        # PLUTO writes 0 for "not recorded"


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "y", "yes", "i")


def _normalize(row: dict, use_type: str) -> dict[str, Any]:
    front, depth, area = _num(row, "lotfront"), _num(row, "lotdepth"), _num(row, "lotarea")
    fars = {"residential": _num(row, "residfar"), "commercial": _num(row, "commfar"),
            "facility": _num(row, "facilfar")}
    far = fars["commercial" if use_type == "commercial" else "residential"]
    code = str(row.get("borough") or "")
    districts = [str(row[k]) for k in ("zonedist1", "zonedist2", "zonedist3", "zonedist4") if row.get(k)]
    overlays = [str(row[k]) for k in ("overlay1", "overlay2") if row.get(k)]
    special = [str(row[k]) for k in ("spdist1", "spdist2", "spdist3") if row.get(k)]

    notes: list[str] = []
    envelope: dict[str, Any] = {"inputs": {}, "notes": []}
    if use_type != "commercial":
        envelope = nyc_code_screen.zoning_envelope(nyc_code_screen.district_of(districts), front)
    if not envelope["notes"]:
        notes.append("Height limit and setbacks are not known for this lot; enter them from the zoning district.")
    notes += envelope["notes"]
    if far is None:
        zero = opendata._f(row.get("commfar" if use_type == "commercial" else "residfar")) == 0
        if zero and districts and any(fars.values()):      # another use has a ratio, so this 0 is an answer, not a gap
            notes.append(f"The base district, {districts[0]}, allows no {use_type} floor area by the city's lot file. "
                         "FAR was left for you to set.")
        else:
            notes.append(f"No {use_type} floor area ratio is recorded for this lot, so FAR was left for you to set.")
    if _truthy(row.get("splitzone")) or len(districts) > 1:
        notes.append(f"The lot is split between districts ({', '.join(districts)}); the FAR shown is for the first.")
    if overlays or special:
        notes.append(f"Overlay or special district ({', '.join(overlays + special)}) can change the FAR shown.")
    if _truthy(row.get("irrlotcode")):
        notes.append("The lot is irregular. Its true area is used, but its shape is drawn as a rectangle.")
    if row.get("landmark") or row.get("histdist"):
        notes.append(f"Landmark status: {row.get('landmark') or row.get('histdist')}.")

    inputs: dict[str, float] = {}
    if front and depth:
        inputs["lot_width"], inputs["lot_depth"] = round(front * FT, 2), round(depth * FT, 2)
    if area:
        inputs["lot_area"] = round(area * SF, 1)
    if far:
        inputs["far"] = far
    inputs.update(envelope["inputs"])
    return {"bbl": str(row.get("bbl") or "").split(".")[0], "address": row.get("address"),
            "borough": _BOROUGH_NAMES.get(code, code or None), "zip": row.get("zipcode"),
            "zoning": districts, "overlays": overlays, "special_districts": special,
            "lot_area_sf": area, "lot_front_ft": front, "lot_depth_ft": depth,
            "far": fars, "built_far": _num(row, "builtfar"),
            "lat": opendata._f(row.get("latitude")), "lon": opendata._f(row.get("longitude")),
            "massing_inputs": inputs, "notes": notes,
            "source": f"NYC PLUTO {row.get('version') or ''}".strip()}


def _neighbours(line: str, extra: str) -> list[dict]:
    """Lots that may contain a house number the file does not list. PLUTO gives each lot ONE address, so
    350 5 AVENUE (the Empire State Building) is filed as 338. Same street, same side, the lot that starts
    at or before the number first, then the closest others."""
    m = re.match(r"^((?:\d+-)?)(\d+)[A-Z]? (.+)$", line)
    if not m:
        return []
    block, digits, street = m.groups()
    n = int(digits)
    wild = (digits[:-2] + "__") if len(digits) > 2 else "_" * len(digits)
    where = f"address like '{block}{wild} {street[:40].replace(chr(39), chr(39) * 2)}'{extra}"
    found: list[tuple[int, dict]] = []
    for r in opendata._fetch(DOMAIN, DATASET, where, None, "address", 200):
        h = re.match(r"^(?:\d+-)?(\d+) ", str(r.get("address") or ""))
        if h and int(h[1]) % 2 == n % 2 and _num(r, "lotarea"):
            found.append((int(h[1]) - n, r))
    found.sort(key=lambda f: abs(f[0]))
    first = next((f for f in found if f[0] < 0), None)
    ranked = ([first] if first else []) + [f for f in found if f is not first]
    return [r for _, r in ranked[:4]]


def lookup(address: str | None = None, bbl: str | None = None, use_type: str = "residential") -> dict[str, Any]:
    """`{lot, candidates, near}`. `near` marks candidates filed under a different number. `lot` is set only when exactly one tax lot matches; otherwise the
    possibilities are listed and nothing is chosen — a wrong lot prices a building that isn't there.
    ValueError for unusable input; OpendataError when the city feed cannot be reached."""
    if bbl:
        digits = re.sub(r"\D", "", bbl)
        if len(digits) != 10 or digits[0] not in "12345":
            raise ValueError("a BBL is 10 digits: borough 1-5, then block and lot")
        rows = opendata._fetch(DOMAIN, DATASET, f"bbl={digits}", None, None, 2)
    else:
        line, borough, zipcode = parse_address(address or "")
        if not re.match(r"^\d[\dA-Z\-]* \S", line):
            raise ValueError("enter a house number and street, e.g. 120 Broadway, Manhattan")
        extra = f" and borough='{borough}'" if borough else ""
        extra += f" and zipcode='{zipcode}'" if zipcode and not borough else ""
        quoted, prefix = line.replace("'", "''"), line[:40].replace("'", "''")     # cut first, then escape
        rows = opendata._fetch(DOMAIN, DATASET, f"address='{quoted}'{extra}", None, None, MAX_CANDIDATES)
        if not rows:                                     # near misses are offered, never selected
            near = opendata._fetch(DOMAIN, DATASET, f"address like '{prefix}%'{extra}", None, "address",
                                   MAX_CANDIDATES)
            near = near or _neighbours(line, extra)
            return {"lot": None, "candidates": [_normalize(r, use_type) for r in near], "near": bool(near)}
        rows = [r for r in rows if _num(r, "lotarea")] or rows      # air-rights and placeholder rows have no land
    lots = [_normalize(r, use_type) for r in rows]
    return {"lot": lots[0] if len(lots) == 1 else None, "candidates": lots if len(lots) > 1 else [], "near": False}

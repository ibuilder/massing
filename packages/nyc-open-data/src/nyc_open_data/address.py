"""Addresses and tax-lot numbers, spelled the way the city's files spell them."""
from __future__ import annotations

import re

BOROUGHS = {"1": "Manhattan", "2": "Bronx", "3": "Brooklyn", "4": "Queens", "5": "Staten Island"}
_CODES = {"MANHATTAN": "MN", "NEW YORK": "MN", "BRONX": "BX", "THE BRONX": "BX", "BROOKLYN": "BK", "QUEENS": "QN",
          "STATEN ISLAND": "SI"}
_SUFFIX = {"ST": "STREET", "STR": "STREET", "AVE": "AVENUE", "AV": "AVENUE", "BLVD": "BOULEVARD", "RD": "ROAD",
           "PL": "PLACE", "DR": "DRIVE", "LN": "LANE", "CT": "COURT", "TER": "TERRACE", "PKWY": "PARKWAY",
           "SQ": "SQUARE", "HWY": "HIGHWAY", "TPKE": "TURNPIKE", "EXPY": "EXPRESSWAY"}
_DIRECTION = {"E": "EAST", "W": "WEST", "N": "NORTH", "S": "SOUTH"}
_ORDINAL = {"FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4", "FIFTH": "5", "SIXTH": "6", "SEVENTH": "7",
            "EIGHTH": "8", "NINTH": "9", "TENTH": "10", "ELEVENTH": "11", "TWELFTH": "12"}


def normalize_bbl(value: str | int) -> str:
    """`2-03334-0042`, `2033340042` or `2033340042.00000000` to ten digits: borough, block, lot."""
    text = re.sub(r"\.0*$", "", str(value).strip())
    parts = re.fullmatch(r"([1-5])[-/ ](\d{1,5})[-/ ](\d{1,4})", text)
    digits = f"{parts[1]}{int(parts[2]):05d}{int(parts[3]):04d}" if parts else text
    if not re.fullmatch(r"[1-5]\d{9}", digits):
        raise ValueError("a BBL is 10 digits: borough 1-5, then a 5-digit block and a 4-digit lot")
    return digits


def parse_address(text: str) -> tuple[str, str | None, str | None]:
    """(street line, borough code, zip). The lot file writes '11 WEST 42 STREET' and '350 5 AVENUE': no
    ordinals and no abbreviations."""
    raw = re.sub(r"\s+", " ", (text or "")[:200].upper().replace(".", "")).strip()
    head, _, tail = raw.partition(",")
    zip_m = re.search(r"\b(1[01]\d{3})\b", tail) or re.search(r" (1[01]\d{3})$", head)
    head = re.sub(r" (NY )?1[01]\d{3}$", "", head).strip()
    borough = next((code for name, code in _CODES.items()
                    if name != "NEW YORK" and re.search(rf"\b{name}\b", tail)), None)
    if borough is None:
        for name, code in sorted(_CODES.items(), key=lambda kv: -len(kv[0])):
            if head.endswith(" " + name):
                head, borough = head[: -len(name)].strip(), None if name == "NEW YORK" else code
                break
    # "New York" is the mailing city for Manhattan, but people type it for all five boroughs, so it
    # does not narrow the search.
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


def street_name(text: str) -> str:
    """One spelling for a street across files: 'W  34 ST', 'WEST 34 STREET' and 'West 34th Street' all agree."""
    return parse_address("0 " + re.sub(r"\s+", " ", text or "").replace(",", " "))[0][2:]

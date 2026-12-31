"""`nyc-open-data site "3055 Perry Ave, Bronx"` prints JSON."""
from __future__ import annotations

import argparse
import json
import re
import sys

from . import connectors as c
from .address import normalize_bbl
from .client import OpenDataError


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="nyc-open-data", description="Look up New York City property data. Prints JSON.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, text in (("lot", "the tax lot and its zoning figures"), ("site", "the lot and every other connector")):
        sub.add_parser(name, help=text).add_argument("where", help="an address, or a 10-digit BBL")
    s = sub.add_parser("sales", help="sales in a zip code over the last 12 months")
    s.add_argument("zipcode")
    s.add_argument("--vacant-land", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "sales":
            out = c.sales(a.zipcode, vacant_land_only=a.vacant_land)
        else:
            if re.fullmatch(r"[1-5][-\d]{9,11}", a.where):
                bbl = normalize_bbl(a.where)
            else:
                found = c.find_lots(a.where)
                if len(found["exact"]) != 1:
                    print(json.dumps(found, indent=2))
                    print("No single lot matches. Choose one above and run again with its bbl.", file=sys.stderr)
                    return 2
                bbl = found["exact"][0]["bbl"]
            out = c.lot(bbl) if a.cmd == "lot" else c.site(bbl)
            if out is None:
                raise LookupError(f"the lot file has no lot {bbl}")
    except (OpenDataError, LookupError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

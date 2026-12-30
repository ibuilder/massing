"""New York City lots, zoning, streets, buildings, permits, sales and landmarks from NYC Open Data."""
from .address import normalize_bbl, parse_address, street_name
from .client import Client, OpenDataError, quote
from .connectors import (
    DATASETS,
    buildings_near,
    buildings_on,
    filings,
    find_lots,
    frontage,
    landmarks,
    lot,
    sales,
    site,
    streets_near,
    zoning,
)

__version__ = "0.1.0"
__all__ = ["DATASETS", "Client", "OpenDataError", "buildings_near", "buildings_on", "filings", "find_lots", "frontage",
           "landmarks", "lot", "normalize_bbl", "parse_address", "quote", "sales", "site", "street_name", "streets_near",
           "zoning"]

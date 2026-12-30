"""NARROW-LOT: the generator against buildings New York has already approved.

Eleven lots where the Department of Buildings approved a new apartment building, with the lot from the city's PLUTO
file and the apartments and floors from the DOB NOW filing, both read 2026-12-30. The generator gets the lot, the
district's affordable-housing limits and the approved number of apartments, and has to come within 15% of that number.

This is a floor under the layouts, not proof that they are right. Three lots were left out because the approved floor
area is more than the lot on file allows, which usually means lots were combined. Whether each owner used the
affordable-housing limits is not in the filing. Run: PYTHONPATH="src:../data/src" python -X utf8 test_nyc_approved.py"""
import os
import re

os.environ["DATABASE_URL"] = "sqlite:///./test_nyc_approved.db"
os.environ["STORAGE_DIR"] = "./test_storage_nyc_approved"

from aec_api import nyc_code_screen as ny  # noqa: E402
from aec_api import quickstart  # noqa: E402

FT = 0.3048
#: address, district, front ft, depth ft, area sf, affordable FAR, approved homes, approved floors
APPROVED = [
    ("3055 Perry Avenue, Bronx", "R6B", 75, 100, 7500, 2.4, 26, 4),
    ("754 East 211 Street, Bronx", "R6A", 50, 90.25, 4513, 3.9, 20, 4),
    ("643 East 229 Street, Bronx", "R6A", 37.42, 114.42, 4281, 3.9, 28, 7),
    ("180 12 Street, Brooklyn", "R6B", 30, 100, 3000, 2.4, 8, 4),
    ("99 16 Street, Brooklyn", "R6B", 33.02, 86, 2787, 2.4, 8, 4),
    ("645 Madison Street, Brooklyn", "R6B", 65, 100, 6500, 2.4, 13, 5),
    ("55 Bartlett Street, Brooklyn", "R7A", 25, 200, 2500, 5.01, 12, 6),
    ("256 Essex Street, Brooklyn", "R6B", 50, 105.67, 5283, 2.4, 18, 4),
    ("1187 Ocean Avenue, Brooklyn", "R7A", 42.5, 110, 4675, 5.01, 26, 7),
    ("31-72 30 Street, Queens", "R6B", 53, 100.83, 5344, 2.4, 15, 5),
    ("21-66 31 Street, Queens", "R6A", 25, 175, 4375, 3.9, 24, 9),
]
LEAST = 9                     # raise this when a layout improves; never lower it to make a change pass

close = 0
for address, district, front, depth, area, far, homes, floors in APPROVED:
    env = ny.zoning_envelope(district, front)
    tall = float(re.search(r"or (\d+) ft with", env["notes"][0]).group(1)) * FT
    lot = {"lot_width": front * FT, "lot_depth": depth * FT, "lot_area": area * ny.SF, "far": far, "floor_to_floor": 3.05,
           "coverage_max": env["inputs"]["coverage_max"], "front_setback": 0, "rear_setback": env["inputs"]["rear_setback"],
           "side_setback": 0, "height_limit": tall, "jurisdiction": "nyc", "land_cost": 2e6, "hard_cost_psf": 400, "exit_cap": 0.05}
    offered = quickstart.options(lot, {"units": homes}, 4.5)
    assert offered, address
    for o in offered:                                      # near the approved count, but never past what zoning allows
        assert o["units"] <= ny.most_homes(lot["lot_area"], far), (address, o["units"])
        assert o["height_ft"] <= tall / FT + 0.5 and o["far_used"] <= far + 0.01, (address, o["height_ft"], o["far_used"])
        assert not any(n.startswith("Fails") for n in o["notes"]), (address, o["notes"])
    best = min(offered, key=lambda o: abs(o["units"] - homes))
    off = best["units"] / homes - 1
    close += abs(off) <= 0.15
    print(f"  {address:32} approved {homes:3} homes on {floors} floors, drew {best['units']:3} on {best['floors']:2} ({off:+.0%})")
assert close >= LEAST, f"{close} of {len(APPROVED)} within 15%, and it was {LEAST}"
print(f"NYC APPROVED OK - {close} of {len(APPROVED)} lots within 15% of the approved number of apartments")

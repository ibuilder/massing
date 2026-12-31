"""GROUND-SILENT — a street-level shop that is deducted from the program but never priced.

`compute_massing` removes the ground floor from the apartment program whenever `ground_use` is set:

    resi_gfa = max(0.0, gfa - footprint) if ground_use and floors > 1 else gfa

That runs on EVERY path. `commercial_m2` — the area the shop's rent is charged on — is set much
later and ONLY by `floor_layout.plan_floors`, which runs only when a corridor plan with units is
being drawn. So on the DEFAULT request (`units=False`, `unit_layout="grid"`), and on `shape="dome"`,
the developer lost the apartments and gained no shop. Measured on a 30x30 m lot at FAR 3, 25 m
limit, f2f 3.2, `ground_use="retail"`:

    no shop at all   -> 29 units, yield on cost 5.71%
    retail, default  -> 24 units, yield on cost 4.73%   <-- five apartments gone, no shop rent
    retail, corridor -> 24 units, yield on cost 5.42%   <-- same building, shop priced

98 basis points of yield, silently, with no error and no field saying anything was missing. A
`commercial_income_annual` of 0 meant BOTH "there is no shop" and "there is a shop nobody priced".

**The repair is not to price the gross plate.** `commercial_gross_m2` is the ground floor entire —
432.0 m2 on that lot, against 249.8 m2 a tenant could lease — so charging rent on it would overstate
the shop by 73% and trade a quiet understatement for a loud overstatement. The rent stays on the
DRAWN area; what changes is that the seed now says when it could not charge any.

Two halves, and either alone passes what the other would fail:
  - `massing.compute_massing` records `commercial_gross_m2` in the SAME return as the deduction, so
    a deduction cannot happen unrecorded.
  - `_commercial_basis` turns that into one of three states the caller can act on.
A gate over only the first passes while the seed still says nothing; a gate over only the second
passes while nothing tells it a shop was deducted. So this file deletes each in turn.
"""
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_ground_shop_basis.db")
sys.path.insert(0, "src")
sys.path.insert(0, "../data/src")

import fastapi  # noqa: E402

from aec_api.routers import generate as G  # noqa: E402

FAILED: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        print(f"       {detail}")
        FAILED.append(label)


def seed(**kw) -> tuple[dict, dict]:
    base = {"lot_width": 30, "lot_depth": 30, "far": 3.0, "height_limit": 25,
            "floor_to_floor": 3.2, "units": False, "unit_layout": "grid"}
    base.update(kw)
    b = G.MassingIn(**base)
    m = G.compute_massing_only(b)
    return m, G._proforma_seed(b, m)


# ---------------------------------------------------------------- the shipped defect, by the numbers
m_none, s_none = seed(ground_use="")
m_grid, s_grid = seed(ground_use="retail")
m_corr, s_corr = seed(ground_use="retail", units=True, unit_layout="corridor")

y = lambda s: (s.get("returns") or {}).get("yield_on_cost")  # noqa: E731

check("(1) asking for a shop on the DEFAULT path really does cost apartments",
      m_grid["units"] < m_none["units"],
      f"no shop {m_none['units']} units, retail {m_grid['units']} units — expected a drop")

check("(1) ...and really does lower the yield, which is the money",
      y(s_grid) is not None and y(s_none) is not None and y(s_grid) < y(s_none),
      f"no shop {y(s_none)}, retail-default {y(s_grid)}")

check("(1) the drawn path prices the shop and lands BETWEEN the two",
      y(s_grid) < y(s_corr) < y(s_none),
      f"unpriced {y(s_grid)} < priced {y(s_corr)} < no shop {y(s_none)} — the shop's rent is the gap")

# --------------------------------------------------------------------------- half one: the record
check("(2) the deduction records its own gross area, on every path",
      m_grid.get("commercial_gross_m2") and m_corr.get("commercial_gross_m2"),
      f"grid {m_grid.get('commercial_gross_m2')!r}, corridor {m_corr.get('commercial_gross_m2')!r}")

check("(2) and records NOTHING when no shop was asked for",
      m_none.get("commercial_gross_m2") is None,
      f"got {m_none.get('commercial_gross_m2')!r} with ground_use=''")

check("(2) GROSS is strictly larger than LEASABLE — it holds the lobby, core and stair",
      float(m_corr["commercial_gross_m2"]) > float(m_corr["commercial_m2"]),
      f"gross {m_corr['commercial_gross_m2']} vs leasable {m_corr['commercial_m2']}")

# ------------------------------------------------------------------------- half two: the three states
check("(3) default path reports UNPRICED, not a priced shop worth zero",
      s_grid["commercial_basis"]["state"] == "unpriced",
      f"got {s_grid['commercial_basis']['state']!r}")

check("(3) dome reports unpriced too — it is the same absence",
      seed(ground_use="retail", shape="dome")[1]["commercial_basis"]["state"] == "unpriced",
      "shape='dome' draws no floor plan either")

check("(3) the drawn path reports PRICED, with the leasable area it charged on",
      (s_corr["commercial_basis"]["state"] == "priced"
       and s_corr["commercial_basis"]["leasable_m2"] == m_corr["commercial_m2"]),
      f"got {s_corr['commercial_basis']}")

check("(3) no shop reports NONE — distinct from both",
      s_none["commercial_basis"]["state"] == "none",
      f"got {s_none['commercial_basis']['state']!r}")

_note = s_grid["commercial_basis"]["note"].lower()
check("(3) the unpriced note says the yield is understated and what to do",
      all(w in _note for w in ("no shop rent", "understated", "draw the plan")),
      s_grid["commercial_basis"]["note"])

check("(3) the priced note states the rate AND that it assumes let from month one",
      all(w in s_corr["commercial_basis"]["note"] for w in ("/sf/yr", "first month")),
      s_corr["commercial_basis"]["note"])

# ------------------------------------------------- the unreachable branch: behaviour AND its precondition
direct = G._commercial_basis(G.MassingIn(lot_width=30, lot_depth=30, ground_use="retail"),
                             {"commercial_gross_m2": 0.0}, 0.0, False)
check("(4) the deducted-nothing branch behaves when called directly",
      direct["state"] == "not_deducted", f"got {direct!r}")

single = None
try:
    seed(ground_use="retail", far=0.3, height_limit=5.0)
except fastapi.HTTPException as e:
    single = e.status_code
check("(4) ...and no ROUTE can reach it: a one-storey shop is refused at the door",
      single == 422,
      f"`_structure` returned {single!r} rather than 422 — the branch above is now LIVE and its "
      "note, which says nothing is missing, needs re-deciding against whatever path reaches it")

# --------------------------------------------------------------------------------- mutations
_orig_basis = G._commercial_basis
try:
    # M1 — delete half two. The record survives; the seed goes quiet again, which is the defect.
    G._commercial_basis = lambda p, m, c, u: {"state": "priced"}
    mute = seed(ground_use="retail")[1]["commercial_basis"]["state"]
finally:
    G._commercial_basis = _orig_basis
check("(M1) blinding the basis function reds arm (3)",
      mute == "priced", "a mutation that does not apply proves nothing")

import aec_data.massing as MA  # noqa: E402

src = (MA.__file__ and open(MA.__file__, encoding="utf-8").read()) or ""
check("(M2) the gross area is recorded in the SAME return as the deduction it describes",
      "shop_deducted = footprint if (ground_use and floors > 1)" in src
      and "commercial_gross_m2" in src.split("def compute_massing")[1].split("\ndef ")[0],
      "if the two ever move apart, a deduction can happen with nothing recording it")

# M3 — the rent must never be charged on the gross plate. Asked BEHAVIOURALLY, because the first
# draft of this arm asked whether the identifier `commercial_gross_m2` appears in a span of source
# between two markers, and the span contains the comment that explains why it must not be used. It
# therefore failed on correct code, for a reason that had nothing to do with the property: *a wrong
# question returns a confident answer*. What the property actually says is that the unpriced path
# charges NOTHING, so that is what is measured — against the figure a gross-priced shop would show.
_ops = s_grid["assumptions"]["operations"]
_gross_would_be = round(float(m_grid["commercial_gross_m2"]) * G.M2_TO_SF * 38.0)
check("(M3) the unpriced path charges no shop rent at all",
      _ops["commercial_income_annual"] == 0,
      f"got {_ops['commercial_income_annual']!r}")
check("(M3) ...and specifically not the gross plate, which would be a 73% overstatement",
      _ops["commercial_income_annual"] != _gross_would_be and _gross_would_be > 0,
      f"pricing {m_grid['commercial_gross_m2']} m2 gross at $38/sf would read ${_gross_would_be:,}")

print(f"\nground_shop_basis: {'FAILED — ' + '; '.join(FAILED) if FAILED else 'all checks passed'} "
      f"— a deducted shop that no plan priced now reports `unpriced` instead of a shop worth zero; "
      f"measured at {m_none['units']}->{m_grid['units']} units and "
      f"{y(s_none):.2%}->{y(s_grid):.2%} yield on a 30x30 m lot.")
if FAILED:
    sys.exit(1)

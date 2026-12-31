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

os.environ["DATABASE_URL"] = "sqlite:///./test_ground_shop_basis.db"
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
    """(metrics, proforma) for one building. `seed_body` returns the request beside them, for the
    workbook arms, which need it -- so every arm in this file measures the SAME building."""
    base = {"lot_width": 30, "lot_depth": 30, "far": 3.0, "height_limit": 25,
            "floor_to_floor": 3.2, "units": False, "unit_layout": "grid"}
    base.update(kw)
    return seed_body(**kw)[1:]


def seed_body(**kw) -> tuple[object, dict, dict]:
    base = {"lot_width": 30, "lot_depth": 30, "far": 3.0, "height_limit": 25,
            "floor_to_floor": 3.2, "units": False, "unit_layout": "grid"}
    base.update(kw)
    b = G.MassingIn(**base)
    m = G.compute_massing_only(b)
    return b, m, G._proforma_seed(b, m)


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

# ----------------------------------- (6) the OTHER branch, which twelve arms above never once took
# `_proforma_seed` splits on `use_type` before any of this runs. GROUND-SILENT assigned `comm_sf` and
# `shop_unpriced` inside the residential `else:` only, while BOTH returns read them unconditionally,
# so every `use_type="commercial"` request raised `UnboundLocalError: comm_sf` -- a 500. Twelve arms
# in this file, every one of them residential, and CI's fragment-conversion tests found it instead.
# *A variable introduced inside one branch of a pre-existing split is bound on that branch alone.*
for use in ("commercial", "residential"):
    try:
        b = G.MassingIn(lot_width=30, lot_depth=30, far=3.0, height_limit=25, floor_to_floor=3.2,
                        units=False, unit_layout="grid", use_type=use)
        pf = G._proforma_seed(b, G.compute_massing_only(b))
        check(f"(6) use_type={use!r} is served at all -- not an UnboundLocalError",
              isinstance(pf.get("commercial_basis"), dict),
              f"commercial_basis = {pf.get('commercial_basis')!r}")
        if use == "commercial":
            # Not merely bound: the VALUE must be right. A wholly commercial building has no
            # street-level shop carved out of an apartment program, so there is nothing unpriced.
            check("(6) ...and a wholly commercial building reports `none`, not a false `unpriced`",
                  pf["commercial_basis"].get("state") == "none",
                  f"state = {pf['commercial_basis'].get('state')!r}")
    except Exception as e:  # noqa: BLE001
        check(f"(6) use_type={use!r} is served at all -- not an UnboundLocalError", False,
              f"{type(e).__name__}: {e}")


# ------------------------------------------- (5) the WORKBOOK, which is what a lender actually opens
# The JSON payload already reported the shop beside the apartment rent. The xlsx did not, and it is
# the artifact that leaves the building. `solve.operating_noi` adds `commercial_income_annual` as its
# own stream, so the returns rows already carried shop income the rent row did not show.
try:
    import io

    from openpyxl import load_workbook

    from aec_api.quickstart import _workbook

    def _summary(**kw):
        # `seed()` is the file's own builder, so the workbook arms cannot drift from the money arms
        # above by constructing a different building.
        body, m, pf = seed_body(**kw)
        ws = load_workbook(io.BytesIO(_workbook("Probe", body, m, pf)))["Summary"]
        out = {}
        for row in ws.iter_rows(min_row=1, max_col=2):
            if isinstance(row[0].value, str):
                out[row[0].value] = (row[1].value, row[1].number_format)
        return out

    unp = _summary(ground_use="retail")
    pri = _summary(ground_use="retail", units=True, unit_layout="corridor")
    none_ = _summary()

    check("(5) an UNPRICED shop names itself in the sheet rather than being absent",
          any(k.startswith("Shop rent") for k in unp),
          f"summary labels: {sorted(unp)}")
    shop_u = next((v for k, v in unp.items() if k.startswith("Shop rent")), (None, None))
    check("(5) ...and its cell says MISSING, not 0 -- 0 is what the defect looked like",
          isinstance(shop_u[0], str) and "not priced" in shop_u[0].lower(),
          f"cell holds {shop_u[0]!r}")
    shop_p = next((v for k, v in pri.items() if k.startswith("Shop rent")), (None, None))
    check("(5) a PRICED shop carries the figure, formatted as money",
          isinstance(shop_p[0], int | float) and shop_p[0] > 0 and "$" in (shop_p[1] or ""),
          f"cell holds {shop_p[0]!r} formatted {shop_p[1]!r}")
    check("(5) the rent row is qualified only where a shop exists -- for use_type=commercial "
          "`potential_rent_annual` IS the commercial rent and '(apartments)' would be a new wrong claim",
          "Rent, full year (apartments)" in unp and "Rent, full year (apartments)" in pri
          and "Rent, full year" in none_ and "Rent, full year (apartments)" not in none_,
          f"unpriced={[k for k in unp if k.startswith('Rent')]} none={[k for k in none_ if k.startswith('Rent')]}")
    check("(5) the no-shop sheet gained no shop row at all",
          not any(k.startswith("Shop rent") for k in none_), f"labels: {sorted(none_)}")
    check("(5) the basis note reaches the sheet, so the number carries its reason",
          any(k.startswith("Street-level shop:") for k in unp)
          and any(k.startswith("Street-level shop:") for k in pri),
          "no note row found")

    # (M4) the formats were keyed "B5".."B10" -- absolute cell addresses. Inserting the shop row above
    # them would have moved a percentage onto a multiple's format with no error at all. They are keyed
    # by LABEL now, and this is the arm that would have caught the old keying.
    check("(M4) every formatted row still has its OWN format after a row was inserted above it",
          none_["Yield on cost"][1] == "0.00%" and unp["Yield on cost"][1] == "0.00%"
          and pri["Equity multiple"][1] == '0.00"x"' and unp["Equity multiple"][1] == '0.00"x"',
          f"unpriced yield fmt={unp['Yield on cost'][1]!r} multiple fmt={unp['Equity multiple'][1]!r}")

    # The sheet must not imply the shop is free money: the unpriced yield is the REDUCED one.
    check("(5) the unpriced sheet's yield is below the no-shop yield, matching the deduction it reports",
          unp["Yield on cost"][0] < none_["Yield on cost"][0],
          f"unpriced {unp['Yield on cost'][0]} vs no-shop {none_['Yield on cost'][0]}")
except Exception as e:  # noqa: BLE001
    check("(5) the workbook arms could be built", False, f"{type(e).__name__}: {e}")

print(f"\nground_shop_basis: {'FAILED — ' + '; '.join(FAILED) if FAILED else 'all checks passed'} "
      f"— a deducted shop that no plan priced now reports `unpriced` instead of a shop worth zero; "
      f"measured at {m_none['units']}->{m_grid['units']} units and "
      f"{y(s_none):.2%}->{y(s_grid):.2%} yield on a 30x30 m lot.")
if FAILED:
    sys.exit(1)

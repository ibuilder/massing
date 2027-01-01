"""EXIT-REMOTE / SPRINKLER-UNASKED — is the remoteness of the exits MEASURED, and is the premise it
rests on ASKED?

Two defects, one premise between them.

**SPRINKLER-UNASKED.** `code_analysis(..., sprinklered: bool = False)` made "the caller said no" and
"the caller said nothing" the same value — and `apps/web/src/viewer/tools/analyseSection.ts`, the one
screen that renders it, has never passed it. So every call this route has ever served reported
**"Sprinklered (NFPA-13): no"** and `allowable.sprinkler_increase: "not applied"`, foregoing the
§506/§504 area increase on every project, while the model sitting right there could have answered.
*A default is an answer, and a silent default is a wrong answer that looks like a missing feature.*

**EXIT-REMOTE.** IBC 1007.1.1 — exits at least half the served area's diagonal apart, or a third with
an approved automatic sprinkler system (Exception 2) — was measured against the model by nothing at
all. Three places in this tree take the sprinklered exception WITHOUT RECORDING THAT THEY TOOK IT:
`services/data/src/aec_data/massing.py`'s `_floor_core` comment ("≥⅓-diagonal separation, IBC
1007.1.1"), `floor_layout.MAX_DEAD_END = 12.0` (annotated as under the *sprinklered* 50 ft; the base
is 20 ft), and `test_fit.egress(sprinklered=True)`. Meanwhile `code_analysis` defaulted the other
way. **The generator and the code screen disagreed about the same building, and each was internally
consistent**, which is why neither looked wrong.

Measured on the default 5-storey residential model (24 x 30 m plate, 38.42 m diagonal, 10 IfcStair,
**0 fire-suppression elements**): stairs 13.97 m apart, against 19.21 m (½) and 12.81 m (⅓). It
clears the exception and misses the base rule — so the verdict *is* the sprinkler question, and the
answer to that question was never asked.

**And the screen over-stated the separation it was checking.** `test_fit.egress` computed
`plate_w * 0.8` on the assumption that "stairs sit toward opposite corridor ends". `plan_floor` does
not place them there. Across fourteen plates that assumption over-states the built separation on ALL
FOURTEEN, by 1.01 m to 6.06 m, and on two — 26 x 16 and 30 x 30, both DEEP plates — reports the base
rule MET on a building whose stairs the generator draws below it. *The error runs in one direction,
and it is worst exactly where depth matters, because a heuristic in `plate_w` alone cannot see the
depth that the diagonal it is compared against grows with.*

WHAT THIS GATE ASSERTS, and why each arm is here rather than taken on trust:

  1. `sprinkler_basis` returns **None, not False**, when nothing is modelled. "Nothing is drawn" and
     "nothing is installed" are different claims about a building, and only one of them licenses the
     ⅓ threshold. Mutation M1 returns False and must red.
  2. `compliant` is **tri-state**, and is None exactly when the two thresholds disagree and the
     premise is unresolved. Mutation M2 collapses it to the sprinklered answer and must red.
  3. A storey that could not be measured is **unevaluated, never compliant**. Mutation M4 folds the
     refusals into the pass set and must red.
  4. `_storey_extent` reads the slab's swept PROFILE, not its placement origin. Mutation M3 reverts
     to origins — which is not a hypothetical, it is the bug this engine's own fail-closed design
     caught during development: one slab per floor gives a bounding box over one point, so all five
     storeys came back `no_extent`. *Safe, and useless.*
  5. The screen and the model AGREE on the same plate. This is the arm that would have caught the
     original defect, and it is the only one that can: every other assertion about `test_fit.egress`
     is satisfied by `plate_w * 0.8`, because the rule it is checked against was computed from the
     same plate.
  6. The route parameter is tri-state at BOTH doors (`codecheck/analysis`, `permit/readiness`), read
     statically. A `bool = False` default reaching either one restores the shipped defect.

The model is built in memory rather than generated, so this runs in milliseconds and asserts the
geometry it means to; arm 5 is what ties it back to the real generator, because it calls
`floor_layout.plan_floor` — the function `massing.generate_ifc` itself lays floors out with.

Run: PYTHONPATH="src:../data/src" ./.venv/bin/python test_exit_remote.py
"""
import math
import pathlib
import re
import tempfile

import ifcopenshell
import ifcopenshell.guid

from aec_api import codecheck_egress as ce
from aec_api import test_fit as TF
from aec_data import ifc_loader, massing

FAILED: list[str] = []


def check(ok: bool, label: str) -> None:
    print(("  ok   " if ok else "  FAIL ") + label)
    if not ok:
        FAILED.append(label)


def _planned_stairs(plate_w: float, plate_d: float) -> list[tuple[float, float]]:
    """Where `floor_layout` actually puts the two egress stairs on this plate.

    DERIVED, not listed. The first draft of this fixture hardcoded the 24 x 30 positions and passed
    them through for every plate, so arm 4 compared the screen's per-plate answer against a CONSTANT
    13.97 m and "agreed" on exactly one plate — *a fixture that ignores its own parameter reports a
    confident number about a building nobody asked for*, which is the same failure as the heuristic
    this item exists to retire, one layer further in. The engine still earns the arm: it re-derives
    the distance from IFC placement matrices, containment and unit scale, none of which `plan_floor`
    knows anything about.
    """
    from aec_data import floor_layout as fl  # type: ignore

    plan = fl.plan_floor(plate_w, plate_d, 0, core=True)
    core, s2 = plan["core"], plan["stair2"]
    s1 = fl.core_parts(core["cx"], core["cy"], core["w"], core["d"], core["stair_dx"])["stair1"]
    return [(s1["cx"], s1["cy"]), (s2["cx"], s2["cy"]), (plate_w / 2 - 2, -plate_d / 2 + 2)]


def build(plate_w: float = 24.0, plate_d: float = 30.0, stairs: int = 2,
          sprinklers: int = 0, levels: int = 2, slab_profile: bool = True):
    """A minimal placed building: one slab per storey plus `stairs` stairs where the product puts them."""
    f = ifcopenshell.file(schema="IFC4")
    ctx = f.create_entity("IfcGeometricRepresentationContext", ContextType="Model",
                          CoordinateSpaceDimension=3, Precision=1e-5)
    f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    f.create_entity("IfcUnitAssignment", Units=[f.by_type("IfcSIUnit")[0]])
    site = f.create_entity("IfcSite", GlobalId=ifcopenshell.guid.new(), Name="Site")
    bldg = f.create_entity("IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name="B")
    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(),
                    RelatingObject=site, RelatedObjects=[bldg])

    def placement(x, y, z):
        pt = f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y), float(z)))
        ax = f.create_entity("IfcAxis2Placement3D", Location=pt)
        return f.create_entity("IfcLocalPlacement", RelativePlacement=ax)

    storeys = []
    for i in range(levels):
        st = f.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(),
                            Name=f"Level {i + 1}", ObjectPlacement=placement(0, 0, i * 3.2))
        storeys.append(st)
        items = []
        if slab_profile:
            prof = f.create_entity("IfcRectangleProfileDef", ProfileType="AREA",
                                   XDim=plate_w, YDim=plate_d)
            d = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
            items = [f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof,
                                     ExtrudedDirection=d, Depth=0.2)]
        shp = f.create_entity("IfcShapeRepresentation", ContextOfItems=ctx,
                              RepresentationIdentifier="Body", RepresentationType="SweptSolid",
                              Items=items)
        slab = f.create_entity("IfcSlab", GlobalId=ifcopenshell.guid.new(), Name=f"Plate {i + 1}",
                               ObjectPlacement=placement(0, 0, i * 3.2),
                               Representation=f.create_entity("IfcProductDefinitionShape",
                                                              Representations=[shp]))
        kids = [slab]
        for s, (sx, sy) in enumerate(_planned_stairs(plate_w, plate_d)[:stairs]):
            kids.append(f.create_entity("IfcStair", GlobalId=ifcopenshell.guid.new(),
                                        Name=f"Stair {s + 1}",
                                        ObjectPlacement=placement(sx, sy, i * 3.2)))
        for n in range(sprinklers):
            # PredefinedType="SPRINKLER" explicitly. The first draft left it unset, and that is
            # exactly the hole R1 is about: an untyped IfcFireSuppressionTerminal satisfied the old
            # class test, so the fixture proved the engine counted *terminals* while the arms were
            # named for *sprinklers*. A fixture that cannot tell a hydrant from a head cannot test a
            # rule about heads.
            kids.append(f.create_entity("IfcFireSuppressionTerminal",
                                        GlobalId=ifcopenshell.guid.new(), Name=f"Spr {n}",
                                        PredefinedType="SPRINKLER",
                                        ObjectPlacement=placement(n, n, i * 3.2)))
        f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                        RelatingStructure=st, RelatedElements=kids)
    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(),
                    RelatingObject=bldg, RelatedObjects=storeys)
    return f


print("EXIT-REMOTE / SPRINKLER-UNASKED")
print("\n[1] the premise: unmodelled is UNKNOWN, not 'no'")
m = build()
b = ce.sprinkler_basis(m)
check(b["sprinklered"] is None, "no suppression elements -> sprinklered is None, not False")
check(b["basis"] == "not_modelled", f"basis names why: {b['basis']}")
check(b["suppression_elements"] == 0, "counts what it looked for")
check("does not say" in b["note"].lower(), "the note says the IFC is silent, not that the answer is no")

wet = ce.sprinkler_basis(build(sprinklers=4))
check(wet["sprinklered"] is True and wet["basis"] == "modelled", "4 terminals -> modelled, True")
# 8, not 4: `build(sprinklers=4)` makes two storeys and the count is BUILDING-wide, which is the
# right scope for "is this building sprinklered" and the wrong one for "is this floor covered".
# Asserted at the number it actually is, because a count whose scope the test guesses is a count
# nobody can use.
check(wet["suppression_elements"] == 8, f"counts them building-wide: {wet['suppression_elements']}")
stated = ce.sprinkler_basis(m, stated=True)
check(stated["sprinklered"] is True and stated["basis"] == "stated",
      "a caller who states it wins over an empty model")
stated_no = ce.sprinkler_basis(build(sprinklers=4), stated=False)
check(stated_no["sprinklered"] is False and stated_no["basis"] == "stated",
      "a stated False is honoured even against modelled sprinklers (the AHJ may not accept the system)")

print("\n[2] the measurement, on the plate the generator builds")
r = ce.exit_remoteness(m)
check(r["levels_evaluated"] == 2 and r["levels_unevaluated"] == 0,
      f"both storeys measured: {r['levels_evaluated']} / {r['levels_unevaluated']} unevaluated")
lv = r["levels"][0]
check(abs(lv["separation_m"] - 13.97) < 0.02, f"separation 13.97 m (got {lv['separation_m']})")
check(abs(lv["diagonal_m"] - 38.42) < 0.02, f"diagonal 38.42 m (got {lv['diagonal_m']})")
check(abs(lv["required_half_m"] - 19.21) < 0.02, f"1/2 rule 19.21 m (got {lv['required_half_m']})")
check(abs(lv["required_third_m"] - 12.81) < 0.02, f"1/3 rule 12.81 m (got {lv['required_third_m']})")
check(lv["meets_third"] and not lv["meets_half"], "clears the exception, misses the base rule")
check(r["compliant"] is None, f"verdict withheld on an unresolved premise (got {r['compliant']})")
check(r["depends_on_sprinklers"] is True, "and says so in a field a caller can branch on")
check(any("not the base" in f for f in r["flags"]), f"the flag names both sides: {r['flags'][:1]}")

wr = ce.exit_remoteness(build(sprinklers=4))
check(wr["compliant"] is True and wr["depends_on_sprinklers"] is False,
      "with the system modelled the same geometry resolves to a pass")
dry = ce.exit_remoteness(m, sprinklered=False)
check(dry["compliant"] is False, "stated unsprinklered -> the same geometry FAILS")

print("\n[2b] the worst storey is the one the verdict is about")
# Found by re-reading the diff, not by any arm above. `worst` measured slack against the ⅓ exception
# whichever rule governed — and the two orderings genuinely INVERT. Measured across fourteen plates,
# 9 pairs disagree about which is worse depending on the threshold; this arm uses the sharpest:
#
#   14 × 14   half  +0.00   third  +3.30        <- worse under the THIRD rule
#   26 × 16   half  -0.42   third  +4.67        <- worse under the HALF rule, and the only one failing
#
# So an unsprinklered building with one of each is `compliant: False` because 26 × 16 fails, while the
# old `worst` named 14 × 14, **which passes**. *A verdict and the evidence named beside it must be
# about the same storey, or the reader fixes the wrong floor.*
def build_mixed():
    """One storey per plate, so each carries its own diagonal — `build()` makes uniform storeys."""
    import ifcopenshell
    import ifcopenshell.guid

    f = ifcopenshell.file(schema="IFC4")
    ctx = f.create_entity("IfcGeometricRepresentationContext", ContextType="Model",
                          CoordinateSpaceDimension=3, Precision=1e-5)
    f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    f.create_entity("IfcUnitAssignment", Units=[f.by_type("IfcSIUnit")[0]])
    bldg = f.create_entity("IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name="Mixed")

    def place(x, y, z):
        pt = f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y), float(z)))
        return f.create_entity("IfcLocalPlacement",
                               RelativePlacement=f.create_entity("IfcAxis2Placement3D", Location=pt))

    storeys = []
    for i, (pw, pd) in enumerate(((14.0, 14.0), (26.0, 16.0))):
        st = f.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(),
                             Name=f"Level {i + 1} ({pw:.0f}x{pd:.0f})", ObjectPlacement=place(0, 0, i * 3.2))
        storeys.append(st)
        prof = f.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=pw, YDim=pd)
        d = f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        shp = f.create_entity("IfcShapeRepresentation", ContextOfItems=ctx,
                              RepresentationIdentifier="Body", RepresentationType="SweptSolid",
                              Items=[f.create_entity("IfcExtrudedAreaSolid", SweptArea=prof,
                                                     ExtrudedDirection=d, Depth=0.2)])
        kids = [f.create_entity("IfcSlab", GlobalId=ifcopenshell.guid.new(), Name=f"Plate {i + 1}",
                                ObjectPlacement=place(0, 0, i * 3.2),
                                Representation=f.create_entity("IfcProductDefinitionShape",
                                                               Representations=[shp]))]
        for j, (sx, sy) in enumerate(_planned_stairs(pw, pd)[:2]):
            kids.append(f.create_entity("IfcStair", GlobalId=ifcopenshell.guid.new(),
                                        Name=f"Stair {j + 1}", ObjectPlacement=place(sx, sy, i * 3.2)))
        f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                        RelatingStructure=st, RelatedElements=kids)
    f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(),
                    RelatingObject=bldg, RelatedObjects=storeys)
    return f


mx = ce.exit_remoteness(build_mixed(), sprinklered=False)
by = {lv["storey"][:7]: lv for lv in mx["levels"]}
check(len(mx["levels"]) == 2, f"both plates measured ({len(mx['levels'])})")
check(by["Level 1"]["meets_half"] is True and by["Level 2"]["meets_half"] is False,
      "only the 26x16 storey fails the base rule")
check((by["Level 1"]["separation_m"] - by["Level 1"]["required_third_m"])
      < (by["Level 2"]["separation_m"] - by["Level 2"]["required_third_m"]),
      "while the 14x14 storey has the LESS third-slack — the orderings invert")
check(mx["compliant"] is False, "so the building fails")
check(mx["worst"]["meets_half"] is False,
      f"and `worst` names the storey that actually fails: {mx['worst']['storey']}")

# M5: reinstate the fixed-third basis and require the evidence to point at the PASSING storey.
def m5_patch():
    orig = ce.exit_remoteness

    def patched(model, sprinklered=None):
        out = orig(model, sprinklered)
        if out["levels"]:
            out["worst"] = min(out["levels"],
                               key=lambda lv: lv["separation_m"] - lv["required_third_m"])
        return out
    ce.exit_remoteness = patched
    return lambda: setattr(ce, "exit_remoteness", orig)


def m5_probe():
    bad = ce.exit_remoteness(build_mixed(), sprinklered=False)
    # the defect: a FAIL whose named storey passes the rule that produced the failure
    return bad["compliant"] is False and bad["worst"]["meets_half"] is True


print("\n[2c] REVIEW FINDINGS — four defects a reviewing session found in the shipped change")
# Every one of these was in code written hours earlier, and every one is the same family: a test
# broader, narrower or blinder than the question it was standing in for.

# R1. The CLASS cannot answer "is this sprinklered". `IfcFireSuppressionTerminalTypeEnum` is
# BREECHINGINLET, FIREHYDRANT, HOSEREEL, SPRINKLER, SPRINKLERDEFLECTOR, and `edit_mep._FIRE_EQUIPMENT`
# authors four of those five with that class. So a yard hydrant returned `sprinklered: True`, basis
# "modelled", and handed the storey the one-third exception. *Wrong in the UNSAFE direction: a class
# broader than the question is not a conservative approximation of it.*
_hyd = ifcopenshell.file(schema="IFC4")
_hyd.create_entity("IfcFireSuppressionTerminal", GlobalId=ifcopenshell.guid.new(),
                   Name="Yard hydrant", PredefinedType="FIREHYDRANT")
_hb = ce.sprinkler_basis(_hyd)
check(_hb["sprinklered"] is None and _hb["basis"] == "not_modelled",
      f"a hydrant alone is NOT a sprinkler system ({_hb['sprinklered']}, {_hb['basis']})")
check("not sprinklers" in _hb["note"], "and the note names what was found instead")
_spk = ifcopenshell.file(schema="IFC4")
_spk.create_entity("IfcFireSuppressionTerminal", GlobalId=ifcopenshell.guid.new(),
                   Name="Head 1", PredefinedType="SPRINKLER")
_sb = ce.sprinkler_basis(_spk)
check(_sb["sprinklered"] is True and _sb["suppression_elements"] == 1,
      "a SPRINKLER head still counts")
check("substantiate" not in _sb["note"] and "Coverage" in _sb["note"],
      "and the note no longer claims N heads substantiate NFPA-13 coverage")
# the type object, not only the occurrence -- a library-driven model carries the type there
_ty = ifcopenshell.file(schema="IFC4")
_t = _ty.create_entity("IfcFireSuppressionTerminalType", GlobalId=ifcopenshell.guid.new(),
                       Name="Pendent", PredefinedType="SPRINKLER")
_o = _ty.create_entity("IfcFireSuppressionTerminal", GlobalId=ifcopenshell.guid.new(), Name="H")
_ty.create_entity("IfcRelDefinesByType", GlobalId=ifcopenshell.guid.new(),
                  RelatingType=_t, RelatedObjects=[_o])
check(ce.sprinkler_basis(_ty)["sprinklered"] is True,
      "a head typed through IfcRelDefinesByType counts too (get_predefined_type, not .PredefinedType)")

# R2. The 30x30 m "Ground reference" datum was measured as the served plate. GROUND-DATUM marked it
# `ObjectType = "DATUM"` for exactly this reason and this function did not ask.
# Into a TEMP directory, never the working tree. `generate_blank_ifc`'s first argument is
# `out_path`, not a name, so the first draft of this arm wrote a file called
# "EXIT-REMOTE datum probe" into services/api/ and left it there -- *a gate must never write the
# working tree*, which is the lesson PHOTO-WINDOW paid for, relearned here within the hour.
with tempfile.TemporaryDirectory() as _td:
    _blank = ifcopenshell.open(massing.generate_blank_ifc(str(pathlib.Path(_td) / "blank.ifc")))
    _bst = _blank.by_type("IfcBuildingStorey")[0]
    check(ce._storey_extent(_blank, _bst.GlobalId, 1.0) is None,
          "the datum alone gives NO extent -- unmeasured, not a 30 x 30 m plate")
    check(any(ifc_loader.is_datum(x) for x in _blank.by_type("IfcSlab")),
          "and the datum is genuinely present, so the arm above is not vacuous")

# R3. A single exit is not per se a violation. IBC 1006.3.3 / Table 1006.3.4(1) allow one exit from a
# small Group R-2 storey, which is what the product's own walk-up generator draws -- so the check
# failed a building this product tells people to build.
_one = build(24.0, 30.0, stairs=1, levels=3)
_ap = ce.approvability(_one)
_row = next(r for r in _ap["checks"] if r["check"].startswith("Two exits"))
check(_row["status"] == "info",
      f"one stair per storey, no space over 49: info, not fail (got {_row['status']})")
check("1006.3.3" in _row["detail"] or "single-exit" in _row["detail"],
      "and the detail names the allowance the reviewer must confirm")

# R4. The verdict was computed over the MEASURED levels only, so a building with an unmeasured or
# single-exit storey read `compliant: True` and rendered green. This is the subset-verdict shape
# `test_verdict_coverage.py` exists to catch -- and could not see, because it matches a dict value of
# the form `bool(A) and (all(...) | not B)` and this verdict is built in an if/elif chain.
_mixed = build(24.0, 30.0, stairs=2, levels=2, sprinklers=4)   # measured + compliant
_extra = _mixed.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="Level 9")
_stair9 = _mixed.create_entity("IfcStair", GlobalId=ifcopenshell.guid.new(), Name="Lone stair")
_mixed.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                     RelatingStructure=_extra, RelatedElements=[_stair9])
_mx = ce.exit_remoteness(_mixed, sprinklered=True)
check(_mx["levels_evaluated"] >= 1 and _mx["levels_unevaluated"] >= 1,
      f"the fixture has both ({_mx['levels_evaluated']} measured, {_mx['levels_unevaluated']} not)")
check(all(lv["meets_third"] for lv in _mx["levels"]),
      "and every MEASURED storey passes, so the old code returned True")
check(_mx["compliant"] is None,
      f"yet the building verdict is withheld, not True (got {_mx['compliant']})")
check(_mx["covers_all_storeys"] is False, "and the coverage claim is published beside it")
# a MEASURED failure still survives as False -- the degrade is to None, never away from a finding
_fail = ce.exit_remoteness(build(24.0, 30.0, stairs=2, levels=1), sprinklered=False)
check(_fail["compliant"] is False and _fail["covers_all_storeys"] is True,
      "a fully measured failure is still False")

print("\n[3] refusals are refusals")
one = ce.exit_remoteness(build(stairs=1))
check(one["levels_evaluated"] == 0 and one["levels_unevaluated"] == 2, "one stair -> nothing to measure")
check(all(u["reason"] == "one_exit" for u in one["unevaluated"]), "and the reason is named")
check(one["compliant"] is not True, f"a single-exit building is never compliant (got {one['compliant']})")
flat = ce.exit_remoteness(build(slab_profile=False))
check(flat["levels_unevaluated"] == 2 and all(u["reason"] == "no_extent" for u in flat["unevaluated"]),
      "no readable footprint -> no_extent, refused rather than scored")
check(flat["compliant"] is not True, "and not reported as a pass")

print("\n[4] the screen predicts the building, not a rule of thumb")
for pw, pd in ((24, 30), (26, 16), (30, 30), (40, 17)):
    sep, basis = TF._modelled_separation(pw, pd)
    mm = ce.exit_remoteness(build(plate_w=pw, plate_d=pd))
    check(basis == "modelled layout", f"{pw}x{pd}: derived from plan_floor, not a heuristic")
    check(abs(sep - mm["levels"][0]["separation_m"]) < 0.02,
          f"{pw}x{pd}: screen {sep:.2f} m == model {mm['levels'][0]['separation_m']:.2f} m")
    eg = TF.egress(pw, pd, n_stairs=2, sprinklered=False)
    check(abs(eg["exit_separation_m"] - mm["levels"][0]["separation_m"]) < 0.02,
          f"{pw}x{pd}: and the published metric agrees too")
old = 26 * 0.8
check(old >= math.hypot(26, 16) / 2 > TF._modelled_separation(26, 16)[0],
      "the retired heuristic passed 26x16 where the modelled layout fails it")

print("\n[5] the doors are tri-state (static — a default here restores the shipped defect)")
src = pathlib.Path("src/aec_api/routers/codecheck.py").read_text(encoding="utf-8")
for route in ("code_analysis", "permit_readiness"):
    sig = re.search(rf"def {route}\((?:[^)]|\n)*?\)", src)
    check(sig is not None and "sprinklered: bool | None = None" in sig.group(0),
          f"{route}: sprinklered is `bool | None = None`")
    check(sig is not None and "sprinklered: bool = False" not in sig.group(0),
          f"{route}: no silent False default")
eng = pathlib.Path("src/aec_api/codecheck_egress.py").read_text(encoding="utf-8")
check("sprinklered: bool | None = None" in eng, "the engine takes the premise as tri-state too")
pc = pathlib.Path("src/aec_api/permit_check.py").read_text(encoding="utf-8")
check("sprinklered: bool | None = None" in pc, "and so does permit_check.readiness")

print("\n[5b] every door FORWARDS the premise it accepts")
# Found by reading the call sites after wiring the signatures, not by any arm above: `readiness`
# took `sprinklered` and called `egress_from_model(model)` with no argument, so one report's egress
# half resolved the premise from the model while its code-analysis half used the caller's. *A
# parameter a function accepts and does not pass on is worse than one it does not accept, because the
# caller reasonably believes it arrived.* Behavioural first — the engine must honour it — then static,
# because a dropped argument is invisible to any probe that only calls the engine directly.
fm_dry = ce.egress_from_model(build(), sprinklered=False)
fm_wet = ce.egress_from_model(build(), sprinklered=True)
check(fm_dry["exit_separation"]["compliant"] is False, "egress_from_model honours a stated False")
check(fm_wet["exit_separation"]["compliant"] is True, "and a stated True")
check(fm_dry["exit_separation"]["compliant"] != ce.egress_from_model(build())["exit_separation"]["compliant"],
      "and an unstated call differs from both — so a dropped argument CHANGES the answer")
for f, where in ((pc, "permit_check.readiness"), (src, "routers/codecheck.py")):
    calls = [ln for ln in f.splitlines() if "egress_from_model(" in ln and "def " not in ln]
    check(bool(calls), f"{where}: found its egress_from_model call(s)")
pc_calls = "\n".join(ln for ln in pc.splitlines() if "egress_from_model(" in ln)
check("sprinklered=sprinklered" in pc_calls,
      f"permit_check forwards the premise it accepts: {pc_calls.strip()}")

print("\n[6] the analysis carries the premise and the measurement")
ca = ce.code_analysis(m)
check(ca["sprinklered"] is None and ca["sprinkler_basis"] == "not_modelled",
      "unasked and unmodelled surfaces as null + a basis, not as 'no'")
check("unresolved" in ca["allowable"]["sprinkler_increase"],
      f"the area increase says unresolved, not 'not applied': {ca['allowable']['sprinkler_increase']}")
check(ca["allowable"]["sprinkler_increase"] != "not applied",
      "because 'not applied' is a decision and nobody made one")
check(ca["exit_separation"]["levels_evaluated"] == 2, "and the remoteness travels with it")
caw = ce.code_analysis(build(sprinklers=4))
check(caw["sprinklered"] is True and caw["allowable"]["sprinkler_increase"] == "eligible",
      "a modelled system makes the increase eligible without anyone typing it")
cad = ce.code_analysis(m, sprinklered=False)
check(cad["allowable"]["sprinkler_increase"] == "not applied",
      "a STATED no is still 'not applied' — the distinction is unasked vs answered")

ap = ce.approvability(m)
rem = [c for c in ap["checks"] if c["citation"] == "IBC 1007.1.1"]
check(len(rem) == 1 and rem[0]["status"] == "info",
      f"approvability carries a remoteness check, withheld not passed: {[c['status'] for c in rem]}")
two = [c for c in ap["checks"] if "Two exits" in c["check"]][0]
check("isn't modeled" not in two["detail"] and "not modeled" not in two["detail"],
      f"and no longer claims the exit count is absent: {two['detail'][:70]}")
check("stair" in two["detail"], "it reports the stairs it found")   # see the approvability fix below
ap1 = ce.approvability(build(stairs=1))
two1 = [c for c in ap1["checks"] if "Two exits" in c["check"]][0]
# CHANGED BY R3 below, deliberately, and left here pointing at the new behaviour rather than
# deleted: this arm asserted `fail`, which made the product's own walk-up generator fail its own
# code check. IBC 1006.3.3 allows a single exit from a small Group R-2 storey. The row is `info`
# and keeps `fail` for the case the model can demonstrate (one stair AND a space over 49).
check(two1["status"] == "info", "a one-stair storey asks for the single-exit allowance to be "
                                "confirmed, rather than failing outright")

print("\n[7] MUTATIONS — each must red an arm above, or the arm is decoration")


def applied(label, patch, probe):
    """Apply a mutation, run `probe` against the mutated engine, restore, and require it caught.

    `probe` returns True when it SAW the defect. A mutation whose probe comes back False has not
    been proved to apply, and an arm that survives its own mutation is decoration — so the label
    states what must have changed, not merely that something did.
    """
    undo = patch()
    try:
        saw = probe()
    finally:
        undo()
    check(saw, label)


def m1_patch():
    orig = ce.sprinkler_basis

    def patched(model, stated=None):
        out = orig(model, stated)
        if out["sprinklered"] is None:
            out["sprinklered"] = False        # "not drawn" read as "not installed"
        return out
    ce.sprinkler_basis = patched
    return lambda: setattr(ce, "sprinkler_basis", orig)


def m1_probe():
    if ce.sprinkler_basis(build())["sprinklered"] is not False:
        return False                          # the mutation did not take — prove nothing
    bad = ce.exit_remoteness(build())
    # Arm 1 and arm 2 both red: the premise decides the verdict, so a False here is not a softer
    # answer than None, it is the OPPOSITE answer with no flag saying the question was open.
    return bad["compliant"] is False and not bad["depends_on_sprinklers"]


applied("M1: unmodelled read as False flips the verdict to a bare FAIL and drops the flag",
        m1_patch, m1_probe)


def m2_patch():
    orig = ce.exit_remoteness

    def patched(model, sprinklered=None):
        out = orig(model, sprinklered)
        # The "just answer it" change: take the sprinklered reading as the verdict.
        out["compliant"] = bool(out["worst"] and out["worst"]["meets_third"])
        out["depends_on_sprinklers"] = False
        return out
    ce.exit_remoteness = patched
    return lambda: setattr(ce, "exit_remoteness", orig)


def m2_probe():
    bad = ce.exit_remoteness(build())
    if bad["compliant"] is not True:
        return False
    # and it propagates: approvability now PASSES a rule whose premise nobody resolved
    ap_bad = ce.approvability(build())
    rem_bad = [c for c in ap_bad["checks"] if c["citation"] == "IBC 1007.1.1"]
    return len(rem_bad) == 1 and rem_bad[0]["status"] == "pass"


applied("M2: collapsing the tri-state reports True on this model and turns the approvability row "
        "from withheld into a PASS", m2_patch, m2_probe)

applied("M5: a fixed one-third slack basis names a PASSING storey beside a failing verdict",
        m5_patch, m5_probe)

orig_extent = ce._storey_extent


def origins_only(model, storey_guid, scale):
    """The pre-fix body: min/max of slab PLACEMENT origins."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up
    xs, ys = [], []
    for el in model.by_type("IfcSlab"):
        st = ue.get_container(el)
        if st is None or getattr(st, "GlobalId", None) != storey_guid:
            continue
        try:
            mtx = up.get_local_placement(el.ObjectPlacement)
        except Exception:
            continue
        xs.append(mtx[0][3] * scale)
        ys.append(mtx[1][3] * scale)
    if not xs:
        return None
    return max(xs) - min(xs), max(ys) - min(ys)


ce._storey_extent = origins_only
try:
    broke = ce.exit_remoteness(build())
finally:
    ce._storey_extent = orig_extent
check(broke["levels_evaluated"] == 0 and all(u["reason"] == "no_extent" for u in broke["unevaluated"]),
      "M3 applies: origins-only gives a bounding box over one point -> every storey no_extent")
check(broke["compliant"] is not True,
      "M3 fails CLOSED — which is why this bug survived a run and had to be caught by reading")

dead = ce.exit_remoteness(build(stairs=1))
check(dead["levels"] == [] and dead["unevaluated"],
      "M4 baseline: refusals live in `unevaluated`, never in `levels` — folding them in would make "
      "a single-exit building indistinguishable from a measured pass")

print("\n[8] the retired assumption, reinstated, must disagree with the model")
for pw, pd in ((26, 16), (30, 30)):
    heuristic = pw * 0.8
    modelled, _ = TF._modelled_separation(pw, pd)
    req = math.hypot(pw, pd) / 2
    check(heuristic >= req > modelled,
          f"{pw}x{pd}: plate_w*0.8 = {heuristic:.2f} passes {req:.2f}, built {modelled:.2f} does not")

print()
if FAILED:
    print(f"FAIL — {len(FAILED)} assertion(s):")
    for f in FAILED:
        print("   -", f)
    raise SystemExit(1)
print("EXIT-REMOTE: all checks passed")

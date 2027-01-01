"""GROUND-DATUM -- is the blank model's ground-reference plane kept out of the building?

`generate_blank_ifc` authors a single thin `IfcSlab` named "Ground reference" so the viewer has
something to place geometry on. It is a DRAWING DATUM, not built work, and to every reader in this
tree it was an ordinary slab. Measured on a blank 2-storey project before the fix:

    physical_elements : [('IfcSlab', 'Ground reference', None)]
    qto.measure       : 45.0 m3 of concrete, 900.0 m2 of slab, 1 element  -- before anybody drew
    envelope_areas    : roof=900.0  floor=900.0  footprint=900.0

and COBie handed the owner a Component row for "Ground reference" awaiting a serial number and a
warranty date. The consequential number is the one nobody would question: on a REAL 10x8 m room,
two storeys, walls and a drawn slab, the same session measured

    shipped : conditioned=1800.0  ground_floor=900.0  roof=900.0  eui=53.1
    fixed   : conditioned= 160.0  ground_floor= 80.0  roof= 80.0  eui=66.4

-- 11.25x the floor area, and an EUI **20% better than the truth**. *A wrong input that flatters the
answer is the kind nobody reports.*

Three lessons are frozen here as checks rather than prose.

**(1) The marker has to say what the thing is FOR, and no existing field said that.**
`PredefinedType` cannot carry it: BASESLAB is also the right type for a real slab-on-grade, so a rule
keyed on it would exclude real ground floors. `ObjectType` is free text in IFC4 and is already used
that way one file over, where `envelope_areas` reads FOUNDATIONWALL and ROOFDECK off it.

**(2) Two readers of the same model reach it by different doors.** `physical_elements` is the shared
list seven consumers use -- and `energy.envelope_areas` walks the geometry iterator directly, so
filtering the list fixed the takeoff, COBie, the schedule, LOD and the digest, and left the energy
screen reporting the same 900 m2 twice. The fix is in BOTH places and both are mutation-proved here;
a fix at one door is invisible to the other.

**(3) Removing a wrong input does not give you a right answer -- it gives you an honest absence.**
With the datum excluded, a model with walls and no slab honestly has no conditioned floor area, and
`eui = total / area` returns **0.0**, which reads as a perfect building. The datum had been MASKING
that: it supplied a bogus 900 m2 footprint and the number looked plausible. So the fix is not the
exclusion alone -- it is the exclusion plus the `basis` block that says the figure cannot be read,
plus a consumer that consults it. *An absence needs saying out loud, or the next reader fills it in.*

Mutations are applied **in memory**, never by writing the tree: `run_tests.py` runs suites
concurrently against one working copy, and a gate that patches source on disk fails as the very
thing it guards (START-SHOP-DEAD, 2026-12-31 -- measured at 2 of 3 concurrent copies failing).
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile

import ifcopenshell

sys.path.insert(0, str(pathlib.Path(__file__).parent / "src"))

from aec_data import energy, ifc_loader, massing, qto  # noqa: E402

FAILURES: list[str] = []
MASSING = pathlib.Path(ifc_loader.__file__).parent / "massing.py"


def check(label: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'} {label}" + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)
    return ok


def blank(storeys: int = 2, height: float = 3.0) -> ifcopenshell.file:
    p = pathlib.Path(tempfile.mkdtemp()) / "blank.ifc"
    massing.generate_blank_ifc(str(p), storeys=storeys, storey_height=height)
    return ifcopenshell.open(str(p))


def room(storeys: int = 2) -> ifcopenshell.file:
    """A real 10x8 m room: four walls and a slab the user drew, on a blank model's datum."""
    from aec_data import edit_struct
    p = pathlib.Path(tempfile.mkdtemp()) / "room.ifc"
    massing.generate_blank_ifc(str(p), storeys=storeys, storey_height=3.0)
    m = ifcopenshell.open(str(p))
    pts = [(0, 0), (10, 0), (10, 8), (0, 8)]
    for i in range(4):
        edit_struct.add_wall(m, pts[i], pts[(i + 1) % 4], height=3.0)
    edit_struct.add_slab(m, pts)
    m.write(str(p))
    return ifcopenshell.open(str(p))


def datum_of(f: ifcopenshell.file):
    for el in f.by_type("IfcSlab"):
        if (getattr(el, "Name", None) or "") == "Ground reference":
            return el
    return None


# ---- (1) the marker is authored, and it is ObjectType rather than a type code
d = datum_of(blank())
check("the blank model's datum carries the DATUM marker at creation",
      d is not None and (getattr(d, "ObjectType", None) or "") == ifc_loader.DATUM_OBJECT_TYPE,
      f"ObjectType={getattr(d, 'ObjectType', None)!r}")
check("PredefinedType is NOT what marks it -- BASESLAB is a real slab-on-grade too",
      getattr(d, "PredefinedType", None) == "BASESLAB" and ifc_loader.DATUM_OBJECT_TYPE != "BASESLAB")
check("is_datum recognises it", ifc_loader.is_datum(d))

# ---- (2) door one: the shared element list
f = blank()
els = list(ifc_loader.physical_elements(f))
check("a blank project has NO physical elements", els == [], f"got {[e.is_a() for e in els]}")

q = qto.measure(f)
check("the takeoff measures nothing on a blank project", q.get("measured") == 0, f"measured={q.get('measured')}")

# ---- (3) door two: the geometry iterator the energy model walks
a = energy.envelope_areas(f)
check("the envelope counts no roof", a.roof == 0.0, f"roof={a.roof}")
check("the envelope counts no ground floor", a.floor == 0.0, f"floor={a.floor}")
check("the datum is counted as a datum, not as 'outside the envelope'", a.datums == 1, f"datums={a.datums}")
check("geometry WAS read -- the zeros are a measurement, not a failure", a.measured is True)

# ---- (4) a real building is untouched, and the arithmetic is the honest one
r = energy.analyze(room())
ar = r["areas_m2"]
check("a real 10x8 m room on 2 storeys is 160 m2 conditioned, not 1,800",
      ar["conditioned_floor_area"] == 160.0, f"got {ar['conditioned_floor_area']}")
check("its ground floor is the 80 m2 slab, not the 900 m2 datum", ar["ground_floor"] == 80.0)
check("its EUI is readable", r["basis"]["eui_meaningful"] is True and r["eui_kwh_m2_yr"] > 0)
check("and the basis names how the area was reached",
      r["basis"]["floor_area_from"] == "footprint x storeys" and r["basis"]["datums_excluded"] == 1)

# ---- (5) the honest absence: an EUI of 0.0 must not read as a building
rb = energy.analyze(f)
check("a blank project's EUI is flagged unreadable, not reported as 0",
      rb["eui_kwh_m2_yr"] == 0.0 and rb["basis"]["eui_meaningful"] is False)
note = rb["basis"]["note"]
check("and the note says why, in words, not as a flag",
      "NOT because the building performs well" in note and "no denominator" in note.lower(),
      note[:90])


def walls_only() -> ifcopenshell.file:
    """Walls and no slab -- the case the datum used to hide by lending it a 900 m2 footprint."""
    from aec_data import edit_struct
    p = pathlib.Path(tempfile.mkdtemp()) / "walls.ifc"
    massing.generate_blank_ifc(str(p), storeys=2, storey_height=3.0)
    m = ifcopenshell.open(str(p))
    pts = [(0, 0), (10, 0), (10, 8), (0, 8)]
    for i in range(4):
        edit_struct.add_wall(m, pts[i], pts[(i + 1) % 4], height=3.0)
    m.write(str(p))
    return ifcopenshell.open(str(p))


rw = energy.analyze(walls_only())
check("a walls-but-no-slab model is told what is missing, not handed a zero",
      rw["basis"]["eui_meaningful"] is False
      and "draw the floor slab" in rw["basis"]["note"]
      and rw["basis"]["has_walls"] is True,
      rw["basis"]["note"][:110])

# ---- the mutations. Each one alone passes a tree the others would red, so each is applied alone.
#
# Patching a FUNCTION rather than rewriting source is deliberate: `physical_elements` resolves
# `is_datum` from its module globals at call time and `energy` binds its own name at import, so the
# two doors can be mutated INDEPENDENTLY -- which is the only way to show that neither exclusion is
# carrying the other. The marker mutation needs the source, and that is exec'd into a throwaway
# module, never written to disk.


def patched(module, name, value, probe):
    original = getattr(module, name)
    try:
        setattr(module, name, value)
        return probe()
    finally:
        setattr(module, name, original)


# M1 -- door one's exclusion deleted: the datum comes back as the building's only element.
got = patched(ifc_loader, "is_datum", lambda el: False,
              lambda: [e.is_a() for e in ifc_loader.physical_elements(blank())])
check("M1 without the physical_elements exclusion, a blank project has an element again",
      got == ["IfcSlab"], f"expected ['IfcSlab'], got {got}")

# M2 -- door two's exclusion deleted: the envelope double-counts the same plane.
got = patched(energy, "is_datum", lambda el: False,
              lambda: energy.envelope_areas(blank()))
check("M2 without the envelope exclusion, the datum is BOTH roof and ground floor",
      got.roof == 900.0 and got.floor == 900.0 and got.datums == 0,
      f"roof={got.roof} floor={got.floor} datums={got.datums}")
check("M2 and that is the 1,800 m2 a real room used to report",
      patched(energy, "is_datum", lambda el: False,
              lambda: energy.analyze(room())["areas_m2"]["conditioned_floor_area"]) == 1800.0)

# M3 -- the legacy signature deleted: a model authored BEFORE the marker existed goes unrecognised.
#      This is the arm that proves the legacy branch is load-bearing rather than decorative: strip
#      the marker from an authored file (what every blank model on disk today looks like) and only
#      the three-part signature can still see it.
legacy = blank()
datum_of(legacy).ObjectType = None
check("M3 a datum authored before the marker is still recognised by its signature",
      ifc_loader.is_datum(datum_of(legacy)) and list(ifc_loader.physical_elements(legacy)) == [])
marker_only = (lambda el: el is not None
               and (getattr(el, "ObjectType", None) or "").strip().upper() == ifc_loader.DATUM_OBJECT_TYPE)
got = patched(ifc_loader, "is_datum", marker_only,
              lambda: [e.is_a() for e in ifc_loader.physical_elements(legacy)])
check("M3 without the legacy signature, that same file leaks the datum",
      got == ["IfcSlab"], f"expected ['IfcSlab'], got {got}")

# M4 -- the marker line deleted from generate_blank_ifc. Exec'd in memory; the tree is asserted
#      untouched afterwards, because that assertion is the one this file owes START-SHOP-DEAD.
original = MASSING.read_text()
LINE = "    slab.ObjectType = ifc_loader.DATUM_OBJECT_TYPE\n"
if check("M4 the mutation target is present in massing.py", LINE in original,
         "the marker line was renamed -- this mutation proves nothing until it is re-aimed"):
    spec = importlib.util.spec_from_loader("aec_data._gd_mutant", loader=None, origin=str(MASSING))
    mod = importlib.util.module_from_spec(spec)
    mod.__file__, mod.__package__ = str(MASSING), "aec_data"
    sys.modules["aec_data._gd_mutant"] = mod
    try:
        exec(compile(original.replace(LINE, "", 1), str(MASSING), "exec"), mod.__dict__)  # noqa: S102
        mp = pathlib.Path(tempfile.mkdtemp()) / "m.ifc"
        mod.generate_blank_ifc(str(mp), storeys=2, storey_height=3.0)
        md = datum_of(ifcopenshell.open(str(mp)))
        check("M4 without the marker line, the authored datum carries no marker",
              (getattr(md, "ObjectType", None) or "") != ifc_loader.DATUM_OBJECT_TYPE,
              f"ObjectType={getattr(md, 'ObjectType', None)!r}")
    finally:
        sys.modules.pop("aec_data._gd_mutant", None)
check("M4 -- the working tree was never written to", MASSING.read_text() == original,
      f"{MASSING} was modified; this gate must not touch the tree")

print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} check(s): " + "; ".join(FAILURES))
    raise SystemExit(1)
print("GROUND-DATUM OK -- the datum is excluded at BOTH doors, a real building is unaffected, "
      "and an envelope nobody could measure says so instead of reporting a zero.")

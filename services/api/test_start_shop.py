"""START-SHOP-DEAD — the street-level shop could not be ordered from the start page, ever.

GROUND-USE built the engine: `plan_ground` lays out a shop, cafe or office on the ground storey,
`ground_layout.problem` refuses a frontage too narrow for one, and `_structure` raises a readable 422
when the building is too short to hold a shop and apartments both. All of that works.

`quickstart.options` is the door — `/start/options` passes `ground_use` straight to it — and with a
shop asked for it answered **0 of 8 lots**: a 422 on three and a 500 on five, while the SAME lots with
no shop each returned three buildings. Two unrelated causes, in two services:

1. **One refused shape refused the whole request.** `_shapes` always offers a short scheme first; on a
   30x30 m lot at FAR 3 that is a 2-storey building under a 6.21 m height limit. A shop needs a 4.3 m
   ground storey, leaving 1.91 m -- less than one apartment floor -- so `_structure` rightly refuses
   THAT SHAPE. The refusal came straight out of `options()`, so the caller was told "a shop at street
   level needs at least two floors" about a building they had asked to be seven storeys tall. *The
   engine was right and the caller turned a shape's refusal into the request's refusal.*
   `_candidate` already dropped a refused shape when `body.steel` -- "too much for the steel sections
   there are" -- so the author knew the case existed and scoped the handling to one cause of it.

2. **The drain stacks had nowhere to land.** `systems_layout.design` walks the floors top-down and
   ties each falling stack to the nearest wet fixture on the floor below. A street-level shop means
   `homes[0]` is EMPTY while every floor above holds apartments, so `min(here, ...)` over an empty
   list raised `ValueError` -- a 500, from a function whose refusals are otherwise careful 422s. The
   repair is what a plumber does: the stack drops straight through the shop's ceiling in a chase and
   ties into nothing, because there is nothing on that floor to tie into.

**Why nothing caught it.** `apps/web/src/start/start.test.ts` has a fixture carrying
`ground_use: "retail", commercial_sf: 3278, commercial_rent_year: 124_549` -- so the client renders
the shop correctly against input the server has never once produced. *A test that supplies its own
input cannot discover that nothing upstream supplies it*, which is the same shape as CLASH-TRUNC: the
guard was sound and the evidence handed to it was not.

Both fixes are proved by reinstating the defect in the shipped source and watching this file red.
Either alone leaves the feature dead, so both mutations are run.
"""
import importlib
import os
import pathlib
import sys

os.environ["DATABASE_URL"] = "sqlite:///./test_start_shop.db"
sys.path.insert(0, "src")
sys.path.insert(0, "../data/src")

from fastapi import HTTPException  # noqa: E402

FAILED: list[str] = []

LOTS = [(30, 30, 3.0, 25.0), (30, 30, 2.0, 20.0), (20, 40, 4.0, 30.0), (40, 40, 3.0, 28.0),
        (25, 35, 2.5, 22.0), (30, 30, 5.0, 40.0), (50, 50, 6.0, 45.0), (18, 30, 3.5, 24.0)]
BASE = {"coverage_max": 0.6, "front_setback": 0.0, "rear_setback": 0.0, "side_setback": 0.0,
        "land_cost": 2_000_000, "hard_cost_psf": 300, "exit_cap": 0.055, "floor_to_floor": 3.1}

QUICKSTART = pathlib.Path("src/aec_api/quickstart.py")
SYSTEMS = pathlib.Path("../data/src/aec_data/systems_layout.py")


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        print(f"       {detail}")
        FAILED.append(label)


def sweep(shop: bool) -> tuple[int, list[str]]:
    """How many of the eight lots are served, and how the rest failed."""
    from aec_api import quickstart as Q
    want = {"units": True, **({"ground_use": "retail"} if shop else {})}
    served, how = 0, []
    for w, d, far, hl in LOTS:
        lot = {**BASE, "lot_width": float(w), "lot_depth": float(d), "far": far, "height_limit": hl}
        try:
            opts = Q.options(lot, want, 3.5)
        except HTTPException as e:
            how.append(f"{w}x{d}: 422 {str(e.detail)[:40]}")
            continue
        except Exception as e:  # noqa: BLE001
            how.append(f"{w}x{d}: {type(e).__name__} (a 500)")
            continue
        if opts:
            served += 1
        else:
            how.append(f"{w}x{d}: no options, no reason")
    return served, how


def reload_all() -> None:
    for name in [m for m in list(sys.modules) if m.startswith(("aec_api", "aec_data"))]:
        sys.modules.pop(name, None)
    importlib.invalidate_caches()


# ------------------------------------------------------------------ the door works, on every lot
served, how = sweep(shop=True)
check("(1) every one of the 8 lots is served WITH a street-level shop",
      served == len(LOTS), f"{served}/{len(LOTS)} served; failures: {how}")

served_plain, how_plain = sweep(shop=False)
check("(1) ...and the no-shop path is unchanged, so the fix did not buy this with a regression",
      served_plain == len(LOTS), f"{served_plain}/{len(LOTS)} served; failures: {how_plain}")

from aec_api import quickstart as Q  # noqa: E402

lot = {**BASE, "lot_width": 30.0, "lot_depth": 30.0, "far": 3.0, "height_limit": 25.0}
opts = Q.options(lot, {"units": True, "ground_use": "retail"}, 3.5)
check("(2) each option actually carries the shop, with an area and a rent",
      bool(opts) and all((o.get("commercial_sf") or 0) > 0 and o.get("ground_use") == "retail"
                         for o in opts),
      f"{[(o.get('ground_use'), o.get('commercial_sf')) for o in opts]}")

check("(2) ...and the ground storey is taller than a residential one, which is why it was refused",
      bool(opts) and all((o.get("ground_floor_height_m") or 0) > lot["floor_to_floor"] for o in opts),
      f"{[o.get('ground_floor_height_m') for o in opts]} vs f2f {lot['floor_to_floor']}")

# A shop a lot genuinely cannot hold must still say WHY. Returning [] here would trade a wrong
# refusal for a silent one, which is the trade this repository keeps finding.
try:
    Q.options({**BASE, "lot_width": 30.0, "lot_depth": 30.0, "far": 3.0, "height_limit": 5.0,
               "floor_to_floor": 3.1}, {"units": True, "ground_use": "retail"}, 3.5)
    check("(3) a lot too short for ANY shop scheme reports why, rather than an empty list",
          False, "no refusal raised at all")
except HTTPException as e:
    check("(3) a lot too short for ANY shop scheme reports why, rather than an empty list",
          "shop" in str(e.detail).lower() or "floor" in str(e.detail).lower(), f"422 said: {e.detail}")
except Exception as e:  # noqa: BLE001
    check("(3) a lot too short for ANY shop scheme reports why, rather than an empty list",
          False, f"{type(e).__name__}: {e} -- a 500, not a reason")


# -------------------------------------------- (5) the card says WHERE the shop's rent came from
# The option prints "Rent a year from the shop" as a figure. `commercial_basis.note` has carried the
# basis since GROUND-SILENT -- but in m2, on a field the start page does not read. *A basis stated
# in a field no consumer reads, in a unit the screen does not use, is a basis nobody has been told.*
shop_opts = Q.options(lot, {"units": True, "ground_use": "retail"}, 3.5)
shop_note = [n for n in shop_opts[0]["notes"] if "Shop rent" in n]
check("(5) the option's notes say the shop rent's rate and that it is let from day one",
      len(shop_note) == 1 and "sq ft a year" in shop_note[0] and "from the day it opens" in shop_note[0],
      f"notes were: {shop_opts[0]['notes']}")
check("(5) ...and it names the assumption a lease would contradict, not just the rate",
      bool(shop_note) and "rent-free" in shop_note[0] and "empty months" in shop_note[0],
      f"note: {shop_note[0] if shop_note else None}")

# The arm that matters: the rate must be READ, not written into the sentence. A hardcoded "$38"
# passes every check above and is wrong for every caller who sets a rate -- which is the whole
# point of telling them it is a default they can change.
at55 = Q.options({**lot, "rent_psf_year": 55.0}, {"units": True, "ground_use": "retail"}, 3.5)
note55 = [n for n in at55[0]["notes"] if "Shop rent" in n]
check("(5) the rate in the sentence is the caller's, not a literal 38 baked into the string",
      bool(note55) and "$55" in note55[0] and "$38" not in note55[0],
      f"at $55/sf the note said: {note55[0] if note55 else None}")
# ...and the figure it explains must move with it, or the sentence explains the wrong number.
check("(5) ...and the rent figure itself tracks the rate the note quotes",
      at55[0]["commercial_rent_year"] > shop_opts[0]["commercial_rent_year"],
      f"$55/sf gave {at55[0]['commercial_rent_year']} vs $38/sf {shop_opts[0]['commercial_rent_year']}")

# ------------------------------------------------- (6) the sentence, the rate box and the package
def said(t):
    b = Q.read_brief(t)
    return b["ground_use"], b["not_drawn"]


for text, want in {
    "30 apartments over a shop": ("retail", []),
    "20 apartments over a coffee shop": ("cafe", []),
    "20 apartments over a cafe space": ("cafe", []),
    "20 apartments over a retail coffee shop": ("cafe", []),
    "20 apartments over retail and a cafe": ("cafe", ["a shop as well"]),
    "20 apartments over a grocery store": ("retail", []),
    # one street level is planned for one use, so the other is said back instead of vanishing
    "a shop and a cafe under 20 apartments": ("cafe", ["a shop as well"]),
    "20 apartments over shops and offices, with parking": ("retail", ["offices as well", "parking"]),
    # named, and not asked for
    "20 apartments with a home office in each": ("", []),
    "20 apartments, no shop": ("", []),
    "20 apartments without any retail": ("", []),
    "20 apartments near the shops": ("", []),
    "20 apartments near the shops, over a shop": ("retail", []),
}.items():
    check(f"(6) {text!r}", said(text) == want, f"got {said(text)}, want {want}")

from aec_api.routers.generate import MassingIn  # noqa: E402
from aec_api.routers.start import StartIn, _worked_out  # noqa: E402

ask = {"lot_width": 30, "lot_depth": 30, "far": 3.0, "coverage_max": 0.6, "front_setback": 0, "rear_setback": 9,
       "side_setback": 0, "land_cost": 2_000_000, "hard_cost_psf": 300, "rent_psf_month": 3.5, "exit_cap": 0.055,
       "ground_use": "cafe"}
page38, page60 = _worked_out(StartIn(**ask))[0], _worked_out(StartIn(**ask, rent_psf_year=60))[0]
check("(6) the rate typed on the page reaches the rent through the route",
      abs(page60["commercial_rent_year"] / page38["commercial_rent_year"] - 60 / 38) < 0.001,
      f"{page38['commercial_rent_year']} -> {page60['commercial_rent_year']}")
check("(6) the note names the use that was asked for", any(n.startswith("Cafe rent is $60 a sq ft") for n in page60["notes"]),
      f"{page60['notes']}")

import io  # noqa: E402
import zipfile  # noqa: E402

from openpyxl import load_workbook  # noqa: E402

with zipfile.ZipFile(io.BytesIO(Q.package(MassingIn(**page60["request"]), "Corner", True))) as z:
    book = load_workbook(io.BytesIO(z.read(next(n for n in z.namelist() if n.endswith(".xlsx")))))
    words = " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith((".txt", ".md", ".csv")))
    names = z.namelist()
    import tempfile

    import ifcopenshell
    with tempfile.TemporaryDirectory() as tmp:
        z.extract("model.ifc", tmp)
        model = ifcopenshell.open(os.path.join(tmp, "model.ifc"))
    sheets = z.read("drawings.pdf")
rates = {r[0].value: r[1].value for r in book["Assumptions"].iter_rows(max_col=2)}
check("(6) the workbook lists the street-level rate among its assumptions",
      rates.get("Street-level rent per sq ft a year") == 60, f"{rates}")
check("(6) the package carries the note the page showed", "Cafe rent is $60 a sq ft" in words, f"not in any text file of {names}")

check("(6) the package says the shop has no services of its own yet", "The cafe has no pipes" in words, "not said")
check("(6) the package has drawings in it", sheets[:4] == b"%PDF", str(sheets[:8]))

# ------------------------------------------------- (7) everything over the shop sits on the shop's height
# The ground storey is 4.3 m and the rest 3.1 m. The storeys knew, and the roof, the pipes, the steel, the crane
# and the ladder did not: each was laid out at floors * 3.1, 1.2 m into the floor below.
import ifcopenshell.util.placement as place  # noqa: E402

floors, f2f, low = page60["floors"], 3.1, 4.3
top = low + (floors - 1) * f2f
levels = sorted(s.Elevation for s in model.by_type("IfcBuildingStorey"))
check("(7) the storeys stand on the taller ground floor", all(abs(z - (low + i * f2f)) < 1e-6 for i, z in enumerate(levels[1:])), str(levels))


def heights(name):
    return [place.get_local_placement(e.ObjectPlacement)[2][3] for e in model.by_type(name)]


check("(7) the roof is over the top floor, not through it", min(heights("IfcRoof")) >= top - 0.01, f"{min(heights('IfcRoof'))} under {top}")
beds = [h - max(z for z in levels if z <= h + 1e-6) for h in heights("IfcFireSuppressionTerminal")]
check("(7) every sprinkler hangs near the ceiling of the floor it is on",
      all(d > 2.5 for d in beds), f"lowest is {min(beds):.2f} m over its floor")

for steel in (False, True):
    b = MassingIn(**_worked_out(StartIn(**ask, steel=steel))[0]["request"])
    m, plans, _ = Q.designed(b)
    n, high = m["floors"], low + (m["floors"] - 1) * f2f
    runs = m["systems"]["runs"]
    stray = [r for r in runs if r["kind"] != "drain" and r["a"][2] == r["b"][2] > 0.5
             and not 0 < (low + r["floor"] * f2f) - r["a"][2] < 1 and r["a"][2] < high]
    check(f"(7) steel={steel}: every level pipe and duct hangs under the floor above it", not stray, f"{len(stray)} of {len(runs)}: {stray[:2]}")
    if steel:
        cols = [p for p in m["steel"]["pieces"] if p["kind"] == "column"]
        beams = [p for p in m["steel"]["pieces"] if p["kind"] != "column"]
        off = [p for p in beams if not 0 < low + (p["level"] - 1) * f2f - p["a"][2] < 0.5]
        check("(7) every steel beam is just under its floor", not off, f"{len(off)} of {len(beams)}")
        check("(7) the steel columns reach the roof", abs(max(p["b"][2] for p in cols) - high) < 0.01, str(max(p["b"][2] for p in cols)))

# The ground floor is drawn by the same code as the floors over it, on the page and on the sheets.
ground, upper = page60["layouts"][page60["layout_of"][0]], page60["layouts"][page60["layout_of"][1]]
check("(7) the ground floor has every field the drawings read", set(upper) <= set(ground), str(set(upper) - set(ground)))
check("(7) its lift and stairs are where the floors above have them", ground["lift"] == upper["lift"] and ground["stairs"] == upper["stairs"],
      f"{ground['lift']} {upper['lift']} {ground['stairs']} {upper['stairs']}")

# A building with no shop must not gain a sentence about one. An unconditional note is the other
# way this goes wrong, and it is the quieter one.
check("(5) a no-shop option gains no shop sentence",
      not any("Shop rent" in n for n in Q.options(lot, {"units": True}, 3.5)[0]["notes"]),
      "a building with no shop was told its shop rent basis")


# ------------------------------------------------------------------------------- the mutations
def mutate(path: pathlib.Path, modname: str, old: str, new: str, label: str, expect: str) -> None:
    """Reinstate a shipped defect IN MEMORY, re-import, and require the sweep to notice.

    The first version of this wrote the patched source to `path` and restored it in a `finally`,
    asserting afterwards that the file was byte-for-byte as it started. That assertion was sound and
    the approach was not: `run_tests.py` line 174 requires every suite to be *"safe to run
    concurrently -- each test's db/storage is"* its own, and runs them in a thread pool of
    subprocesses against ONE working tree. A suite that edits shared source is safe only while it is
    the only thing running.

    It was caught the way it would bite: two invocations of this very file overlapped -- the suite
    runner's and a standalone check -- and one read `quickstart.py` while the other held it mutated.
    The traceback blamed `options()` for letting a refusal escape, which is the defect M1 reinstates,
    so it read exactly like a real regression in the code under test. *A gate that mutates the tree
    does not fail as a gate, it fails as the thing it is guarding* -- and any suite importing these
    two modules in that window could have taken the blame instead.

    So nothing is written. The patched text is compiled and exec'd into a fresh module object
    installed under the real name, which every later import resolves to; `reload_all()` in the
    `finally` discards it. The working tree is never touched, so there is no restore to assert and
    no window for anybody to read -- *the repair is removing the hazard, not checking for it
    afterwards.*
    """
    original = path.read_text()
    if old not in original:
        check(label, False, f"mutation does not apply -- {path.name} no longer holds the fixed form; "
                            "a mutation that does not apply proves nothing")
        return
    try:
        reload_all()
        spec = importlib.util.spec_from_loader(modname, loader=None, origin=str(path))
        mod = importlib.util.module_from_spec(spec)
        mod.__file__, mod.__package__ = str(path), modname.rpartition(".")[0]
        sys.modules[modname] = mod
        exec(compile(original.replace(old, new, 1), str(path), "exec"), mod.__dict__)  # noqa: S102
        got, fails = sweep(shop=True)
        check(label, got < len(LOTS),
              f"the defect was reinstated and all {got}/{len(LOTS)} lots still served -- this file "
              "is not measuring the fix")
        if got < len(LOTS):
            print(f"       (reinstated: {got}/{len(LOTS)} served; expected {expect}; "
                  f"first failure: {fails[0] if fails else 'none'})")
    finally:
        reload_all()
    # The tree was never edited, so this asserts the absence of the hazard rather than recovery
    # from it. It is cheap and it is the thing that regressed once.
    check(f"{label} -- the working tree was never written to",
          path.read_text() == original, f"{path} was modified; this gate must not touch the tree")


mutate(QUICKSTART, "aec_api.quickstart",
       """            try:
                c = _candidate(shape, avg, rents)
            except HTTPException as e:
                if refusal is None:
                    refusal = e
                continue
            if c:""",
       """            c = _candidate(shape, avg, rents)
            if c:""",
       "(M1) letting one refused SHAPE refuse the whole request reds the sweep",
       "a 422 about two floors")

mutate(SYSTEMS, "aec_data.systems_layout",
       "        if not here and falling:",
       "        if False:",
       "(M2) taking the drain pass-through away reds the sweep",
       "a ValueError 500 from systems_layout")

# After both mutations the tree is restored; prove the sweep is green again rather than assuming it.
served_after, how_after = sweep(shop=True)
check("(4) the tree is green again once both mutations are undone",
      served_after == len(LOTS), f"{served_after}/{len(LOTS)} served; failures: {how_after}")

print(f"\nstart_shop: {'FAILED — ' + '; '.join(FAILED) if FAILED else 'all checks passed'} — a "
      f"street-level shop can be ordered from the start page on {served}/{len(LOTS)} measured lots; "
      "it was 0 of 8 before, by a 422 on three and a 500 on five.")
if FAILED:
    sys.exit(1)

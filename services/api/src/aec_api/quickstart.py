"""START: from a sentence and a lot to three buildings, without an account.

`read_brief` turns "20 apartments over a cafe, mostly two-bedrooms" into the few numbers the generator
takes, and says which words it could not act on. `options` runs the real sizing and floor planning over a
small grid and picks up to three different buildings. `package` generates the chosen one and zips what a
first meeting needs: the IFC model, drawings, a pro forma workbook and a scope for every trade.

Nothing is stored. The reading is rules, not a model: the same sentence always means the same thing, it
works offline, and what it did not understand is listed instead of guessed at."""
from __future__ import annotations

import io
import math
import re
import tempfile
import textwrap
import zipfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException

M2_TO_SF = 10.7639
#: Net apartment sizes the page plans to, by bedroom count (m2).
SIZE_BY_BEDS = {0: 42.0, 1: 60.0, 2: 85.0, 3: 105.0}
#: What the workbook calls each kind of apartment `room_layout.mix` counts.
KINDS = {"Studio": "Studio", "1BR": "One-bedroom", "2BR": "Two-bedroom", "3BR": "Three-bedroom", "Open": "Not laid out"}

#: Deepest and shallowest double-loaded floor the options will plan (about 65 and 43 ft). Any deeper and rooms
#: sit too far from a window; a lot shallower than the second figure still gets what depth it has.
MAX_BAR_M = 19.8
MIN_BAR_M = 13.0
#: Smallest core offered (m). Below this the stair the planner squeezes in is not one that could be built.
MIN_CORE_W = 6.0
MIN_CORE_D = 4.4

_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORDS = "|".join([*_TENS, *sorted(_ONES, key=len, reverse=True)])
_NUM = rf"(\d{{1,4}}|(?:{_WORDS})(?:[ -](?:{'|'.join(list(_ONES)[1:10])}))?|an?)"
_HOME = r"(?:apartments?|units?|homes|flats?|condos?|condominiums?|dwellings?|residences)"
_BEDS = r"(?:studios?|(?:(?:\d|one|two|three|four)[ -]?(?:bed(?:room)?s?|brs?)))"

#: Asked-for things at STREET LEVEL that the generator now draws, as its own floor with its own rent,
#: cost and code checks. Matched before `_NOT_DRAWN`, longest-meaning first: a cafe is an assembly
#: occupancy and a shop is mercantile, and the two need different numbers of doors to the street.
_GROUND_USE = [
    (r"(?:retail[ -])?(?:caf[eé]s?|coffee shops?|restaurants?|bars?|bakery|bakeries)", "cafe"),
    (r"shops?|stores?|retail|grocery|groceries|storefronts?|bodegas?", "retail"),
    (r"(?<!home )(?<!home-)offices?|cowork\w*", "office"),
]
#: A street level is planned for one use. These are what a second one is called when it is said back as not drawn.
#: The first use is cut out of the sentence, with a "shop" that belongs to it: a coffee shop is not a cafe and a shop.
_SECOND_GROUND = {"cafe": "a cafe", "retail": "a shop", "office": "offices"}
_ITS_OWN_SHOP = r"(?:[ -](?:shops?|stores?|storefronts?|spaces?))?"
#: "no shop", "near the shops": named, and not asked for.
_NO_GROUND = re.compile(r"\b(?:no|not|without|near|nearby|close to|next to|across from)(?: (?:a|an|any|the|some))?\s+$", re.I)

#: Asked-for things the generator does not draw. Said back to the person, never dropped quietly.
_NOT_DRAWN = [
    (r"parking|garages?|carport", "parking"),
    (r"basements?|cellars?", "a basement"), (r"roof ?(?:deck|top|garden|terrace)s?", "a roof deck"),
    (r"balcon(?:y|ies)|terraces?|patios?", "balconies or terraces"), (r"gyms?|lounges?|amenit\w+", "shared amenities"),
    (r"courtyards?|gardens?", "a courtyard or garden"),
    (r"affordable|low[- ]income|section 8|supportive", "affordable or supportive housing rules"),
]
#: How each ground use is said back to the person, in the same voice as the rest of `heard`.
GROUND_HEARD = {"retail": "a shop at street level", "cafe": "a cafe at street level",
                "office": "offices at street level"}

_OTHER_USE = re.compile(r"\b(hotels?|warehouses?|schools?|hospitals?|clinics?|churches|church|factory|labs?|"
                        r"single[- ]family|house|townhouses?|duplex|office building|data cent(?:er|re)s?)\b", re.I)


#: "in steel", "a steel-framed building". Not steel windows or stairs.
_STEEL = re.compile(r"\bsteel\b(?![ -](?:windows?|doors?|stairs?|panels?|cladding|siding|balcon\w+|railings?|appliances?|kitchens?|studs?))",
                    re.I)
#: What makes the "steel" right after it a no: "no steel", "not a steel frame", "without any steel", "we don't want steel".
_NO_STEEL = re.compile(r"\b(?:no|non|not|never|without|avoid|instead of|rather than|(?:don['’]?t|do not) (?:want|use|need|like))"
                       r"(?: (?:in|a|an|any|the|of|using|to use))*[ -]$", re.I)


def _wants_steel(text: str) -> bool:
    return any(not _NO_STEEL.search(text[:m.start()]) for m in _STEEL.finditer(text))


def _number(text: str) -> int:
    t = text.lower().strip()
    if t.isdigit():
        return int(t)
    if t in ("a", "an"):
        return 1
    return sum(_TENS.get(p, _ONES.get(p, 0)) for p in re.split(r"[ -]", t))


def _beds(text: str) -> int:
    t = text.lower()
    return 0 if t.startswith("studio") else _number(re.split(r"[ -]?(?:bed|br)", t)[0])


def _ground_uses(t: str) -> list[str]:
    """Every street-level use the sentence asks for: the one that is drawn, then any other."""
    found = []
    for pat, use in _GROUND_USE:
        cut = re.compile(rf"\b(?:{pat})\b{_ITS_OWN_SHOP}", re.I)
        if any(not _NO_GROUND.search(t[:m.start()]) for m in cut.finditer(t)):
            found.append(use)
        t = cut.sub(" ", t)
    return found


def read_brief(text: str) -> dict[str, Any]:
    """What the sentence asks for: `units`, `floors`, `avg_unit_m2` (None where it does not say), `steel`
    (asked for a steel frame), plus `heard` (what was used, in words) and `not_drawn` (what was asked for and will not appear)."""
    t = " ".join((text or "").split())[:600]
    units = floors = None
    size = None
    heard: list[str] = []
    mix = [(_number(m.group(1)), _beds(m.group(2)))
           for m in re.finditer(rf"\b{_NUM}[ -]({_BEDS})\b(?!\s+{_HOME})", t, re.I)]
    typed = [(_number(m.group(1)), _beds(m.group(2)))
             for m in re.finditer(rf"\b{_NUM}[ -]({_BEDS})[ -]{_HOME}\b", t, re.I)]
    mix = [(n, b) for n, b in mix + typed if n and b in SIZE_BY_BEDS]
    total = re.search(rf"\b{_NUM}[ -](?:(?!stor|floor|level)[a-z-]+[ -]){{0,2}}?{_HOME}\b", t, re.I)
    if total and not typed and not total.group(1).lower() in ("a", "an"):
        units = _number(total.group(1))
    elif mix:
        units = sum(n for n, _ in mix)
    if mix:
        size = sum(n * SIZE_BY_BEDS[b] for n, b in mix) / sum(n for n, _ in mix)
    else:
        kinds = {b for m in re.finditer(rf"\b{_BEDS}\b", t, re.I) if (b := _beds(m.group(0))) in SIZE_BY_BEDS}
        if kinds:
            size = sum(SIZE_BY_BEDS[b] for b in kinds) / len(kinds)
        elif re.search(r"\bfamil(?:y|ies)\b", t, re.I) and not re.search(r"\b(?:single|multi|two)[- ]?family\b", t, re.I):
            size = SIZE_BY_BEDS[2]
    if m := re.search(rf"\b{_NUM}[ -](?:stor(?:y|ey|ies|eys)|floors?|levels?)\b", t, re.I):
        floors = _number(m.group(1)) or None
    if units:
        heard.append(f"{units} apartments")
    if floors:
        heard.append(f"{floors} floors")
    if size:
        heard.append(f"about {round(size * M2_TO_SF / 10) * 10:,} sq ft each")
    other = _OTHER_USE.search(t)
    uses = _ground_uses(t)
    ground = uses[0] if uses else ""
    if ground:
        heard.append(GROUND_HEARD[ground])
    return {"units": units or None, "floors": floors, "steel": _wants_steel(t),
            "avg_unit_m2": round(size, 1) if size else None,
            "heard": heard, "not_drawn": [*(f"{_SECOND_GROUND[u]} as well" for u in uses[1:]),
                                            *(what for pat, what in _NOT_DRAWN if re.search(rf"\b(?:{pat})\b", t, re.I))],
            "ground_use": ground,
            "other_use": other.group(1).lower() if other and not units else None}


# --- options -----------------------------------------------------------------
def _fits(plans: list[dict]) -> bool:
    """Every floor has an apartment, and a core that holds a stair people can use."""
    if plans and (plans[0].get("walkup") or plans[0].get("compact")):
        return all(p["units"] for p in plans)
    # A shop at street level HAS no apartments, so the floor it sits on is held to the core and stair
    # it owes the floors above instead of to a unit count it was never going to have.
    resi = plans[1:] if plans and plans[0].get("ground_use") else plans
    return bool(resi) and all(p["units"] for p in resi) and all(
        p["stair2"] and p["core"]["w"] >= MIN_CORE_W and p["core"]["d"] >= MIN_CORE_D for p in plans)


def _plans(metrics: dict, rec: dict, body: Any) -> list[dict]:
    from aec_data.floor_layout import plan_floors  # type: ignore

    from .routers.generate import _with_rooms
    lat = rec["lateral_core"]
    # `_with_rooms` plans the frame to lay the rooms out around its columns, and `plan_frame` moves a
    # door where a column would otherwise stand in it — so this one call is what keeps the plan on the
    # option card showing the same door the downloaded model builds. It used to compute no frame at all.
    return _with_rooms(metrics, plan_floors({**metrics, "units": metrics.get("units_program") or metrics["units"]}, core=True, lat_core=lat,
                                            core_wall=lat["wall_mm"] / 1000, walkup=body.unit_layout == "walkup",
                                            compact=body.unit_layout == "compact",
                                            ground_use=body.ground_use), rec, body)


#: Rent per square foot a month, and the monthly rents given for particular sizes ("Studio", "1BR", ...).
Rents = tuple[float, dict[str, float]]


def _sizes(plans: list[dict]) -> dict[str, tuple[int, float]]:
    """How many apartments of each kind the plans hold, and their average size in square feet."""
    from aec_data import room_layout  # type: ignore
    areas: dict[str, list[float]] = {}
    for p in plans:
        for u in p["units"]:
            areas.setdefault(next(iter(room_layout.mix([{"units": [u]}]))), []).append((u.get("area") or u["w"] * u["d"]) * M2_TO_SF)
    return {k: (len(areas[k]), sum(areas[k]) / len(areas[k])) for k in room_layout.mix(plans)}


def _rent_roll(plans: list[dict], body: Any) -> list[dict[str, Any]]:
    """One row for each kind of apartment, priced as `_proforma_seed` prices it."""
    return [{"kind": k, "units": n, "avg_sf": round(sf), "rent_month": body.rent_by_beds.get(k, body.rent_per_unit_month)}
            for k, (n, sf) in _sizes(plans).items()]


def _candidate(base: dict, avg_m2: float, rents: Rents) -> dict[str, Any] | None:
    from aec_data.massing import compute_massing  # type: ignore

    from .routers.generate import MassingIn, _proforma_seed, _structure_and_units
    body = MassingIn(**{**base, "avg_unit_m2": avg_m2})
    try:
        metrics = compute_massing(body.model_dump())
    except ValueError:                                     # too thin to stand between its own outside walls
        return None
    if body.unit_layout == "walkup":
        from aec_data.walkup_layout import problem  # type: ignore
        if problem(metrics["plate_w"], metrics["plate_d"], metrics["floors"]):
            return None
    elif body.unit_layout == "compact":
        from aec_data import compact_layout  # type: ignore
        if compact_layout.problem(metrics["plate_w"], metrics["plate_d"], metrics["floors"], metrics["floor_to_floor"]):
            return None
    elif not metrics["units"]:
        return None
    try:
        rec = _structure_and_units(metrics, body.model_copy(update={"systems": False}))      # routed once the three are picked
    except HTTPException:
        if body.steel:                                     # too much for the steel sections there are
            return None
        raise
    if body.jurisdiction == "nyc":
        from .nyc_code_screen import most_homes
        if metrics["units"] > most_homes(metrics["lot_area_exact_m2"], metrics["far"]):
            return None                                    # more apartments than zoning lets the lot hold
    plans = _plans(metrics, rec, body)
    if not _fits(plans):
        return None
    # rent follows the apartments as drawn: the figure given for that many bedrooms, or else the area
    unit_sf = metrics["avg_unit_drawn_m2"] * M2_TO_SF
    psf, given = rents
    sizes = _sizes(plans)
    by_beds = {k: given.get(k) or round(psf * sf) for k, (_, sf) in sizes.items()}
    month = sum(n * by_beds[k] for k, (n, _) in sizes.items())
    body = body.model_copy(update={"rent_by_beds": by_beds, "rent_per_unit_month": round(month / metrics["units"])})
    pf = _proforma_seed(body, metrics)
    if "returns" not in pf:
        return None
    return {"body": body, "metrics": metrics, "proforma": pf, "unit_sf": unit_sf, "plans": plans, "rec": rec, "given": given,
            "yoc": pf["returns"].get("yield_on_cost") or 0.0}


def _shapes(lot: dict, max_floors: int, want_floors: int | None, least_depth: float = MIN_BAR_M) -> list[dict]:
    """The buildings worth planning on this lot, one per floor count. Each is sized so that its whole
    floors add up to no more than the floor area ratio allows: a generated model draws full floors, so a
    part-floor in the arithmetic would be a building over the limit. Spare area comes off the depth first,
    which keeps the street frontage, and then off the width."""
    area = lot.get("lot_area") or lot["lot_width"] * lot["lot_depth"]
    wide = lot["lot_width"] - 2 * lot["side_setback"]
    deep = min(lot["lot_depth"] - lot["front_setback"] - lot["rear_setback"], MAX_BAR_M)
    if wide <= 0 or deep <= 0:
        return []
    cover, total = min(wide * deep, area * lot["coverage_max"]), area * lot["far"]
    full = max(1, math.ceil(total / cover - 1e-9))        # floors at which the ratio, not the lot, takes over
    counts = {full + k for k in (-3, -2, -1, 0, 1, 2)} | {round(full / 2), want_floors or full}
    out = []
    for n in sorted(c for c in counts if 1 <= c <= max_floors) or [max_floors]:
        plate = min(cover, total / n) * 0.9999            # a hair under, so rounding never tips it over
        d = min(deep, max(plate / wide, min(deep, least_depth)))
        w = min(wide, plate / d)
        out.append({**lot, "rear_setback": lot["lot_depth"] - lot["front_setback"] - d,
                    "side_setback": (lot["lot_width"] - w) / 2,
                    "height_limit": n * lot["floor_to_floor"] + 0.01})
    return out


def _same(m: dict) -> tuple:
    """Two layouts are one building only when they also hold the same sizes, which can rent for different amounts."""
    return (m["floors"], m["units"], round(m["footprint_m2"]), tuple(sorted(m["mix"].items())))


def _walkups(base: dict, want: dict, size: float, rents: Rents) -> list[dict]:
    """One-stair walk-ups for a narrow lot. New York allows four floors; elsewhere the model code most places
    start from stops at three."""
    from aec_data import walkup_layout  # type: ignore
    from aec_data.floor_layout import EXT_WALL  # type: ignore
    top = min(int(base["height_limit"] // base["floor_to_floor"]), walkup_layout.MAX_FLOORS if base.get("jurisdiction") == "nyc" else 3)
    if top < 1 or base["lot_width"] - 2 * base["side_setback"] - EXT_WALL > walkup_layout.MAX_W:
        return []
    found: dict[tuple, dict] = {}
    for shape in _shapes(base, min(top, want.get("floors") or top), want.get("floors"), 0.0):
        for avg in sorted({size, 45.0, 75.0, 110.0}):
            # windows only at the two ends, so they are taller there: a room is as deep as the apartment
            c = _candidate({**shape, "unit_layout": "walkup", "frame": False, "steel": False, "wwr": 0.5}, avg, rents)
            if c:
                found.setdefault(_same(c["metrics"]), c)
    return list(found.values())


def _compacts(base: dict, want: dict, size: float, rents: Rents) -> list[dict]:
    """Elevator buildings with the stair and lift mid-floor, for a New York lot too narrow for a good corridor."""
    from aec_data import compact_layout  # type: ignore
    from aec_data.floor_layout import EXT_WALL  # type: ignore
    wide = base["lot_width"] - 2 * base["side_setback"] - EXT_WALL
    top = min(int(base["height_limit"] // base["floor_to_floor"]), compact_layout.MAX_FLOORS)
    if base.get("jurisdiction") != "nyc" or top < 1 or not compact_layout.MIN_W <= wide <= compact_layout.MAX_W:
        return []
    found: dict[tuple, dict] = {}
    for shape in _shapes(base, min(top, want.get("floors") or top), want.get("floors"), 16.0):
        for avg in sorted({size, 38.0, 45.0, 60.0, 75.0, 90.0}):
            # all the daylight comes in at the two ends, so those walls get taller windows than usual
            c = _candidate({**shape, "unit_layout": "compact", "frame": False, "steel": False, "wwr": 0.5}, avg, rents)
            if c:
                found.setdefault(_same(c["metrics"]), c)
    return list(found.values())


def options(base: dict, want: dict, rent_psf: float, rent_by_beds: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Up to three buildings that differ in something a person can see. Fewer when the lot allows fewer. `base["steel"]`
    makes the corridor buildings steel; the narrow kinds have no frame."""
    rents = (rent_psf, rent_by_beds or {})
    base = {**base, "use_type": "residential", "units": True, "core": True, "envelope": True, "frame": True,
            "rooms": True, "unit_layout": "corridor", "walls_inside_lot": True, "systems": True,
            "ground_use": want.get("ground_use") or ""}
    allowed = int(base["height_limit"] // base["floor_to_floor"])
    size = want.get("avg_unit_m2") or 70.0
    found: dict[tuple, dict] = {}
    # START-SHOP-DEAD: one refused SHAPE must not refuse the whole request. `_shapes` always offers a
    # short scheme first -- on a 30x30 m lot at FAR 3 that is a 2-storey building under a 6.21 m
    # limit -- and a street-level shop needs a 4.3 m ground storey, which leaves 1.91 m: less than one
    # apartment floor. `_structure` rightly refuses that shape, and the refusal came straight out of
    # `options()`, so the caller was told "a shop at street level needs at least two floors" about a
    # building they had asked to be seven storeys tall. Measured before this change: a shop was
    # refused or 500d on 8 of 8 lots, while the same lots without one returned three options each.
    #
    # A shape the engine refuses is dropped, not reported -- the page offers the schemes that work.
    # But if NOTHING survives, the first refusal is re-raised rather than returning an empty list: the
    # reason is the only useful thing left, and "no options" with no reason is the silence this repo
    # keeps paying for. `_candidate` already returns falsy for a shape that merely does not suit;
    # this handles the stronger case where it refuses outright.
    refusal: HTTPException | None = None
    for shape in _shapes(base, min(allowed, want.get("floors") or allowed), want.get("floors")):
        for avg in sorted({size, 40.0, 45.0, 52.0, 60.0, 64.0, 75.0, 90.0, 110.0}):
            try:
                c = _candidate(shape, avg, rents)
            except HTTPException as e:
                if refusal is None:
                    refusal = e
                continue
            if c:
                found.setdefault(_same(c["metrics"]), c)
    # a narrow lot may only take one stair and no lift, and where both fit they are worth comparing
    # A walk-up has one stair, no lift and — on the lots it is for — no frontage left for a shop; a
    # compact building is for lots narrower still, and `compact_layout` has no ground-floor use at all.
    # So when a shop is asked for, neither is offered: either would silently put a scheme with no shop
    # beside ones that have one, with nothing on the page saying which of them answered.
    extra = [] if base["ground_use"] else [*_walkups(base, want, size, rents),
                                           *_compacts(base, want, size, rents)]
    pool = [*found.values(), *extra]
    if not pool:
        if refusal is not None:
            raise refusal
        return []
    from .routers.generate import add_foundation, add_logistics, add_systems
    for c in pool:                                         # before the filter, which also asks whether the soil can carry it
        c["body"] = c["body"].model_copy(update={"foundation": True})
        add_foundation(c["metrics"], c["plans"], c["rec"], c["body"])
    # a building that fails a New York code check is offered only when nothing on this lot passes them all
    pool = [c for c in pool if not (c["metrics"].get("code_screen") or {"counts": {"fail": 0}})["counts"]["fail"]] or pool

    most_area = max(c["metrics"]["buildable_gfa_m2"] for c in pool)
    sized = want.get("units") or want.get("floors")

    def far_from_idea(c: dict) -> tuple:
        m = c["metrics"]
        miss = abs(m["units"] - want["units"]) / want["units"] if want.get("units") else 0.0
        short = abs(m["floors"] - want["floors"]) / want["floors"] if want.get("floors") else 0.0
        off = abs(c["unit_sf"] / M2_TO_SF - size) / size
        # nobody said how big, so leaving allowed floor area unbuilt counts against it
        unused = 0.0 if sized else 1 - m["buildable_gfa_m2"] / most_area
        return (round(miss + short, 2) + 0.5 * off + unused, -m["buildable_gfa_m2"])

    asked = bool(want.get("units") or want.get("avg_unit_m2") or want.get("floors"))
    picks = [("idea", "Closest to your idea" if asked else "A balanced start", min(pool, key=far_from_idea)),
             ("most", "Most apartments", max(pool, key=lambda c: (c["metrics"]["units"], c["yoc"]))),
             ("return", "Best return", max(pool, key=lambda c: (round(c["yoc"], 5), c["metrics"]["units"])))]
    out: list[dict] = []
    for key, title, c in picks:
        same = next((o for o in out if o["_c"] is c), None)
        if same:
            same["title"] += f", and the {title[0].lower()}{title[1:]}"
        else:
            out.append({"id": key, "title": title, "_c": c})
    # a third building is there to compare, so it still has to be near the number of homes asked for
    enough = out[0]["_c"]["metrics"]["units"] / 2 if want.get("units") else 0
    if len(out) < 3 and (rest := [c for c in pool if c["metrics"]["units"] >= enough and all(o["_c"] is not c for o in out)]):
        roomy = max(rest, key=lambda c: c["unit_sf"])
        small = min(rest, key=lambda c: c["metrics"]["buildable_gfa_m2"])
        if roomy["unit_sf"] > 1.05 * max(o["_c"]["unit_sf"] for o in out):
            out.append({"id": "larger", "title": "Larger apartments", "_c": roomy})
        elif small["metrics"]["buildable_gfa_m2"] < min(o["_c"]["metrics"]["buildable_gfa_m2"] for o in out):
            out.append({"id": "smaller", "title": "A smaller building", "_c": small})
    for o in out:
        c = o["_c"]
        c["body"] = c["body"].model_copy(update={"logistics": True})
        c["metrics"]["steel_asked"] = bool(base.get("steel"))
        add_logistics(c["metrics"], c["plans"], c["rec"], c["body"])
        add_systems(c["metrics"], c["plans"], c["rec"], c["body"])
    more = base["lot_depth"] - base["front_setback"] - base["rear_setback"] > MAX_BAR_M + 0.5
    return [_public(o["id"], o["title"], o["_c"], more and o["_c"]["metrics"]["plate_d"] > MAX_BAR_M - 0.05)
            for o in out]


def _plain(v: Any) -> float | None:
    """The solver answers in numpy scalars, which are not all JSON."""
    return None if v is None else float(v)


def _shop_note(body, metrics: dict) -> list[str]:
    """What the street-level rent rests on, in the square feet the page uses. Empty with nothing at street level."""
    if not (metrics.get("ground_use") and metrics.get("commercial_m2")):
        return []
    what = {"cafe": "Cafe", "office": "Office"}.get(metrics["ground_use"], "Shop")
    return [f"{what} rent is ${body.rent_psf_year:,.2f}".removesuffix(".00")
            + f" a sq ft a year on {round(metrics['commercial_m2'] * M2_TO_SF):,} sq ft, let from the day it opens. "
              "No rent-free fit-out and no empty months are allowed for, and a real lease usually has both."]


def _notes(metrics: dict, kept_shallow: bool = False, layout: str = "corridor", stairs: int = 2) -> list[str]:
    """What the drawn building leaves open, and each code check it fails."""
    screened = metrics.get("code_screen")
    out = ["Rooms are a first layout. Bedrooms are counted from the plan, each on a window. Closets and "
           "step-free kitchens and baths are not worked out."]
    if n := metrics.get("mix", {}).get("Open"):
        out.append(f"{n} {'apartment is' if n == 1 else 'apartments are'} too tight to lay out and drawn open.")
    if f := metrics.get("foundation"):
        out.append(f"{f['system']} {f['depth_m'] / 0.3048:.1f} ft deep, sized for soil that carries {f['soil_tsf']:g} tons per sq ft. "
                   f"That is a guess until somebody drills: New York asks for {f['borings']} {'boring' if f['borings'] == 1 else 'borings'} here. "
                   "An engineer has to design the foundation." if screened else
                   f"{f['system']} {f['depth_m'] / 0.3048:.1f} ft deep, sized for soil that carries {f['soil_tsf']:g} tons per sq ft. "
                   "That is a guess until somebody drills. An engineer has to design the foundation.")
        if not f["ok"]:
            out.append("The building is too heavy for that soil even on one mat. It needs better ground, or piles.")
        if f["at_lot_line"]:
            out.append("The foundation runs along the lot line. Survey the neighbors' foundations first: digging beside "
                       "them can mean shoring or underpinning.")
    if s := metrics.get("steel"):
        out.append(f"Steel frame: {s['tons']:g} tons, sized for weight alone, with the concrete core bracing it. An engineer has to design it. "
                   "The building cost per square foot is the one you gave, whatever the frame.")
    elif metrics.get("steel_asked"):
        out.append("You asked for steel. This narrow layout stands on its side walls, with no frame to make of steel.")
    if layout == "compact":
        out.append("One stair and an elevator serve the building. New York allows that up to six stories and 2,000 sq ft "
                   "a floor in fire-resistant construction. The building department has to confirm it." if stairs == 1 else
                   "Two interlocking stairs share one shaft, with doors at least 15 ft apart. New York allows that for "
                   "apartments behind 2-hour masonry walls. The building department has to confirm it.")
        out.append("The side walls hold up the floors and have no windows, as if neighbors stand against them.")
    if layout == "walkup":
        out += ["A walk-up: one stair and no elevator, which suits a narrow lot. "
                "The local building department has to confirm that one stair is allowed.",
                "Upstairs apartments are not step-free. Check what the ground floor must provide.",
                "The side walls hold up the floors and have no windows. Whether they are block or concrete is not decided."]
    if kept_shallow:
        out.append("Kept to 65 ft deep so rooms get daylight. A courtyard or a second wing could use more of the lot.")
    screen = metrics.get("code_screen")
    if screen:
        out += [f"Fails an early NYC code check: {c['name'].lower()} is {c['value']} {c['unit']}, limit {c['limit']} "
                f"{c['unit']} ({c['section']})." for c in screen["checks"] if c["status"] == "fail"]
        out.append(f"{screen['counts']['verify']} NYC code checks need a person to confirm them. This was not a code review.")
    return out


def _below(f: dict) -> dict[str, Any]:
    """The foundation as boxes the page can draw ([x0, y0, x1, y1, bottom, top]), and what it rests on."""
    def box(r: Any, bottom: float, top: float) -> list[float]:
        return [round(v, 3) for v in (*r, bottom, top)]
    boxes: list[list[float]] = []
    for g in f["footings"]:
        (x0, y0, x1, y1), z = g["rect"], (g["top"] - g["t"], g["top"])
        parts = [g["rect"]]
        if g["hole"]:                                      # a mat is drawn as the four pieces round its elevator pit
            a, b, c, d = g["hole"]
            parts = [(x0, y0, x1, b), (x0, d, x1, y1), (x0, b, a, d), (c, b, x1, d)]
        boxes += [box(r, *z) for r in parts if r[2] - r[0] > 0.01 and r[3] - r[1] > 0.01]
    boxes += [box(b["rect"], b["top"] - b["t"], b["top"]) for b in f["straps"]]
    h, p = f["wall_t"] / 2, f["pier_m"] / 2
    boxes += [box((min(w["a"][0], w["b"][0]) - h, min(w["a"][1], w["b"][1]) - h, max(w["a"][0], w["b"][0]) + h,
                   max(w["a"][1], w["b"][1]) + h), w["bottom"], 0.0) for w in f["walls"]]
    boxes += [box((q["at"][0] - p, q["at"][1] - p, q["at"][0] + p, q["at"][1] + p), q["bottom"], 0.0) for q in f["piers"]]
    return {"system": f["system"], "soil_tsf": f["soil_tsf"], "depth_ft": round(f["depth_m"] / 0.3048, 1), "borings": f["borings"],
            "boxes": boxes, "bulkheads": [[round(v, 3) for v in r] for r in f["bulkheads"]]}


def _public(key: str, title: str, c: dict, kept_shallow: bool) -> dict[str, Any]:
    from aec_data import room_layout  # type: ignore
    from aec_data.floor_layout import outline  # type: ignore

    from . import site_sheet, steel_sheet, systems_sheet
    m, body = c["metrics"], c["body"]
    walkup, compact = body.unit_layout == "walkup", body.unit_layout == "compact"
    stairs = len(c["plans"][0]["stairs"]) if compact else 1 if walkup else 2
    layouts: list[dict] = []
    layout_of: list[int] = []
    for plan in c["plans"]:                      # floors can hold different numbers of apartments; send each once
        o = outline(m["plate_w"], m["plate_d"], plan)
        for shown, u in zip(o["units"], plan["units"], strict=True):
            shown.update(room_layout.outline(u))
        if o not in layouts:
            layouts.append(o)
        layout_of.append(layouts.index(o))
    r, su = c["proforma"]["returns"], c["proforma"]["sources_uses"] or {}
    a = c["proforma"]["assumptions"]
    return {
        "id": key, "title": title, "units": m["units"], "floors": m["floors"],
        "mix": room_layout.mix(c["plans"]),
        # `given` is false where the rent came from the size and the rent per square foot
        "rents": [{**row, "given": row["kind"] in c["given"]} for row in _rent_roll(c["plans"], body)],
        "height_ft": round(m["building_height_m"] / 0.3048), "gross_sf": m["buildable_gfa_sf"],
        "avg_unit_sf": round(c["unit_sf"]), "far_used": m["far_achieved"], "walkup": walkup,
        # START-SHOP-BASIS. The card prints "Rent a year from the shop" as a figure, and until this
        # line nothing on the page said the figure is the $38/sf DEFAULT on every square foot from
        # the day the doors open, rather than a rate somebody entered and a letting-up they allowed
        # for. `commercial_basis.note` has carried the sentence since GROUND-SILENT, in m2, and the
        # start page reads neither it nor m2 -- *a basis stated in a field no consumer reads, in a
        # unit the screen does not use, is a basis nobody has been told.* In sq ft, because that is
        # what the area beside it is in.
        "notes": [*_notes(m, kept_shallow, body.unit_layout, stairs),
                  *_shop_note(body, m)],
        "compact": compact, "stairs": stairs,
        "plate": [m["plate_w"], m["plate_d"]], "floor_height_m": m["floor_to_floor"],
        "layouts": layouts, "layout_of": layout_of, "foundation": _below(m["foundation"]),
        "site": {"shapes": m["logistics"]["shapes"], "notes": site_sheet.notes(m["logistics"]), "needs": m["logistics"]["needs"],
                 "unknown": site_sheet.assumptions(m["logistics"])},
        "services": {"shapes": m["services"]["shapes"], "key": site_sheet.service_key(m["services"]), "notes": site_sheet.service_notes(m["services"]),
                     "needs": site_sheet.service_needs(m["services"]), "unknown": site_sheet.service_unknowns(m["services"])},
        "systems": systems_sheet.page(m["systems"], m["floors"], m["floor_to_floor"]),
        # The shop is reported BESIDE the apartment rent, not folded into it. `rent_year` has meant
        # apartment rent on every card ever rendered, and quietly widening it would change what an
        # existing number means rather than add the new one.
        **({"ground_use": m["ground_use"], "commercial_sf": round(m["commercial_m2"] * M2_TO_SF),
            "commercial_rent_year": a["operations"]["commercial_income_annual"],
            "ground_floor_height_m": m.get("ground_floor_to_floor")} if m.get("ground_use") else {}),
        "steel": steel_sheet.page(m["steel"], m["erection"]) if m.get("steel") else None,
        "cost": _plain(su.get("total_uses")), "equity": _plain(su.get("equity")), "rent_year": a["operations"]["potential_rent_annual"],
        # worth more than it costs only when the income beats the cap rate a buyer would pay
        "pencils": bool((r.get("yield_on_cost") or 0) > body.exit_cap), "exit_cap": body.exit_cap,
        "yield_on_cost": _plain(r.get("yield_on_cost")), "irr": _plain(r.get("project_irr")), "equity_multiple": _plain(r.get("equity_multiple")),
        # what `/generate/massing` and `/start/package` need to make exactly this building again
        "request": body.model_dump(exclude_none=True),
    }


# --- the package -------------------------------------------------------------
STEEL_READ_ME = """  steel-erection.txt   The order the steel goes up in, step by step, and what has to be true first.
  steel-lifts.csv      Every piece: when it is lifted, its weight and how far from the crane. Sheet S-102 shows the zones.
  steel-holes.csv      Every hole the pipes and ducts need in a beam, and which ones an engineer has to look at.
"""
FREE_READ_ME = """{name}

What is in here
  drawings.pdf         A plan of each different floor and two elevations.
  pro-forma.xlsx       Costs, rent for each size of apartment, and returns, with every assumption listed.
  decide-first.txt     What nobody has decided yet, and what the model could not know.

The full package adds the 3D building model (IFC) with its foundation, structure, pipes, ducts and facade, the
engineering, site logistics and fire access sheets, and a draft scope of work for each trade.

This is a first study made by software. It is not a permit set, an appraisal, an offer or legal or
financial advice. An architect and an engineer have to review it before anybody relies on it.
"""
READ_ME = """{name}

What is in here
  model.ifc            The 3D building. Opens in Massing and other BIM software.
  drawings.pdf         A plan of each different floor, two elevations, the foundation in plan and
                       section, the site logistics plan, the fire access and utilities plan, and plans of the
                       plumbing, sprinklers, heating and cooling, and electric feeders.
  pro-forma.xlsx       Costs, rent for each size of apartment, and returns, with every assumption listed.
  site-logistics.txt   How it goes up: fence, sidewalk shed, concrete pump, crane, and the permits to get.
  fire-and-utilities.txt  Fire truck, hydrant and roof access, and first sizes for water, sewer, stormwater and electric.
  building-systems.txt Pipes, sprinklers, ducts and feeders: what is drawn and what is not.
{steel}  footings.csv         Size, depth and load of each footing, for soil nobody has tested yet.
  trade-scopes/        A draft scope of work for each trade.
  decide-first.txt     What nobody has decided yet, and what the model could not know.

This is a first study made by software. It is not a permit set, an appraisal, an offer or legal or
investment advice. An architect or engineer has to develop and stamp drawings before filing, zoning has to
be confirmed with the city, and each trade scope needs a contractor's review before it goes to a bidder.
"""


def _workbook(name: str, option_body: Any, metrics: dict, pf: dict, roll: list[dict] | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from aec_data.cells import cell as csv_cell  # type: ignore
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    r, a = pf["returns"], pf["assumptions"]
    # GROUND-SILENT (workbook half): the JSON payload reports the shop BESIDE the apartment rent and
    # says why; this sheet is the artifact a lender or a buyer actually opens, and it carried one
    # "Rent, full year" row holding `potential_rent_annual` alone. `solve.operating_noi` adds
    # `commercial_income_annual` as its OWN stream, so the returns three rows below already include
    # shop income the rent row does not show — the sheet did not add up to its own yield. Worse on
    # the unpriced path: the ground floor is out of the apartment program, so the rent row is the
    # REDUCED figure with nothing beside it to say what replaced it.
    #
    # The existing label is qualified only where a shop exists, because for `use_type="commercial"`
    # `potential_rent_annual` IS the whole building's commercial rent and "(apartments)" would be a
    # new wrong statement in place of an incomplete one.
    shop = (pf.get("commercial_basis") or {}) if metrics.get("ground_use") else {}
    rent_label = "Rent, full year (apartments)" if shop else "Rent, full year"
    rows = [(csv_cell(name), None), (None, None), ("Apartments", metrics["units"]), ("Floors", metrics["floors"]),
            ("Gross floor area (sq ft)", metrics["buildable_gfa_sf"]),
            ("Total cost", "=SUM(Costs!C2:C200)"), (rent_label, a["operations"]["potential_rent_annual"])]
    if shop:
        if shop.get("state") == "priced":
            rows.append(("Shop rent, full year", a["operations"]["commercial_income_annual"]))
        else:
            # A blank would read as zero, and 0 is what the defect looked like. The sheet says the
            # figure is MISSING, in the cell where a number belongs.
            rows.append(("Shop rent, full year", "not priced - see note below"))
    rows += [("Yield on cost", r.get("yield_on_cost")), ("Project IRR", r.get("project_irr")),
             ("Equity multiple", r.get("equity_multiple")), (None, None)]
    if shop.get("note"):
        rows.append((csv_cell(f"Street-level shop: {shop['note']}"), None))
    rows.append(("Total cost adds up the Costs sheet. The returns were calculated by Massing and do not "
                 "recalculate if you edit this file.", None))
    for row in rows:
        ws.append(row)
    ws["A1"].font = Font(bold=True, size=14)
    # Formats are looked up by LABEL, not by cell address. They were keyed "B5".."B10", so inserting
    # any row above them silently moved every format onto the wrong value -- a percentage rendered as
    # a multiple, with no error. A row added here must not be able to do that again.
    # ("Apartments" is deliberately absent: it carried no number format before this change, and a
    # fix for the rent row is not a licence to restyle a cell nobody complained about.)
    _fmt = {"Gross floor area (sq ft)": "#,##0", "Total cost": "$#,##0",
            rent_label: "$#,##0", "Shop rent, full year": "$#,##0", "Yield on cost": "0.00%",
            "Project IRR": "0.00%", "Equity multiple": '0.00"x"'}
    for i, row in enumerate(rows, start=1):
        fmt = _fmt.get(row[0])
        if fmt and isinstance(row[1], int | float):
            ws.cell(row=i, column=2).number_format = fmt
    costs = wb.create_sheet("Costs")
    costs.append(("Category", "Item", "Amount"))
    for ln in a["cost_lines"]:
        costs.append((csv_cell(ln["category"]), csv_cell(ln["name"]), ln["amount"]))
    # the solver sizes the loan and its interest; without this row the sheet would not add up to its total
    interest = float((pf["sources_uses"] or {}).get("total_uses") or 0) - sum(ln["amount"] for ln in a["cost_lines"])
    if round(interest):
        costs.append(("financing", "Loan interest while building (calculated)", round(interest)))
    if roll:
        rent = wb.create_sheet("Rent")
        rent.append(("Apartment", "Number", "Average size (sq ft)", "Rent each per month", "Rent per year"))
        for i, row in enumerate(roll, 2):
            rent.append((KINDS[row["kind"]], row["units"], row["avg_sf"], row["rent_month"], f"=B{i}*D{i}*12"))
        end = len(roll) + 1
        rent.append(("Total", f"=SUM(B2:B{end})", None, None, f"=SUM(E2:E{end})"))
        for i in range(2, end + 2):
            rent[f"C{i}"].number_format, rent[f"D{i}"].number_format, rent[f"E{i}"].number_format = "#,##0", "$#,##0", "$#,##0"
        for col in "DE":
            rent.column_dimensions[col].width = 20
    ask = wb.create_sheet("Assumptions")
    ask.append(("Assumption", "Value"))
    for label, value in (("Land cost", option_body.land_cost), ("Hard cost per gross sq ft", option_body.hard_cost_psf),
                         ("Soft cost, share of hard", option_body.soft_cost_pct),
                         ("Contingency, share of hard", option_body.contingency_pct),
                         ("Average rent per apartment per month", option_body.rent_per_unit_month),
                         *([("Street-level rent per sq ft a year", option_body.rent_psf_year)] if shop else []),
                         ("Operating costs, share of rent", option_body.opex_ratio),
                         ("Occupancy once leased", a["operations"]["stabilized_occ"]),
                         ("Exit cap rate", option_body.exit_cap), ("Loan to cost", option_body.ltc),
                         ("Loan rate", option_body.rate), ("Construction (months)", a["timing"]["construction_months"]),
                         ("Lease-up (months)", a["timing"]["leaseup_months"]), ("Hold (years)", a["timing"]["hold_years"]),
                         ("Floor area ratio allowed", option_body.far), ("Lot coverage allowed", option_body.coverage_max),
                         ("Building height, at most (m)", round(option_body.height_limit or metrics["building_height_m"], 2)),
                         ("Open yard at front, rear, each side (m)", f"{option_body.front_setback:.1f}, "
                          f"{option_body.rear_setback:.1f}, {option_body.side_setback:.1f}")):
        ask.append((label, value))
    for sheet in wb:
        sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 34, 44 if sheet is costs else 22
        sheet.column_dimensions["C"].width = 22
        if sheet is not ws:
            for cell in sheet[1]:
                cell.font = Font(bold=True)
    for cell in costs["C"][1:]:
        cell.number_format = "$#,##0"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _footings(f: dict) -> str:
    """The footing schedule, in feet and tons."""
    ft = 0.3048
    names = {"mat": "Mat", "pit": "Elevator pit slab", "strip": "Wall footing", "edge": "Outside wall footing",
             "combined": "Combined footing", "pad": "Column footing"}
    rows = ["Mark,Kind,Width (ft),Length (ft),Thickness (ft),Bottom below ground (ft),Load (tons),Pressure (tons/sf)"]
    for g in f["footings"]:
        a, b = sorted((g["rect"][2] - g["rect"][0], g["rect"][3] - g["rect"][1]))
        rows.append(",".join([g["mark"], names[g["kind"]], *(f"{v / ft:.1f}" for v in (a, b, g["t"], g["t"] - g["top"])),
                              f"{g['load'] / 8.896:.0f}", f"{g['kpa'] / 95.76:.2f}"]))
    rows += ["", f'"Assumed soil: {f["soil_tsf"]:g} tons per sq ft. Vertical weight only: no wind, earthquake, ground water or settlement. '
             'An engineer has to design and seal the foundation."']
    return "\n".join(rows) + "\n"


def designed(body: Any) -> tuple[dict, list, dict]:
    """Everything about the building short of drawing it, in a second or two. Raises ValueError when it does not fit."""
    from aec_data.massing import compute_massing  # type: ignore

    from .routers.generate import _structure_and_units, add_foundation, add_logistics, add_systems

    metrics = compute_massing(body.model_dump())
    walkup, compact = body.unit_layout == "walkup", body.unit_layout == "compact"
    if not metrics["units"] and not walkup and not compact:
        raise ValueError("no apartments fit")
    # the foundation waits until the building is known to fit: a request that does not should cost little
    rec = _structure_and_units(metrics, body.model_copy(update={"foundation": False, "logistics": False, "systems": False}))
    plans = _plans(metrics, rec, body)
    if not _fits(plans):
        raise ValueError("no apartments fit")
    add_foundation(metrics, plans, rec, body)
    add_logistics(metrics, plans, rec, body)
    add_systems(metrics, plans, rec, body)
    return metrics, plans, rec


def package(body: Any, name: str, full: bool = True) -> bytes:
    """Generate one building and return the zip. CPU-bound; the route limits how many run at once. Not `full` is the study
    given away where the model is for sale: floor plans, elevations, the pro forma and what is still to decide.
    ValueError when the request does not hold a building the page would have offered."""
    import ifcopenshell
    from pypdf import PdfWriter

    from aec_data import drawings, ground_layout  # type: ignore

    from . import scope_docx, site_sheet, steel_sheet, systems_sheet, trade_scopes
    from .routers.generate import _proforma_seed, _write_ifc

    metrics, plans, rec = designed(body)
    walkup, compact = body.unit_layout == "walkup", body.unit_layout == "compact"
    pf = _proforma_seed(body, metrics)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "model.ifc")
        _write_ifc(metrics, rec, body, path, name)
        ifc = Path(path).read_bytes()
        model = ifcopenshell.open(path)
    # one plan per different floor: the first level that has each number of apartments
    counts = [(len(p["units"]), bool(p.get("entry"))) for p in plans]      # a walk-up's ground floor has the way in
    extra = ground_layout.taller(plans, metrics["floor_to_floor"])
    levels = sorted({counts.index(n) for n in counts})
    views = [(f"A-10{k}", f"plan@{i * metrics['floor_to_floor'] + (extra if i else 0.0):g}", 1) for k, i in enumerate(levels, 1)]
    writer = PdfWriter()
    pit = plans[0]["lift"]["cx"] if compact else plans[0]["stair"]["cx"] if walkup else plans[0]["core"]["cx"]
    sheets_ = [(number, [{**v, "fixtures": True} for v in drawings.parse_views(view)], cols)
               for number, view, cols in [*views, ("A-201", "elevation:south,elevation:east", 2)]]
    if full:
        sheets_.append(("S-101", [{"kind": "plan", "cut_height": -0.3, "footings": True, "title": "FOUNDATION PLAN"},
                                  {"kind": "section", "axis": "x", "offset": pit, "title": "BUILDING SECTION"}], 2))
    for number, specs, cols in sheets_:
        writer.append(io.BytesIO(drawings.sheet(model, specs, {
            "project": textwrap.shorten(name.upper(), 40, placeholder="..."), "sheet": number, "purpose": "FIRST STUDY", "revision": "",
            "date": "NOT FOR CONSTRUCTION", "drawn_by": "Massing"}, page="A3", cols=cols, fmt="pdf")))
    if full:
        writer.append(io.BytesIO(site_sheet.pdf(metrics["logistics"], name)))
        writer.append(io.BytesIO(site_sheet.service_pdf(metrics["services"], name)))
        if metrics.get("steel"):
            writer.append(io.BytesIO(steel_sheet.pdf(metrics["steel"], metrics["erection"], metrics["logistics"]["shapes"], name)))
        for sheet in systems_sheet.pdfs(metrics["systems"], plans, metrics["plate_w"], metrics["plate_d"], name):
            writer.append(io.BytesIO(sheet))
    sheets = io.BytesIO()
    writer.write(sheets)
    facts = trade_scopes.building_facts(model)
    decide = [*trade_scopes.decisions(facts), *_notes(metrics, layout=body.unit_layout, stairs=len(plans[0]["stairs"]) if compact else 2),
              *_shop_note(body, metrics)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", (READ_ME if full else FREE_READ_ME).format(name=name, steel=STEEL_READ_ME if metrics.get("steel") else ""))
        z.writestr("drawings.pdf", sheets.getvalue())
        if "returns" in pf:
            z.writestr("pro-forma.xlsx", _workbook(name, body, metrics, pf, _rent_roll(plans, body)))
        if full:
            z.writestr("model.ifc", ifc)
            z.writestr("site-logistics.txt", site_sheet.text(metrics["logistics"]))
            z.writestr("fire-and-utilities.txt", site_sheet.service_text(metrics["services"]))
            if metrics.get("steel"):
                z.writestr("steel-erection.txt", steel_sheet.text(metrics["steel"], metrics["erection"]))
                z.writestr("steel-lifts.csv", steel_sheet.lifts_csv(metrics["erection"]))
                z.writestr("steel-holes.csv", steel_sheet.holes_csv(metrics["steel"]))
            z.writestr("building-systems.txt", systems_sheet.text(metrics["systems"], body.jurisdiction == "nyc"))
            z.writestr("footings.csv", _footings(metrics["foundation"]))
            for t in trade_scopes.needed(facts):
                ctx = {"project": name, "vendor": t["name"], "trade": t["trade"], "owner": "the Owner",
                       "scope_clauses": trade_scopes.clauses_for(t["division"], facts),
                       "spec_sections": [f"{trade_scopes.section_number(c)} {trade_scopes.section_title(c)}"
                                         for c in trade_scopes.sections_for(t["division"], facts)]}
                z.writestr(f"trade-scopes/{t['division']} {t['name'].replace(',', '')}.docx", scope_docx.build(ctx))
        z.writestr("decide-first.txt", "Settle these before relying on the study:\n\n"
                   + "\n".join(f"- {d}" for d in decide) + "\n")
    return buf.getvalue()

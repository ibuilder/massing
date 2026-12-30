"""Trade scopes for a building: one bid package per trade, each with its clauses and specification
sections, and a check for work that lands in nobody's contract, or in two.

The clause library and section catalog are ScopeMaker's (`scope_clauses`, `scope_sections`), and the
coverage rules follow its project coverage report, applied to this project's `bid_package` register and
to the building itself. Three steps, each usable alone:

  * `building_facts`  - what the model shows (frame material, stairs, lift, units, parking, height);
  * `create`          - write the missing trade packages for that building;
  * `coverage`        - compare what the packages say with what the building needs.

**Every package says why it exists.** A model at this stage draws concrete and doors, not wiring, so a
package is `model` when elements back it and `building type` when the trade is needed but not drawn.
Choices the model cannot settle (facade system, fire pump, foundations) come back as `decisions`; they are
never defaulted into somebody's contract. Coverage reports what the documents say. Buyout decides.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from . import modules as me
from . import scope_library as sl
from .scope_sections import SECTIONS

#: IBC high-rise: an occupied floor more than 75 ft above fire-department access.
HIGH_RISE_M = 22.86

_BY_CODE = {s["code"]: s for s in SECTIONS}

#: The shared sections a trade performs for ITSELF: it seals and gives access to its own work. The catalog's
#: `related` list also holds plain cross-references (fire alarm beside sprinklers), and putting one of those in
#: a scope would hand a trade the very work its exclusions refuse.
OWN_WORK = frozenset({"078413", "078443", "079200", "079219", "083113"})

#: division, package name, trade label, discipline, starter cost code
TRADES: list[tuple[str, str, str, str, str | None]] = [
    ("03", "Concrete", "Concrete", "Structural", "03-3000"),
    # FACADE-SCOPE: masonry is a trade only when the project's facade IS masonry — `needed` skips it
    # otherwise. The section catalog, the clause library (eight d04 clauses) and `division_for_trade`
    # all knew about Division 04; this list did not, so every one of them was unreachable.
    ("04", "Masonry", "Masonry", "Architectural", "04-2000"),
    ("05", "Metals", "Metals", "Structural", "05-1000"),
    ("06", "Carpentry and Casework", "Carpentry", "Architectural", None),
    ("07", "Roofing, Waterproofing and Firestopping", "Roofing", "Architectural", None),
    ("08", "Doors, Windows and Glazing", "Doors", "Architectural", None),
    ("09", "Drywall and Finishes", "Finishes", "Architectural", "09-0000"),
    ("10", "Specialties", "Specialties", "Architectural", None),
    ("11", "Appliances", "Appliances", "Equipment", None),
    ("14", "Elevators", "Elevators", "Equipment", None),
    ("21", "Fire Protection", "Fire Protection", "Fire Protection", None),
    ("22", "Plumbing", "Plumbing", "Plumbing", None),
    ("23", "HVAC", "HVAC", "Mechanical", "23-0000"),
    ("26", "Electrical", "Electrical", "Electrical", "26-0000"),
    ("27", "Communications", "Communications", "Telecommunications", None),
    ("28", "Fire Alarm and Security", "Fire Alarm", "Electrical", None),
    ("31", "Earthwork", "Earthwork", "Civil", None),
    ("32", "Paving and Site Improvements", "Paving", "Civil", None),
    ("33", "Site Utilities", "Site Utilities", "Civil", None),
]

#: Which IFC classes are evidence for a trade. Anything absent here rests on the building type.
_EVIDENCE: dict[str, tuple[str, ...]] = {
    "03": ("IfcSlab", "IfcColumn", "IfcBeam", "IfcFooting"), "05": ("IfcStair", "IfcRailing", "IfcMember"),
    "08": ("IfcDoor", "IfcWindow", "IfcCurtainWall"), "09": ("IfcWall", "IfcCovering"),
    "14": ("IfcTransportElement",), "21": ("IfcFireSuppressionTerminal",),
    "22": ("IfcPipeSegment", "IfcSanitaryTerminal"), "23": ("IfcDuctSegment", "IfcFlowTerminal", "IfcAirTerminal"),
    "26": ("IfcLightFixture", "IfcOutlet", "IfcCableSegment"), "07": ("IfcRoof",),
}


#: FACADE-SCOPE: the three exterior wall systems, each with the division that carries its cladding and
#: the sections that ARE that cladding. Exactly one is turned on, by the project's own choice; none is
#: defaulted, because which wall a building has is the decision this module exists to refuse to make.
#: `042000`/`040511` shipped as `default: True` and were claimed by no package at all, so the catalog
#: asserted that unit masonry applies to an ordinary building while nobody could be given it.
FACADE_SYSTEMS: dict[str, dict[str, Any]] = {
    "masonry": {"division": "04", "label": "unit masonry",
                # Unit masonry and its mortar, which every masonry wall has. NOT `047200` Cast
                # Stone: the catalog marks it `default: False` deliberately, because cast stone is a
                # product some masonry facades use and most do not, and gating it on the SYSTEM would
                # override that judgement — a wall system is not a licence to turn on everything its
                # division can sell.
                "sections": ("042000", "040511"),
                "clauses": ("d04.incl.flashing_install", "d04.excl.air_barrier")},
    "panel": {"division": "07", "label": "metal wall panel / rainscreen",
              "sections": ("074213",), "clauses": ("d07.incl.wall_panels",)},
    "curtain_wall": {"division": "08", "label": "glazed aluminum curtain wall",
                     "sections": ("084413",), "clauses": ()},
}

#: Every section that is cladding for SOME system. A section in here applies only to the chosen one.
FACADE_SECTIONS = frozenset(c for v in FACADE_SYSTEMS.values() for c in v["sections"])


# --- the building ------------------------------------------------------------
def building_facts(model: Any) -> dict[str, Any]:
    """What an IFC model says about the building, in the terms the trade rules ask about."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.unit as uu

    def of(cls: str) -> list:
        try:
            return model.by_type(cls)
        except RuntimeError:                 # the class does not exist in this schema
            return []

    counts = {c: len(of(c)) for cs in _EVIDENCE.values() for c in cs}

    def materials(*classes: str) -> str:
        names: set[str] = set()
        for c in classes:
            for el in of(c)[:200]:
                names |= {str(getattr(m, "Name", "") or "").lower() for m in ue.get_materials(el)}
        return " ".join(sorted(names))

    units = parking = 0
    for sp in of("IfcSpace"):
        ref = str((ue.get_pset(sp, "Pset_SpaceCommon") or {}).get("Reference") or "").upper()
        units += ref == "UNIT"
        parking += ref == "PARKING"
    scale = uu.calculate_unit_scale(model)
    levels = sorted(float(s.Elevation or 0) * scale for s in of("IfcBuildingStorey"))
    frame, stairs = materials("IfcColumn", "IfcBeam"), materials("IfcStair")
    # FACADE-SCOPE: who builds the stairs follows the MATERIAL, and a material has three states, not
    # two. `steel_stairs` alone could not tell concrete stairs from stairs whose material nobody
    # recorded — the first assigns the work to the concrete package, the second is a DECISION. Steel
    # wins a composite pan-and-fill stair, because the metals sub fabricates and erects it.
    stair_material = "steel" if "steel" in stairs else "concrete" if "concrete" in stairs else ""
    return {"counts": {k: v for k, v in counts.items() if v}, "units": units, "parking": parking,
            "steel_frame": "steel" in frame, "steel_stairs": stair_material == "steel",
            "stair_material": stair_material,
            "stairs": counts["IfcStair"], "elevators": counts["IfcTransportElement"],
            "top_floor_m": round(levels[-1] - min(0.0, levels[0]), 2) if levels else 0.0,
            "high_rise": bool(levels) and levels[-1] > HIGH_RISE_M}


def needed(facts: dict, facade: str | None = None) -> list[dict[str, Any]]:
    """The trades this building needs, each with its basis and the reason in words.

    `facade` is the chosen exterior wall system (`FACADE_SYSTEMS`) or None. Masonry is a trade only
    when the facade IS masonry: writing a masonry package for a curtain-wall tower would default the
    one decision this module refuses to default, and leaving Division 04 out of `TRADES` altogether —
    which is what shipped — made the masonry sections unreachable by every arm of `coverage`."""
    out = []
    for div, name, trade, disc, code in TRADES:
        n = sum(facts["counts"].get(c, 0) for c in _EVIDENCE.get(div, ()))
        if (div == "14" and not facts["elevators"]) or (div == "11" and not facts["units"]):
            continue
        if div == "04" and facade != "masonry":
            continue
        why = f"{n:,} elements in the model" if n else "Needed for a new building; not drawn yet"
        basis = "model" if n else "building type"
        if facade and div == FACADE_SYSTEMS[facade]["division"]:
            why += f"; carries the {FACADE_SYSTEMS[facade]['label']} exterior wall"
            if div == "04":                      # masonry exists for no other reason on this building
                why, basis = f"Exterior wall is {FACADE_SYSTEMS[facade]['label']}", "design standard"
        out.append({"division": div, "name": name, "trade": trade, "discipline": disc, "cost_code": code,
                    "basis": basis, "why": why})
    return out


def stair_material(f: dict) -> str:
    """"steel", "concrete", or "" when the model has stairs and records no material for them.

    Read through here and never off `steel_stairs`, which cannot tell the third state from the
    second: a hand-built facts dict from before FACADE-SCOPE has no `stair_material` at all, and
    falling back to `steel_stairs` makes its concrete-or-unknown stairs read as unknown, which is
    what the old `decisions` note already said about them."""
    return str(f.get("stair_material") or ("steel" if f.get("steel_stairs") else ""))


def _rules(f: dict, facade: str | None = None) -> dict[str, tuple[bool, str]]:
    """section -> (applies, why) where the building decides and the catalog default does not."""
    home, steel, high = bool(f["units"]), f["steel_frame"], f["high_rise"]
    frame = "steel frame" if steel else "no steel frame in the model"
    lot = "surface parking in the model" if f["parking"] else "no parking in the model"
    tall = "over 75 ft to the top floor" if high else "top floor is under 75 ft"
    flat = "apartments" if home else "no apartments in the model"
    mat = stair_material(f)
    stair = {"steel": "steel stairs in the model", "concrete": "concrete stairs — the concrete package "
             "pours them, so Metals carries the railings and not the flight",
             "": "the model has no stair material, so who builds them is undecided"}[mat]
    # FACADE-SCOPE: exactly the chosen system's cladding applies. With no choice every facade section
    # is off and `coverage.unassigned` is what says the cladding is in nobody's contract — the old
    # code left two of them applying by catalog default in a division no package could exist for.
    chosen = set(FACADE_SYSTEMS[facade]["sections"]) if facade else set()
    wall = (f"exterior wall is {FACADE_SYSTEMS[facade]['label']}" if facade
            else "exterior wall system not chosen yet")
    return {
        **{c: (c in chosen, wall) for c in FACADE_SECTIONS},
        **dict.fromkeys(("051200", "052100", "053100", "078100"), (steel, frame)),
        "055100": (mat == "steel", stair), "055213": (bool(f["stairs"]), "stair railings"),
        **dict.fromkeys(("062023", "064116", "093013"), (home, flat)),
        "071300": (bool(f["elevators"]), "elevator pit" if f["elevators"] else "no elevator"),
        "102113": (not home, "private bathrooms" if home else "shared toilet rooms"),
        "101400": (True, "room and exit signs"),
        "142100": (bool(f["elevators"]), "elevators"),
        "211316": (False, "no unheated space identified"),
        "263213": (high, tall), "263600": (high, tall),
        **{c: (bool(f["parking"]), lot) for c in ("321216", "321723")},
    }


def _applies(code: str, rules: dict) -> bool:
    return rules[code][0] if code in rules else _BY_CODE[code]["default"]


def sections_for(division: str, facts: dict, facade: str | None = None) -> list[str]:
    """Section codes a trade's scope carries: its division's, plus its share of `OWN_WORK`."""
    rules = _rules(facts, facade)
    return [s["code"] for s in SECTIONS if not s["universal"] and _applies(s["code"], rules)
            and (s["division"] == division or (s["code"] in OWN_WORK and division in s["related"]))]


def clauses_for(division: str, facts: dict, facade: str | None = None) -> list[str]:
    """Exhibit A clause ids for a trade: the library's defaults, adjusted to the building."""
    home, steel, high = bool(facts["units"]), facts["steel_frame"], facts["high_rise"]
    # FACADE-SCOPE: the chosen wall system turns its own clauses on. `d08.incl.glazing` already named
    # "entrance, storefront and curtain wall" by default, so the glazed facade had the words and no
    # section; a panel facade had neither, and masonry had eight clauses nothing ever printed.
    facade_on = dict.fromkeys(
        (c for v in FACADE_SYSTEMS.values() for c in v["clauses"]), False)
    if facade:
        facade_on |= dict.fromkeys(FACADE_SYSTEMS[facade]["clauses"], True)
    toggles = {
        **facade_on,
        # Stairs follow the material. The metals sub's misc-metals clause names stairs whatever they
        # are made of, so on a concrete stair this exclusion hands the flight to Division 03 by name.
        "d05.excl.concrete_stairs": stair_material(facts) == "concrete",
        "d05.incl.structural_steel": steel, "d05.incl.connection_design": steel,
        "d05.incl.erection_engineering": steel, "d05.excl.fireproofing": steel, "d07.incl.fireproofing": steel,
        "d09.incl.tile": home, "d10.incl.signage_permits": True, "d26.incl.generator": high,
        "d21.incl.fire_pump": False,                      # a decision: it turns on the hydrant flow test
        "d21.excl.power_wiring": False,                   # only speaks to the fire pump
        "d32.incl.paving": True,
    }
    return [c["id"] for c in sl.CLAUSES if c.get("division") == division
            and c["category"] in sl.EXHIBIT_CATEGORIES and toggles.get(c["id"], bool(c.get("default")))]


def decisions(facts: dict, facade: str | None = None, ruled_out: list[str] | None = None,
              conflict: list[str] | None = None) -> list[str]:
    """What the model cannot settle and somebody must, before these scopes go out."""
    out = []
    if facade:
        out.append(f"Exterior wall system: {FACADE_SYSTEMS[facade]['label']}, from an approved design "
                   f"standard. Division {FACADE_SYSTEMS[facade]['division']} carries the cladding. Change the "
                   f"standard and write the scopes again to move it.")
    else:
        systems = ", ".join(v["label"] for v in FACADE_SYSTEMS.values())
        note = (f" Ruled out so far: {', '.join(ruled_out)}." if ruled_out else "")
        out.append(f"Exterior wall system: {systems}. No package carries the facade cladding yet. Approve a "
                   f"design standard whose spec reference is the cladding section — "
                   f"{', '.join(section_number(c) for c in sorted(FACADE_SECTIONS))} — and it will be written "
                   f"into that trade's scope.{note}")
    if conflict:
        out.append(f"Exterior wall system: {len(conflict)} systems are approved at once "
                   f"({', '.join(conflict)}). A building has one wall; settle which, or the cladding goes "
                   f"into two contracts.")
    out += ["Foundations: earthwork assumes ordinary excavation. Piles or piers need the geotechnical report.",
            "Fire pump: depends on the hydrant flow test. If one is needed, add it to Fire Protection and Electrical.",
            "Existing structures: if the lot has a building, add a demolition and abatement package."]
    mat = stair_material(facts)
    if facts["stairs"] and not mat:
        out.append("Stairs: the model records no material for them, so nobody can be given the flight. The "
                   "Metals clause for miscellaneous metals names stairs either way. Set the stair material "
                   "in the model — steel goes to Metals with section 05 51 00, concrete to the Concrete "
                   "package — or settle who builds them by hand.")
    return out


# --- the register ------------------------------------------------------------
def section_number(code: str) -> str:
    return f"{code[:2]} {code[2:4]} {code[4:]}"


def section_title(code: str) -> str:
    return _BY_CODE[code]["title"]


def _codes(text: Any) -> list[str]:
    """Six-digit section codes in free text: `07 84 13`, `078413` or `07.84.13`."""
    return ["".join(m) for m in re.findall(r"(?<!\d)(\d{2})[ .]?(\d{2})[ .]?(\d{2})(?!\d)", str(text or ""))]


def package_sections(data: dict, numbers: dict[str, str]) -> list[str]:
    """Codes a bid package claims. `spec_sections` is a table of references in the register, and free
    text in older or imported records; both count, so a hand-typed section is not reported as a gap."""
    raw = data.get("spec_sections")
    codes: list[str] = []
    for row in raw if isinstance(raw, list) else [raw]:
        if isinstance(row, dict):
            ref = str(row.get("spec_section") or "")
            codes += _codes(numbers.get(ref, ref)) or _codes(row.get("note"))
        else:
            codes += _codes(row)
    return list(dict.fromkeys(codes))


def _section_numbers(db: Session, pid: str) -> dict[str, str]:
    if "spec_section" not in me.TABLES:
        return {}
    return {r["id"]: str((r.get("data") or {}).get("section_number") or "")
            for r in me.list_records(db, "spec_section", pid, limit=100_000)}


def _division(data: dict) -> str | None:
    trade = str(data.get("trade") or "").strip()
    if m := re.match(r"(\d{2})\b", trade):
        return m.group(1)
    return sl.division_for_trade(trade)


def _packages(db: Session, pid: str) -> list[dict[str, Any]]:
    numbers = _section_numbers(db, pid)
    out = []
    for r in me.list_records(db, "bid_package", pid, limit=100_000):
        d = r.get("data") or {}
        out.append({"id": r["id"], "ref": r.get("ref"), "name": d.get("name") or r.get("ref") or "package",
                    "trade": d.get("trade"), "division": _division(d), "sections": package_sections(d, numbers),
                    "clauses": [c for c in d.get("scope_clauses") or [] if isinstance(c, str)],
                    "budget": d.get("budget"), "basis": d.get("scope_basis")})
    return out


def facade_choice(db: Session, pid: str) -> dict[str, Any]:
    """FACADE-SCOPE: which exterior wall system this project has settled on, and which it has ruled out.

    A `design_standard` row whose `spec_reference` names one of `FACADE_SECTIONS` IS the choice:
    `approved` or `preferred` picks that system, `prohibited` rules it out. Stored there rather than in
    a new project column because that register is already per-project, already authorable from a screen
    and already carries a MasterFormat reference — the choice had a home, so it did not need one.

    Two different systems approved is not resolved here and not defaulted: a building has one wall, so
    it comes back as `conflict` and `decisions` says so. Guessing between them is exactly the defaulting
    this module refuses, and picking "the first" would make the answer depend on insertion order."""
    if "design_standard" not in me.TABLES:
        return {"system": None, "basis": "", "ruled_out": [], "conflict": []}
    by_section = {c: name for name, v in FACADE_SYSTEMS.items() for c in v["sections"]}
    picked: dict[str, str] = {}
    ruled: set[str] = set()
    for r in me.list_records(db, "design_standard", pid, limit=100_000):
        d = r.get("data") or {}
        status = str(d.get("status") or "").strip().lower()
        for code in _codes(d.get("spec_reference")):
            sysname = by_section.get(code)
            if not sysname:
                continue
            if status == "prohibited":
                ruled.add(sysname)
            elif status in ("approved", "preferred"):
                picked.setdefault(sysname, str(d.get("name") or r.get("ref") or "design standard"))
    live = {k: v for k, v in picked.items() if k not in ruled}
    labels = sorted(FACADE_SYSTEMS[k]["label"] for k in live)
    if len(live) != 1:
        return {"system": None, "basis": "", "ruled_out": sorted(FACADE_SYSTEMS[k]["label"] for k in ruled),
                "conflict": labels if len(live) > 1 else []}
    system, basis = next(iter(live.items()))
    return {"system": system, "basis": basis,
            "ruled_out": sorted(FACADE_SYSTEMS[k]["label"] for k in ruled), "conflict": []}


def create(db: Session, pid: str, facts: dict, actor: str, party: str | None = "GC", *,
           new_cost_codes: bool = False) -> dict[str, Any]:
    """Write a bid package for every needed trade that has none. Existing packages are never touched, so
    this is safe to run again after the model changes. The caller owns the commit.

    `new_cost_codes` also opens a cost code for a trade that has none, with no budget against it. Only a
    freshly generated project asks for that: on a real job the chart of accounts is the user's."""
    present = {p["division"] for p in _packages(db, pid)}
    codes = {str((r.get("data") or {}).get("code") or ""): r["id"]
             for r in me.list_records(db, "cost_code", pid, limit=100_000)} if "cost_code" in me.TABLES else {}
    budgets: dict[str, float] = {}
    if "budget" in me.TABLES:
        for r in me.list_records(db, "budget", pid, limit=100_000):
            d = r.get("data") or {}
            budgets[str(d.get("cost_code") or "")] = float(d.get("revised") or 0)
    by_code = {"".join(_codes(n)[:1]): i for i, n in _section_numbers(db, pid).items() if _codes(n)}
    made, skipped = [], []
    choice = facade_choice(db, pid)
    facade = choice["system"]
    todo = needed(facts, facade)
    disc = {t["division"]: t["discipline"] for t in todo}
    for t in todo:
        div = t["division"]
        if div in present:
            skipped.append(t["name"])
            continue
        # The starter budget's 05 line is structural steel. Railings on a concrete frame are not that.
        metals = div == "05" and not facts["steel_frame"]
        cc = None if metals else codes.get(t["cost_code"] or "")
        if not cc and new_cost_codes:
            cc = me.create_record(db, "cost_code", pid, {"data": {
                "code": "05-5000" if metals else f"{div}-0000", "division": div,
                "description": "Metal Fabrications" if metals else t["name"]}}, actor, party, commit=False)["id"]
        data = {"name": t["name"], "trade": t["trade"], "discipline": t["discipline"],
                "scope": f"See Exhibit A. {t['why']}.", "scope_clauses": clauses_for(div, facts, facade),
                "scope_basis": t["basis"]}
        if cc:
            data.update(cost_code=cc, budget=budgets.get(cc) or None)
        rec = me.create_record(db, "bid_package", pid, {"data": data}, actor, party, commit=False)
        rows = []
        for code in sections_for(div, facts, facade):
            s = _BY_CODE[code]
            if code not in by_code:
                by_code[code] = me.create_record(db, "spec_section", pid, {"data": {
                    "section_number": section_number(code), "title": s["title"],
                    "division": f"{s['division']} — {sl.division_name(s['division'])}",
                    "discipline": disc.get(s["division"], t["discipline"]),
                    **({"bid_package": rec["id"]} if s["division"] == div else {}),
                }}, actor, party, commit=False)["id"]
            elif s["division"] == div:               # another trade cited it first; its owner claims it now
                cur = me.get_record(db, "spec_section", pid, by_code[code])
                if not (cur.get("data") or {}).get("bid_package"):
                    me.update_record(db, "spec_section", pid, by_code[code], {"bid_package": rec["id"]},
                                     actor, party, commit=False)
            rows.append({"spec_section": by_code[code],
                         "note": s["title"] if s["division"] == div else f"{s['title']} (this trade's own work)"})
        me.update_record(db, "bid_package", pid, rec["id"], {"spec_sections": rows}, actor, party, commit=False)
        made.append(t["name"])
    return {"created": made, "already_present": skipped, "facade": facade,
            "decisions": decisions(facts, facade, choice["ruled_out"], choice["conflict"])}


# --- the check ---------------------------------------------------------------
_DIVISIONS = re.compile(r"\bDivisions?\s+(\d{1,2}(?:(?:\s*,\s*|\s+and\s+|\s+or\s+)\d{1,2})*)")
_NAMED = {"concrete": "03", "masonry": "04", "metals": "05", "structural steel": "05", "roofing": "07",
          "painting": "09", "drywall": "09", "plumbing": "22", "mechanical": "23", "hvac": "23",
          "electrical": "26", "earthwork": "31", "site utilities": "33"}
_SUBS = re.compile(r"\bby the ([A-Z][^.;]*?) Subcontractors?\b")


def handed_to(text: str) -> set[str]:
    """Divisions an exclusion gives its work to: by number, or by the trade's name."""
    found = {n.zfill(2) for m in _DIVISIONS.finditer(text) for n in re.findall(r"\d{1,2}", m.group(1))}
    for m in _SUBS.finditer(text):
        found |= {d for name, d in _NAMED.items() if re.search(rf"\b{name}\b", m.group(1).lower())}
    return found


def coverage(db: Session, pid: str, facts: dict | None) -> dict[str, Any]:
    """Line the packages up against the building. Without a model (`facts` None) the check still compares
    the packages with each other, and says that it could not test for missing trades."""
    pkgs = _packages(db, pid)
    known = [p for p in pkgs if p["division"]]
    present = {p["division"] for p in known}
    claims: dict[str, list[str]] = {}
    for p in pkgs:
        for c in p["sections"]:
            claims.setdefault(c, []).append(p["name"])

    choice = facade_choice(db, pid)
    facade = choice["system"]
    trades = needed(facts, facade) if facts else []
    missing = [{**t, "sections": sum(1 for c in sections_for(t["division"], facts, facade)
                                     if _BY_CODE[c]["division"] == t["division"])}
               for t in trades if t["division"] not in present] if facts else []
    rules = _rules(facts, facade) if facts else {}
    #: FACADE-SCOPE: a trade that could be written for this building, whether or not it has been.
    #: `gaps` below asks `div in present`, so it can only ever report a section in a division that
    #: already HAS a package — which is why `unassigned` has to exist separately.
    coverable = {t["division"] for t in trades} | present
    gaps, seam_gaps, overlaps, shared, unassigned, wrong_wall = [], [], [], [], [], []
    for s in SECTIONS:
        code, div = s["code"], s["division"]
        if s["universal"]:
            continue
        by = claims.get(code, [])
        row = {"section": section_number(code), "title": s["title"], "division": div, "packages": by}
        if not by and div in present and _applies(code, rules):
            gaps.append(row)
        elif not by and div not in coverable and _applies(code, rules):
            # FACADE-SCOPE: the section applies by this module's own rules and sits in a division no
            # package covers and no trade rule would ever create, so `gaps` cannot see it and
            # `missing_trades` cannot either — it is work in nobody's contract that the check whose
            # whole job is to find work in nobody's contract reported as nothing. Measured at FIVE
            # sections across three divisions on a fully generated set whose finding count was 0:
            # selective demolition, two masonry, two integrated automation. Two of the three were
            # named in `decisions` as prose, which is a check that can only report good news; the
            # third was named nowhere, so nobody had ever been told the building controls were
            # unassigned. A DECISION RECORDED AS PROSE IS A CHECK THAT CANNOT FIRE.
            unassigned.append({**row, "division_name": sl.division_name(div)})
        elif len(by) > 1:
            (shared if code in OWN_WORK else overlaps).append(row)
        if by and code in FACADE_SECTIONS and not _applies(code, rules):
            # FACADE-SCOPE: `create` never removes a package, which is right — it must be safe to run
            # again after the model changes. The consequence is that CHANGING the facade leaves the old
            # system's package behind still carrying its cladding, and no other arm can see that: the
            # section is claimed, so it is not a `gap`; one package claims it, so it is not an
            # `overlap`; its division has a package, so it is not `unassigned`. Found by writing the
            # test for the choice, not by reading the code — a package for a wall this building is no
            # longer getting is somebody's contract for work that does not exist.
            wrong_wall.append({**row, "chosen": facade})
        if code in OWN_WORK and _applies(code, rules):      # a trade that dropped its share of a shared section
            lost = [p["name"] for p in known if p["division"] in s["related"] and code not in p["sections"]
                    and p["sections"]]
            if lost:
                seam_gaps.append({**row, "packages": lost})
    for code, by in claims.items():                     # hand-typed sections the catalog does not know
        if code not in _BY_CODE and len(by) > 1:
            overlaps.append({"section": section_number(code), "title": "", "division": code[:2], "packages": by})

    twice: dict[str, list[str]] = {}
    for p in known:
        twice.setdefault(p["division"], []).append(p["name"])
    handoffs, unnamed = [], []
    for p in known:
        for c in sl.exhibit_clauses(p["clauses"] or None, p["trade"]):
            if c["category"] != "Exclusions":
                continue
            for d in sorted(handed_to(c["body"]) - present - {p["division"]}):
                handoffs.append({"package": p["name"], "division": d, "division_name": sl.division_name(d),
                                 "text": c["body"]})
            if re.search(r"\bby others\b", c["body"]) and not handed_to(c["body"]):
                unnamed.append({"package": p["name"], "text": c["body"]})
    found = (len(missing) + len(gaps) + len(seam_gaps) + len(overlaps) + len(handoffs)
             + len(unassigned) + len(wrong_wall))
    return {
        "packages": [{k: p[k] for k in ("id", "ref", "name", "trade", "division", "budget", "basis")}
                     | {"section_count": len(p["sections"])} for p in pkgs],
        "model_checked": facts is not None, "finding_count": found,
        "missing_trades": missing, "gaps": gaps, "dropped_shared": seam_gaps, "overlaps": overlaps,
        "shared": shared, "handoffs": handoffs, "by_others": unnamed, "unassigned": unassigned,
        "wrong_facade": wrong_wall,
        "facade": facade, "facade_basis": choice["basis"], "facade_ruled_out": choice["ruled_out"],
        "same_division": [{"division": d, "packages": n} for d, n in sorted(twice.items()) if len(n) > 1],
        "unrecognised": [p["name"] for p in pkgs if not p["division"]],
        "unbudgeted": [p["name"] for p in pkgs if not p["budget"]],
        "decisions": (decisions(facts, facade, choice["ruled_out"], choice["conflict"])
                      if facts else []),
        "note": "Advisory. It compares what the scopes say with the building and the section catalog; it does "
                "not read drawings or specifications. A contractor or estimator should review every scope, and a "
                "lawyer every contract, before it goes out.",
    }

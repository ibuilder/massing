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
never defaulted into somebody's contract. `choose` settles two of them, the exterior wall and the stairs,
and rewrites only the lines that turn on the choice. Coverage reports what the documents say. Buyout decides.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from . import modules as me
from . import scope_choices as sc
from . import scope_library as sl
from .scope_sections import SECTIONS as _CATALOG

SECTIONS = sorted([*_CATALOG, *sc.SECTIONS], key=lambda s: s["code"])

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

#: Needed only when the exterior wall is masonry, which the model does not say.
MASONRY = ("04", "Masonry", "Masonry", "Architectural", None)

#: Which IFC classes are evidence for a trade. Anything absent here rests on the building type.
_EVIDENCE: dict[str, tuple[str, ...]] = {
    "03": ("IfcSlab", "IfcColumn", "IfcBeam", "IfcFooting"), "05": ("IfcStair", "IfcRailing", "IfcMember"),
    "08": ("IfcDoor", "IfcWindow", "IfcCurtainWall"), "09": ("IfcWall", "IfcCovering"),
    "14": ("IfcTransportElement",), "21": ("IfcFireSuppressionTerminal",),
    "22": ("IfcPipeSegment", "IfcSanitaryTerminal"),
    "23": ("IfcDuctSegment", "IfcFlowTerminal", "IfcAirTerminal", "IfcUnitaryEquipment", "IfcAirToAirHeatRecovery"),
    "26": ("IfcLightFixture", "IfcOutlet", "IfcCableSegment", "IfcCableCarrierSegment", "IfcElectricDistributionBoard"), "07": ("IfcRoof",),
}


#: A pipe in one of these systems is another trade's work: system type -> the class it counts with.
_NOT_PLUMBING = {"FIREPROTECTION": "IfcFireSuppressionTerminal", "REFRIGERATION": "IfcUnitaryEquipment", "AIRCONDITIONING": "IfcUnitaryEquipment"}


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
    # every sprinkler, bath and air terminal is also a flow terminal; only a plain one is evidence for the ducts
    counts["IfcFlowTerminal"] = sum(e.is_a() == "IfcFlowTerminal" for e in of("IfcFlowTerminal"))
    moved: set[int] = set()                  # a pipe can be in several systems, and moves once
    for system in of("IfcDistributionSystem"):
        if trade := _NOT_PLUMBING.get(system.PredefinedType or ""):
            pipes = {e.id() for rel in system.IsGroupedBy for e in rel.RelatedObjects if e.is_a("IfcPipeSegment")} - moved
            moved |= pipes
            counts["IfcPipeSegment"] -= len(pipes)
            counts[trade] += len(pipes)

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
    return {"counts": {k: v for k, v in counts.items() if v}, "units": units, "parking": parking,
            "mat": any(s.ObjectType == "MAT" for s in of("IfcSlab")),
            "steel_frame": "steel" in frame, "steel_stairs": "steel" in stairs,
            "stairs": counts["IfcStair"], "elevators": counts["IfcTransportElement"],
            "top_floor_m": round(levels[-1] - min(0.0, levels[0]), 2) if levels else 0.0,
            "high_rise": bool(levels) and levels[-1] > HIGH_RISE_M}


def needed(facts: dict) -> list[dict[str, Any]]:
    """The trades this building needs, each with its basis and the reason in words."""
    out = []
    trades = sorted([*TRADES, MASONRY]) if facts.get("wall_system") == "masonry" else TRADES
    for div, name, trade, disc, code in trades:
        n = sum(facts["counts"].get(c, 0) for c in _EVIDENCE.get(div, ()))
        if (div == "14" and not facts["elevators"]) or (div == "11" and not facts["units"]):
            continue
        out.append({"division": div, "name": name, "trade": trade, "discipline": disc, "cost_code": code,
                    "basis": "model" if n else "building type",
                    "why": f"{n:,} elements in the model" if n else "Needed for a new building; not drawn yet"})
    return out


def _rules(f: dict) -> dict[str, tuple[bool, str]]:
    """section -> (applies, why) where the building decides and the catalog default does not."""
    home, steel, high = bool(f["units"]), f["steel_frame"], f["high_rise"]
    frame = "steel frame" if steel else "no steel frame in the model"
    lot = "surface parking in the model" if f["parking"] else "no parking in the model"
    tall = "over 75 ft to the top floor" if high else "top floor is under 75 ft"
    flat = "apartments" if home else "no apartments in the model"
    stair = "steel stairs in the model" if f["steel_stairs"] else "no steel stairs in the model"
    wall, by = f.get("wall_system"), f.get("stairs_by")
    metal_stairs = by == "metals" or (by is None and f["steel_stairs"])
    said = f"exterior wall chosen: {wall}" if wall else "exterior wall not chosen"
    return {
        **dict.fromkeys(("051200", "052100", "053100", "078100"), (steel, frame)),
        "055100": (metal_stairs, f"stairs by {by}" if by else stair), "055213": (bool(f["stairs"]), "stair railings"),
        **dict.fromkeys(("062023", "064116", "093013"), (home, flat)),
        "074200": (wall == "panel", said), "084413": (wall == "curtain_wall", said),
        "085113": (wall in ("masonry", "panel"), said),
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


def sections_for(division: str, facts: dict) -> list[str]:
    """Section codes a trade's scope carries: its division's, plus its share of `OWN_WORK`."""
    rules = _rules(facts)
    return [s["code"] for s in SECTIONS if not s["universal"] and _applies(s["code"], rules)
            and (s["division"] == division or (s["code"] in OWN_WORK and division in s["related"]))]


def clauses_for(division: str, facts: dict) -> list[str]:
    """Exhibit A clause ids for a trade: the library's defaults, adjusted to the building."""
    home, steel, high = bool(facts["units"]), facts["steel_frame"], facts["high_rise"]
    toggles = {
        **sc.toggles(facts.get("wall_system"), facts.get("stairs_by")),
        "d05.incl.structural_steel": steel, "d05.incl.connection_design": steel,
        "d05.incl.erection_engineering": steel, "d05.excl.fireproofing": steel, "d07.incl.fireproofing": steel,
        "d09.incl.tile": home, "d10.incl.signage_permits": True, "d26.incl.generator": high,
        "d21.incl.fire_pump": False,                      # a decision: it turns on the hydrant flow test
        "d21.excl.power_wiring": False,                   # only speaks to the fire pump
        "d32.incl.paving": True,
    }
    return [c["id"] for c in sl.CLAUSES if c.get("division") == division
            and c["category"] in sl.EXHIBIT_CATEGORIES and toggles.get(c["id"], bool(c.get("default")))]


def decisions(facts: dict) -> list[str]:
    """What the model cannot settle and somebody must, before these scopes go out."""
    wall = facts.get("wall_system")
    first = "Exterior wall system: masonry, panel or curtain wall. No package carries the facade cladding yet."
    if wall:
        first = "" if wall == "curtain_wall" else (
            f"Wall behind the {'masonry' if wall == 'masonry' else 'panels'}: studs and sheathing, or block. "
            "No package names it yet.")
    out = [*([first] if first else []),
           "Foundations: earthwork assumes ordinary excavation. Piles or piers need the geotechnical report."
           + (" Confirm what soil the footings in the model were sized for." if facts["counts"].get("IfcFooting") or facts.get("mat") else ""),
           "Fire pump: depends on the hydrant flow test. If one is needed, add it to Fire Protection and Electrical.",
           "Existing structures: if the lot has a building, add a demolition and abatement package."]
    if not facts.get("stairs_by") and not facts["steel_stairs"] and facts["stairs"]:
        out.append("Stairs: the model does not show steel stairs, so no package has a stair section, but the "
                   "Metals clause for miscellaneous metals still names stairs. Settle who builds them.")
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
                    "budget": d.get("budget"), "basis": d.get("scope_basis"), "state": r.get("workflow_state"),
                    "choice": {k: d[k] for k, options in sc.CARRIER.items() if d.get(k) in options}})
    return out


def choices(pkgs: list[dict]) -> dict[str, str | None]:
    """The choices made so far. Each is stored on the package that carries it, so deleting that package
    reopens the question instead of leaving an answer nobody is contracted for."""
    made: dict[str, str | None] = dict.fromkeys(sc.CARRIER)
    for p in pkgs:
        made |= p["choice"]
    return made


def _spec_row(db: Session, pid: str, code: str, div: str, package: str, by_code: dict[str, str], discipline: str,
              actor: str, party: str | None) -> dict[str, str]:
    """The package's line for a section, opening the specification record or claiming an unclaimed one."""
    s = _BY_CODE[code]
    own = s["division"] == div
    if code not in by_code:
        by_code[code] = me.create_record(db, "spec_section", pid, {"data": {
            "section_number": section_number(code), "title": s["title"],
            "division": f"{s['division']} — {sl.division_name(s['division'])}", "discipline": discipline,
            **({"bid_package": package} if own else {})}}, actor, party, commit=False)["id"]
    elif own:                                        # another trade cited it first; its owner claims it now
        cur = me.get_record(db, "spec_section", pid, by_code[code])
        if not (cur.get("data") or {}).get("bid_package"):
            me.update_record(db, "spec_section", pid, by_code[code], {"bid_package": package}, actor, party,
                             commit=False)
    return {"spec_section": by_code[code], "note": s["title"] if own else f"{s['title']} (this trade's own work)"}


def _by_code(db: Session, pid: str) -> dict[str, str]:
    return {"".join(_codes(n)[:1]): i for i, n in _section_numbers(db, pid).items() if _codes(n)}


def create(db: Session, pid: str, facts: dict, actor: str, party: str | None = "GC", *,
           new_cost_codes: bool = False, only: set[str] | None = None) -> dict[str, Any]:
    """Write a bid package for every needed trade that has none. Existing packages are never touched, so
    this is safe to run again after the model changes. The caller owns the commit.

    `new_cost_codes` also opens a cost code for a trade that has none, with no budget against it. Only a
    freshly generated project asks for that: on a real job the chart of accounts is the user's.
    `only` limits it to those divisions."""
    pkgs = _packages(db, pid)
    present = {p["division"] for p in pkgs}
    facts = {**choices(pkgs), **facts}
    codes = {str((r.get("data") or {}).get("code") or ""): r["id"]
             for r in me.list_records(db, "cost_code", pid, limit=100_000)} if "cost_code" in me.TABLES else {}
    budgets: dict[str, float] = {}
    if "budget" in me.TABLES:
        for r in me.list_records(db, "budget", pid, limit=100_000):
            d = r.get("data") or {}
            budgets[str(d.get("cost_code") or "")] = float(d.get("revised") or 0)
    by_code = _by_code(db, pid)
    made, skipped = [], []
    todo = needed(facts)
    disc = {t["division"]: t["discipline"] for t in todo}
    todo = [t for t in todo if only is None or t["division"] in only]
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
                "scope": f"See Exhibit A. {t['why']}.", "scope_clauses": clauses_for(div, facts),
                "scope_basis": t["basis"]}
        if cc:
            data.update(cost_code=cc, budget=budgets.get(cc) or None)
        rec = me.create_record(db, "bid_package", pid, {"data": data}, actor, party, commit=False)
        rows = [_spec_row(db, pid, code, div, rec["id"], by_code,
                          disc.get(_BY_CODE[code]["division"], t["discipline"]), actor, party)
                for code in sections_for(div, facts)]
        me.update_record(db, "bid_package", pid, rec["id"], {"spec_sections": rows}, actor, party, commit=False)
        made.append(t["name"])
    return {"created": made, "already_present": skipped, "decisions": decisions(facts)}


class ScopesOut(Exception):
    """The choice would rewrite a package bidders have already priced."""


def choose(db: Session, pid: str, facts: dict, actor: str, party: str | None = "GC", *, wall_system: str | None = None,
           stairs_by: str | None = None) -> dict[str, Any]:
    """Record a choice and rewrite the packages it touches: only the sections and clauses that differ
    between the old answer and the new one, so other edits to a package survive. The package that carries
    the work is written if the project has none. Raises `ScopesOut`, before writing anything, when an
    affected package is closed or has a bid. The caller owns the commit."""
    pkgs = _packages(db, pid)
    old = choices(pkgs)
    new = old | {k: v for k, v in (("wall_system", wall_system), ("stairs_by", stairs_by)) if v}
    moved = [k for k in new if new[k] != old[k]]
    before, after = {**facts, **old}, {**facts, **new}
    edits: list[tuple[dict, set[str], set[str], set[str], set[str]]] = []
    carriers = {k: sc.CARRIER[k][str(new[k])] for k in moved}
    first: dict[str, dict] = {}
    for p in pkgs:
        div = p["division"]
        lead = bool(div) and first.setdefault(div, p) is p           # a second package never gains the work too
        add_s = drop_s = add_c = drop_c = set()
        if div and div != "04":                                      # a masonry package may hold other masonry
            s0, s1 = set(sections_for(div, before)), set(sections_for(div, after))
            c0, c1 = set(clauses_for(div, before)), set(clauses_for(div, after))
            held = set(p["clauses"] or (c["id"] for c in sl.exhibit_clauses(None, p["trade"])))
            drop_s, drop_c = (s0 - s1) & set(p["sections"]), (c0 - c1) & held
            if lead:
                add_s, add_c = s1 - s0 - set(p["sections"]), c1 - c0 - held
        mark = any(k in p["choice"] or (lead and carriers[k] == div) for k in moved)
        if add_s or drop_s or add_c or drop_c or mark:
            edits.append((p, add_s, drop_s, add_c, drop_c))
    bids = {str((r.get("data") or {}).get("package") or "") for r in
            me.list_records(db, "bid_submission", pid, limit=100_000)} if "bid_submission" in me.TABLES else set()
    if out := [p["name"] for p, *_ in edits if p["id"] in bids or p["state"] not in (None, "open")]:
        raise ScopesOut(", ".join(out))

    made = create(db, pid, after, actor, party, only=set(carriers.values()) - set(first))["created"]
    by_code = _by_code(db, pid)
    disc = {t["division"]: t["discipline"] for t in needed(after)}
    for p, add_s, drop_s, add_c, drop_c in edits:
        patch: dict[str, Any] = {k: None for k in moved if k in p["choice"]}
        if add_s or drop_s:
            raw = (me.get_record(db, "bid_package", pid, p["id"]).get("data") or {}).get("spec_sections")
            rows = raw if isinstance(raw, list) else [{"note": str(raw)}] if raw else []
            numbers = _section_numbers(db, pid)
            keep = []
            for row in rows:
                held_codes = package_sections({"spec_sections": [row]}, numbers)
                if not (held_codes and set(held_codes) <= drop_s):
                    keep.append(row)
            patch["spec_sections"] = keep + [_spec_row(db, pid, c, p["division"], p["id"], by_code,
                                                       disc.get(p["division"], "Architectural"), actor, party)
                                             for c in sorted(add_s)]
            for c in drop_s & set(by_code):                          # the specification no longer has an owner
                spec = me.get_record(db, "spec_section", pid, by_code[c])
                if (spec.get("data") or {}).get("bid_package") == p["id"]:
                    me.update_record(db, "spec_section", pid, by_code[c], {"bid_package": None}, actor, party,
                                     commit=False)
        if add_c or drop_c:
            patch["scope_clauses"] = _reworded(p, add_c, drop_c)
        me.update_record(db, "bid_package", pid, p["id"], patch, actor, party, commit=False)
    now = {}
    for p in _packages(db, pid):
        now.setdefault(p["division"], p["id"])
    for k, div in carriers.items():
        me.update_record(db, "bid_package", pid, now[div], {k: new[k]}, actor, party, commit=False)
    return {"changed": [p["name"] for p, *_ in edits], "created": made}


def _reworded(p: dict, add: set[str], drop: set[str]) -> list[str]:
    """The package's clauses with some swapped. A new clause joins the end of its own category, because the
    exhibit numbers clauses by category in the order they come. A package that never chose clauses prints
    its trade's defaults, so those are the starting point."""
    ids = [i for i in p["clauses"] or [c["id"] for c in sl.exhibit_clauses(None, p["trade"])] if i not in drop]
    kind = {c["id"]: c["category"] for c in sl.CLAUSES}
    for i in [c["id"] for c in sl.CLAUSES if c["id"] in add]:
        same = [n for n, x in enumerate(ids) if kind.get(x) == kind[i]]
        ids.insert(same[-1] + 1 if same else (0 if kind[i] == "Scope" else len(ids)), i)
    return ids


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
    made = choices(pkgs)
    facts = {**made, **facts} if facts else None
    present = {p["division"] for p in known}
    claims: dict[str, list[str]] = {}
    for p in pkgs:
        for c in p["sections"]:
            claims.setdefault(c, []).append(p["name"])

    trades = needed(facts) if facts else []
    missing = [{**t, "sections": sum(1 for c in sections_for(t["division"], facts)
                                     if _BY_CODE[c]["division"] == t["division"])}
               for t in trades if t["division"] not in present] if facts else []
    rules = _rules(facts) if facts else {}
    gaps, seam_gaps, overlaps, shared = [], [], [], []
    for s in SECTIONS:
        code, div = s["code"], s["division"]
        if s["universal"]:
            continue
        by = claims.get(code, [])
        row = {"section": section_number(code), "title": s["title"], "division": div, "packages": by}
        if not by and div in present and _applies(code, rules):
            gaps.append(row)
        elif len(by) > 1:
            (shared if code in OWN_WORK else overlaps).append(row)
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
    decide = decisions(facts) if facts else []
    if made["wall_system"] not in (None, "masonry") and "04" in present:
        decide.insert(0, "Masonry still has a package, but the exterior wall is no longer masonry. Delete it unless "
                         "the building has other masonry.")
    found = len(missing) + len(gaps) + len(seam_gaps) + len(overlaps) + len(handoffs)
    return {
        "packages": [{k: p[k] for k in ("id", "ref", "name", "trade", "division", "budget", "basis")}
                     | {"section_count": len(p["sections"])} for p in pkgs],
        "model_checked": facts is not None, "finding_count": found,
        "missing_trades": missing, "gaps": gaps, "dropped_shared": seam_gaps, "overlaps": overlaps,
        "shared": shared, "handoffs": handoffs, "by_others": unnamed,
        "same_division": [{"division": d, "packages": n} for d, n in sorted(twice.items()) if len(n) > 1],
        "unrecognised": [p["name"] for p in pkgs if not p["division"]],
        "unbudgeted": [p["name"] for p in pkgs if not p["budget"]],
        "decisions": decide, "choices": made,
        "note": "Advisory. It compares what the scopes say with the building and the section catalog; it does "
                "not read drawings or specifications. A contractor or estimator should review every scope, and a "
                "lawyer every contract, before it goes out.",
    }

"""NYC early-design screen — a generated apartment floor measured against the city's own code numbers.

Scope, stated first because a screen that hides its edges reads as an approval: this is **not a code
review**. It checks the handful of provisions a massing model carries enough geometry to answer, and
every result names the section and the document it was read from. `NOT_COVERED` lists what was not
checked and is returned with every result.

Editions read 2026-12-28: 2022 NYC Building Code (ch. 10 as amended by LL 77/2023, ch. 12), 2022 NYC
Fire Code ch. 5, 2025 NYC Energy Conservation Code (enforced for applications from 2026-03-30), and
the Zoning Resolution ch. 23 after the December 2024 amendments. Numbers are facts of law; the prose
is ours — follow `source` for the text.

Status is `ok`, `fail`, or `verify`. `verify` is a result, not a gap in the code: it means the answer
turns on something the model does not know (street width, construction type, the energy path chosen).
"""
from __future__ import annotations

import math
import re
from typing import Any

FT, SF = 0.3048, 0.09290304
_DOB = "https://www.nyc.gov/assets/buildings/"
BC10 = _DOB + "codes-pdf/cons_codes_2022/2022BC_Chapter10_EgressWBwm.pdf"
BC18 = _DOB + "codes-pdf/cons_codes_2022/2022BC_Chapter18_SoilsFoundationsWBwm.pdf"
BC12 = _DOB + "codes-pdf/cons_codes_2022/2022BC_Chapter12_InteriorEnvironmentWBwm.pdf"
BC30 = _DOB + "codes-pdf/cons_codes_2022/2022BC_Chapter30_ElevatorsWBwm.pdf"
BC05 = _DOB + "codes-pdf/cons_codes_2022/2022BC_Chapter05_GeneralBuildingHeightsAndAreasWBwm.pdf"
FC5 = "https://www.nyc.gov/assets/fdny/downloads/pdf/about/chapter-5-2022.pdf"
STANDPIPE = _DOB + "pdf/code_notes_standpipe_systems.pdf"
ECC = _DOB + "pdf/envelope25.pdf"
ZR = "https://zr.planning.nyc.gov/article-ii/chapter-3/"

ASSUMES = ["Group R-2 apartments, sprinklered throughout (BC 903.2.8 generally requires it in Group R).",
           "Every floor is the same plan; the ground floor lobby and exit discharge are not modelled."]
#: What replaces the second line above once a shop, cafe or office IS drawn at street level — the
#: lobby and the discharge are then real geometry, and saying they are not modelled would be false.
ASSUMES_GROUND = ["Group R-2 apartments, sprinklered throughout (BC 903.2.8 generally requires it in Group R).",
                  "Every apartment floor is the same plan. The ground floor is drawn: its use, its exits and "
                  "the lobby the apartments are reached through are measured, its fire ratings are not."]
NOT_COVERED = [
    "Building Code chapters other than 10 and 12: construction type and allowable area, fire ratings and "
    "separations, high-rise provisions, structure, elevators and accessibility (chapter 11)",
    "Fire Code beyond chapter 5 access rules", "Multiple Dwelling Law and Housing Maintenance Code",
    "Mechanical, Plumbing, Fuel Gas and Electrical Codes",
    "Energy Code U-factors, air leakage, thermal bridges and systems",
    "Local Law 97 emissions limits and Local Law 154 all-electric rules",
    "Zoning beyond FAR, height, rear yard and lot coverage: use, parking, street wall, setbacks above the "
    "base, special districts, landmarks, flood zones",
]

#: ZR 23-432, maximum building height in feet: (standard, qualifying affordable or senior housing).
#: Where the table splits a district by its distance from a wide street, both readings are kept —
#: `wide` within 100 ft of one, `narrow` beyond — because the lot file does not say which applies.
_H = {"R6-1": (75, 95), "R6A": (75, 95), "R6B": (55, 65), "R6D": (65, 75), "R6-2": (65, 75), "R7A": (85, 115),
      "R7B": (75, 95), "R7D": (105, 125), "R7X": (125, 145), "R7-3": (125, 145), "R8A": (125, 145),
      "R8B": (75, 95), "R8X": (155, 175), "R9D": (175, 215), "R9-1": (175, 215), "R12": (325, 395)}
_H_STREET = {"R6": ((75, 95), (55, 85)), "R7-1": ((85, 115), (75, 105)), "R7-2": ((85, 115), (75, 105)),
             "R8": ((135, 145), (115, 145)), "R9": ((145, 185), (135, 185)), "R9A": ((145, 185), (135, 185)),
             "R9X": ((175, 215), (165, 215)), "R10": ((215, 235), (185, 235)), "R10A": ((215, 235), (185, 235)),
             "R10X": ((215, 235), (185, 235))}


def zoning_envelope(district: str | None, lot_width_ft: float | None = None) -> dict[str, Any]:
    """Height, rear yard and coverage for an R6-R12 district. `inputs` holds only what the district
    alone settles; anything that depends on the street is described in `notes` and left to the user."""
    d = (district or "").strip().upper()
    out: dict[str, Any] = {"district": d or None, "inputs": {}, "notes": []}
    height: int | None = None
    if d in _H:
        height, aff = _H[d]
        out["notes"].append(f"{d} allows {height} ft, or {aff} ft with qualifying affordable or senior "
                            "housing (ZR 23-432).")
    elif d in _H_STREET:
        (w, wa), (n, na) = _H_STREET[d]
        out["notes"].append(f"{d} height depends on the street: {w} ft within 100 ft of a wide street "
                            f"({wa} ft affordable), {n} ft otherwise ({na} ft affordable). Set it to match "
                            "the lot (ZR 23-432).")
    else:
        return out
    if height:
        out["inputs"]["height_limit"] = round(height * FT, 2)
    out["inputs"]["coverage_max"] = 0.8
    out["notes"].append("Lot coverage is set to the 80% interior-lot limit; a corner lot may use 100% (ZR 23-362).")
    # ZR 23-342: 20 ft up to 75 ft high and 30 ft above it; 30 ft on lots narrower than 40 ft. One
    # setback serves the whole massing, so a building that can pass 75 ft takes the deeper yard.
    if lot_width_ft:
        tall = height is None or height > 75
        yard = 30 if lot_width_ft < 40 or tall else 20
        out["inputs"]["rear_setback"] = round(yard * FT, 2)
        out["notes"].append(f"Rear yard is set to {yard} ft (ZR 23-342).")
    return out


#: ZR 23-52: the most apartments a lot may hold is its allowed residential floor area over this many square feet.
#: It does not apply in special density areas (much of Manhattan and Downtown Brooklyn) or to senior housing.
UNIT_FACTOR_SF = 680


def most_homes(lot_area_m2: float, far: float) -> int:
    """Dwelling units ZR 23-52 allows. A fraction of three-quarters or more counts as one."""
    return int(lot_area_m2 / SF * far / UNIT_FACTOR_SF + 0.25 + 1e-6)


def _check(cid: str, name: str, status: str, value: Any, limit: Any, unit: str, section: str, source: str,
           note: str = "") -> dict[str, Any]:
    return {"id": cid, "name": name, "status": status, "value": value, "limit": limit, "unit": unit,
            "section": section, "source": source, "note": note}


def _limit(cid, name, value, limit, unit, section, source, note="", at_least=False, otherwise="fail"):
    good = value >= limit - 1e-6 if at_least else value <= limit + 1e-6
    return _check(cid, name, "ok" if good else otherwise, round(value, 2), limit, unit, section, source, note)


def _window_run(u: dict, fw: float, fd: float) -> float:
    """Metres of the drawn ribbon windows this unit actually has. Each facade carries one ribbon, centred,
    over 90% of its length, so a corner unit loses some of the long side and gains part of the short one."""
    if u.get("glass_w"):                                 # a walk-up has windows only at its two ends
        return float(u["glass_w"])

    def overlap(centre: float, size: float, facade: float) -> float:
        return max(0.0, min(centre + size / 2, 0.45 * facade) - max(centre - size / 2, -0.45 * facade))
    run = overlap(u["cx"], u["w"], fw)
    if fw / 2 - (abs(u["cx"]) + u["w"] / 2) < 0.15:      # its side wall is the building's end wall
        run += overlap(u["cy"], u["d"], fd)
    return run


def _habitable(plan: dict, u: dict, fw: float, fd: float) -> list[dict]:
    """The bedrooms and living room laid out in an apartment, each with `glass`: metres of ribbon window on its
    outside walls. Empty when no rooms were laid out."""
    compact = plan.get("compact")
    street = (-fw / 2, fw / 2)
    if e := plan.get("entry"):                           # the way in from the street takes some of the wall
        street = u["front"] if compact else (plan["units"][0]["poly"][-1][0], fw / 2) if plan.get("walkup") else (
            max(*e["front"], *plan["service"]["front"]), fw / 2)
    out = []
    for r in (u.get("rooms") or {}).get("rooms", []):
        if r["name"] != "Bedroom" and not r["name"].startswith("Living"):
            continue
        glass = 0.0
        for x0, y0, x1, y1 in r["parts"]:                # an L-shaped room is lit through every part of it
            for edge, lo, hi in ((-y0, *street), (y1, -fw / 2, fw / 2)):
                if fd / 2 - edge < 0.15:
                    mid, half = (lo + hi) / 2, 0.45 * (hi - lo)
                    glass += max(0.0, min(x1, mid + half) - max(x0, mid - half))
            if not plan.get("walkup") and not compact and fw / 2 - max(-x0, x1) < 0.15:      # the building's end wall
                glass += max(0.0, min(y1, 0.45 * fd) - max(y0, -0.45 * fd))
        x0, y0, x1, y1 = r["rect"]
        out.append({"area": r["area"], "width": min(x1 - x0, y1 - y0), "glass": glass})
    return out


def _worse(new: dict, old: dict) -> bool:
    """Whether `new` is the more adverse reading of the same rule."""
    if new["status"] != old["status"]:
        return new["status"] == "fail"
    lower_is_worse = new["id"] in ("corridor_width", "exit_separation")
    return new["value"] < old["value"] if lower_is_worse else new["value"] > old["value"]


#: Occupant load factor, sq ft per person, by what the ground floor holds (BC Table 1004.5). A cafe
#: is ASSEMBLY and counted net at 15, not mercantile at 60 gross — four times as many people out of the
#: same floor, which is the difference between one door to the street and two.
_GROUND_LOAD_SF = {"retail": (60.0, "gross", "Mercantile"), "cafe": (15.0, "net", "Assembly, tables and chairs"),
                   "office": (100.0, "gross", "Business")}


def _ground(plan: dict, ground_f2f: float, slab_m: float) -> list[dict]:
    """The street-level checks: what sits under the apartments has its own occupancy, its own way out
    and a rated floor between it and them. Running the apartment checks over this floor instead would
    count a shop's occupants at one per 200 sq ft and measure a corridor it does not have."""
    use = plan["ground_use"]
    per, basis, group = _GROUND_LOAD_SF[use]
    # GROSS counts the whole tenancy, stockroom included; NET counts only the occupied room, which for
    # a cafe is the seating. Charging a gross factor on the net area would have under-counted a shop by
    # whatever its stockroom holds — the one number here that decides whether it needs a second door.
    area_m2 = plan["commercial_m2"] if basis == "gross" else plan["shop"]["area_m2"]
    area_sf = area_m2 / SF
    occupants = math.ceil(area_sf / per)
    # the lobby reaches the street if its front edge is the shopfront's: both sit on the facade line.
    # Measured against the shop rather than against the plate, so this stays a fact about the PLAN.
    front = abs((plan["lobby"]["cy"] - plan["lobby"]["d"] / 2)
                - (plan["shop"]["cy"] - plan["shop"]["d"] / 2)) < 0.01
    return [
        _check("ground_separation", f"Fire separation between the {plan['use_name'].lower()} and the apartments",
               "verify", 1, 1, "hour", "BC 508.4, Table 508.4", BC05,
               f"Group {group.split(',')[0]} under Group R-2, sprinklered. Two hours without sprinklers. "
               "Fire ratings are not modelled, so confirm the floor assembly."),
        _limit("ground_exits", f"Occupants the {plan['use_name'].lower()} may have with one door to the street",
               occupants, 49, "people", "BC 1006.2.1, Table 1006.2.1", BC10,
               f"{area_sf:,.0f} sq ft at one per {per:g} sq ft {basis} ({group}). "
               "Above 49 it needs a second exit, and the model draws one door."),
        _limit("ground_ceiling", f"{plan['use_name']} floor to underside of slab",
               (ground_f2f - slab_m) / FT, 8, "ft", "BC 1208.2", BC12,
               "A shop wants a 3 m ceiling and the ducts and sprinklers above it come out of this.",
               at_least=True),
        _check("ground_egress_separate",
               f"Apartments reach the street without crossing the {plan['use_name'].lower()}",
               "ok" if front else "fail", "lobby to street", "required", "", "BC 1016.2", BC10,
               "The lobby runs from the street to the lift, and the second stair discharges into it."),
        _check("ground_use_zoning", f"{plan['use_name']} permitted at street level", "verify", None,
               "commercial overlay", "", "ZR 32-10, 22-10", ZR,
               "A residential district needs a C1 or C2 overlay for a shop. The lot file does not say "
               "whether this one has it."),
    ]


def _egress(plan: dict, fw: float, fd: float, floors: int, height_ft: float) -> list[dict]:
    """The chapter 10 checks, measured on one planned floor."""
    core, stair2 = plan["core"], plan["stair2"]
    exits = [core["cx"] + core["stair_dx"], stair2["cx"]]
    area_sf = fw * fd / SF
    occupants = math.ceil(area_sf / 200)
    doors = {d["unit"]: d["x"] for d in plan["doors"] if d["unit"]}
    out = [_limit("corridor_width", "Corridor width", plan["corridor_w"] / 0.0254, 36 if occupants <= 50 else 44,
                  "in", "BC 1020.2", BC10, at_least=True),
           _limit("exit_separation", "Distance between the two stairs", abs(exits[0] - exits[1]) / FT,
                  round(math.hypot(fw, fd) / 3 / FT, 1), "ft", "BC 1007.1.1", BC10,
                  "One third of the floor's diagonal, for a sprinklered building.", at_least=True)]
    if doors:
        ends = [max(0.0, x - max(exits), min(exits) - x) for x in doors.values()]
        out.append(_limit("dead_end", "Longest dead-end corridor", max(ends) / FT, 40, "ft", "BC 1020.4", BC10,
                          "80 ft is allowed with a 2-hour corridor and 1½-hour self-closing doors."))
        # right-angle path: across the unit and back to its door, then along the corridor
        inside = {i: u["w"] + u["d"] for i, u in enumerate(plan["units"], 1)}
        travel = [inside[i] + min(abs(x - e) for e in exits) for i, x in doors.items()]
        out += [_limit("travel", "Longest walk to a stair", max(travel) / FT, 200, "ft", "BC 1017.2", BC10),
                _limit("unit_travel", "Longest walk inside a unit", max(inside.values()) / FT, 125, "ft",
                       "BC 1006.2.1", BC10, "Common path allowed from an apartment with one door."),
                _limit("unit_occupants", "Occupants in the largest unit",
                       math.ceil(max(u["w"] * u["d"] for u in plan["units"]) / SF / 200), 20, "people",
                       "BC 1006.2.1", BC10, "Above this an apartment needs a second way out.")]
    need = occupants * 0.3 / 2
    stair_min = 36 if height_ft <= 125 and occupants / 2 <= 30 else 44
    out.append(_check("stair_width", "Clear width each stair must provide", "verify", max(stair_min, round(need, 1)),
                      stair_min, "in", "BC 1011.2, 1005.3.1", BC10,
                      f"{occupants} occupants a floor. Stair flights are not modelled, so confirm the drawn stair."))
    if area_sf <= 2000 and floors <= 6:
        out.append(_check("single_stair", "One stair may be enough", "verify", round(area_sf), 2000, "sf/floor",
                          "BC 1006.3.2 item 7", BC10,
                          "Allowed at six stories or fewer in Type I or II construction. The model draws two."))
    return out


def _one_stair(plans: list[dict], fw: float, fd: float, floors: int) -> list[dict]:
    """Chapter 10 for a walk-up with a single stair, plus the elevator rule that caps its height."""
    area_sf, most = fw * fd / SF, max(len(p["units"]) for p in plans)
    allowed = floors <= 4 and area_sf <= 2500.5 and most <= 3
    out = [_check("single_stair", "One stair for the whole building", "verify" if allowed else "fail", round(area_sf), 2500,
                  "sf/floor", "BC 1006.3.2 item 6", BC10,
                  "Allowed at four stories or fewer and three apartments a floor, in Type I or II construction, when every "
                  "apartment has a window on the street or a lawful yard. Confirm all of these."),
           _limit("elevator", "Stories without an elevator", floors, 4, "stories", "BC 3002.4", BC30,
                  "Five stories or more need one."),
           _limit("corridor_width", "Hall and entrance width", plans[0]["corridor_w"] / 0.0254, 36, "in", "BC 1020.2", BC10,
                  at_least=True)]
    # right-angle path from the farthest corner, across the apartment to its door and on to the stair door
    walk = 0.0
    for p in plans:
        stair = next(d for d in p["doors"] if not d["unit"])
        for i, u in enumerate(p["units"], 1):
            d = next(d for d in p["doors"] if d["unit"] == i)
            inside = max(abs(x - d["x"]) + abs(y - d["y"]) for x, y in u["poly"])
            walk = max(walk, inside + abs(d["x"] - stair["x"]) + abs(d["y"] - stair["y"]))
    out.append(_limit("travel", "Longest walk to the stair", walk / FT, 50, "ft", "BC Table 1006.3.2", BC10,
                      "The table's one-exit limit for the second and third stories; confirm whether it applies to this building.",
                      otherwise="verify"))
    out.append(_limit("unit_occupants", "Occupants in the largest unit",
                      math.ceil(max(u["area"] for p in plans for u in p["units"]) / SF / 200), 20, "people",
                      "BC 1006.2.1", BC10, "Above this an apartment needs a second way out."))
    out.append(_check("stair_width", "Clear width the stair must provide", "verify", 36, 36, "in", "BC 1011.2, 1005.3.1", BC10,
                      f"{math.ceil(area_sf / 200)} occupants a floor. Stair flights are not modelled, so confirm the drawn stair."))
    return out


def _compact(plans: list[dict], fw: float, fd: float, floors: int, height_ft: float) -> list[dict]:
    """Chapter 10 for an elevator building with its stair, or interlocking pair of stairs, in the middle."""
    area_sf, stairs = fw * fd / SF, len(plans[0]["stairs"])
    occupants = math.ceil(area_sf / 200)
    narrow = occupants * floors <= 50 or height_ft <= 125 and occupants <= 30      # BC 1011.2 exception 1
    wide = 36 if narrow else 44
    if stairs == 1:
        allowed = floors <= 6 and area_sf <= 2000.5
        out = [_check("single_stair", "One stair for the whole building", "verify" if allowed else "fail", round(area_sf), 2000,
                      "sf/floor", "BC 1006.3.2 item 7, 1016.3.1", BC10,
                      "Allowed at six stories or fewer, in Type I or II construction, with a public hall between the "
                      "apartments and the stair. Confirm both.")]
    else:
        apart = min(math.dist(*((d["x"], d["y"]) for d in p["doors"] if d.get("name", "").startswith("Stair"))) for p in plans)
        out = [_limit("exit_separation", "Distance between the two stair doors", apart / FT, 15, "ft", "BC 1007.1.1 exception 3", BC10,
                      "For interlocking stairs in an apartment building.", at_least=True),
               _check("stair_shaft", "Fire rating around and between the interlocking stairs", "verify", None, 2, "hours",
                      "BC 1007.1.1 exception 3", BC10, "Masonry or an approved equal, on the outside walls and between the two stairs.")]
    out.append(_limit("corridor_width", "Hall width", plans[0]["corridor_w"] / 0.0254, 36 if occupants <= 50 else 44, "in",
                      "BC 1020.2", BC10, at_least=True))
    walk = inside = 0.0
    for p in plans:
        ways = [d for d in p["doors"] if d.get("name", "").startswith("Stair")]
        for i, u in enumerate(p["units"], 1):
            d = next(d for d in p["doors"] if d["unit"] == i)
            across = max(abs(x - d["x"]) + abs(y - d["y"]) for x, y in u["poly"])
            inside = max(inside, across)
            walk = max(walk, across + min(abs(d["x"] - s["x"]) + abs(d["y"] - s["y"]) for s in ways))
    out += [_limit("travel", "Longest walk to a stair", walk / FT, 200, "ft", "BC 1017.2", BC10),
            _limit("unit_travel", "Longest walk inside a unit", inside / FT, 125, "ft", "BC 1006.2.1", BC10,
                   "Common path allowed from an apartment with one door."),
            _limit("unit_occupants", "Occupants in the largest unit",
                   math.ceil(max(u["area"] for p in plans for u in p["units"]) / SF / 200), 20, "people",
                   "BC 1006.2.1", BC10, "Above this an apartment needs a second way out."),
            _check("stair_width", "Clear width each stair must provide", "verify", wide, wide, "in", "BC 1011.2, 1005.3.1", BC10,
                   f"{occupants} occupants a floor. Stair flights are not modelled, so confirm the drawn stair.")]
    return out


def screen(metrics: dict, plans: list[dict] | None, *, wwr: float, front_setback_m: float = 0.0,
           slab_m: float = 0.3, envelope: bool = False, ground_use: str = "") -> dict[str, Any]:
    """Screen a generated building. `plans` are floor_layout plans, or None when units are not laid out."""
    fw, fd = float(metrics["plate_w"]), float(metrics["plate_d"])
    floors, f2f = int(metrics["floors"]), float(metrics["floor_to_floor"])
    height_ft = float(metrics["building_height_m"]) / FT
    checks = [_limit("ceiling", "Floor to underside of slab", (f2f - slab_m) / FT, 8, "ft", "BC 1208.2", BC12,
                     "Ceiling finishes and ducts come out of this.", at_least=True)]
    # A shop at street level is not an apartment floor and is not screened as one: it leaves the list
    # the chapter 10 checks run over and gets `_ground` instead.
    ground = plans[0] if plans and plans[0].get("ground_use") else None
    if ground:
        checks += _ground(ground, float(metrics.get("ground_floor_to_floor") or ground["f2f"]), slab_m)
        plans = plans[1:]
    if plans:
        if all(p.get("walkup") and p["units"] for p in plans):
            checks += _one_stair(plans, fw, fd, floors)
        elif all(p.get("compact") and p["units"] for p in plans):
            checks += _compact(plans, fw, fd, floors, height_ft)
        elif all(p["core"] and p["stair2"] for p in plans):
            # every floor, keeping the worst: the floor with fewest units can have the longest walk
            worst: dict[str, dict] = {}
            for p in plans:
                for c in _egress(p, fw, fd, floors, height_ft):
                    old = worst.get(c["id"])
                    if old is None or (c["status"], c["value"]) != (old["status"], old["value"]) and _worse(c, old):
                        worst[c["id"]] = c
            checks += worst.values()
        else:
            checks.append(_check("exits", "Two stairs per floor", "fail", 0, 2, "stairs", "BC 1006.3.1", BC10,
                                 "Turn on the service core to add stairs."))
        from aec_data.floor_layout import unit_area  # type: ignore
        units = [u for p in plans for u in p["units"]]
        rooms = [_habitable(p, u, fw, fd) for p in plans for u in p["units"]]
        laid = any(rooms)
        some = " Apartments with no rooms laid out are measured whole." if laid and not all(rooms) else ""
        # an apartment left open stands in for its own rooms, and only its own
        rooms = [rs or [{"area": unit_area(u), "width": u["w"], "glass": _window_run(u, fw, fd)}]
                 for rs, u in zip(rooms, units, strict=True)]
        if units:
            checks += [
                _limit("room_depth", "Farthest point from a window", max(u.get("from_window", u["d"]) for u in units) / FT, 30, "ft",
                       "BC 1205.2.4, 1203.5.1.2.4", BC12, "Deeper is possible only in larger Type I or II units.",
                       otherwise="verify"),
                _limit("unit_area", "Largest room of the tightest unit" if laid else "Smallest unit",
                       min(max(r["area"] for r in rs) for rs in rooms) / SF, 150, "sf",
                       "BC 1208.3.2", BC12, "Each apartment needs one room of this size." + some, at_least=True),
                _limit("unit_width", "Narrowest bedroom or living room" if laid else "Narrowest unit",
                       min(r["width"] for rs in rooms for r in rs) / FT, 8, "ft", "BC 1208.1", BC12,
                       some.strip(), at_least=True)]
            if metrics.get("lot_area_m2") and metrics.get("far"):
                checks.append(_limit("homes", "Apartments on the lot", len(units), most_homes(metrics.get("lot_area_exact_m2", metrics["lot_area_m2"]), metrics["far"]),
                                     "homes", "ZR 23-52", ZR + "23-52",
                                     "Allowed floor area over 680 sq ft each. Not a limit in special density areas, which "
                                     "include most of Manhattan, or for senior housing.", otherwise="verify"))
            if envelope:                                 # the ribbon window is 90% of the wall length
                from aec_data.floor_layout import window_band  # type: ignore
                sill, h = window_band(f2f, wwr)
                counted = max(0.0, sill + h - max(sill, 0.762))      # only glass above 30 in counts
                glass = min(r["glass"] * counted / r["area"] for rs in rooms for r in rs) * 100
                checks += [
                    _limit("daylight", "Glass as a share of floor area, darkest room" if laid else "Glass as a share of unit floor area", glass, 10, "%", "BC 1205.2.1", BC12,
                           "Each bedroom and living room on its own." + some if laid else "Measured on the whole unit; the rule is per room.", at_least=True),
                    _limit("window_head", "Top of window", (sill + h) / FT, 7, "ft", "BC 1205.2.7.2", BC12,
                           at_least=True)]
    if envelope:
        share = wwr * 0.9 * 100
        if plans and (plans[0].get("walkup") or plans[0].get("compact")):      # blank side walls
            share *= fw / (fw + fd)
        low_rise = floors <= 3               # R-2 of three storeys or fewer follows the residential provisions
        status = "verify" if low_rise else "ok" if share <= 30 else "verify" if share <= 40 else "fail"
        checks.append(_check("window_share", "Windows as a share of outside wall", status, round(share, 1), 30, "%",
                             "2025 NYCECC C402.5.1", ECC,
                             "At three stories or fewer the residential provisions apply instead; they were not checked."
                             if low_rise else "Up to 40% needs daylight-responsive controls; more needs whole-building modelling."
                             if share > 30 else "Prescriptive limit under the commercial provisions."))
    unchecked = list(NOT_COVERED)
    if not plans or not any(p["units"] for p in plans):
        unchecked.insert(0, "Egress, unit sizes, room depth and daylight: no corridor floor plan was laid out. Turn on "
                            "units and the service core to check them")
    if not envelope:
        unchecked.insert(0, "Daylight and window share: the facade is switched off")
    set_back = front_setback_m / FT + 13                   # the rule counts from the curb, so the sidewalk is in it
    checks.append(_limit("fire_access", "Entrance set back from the curb", set_back, 40, "ft", "FC 503.2.3.3", FC5,
                         "With a 13 ft sidewalk, which is assumed. Beyond this a fire apparatus road at least 34 ft wide is generally needed.",
                         otherwise="verify"))
    checks.append(_check("street_width", "Street at least 34 ft wide", "verify", None, 34, "ft", "FC 503.3.2", FC5,
                         "On a narrower street the building must be sprinklered throughout."))
    if height_ft <= 100:
        checks.append(_check("roof_access", "Clear 6 ft path across the roof", "verify", None, 6, "ft", "FC 504.4",
                             FC5, "Applies to flat roofs up to 100 ft high; keep it free of equipment and solar."))
    tally = {s: sum(c["status"] == s for c in checks) for s in ("ok", "fail", "verify")}
    assumes = ASSUMES_GROUND if ground else ASSUMES
    if plans and (plans[0].get("walkup") or plans[0].get("compact")):
        assumes = [ASSUMES[0], "The side walls have no windows, and the ground floor has its own way in from the street."]
    return {"jurisdiction": "nyc", "checks": checks, "counts": tally, "assumes": assumes, "not_covered": unchecked,
            "note": "An early-design screen, not a code review or approval. A registered design professional "
                    "must confirm it."}


def add_foundation(result: dict, f: dict) -> None:
    """Chapter 18 for a foundation from `foundation_layout`, added to a finished screen."""
    result["checks"] += [
        _limit("footing_depth", "Shallowest footing, below the ground", f["least_depth_m"] / FT, 4, "ft", "BC 1809.3.1", BC18,
               "Frost protection. The ground is taken as level with the first floor.", at_least=True),
        _limit("footing_width", "Narrowest footing", f["least_width_m"] / 0.0254, 18, "in", "BC 1809.5.1", BC18, at_least=True),
        _check("bearing", "Pressure on the soil", "verify" if f["ok"] else "fail", f["pressure_tsf"], f["soil_tsf"], "tons/sf",
               "BC Table 1806.1", BC18, "The soil is assumed. Only borings can settle it."),
        _check("borings", "Soil borings to drill", "verify", None, f["borings"], "borings", "BC 1803.4.1", BC18,
               "For the building's footprint. The engineer can ask for more.")]
    result["counts"] = {s: sum(c["status"] == s for c in result["checks"]) for s in ("ok", "fail", "verify")}
    result["not_covered"] = [*result["not_covered"], "Foundation design: settlement, ground water, earthquake and wind, and support of "
                             "neighbouring buildings during excavation"]


def add_services(result: dict, s: dict) -> None:
    """Hydrant and standpipe for a plan from `site_services`, added to a finished screen."""
    f = s["fire"]
    result["checks"].append(
        _check("hydrant", "Fire hydrant within reach", "verify", None, round(f["hydrant_m"] / FT), "ft", "BC 905" if f["standpipe"] else "FC 507.5.1",
               STANDPIPE if f["standpipe"] else FC5, "Hydrants are not mapped here. Measure from the building." if f["standpipe"] else
               "Hydrants are not mapped here. Measure to the main entrance."))
    if f["standpipe"]:
        result["checks"].append(_check("standpipe", "Standpipe for fire hoses", "verify", None, 1, "system", "BC 905.3.1", STANDPIPE,
                                       f"Needed because {' and '.join(f['standpipe'])}."))
    result["counts"] = {k: sum(c["status"] == k for c in result["checks"]) for k in ("ok", "fail", "verify")}


def district_of(lot_districts: list[str]) -> str | None:
    """The residence district to size on. None for a lot split between districts, and for commercial and
    manufacturing lots, whose residential equivalent has to be looked up in the Zoning Resolution."""
    first = lot_districts[0] if len(set(lot_districts)) == 1 else ""
    return first if re.match(r"^R\d", first) and "/" not in first else None

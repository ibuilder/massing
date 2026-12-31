"""The two site plans as drawing sheets and as plain notes: how the building goes up (`aec_data.site_logistics`), and how
the Fire Department and the utilities reach it (`aec_data.site_services`)."""
from __future__ import annotations

import io
import math
import textwrap
from typing import Any

FT = 0.3048
#: kind -> (fill, stroke, line width, dash)
STYLE: dict[str, tuple] = {
    "road": ("#e4e4e0", None, 0, None), "sidewalk": ("#f5f4ef", "#999999", 0.5, None), "lot": (None, "#111111", 1.4, None),
    "building": ("#b9c4cb", "#15303f", 1.0, None), "laydown": ("#efe3bd", "#8a7430", 0.6, (3, 2)),
    "shed": ("#d6e4d0", "#3e6b35", 0.8, (4, 2)), "pump": ("#f0c08a", "#8a4a0c", 0.8, None), "mixer": ("#f6dcbf", "#8a4a0c", 0.6, None),
    "crane": (None, "#a93119", 1.6, None), "fence": (None, "#3e6b35", 2.2, None), "gate": (None, "#a93119", 3.0, None),
    "door": (None, "#a93119", 3.0, None), "pump_reach": (None, "#8a4a0c", 0.6, (5, 3)), "crane_reach": (None, "#a93119", 0.8, (8, 4)),
    "electric": (None, "#b8860b", 1.6, None), "data": (None, "#6a4c93", 1.2, (4, 2)), "water": (None, "#1769aa", 1.8, None),
    "fire": (None, "#c1121f", 2.0, None), "sewer": (None, "#4f5d2f", 2.4, None), "tank": ("#cfe3f1", "#1769aa", 0.8, (3, 2)),
    "truck": ("#e7a19a", "#7d1a10", 0.8, None), "siamese": ("#c1121f", "#7d1a10", 0.8, None), "bulkhead": ("#93a1aa", "#15303f", 0.6, None),
    "roof_path": ("#e9eef1", "#15303f", 0.5, (3, 2)),
}
KEY = [("fence", "Fence, 8 ft high"), ("gate", "Gates"), ("shed", "Sidewalk shed"), ("pump", "Concrete pump and mixer"), ("crane", "Crane, on days with no pour"),
       ("pump_reach", "Pump boom, farthest corner"), ("crane_reach", "Crane swing"), ("laydown", "Room for materials")]


def _feet(m: float) -> str:
    return f"{m / FT:.0f} ft"


def notes(p: dict[str, Any]) -> list[str]:
    """What the plan works out, in sentences a superintendent can check."""
    f, q, c, s = p["fence"], p["pump"], p["crane"], p["shed"]
    out = [f"Fence: about {_feet(f['length_m'])} long and at least 8 ft high, with a {_feet(f['gate_m'])} truck gate and a worker gate. "
           + (f"It takes {_feet(f['on_sidewalk_m'])} of the sidewalk, because the building fills the lot to the street. " if f["on_sidewalk_m"] else "")
           + f"People keep a path {math.floor(f['clear_walk_m'] / FT * 2 + 1e-6) / 2:g} ft wide; the city's least is 5 ft."]
    if s:
        out.append(f"Sidewalk shed: {_feet(s['length_m'])} long, {_feet(s['width_m'])} deep and at least {_feet(s['height_m'])} high, because "
                   + " and ".join(s["because"]) + f". It runs {_feet(s['past_m'])} past the lot on each side.")
    if q["size"]:
        reach = "every floor and the roof" if q["decks_served"] == q["decks"] else f"up to level {q['decks_served'] + 1}"
        out.append(f"Concrete pump: a {q['size']} truck pump at the curb reaches {reach}. Its farthest corner is {_feet(q['reach_m'])} away. "
                   + ("" if q["decks_served"] == q["decks"] else "Above that, concrete needs a boom that stands on the building. ")
                   + f"The largest floor or wall pour is about {q['pour_m3'] * 1.308:.0f} cubic yards: {q['trucks']} trucks, one every "
                     f"{q['minutes_apart']:.0f} minutes, for {q['hours']:.1f} hours.")
    else:
        out.append(f"Concrete pump: no common truck pump reaches the farthest corner, {_feet(q['reach_m'])} away. Plan for a boom that stands on the building.")
    if q["mat_trucks"]:
        out.append(f"Largest foundation pour: about {q['mat_m3'] * 1.308:.0f} cubic yards, or {q['mat_trucks']} trucks.")
    jib = f" and {_feet(c['jib_m'])} of jib" if c["jib_m"] else ""
    out.append(f"Crane: {c['type'][0].lower() + c['type'][1:]} with about {_feet(c['boom_m'])} of {'mast' if c['type'] == 'Tower crane' else 'boom'}{jib}. "
               f"It lifts {c['pick_t']:g} metric tons at {_feet(c['radius_m'])}, plus rigging. A crane supplier has to pick the model from its load chart."
               + (" It stands where the pump does, on days nothing is poured." if c["on_street"] else ""))
    if p["yard"]:
        y = p["yard"]
        out.append(f"Materials: the yard behind the building is {_feet(y['depth_m'])} deep. " + (
            "The crane reaches all of it." if y["all"] else
            "The crane, sized for the building, does not reach it." if y["reached_m"] < 0.3 else
            f"The crane, sized for the building, reaches about {_feet(y['reached_m'])} into the middle of it and less at the corners.")
            + (" There may be room to drive in beside the building." if y["drive_in"] else " There is no room to drive in beside the building."))
    return out


def assumptions(p: dict[str, Any]) -> list[str]:
    return [f"The street is assumed: a {_feet(p['sidewalk_m'])} sidewalk and a {_feet(p['roadway_m'])} roadway. Measure the real one, with its hydrants, "
            "trees, poles, overhead wires, bus stops and street width.",
            "What stands next door is not known. Lower neighbors usually need their roofs protected.",
            "Ground pressure under the crane and pump, vaults and utilities under the sidewalk are not checked."]


def _block(title: str, rows: list[str]) -> str:
    return title + "\n\n" + "\n".join("- " + r for r in rows) + "\n"


def text(p: dict[str, Any]) -> str:
    law = ("Rules used, read December 30, 2026: New York City Building Code 3307.6 and 3307.7 (shed and fence) with Local Law 47 of 2025, "
           "3303.8 and 3303.12 (standpipe and hoist), 1 RCNY 3319-01 (cranes), and 34 RCNY 2-05 and 2-11 (sidewalk and street).\n") if p["nyc"] else (
           "The shed, fence and hoist follow New York City's rules as a starting point. Check the local code.\n")
    return (_block("Site logistics: a first plan", notes(p)) + "\n" + _block("Permits and agreements to get", p["needs"]) + "\n"
            + _block("Not known yet", assumptions(p)) + "\n" + law)


# --- fire access and utilities ---------------------------------------------------
def _inch(d: float | None) -> str:
    return "more than 12 in." if d is None else f"{d:g} in."


def service_key(p: dict[str, Any]) -> list[tuple[str, str]]:
    amps = p["electric"]["service_a"]
    return [("electric", f"Electric, {amps:,} amps" if amps else "Electric, more than one service"), ("data", "Phone and internet"), ("water", f"Water, {_inch(p['water']['size_in'])}"),
            ("fire", f"Fire water, {p['fire']['size_in']} in. to start"), ("sewer", f"Sewer, {_inch(p['sewer']['size_in'])}"), ("siamese", "Fire Department hose connection"),
            ("roof_path", "Clear path on the roof, 6 ft"), ("bulkhead", "Stairs and elevator on the roof" if p["lift"] else "Stair on the roof"), ("tank", "Stormwater tank")]


def service_notes(p: dict[str, Any]) -> list[str]:
    w, s, e, r, f = p["water"], p["sewer"], p["electric"], p["storm"], p["fire"]
    homes = f"{p['units']} apartment{'s' if p['units'] != 1 else ''} with {p['baths']} bath{'s' if p['baths'] != 1 else ''}"
    out = [f"Water: about {w['gpm']:.0f} gallons a minute at the busiest moment for {homes}, which takes a {_inch(w['size_in'])} line. "
           f"The street main has to give about {w['psi']} psi for the top floor to have a good shower. Below that, the building needs a booster pump.",
           (f"Fire water: a standpipe, because {' and '.join(f['standpipe'])}. " if f["standpipe"] else "Fire water: sprinklers on every floor. ")
           + f"Plan a separate {f['size_in']} in. line until a hydraulic calculation sets it."
           + (f" Hoses need 65 psi at the roof, so a fire pump unless the street gives about {f['psi']} psi." if f["standpipe"] else ""),
           f"Sewer: {s['dfu']:,} drainage units, which takes {'a ' + _inch(s['size_in']) if s['size_in'] else 'more than one 12 in.'} line falling 1/4 in. a foot."
           + (" Manhattan's least is 8 in." if p["nyc"] and s["size_in"] == 6 else "")]
    if p["nyc"]:
        tank = f"The tank to hold the rest is about {r['tank_m3'] * 35.3147:,.0f} cubic feet"
        out.append(f"Stormwater: into a combined sewer, no more than {r['cfs']:.3f} cubic feet a second. {tank}"
                   + (", drawn behind the building." if p["tank"] else ". It does not fit behind the building, so it goes inside, or on the roof."))
    out.append(f"Electric: about {e['kva']:,} kVA with everything electric, or {e['amps']:,} amps at 208 volts"
               + (f". Plan a service of {e['service_a']:,} amps." if e["service_a"] else ". That is more than one service.")
               + " The utility decides whether it needs a transformer vault in the sidewalk.")
    out.append("Water and sewer stay 5 ft apart." if p["apart"] else
               "The front is too narrow to keep water and sewer 5 ft apart. Lay the water at least 12 in. above the sewer.")
    low = [x["kind"] for x in p["lines"] if x["meets"] != "wall"]
    if low:
        names = low[0] if len(low) == 1 else ", ".join(low[:-1]) + " and " + low[-1]
        out.append(f"The {names} line{'s' if len(low) > 1 else ''}, with the usual cover, would run into or under the front footing. Step the footing down there, or bring them in higher.")
    out.append(f"Fire truck: with a 100 ft ladder in the middle of the street, it reaches {'the front of the roof' if f['to_roof'] else 'windows up to floor ' + str(f['reach_floor']) if f['reach_floor'] else 'no windows, because the building stands too far back'}. "
               "Parked cars, trees and overhead wires can stop it.")
    out.append(f"The way in is {_feet(f['door_m'])} from the curb. " + ("The street itself can serve as the fire access." if f["door_ok"] else
               "Past 40 ft, New York generally wants a fire road at least 34 ft wide up to it."))
    if p["roof"]:
        blocked = sum(q is None for q in p["roof"]["paths"])
        n = len(p["roof"]["paths"])
        out.append(("Roof: a clear 6 ft path from front to back" + (f", in {n} places" if n > 1 else "") if not blocked else
                    "Roof: the stairs leave no straight 6 ft path from front to back" + (f" in {blocked} of {n} places, so it has to step round them" if n > 1 else ", so it has to step round them"))
                   + f". Keep {p['roof']['openings']} openings 6 ft wide clear along the street edge, with no equipment or solar panels in them.")
    return out


def service_needs(p: dict[str, Any]) -> list[str]:
    f = p["fire"]
    if not p["nyc"]:
        return ["Water and sewer connection permits", "Street opening permits for the trenches", "Electric service request with a load letter",
                "Fire department review of access, hydrants and hose connections"]
    out = ["DEP site connection proposal, certified before the sewer permit", "DEP water and fire tap permits, pulled by a licensed master plumber",
           "DOT street opening permit for each trench", "Con Edison load letter. Send it early: a vault changes the ground floor and the sidewalk",
           f"A fire hydrant within {_feet(f['hydrant_m'])} of the {'building' if f['standpipe'] else 'way in'}, and a recent flow test of it",
           "Buildings Department sign-off of the sprinklers" + (" and standpipe" if f["standpipe"] else "")]
    if p["storm"]["permit"]:
        out.append("DEP stormwater construction permit, because the site is 20,000 sq ft or more")
    elif p["storm"]["permit_if_paved"]:
        out.append("DEP stormwater construction permit, if the job covers 5,000 sq ft or more of ground that is open now")
    return out


def service_unknowns(p: dict[str, Any]) -> list[str]:
    return ["Where the mains, sewers, hydrants and existing lines are, how deep they are, and the pressure in the street.",
            "The ground floor is taken as level with the sidewalk, and the sewer in the street as deep enough to drain to.",
            "These are first sizes, with a washer and dryer counted in every apartment. An engineer has to set them."
            + (" The stormwater figures are for a combined sewer. Areas with separate storm sewers have their own." if p["nyc"] else "")]


def service_text(p: dict[str, Any]) -> str:
    law = ("Rules used, read December 30, 2026: New York City Fire Code 503, 504 and 507, Building Code 905.3.1, Plumbing Code 603.2, 709.1, 710.1 and appendix E, "
           "15 RCNY 20-02 and chapter 31, and the 2022 Unified Stormwater Rule. Electric load: National Electrical Code 220.84.\n") if p["nyc"] else (
           "Sizes follow New York City's plumbing and fire rules as a starting point. Check the local codes.\n")
    return "\n".join((_block("Fire access and utilities: a first plan", service_notes(p)), _block("Approvals to get", service_needs(p)),
                      _block("Not known yet", service_unknowns(p)), law))


def pdf(p: dict[str, Any], project: str) -> bytes:
    return _sheet(p["shapes"], project, "SITE LOGISTICS PLAN", "L-101", KEY,
                  [("HOW IT WORKS", notes(p)), ("PERMITS AND AGREEMENTS TO GET", p["needs"]), ("NOT KNOWN YET", assumptions(p))])


def service_pdf(p: dict[str, Any], project: str) -> bytes:
    return _sheet(p["shapes"], project, "FIRE ACCESS AND UTILITIES PLAN", "L-102", service_key(p),
                  [("HOW IT WORKS", service_notes(p)), ("APPROVALS TO GET", service_needs(p)), ("NOT KNOWN YET", service_unknowns(p))])


def _sheet(shapes: list[dict], project: str, title: str, number: str, key: list[tuple[str, str]], columns: list[tuple[str, list[str]]]) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas
    buf = io.BytesIO()
    pw, ph = landscape(A3)
    c = Canvas(buf, pagesize=(pw, ph))
    c.setTitle(f"{project} {title.lower()}")
    x0, y0, w, h = 40.0, 110.0, 720.0, ph - 150.0          # the drawing; the notes stand to its right
    lot = next(s["rect"] for s in shapes if s["kind"] == "lot")
    road = next(s["rect"] for s in shapes if s["kind"] == "road")
    pad = 4.0
    wide = [s["rect"] for s in shapes if s["kind"] in ("lot", "shed", "pump", "mixer", "truck")]
    left, right = min(r[0] for r in wide) - 6, max(r[2] for r in wide) + 6
    low, high = road[1], lot[3] + pad
    k = min(w / (right - left), h / (high - low))
    ox, oy = x0 + (w - (right - left) * k) / 2, y0 + (h - (high - low) * k) / 2

    def at(x: float, y: float) -> tuple[float, float]:
        return ox + (x - left) * k, oy + (y - low) * k

    def pen(kind: str) -> tuple[int, int]:
        fill, stroke, width, dash = STYLE[kind]
        if fill:
            c.setFillColor(HexColor(fill))
        if stroke:
            c.setStrokeColor(HexColor(stroke))
        c.setLineWidth(width)
        c.setDash(*([list(dash)] if dash else [[]]))
        return int(bool(stroke)), int(bool(fill))
    c.saveState()
    clip = c.beginPath()
    clip.rect(x0, y0, w, h)
    c.clipPath(clip, stroke=0, fill=0)
    names, gates = [], 0.0
    for s in shapes:
        st, fl = pen(s["kind"])
        if "rect" in s:
            (a, b), (d, e) = at(*s["rect"][:2]), at(*s["rect"][2:])
            c.rect(a, b, d - a, e - b, stroke=st, fill=fl)
            if s["label"] and s["kind"] not in ("shed",):
                names.append((s["label"], *((a + 6, b + 6) if s["kind"] == "road" else (a + 6, e - 11) if s["kind"] == "sidewalk" else ((a + d) / 2, b + 5) if s["kind"] == "crane" else ((a + d) / 2, (b + e) / 2 - 3)),
                              s["kind"] in ("road", "sidewalk")))
        elif "line" in s:
            (a, b), (d, e) = at(*s["line"][:2]), at(*s["line"][2:])
            c.line(a, b, d, e)
            if s["label"]:                                 # inside the gate, so the shed does not cover it
                x = a if s["kind"] == "door" else (a + d) / 2 - stringWidth(s["label"], "Helvetica", 8) / 2
                names.append((s["label"], x, b + (4 if x >= gates else 20), True))      # one above the other when they would touch
                gates = x + stringWidth(s["label"], "Helvetica", 8) + 6
        else:
            c.circle(*at(*s["circle"][:2]), s["circle"][2] * k, stroke=st, fill=fl)
    c.setDash([])
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica", 8)
    for label, x, y, left_side in names:
        (c.drawString if left_side else c.drawCentredString)(x, y, label)
    c.restoreState()

    def mark(kind: str) -> Any:
        def draw(x: float, y: float) -> None:
            st, fl = pen(kind)
            if fl or kind == "crane":
                c.rect(x, y - 1, 14, 7, stroke=st, fill=fl)
            else:
                c.line(x, y + 2.5, x + 14, y + 2.5)
            c.setDash([])
        return draw
    finish(c, project, title, number, k, "Street at the bottom. Street sizes are assumed.",
           [(name, mark(kind)) for kind, name in key if any(s["kind"] == kind for s in shapes)], columns)
    return buf.getvalue()


def finish(c: Any, project: str, title: str, number: str, k: float, says: str, key: list[tuple[str, Any]], columns: list[tuple[str, list[str]]]) -> None:
    """Everything on a sheet but the drawing: its title and scale (`k` points to a metre), the key, the notes and the title
    strip. Each row of the key is a name and a function that draws its mark at a point."""
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase.pdfmetrics import stringWidth
    pw, ph = c._pagesize
    x0 = 40.0
    # --- title, scale, key
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x0, ph - 34, title)
    c.setFont("Helvetica", 8)
    c.drawString(x0 + 16 + stringWidth(title, "Helvetica-Bold", 12), ph - 34, f"1:{round(1 / (k * 0.000352778))}. {says}")
    bar = 20 * FT * k
    c.setLineWidth(1.5)
    c.setStrokeColor(HexColor("#111111"))
    c.line(x0, 94, x0 + bar, 94)
    c.drawString(x0 + bar + 6, 91, "20 ft")
    # --- the notes
    nx, ny = 785.0, ph - 40.0
    c.setFont("Helvetica-Bold", 9)

    def column(title: str, rows: list[str]) -> None:
        nonlocal ny
        c.setFont("Helvetica-Bold", 9)
        c.drawString(nx, ny, title)
        ny -= 13
        c.setFont("Helvetica", 7.6)
        for r in rows:
            for j, ln in enumerate(textwrap.wrap(r, 92)):
                c.drawString(nx + (0 if j == 0 else 7), ny, ("- " if j == 0 else "") + ln)
                ny -= 9.6
            ny -= 2
        ny -= 6
    c.drawString(nx, ny, "KEY")
    ny -= 13
    for name, mark in key:
        mark(nx, ny)
        c.setFillColor(HexColor("#111111"))
        c.setFont("Helvetica", 7.6)
        c.drawString(nx + 20, ny, name)
        ny -= 11
    ny -= 6
    for heading, rows in columns:
        column(heading, rows)
    # --- the title strip, as on the other sheets
    c.setStrokeColor(HexColor("#111111"))
    c.setLineWidth(1)
    c.line(36, 82, pw - 36, 82)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(44, 54, textwrap.shorten(project.upper(), 40, placeholder="..."))
    for i, (a, b) in enumerate((("SHEET", number), ("ISSUED FOR", "FIRST STUDY"), ("DATE", "NOT FOR CONSTRUCTION"))):
        c.setFont("Helvetica", 7)
        c.drawString(700 + i * 130, 64, a)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(700 + i * 130, 50, b)
    c.setLineWidth(2)
    c.rect(14, 14, pw - 28, ph - 28, stroke=1, fill=0)
    c.showPage()
    c.save()

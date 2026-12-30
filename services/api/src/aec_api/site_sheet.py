"""The site logistics plan as a drawing sheet and as plain notes, both from `aec_data.site_logistics.plan`."""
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


def text(p: dict[str, Any]) -> str:
    def block(title: str, rows: list[str]) -> str:
        return title + "\n\n" + "\n".join("- " + r for r in rows) + "\n"
    law = ("Rules used, read December 30, 2026: New York City Building Code 3307.6 and 3307.7 (shed and fence) with Local Law 47 of 2025, "
           "3303.8 and 3303.12 (standpipe and hoist), 1 RCNY 3319-01 (cranes), and 34 RCNY 2-05 and 2-11 (sidewalk and street).\n") if p["nyc"] else (
           "The shed, fence and hoist follow New York City's rules as a starting point. Check the local code.\n")
    return (block("Site logistics: a first plan", notes(p)) + "\n" + block("Permits and agreements to get", p["needs"]) + "\n"
            + block("Not known yet", assumptions(p)) + "\n" + law)


def pdf(p: dict[str, Any], project: str) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas
    buf = io.BytesIO()
    pw, ph = landscape(A3)
    c = Canvas(buf, pagesize=(pw, ph))
    c.setTitle(f"{project} site logistics")
    x0, y0, w, h = 40.0, 110.0, 720.0, ph - 150.0          # the drawing; the notes stand to its right
    lot = next(s["rect"] for s in p["shapes"] if s["kind"] == "lot")
    road = next(s["rect"] for s in p["shapes"] if s["kind"] == "road")
    pad = 4.0
    wide = [s["rect"] for s in p["shapes"] if s["kind"] in ("lot", "shed", "pump", "mixer")]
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
    for s in p["shapes"]:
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
            c.circle(*at(*s["circle"][:2]), s["circle"][2] * k, stroke=st, fill=0)
    c.setDash([])
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica", 8)
    for label, x, y, left_side in names:
        (c.drawString if left_side else c.drawCentredString)(x, y, label)
    c.restoreState()
    # --- title, scale, key
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x0, ph - 34, "SITE LOGISTICS PLAN")
    c.setFont("Helvetica", 8)
    c.drawString(x0 + 160, ph - 34, f"1:{round(1 / (k * 0.000352778))}. Street at the bottom. Street sizes are assumed.")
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
    for kind, name in KEY:
        if not any(s["kind"] == kind for s in p["shapes"]):
            continue
        st, fl = pen(kind)
        if fl or kind == "crane":
            c.rect(nx, ny - 1, 14, 7, stroke=st, fill=fl)
        else:
            c.line(nx, ny + 2.5, nx + 14, ny + 2.5)
        c.setDash([])
        c.setFillColor(HexColor("#111111"))
        c.setFont("Helvetica", 7.6)
        c.drawString(nx + 20, ny, name)
        ny -= 11
    ny -= 6
    column("HOW IT WORKS", notes(p))
    column("PERMITS AND AGREEMENTS TO GET", p["needs"])
    column("NOT KNOWN YET", assumptions(p))
    # --- the title strip, as on the other sheets
    c.setStrokeColor(HexColor("#111111"))
    c.setLineWidth(1)
    c.line(36, 82, pw - 36, 82)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(44, 54, textwrap.shorten(project.upper(), 40, placeholder="..."))
    for i, (a, b) in enumerate((("SHEET", "L-101"), ("ISSUED FOR", "FIRST STUDY"), ("DATE", "NOT FOR CONSTRUCTION"))):
        c.setFont("Helvetica", 7)
        c.drawString(700 + i * 130, 64, a)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(700 + i * 130, 50, b)
    c.setLineWidth(2)
    c.rect(14, 14, pw - 28, ph - 28, stroke=1, fill=0)
    c.showPage()
    c.save()
    return buf.getvalue()

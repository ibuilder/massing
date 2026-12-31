"""The steel frame and how it goes up (`aec_data.steel_frame`, `aec_data.steel_erection`) as a drawing sheet, plain notes, a
list of lifts, and the short lists the start page draws."""
from __future__ import annotations

import csv
import io
from typing import Any

from .site_sheet import _block, finish

FT, LB = 0.3048, 2.2046
#: one colour for each zone, in the order they go up
ZONES = ("#2c7a5b", "#1769aa", "#b8860b", "#8a5a9e", "#c1440e", "#4f5d2f", "#c1121f", "#5b656b")


def _ft(m: float) -> str:
    return f"{m / FT:.0f} ft"


def _lb(kg: float) -> str:
    return f"{round(kg * LB / 10) * 10:,} lb"


def _floors(step: dict[str, Any], top: int) -> str:
    """The floors whose beams this step sets, as people count them: the beams over floor 1 hold up floor 2, and the last ones the roof."""
    names = [("the roof" if n == top else f"floor {n + 1}") for n in range(step["levels"][0], step["levels"][1] + 1)]
    return " and ".join(names)


def notes(f: dict[str, Any], e: dict[str, Any]) -> list[str]:
    c, crane = f["count"], e["crane"]
    beams = sum(v for k, v in c.items() if k != "column")
    h, r = e["heaviest"], e["farthest"]
    out = [f"The frame: {f['tons']:g} tons in {c['column']} column lengths and {beams} beams, with {f['bolts']:,} field bolts and {f['rods']} anchor rods. The concrete core and stairs brace it.",
           f"The order: {len(e['zones'])} zone{'s' if len(e['zones']) != 1 else ''} along the street, starting beside the core. "
           + ("Columns come two stories long, so the crane goes round once for every two floors. " if any(b - a == 2 for a, b in f["tiers"]) else "Columns come one story long. ")
           + "In each zone the columns go first, then each floor of beams from the bottom.",
           f"Time: {len(e['lifts'])} pieces at 30 lifts a day, plus the deck, take about {e['lift_days']} working days for one crew and one crane. The last zone is decked on day {e['days']}.",
           f"Heaviest piece: {h['mark']}, a {h['section']} {h['kind']} at {_lb(h['kg'])}, set {_ft(h['radius_m'])} from the crane. Farthest: {r['mark']}, {_lb(r['kg'])} at {_ft(r['radius_m'])}.",
           ("The crane parks in the street in front of the zone it is working on, " + (f"{len({tuple(s) for s in e['spots']})} places in all." if crane["moves"] else "one place for the whole job.")) if crane["on_street"] else
           "The tower crane stays in one place and reaches every piece.",
           (f"The crane in the site plan is big enough: the hardest lift is {e['hardest_tm']:.0f} metric ton-meters and it was sized for {crane['moment_tm']:.0f}." if e["enough"] else
            f"The crane in the site plan is too small for this. The hardest lift is {e['hardest_tm']:.0f} metric ton-meters and it was sized for {crane['moment_tm']:.0f}.")
           + " The supplier's load chart decides.",
           f"Trucks for the steel: {e['trucks']}, at most {e['trucks_a_day']} new one{'s' if e['trucks_a_day'] != 1 else ''} a day, loaded so the first piece needed comes off first."
           + (f" {e['long']} pieces are longer than 40 ft and need a longer trailer." if e["long"] else "") + f" The deck comes on {e['deck_trucks']} more."]
    if e["waited"]:
        out.append(f"The crane waits {e['waited']:g} days for deck. Another deck crew would save that.")
    return out


def needs(e: dict[str, Any]) -> list[str]:
    out = ["Written notice to the erector that the footings reached 75% of their design strength, before the first column",
           "A deck or planks on the floor no more than two stories or 30 ft below the work",
           "Two bolts wrench-tight at each end of a beam before the crane lets go",
           "Edge columns 48 in. above each floor, with safety cables on them",
           "Core walls poured ahead of the steel that ties into them",
           "An erection plan and crane plan by an engineer"]
    if e["pour_by"]:
        a, b = e["pour_by"][0]
        out.append(f"Concrete on floor {a + 1} before steel goes above level {b}, and so on up: no more than eight stories between them")
    return out


_FOR = {"fire": "sprinklers", "cold": "cold water", "hot": "hot water", "power": "electric", "refrigerant": "heat pump lines", "air": "fresh air", "supply": "heating", "drain": "drains"}


def unknowns(f: dict[str, Any]) -> list[str]:
    return ["Sizes are first sizes for weight alone. Wind, earthquake, connections, base plates, camber and vibration are not worked out.",
            f"Beams hang up to {f['deepest_m'] / 0.0254:.0f} in. below the floor, leaving {(f['f2f'] - 0.15 - f['deepest_m']) / FT:.1f} ft under the deepest. Pipes pass through holes in them, and those holes are checked for size and place only.",
            "The steel needs fireproofing. It is not drawn or counted.",
            "The outside wall is taken as brick on the edge beams, and footings are still sized for a heavier concrete frame.",
            "Weather, street closing hours and deliveries to a busy street are not in the days."]


def text(f: dict[str, Any], e: dict[str, Any]) -> str:
    steps = [f"Step {s['n']}, days {int(s['start']) + 1} to {max(int(s['start']) + 1, int(s['end'] - 1e-6) + 1)}: zone {s['zone']}, {_floors(s, f['floors'])}. {s['pieces']} pieces, {_lb(s['kg'])}, "
             f"up to {_ft(s['radius_m'])} from the crane. Bolted and decked on day {int(s['decked'] - 1e-6) + 1}." for s in e["steps"]]
    law = "Safety rules read December 31, 2026: OSHA 29 CFR 1926.752, 754 and 756. Sizes use the strength formulas of AISC 360.\n"
    return "\n".join((_block("Steel erection: a first plan", notes(f, e)), _block("Before and during", needs(e)), _block("Step by step", steps), _block("Not worked out yet", unknowns(f)), law))


def lifts_csv(e: dict[str, Any]) -> str:
    from aec_data.cells import cell as csv_cell  # type: ignore
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Lift", "Day", "Step", "Zone", "Truck", "Piece", "Kind", "Section", "Length ft", "Weight lb", "Feet from crane", "Field bolts"])
    for n in e["lifts"]:
        w.writerow([n["n"], n["day"], n["step"], n["zone"], n["truck"], csv_cell(n["mark"]), csv_cell(n["kind"]), csv_cell(n["section"]), round(n["length_m"] / FT, 1), round(n["kg"] * LB), round(n["radius_m"] / FT), n["bolts"]])
    return out.getvalue()


def holes_csv(f: dict[str, Any]) -> str:
    """Every hole in every beam, for whoever cuts the steel."""
    from aec_data.cells import cell as csv_cell  # type: ignore
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Piece", "Section", "Hole", "Center from the end toward the street or the left, in.", "Top of beam to top of hole, in.", "Width in.", "Height in.", "For", "Needs an engineer because"])
    for q in f["pieces"]:
        for k, h in enumerate(q.get("holes") or (), 1):
            w.writerow([csv_cell(q["mark"]), csv_cell(q["section"]), k, *(round(h[v] / 0.0254, 1) for v in ("at", "top", "wide", "tall")),
                        csv_cell(" and ".join(_FOR[v] for v in h["for"])), csv_cell(" and ".join(h["why"]))])
    return out.getvalue()


def page(f: dict[str, Any], e: dict[str, Any]) -> dict[str, Any]:
    """For the start page. A lift is [kind, x, y, z, x, y, z, depth, width, kilograms, metres from the crane, working day], in order."""
    from aec_data.steel_frame import section  # type: ignore
    kinds = ["column", "girder", "beam", "filler"]
    rows = []
    for n in e["lifts"]:
        s = section(n["section"])
        rows.append([kinds.index(n["kind"]), *(round(v, 2) for v in (*n["a"], *n["b"])), round(s["d"], 2), round(s["bf"], 2), round(n["kg"]), n["radius_m"], n["day"]])
    steps, at = [], 0
    for s in e["steps"]:
        steps.append({"from": at, "to": at + s["pieces"], "zone": s["zone"], "what": _floors(s, f["floors"]), "crane": s["spot"]})
        at += s["pieces"]
    return {"lifts": rows, "marks": [f"{n['mark']}, {n['section']}" for n in e["lifts"]], "steps": steps, "days": e["days"], "notes": notes(f, e), "needs": needs(e), "unknown": unknowns(f)}


def pdf(f: dict[str, Any], e: dict[str, Any], shapes: list[dict], project: str) -> bytes:
    """The typical floor of beams coloured by zone, with the columns, the core, the street and where the crane stands."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen.canvas import Canvas
    buf = io.BytesIO()
    pw, ph = landscape(A3)
    c = Canvas(buf, pagesize=(pw, ph))
    c.setTitle(f"{project} steel erection plan")
    x0, y0, w, h = 40.0, 110.0, 720.0, ph - 150.0
    at_ = {s["kind"]: s["rect"] for s in shapes if s["kind"] in ("lot", "building", "sidewalk", "road")}
    lot, side = at_["lot"], at_["sidewalk"]
    low = min(side[1] - 9.0, min(s[1] for s in e["spots"]) - 5.0)
    high, left, right = max(lot[3], max(s[1] for s in e["spots"]) + 5.0) + 1, lot[0] - 3, lot[2] + 3
    k = min(w / (right - left), h / (high - low))
    ox, oy = x0 + (w - (right - left) * k) / 2, y0 + (h - (high - low) * k) / 2

    def at(x: float, y: float) -> tuple[float, float]:
        return ox + (x - left) * k, oy + (y - low) * k

    def rect(r: Any, fill: str | None, stroke: str | None, wide: float = 0.6) -> None:
        (a, b), (d, g) = at(max(r[0], left), max(r[1], low)), at(min(r[2], right), min(r[3], high))
        if fill:
            c.setFillColor(HexColor(fill))
        if stroke:
            c.setStrokeColor(HexColor(stroke))
        c.setLineWidth(wide)
        c.rect(a, b, d - a, g - b, stroke=int(bool(stroke)), fill=int(bool(fill)))
    rect((left, low, right, side[1]), "#e4e4e0", None)
    rect(side, "#f5f4ef", None)
    rect(lot, None, "#111111", 1.4)
    for b in f["blocks"]:
        rect(b, "#d5dbde", "#8f979c")
    c.setFont("Helvetica", 7)
    c.setFillColor(HexColor("#5b656b"))
    for b in f["blocks"]:
        c.drawCentredString(*at((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), "concrete")
    c.drawString(*at(left + 0.5, side[1] + 0.6), "Sidewalk")
    c.drawString(*at(left + 0.5, low + 0.6), "Roadway")
    level = 1
    for n in e["lifts"]:
        color = HexColor(ZONES[(n["zone"] - 1) % len(ZONES)])
        c.setStrokeColor(color)
        if n["kind"] == "column" and n["tier"] == 0:
            x, y = at(*n["a"][:2])
            c.setFillColor(color)
            c.rect(x - 2.6, y - 2.6, 5.2, 5.2, stroke=0, fill=1)
        elif n["kind"] != "column" and n["level"] == level:
            c.setLineWidth({"girder": 2.2, "beam": 1.5}.get(n["kind"], 0.8))
            c.line(*at(*n["a"][:2]), *at(*n["b"][:2]))
            (x, y), flat = at((n["a"][0] + n["b"][0]) / 2, (n["a"][1] + n["b"][1]) / 2), n["a"][1] == n["b"][1]
            if n["length_m"] * k > 48:
                c.setFillColor(HexColor("#111111"))
                c.setFont("Helvetica", 5)
                c.saveState()
                c.translate(x, y)
                c.rotate(0 if flat else 90)
                c.drawCentredString(0, 2.5, n["section"])
                c.restoreState()
    last = None
    for i, spot in enumerate(e["spots"]):
        if spot != last:
            r = (spot[0] - 3.0, spot[1] - 3.0, spot[0] + 3.0, spot[1] + 3.0)
            rect(r, None, "#a93119", 1.6)
        c.setFillColor(HexColor("#a93119"))
        c.setFont("Helvetica-Bold", 8)
        if e["crane"]["on_street"] and len({tuple(s) for s in e["spots"]}) > 1:
            c.drawCentredString(*at(spot[0], spot[1] - 0.4), f"Crane, zone {i + 1}")
        elif not i:
            c.drawCentredString(*at(spot[0], spot[1] - 0.4), "Crane")
        last = spot

    def mark(i: int) -> Any:
        def draw(x: float, y: float) -> None:
            c.setFillColor(HexColor(ZONES[i % len(ZONES)]))
            c.rect(x, y + 1, 14, 3, stroke=0, fill=1)
        return draw
    key = [(f"Zone {i + 1}, {'first up' if not i else 'then'}", mark(i)) for i in range(len(e["zones"]))]
    finish(c, project, "STEEL ERECTION PLAN", "S-102", k, "Beams that hold up floor 2, by zone. Street at the bottom." if f["floors"] > 1 else "Roof beams, by zone. Street at the bottom.", key,
           [("HOW IT GOES UP", notes(f, e)), ("BEFORE AND DURING", needs(e)), ("NOT WORKED OUT YET", unknowns(f))])
    return buf.getvalue()

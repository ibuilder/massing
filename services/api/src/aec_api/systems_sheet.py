"""The pipes, sprinklers, ducts and feeders of a planned building (`aec_data.systems_layout`) as four drawing sheets, as
plain notes, and as the short lists the start page draws."""
from __future__ import annotations

import collections
import io
from typing import Any

from aec_data.systems_layout import COLORS  # type: ignore

from .site_sheet import _block, finish

FT = 0.3048
_NAMES = {"drain": "Drains", "cold": "Cold water", "hot": "Hot water", "fire": "Sprinkler pipes and sprinklers", "supply": "Heating and cooling ducts",
          "air": "Fresh air and exhaust ducts", "refrigerant": "Heat pump lines to the roof", "power": "Electric feeders and panels"}
#: kind -> (what the key calls it, colour)
KEY = {k: (name, COLORS[k]) for k, name in _NAMES.items()}
SHEETS = (("P-101", "PLUMBING PLAN", ("drain", "cold", "hot")), ("FP-101", "SPRINKLER PLAN", ("fire",)),
          ("M-101", "HEATING, COOLING AND FRESH AIR PLAN", ("supply", "air", "refrigerant")), ("E-101", "ELECTRIC FEEDER PLAN", ("power",)))
_FRACTIONS = {0.0: "", 0.25: " 1/4", 0.5: " 1/2", 0.75: " 3/4"}


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else many or one + 's'}"


def _inch(d: float) -> str:
    whole = int(d)
    return ((str(whole) if whole else "") + _FRACTIONS.get(round(d - whole, 2), f"{d - whole:.2f}"[1:])).strip() + " in."


def _holes(b: dict[str, Any]) -> str:
    return (f"Pipes and air ducts go through {_n(b['holes'], 'hole')} in {_n(b['beams'], 'steel beam')}, cut in the shop. Heating ducts and drains go under the beams. "
            "The package lists every hole in steel-holes.csv.")


def notes(s: dict[str, Any]) -> dict[str, list[str]]:
    """What the design works out and where it falls short, by sheet."""
    feet, homes, room = s["feet"], s["homes"], s["service_room"]
    need = f"{room['need']['long_m'] / FT:.0f} ft by {room['need']['wide_m'] / FT:.0f} ft"
    none = s["no_closet"]
    short = "No apartment has a" if none == homes else f"{_n(none, 'apartment')} {'has' if none == 1 else 'have'} no"
    plumbing = [f"Cold water: {feet.get('cold', 0):,} ft of pipe from the meter at the front to every bath, kitchen and washer.",
                *([_holes(s["beams"])] if s.get("beams") else []),
                "Hot water: each apartment has its own electric water heater."
                + (f" {short} closet big enough for one, so it is not drawn there. Add a closet, or heat water for the whole building." if none else ""),
                f"Drains: {_n(s['stacks'], 'stack')}, 4 in. or larger, fall to the ground floor and join one line under it to the sewer. "
                f"The farthest one drops {s['drain_fall_m'] / FT:.1f} ft on the way, at 1/8 in. a foot."]
    if s["offsets"]:
        plumbing.append(f"In {_n(s['offsets'], 'place')} a bath or kitchen has none below it, so its drain steps across under the floor. Lining them up would save that.")
    fire = [f"{_n(s['sprinklers'], 'sprinkler')} in the apartments and halls, at most 15 ft apart, each covering no more than 200 sq ft.",
            f"{feet.get('fire', 0):,} ft of pipe, sized by how many sprinklers it feeds. A hydraulic calculation usually makes it smaller.",
            "The riser stands in the stair. Sprinklers inside the stairs are not drawn."]
    air = ["Each apartment has a heat pump in its ceiling and a unit on the roof. "
           + (f"The roof holds all {homes}." if s["roof_units"] >= homes and homes > 1 else "The roof has room for it." if s["roof_units"] >= homes else
              f"The roof only holds {s['roof_units']} of {homes}, clear of the stairs and the fire path. The others need a unit that serves several apartments."),
           "Each apartment has its own ventilator. It takes 20 cubic feet of air a minute from each bath and 25 from the kitchen, and brings in as much fresh air through the outside wall.",
           "Ducts carry 0.6 cubic feet of air a minute for each square foot. That is a guess until a heat loss calculation is made."]
    if s["roof"]["paths"]:
        air.append("Lines on the roof may cross the Fire Department's clear path. Route them around it, or cover them with a ramp.")
    if s["soffits"]:
        air.append(f"In {_n(s['soffits'], 'room')} a duct or drain hangs low enough to leave less than 8 ft, or 7 ft in a hall or bath. Move it, or raise the floor height.")
    power = [f"A feeder runs from the meters to a panel in each apartment. Where they share a path, one line stands for the whole bundle: {feet.get('power', 0):,} ft of path.",
             "The room beside the lobby holds the meters, the main switch and the water and fire entries." if room["fits"] else
             f"The room beside the lobby is too small for the meters, the main switch and the water and fire entries. They need about {need}." if room["room"] else
             f"There is no room yet for the meters, the main switch and the water and fire entries. They need about {need} on the ground floor or in a cellar."]
    return {"P-101": plumbing, "FP-101": fire, "M-101": air, "E-101": power}


def unknowns(s: dict[str, Any]) -> list[str]:
    n, beams = len(s["runs"]), s.get("beams")
    out = ["Fittings, valves, vents, pipe slopes, wall chases, sleeves through walls and footings, lights, outlets and wiring are not drawn.",
           f"Water pressure{', ' if beams is None else ' and '}heat loss{' and clearance to beams' if beams is None else ''} are not checked. Engineers have to design and stamp these systems."]
    if beams:
        if beams["strengthen"]:
            out.insert(0, f"{_n(beams['strengthen'], 'beam hole')} of {beams['holes']:,} {'is' if beams['strengthen'] == 1 else 'are'} too near a flange or the end of the beam, or too big for a plain hole. "
                          "An engineer has to strengthen the beam there or move the pipe.")
        if beams["clash"]:
            out.insert(0, f"{_n(beams['clash'], 'piece')} of pipe or duct still {'runs' if beams['clash'] == 1 else 'run'} into a steel beam where no hole can go.")
    if s.get("bare"):
        out.insert(0, f"The {s['bare'].lower()} has no pipes, ducts, sprinklers or power of its own yet. Its tenant's design adds them, and the water, sewer and electric sizes here do not count them.")
    if s["beyond"]:
        names = {"fire": "sprinkler", "drain": "drain", "cold": "cold water"}
        out.insert(0, f"The largest {' and '.join(names[k] for k in s['beyond'])} pipes carry more than the sizing tables cover. Their sizes are placeholders until an engineer calculates them.")
    if s["touching"]:
        out.insert(0, f"{s['touching']:,} of {n:,} pieces of pipe and duct still touch another system. Somebody has to move them apart before this is built.")
    return out


def text(s: dict[str, Any], nyc: bool) -> str:
    said = notes(s)
    law = ("Sizes from New York City Plumbing Code tables 709.1 and 710.1 and appendix E, Mechanical Code table 403.3, and the NFPA 13 pipe schedule for "
           "light hazard, read December 30, 2026.\n") if nyc else "Sizes follow New York City's rules as a starting point. Check the local codes.\n"
    return "\n".join([*(_block(title.capitalize(), said[number]) for number, title, _ in SHEETS), _block("Not worked out yet", unknowns(s)), law])


def page(s: dict[str, Any], floors: int, f2f: float) -> dict[str, Any]:
    """The same systems for the start page: each piece once, with the floors it repeats on. Heights are above that floor.
    A run is [kind, x, y, z, x, y, z, width or 0, thickness] and a piece of gear is [kind, x, y, z, width, depth, height]."""
    kinds = list(KEY)

    def level(i: int) -> float:
        return i * f2f + (s.get("ground_extra", 0.0) if i else 0.0)
    where: dict[tuple, list[int]] = collections.defaultdict(list)
    for r in s["runs"]:
        i = r["floor"]
        a, b = ([round(p[0], 2), round(p[1], 2), round(p[2] - level(i), 2)] for p in (r["a"], r["b"]))
        where["runs", (kinds.index(r["kind"]), *a, *b, round(r["wide"], 2), round(r["tall"], 2) if r["wide"] else round(r["in"] * 0.0254, 3))].append(i)
    for g in s["gear"]:
        i, (x, y, z) = g["floor"], g["at"]
        where["gear", (kinds.index(g["kind"]), round(x, 2), round(y, 2), round(z - level(i), 2), *(round(v, 2) for v in g["size"]))].append(i)
    groups: dict[tuple, dict[str, Any]] = {}
    for (what, row), on in where.items():
        key = tuple(sorted(set(on)))
        groups.setdefault(key, {"floors": list(key), "runs": [], "gear": []})[what].append(list(row))
    said = notes(s)
    return {"key": [[k, *KEY[k]] for k in kinds], "groups": list(groups.values()), "notes": [r for number, *_ in SHEETS for r in said[number]], "unknown": unknowns(s)}


def _typical(plans: list[dict]) -> int:
    """An upper floor like most of the others."""
    counts = [len(p["units"]) for p in plans]
    return counts.index(collections.Counter(counts[1:]).most_common(1)[0][0], 1) if len(plans) > 1 else 0


def pdfs(s: dict[str, Any], plans: list[dict], fw: float, fd: float, project: str) -> list[bytes]:
    typical = _typical(plans)
    floors = [(0, "GROUND FLOOR"), *([(typical, f"FLOOR {typical + 1}, A TYPICAL FLOOR")] if typical else [])]
    return [_sheet(s, plans, fw, fd, project, number, title, kinds, [*floors, (-1, "ROOF")] if number == "M-101" else floors) for number, title, kinds in SHEETS]


def _sheet(s: dict[str, Any], plans: list[dict], fw: float, fd: float, project: str, number: str, title: str, kinds: tuple[str, ...],
           panels: list[tuple[int, str]]) -> bytes:
    """One system or group of systems, on the ground floor, a typical floor and, for the heat pumps, the roof."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen.canvas import Canvas
    pw, ph = landscape(A3)
    x0, y0, w, h, gap = 40.0, 110.0, 720.0, ph - 150.0, 26.0
    k, across = max((min(w / n / (fw + 1), (h / -(-len(panels) // n) - gap) / (fd + 1)), n) for n in range(1, len(panels) + 1))
    down = -(-len(panels) // across)
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(pw, ph))
    c.setTitle(f"{project} {title.lower()}")
    for n, (floor, name) in enumerate(panels):
        middle = x0 + w / across * (n % across + 0.5), y0 + h - h / down * (n // across + 0.5) + gap / 2
        _panel(c, s, plans, fw, fd, kinds, floor, name, middle, k)

    def mark(kind: str) -> Any:
        def draw(x: float, y: float) -> None:
            c.setFillColor(HexColor(KEY[kind][1]))
            c.rect(x, y + 1, 14, 3, stroke=0, fill=1)
        return draw
    finish(c, project, title, number, k, "Street at the bottom. Dashed lines run under the ground floor. Circles go up or down.",
           [(KEY[kind][0], mark(kind)) for kind in kinds], [("HOW IT WORKS", notes(s)[number]), ("NOT WORKED OUT YET", unknowns(s))])
    return buf.getvalue()


def _panel(c: Any, s: dict[str, Any], plans: list[dict], fw: float, fd: float, kinds: tuple[str, ...], floor: int, name: str, middle: tuple[float, float], k: float) -> None:
    """One floor, or the roof when `floor` is -1: its walls in gray, then the systems in their colours."""
    from reportlab.lib.colors import HexColor

    from aec_data import floor_layout, room_layout  # type: ignore

    def at(x: float, y: float) -> tuple[float, float]:
        return middle[0] + x * k, middle[1] + y * k

    def rect(r: Any, fill: str | None, stroke: str | None, wide: float = 0.5) -> None:
        (a, b), (d, e) = at(r[0], r[1]), at(r[2], r[3])
        if fill:
            c.setFillColor(HexColor(fill))
        if stroke:
            c.setStrokeColor(HexColor(stroke))
        c.setLineWidth(wide)
        c.rect(a, b, d - a, e - b, stroke=int(bool(stroke)), fill=int(bool(fill)))

    rect((-fw / 2, -fd / 2, fw / 2, fd / 2), None, "#8f979c", 2.0)
    c.setFillColor(HexColor("#111111"))
    c.setFont("Helvetica-Bold", 8)
    c.drawString(at(-fw / 2, 0)[0], at(0, -fd / 2)[1] - 13, name)
    if floor < 0:
        for what, all_, fill, line in (("clear path", s["roof"]["paths"], "#f1f3f4", None), ("stairs, elevator", s["roof"]["bulkheads"], "#d5dbde", "#8f979c")):
            for r in all_:
                rect(r, fill, line)
            c.setFillColor(HexColor("#5b656b"))
            c.setFont("Helvetica", 6.5)
            for r in all_[:1]:
                c.drawCentredString(*at((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), what)
    else:
        o = floor_layout.outline(fw, fd, plans[floor])
        rooms = [room_layout.outline(u) for u in plans[floor]["units"]]
        for r in (*o["stairs"], *([o["lift"]] if o.get("lift") else [])):
            rect(r, "#eceff1", "#b5bcc0")
        for f in (f for u in rooms for f in u["fixtures"]):
            rect(f["rect"], None, "#b5bcc0", 0.4)
        walls = [*(p for u in rooms for p in u["partitions"]), *o["walls"]]
        c.setLineCap(2)
        c.setStrokeColor(HexColor("#b5bcc0"))
        for wl in walls:
            c.setLineWidth(wl["t"] * k)
            c.line(*at(*wl["a"]), *at(*wl["b"]))
        c.setLineCap(0)
        c.setStrokeColor(HexColor("#ffffff"))
        for wl, d in [(q, d) for q in walls for d in q["doors"]]:                      # the doorways, cut out of them
            (x, y), half = d["at"], d["w"] / 2
            along = abs(wl["b"][0] - wl["a"][0]) > abs(wl["b"][1] - wl["a"][1])
            c.setLineWidth(wl["t"] * k + 1.0)
            c.line(*(*at(x - half, y), *at(x + half, y)) if along else (*at(x, y - half), *at(x, y + half)))
    here, roof = floor if floor >= 0 else len(plans) - 1, len(plans) * s["f2f"] + s.get("ground_extra", 0.0)
    labels: list[tuple[float, float]] = []
    for kind in kinds:
        color = HexColor(KEY[kind][1])
        for r in (r for r in s["runs"] if r["kind"] == kind and r["floor"] == here and (min(r["a"][2], r["b"][2]) > roof) == (floor < 0)):
            (a, b), (d, e) = at(*r["a"][:2]), at(*r["b"][:2])
            c.setStrokeColor(color)
            if abs(a - d) + abs(b - e) < 0.05:                                       # a riser, seen from above
                c.setFillColor(HexColor("#ffffff"))
                c.setLineWidth(0.8)
                c.circle(a, b, max(1.3, r["in"] * 0.0127 * k), stroke=1, fill=1)
                continue
            c.setLineWidth(max(0.9, (r["wide"] or r["in"] * 0.0254) * k))
            c.setDash([4, 2] if r["a"][2] < 0 else [])
            c.line(a, b, d, e)
            c.setDash([])
            mid = ((a + d) / 2, (b + e) / 2)
            if not r["wide"] and abs(a - d) + abs(b - e) > 40 and all(abs(mid[0] - p) + 2 * abs(mid[1] - q) > 60 for p, q in labels):
                labels.append(mid)
                c.setFillColor(HexColor("#111111"))
                c.setFont("Helvetica", 5.6)
                c.drawString(mid[0] + 2, mid[1] + 2.5, _inch(r["in"]))
        for g in (g for g in s["gear"] if g["kind"] == kind and g["floor"] == here and (g["at"][2] > roof) == (floor < 0)):
            if g["name"] == "Sprinkler":
                c.setFillColor(color)
                c.circle(*at(*g["at"][:2]), 1.7, stroke=0, fill=1)
            else:
                (x, y), (sx, sy) = g["at"][:2], g["size"][:2]
                rect((x - sx / 2, y - sy / 2, x + sx / 2, y + sy / 2), "#ffffff", KEY[kind][1], 0.9)

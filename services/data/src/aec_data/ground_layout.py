"""A shop, cafe or office at street level, under apartments — the ground floor as its own plan.

Pure plan geometry (metres, origin at the plate centre, +y = rear), no IFC, like `floor_layout` and
`walkup_layout`, and in the same plan shape so the model, the price and the drawing read one plan.

**What the building still owes at grade, and why the shop is what is left.** The apartments above need
a way in from the street and the stair and lift that serve them have to come down through this floor
in the SAME place they stand on every floor above — a lift that moves sideways between storeys cannot
be built. So the plan reuses `floor_layout.core_plan` and `floor_layout.plan_floor`'s stair with the
identical arguments rather than placing its own, and the shop takes the frontage that is left:

    | lobby (the stair stands in it, and it reaches the street and the lift) | shop |

Measured over the plate shapes the start page actually produces (12.0 x 15.0 m up to 60.0 x 19.8 m),
every cored building leaves a shop at least 6.4 m wide, so this is not a feature that only works on a
generous lot. It does NOT work on a one-stair walk-up under about 25 ft of frontage: the stair and the
way past it take everything there is, which is why `problem` refuses those instead of drawing a slot.

**Parking at grade is deliberately not here.** `massing.generate_ifc` already draws SURFACE stalls;
structured parking inside the ground floor needs a curb cut, a drive aisle and a ramp, and a shop-shaped
plan with the word "parking" on it would be a drawing nobody could build from.
"""
from __future__ import annotations

from typing import Any

from .floor_layout import EXT_WALL, PARTITION, STAIR_W, core_outline, core_plan, wall_lines

#: Floor-to-floor of a ground floor that holds a shop. A retail tenant wants a 3 m ceiling and the
#: duct, sprinkler and light layer above it takes most of a metre; at a residential 3.2 m the clear
#: height lands near 2.5 m, which is legal (NYC BC 1208.2 asks 7'6") but is a back room, not a shop.
GROUND_F2F = 4.3
LOBBY_W = 2.4             # residential lobby, clear of the stair: a mailbox bank and a door that swings
MIN_SHOP_W = 4.5          # a shop narrower than this has no frontage: a door and one window bay
MIN_SHOP_M2 = 30.0        # under this it is a kiosk; NYC BC 1004 occupant load stops being a shop
MIN_BOH_M2 = 10.0         # a stockroom smaller than this is a cupboard, so it is not drawn as a room
STOREFRONT_SILL = 0.3     # shopfront glass runs to the floor, near enough: a 300 mm kickplate
STOREFRONT_HEAD = 3.0     # and up to the ceiling line rather than the residential ribbon band

#: What the ground floor can hold, and the name each use carries into the model and the price.
USES = {"retail": "Shop", "cafe": "Cafe", "office": "Office"}


def phrase(use: str) -> str:
    """"a shop" / "a cafe" / "an office" — the ground use as it reads inside a sentence.

    Three refusal messages interpolated the raw key and said "a retail at street level needs at
    least two floors". `retail` is the API's value, not a noun a person uses, and the article was
    wrong for `office` either way. `USES` already held the words; nothing was reading them.
    """
    word = USES.get(use, use).lower()
    return f"{'an' if word[:1] in 'aeiou' else 'a'} {word}"


def problem(fw: float, fd: float, use: str, walkup: bool = False) -> str | None:
    """Why this building cannot have `use` at street level, in a sentence, or None."""
    if use not in USES:
        known = ", ".join(sorted(USES))
        return f"A ground floor can hold {known}; this asks for {use!r}."
    if walkup:
        # one stair, no lift, and the way past it eats the frontage a shop needs
        left = (fw - EXT_WALL) - STAIR_W - PARTITION
        return (f"A walk-up this narrow has no frontage left for a shop: {left:.1f} m beside the stair, "
                f"and a shop needs {MIN_SHOP_W} m." if left < MIN_SHOP_W else None)
    band = STAIR_W + PARTITION + LOBBY_W + PARTITION
    if (fw - EXT_WALL) - band < MIN_SHOP_W:
        return (f"The stair and the way in to the apartments take {band:.1f} m of the {fw:.1f} m frontage, "
                f"leaving less than the {MIN_SHOP_W} m a shop needs.")
    return None


def _rect(x0: float, y0: float, x1: float, y1: float) -> dict[str, float]:
    return {"cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2, "w": x1 - x0, "d": y1 - y0}


def plan_ground(fw: float, fd: float, *, use: str = "retail", lat_core: dict | None = None,
                core_wall: float = 0.0) -> dict[str, Any]:
    """The ground floor: a shop on the street, a lobby holding the stair and reaching the lift, and
    the core and stair exactly where `floor_layout.plan_floor` puts them on the floors above."""
    corridor_w = min(2.0, fd * 0.2)
    bay_d = (fd - corridor_w) / 2
    hw, hd = fw / 2, fd / 2
    inner_x0, inner_x1 = -hw + EXT_WALL / 2, hw - EXT_WALL / 2
    front, rear = -(hd - EXT_WALL / 2), hd - EXT_WALL / 2

    core = core_plan(fw, fd, corridor_w, bay_d, lat_core, core_wall)
    core_front = core["cy"] - core["d"] / 2
    stair_d = min(4.0, bay_d - PARTITION - EXT_WALL)
    stair = {"cx": inner_x0 + STAIR_W / 2, "cy": -(corridor_w / 2 + PARTITION + stair_d / 2),
             "w": STAIR_W, "d": stair_d, "x1": inner_x0 + STAIR_W + PARTITION / 2}

    # the lobby runs the left band from the street to the lift; the stair stands inside it and its
    # door opens east into it, so one strip discharges the stair AND reaches the apartments' lift
    lobby_x1 = stair["x1"] + LOBBY_W
    lobby = _rect(inner_x0, front, lobby_x1, core_front)
    lobby["net_m2"] = round(lobby["w"] * lobby["d"] - stair["w"] * stair["d"], 1)

    shop_x0 = lobby_x1 + PARTITION
    shop = _rect(shop_x0, front, inner_x1, core_front)
    shop["area_m2"] = round(shop["w"] * shop["d"], 1)

    # a stockroom behind the shop, in whichever rear corner has the room, where there is enough of one
    boh = None
    gaps = [(core["cx"] - core["w"] / 2 - core["wall"] / 2 - shop_x0, shop_x0, core["cx"] - core["w"] / 2 - core["wall"] / 2),
            (inner_x1 - (core["cx"] + core["w"] / 2 + core["wall"] / 2), core["cx"] + core["w"] / 2 + core["wall"] / 2, inner_x1)]
    width, bx0, bx1 = max(gaps)
    if width > 0 and width * (rear - core_front) >= MIN_BOH_M2:
        boh = _rect(bx0, core_front, bx1, rear)
        boh["area_m2"] = round(boh["w"] * boh["d"], 1)

    walls = [(shop_x0 - PARTITION / 2, front, shop_x0 - PARTITION / 2, core_front),   # lobby | shop
             (inner_x0, core_front, inner_x1, core_front)]                            # the line at the core
    doors = [{"wall": 0, "x": shop_x0 - PARTITION / 2, "y": (front + core_front) / 2, "unit": 0},
             {"wall": 1, "x": stair["cx"], "y": core_front, "unit": 0}]
    return {"ground_use": use, "use_name": USES[use], "f2f": GROUND_F2F, "corridor_w": corridor_w,
            "units": [], "walls": walls, "doors": doors, "core": core, "stair2": stair,
            "shop": shop, "lobby": lobby, "boh": boh,
            "commercial_m2": round(shop["area_m2"] + (boh["area_m2"] if boh else 0.0), 1)}


def taller(plans: list | None, f2f: float) -> float:
    """How much higher the ground storey is than the ones above, in metres: 0 without a use at street level. Everything
    over the ground floor sits this much higher than a whole number of `f2f`, and every layout that has heights adds it."""
    return plans[0]["f2f"] - f2f if plans and plans[0] and plans[0].get("ground_use") else 0.0


def outline(fw: float, fd: float, plan: dict[str, Any]) -> dict[str, Any]:
    """The ground floor in the same shape as `floor_layout.outline` gives the floors above, which every drawing reads:
    the lobby takes the corridor's place, and `rooms` and `storefront` (the glass, as a line) are its own."""
    def rect(r: dict) -> list[float]:
        return [round(v, 3) for v in (r["cx"] - r["w"] / 2, r["cy"] - r["d"] / 2, r["cx"] + r["w"] / 2, r["cy"] + r["d"] / 2)]
    rooms = [{"name": plan["use_name"], "rect": rect(plan["shop"]), "area_m2": plan["shop"]["area_m2"]},
             {"name": "Residential lobby", "rect": rect(plan["lobby"]), "area_m2": plan["lobby"]["net_m2"]}]
    if plan["boh"]:
        rooms.append({"name": "Stockroom", "rect": rect(plan["boh"]), "area_m2": plan["boh"]["area_m2"]})
    core, parts, walls = core_outline(plan["core"])
    front, shop = round(-(fd / 2 - EXT_WALL / 2), 3), rooms[0]["rect"]
    return {"units": [], "rooms": rooms, "entry": None, "service": None, "corridor": rooms[1]["rect"],
            "core": core, "lift": rect(parts["lift"]), "stairs": [rect(parts["stair1"]), rect(plan["stair2"])],
            "walls": [*wall_lines(plan), *walls], "storefront": [[shop[0], front], [shop[2], front]]}

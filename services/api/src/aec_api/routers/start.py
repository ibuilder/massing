"""The public start page's endpoints: read a brief, offer buildings, hand over a package.

Open to anyone, like the other stateless calculators, and nothing is stored. What protects the server is
bounds on the lot, a per-caller rate limit on each route, and a cap on how many buildings and packages are worked out at
once, because each is seconds of CPU and an anonymous caller can ask for one."""
from __future__ import annotations

import collections
import datetime
import json
import re
import threading
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

from .. import quickstart
from ..throttle import rate_limited
from .generate import MassingIn

router = APIRouter()
_BUILDING = threading.BoundedSemaphore(2)
_PLANNING = threading.BoundedSemaphore(2)
#: the last answers, by question: the same lot asked for again, or a page reloaded, costs nothing. Under 1 MB each.
_ANSWERS: collections.OrderedDict[str, bytes] = collections.OrderedDict()
_KEEP = 24
_LOCK = threading.Lock()
MAX_FLOORS = 25


class BriefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=600)


class StartIn(BaseModel):
    """A lot and its limits in metres, what was asked for, and the money assumptions."""
    model_config = ConfigDict(extra="forbid")
    lot_width: float = Field(gt=3, le=150)
    lot_depth: float = Field(gt=3, le=150)
    lot_area: float | None = Field(default=None, gt=9, le=22_500)
    far: float = Field(gt=0, le=15)
    coverage_max: float = Field(gt=0.05, le=1)
    front_setback: float = Field(ge=0, le=50)
    rear_setback: float = Field(ge=0, le=50)
    side_setback: float = Field(ge=0, le=50)
    height_limit: float | None = Field(default=None, gt=2.5, le=80)
    units: int | None = Field(default=None, ge=1, le=1000)
    floors: int | None = Field(default=None, ge=1, le=MAX_FLOORS)
    avg_unit_m2: float | None = Field(default=None, ge=25, le=200)
    jurisdiction: Literal["", "nyc"] = ""      # a New York City lot is also screened against its code
    ground_use: Literal["", "retail", "cafe", "office"] = ""   # a shop, cafe or offices at street level
    land_cost: float = Field(ge=0, le=1e9)
    hard_cost_psf: float = Field(gt=0, le=5000)
    rent_psf_month: float = Field(gt=0, le=100)
    #: monthly rent for each size somebody has a figure for; the other sizes earn `rent_psf_month` on their area
    rent_by_beds: dict[Literal["Studio", "1BR", "2BR", "3BR"], Annotated[float, Field(gt=0, le=100_000)]] = Field(default_factory=dict)
    exit_cap: float = Field(gt=0.005, le=0.25)
    steel: bool = False                        # a steel frame where the layout has one, instead of concrete


class PackageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="First study", max_length=80)
    request: MassingIn


@router.post("/start/brief", dependencies=[Depends(rate_limited("start", 60))])
def start_brief(body: BriefIn):
    """What a plain sentence asks for, what was used, and what will not be drawn."""
    return quickstart.read_brief(body.text)


@router.post("/start/options", dependencies=[Depends(rate_limited("start_options", 20))])
def start_options(body: StartIn):
    """Up to three buildings for the lot, each with its floor plan, cost and return. An empty list with a
    `reason` when none fits. A narrow lot is offered a one-stair walk-up and, in New York, a compact elevator building."""
    found = _worked_out(body)
    return {"options": found, "reason": None if found else
            "No apartment building fits inside these limits, not even a walk-up with one stair, which needs about 18 ft "
            "of width and 40 ft of depth after setbacks. Check the lot size and setbacks. Houses are not covered yet."}


def _worked_out(body: StartIn) -> list:
    """The options for this lot, from memory when the same thing was asked a moment ago. Kept as text, which is a tenth the size."""
    key = f"{datetime.date.today()} {body.model_dump_json()}"      # the returns are dated from today
    with _LOCK:
        if key in _ANSWERS:
            _ANSWERS.move_to_end(key)
            return json.loads(_ANSWERS[key])
    lot = body.model_dump(include={"lot_width", "lot_depth", "lot_area", "far", "coverage_max", "front_setback",
                                   "rear_setback", "side_setback", "jurisdiction", "land_cost", "hard_cost_psf", "exit_cap", "steel"},
                          exclude_none=True)
    # without a limit the floor count follows the floor-area ratio, which on a sliver lot runs away
    lot.update(floor_to_floor=3.1, height_limit=min(body.height_limit or 1e9, MAX_FLOORS * 3.1 + 0.01))
    if not _PLANNING.acquire(timeout=20):
        raise HTTPException(503, "Many people are asking for buildings right now. Try again in a minute.", headers={"Retry-After": "30"})
    try:
        found = quickstart.options(lot, {"units": body.units, "floors": body.floors, "avg_unit_m2": body.avg_unit_m2,
                                         "ground_use": body.ground_use}, body.rent_psf_month, body.rent_by_beds)
    finally:
        _PLANNING.release()
    with _LOCK:
        _ANSWERS[key] = json.dumps(jsonable_encoder(found), separators=(",", ":")).encode()
        while len(_ANSWERS) > _KEEP:
            _ANSWERS.popitem(last=False)
    return found


@router.post("/start/package", dependencies=[Depends(rate_limited("start_package", 6))])
def start_package(body: PackageIn):
    """One option as a zip: IFC model, drawings, pro forma workbook, trade scopes and open decisions."""
    r = body.request
    span = max(r.lot_width or 0, r.lot_depth or 0)
    if r.shape != "box" or r.use_type != "residential" or r.lot_polygon or not r.lot_width or not r.lot_depth or span > 150 \
            or (r.lot_area or 0) > 22_500 or r.far > 15 or not 0 < (r.height_limit or 1e9) <= 80 \
            or r.floor_to_floor < 2.5 or r.bay_m < 5 or not 25 <= r.avg_unit_m2 <= 200:
        raise HTTPException(422, "Ask for a package with one of the options this page offered.")
    r = r.model_copy(update={"units": True, "core": True, "envelope": True, "rooms": True, "foundation": True, "frame": r.unit_layout not in ("walkup", "compact"),
                             "steel": r.steel and r.unit_layout not in ("walkup", "compact"),
                             "unit_layout": r.unit_layout if r.unit_layout in ("walkup", "compact") else "corridor", "parking": 0})
    if r.unit_layout == "compact" and r.jurisdiction != "nyc":
        raise HTTPException(422, "Ask for a package with one of the options this page offered.")
    name = " ".join(re.sub(r"[^\w .,&'-]", " ", body.name).split()).strip("-' ") or "First study"
    if not _BUILDING.acquire(timeout=20):
        raise HTTPException(503, "Several packages are being made right now. Try again in a minute.",
                            headers={"Retry-After": "30"})
    try:
        blob = quickstart.package(r, name)
    except ValueError:
        raise HTTPException(422, "That lot and those limits leave no room for a building.") from None
    finally:
        _BUILDING.release()
    return Response(blob, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="massing-first-study.zip"'})

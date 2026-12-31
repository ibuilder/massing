"""NYC early-design screen: each rule can pass AND fail, cites its section, and never claims coverage it lacks.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_nyc_code_screen.py"""
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_nyc_code_screen.db"
os.environ["STORAGE_DIR"] = "./test_storage_nyc_code_screen"
os.environ.pop("AEC_RBAC", None)
if os.path.exists("./test_nyc_code_screen.db"):
    os.remove("./test_nyc_code_screen.db")

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import nyc_code_screen as ny  # noqa: E402
from aec_api.main import app  # noqa: E402

GOOD = {"lot_width": 46, "lot_depth": 20, "far": 4.0, "coverage_max": 1.0, "front_setback": 0, "rear_setback": 0,
        "side_setback": 0, "height_limit": 22, "avg_unit_m2": 65, "units": True, "core": True, "envelope": True,
        "wwr": 0.33, "unit_layout": "corridor", "jurisdiction": "nyc"}

with TestClient(app) as c:
    def run(**over):
        r = c.post("/generate/massing/preview", json={**GOOD, **over})
        assert r.status_code == 200, r.text
        s = r.json()["metrics"]["code_screen"]
        return s, {k["id"]: k for k in s["checks"]}

    s, ok = run()
    assert s["counts"]["fail"] == 0, [k for k in s["checks"] if k["status"] == "fail"]
    assert all(k["section"] and k["source"].startswith("https://") for k in s["checks"]), s["checks"]
    assert any("Multiple Dwelling Law" in n for n in s["not_covered"]) and "not a code review" in s["note"]
    for need in ("dead_end", "exit_separation", "travel", "corridor_width", "daylight", "window_head", "ceiling"):
        assert ok[need]["status"] == "ok", ok.get(need)
    # things the model cannot know are never reported as passes
    assert ok["street_width"]["status"] == ok["stair_width"]["status"] == ok["roof_access"]["status"] == "verify"

    # --- every rule must be able to fail; a check that only ever passes is decoration ---------------
    fails = {
        "exits": run(core=False),
        "ceiling": run(floor_to_floor=2.6),
        "daylight": run(wwr=0.1),
        "window_share": run(wwr=0.6),
    }
    for cid, (_, checks) in fails.items():
        assert checks[cid]["status"] == "fail", (cid, checks[cid])
    assert run(wwr=0.6, height_limit=8)[1]["window_share"]["status"] == "verify", "low-rise is not under C402"
    assert run(wwr=0.4)[1]["window_share"]["status"] == "verify"
    assert run(lot_depth=40, coverage_max=1.0)[1]["room_depth"]["status"] == "verify"
    assert run(front_setback=15, lot_depth=35)[1]["fire_access"]["status"] == "verify"
    # 27.1 ft to the wall's centre line is 39.8 ft from the curb to its face, and 40.1 ft when the setback runs to the face
    curb = [run(front_setback=27.1 * 0.3048, lot_depth=35, walls_inside_lot=inside)[1]["fire_access"] for inside in (False, True)]
    assert [round(x["value"], 1) for x in curb] == [39.8, 40.1] and [x["status"] for x in curb] == ["ok", "verify"], curb
    assert "single_stair" in run(lot_width=15, lot_depth=12, height_limit=18)[1] and "single_stair" not in ok

    # geometry rules, driven with plans that break them
    base = {"plate_w": 60.0, "plate_d": 20.0, "floors": 5, "floor_to_floor": 3.5, "building_height_m": 17.5}
    unit = {"cx": 25.0, "cy": 5.0, "w": 8.0, "d": 8.7}
    bad = {"corridor_w": 1.0, "units": [unit], "doors": [{"unit": 1, "x": 25.0, "y": 1.0, "wall": 0}], "walls": [],
           "core": {"cx": -20.0, "stair_dx": 1.6}, "stair2": {"cx": -28.6}}
    got = {k["id"]: k["status"] for k in ny.screen(base, [bad], wwr=0.3)["checks"]}
    assert got["dead_end"] == got["exit_separation"] == got["corridor_width"] == "fail", got
    # the worst floor decides, wherever it sits in the list
    near = {**bad, "corridor_w": 2.0, "units": [{**unit, "cx": -20.0}], "doors": [{"unit": 1, "x": -20.0, "y": 1.0, "wall": 0}]}
    for order in ([near, bad], [bad, near]):
        got = {k["id"]: k["status"] for k in ny.screen(base, order, wwr=0.3)["checks"]}
        assert got["dead_end"] == got["corridor_width"] == "fail", (order, got)
    # glazing is measured against the ribbons as drawn: 54 m of a 60 m facade, 18 m of a 20 m one
    assert ny._window_run({"cx": 0.0, "cy": 5.4, "w": 8.0, "d": 8.7}, 60, 20) == 8.0
    near_end = ny._window_run({"cx": 25.0, "cy": 5.4, "w": 6.0, "d": 8.7}, 60, 20)     # reaches x = 28, not the end
    assert abs(near_end - 5.0) < 1e-9, near_end
    corner = ny._window_run({"cx": 26.95, "cy": 5.4, "w": 5.9, "d": 8.7}, 60, 20)      # front x 24-27, side y 1.05-9
    assert abs(corner - (3.0 + 7.95)) < 1e-9, corner
    # what could not run is named
    assert any("no corridor floor plan" in n for n in ny.screen(base, None, wwr=0.3)["not_covered"])
    tiny = {**bad, "units": [{**unit, "w": 2.0, "d": 5.0}]}
    got = {k["id"]: k["status"] for k in ny.screen(base, [tiny], wwr=0.3)["checks"]}
    assert got["unit_area"] == got["unit_width"] == "fail", got

    # with rooms laid out, the per-room rules are measured on the rooms, and one bad room is enough to fail
    bright, dim = run(rooms=True, wwr=0.4), run(rooms=True)
    named = {k["id"]: k["name"] for k in bright[0]["checks"]}
    assert "room" in named["unit_area"] and "room" in named["unit_width"] and "darkest room" in named["daylight"], named
    assert bright[0]["counts"]["fail"] == 0 and "mix" not in c.post("/generate/massing/preview", json=GOOD).json()["metrics"]
    assert dim[1]["daylight"]["status"] == "fail" and ok["daylight"]["status"] == "ok", "a dark room was hidden by its apartment"
    # y runs 0.85 to 9.9 on a floor 20 m deep, whose ribbon covers x -27 to 27
    lounge = {"name": "Living and kitchen", "rect": [20.0, 0.85, 24.0, 9.9], "parts": [[20.0, 0.85, 24.0, 9.9]], "area": 36.2}
    for room, broken in (([24.1, 5.0, 26.3, 9.9], "unit_width"), ([24.1, 1.0, 27.9, 8.0], "daylight")):
        flat = {**unit, "rooms": {"rooms": [lounge, {"name": "Bedroom", "rect": room, "parts": [room], "area": 11.0}]}}
        got = {k["id"]: k["status"] for k in ny.screen(base, [{**bad, "units": [flat]}], wwr=0.4, envelope=True)["checks"]}
        assert [k for k in ("unit_area", "unit_width", "daylight") if got[k] == "fail"] == [broken], (room, got)
    # an L-shaped living room counts the end-wall windows beside its smaller part, 0.85 to 4 m
    ell = {**lounge, "parts": [lounge["rect"], [24.0, 0.85, 29.9, 4.0]]}
    glass = [ny._habitable(bad, {**unit, "rooms": {"rooms": [r]}}, 60, 20)[0]["glass"] for r in (lounge, ell)]
    assert abs(glass[0] - 4.0) < 1e-9 and abs(glass[1] - 7.15) < 1e-9, glass
    # an apartment left open is measured whole, and does not hide a narrow room next door
    slim = {"name": "Bedroom", "rect": [24.1, 5.0, 26.3, 9.9], "parts": [[24.1, 5.0, 26.3, 9.9]], "area": 11.0}
    mixed = [{**unit, "rooms": {"rooms": [lounge, slim]}}, {**unit, "rooms": None}]
    got = {k["id"]: k for k in ny.screen(base, [{**bad, "units": mixed}], wwr=0.4, envelope=True)["checks"]}
    assert got["unit_width"]["status"] == "fail" and "measured whole" in got["unit_width"]["note"], got["unit_width"]
    huge = {**bad, "units": [{**unit, "w": 48.0, "d": 9.0}]}
    got = {k["id"]: k["status"] for k in ny.screen(base, [huge], wwr=0.3)["checks"]}
    assert got["unit_occupants"] == got["unit_travel"] == got["travel"] == "fail", got

    # a walk-up is measured on its one stair, and each limit can be broken
    row = {"lot_width": 6.1, "lot_depth": 16, "far": 9, "height_limit": 12.5, "floor_to_floor": 3.1, "unit_layout": "walkup", "avg_unit_m2": 40}
    s1, w = run(**row)
    assert s1["counts"]["fail"] == 0 and w["single_stair"]["status"] == "verify" and w["elevator"]["status"] == "ok", s1["checks"]
    assert "exit_separation" not in w and "exits" not in w
    assert run(**row, wwr=0.1)[1]["daylight"]["status"] == "fail"
    from aec_data import walkup_layout as wl  # noqa: E402
    plans = [wl.plan_floor(6.1, 16, 2, ground=True), wl.plan_floor(6.1, 16, 2)]
    tall = {**base, "plate_w": 6.1, "plate_d": 16.0, "floors": 5}
    got = {k["id"]: k["status"] for k in ny.screen(tall, plans, wwr=0.4, envelope=True)["checks"]}
    assert got["single_stair"] == got["elevator"] == "fail", got
    assert ny.screen({**tall, "floors": 3, "plate_w": 16.0}, plans, wwr=0.4)["checks"][1]["status"] == "fail"      # over 2,500 sq ft
    assert c.post("/generate/massing/preview", json={**GOOD, **row, "height_limit": 16}).status_code == 422

    # a compact elevator building is measured on its one stair, or on its interlocking pair
    slim = {"lot_width": 7.6, "lot_depth": 19.8, "far": 9, "coverage_max": 1, "floor_to_floor": 3.1, "unit_layout": "compact", "avg_unit_m2": 55, "wwr": 0.5}
    s1, w = run(**slim, height_limit=18.7)
    assert s1["counts"]["fail"] == 0 and w["single_stair"]["status"] == "verify" and "exit_separation" not in w, s1["checks"]
    s2, w = run(**slim, height_limit=27.95)
    assert s2["counts"]["fail"] == 0 and w["exit_separation"]["status"] == "ok" and w["exit_separation"]["limit"] == 15
    assert w["stair_shaft"]["status"] == "verify" and "single_stair" not in w
    from aec_data import compact_layout as cl  # noqa: E402
    one, pair = [cl._strip(7.6, 19.8, 2, False, k, 3.1) for k in (1, 2)]
    lot = {**base, "plate_w": 7.6, "plate_d": 19.8, "lot_area_m2": 232.3, "far": 2.0}
    for floors, wide in ((7, 7.6), (5, 12.0)):             # a seventh floor, or more than 2,000 sq ft, needs the second stair
        got = {k["id"]: k["status"] for k in ny.screen({**lot, "floors": floors, "plate_w": wide}, [one] * floors, wwr=0.4)["checks"]}
        assert got["single_stair"] == "fail", (floors, wide, got)
    near = {**pair, "doors": [{**d, "y": d["y"] * 0.5} if d.get("name", "").startswith("Stair") else d for d in pair["doors"]]}
    got = {k["id"]: k["status"] for k in ny.screen({**lot, "floors": 9}, [near] * 9, wwr=0.4)["checks"]}
    assert got["exit_separation"] == "fail", got
    # ZR 23-52: 2,500 sq ft at 2.0 is 7.35 homes, so seven; three-quarters of one more counts
    assert ny.most_homes(2500 * ny.SF, 2.0) == 7 and ny.most_homes(2635 * ny.SF, 2.0) == 8 and ny.most_homes(7500 * ny.SF, 2.4) == 26
    got = {k["id"]: k for k in ny.screen({**lot, "floors": 6}, [one] * 6, wwr=0.4)["checks"]}
    assert (got["homes"]["value"], got["homes"]["limit"], got["homes"]["status"]) == (12, 7, "verify"), got["homes"]
    assert c.post("/generate/massing/preview", json={**GOOD, **slim, "height_limit": 18.7, "jurisdiction": ""}).status_code == 422

    # opt-in: nobody outside NYC is measured against NYC's rules
    plain = c.post("/generate/massing/preview", json={**GOOD, "jurisdiction": ""}).json()["metrics"]
    assert "code_screen" not in plain
    assert c.post("/generate/massing/preview", json={**GOOD, "jurisdiction": "boston"}).status_code == 422

assert ny.district_of(["C5-5"]) is None and ny.district_of(["M1-2/R6A"]) is None and ny.district_of(["R7A"]) == "R7A"
assert ny.zoning_envelope("R6A", 50)["inputs"] == {"height_limit": 22.86, "coverage_max": 0.8, "rear_setback": 6.1}
print(f"NYC CODE SCREEN OK - {len(s['checks'])} cited checks; each failing case fails; unknowns say verify")

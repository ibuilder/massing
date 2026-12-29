"""TRADE-SCOPES: a generated building gets a scope per trade, and the check finds what is then broken.
Every finding is proved by breaking a clean set one way at a time; a check that only ever sees a clean
register would pass with its rules deleted.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_trade_scopes.py"""
import io
import os

os.environ["DATABASE_URL"] = "sqlite:///./test_trade_scopes.db"
os.environ["STORAGE_DIR"] = "./test_storage_trade_scopes"
os.environ["IFC_DIR"] = "./test_ifc_trade_scopes"
os.environ.pop("AEC_RBAC", None)
if os.path.exists("./test_trade_scopes.db"):
    os.remove("./test_trade_scopes.db")

from fastapi.testclient import TestClient  # noqa: E402

from aec_api import scope_library as sl  # noqa: E402
from aec_api import trade_scopes as ts  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.scope_sections import SECTIONS  # noqa: E402

# --- the catalogs agree with each other
assert len({s["code"] for s in SECTIONS}) == len(SECTIONS) > 100
for div, name, trade, _disc, _cc in ts.TRADES:
    assert sl.division_for_trade(trade) == div, (name, trade)     # or its exhibit falls back to everything
flat = {"counts": {"IfcSlab": 5}, "units": 20, "parking": 0, "steel_frame": False, "steel_stairs": False,
        "stairs": 4, "elevators": 1, "top_floor_m": 12.0, "high_rise": False}
ids = {c["id"] for c in sl.CLAUSES}
for f in (flat, {**flat, "steel_frame": True, "high_rise": True, "parking": 9, "units": 0}):
    assert all(c in ids for d, *_ in ts.TRADES for c in ts.clauses_for(d, f))
    assert set(ts._rules(f)) <= {s["code"] for s in SECTIONS}, "a rule names a section the catalog lacks"
# the building changes the scope: no structural steel on a concrete frame, no garage paving without parking
assert "d05.incl.structural_steel" not in ts.clauses_for("05", flat) and "051200" not in ts.sections_for("05", flat)
steel = {**flat, "steel_frame": True}
assert "d05.incl.structural_steel" in ts.clauses_for("05", steel) and "051200" in ts.sections_for("05", steel)
assert "321216" not in ts.sections_for("32", flat) and "321216" in ts.sections_for("32", {**flat, "parking": 9})
assert "263213" in ts.sections_for("26", {**flat, "high_rise": True}) and "263213" not in ts.sections_for("26", flat)
assert "14" not in {t["division"] for t in ts.needed({**flat, "elevators": 0})}
# hand-offs by number, by several numbers, and by name
assert ts.handed_to("which are by the Division 27 and 28 Subcontractors.") == {"27", "28"}
assert ts.handed_to("which are by the Plumbing and Electrical Subcontractors.") == {"22", "26"}
assert ts.handed_to("Existing electrical service.") == set()
assert ts._codes("07 84 13, 220500 and phone 5551234567") == ["078413", "220500"]

BODY = {"lot_width": 30.48, "lot_depth": 30.48, "far": 3.0, "coverage_max": .65, "front_setback": 3,
        "rear_setback": 9.1, "side_setback": 0, "avg_unit_m2": 70, "units": True, "core": True, "envelope": True,
        "frame": True, "unit_layout": "corridor"}

with TestClient(app) as c:
    pid = c.post("/projects", json={"name": "Trades & Co"}).json()["id"]
    B = f"/projects/{pid}/bidding"
    M = f"/projects/{pid}/modules"
    assert c.post(f"{B}/trade-scopes").status_code == 409                    # nothing to write scopes for
    bare = c.get(f"{B}/scope-coverage").json()
    assert bare["model_checked"] is False and bare["missing_trades"] == [], bare

    g = c.post(f"/projects/{pid}/generate/massing", json=BODY)
    assert g.status_code == 200 and g.json()["gc_seed"]["trade_scopes"] == len(ts.TRADES), g.json()["gc_seed"]

    def cover():
        r = c.get(f"{B}/scope-coverage")
        assert r.status_code == 200, r.text
        return r.json()

    def said(rep):
        return {k: rep[k] for k in ("missing_trades", "gaps", "dropped_shared", "overlaps", "handoffs")}

    clean = cover()
    # no exhibit may list a section it hands to somebody else (sprinklers once carried the fire alarm)
    for d, name, *_ in ts.TRADES:
        away = {x for i in ts.clauses_for(d, flat) for x in ts.handed_to(sl._BY_ID[i]["body"])
                if sl._BY_ID[i]["category"] == "Exclusions"}
        both = [s for s in ts.sections_for(d, flat) if s[:2] in away - {d} and s not in ts.OWN_WORK]
        assert not both, (name, both)
    assert clean["finding_count"] == 0 and clean["model_checked"], said(clean)
    assert any(s["section"] == "07 84 13" and len(s["packages"]) > 5 for s in clean["shared"])
    assert clean["decisions"] and clean["by_others"] and clean["unbudgeted"]
    assert {p["basis"] for p in clean["packages"]} == {"model", "building type"}
    # the older model-to-package check reads the same register (it used to crash on table rows)
    gap = c.get(f"{B}/scope-gap")
    assert gap.status_code == 200 and gap.json()["gaps"] == [] and gap.json()["spec_section_count"] > 50, gap.text[:400]

    # spec -> package -> cost code stays connected for every trade, and no budget is made up to do it
    spine = c.get(f"/projects/{pid}/spine/traceability").json()["coverage"]
    assert spine["specs_packaged_pct"] == spine["packages_costed_pct"] == 100.0, spine
    assert {"Metals", "Plumbing"} <= set(clean["unbudgeted"]), clean["unbudgeted"]

    again = c.post(f"{B}/trade-scopes").json()
    assert again["created"] == [] and len(again["already_present"]) == len(ts.TRADES), again
    assert len(c.get(f"{M}/bid_package?limit=500").json()) == len(ts.TRADES)

    pk = {p["name"]: p for p in clean["packages"]}

    # 1. drop the electrician: a missing trade, and every "by the Electrical Subcontractor" now points at nobody
    assert c.delete(f"{M}/bid_package/{pk['Electrical']['id']}").status_code < 300
    r = cover()
    assert [t["name"] for t in r["missing_trades"]] == ["Electrical"] and r["missing_trades"][0]["sections"] > 8, said(r)
    assert {h["division"] for h in r["handoffs"]} == {"26"} and len(r["handoffs"]) >= 4, r["handoffs"]
    # 2. and writing the scopes again restores only that one
    back = c.post(f"{B}/trade-scopes").json()
    assert back["created"] == ["Electrical"] and back["coverage"]["finding_count"] == 0, back

    # 3. the sprinkler package loses its own firestopping
    fp = c.get(f"{M}/bid_package/{pk['Fire Protection']['id']}").json()["data"]
    secs = {s["id"]: s["data"]["section_number"] for s in c.get(f"{M}/spec_section?limit=500").json()}
    keep = [x for x in fp["spec_sections"] if secs[x["spec_section"]] != "07 84 13"]
    assert len(keep) == len(fp["spec_sections"]) - 1
    put = c.patch(f"{M}/bid_package/{pk['Fire Protection']['id']}", json={"spec_sections": keep})
    assert put.status_code == 200, put.text
    r = cover()
    assert [(d["section"], d["packages"]) for d in r["dropped_shared"]] == [("07 84 13", ["Fire Protection"])], said(r)
    # 4. a section its own trade dropped is a gap
    plain = [x for x in keep if secs[x["spec_section"]] != "21 13 13"]
    c.patch(f"{M}/bid_package/{pk['Fire Protection']['id']}", json={"spec_sections": plain})
    assert [x["section"] for x in cover()["gaps"]] == ["21 13 13"]
    # 5. somebody else buys it too, typed by hand
    c.patch(f"{M}/bid_package/{pk['Fire Protection']['id']}", json={"spec_sections": fp["spec_sections"]})
    c.post(f"{M}/bid_package", json={"data": {"name": "Sprinklers alt", "trade": "Fire Protection",
                                              "spec_sections": "21 13 13"}})
    r = cover()
    assert [(o["section"], sorted(o["packages"])) for o in r["overlaps"]] == [
        ("21 13 13", ["Fire Protection", "Sprinklers alt"])], r["overlaps"]
    assert r["same_division"] == [{"division": "21", "packages": ["Fire Protection", "Sprinklers alt"]}]

    # --- contracts say what was scoped
    from docx import Document

    def words(key, rid):
        d = c.get(f"/projects/{pid}/contracts/{key}/{rid}/exhibit.docx")
        assert d.status_code == 200, d.text
        return "\n".join(p.text for p in Document(io.BytesIO(d.content)).paragraphs)

    body = {x["id"]: x["body"] for x in sl.CLAUSES}
    metals = words("bid_package", pk["Metals"]["id"])
    assert body["d05.incl.misc_metals"] in metals and body["d05.incl.structural_steel"] not in metals
    assert "05 52 13 Pipe and Tube Railings" in metals, metals[-600:]
    bid = c.post(f"{M}/bid_submission", json={"data": {"bidder": "Iron Co", "package": pk["Metals"]["id"]}}).json()
    won = c.post(f"{M}/subcontract", json={"data": {"vendor": "Iron Co", "trade": "Metals", "awarded_from": bid["id"]}})
    sub = words("subcontract", won.json()["id"])
    assert body["d05.incl.structural_steel"] not in sub and "05 52 13" in sub, "the contract must match the bid"
    picked = c.get(f"/projects/{pid}/contracts/subcontract/{won.json()['id']}/exhibit").json()["clauses"]
    assert picked == ts.clauses_for("05", flat), picked                      # what the composer opens on
    loose = c.post(f"{M}/subcontract", json={"data": {"vendor": "Other", "trade": "Metals"}}).json()
    assert body["d05.incl.structural_steel"] in words("subcontract", loose["id"])    # the trade default still works
    for doc in ("agreement", "exhibit"):
        pdf = c.get(f"/projects/{pid}/contracts/subcontract/{won.json()['id']}/document.pdf?doc={doc}")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF", pdf.text[:200]
    print(f"TRADE-SCOPES OK - {len(ts.TRADES)} trades written from the model; missing trade, hand-off, gap, "
          "dropped firestopping and double-buy each found; contract matches the bid package")

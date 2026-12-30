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
# FACADE-SCOPE: `stair_material` matches what the generator actually writes — `Concrete`, explicitly,
# on every `IfcStair` it draws. The roadmap entry read the old `steel_stairs: False` as "no stair
# section", and the model had been recording the answer the whole time: a two-valued field over a
# three-valued reality did not just lose the third state, it threw away one the model already held.
flat = {"counts": {"IfcSlab": 5}, "units": 20, "parking": 0, "steel_frame": False, "steel_stairs": False,
        "stair_material": "concrete",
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
    # FACADE-SCOPE: this read `len(ts.TRADES)` and matched only by accident of this fixture. Three of
    # the nineteen trades are conditional — 11 on apartments, 14 on a lift, 04 on the facade being
    # masonry — and this seed has apartments and a lift, so the constant happened to equal the count.
    # It was never the number of trades a BUILDING needs. A fresh project has no approved facade
    # standard, so Division 04 is not written: derive the expectation from that instead.
    NO_FACADE = [d for d, *_ in ts.TRADES if d != "04"]
    assert len(NO_FACADE) == len(ts.TRADES) - 1
    assert g.status_code == 200 and g.json()["gc_seed"]["trade_scopes"] == len(NO_FACADE), g.json()["gc_seed"]

    def cover():
        r = c.get(f"{B}/scope-coverage")
        assert r.status_code == 200, r.text
        return r.json()

    def said(rep):
        return {k: rep[k] for k in ("missing_trades", "gaps", "dropped_shared", "overlaps", "handoffs",
                                    "unassigned")}

    clean = cover()
    # no exhibit may list a section it hands to somebody else (sprinklers once carried the fire alarm)
    for d, name, *_ in ts.TRADES:
        away = {x for i in ts.clauses_for(d, flat) for x in ts.handed_to(sl._BY_ID[i]["body"])
                if sl._BY_ID[i]["category"] == "Exclusions"}
        both = [s for s in ts.sections_for(d, flat) if s[:2] in away - {d} and s not in ts.OWN_WORK]
        assert not both, (name, both)
    # FACADE-SCOPE: this asserted `finding_count == 0`, and it was 0 because three whole divisions were
    # outside every arm of the check. `gaps` asks `div in present`, so it can only report a section in a
    # division that already HAS a package; `missing_trades` walks `TRADES`, which held no 02, 04 or 25.
    # Measured on this very set before the fix: FIVE applying sections in nobody's contract, reported as
    # nothing. Two were named in `decisions` as prose — a check that can only report good news — and the
    # integrated-automation pair was named nowhere at all.
    unass = [(u["section"], u["division"]) for u in clean["unassigned"]]
    assert unass == [("02 41 19", "02"), ("25 05 00", "25"), ("25 50 00", "25")], unass
    assert all(u["division_name"] for u in clean["unassigned"]), clean["unassigned"]
    assert clean["finding_count"] == len(unass) and clean["model_checked"], said(clean)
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
    assert again["created"] == [] and len(again["already_present"]) == len(NO_FACADE), again
    assert len(c.get(f"{M}/bid_package?limit=500").json()) == len(NO_FACADE)

    pk = {p["name"]: p for p in clean["packages"]}

    # 1. drop the electrician: a missing trade, and every "by the Electrical Subcontractor" now points at nobody
    assert c.delete(f"{M}/bid_package/{pk['Electrical']['id']}").status_code < 300
    r = cover()
    assert [t["name"] for t in r["missing_trades"]] == ["Electrical"] and r["missing_trades"][0]["sections"] > 8, said(r)
    assert {h["division"] for h in r["handoffs"]} == {"26"} and len(r["handoffs"]) >= 4, r["handoffs"]
    # FACADE-SCOPE: and a trade that is MISSING is still coverable, so it is reported once as a
    # missing trade and not a second time as eleven unassigned sections. `unassigned` is for work no
    # trade rule would ever create — without the `trades` half of `coverable` the two findings
    # overlap and the panel prints a dozen lines for one deleted package. Found by mutating it.
    assert [(u["section"], u["division"]) for u in r["unassigned"]] == unass, r["unassigned"]
    assert not any(u["division"] == "26" for u in r["unassigned"]), r["unassigned"]
    # 2. and writing the scopes again restores only that one
    back = c.post(f"{B}/trade-scopes").json()
    assert back["created"] == ["Electrical"] and back["coverage"]["finding_count"] == len(unass), back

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

    # --- FACADE-SCOPE: the exterior wall is chosen, and the choice is what writes the scope
    D = f"{M}/design_standard"

    def pick(**row):
        """Approve (or prohibit) a facade system as a design standard, and write the scopes again."""
        for r in c.get(f"{D}?limit=500").json():
            c.delete(f"{D}/{r['id']}")
        if row:
            assert c.post(D, json={"data": row}).status_code in (200, 201)
        c.post(f"{B}/trade-scopes")
        return cover()

    # every system is reachable, carries its own cladding and nobody else's, and only one at a time
    for name, v in ts.FACADE_SYSTEMS.items():
        r = pick(name=f"{v['label']} assembly", category="System", status="approved",
                 spec_reference=ts.section_number(v["sections"][0]))
        assert r["facade"] == name and r["facade_basis"] == f"{v['label']} assembly", (name, r["facade"])
        # the POST says so too, not only the coverage read: the client declares it, and a declared
        # field the server never sends is a dead field however correct the engine is.
        assert c.post(f"{B}/trade-scopes").json()["facade"] == name, name
        owner = [p for p in r["packages"] if p["division"] == v["division"]]
        assert owner, (name, "the division that carries this wall has no package")
        got = ts.sections_for(v["division"], flat, name)
        assert all(code in got for code in v["sections"]), (name, v["sections"], got)
        # and no other system's cladding is anywhere in the set
        theirs = {code for other, ov in ts.FACADE_SYSTEMS.items() if other != name for code in ov["sections"]}
        assert not (theirs & set(got)), (name, theirs & set(got))
        assert not r["wrong_facade"] or name != list(ts.FACADE_SYSTEMS)[0], name

    # masonry is a trade ONLY as a facade. On a project that has never chosen it there is no Division
    # 04 package at all; choosing it writes one; and choosing something else afterwards LEAVES it,
    # because `create` never removes a package — so the old wall's cladding is still in a contract.
    for r in c.get(f"{D}?limit=500").json():
        c.delete(f"{D}/{r['id']}")
    for r in c.get(f"{M}/bid_package?limit=500").json():
        if (r.get("data") or {}).get("trade") == "Masonry":
            c.delete(f"{M}/bid_package/{r['id']}")
    assert pick()["packages"] and not [p for p in cover()["packages"] if p["division"] == "04"]
    r = pick(name="brick veneer", category="System", status="approved", spec_reference="04 20 00")
    assert [p["name"] for p in r["packages"] if p["division"] == "04"] == ["Masonry"], r["packages"]
    assert not r["wrong_facade"], r["wrong_facade"]
    r = pick(name="unitized glass", category="System", status="approved", spec_reference="08 44 13")
    assert r["facade"] == "curtain_wall"
    stale = sorted((w["section"], w["packages"], w["chosen"]) for w in r["wrong_facade"])
    assert stale == [("04 05 11", ["Masonry"], "curtain_wall"), ("04 20 00", ["Masonry"], "curtain_wall")], stale
    assert r["finding_count"] >= len(stale), r["finding_count"]
    for q in c.get(f"{M}/bid_package?limit=500").json():                 # put the register back
        if (q.get("data") or {}).get("trade") == "Masonry":
            c.delete(f"{M}/bid_package/{q['id']}")

    # two approved at once is refused rather than guessed: picking "the first" would make the answer
    # depend on insertion order, and a building has one wall.
    for r in c.get(f"{D}?limit=500").json():
        c.delete(f"{D}/{r['id']}")
    for code in ("04 20 00", "08 44 13"):
        c.post(D, json={"data": {"name": f"wall {code}", "status": "approved", "spec_reference": code}})
    r = cover()
    assert r["facade"] is None and any("2 systems are approved at once" in d for d in r["decisions"]), r["decisions"]

    # prohibited rules a system out, and is reported rather than silently dropped
    r = pick(name="no brick here", status="prohibited", spec_reference="04 20 00")
    assert r["facade"] is None and r["facade_ruled_out"] == ["unit masonry"], r["facade_ruled_out"]
    assert any("Ruled out so far: unit masonry" in d for d in r["decisions"]), r["decisions"]
    # ...and prohibited BEATS an approval of the same system. Without this case the subtraction is
    # never exercised: a standard that only prohibits never enters `picked`, so dropping the
    # subtraction altogether leaves every assertion above passing. Found by mutating it.
    for q in c.get(f"{D}?limit=500").json():
        c.delete(f"{D}/{q['id']}")
    c.post(D, json={"data": {"name": "brick is approved", "status": "approved", "spec_reference": "04 20 00"}})
    c.post(D, json={"data": {"name": "brick is out", "status": "prohibited", "spec_reference": "04 20 00"}})
    r = cover()
    assert r["facade"] is None and r["facade_ruled_out"] == ["unit masonry"], (r["facade"], r["facade_ruled_out"])
    # and a prohibition on one system does not block a different one that is approved
    c.post(D, json={"data": {"name": "glass is in", "status": "approved", "spec_reference": "08 44 13"}})
    r = cover()
    assert r["facade"] == "curtain_wall" and r["facade_ruled_out"] == ["unit masonry"], r["facade"]

    # with nothing chosen the cladding is in nobody's contract and the decision says exactly that
    r = pick()
    assert r["facade"] is None and r["facade_ruled_out"] == []
    assert any("No package carries the facade cladding yet" in d and "04 20 00" in d
               for d in r["decisions"]), r["decisions"]
    # ...and no facade section applies to anybody, so none of them is a false `unassigned` either
    assert not (ts.FACADE_SECTIONS & {u["section"].replace(" ", "") for u in r["unassigned"]})

    # --- FACADE-SCOPE: who builds the stairs follows the material, in three states not two
    for mat, wants_05, wants_excl, wants_decision in (
            ("steel", True, False, False), ("concrete", False, True, False), ("", False, False, True)):
        f = {**flat, "stair_material": mat, "steel_stairs": mat == "steel"}
        assert ts.stair_material(f) == mat
        assert ("055100" in ts.sections_for("05", f)) is wants_05, mat
        assert "055213" in ts.sections_for("05", f), (mat, "railings belong to Metals whatever the flight is")
        assert ("d05.excl.concrete_stairs" in ts.clauses_for("05", f)) is wants_excl, mat
        assert bool([d for d in ts.decisions(f) if d.startswith("Stairs")]) is wants_decision, mat
    # no stairs at all is not the unknown case: nothing to decide, and no railings
    none = {**flat, "stairs": 0, "stair_material": "", "steel_stairs": False, "counts": {}}
    assert "055213" not in ts.sections_for("05", none)
    assert not [d for d in ts.decisions(none) if d.startswith("Stairs")]
    # a facts dict written before this change has no `stair_material`: it must read as UNDECIDED, which
    # is what the old `decisions` note already said about it, not as steel and not as concrete.
    older = {k: v for k, v in flat.items() if k != "stair_material"}
    assert ts.stair_material(older) == "" and [d for d in ts.decisions(older) if d.startswith("Stairs")]
    # and the clause the exclusion hands the flight to must be a trade that is ON the job
    assert ts.handed_to(sl._BY_ID["d05.excl.concrete_stairs"]["body"]) == {"03"}

    for r in c.get(f"{D}?limit=500").json():
        c.delete(f"{D}/{r['id']}")
    c.post(f"{B}/trade-scopes")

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
    print(f"TRADE-SCOPES OK - {len(NO_FACADE)} trades written from the model; missing trade, hand-off, gap, "
          "dropped firestopping and double-buy each found; contract matches the bid package")

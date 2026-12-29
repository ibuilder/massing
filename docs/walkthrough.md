# Demo walkthrough — script + written tour

A ~3-minute product demo, scene by scene. Use it as a **video script** (narration + on-screen
actions + timing) or follow it as a **written click-through**. Pairs with the
[Guides](guide.html). Everything shown is real, shipped behavior.

> Setup before recording: run the desktop app (or the live demo for the viewer parts), a clean
> window, and the **All roles** persona so every tool is visible. Skip the welcome with the **?**
> button if it appears.

---

## The 3-minute video

**0:00 — Hook (title card → app)**
> *Narration:* "Building a project usually means a feasibility tool, a BIM tool, a construction
> platform, and a handover tool — none of them talking. This is all of it, on one model."
*On screen:* the landing page hero, then cut into the app on the Model workspace.

**0:15 — One model, seven rooms**
> "Everything keys off the building's IFC model — and you can author it right here in the browser, not
> just view it. Seven rooms — Deal, Design, Planning, Schedule, Cost, Work, Operate — share it, and
> they are in the same place whoever you are."
*On screen:* click along the room tabs; open a sample, orbit once, click an
element to show its docked Properties; flash the authoring rail — **New model**, the **Draft** tools,
**◈ Edit in place** dragging an element, the **model browser** grouping by discipline.

> *Narration, over the room tabs:* "And along the bottom, the same six numbers follow you into every
> room — LOD, area, cost per square foot, float, IRR, health. One model, so they cannot disagree."
*On screen:* the **vitals strip**; move between two rooms and let the strip stay put.
**Point out an em-dash if one is showing** — on the structural sample, Area reads `—` because the
model has no spaces, and the strip says so rather than printing a zero. *"It tells you what it does
not know. A number it cannot compute is a dash, not a nought."*

**0:35 — Generate a building from zoning ⭐**
> "Start from nothing but a lot and its zoning. Enter the lot, FAR, setbacks, a height limit…"
*On screen:* Deal → Proforma → Feasibility → the **Generate from zoning** panel; type the inputs; tick frame + units +
envelope + core.
> "…click Estimate yield for an instant read, then Generate — and it builds a real IFC building."
*On screen:* click **Estimate yield** (numbers appear), then **Generate IFC model + apply**; cut to
the Model workspace showing the generated tower (or play the generate→build GIF).

**1:05 — Test Fit & optimize**
> "Test Fit fits a unit mix to the floor plate and compares schemes — then finds the highest-yield
> layout automatically."
*On screen:* Test Fit panel → **Compare schemes** (table), then **⚡ Optimize**.

**1:25 — Underwrite the deal**
> "Build the cost budget — hard and soft — balance the capital in Sources & Uses, and watch the
> returns update live. Guardrails flag anything that's too good to be true."
*On screen:* cost budget panel → Apply; Sources & Uses; the sticky returns bar (IRR/EM) + a
guardrail badge.

**1:50 — The investor package**
> "One click turns the live numbers into an investment memo and a pitch deck."
*On screen:* click **📄 Investment memo**, flip through the PDF; then **📊 Pitch deck**.

**2:10 — Run the job**
> "When it's time to build, the GC portal runs construction — RFIs, change orders, pay apps — and a
> 4D slider scrubs the build sequence right on the model."
*On screen:* Construction dashboard; open an RFI; the Schedule **⏱ 4D sequence** slider moving (the
building appears floor by floor); the **Ask AI** box answering "what's overdue?".

**2:25 — Money on the model (Budget + 5D)**
> "The GMP budget builds itself from cost codes, buyout and staffing — budget to forecast, with the
> variance — and you can see the cost right on the model."
*On screen:* **Schedule → Budget** (the GMP table + cash-flow S-curve); back in the Model, click an
element for its **5D** cost readout, then the **cost heatmap** coloring the building by spend.

**2:35 — Hand it over**
> "At the finish, punchlist, commissioning, and a COBie turnover package — closing the loop on the
> same model you started with."
*On screen:* punchlist verify (with photo); export COBie / turnover package.

**2:50 — Close**
> "One IFC model, acquisition to turnover. Open, self-hosted, free to run. Try the live demo."
*On screen:* landing page; URL **massing.build**.

---

## Written click-through (no narration)
0. **The vitals strip** runs along the bottom in every room — **LOD · area · $/ft² · float · IRR ·
   health** — computed from the one model, so no two rooms can quote different figures. A value it
   cannot compute renders as **`—` with its reason**, never as `0`.
1. **Design** room → **Open ▾ → Project → Load sample project** (a fresh install offers this on first
   run). A sample is a **`.mass` container** — a portable zip holding the geometry, every project
   table and the blobs — so it opens as a *project*, not a mesh: `riverside_school_structural.mass` is
   a 1551-element structural frame; `maple_grove_house.mass` was authored in the browser by the same
   recipes you are about to use. Then orbit, click an element for its docked **📋 Properties**
   (Type/Instance). Open the **model browser** (Tree): switch **group-by** (level / discipline / IFC
   class / type) and **search** to filter; click a leaf to select. Save a search as a **selection set**
   (Layers panel) and isolate it in one click.
2. **Author a model from scratch:** **New model** (blank or a starter template) → the **Draft** panel
   draws walls / columns / slabs / rooms on the active level (grid-snap). Turn on **◈ Edit in place**,
   select an element, and **drag the gizmo** to move it. **Manage levels** to rename or set elevations.
   Run **💥 Clash** to coordinate. Every edit re-authors the IFC by GUID, so links survive.
3. **Deal → Proforma → Feasibility → Generate from zoning** → enter lot/FAR/setbacks → **Estimate yield** → **Generate IFC model + apply**.
4. **Model** → see the building. **Finance → Test Fit → Compare / ⚡ Optimize**.
5. **Finance** → cost budget → **Apply** → **Sources & Uses** → tune drivers → read the returns bar.
6. **📄 Investment memo** + **📊 Pitch deck** PDFs. Then the capital chain: **sync the GMP** to hard cost, model **construction-loan draws**, export the **lender draw-request** PDF.
7. **Planning** room — *take it off, estimate it, bid it, buy it out, contract it and get it approved.*
   Run a **takeoff** against the model, build the **estimate** from it, read **Trade scopes** for work
   nobody carries or two trades both carry, send a **bid package**, level
   the returns, and buy the scope out into a subcontract. This is the room where a quantity becomes a
   number somebody has agreed to.
8. **＋ New** project → **Schedule** room → create an RFI → **4D sequence** scrub → **Ask AI**.
9. **Schedule → Budget** (GMP table + cash-flow) → back in **Design**, click an element for its **5D**
   cost → open the **cost heatmap**. In the **Cost** room, generate a **pay app (G702/G703)**.
10. **Work** room — *whatever is in your court right now.* Not a subject area but a filter across all
    of them: the ball-in-court queue, every open item assigned to you, actionable inline without
    leaving the page. It is the room to open first on a Monday and the one to check before you log
    off.
11. Invite a teammate (account menu) with a **capability** + **party** role (multi-user).
12. **Operate** room — *hand it over, maintain it, meter it and plan its renewal.* **Punchlist** verify
    → **COBie / turnover package** export → then the asset register, the facility-condition assessment
    (FCI) and the reserve study, which projects replacement year by year and tells you the flat annual
    contribution that keeps the fund solvent. Handover is where most tools stop; here it is where the
    building's own record starts.

## Recording tips
- 1080p, hide the cursor trail, slow the mouse. ~3 min keeps attention; a 60-sec cut (scenes at
  0:35, 1:25, 2:10) works for social.
- The **generate→build GIF** (`docs/img/generate-build.gif`) is a ready-made teaser if you don't
  want to record the generate step live.

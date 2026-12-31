/** The "Generate from zoning" feasibility tab — extracted from the ProformaUI god class along its
 *  LCOM4 seam (Repowise health 1.65). The tab talks back to the coordinator only through
 *  `MassingTabCtx`; behavior is pinned by proforma.render.test.ts, which moved here with it. */
import type { ApiClient, MassingParams, MassingResult } from "../api/client";
import { escapeHtml } from "../ui/feedback";

import { money, pct } from "./format";
import { codeScreenHtml, nycLotControl } from "./nycLot";
import { type LoadedParcel, parcelBoundaryControl } from "./parcelBoundary";

/** SITE-1 — the tail of each project's parcel-boundary save chain; see the write in the tab below.
 *
 *  MODULE scope, not per-render, and the difference is the whole point. `renderMassingTab` runs
 *  again on every `ProformaUI.render()` — including the one `adoptAssumptions` triggers straight
 *  after "Generate IFC model", which is exactly when a save may be in flight. A chain living in the
 *  render closure would be replaced there, so a selection in the new tab would race the one still
 *  settling in the old, and the late write would win. *A queue that is re-created cannot serialise
 *  across the thing that re-created it.* Raised in review. Keyed by project so two projects do not
 *  queue behind each other. */
const saveChains = new Map<string, Promise<void>>();

/** SITE-1 review — the pending parcel-boundary save for a project, for a reader that must not race
 *  it. The viewer's "Add parcel boundary" flow GETs the property; without this it can read the row
 *  as it stood BEFORE a selection that has already succeeded on screen, and then report "No parcel
 *  boundary saved" for a parcel the user is looking at. *A write that is ordered against other
 *  writes is still unordered against reads.* Resolves immediately when nothing is in flight. */
export async function pendingParcelSave(pid: string): Promise<void> {
  // DRAIN, don't snapshot. Awaiting the tail as it stood at entry is only correct if nothing is
  // enqueued during the await — and the whole point of this function is that its caller is about to
  // do something slow. A selection made while we wait appends a NEW tail, so the reader would fetch
  // the parcel before it and show one lot line while the tab shows another. *Waiting for the queue
  // as it was is not waiting for the queue.* Raised in review. Loop until the tail stops moving;
  // each pass awaits a promise that is already settled or in flight, so it cannot spin.
  for (let seen = saveChains.get(pid); seen; ) {
    await seen;
    const now = saveChains.get(pid);
    if (now === seen) return;
    seen = now;
  }
}

export interface MassingTabCtx {
  api: ApiClient;
  projectId: () => string | null;
  setStatus: (m: string) => void;
  /** Adopt the generated acquisition assumptions as the live proforma and re-render/solve. */
  adoptAssumptions: (assumptions: unknown) => void;
}

export function renderMassingTab(root: HTMLElement, ctx: MassingTabCtx): void {
  const host = document.createElement("div"); host.id = "pf-massing";
  host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
  host.innerHTML = `<div class="section-title" style="margin:0 0 6px">🏗️ Generate from zoning</div>` +
    `<div class="meta" style="margin-bottom:6px">Lot + zoning envelope → buildable program, an IFC massing model, and an acquisition proforma.</div>`;
  // [label, key, default, step]
  const fields: [string, keyof MassingParams, number, string][] = [
    ["Lot width (m)", "lot_width", 50, "any"], ["Lot depth (m)", "lot_depth", 40, "any"],
    ["FAR", "far", 3.0, "0.1"], ["Coverage max", "coverage_max", 0.6, "0.05"],
    ["Front setback (m)", "front_setback", 6, "any"], ["Rear setback (m)", "rear_setback", 6, "any"],
    ["Side setback (m)", "side_setback", 3, "any"], ["Height limit (m)", "height_limit", 0, "any"],
    ["Floor-to-floor (m)", "floor_to_floor", 3.5, "0.1"], ["Avg unit (m²)", "avg_unit_m2", 75, "any"],
    ["Land cost $", "land_cost", 2_500_000, "any"], ["Hard $/sf", "hard_cost_psf", 225, "any"],
    ["Rent $/unit·mo", "rent_per_unit_month", 3000, "any"], ["Exit cap", "exit_cap", 0.05, "0.005"],
  ];
  const grid = document.createElement("div"); grid.className = "pf-form";
  // use type selector
  const useWrap = document.createElement("label"); useWrap.className = "pf-field";
  useWrap.innerHTML = `<span>Use type</span>`;
  const useSel = document.createElement("select");
  useSel.innerHTML = `<option value="residential">Residential</option><option value="commercial">Commercial</option>`;
  useWrap.appendChild(useSel); grid.appendChild(useWrap);
  const inputs: Record<string, HTMLInputElement> = {};
  for (const [label, key, def, step] of fields) {
    const wrap = document.createElement("label"); wrap.className = "pf-field";
    wrap.innerHTML = `<span>${escapeHtml(label)}</span>`;
    const inp = document.createElement("input"); inp.type = "number"; inp.step = step; inp.value = String(def);
    if (key === "height_limit") inp.placeholder = "none";
    inputs[key] = inp; wrap.appendChild(inp); grid.appendChild(wrap);
  }
  // A looked-up lot's true area rides along with its frontage × depth, because an irregular lot's
  // rectangle overstates it. Editing either dimension means the user has moved off that lot's figures,
  // so the recorded area is dropped rather than left contradicting what is on screen.
  let nycLotArea: number | null = null;
  let isNyc = false;
  const fromLot = new Set<string>();     // boxes the last looked-up lot filled
  host.appendChild(nycLotControl({ api: ctx.api, useType: () => useSel.value as "residential" | "commercial" }, (l) => {
    const { lot_area, ...shown } = l.massing_inputs;
    for (const [key, v] of Object.entries(shown)) {
      const inp = inputs[key];
      if (inp && !inp.disabled) inp.value = String(v);
    }
    // Blank what this lot does not supply: a previous lot's figure left behind would be sized with this one's.
    for (const key of ["lot_width", "lot_depth", "height_limit", "far"] as const) {
      const inp = inputs[key];
      if (shown[key] === undefined && inp && !inp.disabled) inp.value = "";
    }
    // Coverage and yards have a usable starting value, so those go back to it instead.
    for (const [, key, def] of fields) {
      const inp = inputs[key];
      if (fromLot.has(key) && inp && !inp.disabled && inp.value !== "" && !(key in shown)) inp.value = String(def);
    }
    fromLot.clear();
    for (const key of Object.keys(shown)) fromLot.add(key);
    nycLotArea = lot_area ?? null;
    isNyc = true;
  }));
  for (const key of ["lot_width", "lot_depth"]) inputs[key]?.addEventListener("input", () => { nycLotArea = null; });
  host.appendChild(grid);

  // PARCEL-SHAPE — the lot's real outline, when the user has one. The two numeric inputs above can
  // only describe a rectangle, and `compute_massing` has always been able to offset a true polygon
  // inward; nothing could reach it. While a parcel is loaded, width/depth are shown as the parcel's
  // own bounding box and disabled, so it is clear which figure the building is being sized on.
  let parcel: LoadedParcel | null = null;
  const boundary = parcelBoundaryControl({ api: ctx.api }, (p) => {
    parcel = p;
    nycLotArea = null;                 // the parcel's outline now sets the area, and clearing it does not bring the lot back
    // SITE-1 — **persist the ring, because until now nothing did.** It lived in this local variable
    // and reached `compute_massing` as `lot_polygon`; a tab re-render dropped it and no other screen
    // could ask for it, which is why the 3D viewer had no lot line to draw. `dev_property` is where
    // the parcel/tax keys already live, and its PUT merges onto the stored blob under the project
    // lock, so writing one key here neither clobbers the property form's nor races it.
    //
    // Fire-and-forget with a REPORTED failure: the massing preview must not wait on a save it does
    // not read back, and a silent one would leave the viewer showing a lot line for a parcel the
    // user thinks they replaced.
    //
    // SERIALISED, because a fire-and-forget PUT per selection is a race the project lock cannot
    // settle. Select parcel A then parcel B and both requests are in flight; the lock decides who
    // writes first, not who was chosen first, so A can land last and the viewer then draws a lot
    // line the tab is not showing. *A lock orders the writes; it cannot order the intentions.*
    // Chaining on the previous save makes arrival order equal selection order — including a CLEAR,
    // which is the one that would otherwise resurrect a parcel the user removed. A failed save must
    // not break the chain, so the rejection is absorbed here after being reported.
    const pid = ctx.projectId();
    if (!pid) {
      ctx.setStatus("parcel boundary not saved — open a project first; this selection is used for "
        + "the massing preview only and will be lost on a re-render");
    } else {
      const chain = (saveChains.get(pid) ?? Promise.resolve()).then(() =>
        ctx.api.saveProperty(pid, { parcel_boundary: p && { ring_m: p.ring, area_m2: p.areaM2,
          vertices: p.vertices, saved_at: new Date().toISOString() } })
          .then(() => undefined)
          .catch((e: unknown) => {
            ctx.setStatus(`parcel boundary not saved: ${(e as Error).message}`);
          }));
      saveChains.set(pid, chain);
    }
    for (const key of ["lot_width", "lot_depth"] as const) {
      const inp = inputs[key];
      if (!inp) continue;
      inp.disabled = !!p;
      inp.title = p ? "superseded by the parcel boundary below — the building is sized on the real"
        + " outline, and this is only its bounding box" : "";
    }
    if (p) {
      if (inputs.lot_width) inputs.lot_width.value = String(p.widthM);
      if (inputs.lot_depth) inputs.lot_depth.value = String(p.depthM);
    }
  });
  host.appendChild(boundary.el);

  // shape: box (zoning massing) or a monolithic / earth dome (hemisphere by radius)
  const domeWrap = document.createElement("label");
  domeWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const domeChk = document.createElement("input"); domeChk.type = "checkbox";
  const domeR = document.createElement("input"); domeR.type = "number"; domeR.step = "0.5"; domeR.value = "8";
  domeR.style.cssText = "width:60px"; domeR.title = "Dome radius (m)";
  domeWrap.append(domeChk, document.createTextNode("Earth / monolithic dome (hemisphere, radius m:"), domeR, document.createTextNode(")"));
  host.appendChild(domeWrap);

  // structural frame option — turns the massing into a real concrete frame (columns + beams)
  const frameWrap = document.createElement("label");
  frameWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const frameChk = document.createElement("input"); frameChk.type = "checkbox";
  frameWrap.append(frameChk, document.createTextNode("Generate concrete structural frame (columns + beams on a 7.5 m grid)"));
  host.appendChild(frameWrap);
  const unitWrap = document.createElement("label");
  unitWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const unitChk = document.createElement("input"); unitChk.type = "checkbox";
  unitWrap.append(unitChk, document.createTextNode("Subdivide floors into units (per-apartment spaces)"));
  host.appendChild(unitWrap);
  const envWrap = document.createElement("label");
  envWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const envChk = document.createElement("input"); envChk.type = "checkbox";
  envWrap.append(envChk, document.createTextNode("Wrap in facade + windows (envelope @ 40% WWR)"));
  host.appendChild(envWrap);
  const coreWrap = document.createElement("label");
  coreWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const coreChk = document.createElement("input"); coreChk.type = "checkbox";
  coreWrap.append(coreChk, document.createTextNode("Add service core (elevator + stair + MEP risers)"));
  host.appendChild(coreWrap);
  const corrWrap = document.createElement("label");
  corrWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const corrChk = document.createElement("input"); corrChk.type = "checkbox";
  corrWrap.append(corrChk, document.createTextNode("Double-loaded corridor unit layout (test-fit)"));
  host.appendChild(corrWrap);
  const roomWrap = corrWrap.cloneNode(false) as HTMLLabelElement;
  const roomChk = document.createElement("input"); roomChk.type = "checkbox";
  roomWrap.append(roomChk, document.createTextNode("Lay out rooms in each apartment (uses the corridor layout)"));
  host.appendChild(roomWrap);
  const baseWrap = corrWrap.cloneNode(false) as HTMLLabelElement;
  const baseChk = document.createElement("input"); baseChk.type = "checkbox";
  const baseSays = document.createTextNode("Foundation and roof (soil is assumed; turns on the frame)");
  baseWrap.append(baseChk, baseSays);
  host.appendChild(baseWrap);
  domeChk.addEventListener("change", () => {               // a dome has its own shell and gets no foundation here
    baseChk.disabled = domeChk.checked; if (domeChk.checked) baseChk.checked = false;
    baseSays.data = domeChk.checked ? "Foundation and roof (not available for a dome)" : "Foundation and roof (soil is assumed; turns on the frame)";
  });
  const pkWrap = document.createElement("label");
  pkWrap.style.cssText = "display:flex;align-items:center;gap:6px;margin:4px 0;font-size:13px";
  const pkInput = document.createElement("input");
  pkInput.type = "number"; pkInput.min = "0"; pkInput.max = "2000"; pkInput.value = "0"; pkInput.style.width = "70px";
  pkWrap.append(document.createTextNode("Surface parking stalls (real IfcSpaces)"), pkInput);
  host.appendChild(pkWrap);

  const params = (): MassingParams => {
    const p: MassingParams = { use_type: useSel.value as "residential" | "commercial", name: "Massing Study" };
    for (const [, key] of fields) {
      const inp = inputs[key]; if (!inp) continue;
      const v = parseFloat(inp.value);
      if (key === "height_limit") { p.height_limit = isNaN(v) || v <= 0 ? null : v; }
      else if (!isNaN(v)) (p as Record<string, unknown>)[key] = v;
    }
    // Left out, the server would size the building on a ratio of its own that is not on screen.
    if (!p.far || p.far <= 0) throw new Error("Enter the FAR (floor area ratio) first.");
    p.frame = frameChk.checked;
    p.units = unitChk.checked;
    p.envelope = envChk.checked;
    p.core = coreChk.checked;
    p.rooms = roomChk.checked;
    if (baseChk.checked) { p.foundation = true; p.frame = true; }
    if (corrChk.checked || p.rooms) { p.units = true; p.unit_layout = "corridor"; }
    const pk = parseInt(pkInput.value, 10); if (pk > 0) p.parking = pk;
    if (domeChk.checked) { p.shape = "dome"; p.dome_radius = parseFloat(domeR.value) || 8; }
    // The ring wins over the rectangle. Both are sent: the server prefers `lot_polygon` when it has
    // one, and leaving width/depth in keeps the request self-describing rather than making the
    // rectangle vanish from the record of what was asked for.
    if (parcel) p.lot_polygon = parcel.ring;
    else if (nycLotArea) p.lot_area = nycLotArea;
    if (isNyc) p.jurisdiction = "nyc";
    return p;
  };
  const out = document.createElement("div"); out.style.marginTop = "6px";
  const showResult = (r: MassingResult, generated: boolean) => {
    const m = r.metrics, ret = r.proforma.returns, su = r.proforma.sources_uses;
    out.innerHTML =
      `<div class="meta" style="margin-bottom:4px"><b>${m.floors} floors</b> · ${Math.round(m.building_height_m)} m · ` +
      `<b>${m.buildable_gfa_sf.toLocaleString()} sf</b> GFA · ${m.units} units${m.units_program && m.units_program !== m.units ? ` (zoning math allows ${m.units_program}; the floor plan holds ${m.units})` : ""} · ${m.footprint_m2.toLocaleString()} m² plate ` +
      `<span class="meta">(bound by ${m.binding_constraint}, ${m.far_achieved} FAR)</span></div>` +
      // Say which lot the figures above were computed on. A GFA sized on a real 1,600 m² parcel and
      // one sized on its 2,500 m² bounding box look identical on screen, and differ by 56%.
      (parcel
        ? `<div class="meta">on the real parcel — ${Math.round(parcel.areaM2).toLocaleString()} m²,`
          + ` not the ${Math.round(parcel.rectM2).toLocaleString()} m² bounding rectangle</div>`
        : "") +
      (su ? `<div class="meta">Total cost ${money(su.total_uses ?? 0)} · equity ${money(su.equity ?? 0)} · ` +
            `IRR <b>${pct(ret?.equity_irr ?? null)}</b> · ${ret?.equity_multiple ?? "—"}× EM</div>` : "") +
      (r.proforma.solve_error ? `<div class="meta" style="color:var(--status-crit)">proforma: ${r.proforma.solve_error}</div>` : "") +
      (m.structure ? `<div class="meta">🏛 Structure: <b>${m.structure.system}</b> · ${m.structure.lateral_system}` +
            ((m.structure.base_column_mm && m.structure.top_column_mm && m.structure.top_column_mm < m.structure.base_column_mm)
              ? ` · cols taper ${m.structure.base_column_mm}→${m.structure.top_column_mm} mm (base→top)`
              : ` · cols ${m.structure.members_mm.column} mm`) +
            (m.structure.lateral_core?.provided
              ? ` · ${m.structure.lateral_core.plan_w_m}×${m.structure.lateral_core.plan_d_m} m core, ${m.structure.lateral_core.wall_mm} mm walls` : "") +
            `</div>` : "") +
      (m.code_screen ? codeScreenHtml(m.code_screen) : "") +
      (generated ? `<div class="meta" style="color:var(--accent)">✓ IFC model generated & publishing — open the Model workspace to view.</div>` : "");
  };

  const btnRow = document.createElement("div"); btnRow.style.cssText = "display:flex;gap:6px;margin-top:6px";
  const estBtn = document.createElement("button"); estBtn.className = "tool-btn"; estBtn.textContent = "Estimate yield";
  estBtn.onclick = async () => {
    out.innerHTML = `<span class="meta">computing…</span>`;
    try { showResult(await ctx.api.previewMassing(params()), false); }
    catch (e) { out.innerHTML = `<div class="meta" style="color:var(--status-crit)">${escapeHtml((e as Error).message)}</div>`; }
  };
  const genBtn = document.createElement("button"); genBtn.className = "file-btn"; genBtn.textContent = "Generate IFC model + apply";
  genBtn.onclick = async () => {
    const pid = ctx.projectId();
    if (!pid) { out.innerHTML = `<div class="meta">Open or create a project first (＋ New), then generate its model.</div>`; return; }
    out.innerHTML = `<span class="meta">generating model + proforma…</span>`;
    try {
      const r = await ctx.api.generateMassing(pid, params());
      showResult(r, true);
      // adopt the generated acquisition assumptions as the live proforma
      ctx.adoptAssumptions(r.proforma.assumptions);
      ctx.setStatus(`generated ${r.metrics.floors}-floor massing (${r.metrics.buildable_gfa_sf.toLocaleString()} sf) → proforma seeded`);
    } catch (e) { out.innerHTML = `<div class="meta" style="color:var(--status-crit)">${escapeHtml((e as Error).message)}</div>`; }
  };
  btnRow.append(estBtn, genBtn); host.append(btnRow, out);
  root.appendChild(host);
}

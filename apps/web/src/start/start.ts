/** The public start page: a sentence and a lot in, up to three buildings out.
 *
 *  Two rules shape it. What the person has not confirmed is named beside the answer, because a yield worked
 *  out on a placeholder setback looks exactly like one worked out on a real one. And the package is built
 *  from the option's own saved request, so editing the form afterwards cannot change what was offered. */
import "./start.css";

import { ApiClient } from "../api/client";
import type { StartOffer, StartOption, StartRequest } from "../api/entitlements";
import { HttpError } from "../api/httpCore";
import type { NycLot } from "../api/types";
import { money, usd, usdCents } from "../ui/charts";

import { drawFloor, drawKey, drawLot, drawSite, floorsOf, lyingDown, steelSlider, systemsKey } from "./draw";
import { mountOrder, saveZip } from "./order";

type Api = Pick<ApiClient, "nycLot" | "startBrief" | "startOptions" | "startPackage" | "createProject"
  | "generateMassing" | "deleteProject" | "startOffer" | "startCheckout" | "startOrder" | "startOrderPackage" | "startOrderMail">;
type Key = "width" | "depth" | "far" | "height" | "front" | "rear" | "side" | "coverage" | "land" | "hard" | "rent" | "shop" | "cap" | "Studio" | "1BR" | "2BR" | "3BR";
interface Field { key: Key; label: string; value: string; min: number; max: number; optional?: boolean; limit?: string; money?: string }

const FT = 0.3048;
const FIELDS: Record<"lot" | "limits" | "money" | "rents", Field[]> = {
  lot: [{ key: "width", label: "Width along the street (ft)", value: "", min: 10, max: 490 },
    { key: "depth", label: "Depth (ft)", value: "", min: 10, max: 490 },
    { key: "far", label: "Floor area ratio allowed", value: "", min: 0.1, max: 15 }],
  limits: [{ key: "height", label: "Height limit (ft)", value: "", min: 9, max: 260, optional: true, limit: "height limit" },
    { key: "coverage", label: "Lot coverage allowed (%)", value: "60", min: 6, max: 100, limit: "lot coverage" },
    { key: "front", label: "Front setback (ft)", value: "0", min: 0, max: 160, limit: "front setback" },
    { key: "rear", label: "Rear setback (ft)", value: "30", min: 0, max: 160, limit: "rear setback" },
    { key: "side", label: "Side setback, each (ft)", value: "0", min: 0, max: 160, limit: "side setbacks" }],
  money: [{ key: "land", label: "Land price ($)", value: "2500000", min: 0, max: 1e9, money: "land price" },
    { key: "hard", label: "Building cost ($ per sq ft)", value: "400", min: 1, max: 5000, money: "building cost" },
    { key: "rent", label: "Rent ($ per sq ft a month)", value: "4.50", min: 0.1, max: 100, money: "rent" },
    { key: "shop", label: "Shop, cafe or office rent ($ per sq ft a year)", value: "38", min: 1, max: 2000, optional: true, money: "street-level rent" },
    { key: "cap", label: "Cap rate when sold (%)", value: "5", min: 1, max: 25, money: "cap rate" }],
  rents: ([["Studio", "Studio"], ["1BR", "One-bedroom"], ["2BR", "Two-bedroom"], ["3BR", "Three-bedroom"]] as const)
    .map(([key, name]) => ({ key, label: `${name} rent ($)`, value: "", min: 100, max: 100_000, optional: true })),
};
const KIND: Record<string, string> = { Studio: "Studio", "1BR": "One-bedroom", "2BR": "Two-bedroom", "3BR": "Three-bedroom", Open: "Left open" };
const ALL = [...FIELDS.lot, ...FIELDS.limits, ...FIELDS.money, ...FIELDS.rents];

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls = "", text = ""): HTMLElementTagNameMap[K] {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
}
const cash = (v: number | null) => v === null ? "Not calculated" : money(v);
const pct = (v: number | null) => v === null ? "Not calculated" : `${(v * 100).toFixed(1)}%`;
const list = (xs: string[]) => xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;

export function mountStart(root: HTMLElement, api: Api, go: (url: string) => void = (u) => { location.href = u; }): void {
  const page = el("div", "st-page");
  const top = el("div", "st-top");
  const brand = el("a", "st-brand"); brand.href = "./";
  const mark = el("img"); mark.src = `${import.meta.env.BASE_URL}favicon.svg`; mark.alt = ""; mark.width = 28; mark.height = 28;
  brand.append(mark, "Massing");
  const open = el("a", "", "Open the app"); open.href = "./";
  top.append(brand, open);
  const cols = el("div", "st-cols"), form = el("form", "st-form"), out = el("div", "st-out");
  form.noValidate = true;
  page.append(top, el("h1", "", "What could you build on this lot?"),
    el("p", "st-lead", "Describe an apartment building and give the lot. You'll see up to three that fit, each with a floor "
      + "plan, a 3D model, costs and draft scopes for every trade."), cols,
    el("p", "st-foot", "This is a first study, not a permit set, an appraisal or advice. Zoning has to be confirmed with the "
      + "city, and an architect or engineer has to develop and stamp drawings before anything is filed. Lot records come from "
      + "NYC City Planning. Nothing you enter here is saved on the server unless you save a project or buy a package."));
  cols.append(form, out); root.replaceChildren(page);

  // --- buying: what is for sale is asked once, and until the answer comes the page reads as it does where nothing is sold
  let offer: StartOffer | null = null;
  const offered = api.startOffer().then((o) => { offer = o; if (o.priced) root.dispatchEvent(new Event("st-offer")); }, () => undefined);
  const bought = el("div"); page.insertBefore(bought, cols);
  mountOrder(bought, api, offered.then(() => offer));

  // --- the form
  const inputs = {} as Record<Key, HTMLInputElement>;
  const touched = new Set<Key>();                 // changed by hand
  const settled = new Set<Key>();                 // filled from the lot's own record
  const group = (title: string, hint: string, fields: Field[]) => {
    const fs = el("fieldset"); fs.append(el("legend", "", title));
    if (hint) fs.append(el("p", "st-hint", hint));
    const grid = el("div", "st-grid"); fs.append(grid);
    for (const f of fields) {
      const label = el("label", "", f.label), input = el("input");
      input.type = "text"; input.inputMode = "decimal"; input.name = f.key; input.value = f.value; input.autocomplete = "off";
      if (f.optional) input.placeholder = "None entered";
      input.addEventListener("input", () => { touched.add(f.key); settled.delete(f.key); input.removeAttribute("aria-invalid"); changed(); });
      inputs[f.key] = input; label.append(input); grid.append(label);
    }
    return fs;
  };
  const ideaLabel = el("label", "", "What do you want to build?"), idea = el("textarea");
  idea.maxLength = 600; idea.placeholder = "20 apartments, mostly two-bedrooms, five floors";
  ideaLabel.append(idea); idea.addEventListener("input", () => changed());
  const find = el("div"), row = el("div", "st-row"), addrLabel = el("label", "", "Address or BBL, if it's in New York City"), addr = el("input");
  addr.type = "text"; addr.maxLength = 200; addr.placeholder = "645 Madison St, Brooklyn"; addr.autocomplete = "off";
  addrLabel.append(addr);
  const findBtn = el("button", "", "Find lot"); findBtn.type = "button";
  const found = el("div", "st-say"); found.setAttribute("role", "status");
  row.append(addrLabel, findBtn); find.append(row, found);
  const frame = el("fieldset"); frame.append(el("legend", "", "The frame"), el("p", "st-hint", "Buildings with a hall down the middle can be concrete or steel. Narrow ones stand on their side walls."));
  const frames = el("div", "st-frames"); frame.append(frames);
  const steelToo = el("input"), concrete = el("input");
  let framePicked = false;                 // once a person picks a frame here, the sentence no longer sets it
  for (const [name, on] of [["Concrete", false], ["Steel", true]] as const) {
    const label = el("label"), pick = on ? steelToo : concrete; pick.type = "radio"; pick.name = "frame"; pick.checked = !on;
    pick.addEventListener("click", () => { framePicked = true; });          // clicking the one already chosen fires no "change"
    pick.addEventListener("change", () => { framePicked = true; changed(); }); label.append(pick, name); frames.append(label);
  }
  const submit = el("button", "st-go", "Show buildings"); submit.type = "submit";
  const say = el("div", "st-say"); say.setAttribute("role", "status");
  form.append(ideaLabel, find, group("The lot", "Anywhere else, type these in.", FIELDS.lot), frame,
    group("Zoning limits", "These are starting values. Replace them with the limits for the lot.", FIELDS.limits),
    group("Money", "Starting values, not market data. Use your own.", FIELDS.money),
    group("Rent by bedrooms", "Monthly rents. Fill in the ones you know. A blank one uses the rent per square foot.", FIELDS.rents), submit, say);

  const tell = (host: HTMLElement, lines: [string, boolean?][]) => host.replaceChildren(
    ...lines.map(([t, bad]) => el("p", bad ? "is-bad" : "", t)));
  const num = (k: Key) => { const t = inputs[k].value.replace(/[$,%\s]/g, ""); return t === "" ? NaN : Number(t); };

  // --- the sheet
  const sheet = el("section", "st-sheet"); sheet.setAttribute("aria-label", "Drawing");
  const picks = el("div", "st-picks"), views = el("div", "st-views"), draw = el("div", "st-draw"), keyed = el("div");
  picks.hidden = views.hidden = true;
  sheet.append(picks, views, draw, keyed);
  const result = el("div", "st-result"); result.hidden = true;
  out.append(sheet, result);

  let shown: StartOption[] = [], chosen: StartOption | null = null, view: "model" | "floor" | "lot" | "site" | "services" | "systems" | "steel" = "model";
  let lotShown: Parameters<typeof drawLot>[0] | null = null, doubts: string[] = [], guessed: string[] = [], runs = 0, drops = 0, edits = 0;
  let unmount: (() => void) | null = null;
  const clear = () => { unmount?.(); unmount = null; drops++; keyed.replaceChildren(); };

  const lotNow = () => {
    const lot = { width: num("width"), depth: num("depth"), front: num("front") || 0, rear: num("rear") || 0, side: num("side") || 0 };
    return lot.width > 0 && lot.depth > 0 && lot.width <= 490 && lot.depth <= 490 ? lot : null;
  };
  const stale = "You changed something. Show buildings again to update the results.";
  function changed() {
    edits++;
    if (shown.length) { tell(say, [[stale]]); return; }
    const lot = lotNow();
    draw.replaceChildren(lot ? drawLot(lot) : el("p", "", "Your lot will be drawn here, to scale."));
  }
  function drawView() {
    clear();
    if (!chosen) return;
    const mine = drops, o = chosen;
    if (view === "lot" && lotShown) { draw.replaceChildren(drawLot(lotShown, o.plate)); return; }
    if (view === "services") {
      if (o.services) keyed.replaceChildren(drawKey(o.services.shapes, o.services.key));
      draw.replaceChildren((o.services && drawSite(o.services.shapes, o.services.key)) || el("p", "", "There is no fire access and utilities plan for this building.")); return;
    }
    if (view === "site") {
      draw.replaceChildren((o.site && drawSite(o.site.shapes)) || el("p", "", "There is no site plan for this building.")); return;
    }
    if (view === "floor") {
      const plans = el("div", "st-plans");
      o.layouts.forEach((fl, i) => {
        const fig = el("figure"), svg = drawFloor(o, fl);
        if (svg) fig.append(svg, el("figcaption", "", `${floorsOf(o, i)}. Street side at the ${lyingDown(o) ? "left" : "bottom"}.`));
        plans.append(fig);
      });
      draw.replaceChildren(plans); return;
    }
    const inside = view === "systems" ? o.systems : undefined, steel = view === "steel" ? o.steel ?? undefined : undefined;
    if (view === "systems" && !inside) { draw.replaceChildren(el("p", "", "There are no pipes and ducts for this building.")); return; }
    draw.replaceChildren(el("p", "", "Loading the 3D view"));
    import("./model3d").then(({ mountModel }) => {
      if (mine !== drops) return;
      const model = mountModel(draw, o, inside, steel); unmount = model.stop;
      if (steel) { const s = steelSlider(steel, model.lift); keyed.replaceChildren(s.node); unmount = () => { s.stop(); model.stop(); }; }
      if (inside) keyed.replaceChildren(el("p", "st-hint", "Press a name to hide or show it."), systemsKey(inside.key, model.show));
    })
      .catch(() => { if (mine === drops) draw.replaceChildren(el("p", "", "This device can't show the 3D view. The floor plan still works.")); });
  }
  for (const [key, name] of [["model", "3D"], ["floor", "Floor plan"], ["lot", "On the lot"], ["site", "Building it"], ["services", "Fire and utilities"], ["systems", "Pipes and ducts"], ["steel", "Steel going up"]] as const) {
    const b = el("button", "", name); b.type = "button"; b.setAttribute("aria-pressed", String(key === view));
    b.onclick = () => {
      view = key; [...views.children].forEach((c) => c.setAttribute("aria-pressed", String(c === b))); drawView();
    };
    b.dataset.view = key; views.append(b);
  }

  function choose(o: StartOption) {
    chosen = o;
    // the steel view is only there for a building that has a steel frame
    const steel = views.querySelector<HTMLButtonElement>("[data-view=steel]")!; steel.hidden = !o.steel;
    if (!o.steel && view === "steel") { view = "model"; [...views.children].forEach((c) => c.setAttribute("aria-pressed", String((c as HTMLElement).dataset.view === view))); }
    [...picks.children].forEach((c, i) => c.setAttribute("aria-pressed", String(shown[i] === o)));
    drawView();
    const facts = el("dl", "st-facts");
    const roll = el("table", "st-rents"), head = el("tr");
    roll.append(el("caption", "", "Apartments and rent"), head);
    for (const t of ["Type", "Number", "Average size", "Rent a month, each"]) { const th = el("th", "", t); th.scope = "col"; head.append(th); }
    for (const r of o.rents) {
      const tr = el("tr"), th = el("th", "", KIND[r.kind] ?? r.kind); th.scope = "row";
      tr.append(th, el("td", "", String(r.units)), el("td", "", `${r.avg_sf.toLocaleString()} sq ft`), el("td", "", `$${r.rent_month.toLocaleString(undefined, { minimumFractionDigits: r.rent_month % 1 ? 2 : 0, maximumFractionDigits: 2 })}`));
      roll.append(tr);
    }
    // A shop at street level gets its own two rows. Without them the page would show a building whose
    // cost includes a shop and whose rent does not mention it, which is the shape of every dark
    // capability this repo has had to find twice.
    const GROUND = { retail: "Shop", cafe: "Cafe", office: "Offices" } as const;
    const ground: [string, string][] = o.ground_use
      ? [[`${GROUND[o.ground_use]} at street level`,
          `${(o.commercial_sf ?? 0).toLocaleString()} sq ft, floor ${((o.ground_floor_height_m ?? 0) / FT).toFixed(1)} ft high`],
         [`Rent a year from the ${GROUND[o.ground_use].toLowerCase()}`, cash(o.commercial_rent_year ?? 0)]]
      : [];
    for (const [k, v] of [["Apartments", String(o.units)], ["Floors", `${o.floors} (${o.height_ft} ft)`],
      ["Average apartment", `${o.avg_unit_sf.toLocaleString()} sq ft`], ["Whole building", `${o.gross_sf.toLocaleString()} sq ft`],
      ...ground,
      ["Total cost", cash(o.cost)], ["Rent a year from the apartments", cash(o.rent_year)], ["Yield on cost", pct(o.yield_on_cost)],
      ["Cap rate when sold", pct(o.exit_cap)]] as const) {
      const cell = el("div"); cell.append(el("dt", "", k), el("dd", "", v)); facts.append(cell);
    }
    const verdict = o.yield_on_cost === null ? "The return could not be calculated from these numbers."
      : o.pencils ? "At these numbers the finished building is worth more than it costs."
        : "At these numbers the finished building is worth less than it costs. Land price, building cost or rent would have to change.";
    const checks = el("ul", "st-check");
    // the rent per square foot matters only to the sizes nobody gave a rent for
    const mine = guessed.filter((g) => g === "rent" ? o.rents.some((r) => !r.given) : g !== "street-level rent" || !!o.ground_use);
    for (const d of [...doubts, ...(mine.length ? [`Not your numbers yet: ${list(mine)}.`] : []), ...o.notes]) checks.append(el("li", "", d));
    const acts = el("div", "st-acts"), heard = el("div", "st-say"); heard.setAttribute("role", "status");
    const pack = el("button", "st-go", "Download the package"), save = el("button", "", "Save as a project");
    pack.type = save.type = "button";
    pack.onclick = async () => {
      pack.disabled = true; tell(heard, [["Drawing the building and writing the scopes. This takes a few seconds."]]);
      try {
        const blob = await api.startPackage(idea.value.trim().slice(0, 60) || "First study", o.request);
        saveZip(blob, "massing-first-study.zip");
        tell(heard, [[offer?.priced ? "Downloaded: floor plans, elevations and the pro forma workbook, in one zip file."
          : "Downloaded: the 3D model, drawings, pro forma workbook and trade scopes, in one zip file."]]);
      } catch (e) { tell(heard, [[(e as Error).message, true]]); } finally { pack.disabled = false; }
    };
    save.onclick = async () => {
      save.disabled = true; tell(heard, [["Saving the project."]]);
      let pid = "";
      try {
        pid = (await api.createProject(idea.value.trim().slice(0, 60) || "First study")).id;
        await api.generateMassing(pid, o.request);
        go(`./?project=${encodeURIComponent(pid)}`);
      } catch (e) {
        if (pid) await api.deleteProject(pid).catch(() => undefined);      // never leave an empty project behind
        const s = e instanceof HttpError ? e.status : 0;
        tell(heard, [[s === 401 || s === 403 ? "Sign in to Massing first: choose Open the app at the top, then come back and save."
          : `The project wasn't saved. ${(e as Error).message}`, true]]);
        save.disabled = false;
      }
    };
    acts.append(pack, save);
    const buying = el("div", "st-buy");
    const sell = () => {
      if (!offer?.priced || buying.childElementCount) return;
      pack.textContent = "Download the free study"; save.remove();
      buying.append(el("h3", "", "The full package"), el("p", "", "The 3D building model with its foundation, structure, pipes, ducts and facade, the engineering, "
        + "site logistics and fire access sheets, and a draft scope of work for each trade."),
      el("p", "", "It is a first study made by software, not a permit set. An architect and an engineer have to review and stamp drawings before anything is filed."));
      if (!offer.open || offer.price_cents === null) { buying.append(el("p", "", "Buying it isn't open yet.")); return; }
      pack.classList.remove("st-go");
      const buy = el("button", "st-go", `Buy the full package for ${(offer.price_cents % 100 ? usdCents : usd)(offer.price_cents / 100)}`); buy.type = "button";
      buy.onclick = async () => {
        buy.disabled = true; tell(heard, [["Opening the payment page."]]);
        try {
          const { url } = await api.startCheckout(idea.value.trim().slice(0, 60) || "First study", o.request);
          if (!url.startsWith("https://")) throw new Error("The payment page could not be opened. You have not been charged.");
          go(url);
        } catch (e) { tell(heard, [[(e as Error).message, true]]); buy.disabled = false; }
      };
      buying.append(buy, el("p", "st-hint", `You pay on Stripe's page. Afterwards you get a private link to the download. Questions or a refund: ${offer.support ?? ""}`));
    };
    sell(); root.addEventListener("st-offer", sell, { once: true });
    const more = ([["How it goes up, and the permits to get", o.site, "Permits and agreements"], ["Fire access, water, sewer and power", o.services, "Approvals to get"],
      ["Pipes, sprinklers, heating and electric inside", o.systems, ""], ["The steel frame, and the order it goes up", o.steel, "Before and during"]] as const).map(([name, p, needs]) => {
      const box = el("details", "st-site");
      box.append(el("summary", "", name));
      for (const [title, rows] of p ? [["The plan", p.notes], ...("needs" in p ? [[needs, p.needs] as const] : []), ["Not known yet", p.unknown]] as const : []) {
        const ul = el("ul", "st-check");
        for (const r of rows) ul.append(el("li", "", r));
        box.append(el("h3", "", title), ul);
      }
      box.hidden = !p;
      return box;
    });
    result.replaceChildren(el("p", "st-verdict", verdict), facts, roll, el("h2", "", "Check before relying on this"), checks, ...more, acts, buying, heard);
    result.hidden = false;
  }

  // --- the two questions
  /** What the lot in the form came from. The recorded area counts only while its width and depth stand. */
  let record: { address: string; area?: number; width: string; depth: string; notes: string[] } | null = null;
  function useLot(l: NycLot, address: string) {
    const m = l.massing_inputs, feet = (v?: number) => v ? String(Math.round(v / FT * 10) / 10) : "";
    const known: [Key, string][] = [["width", feet(m.lot_width)], ["depth", feet(m.lot_depth)], ["far", m.far ? String(m.far) : ""],
      ["height", feet(m.height_limit)], ["coverage", m.coverage_max ? String(Math.round(m.coverage_max * 100)) : ""], ["rear", feet(m.rear_setback)]];
    settled.clear();
    for (const [k, v] of known) {
      // a new lot replaces the old one's figures; what its record doesn't give goes back to the starting value
      inputs[k].value = v || ALL.find((f) => f.key === k)!.value;
      inputs[k].removeAttribute("aria-invalid"); touched.delete(k);
      if (v) settled.add(k);
    }
    record = { address, area: m.lot_area, width: inputs.width.value, depth: inputs.depth.value, notes: l.notes };
    const size = l.lot_area_sf ? `${Math.round(l.lot_area_sf).toLocaleString()} sq ft` : "size not recorded";
    tell(found, [[`${l.address ?? "Lot"}, ${l.borough ?? "New York City"}. Zoning ${l.zoning.join(" and ") || "not recorded"}, ${size}.`],
      ...(settled.has("width") && settled.has("far") ? [] : [["The city's record is missing some figures. Fill in the empty boxes.", true] as [string, boolean]])]);
    changed();
  }
  let lookups = 0;                                // only the newest lookup may fill the form
  async function lookUp(): Promise<boolean> {
    const text = addr.value.trim(), mine = ++lookups;
    if (!text) return true;
    findBtn.disabled = true; tell(found, [["Looking up the lot."]]);
    try {
      const bbl = /^\d[\d\s-]*$/.test(text) && text.replace(/\D/g, "").length === 10;
      const r = await api.nycLot(bbl ? { bbl: text } : { address: text }, "residential");
      if (mine !== lookups) return false;
      if (r.lot) { useLot(r.lot, text); return true; }
      // several lots, or only near misses: the person chooses, because the wrong lot prices the wrong building
      tell(found, [[r.candidates.length ? (r.near ? "The city has no lot under that exact address. It may be part of one of these nearby lots." : "Which of these lots?") : "No lot found at that address. Try the lot's main address or its BBL.", !r.candidates.length]]);
      const choices = el("div", "st-found");
      for (const c of r.candidates) {
        const b = el("button", "", `${c.address ?? "Lot"}, ${c.borough ?? ""} ${c.zip ?? ""} (BBL ${c.bbl})`); b.type = "button";
        b.onclick = () => { useLot(c, addr.value.trim()); tell(say, []); };
        choices.append(b);
      }
      if (r.candidates.length) found.append(choices);
      return false;
    } catch (e) {
      if (mine === lookups) tell(found, [[(e as Error).message, true]]);
      return false;
    } finally { if (mine === lookups) findBtn.disabled = false; }
  }
  findBtn.onclick = () => void lookUp();
  addr.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); void lookUp(); } });

  form.onsubmit = async (e) => {
    e.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    const run = ++runs;
    try {
      if (addr.value.trim() && record?.address !== addr.value.trim() && !await lookUp()) {
        tell(say, [["The lot isn't settled yet. Choose or fix the address above, or clear it and type in the lot.", true]]); return;
      }
      const wrong = ALL.filter((f) => {
        const v = num(f.key), blank = inputs[f.key].value.trim() === "";
        const bad = blank ? !f.optional : !(v >= f.min && v <= f.max);
        if (bad) inputs[f.key].setAttribute("aria-invalid", "true"); else inputs[f.key].removeAttribute("aria-invalid");
        return bad;
      });
      if (wrong.length) {
        tell(say, wrong.map((f): [string, boolean] => [`${f.label}: enter a number from ${f.min.toLocaleString()} to ${f.max.toLocaleString()}.`, true]));
        inputs[wrong[0]!.key].focus(); return;
      }
      tell(say, [["Fitting buildings to the lot."]]);
      const asked = edits, askedLot = lotNow();      // the form can be edited during the waits below, so it is read once, here
      const nyc = record && record.address === addr.value.trim() ? record : null;
      const same = nyc && nyc.width === inputs.width.value && nyc.depth === inputs.depth.value;
      const form: StartRequest = {
        lot_width: num("width") * FT, lot_depth: num("depth") * FT, far: num("far"), coverage_max: num("coverage") / 100,
        front_setback: num("front") * FT, rear_setback: num("rear") * FT, side_setback: num("side") * FT,
        land_cost: num("land"), hard_cost_psf: num("hard"), rent_psf_month: num("rent"), exit_cap: num("cap") / 100,
        rent_by_beds: Object.fromEntries(FIELDS.rents.filter((f) => inputs[f.key].value.trim()).map((f) => [f.key, num(f.key)])),
        ...(same && nyc.area ? { lot_area: nyc.area } : {}), ...(nyc ? { jurisdiction: "nyc" as const } : {}), ...(inputs.height.value.trim() ? { height_limit: num("height") * FT } : {}),
      };
      const shopRent = inputs.shop.value.trim() ? { rent_psf_year: num("shop") } : {};      // blank: the server's starting value
      const unsure = FIELDS.money.filter((f) => !touched.has(f.key) || !inputs[f.key].value.trim()).map((f) => f.money!);
      const picked = framePicked ? steelToo.checked : null;
      const brief = await api.startBrief(idea.value);
      const inSteel = picked ?? brief.steel === true;
      if (!framePicked) { steelToo.checked = inSteel; concrete.checked = !inSteel; }
      const body: StartRequest = {
        ...form, ...(inSteel ? { steel: true } : {}),
        ...(brief.units ? { units: Math.min(1000, brief.units) } : {}), ...(brief.floors ? { floors: Math.min(25, brief.floors) } : {}),
        ...(brief.avg_unit_m2 ? { avg_unit_m2: brief.avg_unit_m2 } : {}),
        // The shop has to be carried from the sentence to the planner. Without this the server read the
        // brief, said it had heard a shop, and then planned a building without one.
        ...(brief.ground_use ? { ground_use: brief.ground_use, ...shopRent } : {}),
      };
      const r = await api.startOptions(body);
      if (run !== runs) return;
      const used = [...brief.heard, ...(brief.steel && inSteel ? ["a steel frame"] : [])];
      const heard: [string, boolean?][] = [[used.length ? `Planned from your description: ${list(used)}.`
        : idea.value.trim() ? "Your description didn't give a number of apartments, floors or bedrooms, so these use the lot alone."
          : "No description, so these use the lot alone."]];
      if (brief.other_use) heard.push([`This page only plans apartment buildings, so “${brief.other_use}” was not used.`, true]);
      if (brief.not_drawn.length) heard.push([`You asked for ${list(brief.not_drawn)}. That isn't in these plans or costs.`, true]);
      if (!r.options.length) {
        shown = []; chosen = null; clear(); picks.hidden = views.hidden = result.hidden = true; changed();
        tell(say, [[r.reason ?? "Nothing fits that lot.", true]]); return;
      }
      if (edits !== asked) heard.push([stale, true]);
      tell(say, heard);
      lotShown = askedLot;
      const loose = FIELDS.limits.filter((f) => !touched.has(f.key) && !settled.has(f.key)).map((f) => f.limit!);
      guessed = unsure;
      const want = brief.units, near = r.options[0]!;
      doubts = [
        ...(want && Math.abs(near.units - want) / want > 0.1 ? [`You asked for ${want} apartments. The closest that fits these limits is ${near.units}.`] : []),
        ...(brief.floors && near.floors !== brief.floors ? [`You asked for ${brief.floors} floors. The closest that fits these limits is ${near.floors}.`] : []),
        ...(loose.length ? [`Not checked against zoning: ${list(loose)}. ${loose.length > 1 ? "They are still this page's starting values" : "It is still this page's starting value"}.`] : []),
        ...(nyc ? nyc.notes : []),
      ];
      shown = r.options;
      picks.replaceChildren(...shown.map((o) => {
        const b = el("button"); b.type = "button";
        b.append(el("span", "", o.title), el("span", "", `${o.units} apartments, ${o.floors} floors`));
        b.onclick = () => choose(o); return b;
      }));
      picks.hidden = views.hidden = false;
      choose(near);
      sheet.scrollIntoView?.({ block: "start", behavior: "smooth" });
    } catch (err) { tell(say, [[(err as Error).message, true]]); } finally { submit.disabled = false; }
  };
  changed();
}

const host = document.getElementById("start");
if (host) mountStart(host, new ApiClient());

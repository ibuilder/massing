import type { ApiClient, CodeScreen, NycLot } from "../api/client";
import { escapeHtml } from "../ui/feedback";

/** NYC address → the lot's size and zoning, and the code screen that goes with it. Split from the
 *  massing tab so both halves can be driven without rendering the whole form. */
export interface NycLotHost {
  api: { nycLot: ApiClient["nycLot"] };
  useType: () => "residential" | "commercial";
}

/** The sentences shown for a chosen lot: what was found, then what it does not settle. */
export function describeLot(l: NycLot): string[] {
  const size = l.lot_area_sf ? `${Math.round(l.lot_area_sf).toLocaleString()} sf` : "size not recorded";
  return [`${l.address ?? "Lot"}, ${l.borough ?? "NYC"} · ${l.zoning.join(" / ") || "no zoning recorded"} · ${size}`,
    ...l.notes, "Front and side setbacks are still the form's own values; check them for this lot."];
}

/** Address box. `onLot` fires only for a lot the user has actually settled on: a unique match, or a
 *  candidate they picked. An ambiguous address never chooses for them. */
export function nycLotControl(host: NycLotHost, onLot: (l: NycLot) => void): HTMLElement {
  const wrap = document.createElement("div");
  wrap.style.cssText = "margin:0 0 8px;padding:6px 8px;border:1px solid var(--line);border-radius:6px";
  const label = document.createElement("label"); label.className = "meta";
  label.textContent = "🗽 New York City lot (optional): fill the form from an address or BBL";
  const row = document.createElement("div");
  row.style.cssText = "display:flex;gap:6px;margin-top:4px;flex-wrap:wrap";
  const inp = document.createElement("input"); inp.type = "text"; inp.style.cssText = "flex:1;min-width:180px";
  inp.placeholder = "120 Broadway, Manhattan"; inp.setAttribute("aria-label", "New York City address or BBL");
  const btn = document.createElement("button"); btn.className = "tool-btn"; btn.textContent = "Look up lot";
  const out = document.createElement("div"); out.className = "meta"; out.style.marginTop = "4px";
  row.append(inp, btn); wrap.append(label, row, out);

  const line = (text: string, tone = "") => {
    const d = document.createElement("div"); d.textContent = text; d.style.color = tone; out.appendChild(d);
  };
  const choose = (l: NycLot) => {
    out.replaceChildren();
    for (const t of describeLot(l)) line(t);
    onLot(l);
  };
  let reads = 0;                                  // only the newest lookup may fill the form
  const go = async () => {
    const text = inp.value.trim();
    if (!text) return;
    const seq = ++reads;
    out.replaceChildren(); line("looking up…");
    try {
      const isBbl = /^\d[\d\s-]*$/.test(text) && text.replace(/\D/g, "").length === 10;
      const r = await host.api.nycLot(isBbl ? { bbl: text } : { address: text }, host.useType());
      if (seq !== reads) return;
      if (r.lot) { choose(r.lot); return; }
      out.replaceChildren();
      line(r.candidates.length ? (r.near ? "No lot under that exact address. It may be part of one of these nearby lots:" : "Which lot?") : "No lot found at that address. Try the lot's main address or its BBL.");
      for (const c of r.candidates) {
        const b = document.createElement("button"); b.className = "tool-btn"; b.style.margin = "4px 4px 0 0";
        b.textContent = `${c.address ?? "Lot"}, ${c.borough ?? ""} ${c.zip ?? ""} (BBL ${c.bbl})`;
        b.onclick = () => choose(c);
        out.appendChild(b);
      }
    } catch (e) {
      if (seq === reads) { out.replaceChildren(); line((e as Error).message, "var(--status-crit)"); }
    }
  };
  btn.onclick = () => void go();
  inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); void go(); } };
  return wrap;
}

/** The code screen as HTML: failures first, then what needs checking, then passes, then its limits. */
export function codeScreenHtml(s: CodeScreen): string {
  const rank = { fail: 0, verify: 1, ok: 2 } as const, icon = { fail: "✗", verify: "?", ok: "✓" } as const;
  const rows = [...s.checks].sort((a, b) => rank[a.status] - rank[b.status]).map((c) => {
    const shown = c.value === null ? "not known" : `${c.value} ${c.unit}`;
    const tone = c.status === "fail" ? "color:var(--status-crit)" : "";
    return `<li style="${tone}">${icon[c.status]} ${escapeHtml(c.name)}: ${escapeHtml(shown)} ` +
      `(limit ${escapeHtml(`${c.limit} ${c.unit}`)}) · <a href="${escapeHtml(c.source)}" target="_blank" ` +
      `rel="noopener">${escapeHtml(c.section)}</a>${c.note ? ` · ${escapeHtml(c.note)}` : ""}</li>`;
  }).join("");
  const list = (xs: string[]) => xs.map((x) => `<li>${escapeHtml(x)}</li>`).join("");
  return `<details class="meta" style="margin-top:6px"${s.counts.fail ? " open" : ""}><summary><b>NYC code screen</b>: ` +
    `${s.counts.fail} failing, ${s.counts.verify} to verify, ${s.counts.ok} passing</summary>` +
    `<ul style="list-style:none;padding-left:0">${rows}</ul><div>${escapeHtml(s.note)}</div>` +
    `<div>Assumes:</div><ul>${list(s.assumes)}</ul><div>Not checked:</div><ul>${list(s.not_covered)}</ul></details>`;
}

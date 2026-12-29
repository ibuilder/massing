/** The "New York City address" row of the massing tab: address -> the lot's public record -> the form.
 *
 *  Fills only what the City publishes (lot size, floor-area ratio). Height, yards and coverage are not
 *  in that record, so they are NAMED as still being the form's placeholders: a figure computed on a
 *  placeholder setback looks exactly like one computed on a real one. */
import type { ApiClient } from "../api/client";

export type NycSite = Awaited<ReturnType<ApiClient["nycLookup"]>>;

const LABELS: Record<string, string> = {
  height_limit: "height limit", front_setback: "front setback", rear_setback: "rear setback",
  side_setback: "side setback", coverage_max: "lot coverage", parking: "parking",
};

export function nycAddressControl(
  host: { api: { nycLookup: ApiClient["nycLookup"] } },
  use: () => "residential" | "commercial",
  onSite: (site: NycSite) => void,
): { el: HTMLElement } {
  const el = document.createElement("div");
  el.style.cssText = "margin:4px 0 8px";
  const row = document.createElement("form");
  row.style.cssText = "display:flex;gap:6px;flex-wrap:wrap";
  const input = document.createElement("input");
  input.type = "text"; input.maxLength = 200; input.placeholder = "645 Madison Street, Brooklyn 11221";
  input.setAttribute("aria-label", "New York City address");
  input.style.cssText = "flex:1;min-width:200px";
  const btn = document.createElement("button");
  btn.type = "submit"; btn.className = "tool-btn"; btn.textContent = "Look up NYC lot";
  row.append(input, btn);
  const out = document.createElement("div"); out.setAttribute("role", "status");
  el.append(row, out);

  const line = (text: string, color = "") => {
    const d = document.createElement("div"); d.className = "meta"; d.textContent = text;
    if (color) d.style.color = color;
    out.appendChild(d);
  };
  row.onsubmit = async (e) => {
    e.preventDefault();
    const address = input.value.trim();
    if (!address || btn.disabled) return;
    btn.disabled = true; out.replaceChildren(); line("looking up…");
    try {
      const s = await host.api.nycLookup(address, use());
      out.replaceChildren();
      line(`${s.match.label ?? s.address ?? s.bbl} · BBL ${s.bbl} · ${s.districts.join(", ") || "no district"} · `
        + `${s.lot_area_sf.toLocaleString()} sq ft lot`);
      if (!s.match.exact) line("Closest match, not an exact one. Check that this is the right lot.", "var(--status-warn)");
      for (const f of s.flags) line(f, "var(--status-warn)");
      if (s.blocked) line(s.blocked, "var(--status-crit)");
      else line(`Not in the City's record, so still this form's placeholders: ${
        s.needs_input.map((n) => LABELS[n.field] ?? n.field).join(", ")}.`);
      line(s.note);
      onSite(s);
    } catch (err) {
      out.replaceChildren(); line((err as Error).message, "var(--status-crit)");
    } finally { btn.disabled = false; }
  };
  return { el };
}

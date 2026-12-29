/** TRADE-SCOPES — write a scope for every trade the building needs, then show what falls between them.
 *
 *  Findings lead, because a list of eighteen tidy packages says nothing on its own. "No gaps" is only
 *  claimed when the building was actually read: without a model a missing trade cannot be seen, and the
 *  panel says that instead of showing a clean result. */
import type { ApiClient } from "../../api/client";
import type { ScopeCoverage } from "../../api/procurement";

type Api = Pick<ApiClient, "scopeCoverage" | "writeTradeScopes" | "exhibitDocxUrl">;

/** Every finding as one sentence, most costly first. */
export function findings(c: ScopeCoverage): string[] {
  const who = (names: string[]) => names.join(", ");
  return [
    ...c.missing_trades.map((t) => `No package for ${t.name} (Division ${t.division}). ${t.why}.`),
    ...c.gaps.map((g) => `Nobody carries ${g.section} ${g.title}.`),
    ...c.handoffs.map((h) => `${h.package} leaves work to Division ${h.division}`
      + `${h.division_name ? ` ${h.division_name}` : ""}, which has no package: “${h.text}”`),
    ...c.dropped_shared.map((g) => `${who(g.packages)} should carry its own ${g.title} (${g.section}).`),
    ...c.overlaps.map((g) => `Bought twice: ${g.section} ${g.title} is in ${who(g.packages)}.`),
  ];
}

export function renderTradeScopes(host: HTMLElement, api: Api, pid: string,
  openUrl: (url: string) => void, onChange: () => void = () => undefined): Promise<void> {
  const box = document.createElement("section");
  box.style.cssText = "margin-top:8px;border-top:1px solid var(--line);padding-top:6px";
  const head = document.createElement("div");
  head.style.cssText = "display:flex;gap:8px;align-items:center;flex-wrap:wrap";
  const title = document.createElement("b"); title.textContent = "Trade scopes";
  const write = document.createElement("button"); write.className = "tool-btn"; write.textContent = "Write missing trade scopes";
  head.append(title, write);
  const body = document.createElement("div"); body.setAttribute("role", "status");
  box.append(head, body); host.appendChild(box);

  const line = (parent: HTMLElement, text: string, color = "") => {
    const d = document.createElement("div"); d.className = "meta"; d.textContent = text;
    if (color) d.style.color = color;
    parent.appendChild(d);
  };
  const fold = (label: string, rows: string[]) => {
    if (!rows.length) return;
    const d = document.createElement("details");
    const s = document.createElement("summary"); s.className = "meta"; s.textContent = `${label} (${rows.length})`;
    d.appendChild(s); rows.forEach((r) => line(d, r)); body.appendChild(d);
  };

  const show = (c: ScopeCoverage) => {
    body.replaceChildren();
    if (!c.packages.length) {
      line(body, "No trade packages yet. Generate or upload a model, then write the scopes.");
      return;
    }
    const f = findings(c);
    if (f.length) f.forEach((t) => line(body, t, "var(--status-warn)"));
    else if (c.model_checked) line(body, `${c.packages.length} packages. No gaps or double-buys found.`, "var(--status-good)");
    else line(body, `${c.packages.length} packages agree with each other. Without a model, missing trades can't be checked.`);
    if (c.unrecognised.length) line(body, `Not checked, trade not recognised: ${c.unrecognised.join(", ")}.`, "var(--status-warn)");
    fold("Decide before sending", [...c.decisions, ...c.by_others.map((b) => `${b.package} says “by others” without naming who: “${b.text}”`)]);
    fold("Work several trades share", c.shared.map((s) => `${s.section} ${s.title}: ${s.packages.join(", ")}`));
    fold("Packages with no budget", c.unbudgeted);
    const list = document.createElement("details");
    const sum = document.createElement("summary"); sum.className = "meta"; sum.textContent = `Exhibits (${c.packages.length})`;
    list.appendChild(sum);
    for (const p of c.packages) {
      const row = document.createElement("div"); row.style.cssText = "display:flex;gap:8px;align-items:center;margin:2px 0";
      const name = document.createElement("span"); name.className = "meta"; name.style.flex = "1";
      name.textContent = `${p.name} · ${p.section_count} sections${p.basis === "building type" ? " · not drawn in the model yet" : ""}`;
      const word = document.createElement("button"); word.className = "tool-btn"; word.textContent = "Word";
      word.setAttribute("aria-label", `Open the ${p.name} exhibit in Word`);
      word.onclick = () => openUrl(api.exhibitDocxUrl(pid, "bid_package", p.id));
      row.append(name, word); list.appendChild(row);
    }
    body.appendChild(list);
    line(body, c.note);
  };
  const fail = (e: unknown) => { body.replaceChildren(); line(body, (e as Error).message, "var(--status-crit)"); };

  write.onclick = async () => {
    write.disabled = true; body.replaceChildren(); line(body, "writing scopes…");
    try {
      const r = await api.writeTradeScopes(pid);
      show(r.coverage);
      const said = document.createElement("div"); said.className = "meta";
      said.textContent = r.created.length ? `Added: ${r.created.join(", ")}.` : "Every trade already has a package. Nothing changed.";
      body.prepend(said);
      if (r.created.length) onChange();
    } catch (e) { fail(e); } finally { write.disabled = false; }
  };
  return api.scopeCoverage(pid).then(show, fail);
}

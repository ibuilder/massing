import type { ApiClient, DocCitation } from "../../api/client";
import { citationEl } from "./citationControl";
import { escapeHtml as esc, toast } from "../../ui/feedback";
import { money as cmoney, usd } from "../../ui/charts";
import { noProjectHtml } from "../../ui/empty";
import { renderClausePlaybook } from "./clausePlaybook";
import type { PanelContext } from "../panelContext";
import { TONE_CSS, coverageVerdict, coveredLine, coveredRows, overScopedNote,
         specCitationNote, thinRows } from "./scopeGapRead";
import { renderTradeScopes } from "./tradeScopes";

/**
 * AI-assist / risk-review render cluster (contract risk, scope gaps, doc Q&A, draft RFI/scope/
 * submittal, sheet index, bid leveling, code check). Extracted from portal.ts as free
 * render*(ctx) functions (portal.ts decomposition).
 */

// Severity → status colour, shared by the risk-review sub-renderers.
const SEV_TONE: Record<string, string> = {
  high: "var(--status-crit)", medium: "var(--status-warn)", low: "var(--status-good)" };

export function renderRiskReview(ctx: PanelContext) {
    const root = ctx.root; root.innerHTML = "";
    const pid = ctx.host.projectId();
    if (!pid) { root.innerHTML = noProjectHtml("Risk Review"); return; }
    const el = (t: string, c = "") => { const e = document.createElement(t); if (c) e.className = c; return e; };
    root.appendChild(ctx.bar("🛡 Risk Review", () => { ctx.activeKey = null; void ctx.renderHome(); ctx.buildNav(); }));
    const intro = el("div", "meta");
    intro.textContent = "Review an incoming contract for risky clauses, find scope gaps in specs/notes, "
      + "or ask a document a question with citations. Works offline (built-in clause library); set an "
      + "Anthropic key in Settings for full AI review.";
    intro.style.marginBottom = "8px"; root.appendChild(intro);

    const tabs = el("div"); tabs.style.cssText = "display:flex;gap:6px;margin-bottom:8px";
    const body = el("div"); root.append(tabs, body);
    // CLAUSE-DARK added the fourth tab, and the placement is the point. The contract-risk tab scores
    // a reading against the clause playbook and refuses with "store a playbook first"; until this
    // tab existed, nothing in the product could store one, so that refusal was the only answer the
    // control could ever give. *A refusal is only honest if its remedy is reachable* — so the remedy
    // is one tab away from the refusal, and the refusal names it.
    const TABS: [string, string][] = [["contract", "🛡 Contract risk"], ["scope", "🔍 Scope gaps"],
      ["ask", "💬 Ask a doc"], ["playbook", "📕 Clause playbook"]];
    let active = "contract";

    const render = () => {
      body.innerHTML = "";
      [...tabs.children].forEach((b, i) => b.classList.toggle("active", TABS[i]?.[0] === active));
      if (active === "playbook") { void renderClausePlaybook(ctx, body, pid); return; }
      const fileInp = el("input") as HTMLInputElement; fileInp.type = "file"; fileInp.accept = ".pdf,.txt";
      fileInp.style.cssText = "display:block;margin:4px 0";
      const ta = el("textarea", "portal-filter") as HTMLTextAreaElement;
      ta.placeholder = active === "ask" ? "Paste the document text (or choose a PDF above)…"
        : `Paste the ${active === "contract" ? "contract" : "spec / drawing notes"} text (or choose a PDF above)…`;
      ta.style.cssText = "width:100%;min-height:120px;margin:6px 0";
      let qInp: HTMLInputElement | undefined;
      if (active === "ask") {
        qInp = el("input", "portal-filter") as HTMLInputElement;
        qInp.placeholder = "Your question — e.g. what is the retainage %?"; qInp.style.cssText = "width:100%;margin:6px 0";
      }
      const run = el("button", "file-btn") as HTMLButtonElement;
      run.textContent = active === "contract" ? "Review contract" : active === "scope" ? "Find scope gaps" : "Ask";
      const out = el("div"); out.style.marginTop = "8px";
      const doRun = async () => {
        const opts = { file: fileInp.files?.[0], text: ta.value.trim() || undefined };
        if (active === "ask" && !(qInp!.value.trim())) { toast("Enter a question", "error"); return; }
        if (!opts.file && !opts.text) { toast("Choose a PDF or paste text", "error"); return; }
        out.textContent = "analyzing…";
        try {
          if (active === "contract") renderContractFindings(ctx, out, await ctx.host.api.reviewContract(pid, opts), pid);
          else if (active === "scope") renderScopeGaps(out, await ctx.host.api.reviewScope(pid, opts));
          else renderDocAnswer(ctx.host.api, pid, out, await ctx.host.api.reviewAsk(pid, qInp!.value.trim(), opts));
        } catch (e) { out.textContent = `failed: ${(e as Error).message}`; }
      };
      run.onclick = () => void doRun();
      body.append(fileInp);
      if (qInp) body.append(qInp);
      body.append(ta, run, out);
    };
    for (const [k, label] of TABS) {
      const b = el("button", "tool-btn") as HTMLButtonElement; b.textContent = label;
      b.onclick = () => { active = k; render(); };
      tabs.appendChild(b);
    }
    render();
  }

  // --- AI Assist: draft RFI / scope / submittal summary + bid leveling --------------------------
export async function renderAiAssist(ctx: PanelContext) {
    const root = ctx.root; root.innerHTML = "";
    const pid = ctx.host.projectId();
    if (!pid) { root.innerHTML = noProjectHtml("AI Assist"); return; }
    const el = (t: string, c = "") => { const e = document.createElement(t); if (c) e.className = c; return e; };
    root.appendChild(ctx.bar("✍️ AI Assist", () => { ctx.activeKey = null; void ctx.renderHome(); ctx.buildNav(); }));
    const intro = el("div", "meta");
    intro.textContent = "Turn a note or a PDF into an editable draft, and level bids apples-to-apples. "
      + "Works offline; set an Anthropic key in Settings for full AI output. Nothing is created until you click Create.";
    intro.style.marginBottom = "8px"; root.appendChild(intro);
    // SCHEDULED ROUTINES — the sweep, surfaced. `routines.due()` decided correctly and nothing acted
    // on it; this is the button that makes the schedule happen. One job per DUE routine, never one
    // per missed window: a routine dormant for a year fires once with its missed count reported,
    // rather than flooding the queue on the day it is switched back on. Routines whose kind already
    // has queued or running work are skipped as in-flight, and a misconfigured one is listed as
    // refused rather than aborting the sweep for the others.
    //
    // **The refusal text is the SERVER's, not ours.** This used to render every refusal as "names
    // unknown kind X", which was true while that was the only way to be refused and became a lie the
    // moment `bad_params` joined it: a scheduled report package that does not say WHICH package would
    // have been reported as naming an unregistered kind, which is both wrong and un-actionable. The
    // server's `reason` already names the fault and lists the valid choices, and restating it here is
    // a copy — of a string that changes when the rule does.
    const rout = el("div", "dash-card"); rout.style.cssText = "margin-bottom:8px";
    const runBtn = el("button", "file-btn") as HTMLButtonElement;
    runBtn.textContent = "⏱ Run due routines";
    runBtn.title = "Enqueue every scheduled routine that is due now";
    const routOut = el("div", "meta"); routOut.style.marginTop = "4px";
    runBtn.onclick = async () => {
      runBtn.disabled = true; routOut.textContent = "sweeping…";
      try {
        const r = await ctx.host.api.routinesRunDue(pid);
        const bits: string[] = [];
        bits.push(r.enqueued_count
          ? `${r.enqueued_count} enqueued: ` + r.enqueued.map((e) => esc(e.kind)
              + ((e.missed_windows ?? 0) > 0 ? ` (${e.missed_windows} window(s) missed, fired once)` : "")
              + (e.params?.length ? ` [${e.params.map(esc).join(", ")}]` : "")).join(", ")
          : "nothing was due");
        // Advisory, and shown for the same reason the refusals are: a setting the sweep ignored is
        // exactly the kind of thing nobody notices until the output is wrong.
        const notes = r.enqueued.filter((e) => e.note);
        if (notes.length) bits.push(notes.map((e) => `${esc(e.kind)}: ${esc(e.note!)}`).join("; "));
        if (r.in_flight_kinds.length) bits.push(`waiting on ${r.in_flight_kinds.map(esc).join(", ")} — already running`);
        if (r.refused.length) bits.push(`<span style="color:var(--status-crit)">${r.refused.length} refused: `
          + r.refused.map((f) => `${esc(f.kind)} — ${esc(f.reason)}`).join("; ") + `</span>`);
        routOut.innerHTML = bits.join(" · ");
      } catch (e) { routOut.textContent = `sweep failed: ${(e as Error).message}`; }
      runBtn.disabled = false;
    };
    rout.innerHTML = `<b>Scheduled routines</b> <span class="meta">recurring runs — monthly progress, weekly schedule-risk — rather than on-demand only</span>`;
    rout.append(runBtn, routOut);
    root.appendChild(rout);

    const packs = el("div", "dash-card"); packs.style.cssText = "margin-bottom:8px";
    const packsH = el("div"); packsH.style.fontWeight = "600"; packsH.textContent = "Agent packs";
    const packsOut = el("div", "meta"); packsOut.textContent = "loading…";
    packs.append(packsH, packsOut); root.appendChild(packs);
    void ctx.host.api.agentPacks(pid).then((p) => {
      packsOut.textContent = `${p.pack_count} pack(s) · ${p.read_only_count} read-only · ${p.run_count} run(s) on this project`
        + (p.failure_count ? ` · ${p.failure_count} failed` : "");
      if (p.packs.length) {
        const t = el("table", "portal-table") as HTMLTableElement;
        t.style.cssText = "width:100%;font-size:12px;margin-top:6px";
        t.innerHTML = "<thead><tr><th scope=\"col\" style=\"text-align:left\">Pack</th>"
          + "<th scope=\"col\">Tools</th><th scope=\"col\">Writes</th></tr></thead>";
        const tb = el("tbody");
        for (const pack of p.packs) {
          const tr = el("tr");
          const n = el("td"); n.textContent = pack.label;
          const tools = el("td"); tools.style.textAlign = "center"; tools.textContent = String(pack.tool_count);
          const w = el("td"); w.style.textAlign = "center";
          w.textContent = pack.writes ? pack.write_tools.join(", ") : "read-only";
          tr.append(n, tools, w); tb.appendChild(tr);
        }
        t.appendChild(tb); packs.appendChild(t);
      }
    }).catch((e) => { packsOut.textContent = `packs failed: ${(e as Error).message}`; });

    // A DESCRIBED SCOPE, PRICED. `aiEstimate` turns a plain-language scope note into estimate lines.
    // It is a STARTING POINT and is labelled as one: an AI-priced line has no source, no quote ref
    // and no basis date — precisely what the basis-of-estimate ledger flags as undefendable.
    // Presenting it as a priced estimate is how a guess acquires the authority of a quote.
    const aiEst = el("div", "dash-card"); aiEst.style.cssText = "margin-bottom:8px";
    const aiIn = el("input", "portal-filter") as HTMLInputElement;
    aiIn.placeholder = "Describe a scope — e.g. 'reroof 12,000 sf single-ply with tapered insulation'";
    aiIn.style.cssText = "width:100%;margin:4px 0";
    const aiBtn = el("button", "file-btn") as HTMLButtonElement; aiBtn.textContent = "💲 Price this scope";
    const aiOut = el("div", "meta"); aiOut.style.marginTop = "4px";
    aiBtn.onclick = async () => {
      const q = aiIn.value.trim();
      if (!q) { toast("Describe the scope first", "error"); return; }
      aiBtn.disabled = true; aiOut.textContent = "pricing…";
      try {
        const r = await ctx.host.api.aiEstimate(pid, q);
        // AI SWITCHED OFF IS NOT AN EMPTY ESTIMATE. With no Anthropic key configured — the default
        // state — this endpoint returns `ai_enabled: false` and a `message` saying exactly how to
        // turn it on. Rendering `lines.length` regardless printed "0 line(s) — a starting point,
        // not a basis of estimate" at somebody who had simply never set a key: a confident empty
        // answer whose cause was sitting in the response and was thrown away.
        //
        // The model-progress button twenty lines below already makes this exact distinction
        // ("that is not 0% complete"), which is what marks this as a slip rather than a judgement.
        //
        // if/else rather than an early return ON PURPOSE: `aiBtn.disabled = false` runs after the
        // try/catch, not in a `finally`, so returning from inside the try would leave the button
        // permanently dead — a second defect on top of the one being fixed.
        if (!r.ai_enabled) {
          aiOut.innerHTML = `<b>AI estimating is off.</b> <span class="meta">`
            + esc(r.message ?? "Set an Anthropic API key in Settings to draft a bill of quantities from a description.")
            + `</span>`;
        } else {
        aiOut.innerHTML = `<b>${r.lines.length}</b> line(s) — a starting point, not a basis of estimate: `
          + `these carry no source, quote ref or basis date, which is exactly what the BoE ledger flags.`
          + `<ul style="margin:4px 0 0 16px">`
          + r.lines.slice(0, 12).map((l) => `<li>${esc(l.description)} — ${l.quantity} ${esc(l.unit)} @ ${cmoney(l.rate)}</li>`).join("")
          + `</ul>`;
        }
      } catch (e) { aiOut.textContent = `pricing failed: ${(e as Error).message}`; }
      aiBtn.disabled = false;
    };
    aiEst.innerHTML = `<b>Price a described scope</b> <span class="meta">plain language in, estimate lines out</span>`;
    aiEst.append(aiIn, aiBtn, aiOut);
    root.appendChild(aiEst);

    const tabs = el("div"); tabs.style.cssText = "display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap";
    const body = el("div"); root.append(tabs, body);
    const TABS: [string, string][] = [["rfi", "📝 Draft RFI"], ["scope", "📋 Draft scope"],
      ["submittal", "📄 Submittal summary"], ["sheets", "🗂 Sheet index"], ["level", "⚖️ Bid leveling"],
      ["code", "🏛️ Code check"]];
    let active = "rfi";

    const fileRow = (accept: string) => {
      const f = el("input") as HTMLInputElement; f.type = "file"; f.accept = accept;
      f.style.cssText = "display:block;margin:4px 0"; return f;
    };
    const list = (title: string, items: string[]) => {
      const w = el("div"); w.style.marginTop = "6px";
      const h = el("div", "meta"); h.innerHTML = `<b>${esc(title)}</b> (${items.length})`; w.appendChild(h);
      const ul = el("ul"); ul.style.cssText = "margin:2px 0 0 16px;font-size:12px";
      items.forEach((s) => { const li = el("li"); li.textContent = s; ul.appendChild(li); });
      if (!items.length) { const li = el("div", "meta"); li.textContent = "—"; li.style.marginLeft = "4px"; w.appendChild(li); }
      else w.appendChild(ul);
      return w;
    };

    const render = async () => {
      body.innerHTML = "";
      [...tabs.children].forEach((b, i) => b.classList.toggle("active", TABS[i]?.[0] === active));

      if (active === "level") {
        const pick = el("select", "portal-filter") as HTMLSelectElement; pick.style.cssText = "margin:4px 0";
        pick.innerHTML = `<option value="">Loading packages…</option>`;
        // SURF-2b: invite bidders to the selected package (comma-separated companies) — was backed,
        // never surfaced. Sends the ITB and reports who was invited.
        const invI = el("input", "portal-filter") as HTMLInputElement;
        invI.placeholder = "invite bidders: Acme Mech, Delta Steel…"; invI.style.cssText = "margin:4px 0;flex:1 1 220px;min-width:0";
        const invB = el("button", "tool-btn") as HTMLButtonElement; invB.textContent = "✉ Invite"; invB.dataset.cap = "edit";
        const invRow = el("div"); invRow.style.cssText = "display:flex;gap:6px;align-items:center";
        invRow.append(invI, invB);
        // SURF-4b: the vendor procurement GATE (/procurement/gate — backed, never surfaced): can this
        // vendor bid / bill right now, and exactly which compliance items block them (COI, prequal,
        // subcontract, waiver)?
        const gateI = el("input", "portal-filter") as HTMLInputElement;
        gateI.placeholder = "vendor gate: company name…"; gateI.style.cssText = "margin:4px 0;flex:1 1 220px;min-width:0";
        const gateB = el("button", "tool-btn") as HTMLButtonElement; gateB.textContent = "🚦 Check";
        const gateRow = el("div"); gateRow.style.cssText = "display:flex;gap:6px;align-items:center";
        gateRow.append(gateI, gateB);
        const out = el("div"); out.style.marginTop = "8px";
        body.append(pick, invRow, gateRow, out);
        gateB.onclick = async () => {
          const v = gateI.value.trim(); if (!v) { out.textContent = "name a vendor"; return; }
          out.textContent = "checking gate…";
          try {
            const g = await ctx.host.api.procurementGate(pid, v);
            const yn = (ok: boolean) => ok ? `<span style="color:var(--status-good)">✓</span>` : `<span style="color:var(--status-crit)">✗</span>`;
            // PREQUAL-LAPSE. This printed `bid ✓ · prequal approved` for a vendor whose approval
            // dies in ten days: `coi.expiring_soon` was computed and undeclared, and `prequal`
            // carried no date at all. A document still valid today is not a blocker, so the
            // verdict is unchanged and the WARNINGS are what was missing.
            const soon = (d: { expires: string | null; expiring_soon: boolean }) =>
              d.expiring_soon ? ` ⚠ lapses ${esc(d.expires || "")}` : "";
            out.innerHTML = `<div class="meta"><b>${esc(g.vendor)}</b> — bid ${yn(g.can_bid)} · bill ${yn(g.can_bill)}`
              + ` · COI ${esc(g.coi.status)}${g.coi.expires ? ` (exp ${esc(g.coi.expires)})` : ""}${soon(g.coi)}`
              + ` · prequal ${esc(g.prequal.status)}${g.prequal.expires ? ` (exp ${esc(g.prequal.expires)})` : ""}${soon(g.prequal)}`
              + ` · subcontract ${g.subcontract.executed ? "executed" : "not executed"}`
              + (g.waiver_on_file ? " · waiver on file" : "") + `</div>`
              + (g.bid_blockers.length ? `<div class="meta">bid blockers: ${g.bid_blockers.map(esc).join(" · ")}</div>` : "")
              + (g.bill_blockers.length ? `<div class="meta">bill blockers: ${g.bill_blockers.map(esc).join(" · ")}</div>` : "")
              + (g.bid_warnings.length ? `<div class="meta" style="color:var(--status-warn)">bid warnings (within ${g.warn_days}d): ${g.bid_warnings.map(esc).join(" · ")}</div>` : "")
              + (g.bill_warnings.length ? `<div class="meta" style="color:var(--status-warn)">bill warnings (within ${g.warn_days}d): ${g.bill_warnings.map(esc).join(" · ")}</div>` : "")
              + `<div class="meta">${esc(g.note)}</div>`;
          } catch (e) { out.textContent = `gate check failed: ${(e as Error).message}`; }
        };
        invB.onclick = async () => {
          const companies = invI.value.split(",").map((s) => s.trim()).filter(Boolean);
          if (!pick.value) { out.textContent = "choose a bid package first"; return; }
          if (!companies.length) { out.textContent = "name at least one company"; return; }
          try {
            const r = await ctx.host.api.inviteBidders(pid, pick.value, companies);
            out.textContent = `invited ${r.bidders_invited}: ${r.invited_companies.join(", ")}`;
            invI.value = "";
          } catch (e) { out.textContent = `invite failed: ${(e as Error).message}`; }
        };
        const fillPick = async () => {
          try {
            const pkgs = await ctx.host.api.moduleRecords(pid, "bid_package");
            pick.innerHTML = `<option value="">All packages (leveling summary)</option>`
              + pkgs.map((p) => `<option value="${esc(p.id)}">${esc(String(p.title || p.ref || p.id))}</option>`).join("");
          } catch { pick.innerHTML = `<option value="">No bid packages</option>`; }
        };
        await fillPick();
        void renderTradeScopes(body, ctx.host.api, pid, (url) => window.open(url, "_blank"), () => void fillPick());
        // SURF-2b: the ALL-packages leveling summary (low/high/avg/spread per package) — backed by
        // GET /bids/leveling, never surfaced. Shown by default; picking a package drills into detail.
        const summary = async () => {
          out.textContent = "leveling…";
          try {
            const s = await ctx.host.api.bidLeveling(pid);
            if (!s.packages.length) { out.textContent = "no bids yet — invite bidders above"; return; }
            out.innerHTML = `<div class="meta" style="margin-bottom:4px"><b>${s.package_count}</b> package(s) · ${s.bid_count} bid(s)</div>`
              + `<div style="overflow:auto"><table class="mini-table" style="width:100%"><thead><tr><th>Package</th><th style="text-align:right">Bids</th><th style="text-align:right">Low</th><th style="text-align:right">High</th><th style="text-align:right">Avg</th><th style="text-align:right">Spread</th></tr></thead><tbody>`
              + s.packages.map((p) => `<tr><td>${esc(p.package)}</td><td style="text-align:right">${p.bid_count}</td><td style="text-align:right">${usd(p.low)}</td><td style="text-align:right">${usd(p.high)}</td><td style="text-align:right">${usd(p.avg)}</td><td style="text-align:right">${Math.round(p.spread * 100)}%</td></tr>`).join("")
              + `</tbody></table></div>`;
            // SCOPE-GAP: does every element in the model land in a bid package? (needs a source IFC)
            //
            // SCOPE-THIN. This read `gaps` and nothing else, so the else-branch printed a green
            // tick — "Every model discipline is covered by a bid package" — over a job where every
            // covering package cited no CSI spec section at all, which the engine flags as
            // `covered_without_specs` and calls "thin, non-traceable coverage" in its own note.
            // Four states now, and a gap still outranks thin coverage.
            try {
              const g = await ctx.host.api.scopeGap(pid);
              if (g.element_count > 0) {
                const v = coverageVerdict(g);
                const verdict = v
                  ? `<div class="meta" style="color:${TONE_CSS[v.tone]}">${esc(v.text)}</div>` : "";
                const thin = thinRows(g).map((t) =>
                  `<div class="meta" style="color:${TONE_CSS.warn}">${esc(t.discipline)}: `
                  + `${t.elements} element(s) priced by ${esc(t.packages)} against no spec section`
                  // GlobalIds, never a transient viewer id — they survive a reload.
                  + (t.guids.length ? ` <span class="meta">(e.g. ${esc(t.guids.slice(0, 3).join(", "))})</span>` : "")
                  + `</div>`).join("");
                const spec = specCitationNote(g);
                const specRow = spec
                  ? `<div class="meta" style="color:${TONE_CSS.crit}">${esc(spec)}</div>` : "";
                const covRows = coveredRows(g).map((c) =>
                  `<div class="meta">${esc(c.discipline)} (${c.elements}) → ${esc(c.packages)} · `
                  + `<span style="color:${TONE_CSS[c.tone]}">${esc(c.sections)}</span></div>`).join("");
                const overNote = overScopedNote(g);
                const over = overNote
                  ? `<div class="meta">${esc(overNote)}</div>` : "";
                out.insertAdjacentHTML("beforeend",
                  `<div style="margin-top:6px;border-top:1px solid var(--line);padding-top:4px">`
                  + `<b>Model coverage</b> <span class="meta">${esc(coveredLine(g))}</span>`
                  + `${verdict}${thin}${specRow}${covRows}${over}</div>`);
              }
            } catch { /* no source IFC (409) — scope-gap needs a model; skip silently */ }
          } catch (e) { out.textContent = `leveling failed: ${(e as Error).message}`; }
        };
        pick.onchange = async () => {
          if (!pick.value) { void summary(); return; }
          out.textContent = "leveling…";
          try { renderLeveling(out, await ctx.host.api.bidLevelingDetail(pid, pick.value)); }
          catch (e) { out.textContent = `failed: ${(e as Error).message}`; }
        };
        void summary();
        return;
      }

      if (active === "sheets") {
        const hint = el("div", "meta"); hint.style.marginBottom = "4px";
        hint.textContent = "Upload a drawing set (PDF) or paste a sheet index; the sheet numbers, titles "
          + "and disciplines are extracted from the text — image-only scans need an Anthropic key.";
        const file = fileRow(".pdf,.txt");
        const ta = el("textarea", "portal-filter") as HTMLTextAreaElement;
        ta.placeholder = "Or paste a sheet index — e.g.\nA-101  First Floor Plan\nS-201  Framing Plan";
        ta.style.cssText = "width:100%;min-height:90px;margin:6px 0";
        const mk = el("label", "meta"); mk.style.cssText = "display:block;margin:4px 0";
        const cb = el("input") as HTMLInputElement; cb.type = "checkbox"; cb.style.marginRight = "6px";
        mk.append(cb, document.createTextNode(" Also create Drawing records"));
        const run = el("button", "file-btn") as HTMLButtonElement; run.textContent = "Extract sheets";
        const out = el("div"); out.style.marginTop = "8px";
        run.onclick = async () => {
          out.textContent = "extracting…";
          try {
            const r = await ctx.host.api.extractSheets(pid, { file: file.files?.[0], text: ta.value.trim() || undefined, create: cb.checked });
            out.innerHTML = "";
            const h = el("div", "meta"); h.innerHTML = `<b>${r.sheets.length} sheet(s)</b> · ${esc(r.method)}`
              + (r.created ? ` · created ${r.created.length} drawing record(s)` : "");
            out.append(h);
            if (r.sheets.length) {
              const t = el("table", "portal-table") as HTMLTableElement; t.style.cssText = "width:100%;font-size:12px;margin-top:6px";
              t.innerHTML = `<thead><tr><th scope="col" style="text-align:left">Sheet</th><th scope="col" style="text-align:left">Title</th>`
                + `<th scope="col" style="text-align:left">Discipline</th></tr></thead><tbody>`
                + r.sheets.map((s) => `<tr><td><b>${esc(s.number)}</b></td><td>${esc(s.title)}</td><td>${esc(s.discipline)}</td></tr>`).join("") + `</tbody>`;
              out.append(t);
            }
            if (r.note) { const m = el("div", "meta"); m.textContent = r.note; m.style.marginTop = "6px"; out.append(m); }
          } catch (e) { out.textContent = `failed: ${(e as Error).message}`; }
        };
        body.append(hint, file, ta, mk, run, out);
        return;
      }

      if (active === "code") {
        const ta = el("textarea", "portal-filter") as HTMLTextAreaElement;
        ta.placeholder = "Describe the project — occupancy/use, area (sf), stories, occupants…";
        ta.style.cssText = "width:100%;min-height:80px;margin:6px 0";
        const run = el("button", "file-btn") as HTMLButtonElement; run.textContent = "Check applicable codes";
        const out = el("div"); out.style.marginTop = "8px";
        run.onclick = async () => {
          if (!ta.value.trim()) { toast("Describe the project", "error"); return; }
          out.textContent = "checking…";
          try {
            const r = await ctx.host.api.codeComplianceCheck(pid, ta.value.trim());
            out.innerHTML = "";
            const d = r.detected;
            const head = el("div", "meta");
            head.textContent = "Detected: " + [d?.occupancy ? `${d.occupancy.label} (${d.occupancy.group})` : null,
              d?.area_sf ? `${d.area_sf.toLocaleString()} sf` : null, d?.stories ? `${d.stories} stories` : null]
              .filter(Boolean).join(" · ") + `  ·  ${r.source}`;
            out.append(head);
            const tbl = el("table", "portal-table") as HTMLTableElement; tbl.style.cssText = "width:100%;font-size:12px;margin-top:6px";
            tbl.innerHTML = `<thead><tr><th scope="col" style="text-align:left">Code</th><th scope="col" style="text-align:left">Section</th>`
              + `<th scope="col" style="text-align:left">Requirement</th></tr></thead><tbody>`
              + r.topics.map((t) => `<tr><td>${esc(t.code)}</td><td><b>${esc(t.section)}</b> — ${esc(t.title)}</td>`
                + `<td>${esc(t.requirement)}</td></tr>`).join("") + `</tbody>`;
            out.append(tbl);
            const note = el("div", "meta"); note.style.marginTop = "6px";
            note.textContent = r.message || "Confirm all provisions with the Authority Having Jurisdiction (AHJ).";
            out.append(note);
          } catch (e) { out.textContent = `failed: ${(e as Error).message}`; }
        };
        body.append(ta, run, out);
        return;
      }

      const wantsTrade = active === "scope";
      let tradeInp: HTMLInputElement | undefined;
      if (wantsTrade) {
        tradeInp = el("input", "portal-filter") as HTMLInputElement;
        tradeInp.placeholder = "Trade — e.g. Concrete, Electrical, HVAC"; tradeInp.style.cssText = "width:100%;margin:4px 0";
      }
      const noteInp = active === "rfi" ? el("input", "portal-filter") as HTMLInputElement : undefined;
      if (noteInp) { noteInp.placeholder = "Describe the question — e.g. beam at B4 clashes with duct per 5/S-201";
        noteInp.style.cssText = "width:100%;margin:4px 0"; }
      const file = fileRow(".pdf,.txt");
      const ta = el("textarea", "portal-filter") as HTMLTextAreaElement;
      ta.placeholder = "Or paste the spec/plan/submittal text…"; ta.style.cssText = "width:100%;min-height:100px;margin:6px 0";
      const run = el("button", "file-btn") as HTMLButtonElement;
      run.textContent = active === "rfi" ? "Draft RFI" : active === "scope" ? "Draft scope" : "Summarize submittal";
      const out = el("div"); out.style.marginTop = "8px";

      const doRun = async () => {
        const opts = { file: file.files?.[0], text: ta.value.trim() || undefined };
        out.textContent = "drafting…";
        try {
          if (active === "rfi") {
            const d = await ctx.host.api.aiDraftRfi(pid, { note: noteInp!.value.trim(), ...opts });
            renderRfiDraft(ctx, out, pid, d);
          } else if (active === "scope") {
            const d = await ctx.host.api.draftScope(pid, tradeInp!.value.trim() || "General", opts);
            out.innerHTML = "";
            // esc(): `trade` is a caller-supplied parameter echoed straight back, and `source` names
            // the uploaded document. The list items below already go through textContent — these two
            // headers were the only place raw markup could reach the DOM.
            const h = el("div", "meta"); h.innerHTML = `<b>Scope — ${esc(d.trade)}</b> · <span class="meta">${esc(d.source)}</span>`;
            out.append(h, list("Inclusions", d.inclusions || []), list("Exclusions", d.exclusions || []),
              list("Clarifications", d.clarifications || []), list("Spec sections", d.spec_sections || []));
            if (d.message) { const m = el("div", "meta"); m.textContent = d.message; m.style.marginTop = "6px"; out.append(m); }
          } else {
            const d = await ctx.host.api.draftSubmittalSummary(pid, opts);
            out.innerHTML = "";
            // esc(): title/spec_section/type are extracted from a document the user UPLOADS, so they
            // are third-party text. `summary` and `message` below already use textContent.
            const h = el("div"); h.innerHTML = `<b>${esc(d.title || "Submittal")}</b> — ${esc(d.spec_section || "")} ${esc(d.type || "")}`;
            const s = el("div"); s.style.cssText = "font-size:12px;margin:4px 0"; s.textContent = d.summary || "";
            out.append(h, s, list("Key items", d.key_items || []), list("Missing / review", d.missing_or_review || []));
            if (d.message) { const m = el("div", "meta"); m.textContent = d.message; m.style.marginTop = "6px"; out.append(m); }
          }
        } catch (e) { out.textContent = `failed: ${(e as Error).message}`; }
      };
      run.onclick = () => void doRun();
      if (tradeInp) body.append(tradeInp);
      if (noteInp) body.append(noteInp);
      body.append(file, ta, run, out);
    };
    for (const [k, label] of TABS) {
      const b = el("button", "tool-btn") as HTMLButtonElement; b.textContent = label;
      b.onclick = () => { active = k; void render(); };
      tabs.appendChild(b);
    }
    await render();
  }

  function renderRfiDraft(ctx: PanelContext, out: HTMLElement, pid: string,
      d: { subject: string; question: string; discipline: string; spec_section?: string; priority: string;
           citations?: DocCitation[]; source: string; message?: string }) {
    out.innerHTML = "";
    const el = (t: string, c = "") => { const e = document.createElement(t); if (c) e.className = c; return e; };
    const subj = el("input", "portal-filter") as HTMLInputElement; subj.value = d.subject; subj.style.cssText = "width:100%;margin:2px 0";
    const q = el("textarea", "portal-filter") as HTMLTextAreaElement; q.value = d.question; q.style.cssText = "width:100%;min-height:80px;margin:2px 0";
    const meta = el("div", "meta"); meta.style.margin = "4px 0";
    meta.textContent = `Discipline: ${d.discipline}${d.spec_section ? " · Spec " + d.spec_section : ""} · Priority ${d.priority} · ${d.source}`;
    // R31-CITE-HIGHLIGHT: the citation is a control when a source document exists behind it.
    //
    // The comment that stood here said the citation could NOT be made clickable — "there is nothing
    // to open" — and it was true when written and false by v0.3.877, which stored the PDF beside
    // the chunks and added `GET /projects/{pid}/doctext/{doc_id}/source`. A stale comment asserting
    // a blocker is worse than no comment: it tells the next reader not to attempt the thing that
    // now works, and this one sat directly on top of the code it was discouraging.
    //
    // The citation is a control (citationEl). Opening uses the in-app viewer so citeLocate can
    // box the passage from PdfDocument.textItems. A miss is a toast, never a guessed rectangle.
    const cite = el("div", "meta");
    if (d.citations?.length) {
      cite.textContent = "Source: " + d.citations.map((c) => `p.${c.page}`).join(", ");
      for (const c of d.citations) cite.appendChild(citationEl(ctx.host.api, pid, c));
    }
    const create = el("button", "file-btn") as HTMLButtonElement; create.textContent = "Create RFI";
    create.onclick = async () => {
      create.disabled = true; create.textContent = "creating…";
      try {
        await ctx.host.api.createModuleRecord(pid, "rfi", { data: {
          subject: subj.value, question: q.value, discipline: d.discipline,
          spec_section: d.spec_section || "", priority: d.priority } });
        toast("RFI created", "success"); create.textContent = "✓ Created";
      } catch (e) { toast(`Create failed: ${(e as Error).message}`, "error"); create.disabled = false; create.textContent = "Create RFI"; }
    };
    out.append(el("div", "meta").appendChild(document.createTextNode("Subject")).parentElement!, subj, q, meta, cite, create);
    if (d.message) { const m = el("div", "meta"); m.textContent = d.message; m.style.marginTop = "6px"; out.append(m); }
  }

  function renderLeveling(out: HTMLElement, r: Awaited<ReturnType<ApiClient["bidLevelingDetail"]>>) {
    out.innerHTML = "";
    const el = (t: string, c = "") => { const e = document.createElement(t); if (c) e.className = c; return e; };
    if (!r.vendors.length) { out.innerHTML = `<div class="meta">${r.message || "No bids to level."}</div>`; return; }
    const bs = r.base_stats;
    const head = el("div", "meta"); head.style.marginBottom = "6px";
    head.innerHTML = `<b>${r.package}</b> · ${r.vendors.length} bidders · low ${cmoney(bs.low ?? 0)} · median ${cmoney(bs.median ?? 0)}`
      + ` · high ${cmoney(bs.high ?? 0)} · spread ${bs.spread_pct ?? 0}%`
      + (r.outliers.length ? ` · <span style="color:var(--status-warn)">outliers: ${r.outliers.join(", ")}</span>` : "");
    out.append(head);
    // Responsiveness before price. A bidder who acknowledged no addenda has not bid the current
    // documents and one with no bond may not be able to sign — neither has anything to do with
    // being cheap, so neither can be left for a reader to notice inside a table sorted by number.
    if (r.non_responsive?.length) {
      const nr = el("div"); nr.style.cssText = "margin:4px 0;font-size:12px;color:var(--status-warn)";
      nr.textContent = "⛔ Not responsive — resolve before comparing price: "
        + r.non_responsive.map((x) => `${x.bidder} (${x.issues.join(", ")})`).join(" · ");
      out.append(nr);
    }
    if (r.recommendation) {
      const rec = el("div"); rec.style.cssText = "margin:4px 0;font-size:12px";
      rec.innerHTML = `<b>Recommend:</b> ${r.recommendation.apparent_low} @ ${cmoney(r.recommendation.base)} — `
        + `<span style="color:${r.recommendation.missing_scope.length ? "var(--status-warn)" : "var(--status-good)"}">${r.recommendation.note}</span>`;
      out.append(rec);
    }
    // scope matrix
    const tbl = el("table", "portal-table") as HTMLTableElement; tbl.style.cssText = "width:100%;font-size:11px;margin-top:6px";
    const thead = `<tr><th scope="col" style="text-align:left">Scope item</th>${r.vendors.map((v) => `<th scope="col">${esc(v)}</th>`).join("")}</tr>`;
    const rows = r.scope_rows.map((row) => {
      const cells = r.vendors.map((v) => {
        const inc = row.included_by.includes(v); const exc = row.excluded_by.includes(v);
        const mark = inc ? "✓" : exc ? "✗" : "–";
        const col = inc ? "var(--status-good)" : exc ? "var(--status-crit)" : "var(--muted)";
        return `<td style="text-align:center;color:${col}">${mark}</td>`;
      }).join("");
      const bg = row.gap ? ' style="background:var(--status-warn-bg,#3a2a0022)"' : "";
      return `<tr${bg}><td>${esc(row.item)}${row.gap ? ' <span title="scope gap">⚠️</span>' : ""}</td>${cells}</tr>`;
    }).join("");
    tbl.innerHTML = `<thead>${thead}</thead><tbody>${rows}</tbody>`;
    out.append(tbl);
    if (r.gaps.length) { const g = el("div", "meta"); g.style.marginTop = "6px";
      g.textContent = `⚠️ ${r.gaps.length} scope gap(s) — items some bidders carry that others don't. Level these before award.`;
      out.append(g); }
  }

  function renderContractFindings(ctx: PanelContext, out: HTMLElement, r: { findings: { clause: string; severity: string; category: string;
      rationale: string; suggested_action: string; snippet: string }[]; counts: Record<string, number>; source: string; message?: string }, pid: string) {
    out.innerHTML = "";
    const head = document.createElement("div"); head.className = "meta"; head.style.marginBottom = "6px";
    head.innerHTML = `<b>${r.findings.length}</b> flagged`
      + ` · <span style="color:${SEV_TONE.high}">${r.counts.high || 0} high</span>`
      + ` · <span style="color:${SEV_TONE.medium}">${r.counts.medium || 0} med</span>`
      + ` · <span style="color:${SEV_TONE.low}">${r.counts.low || 0} low</span>`
      + `  <span class="badge">${r.source === "claude" ? "AI" : "rules"}</span>`;
    out.appendChild(head);
    if (r.message) { const m = document.createElement("div"); m.className = "meta"; m.textContent = r.message; out.appendChild(m); }
    for (const f of r.findings) {
      const tone = SEV_TONE[f.severity] || "var(--muted)";
      const card = document.createElement("div"); card.className = "dash-card"; card.style.cssText = `border-left:3px solid ${tone};margin:6px 0`;
      card.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center">`
        + `<b>${esc(f.clause)}</b><span class="ball-badge" style="background:${tone}22;color:${tone};border-color:${tone}">${esc(f.severity)}</span></div>`
        + `<div class="meta" style="margin:3px 0">${esc(f.rationale)}</div>`
        + `<div style="font-size:12px"><b>Suggested:</b> ${esc(f.suggested_action)}</div>`
        + (f.snippet ? `<div class="meta" style="font-style:italic;margin-top:3px">“${esc(f.snippet)}”</div>` : "");
      const actions = document.createElement("div"); actions.style.cssText = "display:flex;gap:6px;margin-top:6px";
      const add = document.createElement("button"); add.className = "tool-btn"; add.textContent = "＋ Add to Risk Register";
      add.onclick = async () => {
        const sev = f.severity === "high" ? "High" : f.severity === "medium" ? "Medium" : "Low";
        try {
          await ctx.host.api.createModuleRecord(pid, "risk", { data: {
            title: `${f.category}: ${f.clause}`, category: "Other", probability: sev, impact: sev,
            response_strategy: "Mitigate", mitigation: f.suggested_action, trigger: f.snippet } });
          add.textContent = "✓ Added"; add.disabled = true; toast("Added to Risk Register", "success");
        } catch (e) { toast(`Add failed: ${(e as Error).message}`, "error"); }
      };
      actions.appendChild(add); card.appendChild(actions); out.appendChild(card);
    }

    // WHAT THE PLAYBOOK SAYS ABOUT THESE FINDINGS. `reviewContractClauses` takes the findings just
    // produced and returns the standard position and fallback for each clause — the difference
    // between "this clause is unusual" and "here is what we normally accept instead", which is the
    // half a negotiator needs. Runs on the findings already on screen rather than re-reviewing, so
    // it cannot disagree with the list above it.
    if (r.findings.length) {
      const pb = document.createElement("button"); pb.className = "file-btn";
      pb.textContent = "📕 Playbook positions";
      pb.title = "Standard position and fallback for each flagged clause";
      // CLAUSE-DARK: the contract type was HARDCODED `"subcontract"`, while the playbook is keyed by
      // whatever type names the firm writes. So a firm whose standard is stored under "trade
      // contract" or "design services" got `no_playbook` with a playbook sitting right there, and
      // the reason named a type it had never used. The types come from the store now, which is also
      // the only way this screen can offer them before a refusal lists them.
      const typeSel = document.createElement("select"); typeSel.className = "portal-filter";
      typeSel.style.cssText = "font-size:12px;margin-right:6px";
      typeSel.title = "Which contract type's standard to score this reading against";
      const setTypes = (names: readonly string[]) => {
        typeSel.innerHTML = "";
        for (const t of names) {
          const o = document.createElement("option"); o.value = t; o.textContent = t;
          typeSel.appendChild(o);
        }
        // `select.value`, never `option.selected` — see the note in panels/clausePlaybook.ts. An
        // unknown value is ignored by the setter, so a project with no "subcontract" type keeps the
        // first option rather than silently selecting nothing.
        if (names.includes("subcontract")) typeSel.value = "subcontract";
        // NOT hidden when empty, and not silently defaulted either: an absent playbook is the
        // state the user has to be told about, and the button below says what to do.
        typeSel.disabled = names.length === 0;
        if (!names.length) {
          const o = document.createElement("option");
          o.textContent = "no playbook stored"; typeSel.appendChild(o);
        }
      };
      setTypes([]);
      void ctx.host.api.clausePlaybook(pid)
        .then((w) => setTypes(Object.keys(w.playbook ?? {}).sort()))
        .catch(() => undefined);     // the button's own refusal path reports it; this is a prefill
      const pbOut = document.createElement("div"); pbOut.className = "meta"; pbOut.style.marginTop = "4px";
      pb.onclick = async () => {
        pb.disabled = true; pbOut.textContent = "reading the playbook…";
        try {
          const ctype = typeSel.disabled ? "subcontract" : (typeSel.value || "subcontract");
          const cp = await ctx.host.api.reviewContractClauses(pid, ctype, r.findings);
          const rows = (cp.clauses ?? []).map((c: Record<string, unknown>) =>
            `<li><b>${esc(String(c.clause ?? c.category ?? ""))}</b> — ${esc(String(c.our_position ?? c.position ?? "no stated position"))}`
            + (c.fallback ? ` <span class="meta">fallback: ${esc(String(c.fallback))}</span>` : "") + `</li>`);
          // "NO PLAYBOOK STORED" AND "THE PLAYBOOK IS SILENT" ARE DIFFERENT ANSWERS, and only one
          // of them is about the firm's contract standard. When no playbook exists the server
          // returns verdict "no_playbook" with a `reason` naming the contract type and no
          // `clauses` key at all - and this rendered the "gap in the playbook" sentence, telling a
          // negotiator that the standard was consulted and had no position on indemnity. It was
          // never consulted. The response carried the cause and the UI discarded it.
          const verdict = String((cp as Record<string, unknown>).verdict ?? "");
          if (verdict === "no_playbook") {
            // CLAUSE-DARK: the sentence now names where to fix it. This refusal was unanswerable
            // for the whole life of the feature — nothing in the product could store a playbook —
            // so a reader was told to do something with no door to it anywhere.
            pbOut.innerHTML = `<b>No clause playbook is stored for this contract type.</b> <span class="meta">${esc(String((cp as Record<string, unknown>).reason ?? ""))} — this is not the playbook agreeing with the contract; there is nothing to compare against yet. Write the standard on the <b>📕 Clause playbook</b> tab, then run this again.</span>`;
          } else {
            pbOut.innerHTML = rows.length
              ? `<ul style="margin:4px 0 0 16px">${rows.join("")}</ul>`
              : "The playbook has no stated position for these clauses — which is a gap in the playbook, not agreement with the contract.";
          }
        } catch (e) { pbOut.textContent = `playbook unavailable: ${(e as Error).message}`; }
        pb.disabled = false;
      };
      const wrap = document.createElement("div"); wrap.style.marginTop = "8px";
      const bar = document.createElement("div");
      bar.style.cssText = "display:flex;gap:6px;align-items:center;flex-wrap:wrap";
      bar.append(typeSel, pb);
      wrap.append(bar, pbOut); out.appendChild(wrap);
    }
  }

  function renderScopeGaps(out: HTMLElement, r: { gaps: { marker: string; note: string; snippet: string }[]; source: string; message?: string }) {
    out.innerHTML = "";
    const head = document.createElement("div"); head.className = "meta"; head.style.marginBottom = "6px";
    head.innerHTML = `<b>${r.gaps.length}</b> scope-gap marker${r.gaps.length === 1 ? "" : "s"} <span class="badge">${r.source === "claude" ? "AI" : "rules"}</span>`;
    out.appendChild(head);
    if (r.message) { const m = document.createElement("div"); m.className = "meta"; m.textContent = r.message; out.appendChild(m); }
    for (const g of r.gaps) {
      const card = document.createElement("div"); card.className = "dash-card"; card.style.margin = "6px 0";
      card.innerHTML = `<b>${esc(g.marker)}</b><div class="meta" style="margin:2px 0">${esc(g.note)}</div>`
        + (g.snippet ? `<div class="meta" style="font-style:italic">“${esc(g.snippet)}”</div>` : "");
      out.appendChild(card);
    }
  }

  function renderDocAnswer(api: ApiClient, pid: string, out: HTMLElement,
      r: { answer: string; citations: DocCitation[]; source: string; message?: string }) {
    out.innerHTML = "";
    const ans = document.createElement("div"); ans.className = "dash-card"; ans.style.margin = "6px 0";
    ans.innerHTML = `<div>${esc(r.answer || r.message || "No answer.")}</div>`
      + `<div class="meta" style="margin-top:4px"><span class="badge">${r.source === "claude" ? "AI" : "extract"}</span></div>`;
    out.appendChild(ans);
    // Same control as the RFI draft's citations — see `citationEl`. This renderer previously built
    // its own markup with `innerHTML`, which is why the two drifted apart in the first place.
    for (const c of r.citations) out.appendChild(citationEl(api, pid, c));
  }

import type { LiveStatus, LiveStream, ModuleDef } from "../../api/client";
import { groupedBar, usd } from "../../ui/charts";
import { liveDisplay } from "../../ui/liveState";
import { escapeHtml as esc, toast } from "../../ui/feedback";
import { confirmModal } from "../../ui/modal";
import type { PanelContext } from "../panelContext";
import { cpmLine, cpmSeverity, issuesLine, noDates } from "./cpmRead";
import { renderScheduleBrief } from "./scheduleBrief";
import { renderEotClaim } from "./eotClaimPanel";
import { renderScheduleMethods } from "./scheduleMethods";
import { flattenLookahead, mondayUtc, renderWeeklyGantt } from "./weeklyGantt";

/**
 * Unified GC schedule visuals — one relational schedule drives all of it: the Last Planner pull-plan
 * board (make-ready, PPC, live collaboration + presence), lookahead, milestones, CPM critical path,
 * earned value, baseline/variance, and the Gantt + Line-of-Balance SVGs. Extracted from portal.ts.
 *
 * R36-ROOM-BRIEFS (Schedule): the superintendent's three answers land first — today's lookahead,
 * blockers, yesterday's variance. Spec and render live in `scheduleBrief.ts`. The tools below
 * remain; they are no longer the first thing the room is.
 */
// M3 live-board resources of the CURRENT render. The panel has no dispose hook, so each re-render
// closes its predecessor's SSE stream + presence timer synchronously — rapid Schedule↔Home toggling
// must replace the live subscription, never stack them (the 20s heartbeat probe alone left a window).
// `retry()` as well as `close()`: the live indicator's *Try again* resumes a refused stream through
// this handle, and typing it as `{ close(): void }` is what made the refusal unanswerable.
let livePull: LiveStream | null = null;
let livePullTimer = 0;

export async function renderScheduleViews(ctx: PanelContext, m: ModuleDef) {
  const pid = ctx.host.projectId()!;
  livePull?.close(); livePull = null;
  if (livePullTimer) { window.clearInterval(livePullTimer); livePullTimer = 0; }
  ctx.root.innerHTML = "";
  ctx.root.appendChild(ctx.bar("Schedule", () => { ctx.activeKey = null; void ctx.renderHome(); ctx.buildNav(); }));
  ctx.root.appendChild(await renderScheduleBrief(ctx));
  const weekCard = document.createElement("div");
  ctx.root.appendChild(weekCard);
  void ctx.host.api.scheduleLookahead(pid, 1).then((la) => {
    weekCard.replaceWith(renderWeeklyGantt(
      flattenLookahead(la.weeks_detail),
      mondayUtc(new Date()),
    ));
  }).catch(() => {
    weekCard.replaceWith(renderWeeklyGantt([], mondayUtc(new Date())));
  });
  const intro = document.createElement("div"); intro.style.cssText = "display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin:2px 0 8px";
  const listBtn = document.createElement("button"); listBtn.className = "tool-btn"; listBtn.textContent = "✎ Activities (list)";
  listBtn.title = "Open the activity list to add / edit / import tasks";
  listBtn.onclick = () => { ctx.activeKey = "schedule_activity"; void ctx.openModule(m); ctx.buildNav(); };
  // SURF-1: P6/MSP import + predictive alerts + earned-schedule were backed but had no surface.
  const xerLabel = document.createElement("label"); xerLabel.className = "tool-btn";
  xerLabel.style.cssText = "cursor:pointer"; xerLabel.textContent = "⇪ Import P6/MSP (.xer/.xml)";
  xerLabel.title = "Import a Primavera P6 (.xer) or MS-Project (.xml/PMXML) export — tasks become editable activities with real calendar dates";
  const xerInput = document.createElement("input"); xerInput.type = "file"; xerInput.accept = ".xer,.xml"; xerInput.style.display = "none";
  xerLabel.appendChild(xerInput);
  xerInput.onchange = async () => {
    const f = xerInput.files?.[0]; if (!f) return;
    xerLabel.textContent = "⏳ Importing…";
    try {
      const r = await ctx.host.api.importXer(pid, f);
      toast(`Imported ${r.count} activities${r.start ? ` (${r.start} → ${r.finish})` : ""}`, "success");
      void renderScheduleViews(ctx, m);   // re-render the CPM/Gantt off the imported schedule
    } catch (e) { toast(`P6/MSP import failed: ${(e as Error).message}`, "error"); xerLabel.textContent = "⇪ Import P6/MSP (.xer/.xml)"; }
    finally { xerInput.value = ""; }
  };
  // The undo for the import above. It existed server-side with no way to reach it, so a bad import
  // could only be unwound by deleting activities by hand — which is also how somebody deletes the
  // hand-entered ones by mistake. Scoped precisely: the route removes only the records THIS import
  // created, via its code→id index, and leaves hand-entered activities alone. The confirm says so,
  // because "clear the imported schedule" is otherwise indistinguishable from "clear the schedule".
  const xerClearBtn = document.createElement("button");
  xerClearBtn.className = "tool-btn"; xerClearBtn.dataset.cap = "edit";
  xerClearBtn.textContent = "⌫ Clear import";
  xerClearBtn.title = "Remove the activities created by the last P6/MSP import — hand-entered activities are untouched";
  xerClearBtn.onclick = async () => {
    if (!(await confirmModal(
      "Remove the activities created by the last P6/MSP import? Hand-entered activities are NOT affected. "
      + "Re-import the file to restore them.", ""))) return;
    try {
      // The route's `cleared` is true unconditionally — it reports success whether its code→id index
      // named 412 activities or did not exist. So this said "cleared" identically after undoing an
      // import and after doing nothing at all, and the reload that follows looks the same either
      // way. `removed_activities` is the only key that tells them apart; say which one happened.
      const r = await ctx.host.api.clearXer(pid);
      // THREE outcomes, not two. A server too old to send the count leaves it undefined, and
      // reporting that as "nothing to clear" would invent the very false negative this fix exists
      // to remove — swapping one collapsed pair for another. Unknown falls back to the old wording.
      const n = r.removed_activities;
      if (typeof n !== "number") toast("imported schedule cleared", "success");
      else if (n > 0) toast(`imported schedule cleared — ${n} imported activit${n === 1 ? "y" : "ies"} removed`, "success");
      else toast("nothing to clear — no P6/MSP import is on record for this project", "info");
      void renderScheduleViews(ctx, m);
    } catch (e) { toast(`clear failed: ${(e as Error).message}`, "error"); }
  };

  const alertBtn = document.createElement("button"); alertBtn.className = "tool-btn"; alertBtn.textContent = "🔔 Alerts";
  alertBtn.title = "Predictive schedule alerts: overdue, late-start, at-risk predecessor, SPI, procurement";
  const esBtn = document.createElement("button"); esBtn.className = "tool-btn"; esBtn.textContent = "⏱ Earned schedule";
  esBtn.title = "Earned Schedule (time-based EVM): ES, SV(t), SPI(t), forecast finish";
  const baseBtn = document.createElement("button"); baseBtn.className = "tool-btn"; baseBtn.textContent = "📌 Baselines";
  baseBtn.title = "Named schedule baselines: capture GMP/Recovery/etc. and measure slip against any of them";
  const lvlBtn = document.createElement("button"); lvlBtn.className = "tool-btn"; lvlBtn.dataset.cap = "edit";
  lvlBtn.textContent = "⚖ Level"; lvlBtn.title = "Apply one resource-leveling round: shift over-allocated work forward WITHIN its CPM float (the finish never moves)";
  lvlBtn.onclick = async () => {
    const capS = prompt("Availability cap (crew units) to level against:", "10");
    if (capS == null) return;
    const cap = Number(capS);
    if (!Number.isFinite(cap) || cap <= 0) { toast("cap must be a positive number", "error"); return; }
    if (!(await confirmModal(`Apply one leveling round vs cap ${cap}? Over-allocated activities WITH float shift forward (week-granular, finish never moves). This edits schedule dates.`, ""))) return;
    try {
      const r = await ctx.host.api.applyResourceLevel(pid, cap);
      toast(r.moved
        ? `leveled: ${r.moved} activity(ies) shifted · peak ${r.peak_before.units} → ${r.peak_after.units} · over-allocated weeks ${r.over_weeks_before} → ${r.over_weeks_after}`
        : "nothing to level — no over-allocated work with float", r.moved ? "success" : "info");
      if (r.moved) void renderScheduleViews(ctx, m);   // dates changed → re-render CPM/Gantt
    } catch (e) { toast(`leveling failed: ${(e as Error).message}`, "error"); }
  };
  // SCHED-P6 export — the live schedule (imported + hand-entered, with GC edits) back out to the
  // scheduler's tool, keyed by the P6 activity code so their re-import matches by code (round-trip).
  const xerOut = document.createElement("button"); xerOut.className = "tool-btn"; xerOut.textContent = "⤓ Export .xer";
  xerOut.title = "Export the live schedule as a Primavera P6 .xer (round-trips: re-import matches by activity code)";
  const mspOut = document.createElement("button"); mspOut.className = "tool-btn"; mspOut.textContent = "⤓ Export MSP .xml";
  mspOut.title = "Export the live schedule as MS-Project XML (MSPDI) for Microsoft Project";
  const doExport = (fmt: "xer" | "msp") => async () => {
    try { await ctx.host.api.exportSchedule(pid, fmt); toast(`Exported the schedule as ${fmt === "msp" ? "MS-Project XML" : "P6 .xer"}`, "success"); }
    catch (e) { toast(`Export failed: ${(e as Error).message}`, "error"); }
  };
  xerOut.onclick = doExport("xer"); mspOut.onclick = doExport("msp");
  const note = document.createElement("span"); note.className = "meta";
  note.innerHTML = "One relational schedule — these views + the 3D <b>4D sequence</b> (Model → ⏱ 4D) share the same activities.";
  // SCHED-STATUS-DARK — "what is late, as of a data date". The route had no caller, and the engine
  // is careful in four ways a status card would flatten (see `scheduleStatusReading.ts`).
  //
  // THE DATE IS AN INPUT, not an assumption. It is prefilled with today as a convenience and is
  // visible and editable, which is the engine's actual rule — *the as-of line is chosen, not
  // assumed* — and it is what lets a reader run the same schedule against last month's line.
  const ddIn = document.createElement("input");
  ddIn.type = "date"; ddIn.className = "portal-filter"; ddIn.title = "Data date — the 'as of' line everything remaining is measured from (P6's term)";
  ddIn.setAttribute("aria-label", "Data date"); ddIn.style.cssText = "margin:2px 4px 2px 0";
  ddIn.value = new Date().toISOString().slice(0, 10);
  const statusBtn = document.createElement("button");
  statusBtn.className = "mini-btn on"; statusBtn.textContent = "⏳ What is late";
  statusBtn.title = "Late to start, overdue and forecast slip as of the data date — three different questions, reported separately";
  intro.append(listBtn, xerLabel, xerClearBtn, xerOut, mspOut, alertBtn, esBtn, baseBtn, lvlBtn, ddIn, statusBtn, note);
  ctx.root.appendChild(intro);

  // R45 — the four scheduling methods the vendored engine brought, each behind its own button rather
  // than run on render: three of them walk the whole activity set, and a panel that fires four
  // full-schedule computations every time somebody opens it is a panel people learn to avoid.
  ctx.root.appendChild(renderScheduleMethods(ctx));
  // R40-EOT lands in a slot appended SYNCHRONOUSLY, and the late write is dropped when that slot is
  // no longer in the document. The panel asks the engine for its own method taxonomy before it can
  // draw, so there is a real window in which the reader navigates away and `ctx.root` belongs to a
  // different screen — appending straight onto `root` in a late `.then` puts this card into whatever
  // replaced it. That is the same defect review found in aiReadiness on PR #527, and repeating it
  // here would be the second instance rather than a new one.
  const eotSlot = document.createElement("div");
  ctx.root.appendChild(eotSlot);
  void renderEotClaim(ctx)
    .then((el) => { if (eotSlot.isConnected) eotSlot.appendChild(el); })
    .catch(() => {});

  // NOTICE-CLOCK-DARK — the contractual notice register, beside the EOT claim for the reason the
  // claim exists: late notice is what bars it. `notice_clock`, its clause library and its letter
  // drafter all shipped and no screen reached any of them — two of the three routes sat in
  // `services/api/test_route_reachability.py`'s uncalled list and the third in a different one, so
  // each part of one capability read as somebody else's gap.
  //
  // A BUTTON, not a card that fetches on render: the register walks the whole field record, and the
  // comment above this block already says a panel that fires several full computations when
  // somebody opens it is a panel people learn to avoid.
  const noticeCard = document.createElement("div");
  noticeCard.className = "dash-card"; noticeCard.style.margin = "0 0 8px";
  noticeCard.innerHTML = `<div><b>⏱ Notice clock</b></div>`
    + `<div class="meta" style="margin-top:2px">Events in the field record that the contract `
    + `requires notice of, and the days left under the adopted contract family. Late notice is what `
    + `bars the claim above.</div>`;
  const noticeBtn = document.createElement("button");
  noticeBtn.className = "mini-btn on"; noticeBtn.textContent = "Open";
  noticeBtn.style.marginTop = "6px";
  noticeBtn.onclick = () => void (async () => {
    await (await import("./noticeClock")).renderNoticeClock(ctx);
  })();
  noticeCard.appendChild(noticeBtn);
  ctx.root.appendChild(noticeCard);

  // CV-BRIDGE-DARK — the site-photo progress bridge, which writes to the activities this panel
  // shows. Three of its routes were frozen as unreachable and only ONE of them wanted a screen:
  // `…/ingest` and `…/ingest-batch` are inbound doors a vision vendor's service calls, so a
  // browser caller for them would be the wrong thing to build. `…/status` is the operator's half —
  // *is this wired up, and what do I hand my vendor?* — and nothing asked it.
  //
  // A SLOT appended synchronously, then a late write guarded by `isConnected`, for the reason the
  // EOT block above states: `ctx.root` belongs to whichever panel rendered last.
  const cvSlot = document.createElement("div");
  ctx.root.appendChild(cvSlot);
  void (async () => {
    const { renderCvBridge } = await import("./cvBridge");
    await renderCvBridge(ctx, cvSlot, pid);
  })().catch(() => {});

  // PHOTO-PIN — the same place at two dates. It sits beside the CV bridge because both read the
  // site-photo stream: the bridge turns a photo into a percent, this turns two photos into a
  // before/after. The pinning half of PHOTO-PIN was already shipped (the `photo` module declares
  // `"pinnable": true`), so what this adds is the COMPARE, which nothing rendered.
  const photoSlot = document.createElement("div");
  ctx.root.appendChild(photoSlot);
  void (async () => {
    const { renderPhotoTimeline } = await import("./photoTimeline");
    await renderPhotoTimeline(ctx, photoSlot, pid);
  })().catch(() => {});

  // a collapsible drawer the alerts / earned-schedule buttons fill on demand (kept out of the way)
  const interopDrawer = document.createElement("div"); interopDrawer.style.cssText = "display:none;margin:0 0 8px";
  ctx.root.appendChild(interopDrawer);
  const showDrawer = (html: string) => { interopDrawer.innerHTML = html; interopDrawer.style.display = ""; };
  alertBtn.onclick = async () => {
    showDrawer(`<div class="dash-card"><div class="meta">Collecting alerts…</div></div>`);
    try {
      const a = await ctx.host.api.scheduleAlerts(pid);
      const dot: Record<string, string> = { high: "⛔", medium: "⚠️", low: "•" };
      const rows = a.alerts.length
        ? a.alerts.map((al) => `<div class="meta" style="margin:2px 0">${dot[al.level] ?? "•"} <b>${esc(al.title)}</b> — ${esc(al.detail)}${al.ref ? ` <span style="opacity:.6">[${esc(al.ref)}]</span>` : ""}</div>`).join("")
        : `<div class="meta">🟢 No schedule alerts.</div>`;
      showDrawer(`<div class="dash-card"><div class="section-title">🔔 Schedule alerts · ${a.counts.high} high · ${a.counts.medium} medium · ${a.counts.low} low</div>${rows}</div>`);
    } catch (e) { showDrawer(`<div class="dash-card"><div class="meta">Alerts unavailable: ${esc((e as Error).message)}</div></div>`); }
  };
  statusBtn.onclick = async () => {
    showDrawer(`<div class="dash-card"><div class="meta">Reading the schedule…</div></div>`);
    try {
      const m = await import("./scheduleStatusReading");
      const r = await ctx.host.api.scheduleStatus(pid, ddIn.value || undefined);
      const read = m.statusReading(r);
      const col = read.tone === "bad" ? "var(--status-crit)" : read.tone === "warn" ? "var(--status-warn)"
        : read.tone === "unknown" ? "var(--muted)" : "var(--status-good)";
      const list = (title: string, refs: string[], claim = false) => {
        const rows = m.rowsFor(r, refs);
        if (!rows.length) return "";
        return `<div class="meta" style="margin-top:6px"><b>${esc(title)}</b>${claim ? " <span style=\"opacity:.7\">(the crew's claim, not a measurement)</span>" : ""}</div>`
          + rows.map((a) => {
            const c = m.slipCells(a);
            return `<div class="meta" style="margin:1px 0">${esc(a.ref)} — ${esc(a.detail)}`
              + (a.days_overdue != null ? ` · <b>${a.days_overdue}d overdue</b>` : "")
              + (a.days_late_to_start != null ? ` · <b>${a.days_late_to_start}d late to start</b>` : "")
              + ` · actual slip ${esc(c.actual)} · forecast ${esc(c.forecast)}</div>`;
          }).join("");
      };
      const ignored = m.futureActualRows(r);
      showDrawer(`<div class="dash-card"><div class="section-title">⏳ Schedule status</div>`
        + `<div class="meta" style="color:${col}">${esc(read.text)}</div>`
        // OVERDUE and LATE TO START are two lists, never one. They answer different questions and
        // an activity can be in both, so a combined list would also double-count.
        + list("Overdue (past planned finish, not complete)", r.overdue)
        + list("Late to start (should have begun, has not)", r.late_to_start)
        + list("Forecast to slip", r.forecast_slipping, true)
        + (ignored.length
          ? `<div class="meta" style="margin-top:6px">${ignored.length} activity(s) had an actual date AFTER the data date, which was disregarded: ${esc(ignored.map((a) => a.ref).join(", "))}</div>`
          : "")
        + `<div class="meta" style="margin-top:6px;opacity:.7">${esc(r.note)}</div></div>`);
    } catch (e) { showDrawer(`<div class="dash-card"><div class="meta">Status unavailable: ${esc((e as Error).message)}</div></div>`); }
  };
  esBtn.onclick = async () => {
    showDrawer(`<div class="dash-card"><div class="meta">Computing earned schedule…</div></div>`);
    try {
      const es = await ctx.host.api.earnedSchedule(pid);
      const spit = es.spi_t == null ? "—" : es.spi_t.toFixed(2);
      const col = es.spi_t == null ? "var(--muted)" : es.spi_t < 1 ? "var(--status-crit)" : "var(--status-good)";
      showDrawer(`<div class="dash-card"><div class="section-title">⏱ Earned Schedule</div>`
        + `<div class="meta">SPI(t) <b style="color:${col}">${spit}</b>`
        + ` · SV(t) ${es.sv_t_periods.toFixed(1)} periods`
        + (es.forecast_finish ? ` · forecast finish <b>${esc(es.forecast_finish)}</b>` : "")
        + (es.note ? `<br><span style="opacity:.7">${esc(es.note)}</span>` : "") + `</div></div>`);
    } catch (e) { showDrawer(`<div class="dash-card"><div class="meta">Earned schedule unavailable: ${esc((e as Error).message)}</div></div>`); }
  };
  const drawBaselines = async () => {
    showDrawer(`<div class="dash-card"><div class="meta">Loading baselines…</div></div>`);
    let list;
    try { list = (await ctx.host.api.scheduleBaselines(pid)).baselines; }
    catch (e) { showDrawer(`<div class="dash-card"><div class="meta">Baselines unavailable: ${esc((e as Error).message)}</div></div>`); return; }
    const card = document.createElement("div"); card.className = "dash-card";
    card.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "📌 Named baselines" }));
    const form = document.createElement("div"); form.style.cssText = "display:flex;gap:6px;margin:4px 0;flex-wrap:wrap";
    const nameI = document.createElement("input"); nameI.className = "portal-filter"; nameI.placeholder = "name (e.g. GMP)"; nameI.style.cssText = "flex:1 1 140px;font-size:12px";
    const cap = document.createElement("button"); cap.className = "mini-btn on"; cap.textContent = "＋ Capture now";
    cap.onclick = async () => { try { await ctx.host.api.captureBaseline(pid, nameI.value.trim()); toast("baseline captured", "success"); void drawBaselines(); } catch (e) { toast((e as Error).message, "error"); } };
    form.append(nameI, cap); card.appendChild(form);
    if (!list.length) card.appendChild(Object.assign(document.createElement("div"), { className: "meta", textContent: "No baselines yet — capture one to track slip against it." }));
    const varBox = document.createElement("div"); varBox.className = "meta"; varBox.style.marginTop = "4px";
    for (const b of list) {
      const row = document.createElement("div"); row.style.cssText = "display:flex;gap:6px;align-items:center;margin:2px 0";
      const link = document.createElement("a"); link.href = "#";
      // `has_logic === false` marks a baseline captured before v0.3.961: dates but no predecessors,
      // so delay attribution refuses it. Said here rather than left to the refusal, because the
      // remedy is "capture a new one" and that is a thing to know BEFORE picking a baseline.
      const noLogic = b.has_logic === false
        ? ` · <span style="opacity:.6" title="captured before logic was frozen into baselines — `
          + `variance works, delay attribution needs a newer one">dates only</span>` : "";
      link.innerHTML = `<b>${esc(b.name)}</b> <span style="opacity:.6">${esc(b.captured_at)} · ${b.count} acts</span>${noLogic}`;
      link.onclick = async (e) => {
        e.preventDefault();
        try { const v = await ctx.host.api.baselineVariance(pid, b.id); const s = v.summary;
          varBox.innerHTML = `vs <b>${esc(b.name)}</b>: ${s.slipped} slipped · ${s.improved} improved · ${s.on_baseline} on-baseline · ${s.added} added · ${s.removed} removed · max slip <b>${s.max_slip_days}d</b>`;
        } catch (err) { varBox.textContent = (err as Error).message; }
      };
      const del = document.createElement("button"); del.className = "selset-del"; del.textContent = "✕";
      del.onclick = async () => { try { await ctx.host.api.deleteBaseline(pid, b.id); void drawBaselines(); } catch (e) { toast((e as Error).message, "error"); } };
      row.append(link, del); card.appendChild(row);
    }
    card.appendChild(varBox);
    interopDrawer.replaceChildren(card); interopDrawer.style.display = "";
  };
  baseBtn.onclick = () => void drawBaselines();

  // --- Pull planning (Last Planner phase board) — trade swimlanes × weeks, make-ready, PPC -------
  const ppCard = document.createElement("div"); ppCard.className = "dash-card"; ppCard.style.marginBottom = "10px";
  const ppHead = document.createElement("div"); ppHead.className = "section-title";
  ppHead.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap";
  ppHead.append(Object.assign(document.createElement("span"), { textContent: "🧲 Pull Planning (Last Planner)" }));
  const ppRight = document.createElement("div"); ppRight.style.cssText = "display:flex;gap:6px;align-items:center";
  const msSel = document.createElement("select"); msSel.className = "sb-sel";
  const editBtn = document.createElement("button"); editBtn.className = "tool-btn"; editBtn.textContent = "✎ Sticky notes";
  editBtn.title = "Add / edit pull-plan tasks (every trade edits its own)";
  editBtn.onclick = () => { const pm = ctx.mods.find((x) => x.key === "pull_plan_task"); if (pm) { ctx.activeKey = "pull_plan_task"; void ctx.openModule(pm); ctx.buildNav(); } };
  const pdfBtn = document.createElement("a"); pdfBtn.className = "tool-btn"; pdfBtn.textContent = "⬇ PDF"; pdfBtn.target = "_blank"; pdfBtn.rel = "noopener";
  const anBtn = document.createElement("button"); anBtn.className = "tool-btn"; anBtn.textContent = "📊 Analytics";
  anBtn.title = "Reliability metrics: Tasks-Made-Ready, perfect hand-offs, PPC trend, variance reasons";
  ppRight.append(msSel, editBtn, anBtn, pdfBtn); ppHead.append(ppRight); ppCard.appendChild(ppHead);
  const ppBody = document.createElement("div"); ppBody.innerHTML = `<div class="meta">loading…</div>`; ppCard.appendChild(ppBody);
  const ppAnalytics = document.createElement("div"); ppAnalytics.style.display = "none"; ppCard.appendChild(ppAnalytics);
  ctx.root.appendChild(ppCard);

  // --- RISK-BOARD: one register unifying every computed risk signal (deep-linked) -----------------
  const rbCard = document.createElement("div"); rbCard.className = "dash-card"; rbCard.style.marginBottom = "10px";
  rbCard.innerHTML = `<div class="section-title">🚨 Risk board</div>`;
  const rbBody = document.createElement("div"); rbBody.innerHTML = `<div class="meta">Collecting signals…</div>`;
  rbCard.appendChild(rbBody); ctx.root.appendChild(rbCard);
  void ctx.host.api.riskBoard(pid).then((rb) => {
    const bandCol = rb.band === "critical" ? "var(--status-crit)" : rb.band === "elevated" ? "var(--status-warn)" : "var(--status-good)";
    if (!rb.count) { rbBody.innerHTML = `<div class="meta">🟢 Clear — no computed risk signals right now.</div>`; return; }
    const icon: Record<string, string> = { high: "⛔", medium: "⚠️", low: "•" };
    rbBody.innerHTML = `<div class="meta" style="margin-bottom:4px">Band <b style="color:${bandCol}">${esc(rb.band)}</b>`
      + ` · ${rb.by_severity.high} high · ${rb.by_severity.medium} medium · ${rb.by_severity.low} low</div>`;
    for (const it of rb.items.slice(0, 10)) {
      const row = document.createElement("div"); row.className = "meta"; row.style.margin = "2px 0";
      row.innerHTML = `${icon[it.severity] ?? "•"} <b>${esc(it.title)}</b> — ${esc(it.detail)}`
        + ` <span style="opacity:.6">[${esc(it.source)}]</span>`;
      rbBody.appendChild(row);
    }
    if (rb.count > 10) rbBody.insertAdjacentHTML("beforeend", `<div class="meta">…and ${rb.count - 10} more.</div>`);
  }).catch(() => { rbBody.innerHTML = `<div class="meta">Risk board unavailable.</div>`; });

  // --- Schedule risk (Monte Carlo over the CPM network): P50/P80, buffer, delay drivers -----------
  const riskCard = document.createElement("div"); riskCard.className = "dash-card"; riskCard.style.marginBottom = "10px";
  riskCard.innerHTML = `<div class="section-title">🎲 Schedule risk (Monte Carlo)</div>`;
  const riskBody = document.createElement("div"); riskBody.innerHTML = `<div class="meta">simulating…</div>`;
  riskCard.appendChild(riskBody); ctx.root.appendChild(riskCard);
  // v0.3.972: repointed from "scheduleRisk", whose engine and route were deleted. That simulator
  // added plain calendar days and lost any logic written with record ids; this one runs the same
  // network the CPM does. Dates rather than day counts, because that is what it returns and what a
  // GC commits to.
  ctx.host.api.scheduleMonteCarlo(pid, { iterations: 1000 }).then((r) => {
    if (!r.available) { riskBody.innerHTML = `<div class="meta">${esc(r.reason || "Add activities with durations + predecessors to simulate.")}</div>`; return; }
    const odds = r.confidence_in_deterministic == null ? null : Math.round(r.confidence_in_deterministic * 100);
    riskBody.innerHTML =
      `<div style="display:flex;gap:14px;flex-wrap:wrap;margin:2px 0 4px">`
      + `<span>programme <b>${esc(r.deterministic_finish ?? "—")}</b></span>`
      + `<span>P50 <b>${esc(r.p50 ?? "—")}</b></span>`
      + `<span>P80 <b style="color:var(--status-warn)">${esc(r.p80 ?? "—")}</b></span>`
      + (odds == null ? "" : `<span>odds of the programme date <b>${odds}%</b></span>`)
      + `</div>`
      + `<div class="meta">A reliable commitment needs a <b>${r.buffer_p80_days ?? "—"}d</b> buffer`
      + ` <span style="opacity:.7">(working days)</span>`
      + (r.ppc_pct != null ? ` · tail calibrated by your PPC (${Math.round(r.ppc_pct)}%)` : "")
      + ` · ${r.iterations} iterations</div>`;
    if (r.most_critical?.length) {
      const t = document.createElement("table"); t.className = "portal-table"; t.style.cssText = "width:100%;font-size:12px;margin-top:4px";
      // Criticality says how OFTEN it sat on the path; sensitivity says whether its duration MOVES
      // the finish. Both columns, because either alone misleads about where to spend attention.
      t.innerHTML = `<thead><tr><th scope="col" style="text-align:left">Delay driver</th>`
        + `<th scope="col">On critical path</th><th scope="col">Moves the finish</th></tr></thead><tbody>`
        + r.most_critical.slice(0, 5).map((d) => `<tr><td>${esc(d.name || d.id || "")}</td>`
          + `<td style="text-align:center">${Math.round((d.criticality_index ?? 0) * 100)}%</td>`
          + `<td style="text-align:center">${(d.duration_sensitivity ?? 0).toFixed(2)}</td></tr>`).join("") + `</tbody>`;
      riskBody.append(t);
    }
  }).catch((e) => { riskBody.innerHTML = `<div class="meta">risk simulation failed: ${esc((e as Error).message)}</div>`; });

  // --- Schedule acceleration (advisory): crash + fast-track levers off the critical path ----------
  const accCard = document.createElement("div"); accCard.className = "dash-card"; accCard.style.marginBottom = "10px";
  accCard.innerHTML = `<div class="section-title">🚀 Acceleration levers (advisory)</div>`;
  const accBody = document.createElement("div"); accBody.innerHTML = `<div class="meta">analyzing the critical path…</div>`;
  accCard.appendChild(accBody); ctx.root.appendChild(accCard);
  ctx.host.api.scheduleOptimize(pid).then((r) => {
    if (r.has_cycle || !r.critical_count) { accBody.innerHTML = `<div class="meta">${r.headline || "Add a schedule with predecessors to find acceleration levers."}</div>`; return; }
    accBody.innerHTML = `<div>${r.headline} <span class="meta">· best single lever saves ~<b>${r.best_single_lever_days}d</b></span></div>`;
    const levers = [
      ...r.crash.slice(0, 3).map((x) => ({ kind: "crash", name: x.name, ref: x.ref, days: x.days_potential, detail: x.detail })),
      ...r.fast_track.slice(0, 3).map((x) => ({ kind: "fast-track", name: x.name, ref: x.ref, days: x.days_potential, detail: x.detail })),
    ];
    if (levers.length) {
      const t = document.createElement("table"); t.className = "portal-table"; t.style.cssText = "width:100%;font-size:12px;margin-top:4px";
      t.innerHTML = `<thead><tr><th scope="col" style="text-align:left">Lever</th><th scope="col" style="text-align:left">Activity</th>`
        + `<th scope="col">Saves</th></tr></thead><tbody>`
        + levers.map((l) => `<tr><td><span class="meta">${l.kind}</span></td>`
          + `<td>${esc(l.name || l.ref || "")} <span class="meta">— ${esc(l.detail)}</span></td>`
          + `<td style="text-align:center;color:var(--status-good)">${l.days}d</td></tr>`).join("") + `</tbody>`;
      accBody.append(t);
    }
    if (r.ai_enabled && r.narrative) {
      const n = document.createElement("div"); n.className = "meta"; n.style.marginTop = "4px"; n.textContent = r.narrative;
      accBody.append(n);
    }
    accBody.insertAdjacentHTML("beforeend", `<div class="meta" style="margin-top:3px">Advisory only — the platform never rewrites your schedule.</div>`);
  }).catch((e) => { accBody.innerHTML = `<div class="meta">acceleration analysis failed: ${esc((e as Error).message)}</div>`; });

  // --- SCHED-OPT: schedule optioneering — permute crews/zoning/overlap/sequence, score & rank --------
  const optCard = document.createElement("div"); optCard.className = "dash-card"; optCard.style.marginBottom = "10px";
  const optHead = document.createElement("div"); optHead.className = "section-title";
  optHead.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap";
  optHead.append(Object.assign(document.createElement("span"), { textContent: "🧮 Schedule optioneering" }));
  const optCtl = document.createElement("div"); optCtl.style.cssText = "display:flex;gap:6px;align-items:center;flex-wrap:wrap";
  const wSel = document.createElement("select"); wSel.className = "sb-sel"; wSel.title = "How to weigh the ranking";
  wSel.innerHTML = `<option value="0.6">Balanced (time+cost)</option><option value="1">Fastest (time)</option><option value="0">Cheapest (cost)</option>`;
  const ovChk = document.createElement("label"); ovChk.className = "meta"; ovChk.style.cssText = "display:inline-flex;gap:3px;align-items:center;cursor:pointer";
  const ovBox = document.createElement("input"); ovBox.type = "checkbox"; ovBox.title = "Include fast-track (overlap) options";
  ovChk.append(ovBox, document.createTextNode("fast-track"));
  const cpChk = document.createElement("label"); cpChk.className = "meta"; cpChk.style.cssText = "display:inline-flex;gap:3px;align-items:center;cursor:pointer";
  const cpBox = document.createElement("input"); cpBox.type = "checkbox";
  cpBox.title = "Draw the crew-doubling candidates from the CPM critical path — a 2nd crew on a trade with float buys no days and still costs the premium";
  cpChk.append(cpBox, document.createTextNode("follow CPM"));
  const runBtn = document.createElement("button"); runBtn.className = "tool-btn on"; runBtn.textContent = "▶ Run";
  runBtn.title = "Enumerate the bounded crew/zoning/overlap option grid over the Takt model and rank the scenarios";
  optCtl.append(wSel, ovChk, cpChk, runBtn); optHead.append(optCtl); optCard.appendChild(optHead);
  const optNote = document.createElement("div"); optNote.className = "meta"; optNote.style.margin = "2px 0 6px";
  optNote.innerHTML = "Deterministic — throws a 2nd crew at the bottleneck trades and splits work-face zones over the Takt line-of-balance; work content is conserved, so it trades schedule compression against a crew premium.";
  optCard.appendChild(optNote);
  const optBody = document.createElement("div"); optBody.innerHTML = `<div class="meta">Click <b>▶ Run</b> to score the options.</div>`;
  optCard.appendChild(optBody); ctx.root.appendChild(optCard);
  const runOpt = async () => {
    optBody.innerHTML = `<div class="meta">enumerating options…</div>`; runBtn.disabled = true;
    try {
      const wt = Number(wSel.value);
      const r = await ctx.host.api.scheduleOptioneer(pid, {
        weight_time: wt, weight_cost: 1 - wt,
        ...(ovBox.checked ? { overlap_options: [0, 0.5] } : {}),
        ...(cpBox.checked ? { critical_path: "auto" as const } : {}),
      });
      if (!r.scenarios.length) { optBody.innerHTML = `<div class="meta">No trades to optimise.</div>`; return; }
      const rec = r.recommended, base = r.baseline, sv = r.recommended_vs_baseline;
      const chips = document.createElement("div"); chips.className = "meta"; chips.style.cssText = "margin-bottom:6px;display:flex;gap:14px;flex-wrap:wrap";
      chips.innerHTML = `<span>Recommended <b style="color:var(--status-good)">${rec.duration_days}d</b> (${rec.duration_weeks} wk) · ${usd(rec.cost)} · peak ${rec.crew_peak} crews</span>`
        + (base && sv ? `<span>vs baseline <b>${base.duration_days}d</b>: ${sv.days > 0 ? `<b style="color:var(--status-good)">${sv.days}d faster</b> (${sv.pct_faster}%)` : "no faster"}${sv.cost ? ` · ${sv.cost > 0 ? "+" : ""}${usd(sv.cost)}` : ""}</span>` : "")
        + `<span>${r.scenario_count} scenarios · ${r.pareto_count} on the Pareto frontier</span>`;
      // when the CPM lever is on, say which rule actually applied — a path that matched nothing falls
      // back to the slowest-trade heuristic, and the user needs to know the difference
      const cs = r.crew_selection;
      if (cs && cpBox.checked) {
        const onPath = cs.rule === "critical_path";
        const cw = document.createElement("span");
        cw.innerHTML = onPath
          ? `Crews on the <b>critical path</b>${cs.off_path_excluded.length ? ` · excluded (has float): ${esc(cs.off_path_excluded.join(", "))}` : ""}`
          : `<b style="color:var(--status-warn)">CPM lever did not apply</b> — ${esc(cs.note)}`;
        chips.appendChild(cw);
      }
      const recLevers = [rec.crews_doubled.length ? `2nd crew: ${esc(rec.crews_doubled.join(", "))}` : "single crews",
        `${rec.zones} zone${rec.zones > 1 ? "s" : ""}`, rec.overlap ? `${Math.round(rec.overlap * 100)}% fast-track` : "no overlap",
        rec.resequenced ? "resequenced" : ""].filter(Boolean).join(" · ");
      const recLine = document.createElement("div"); recLine.className = "meta"; recLine.style.marginBottom = "4px";
      const src = r.trade_source === "schedule" ? "your project schedule" : r.trade_source === "body" ? "the supplied trades" : "the default takt train";
      recLine.innerHTML = `<b>Recommended plan:</b> ${esc(recLevers)} <span style="opacity:.6">· ${r.trade_count} trades from ${src}</span>`;
      // Pareto frontier chart — cost (x) vs duration (y, inverted so faster = higher); dots = scenarios,
      // filled = on the frontier, ⊙ = recommended, ▢ = baseline. Pure SVG, theme-aware.
      const chart = (() => {
        const W = 340, H = 170, ml = 44, mr = 8, mt = 10, mb = 26;
        const xs = r.scenarios.map((s) => s.cost), ys = r.scenarios.map((s) => s.duration_days);
        const xlo = Math.min(...xs), xhi = Math.max(...xs), ylo = Math.min(...ys), yhi = Math.max(...ys);
        const px = (c: number) => ml + (xhi > xlo ? (c - xlo) / (xhi - xlo) : 0.5) * (W - ml - mr);
        const py = (d: number) => mt + (yhi > ylo ? (d - ylo) / (yhi - ylo) : 0.5) * (H - mt - mb); // faster (smaller d) → higher
        const front = r.scenarios.filter((s) => s.pareto).slice().sort((a, b) => a.cost - b.cost);
        const poly = front.map((s) => `${px(s.cost).toFixed(1)},${py(s.duration_days).toFixed(1)}`).join(" ");
        const dots = r.scenarios.map((s) => {
          const x = px(s.cost).toFixed(1), y = py(s.duration_days).toFixed(1);
          if (s.rank === rec.rank) return `<circle cx="${x}" cy="${y}" r="5.5" fill="none" stroke="var(--status-good)" stroke-width="2"/><circle cx="${x}" cy="${y}" r="2" fill="var(--status-good)"/>`;
          if (s.is_baseline) return `<rect x="${(+x - 3).toFixed(1)}" y="${(+y - 3).toFixed(1)}" width="6" height="6" fill="none" stroke="var(--text)" stroke-width="1.4"/>`;
          return `<circle cx="${x}" cy="${y}" r="${s.pareto ? 3 : 2}" fill="${s.pareto ? "var(--accent, #4a90d9)" : "var(--muted, #999)"}" ${s.pareto ? "" : 'opacity="0.5"'}/>`;
        }).join("");
        const svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;font-size:9px" role="img" aria-label="Cost vs duration scatter with Pareto frontier">`
          + `<line x1="${ml}" y1="${H - mb}" x2="${W - mr}" y2="${H - mb}" stroke="var(--border,#ccc)"/>`
          + `<line x1="${ml}" y1="${mt}" x2="${ml}" y2="${H - mb}" stroke="var(--border,#ccc)"/>`
          + (poly ? `<polyline points="${poly}" fill="none" stroke="var(--accent,#4a90d9)" stroke-width="1" stroke-dasharray="3 2" opacity="0.6"/>` : "")
          + dots
          + `<text x="${(ml + W - mr) / 2}" y="${H - 4}" text-anchor="middle" fill="var(--muted,#888)">Cost →</text>`
          + `<text x="10" y="${(mt + H - mb) / 2}" text-anchor="middle" fill="var(--muted,#888)" transform="rotate(-90 10 ${(mt + H - mb) / 2})">Faster →</text>`
          + `</svg>`;
        const box = document.createElement("div"); box.className = "dash-card"; box.style.cssText = "margin:6px 0;overflow-x:auto";
        box.innerHTML = svg + `<div class="meta" style="opacity:.7;font-size:10px">⊙ recommended · ▢ baseline · ◆ filled = on the Pareto frontier (no option beats it on both time and cost)</div>`;
        return box;
      })();
      const wrap = document.createElement("div"); wrap.style.overflowX = "auto";
      const top = r.scenarios.slice(0, 12);
      const t = document.createElement("table"); t.className = "portal-table"; t.style.cssText = "width:100%;font-size:11px;margin-top:2px";
      t.innerHTML = `<thead><tr><th scope="col">#</th><th scope="col" style="text-align:left">Levers</th>`
        + `<th scope="col" style="text-align:right">Days</th><th scope="col" style="text-align:right">Cost</th>`
        + `<th scope="col" style="text-align:right">Peak</th><th scope="col">Frontier</th></tr></thead><tbody>`
        + top.map((s) => {
          const lev = [s.is_baseline ? "baseline" : "", s.crews_doubled.length ? `+crew ${esc(s.crews_doubled.join("/"))}` : "",
            s.zones > 1 ? `${s.zones}z` : "", s.overlap ? `${Math.round(s.overlap * 100)}% ft` : "",
            s.resequenced ? "reseq" : ""].filter(Boolean).join(" · ") || "single crews · 1z";
          const hl = s.rank === rec.rank ? "background:var(--hover);font-weight:600" : "";
          return `<tr style="${hl}"><td style="text-align:center">${s.rank}</td><td style="text-align:left">${lev}</td>`
            + `<td style="text-align:right">${s.duration_days}</td><td style="text-align:right">${usd(s.cost)}</td>`
            + `<td style="text-align:right">${s.crew_peak}</td><td style="text-align:center">${s.pareto ? "◆" : ""}</td></tr>`;
        }).join("") + `</tbody>`;
      wrap.appendChild(t);
      optBody.replaceChildren(chips, recLine, chart, wrap);
      if (r.truncated) optBody.insertAdjacentHTML("beforeend", `<div class="meta" style="margin-top:3px;opacity:.7">Grid truncated at the scenario cap.</div>`);
    } catch (e) { optBody.innerHTML = `<div class="meta">Optioneering failed: ${esc((e as Error).message)}</div>`; }
    finally { runBtn.disabled = false; }
  };
  runBtn.onclick = () => void runOpt();

  const ppState = (s: string) => s === "done" ? "var(--status-good)" : s === "not_done" ? "var(--status-crit)"
    : s === "committed" ? "var(--accent)" : s === "made_ready" ? "var(--status-warn)" : "var(--muted)";
  const loadPull = (milestone: string) => {
    ppBody.innerHTML = `<div class="meta">loading…</div>`;
    pdfBtn.href = ctx.host.api.pullPlanPdfUrl(pid, milestone || undefined);
    void ctx.host.api.pullPlanBoard(pid, milestone || undefined).then((b) => {
      // milestone options (only rebuild once)
      if (!msSel.options.length) {
        msSel.innerHTML = `<option value="">All phases</option>`
          // esc() on BOTH, and the value matters as much as the text: `esc` turns `&` into `&amp;`
          // but `.replace(/"/g, …)` did not, so a milestone literally named `A &amp; B` parsed back
          // out of the attribute as `A & B` and `loadPull()` then queried the wrong milestone on
          // two API calls. Escaping the text alone made the two disagree.
          + b.milestones.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
      }
      if (!b.total) { ppBody.innerHTML = `<div class="meta">No pull-plan tasks yet — click <b>✎ Sticky notes</b> to add them. Work backward from a milestone; each trade posts its tasks and hand-offs, and constraints are cleared to make work ready.</div>`; return; }
      ppBody.innerHTML = "";
      // summary chips
      const chips = document.createElement("div"); chips.className = "meta"; chips.style.marginBottom = "6px";
      chips.innerHTML = `Ready <b>${b.readiness.ready_pct ?? "—"}%</b> · PPC <b style="color:${b.commitment.ppc_pct != null && b.commitment.ppc_pct < 70 ? "var(--status-warn)" : "var(--status-good)"}">${b.commitment.ppc_pct ?? "—"}%</b> · `
        + `<b>${b.make_ready.constrained_tasks}</b> constrained task(s), ${b.make_ready.open_constraints} open constraint(s)`;
      ppBody.appendChild(chips);
      // matrix: trade rows × week columns
      const wrap = document.createElement("div"); wrap.style.cssText = "overflow-x:auto";
      const t = document.createElement("table"); t.className = "portal-table"; t.style.cssText = "font-size:11px;border-collapse:collapse";
      t.innerHTML = `<thead><tr><th style="text-align:left;position:sticky;left:0;background:var(--panel)">Trade</th>`
        + b.weeks.map((w) => `<th style="min-width:120px">${esc(w)}</th>`).join("") + `</tr></thead>`;
      const tb = document.createElement("tbody");
      for (const lane of b.swimlanes) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td style="text-align:left;font-weight:600;position:sticky;left:0;background:var(--panel)">${esc(lane.trade)}</td>`
          + b.weeks.map((w) => {
            const cell = lane.tasks.filter((x) => x.week === w);
            return `<td style="vertical-align:top">` + cell.map((x) =>
              `<div title="${(x.state + (x.constraints.length ? " · constraints: " + x.constraints.join(", ") : ""))}" `
              + `style="margin:2px 0;padding:2px 5px;border-radius:4px;border-left:3px solid ${ppState(x.state)};background:var(--hover)">`
              + `${x.constraints.length ? "🔒 " : ""}${esc(x.task)}</div>`).join("") + `</td>`;
          }).join("");
        tb.appendChild(tr);
      }
      t.appendChild(tb); wrap.appendChild(t); ppBody.appendChild(wrap);
      // make-ready log
      if (b.make_ready.by_constraint.length) {
        const mr = document.createElement("div"); mr.className = "meta"; mr.style.marginTop = "6px";
        mr.innerHTML = `<b>Make-ready</b> — ` + b.make_ready.by_constraint.map((x) => `${x.constraint}: ${x.count}`).join(" · ");
        ppBody.appendChild(mr);
      }
    }).catch((e) => { ppBody.innerHTML = `<div class="meta">Pull plan unavailable: ${esc((e as Error).message)}</div>`; });
  };
  // --- reliability analytics (M2): TMR, perfect-handoff %, PPC trend, variance Pareto, benchmark ---
  let anShown = false;
  const loadAnalytics = (milestone: string) => {
    ppAnalytics.innerHTML = `<div class="meta">loading analytics…</div>`;
    void ctx.host.api.pullPlanMetrics(pid, milestone || undefined).then(async (m) => {
      if (!m.total) { ppAnalytics.innerHTML = `<div class="meta">No pull-plan tasks yet.</div>`; return; }
      ppAnalytics.innerHTML = "";
      const chipColor = (v: number | null, good = 80) => v == null ? "var(--muted)" : v >= good ? "var(--status-good)" : v >= good - 20 ? "var(--status-warn)" : "var(--status-crit)";
      const chips = document.createElement("div"); chips.className = "meta"; chips.style.cssText = "margin:6px 0;display:flex;gap:14px;flex-wrap:wrap";
      chips.innerHTML = `<span>PPC <b style="color:${chipColor(m.ppc_pct)}">${m.ppc_pct ?? "—"}%</b> <span class="meta">(target ≥80%)</span></span>`
        + `<span>Tasks made ready <b style="color:${chipColor(m.tmr_pct)}">${m.tmr_pct ?? "—"}%</b></span>`
        + `<span>Perfect hand-offs <b style="color:${chipColor(m.perfect_handoff_pct)}">${m.perfect_handoff_pct ?? "—"}%</b> <span class="meta">(${m.clean_handoffs}/${m.handoffs})</span></span>`
        + `<span>Make-ready runway <b>${m.make_ready_runway_weeks}</b> wk</span>`;
      ppAnalytics.appendChild(chips);
      // PPC trend by week. v0.3.974: a week whose commitments are not all answered has a NULL PPC,
      // and it is dropped rather than plotted as `?? 0` — drawing "not measurable yet" as a zero bar
      // is the same confusion the null exists to remove, and it is worse in a chart because a reader
      // sees a collapse rather than a gap. The dropped weeks are counted underneath instead.
      const measurable = m.ppc_trend.filter((r) => r.ppc_pct != null);
      const pending = m.ppc_trend.length - measurable.length;
      if (measurable.length) {
        const wrap = document.createElement("div"); wrap.className = "dash-card"; wrap.style.margin = "6px 0";
        wrap.innerHTML = groupedBar(measurable.map((r) => ({ label: r.week, bars: [{ name: "PPC", value: r.ppc_pct as number }] })),
          { title: "PPC trend by week (%)", fmt: (n) => `${Math.round(n)}%` });
        if (pending) {
          const note = document.createElement("div"); note.className = "meta"; note.style.marginTop = "2px";
          note.textContent = `${pending} week${pending === 1 ? "" : "s"} not yet measurable — every `
            + `commitment has to be answered before the week scores.`;
          wrap.appendChild(note);
        }
        ppAnalytics.appendChild(wrap);
      } else if (m.ppc_trend.length) {
        const note = document.createElement("div"); note.className = "meta"; note.style.margin = "6px 0";
        note.textContent = `PPC trend: ${m.ppc_trend.length} week`
          + `${m.ppc_trend.length === 1 ? " is" : "s are"} still open, so there is nothing to plot yet.`;
        ppAnalytics.appendChild(note);
      }
      // variance Pareto
      if (m.variance_pareto.length) {
        const wrap = document.createElement("div"); wrap.className = "dash-card"; wrap.style.margin = "6px 0";
        wrap.innerHTML = groupedBar(m.variance_pareto.map((v) => ({ label: v.reason, bars: [{ name: "misses", value: v.count }] })),
          { title: "Why work misses (variance Pareto)", fmt: (n) => String(Math.round(n)) });
        ppAnalytics.appendChild(wrap);
      }
      // cross-project benchmark
      try {
        const bm = await ctx.host.api.benchmarksPullPlanning();
        if (bm.projects && bm.ppc) {
          const b = document.createElement("div"); b.className = "meta"; b.style.marginTop = "4px";
          b.innerHTML = `<b>Portfolio benchmark</b> (${bm.projects} project${bm.projects === 1 ? "" : "s"}) — `
            + `PPC median <b>${bm.ppc.median}%</b> (low ${bm.ppc.low} · high ${bm.ppc.high}) vs the ≥${bm.target_ppc ?? 80}% target`;
          ppAnalytics.appendChild(b);
        }
      } catch { /* benchmark optional */ }
    }).catch((e) => { ppAnalytics.innerHTML = `<div class="meta">Analytics unavailable: ${esc((e as Error).message)}</div>`; });
  };
  anBtn.onclick = () => {
    anShown = !anShown;
    ppAnalytics.style.display = anShown ? "" : "none";
    ppBody.style.display = anShown ? "none" : "";
    anBtn.classList.toggle("on", anShown);
    anBtn.textContent = anShown ? "🧲 Board" : "📊 Analytics";
    if (anShown) loadAnalytics(msSel.value);
  };
  msSel.onchange = () => { loadPull(msSel.value); if (anShown) loadAnalytics(msSel.value); };
  loadPull("");

  // --- M3: real-time collaboration — the board live-refreshes as any trade edits, and presence shows
  //     who else is on it. Reuses the SSE + presence infra; self-cleans when the view is replaced. ---
  // THE DOT ASSERTED "live" WHATEVER THE STREAM WAS DOING — in green, with a `title` promising the
  // board "refreshes automatically". Slice ⑥ taught `liveStream` to classify a fatal close and stop
  // retrying, but only `if (why && onStatus)`, and this caller passed no `onStatus`. So for the
  // pull-plan board the whole of that work was inert: a stream the server will never serve this
  // caller again — removed from the project, project deleted — backed off to the 60-second ceiling
  // and retried for ever, while this span went on saying live. *A status light is a verdict, and a
  // verdict rendered without the coverage behind it is the defect this branch is about.*
  const liveEl = document.createElement("span"); liveEl.className = "meta";
  liveEl.style.cssText = "display:inline-flex;align-items:center;gap:6px;font-size:11px";
  // It starts at "connecting…", not at "live". A FRAME is the proof the stream works; an accepted
  // socket is not, and `liveStream` reports `connected` on the first message for exactly that
  // reason. All three of this project's SSE streams open with a snapshot, so the state is brief —
  // but claiming live before anything has arrived is the same unearned verdict in miniature.
  const paintLive = (s: LiveStatus | "connecting", why?: string) => {
    liveEl.replaceChildren();
    // The state→tone→wording mapping is shared with the viewer's and drawings' indicators
    // (`ui/liveState.ts`); only the chrome below is this screen's. Three private copies of that
    // prose is the shape `noRespelledShapes.test.ts` exists to catch.
    const d = liveDisplay(s, why, "Live board updates");
    const dot = document.createElement("span");
    dot.style.cssText = `width:8px;height:8px;border-radius:50%;display:inline-block;background:var(${d.tone})`;
    const label = document.createElement("span");
    label.textContent = d.text;
    liveEl.append(dot, label);
    if (d.retryable) {
      // Reversibility, and the reason as VISIBLE text rather than a tooltip: the probe rules on one
      // status code and can be wrong, and the field tablet this board is read on has no hover. The
      // button's visible label IS its accessible name — no `title`, no `aria-label` to drift from it.
      const again = document.createElement("button");
      again.type = "button"; again.className = "file-btn"; again.textContent = "Try again";
      again.style.cssText = "font-size:11px;padding:1px 6px";
      again.onclick = () => { paintLive("connecting"); livePull?.retry(); };
      liveEl.append(again);
    }
  };
  paintLive("connecting");
  ppRight.insertBefore(liveEl, msSel);
  let lastSig = "";
  const es = ctx.host.api.pullPlanStream(pid, (d) => {
    if (!document.body.contains(ppCard)) { es.close(); return; }   // view left → immediate teardown
    const sig = `${d.count}|${d.latest ?? ""}`;
    const first = lastSig === "";
    if (sig === lastSig) return;
    lastSig = sig;
    if (!first) { loadPull(msSel.value); if (anShown) loadAnalytics(msSel.value); }   // someone edited → refresh
  }, paintLive);
  livePull = es;
  const renderPeers = (active: { user: string; viewpoint: unknown }[]) => {
    const peers = active.filter((a) => a.viewpoint && (a.viewpoint as { board?: string }).board === "pull-plan");
    [...ppRight.querySelectorAll(".pp-peer")].forEach((n) => n.remove());
    for (const p of peers.slice(0, 6)) {
      const chip = document.createElement("span"); chip.className = "meta pp-peer";
      chip.style.cssText = "font-size:11px;padding:1px 6px;border-radius:10px;background:var(--hover)";
      chip.title = `${p.user} is viewing this board`; chip.textContent = `👤 ${p.user}`;
      ppRight.insertBefore(chip, liveEl);
    }
  };
  let hbTimer = 0;
  const heartbeat = () => {
    if (!document.body.contains(ppCard)) { es.close(); window.clearInterval(hbTimer); return; }   // view left → teardown
    void ctx.host.api.presence(pid, { board: "pull-plan" }).then((r) => renderPeers(r.active)).catch(() => { /* offline */ });
  };
  hbTimer = window.setInterval(heartbeat, 20000);
  livePullTimer = hbTimer;
  heartbeat();

  const statusColor = (s: string) =>
    s === "late" ? "var(--status-crit)" : s === "complete" || s === "met" ? "var(--status-good)"
      : s === "in_progress" || s === "due_soon" ? "var(--status-warn)" : "var(--muted)";

  // Lookahead (the field's short-interval plan) — 3 / 6 week toggle, grouped by week
  const laCard = document.createElement("div"); laCard.className = "dash-card"; laCard.style.marginBottom = "10px";
  const laHead = document.createElement("div"); laHead.className = "section-title";
  laHead.style.cssText = "display:flex;justify-content:space-between;align-items:center";
  laHead.append(Object.assign(document.createElement("span"), { textContent: "Lookahead" }));
  const laSel = document.createElement("select"); laSel.className = "sb-sel";
  for (const w of [3, 6]) { const o = document.createElement("option"); o.value = String(w); o.textContent = `${w} weeks`; laSel.appendChild(o); }
  laHead.appendChild(laSel); laCard.appendChild(laHead);
  const laBody = document.createElement("div"); laBody.innerHTML = `<div class="meta">loading…</div>`; laCard.appendChild(laBody);
  const loadLookahead = (weeks: number) => {
    laBody.innerHTML = `<div class="meta">loading…</div>`;
    void ctx.host.api.scheduleLookahead(pid, weeks).then((la) => {
      if (!la.count) { laBody.innerHTML = `<div class="meta">No activities in the next ${esc(weeks)} weeks.</div>`; return; }
      laBody.innerHTML = "";
      for (const wk of la.weeks_detail) {
        const h = document.createElement("div"); h.className = "meta"; h.style.cssText = "margin-top:6px;font-weight:700"; h.textContent = wk.week;
        laBody.appendChild(h);
        for (const a of wk.activities) {
          const row = document.createElement("div"); row.className = "meta"; row.style.margin = "1px 0";
          row.innerHTML = `<span style="color:${statusColor(a.status)}">●</span> ${esc(a.name)}`
            + `${a.trade ? ` · <span class="meta">${esc(a.trade)}</span>` : ""}`
            + ` · ${a.percent}% · <span class="meta">${a.status.replace("_", " ")}</span>`;
          laBody.appendChild(row);
        }
      }
    }).catch(() => { laBody.innerHTML = `<div class="meta">Lookahead unavailable.</div>`; });
  };
  laSel.onchange = () => loadLookahead(+laSel.value);
  ctx.root.appendChild(laCard); loadLookahead(3);

  // Make-ready (READY-AGENT) — the constraint half of Last Planner, beside the lookahead because
  // they answer adjacent questions: the lookahead says what is COMING, this says whether it can
  // actually START and what is in the way. The engine and route shipped and had NO client caller
  // until v0.3.1045; `test_route_reachability` could not see that, because the path appeared in a
  // doc comment and its rule matched the raw source.
  //
  // Every blocker prints its EVIDENCE, never a bare flag: "FDN-12 is 40% complete" and
  // "open: SUB-003 (in_review)" are checkable by the person reading them, and a readiness verdict
  // nobody can check is the same as no verdict.
  const mrCard = document.createElement("div"); mrCard.className = "dash-card"; mrCard.style.marginBottom = "10px";
  const mrHead = document.createElement("div"); mrHead.className = "section-title";
  mrHead.style.cssText = "display:flex;justify-content:space-between;align-items:center";
  mrHead.append(Object.assign(document.createElement("span"), { textContent: "Make-ready" }));
  const mrSel = document.createElement("select"); mrSel.className = "sb-sel";
  for (const d of [7, 14, 28]) {
    const o = document.createElement("option"); o.value = String(d); o.textContent = `${d} days`;
    if (d === 14) o.selected = true;
    mrSel.appendChild(o);
  }
  mrHead.appendChild(mrSel); mrCard.appendChild(mrHead);
  const mrBody = document.createElement("div"); mrBody.innerHTML = `<div class="meta">loading…</div>`;
  mrCard.appendChild(mrBody);
  const loadMakeReady = (days: number) => {
    mrBody.innerHTML = `<div class="meta">loading…</div>`;
    void ctx.host.api.scheduleMakeReady(pid, days).then((mr) => {
      if (!mr.activities.length) {
        mrBody.innerHTML = `<div class="meta">Nothing starts in the next ${esc(days)} days.</div>`; return;
      }
      mrBody.innerHTML = "";
      const chips = document.createElement("div"); chips.className = "meta"; chips.style.marginBottom = "4px";
      chips.innerHTML = `Ready <b style="color:var(--status-good)">${mr.ready}</b> · `
        + `Blocked <b style="color:${mr.blocked ? "var(--status-warn)" : "var(--muted)"}">${mr.blocked}</b>`;
      mrBody.appendChild(chips);
      // blocked first: the list exists to be acted on, and a ready activity needs no action
      const ordered = [...mr.activities].sort((a, b) => Number(a.ready) - Number(b.ready));
      for (const a of ordered) {
        const row = document.createElement("div"); row.className = "meta"; row.style.margin = "2px 0";
        row.innerHTML = `<span style="color:${a.ready ? "var(--status-good)" : "var(--status-warn)"}">●</span> `
          + `${esc(a.name)}${a.trade ? ` · <span class="meta">${esc(a.trade)}</span>` : ""}`
          + ` · <span class="meta">starts ${esc(a.start)}</span>`;
        mrBody.appendChild(row);
        for (const b of a.blockers) {
          const ev = document.createElement("div"); ev.className = "meta";
          ev.style.cssText = "margin:0 0 2px 16px;color:var(--muted)";
          ev.textContent = `↳ ${b.evidence}`;          // textContent: server text, stored-XSS guard
          mrBody.appendChild(ev);
        }
      }
    }).catch(() => { mrBody.innerHTML = `<div class="meta">Make-ready unavailable.</div>`; });
  };
  mrSel.onchange = () => loadMakeReady(+mrSel.value);
  ctx.root.appendChild(mrCard); loadMakeReady(14);

  // Milestone schedule — key dates with status
  const msCard = document.createElement("div"); msCard.className = "dash-card"; msCard.style.marginBottom = "10px";
  msCard.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "Milestones" }));
  const msBody = document.createElement("div"); msBody.innerHTML = `<div class="meta">loading…</div>`; msCard.appendChild(msBody);
  void ctx.host.api.scheduleMilestones(pid).then((ms) => {
    if (!ms.count) { msBody.innerHTML = `<div class="meta">No milestones — set an activity’s Type to “Milestone”.</div>`; return; }
    const s = ms.summary;
    msBody.innerHTML = `<div class="meta" style="margin-bottom:4px">`
      + `<b style="color:var(--status-crit)">${s.late || 0}</b> late · <b style="color:var(--status-warn)">${s.due_soon || 0}</b> due soon · `
      + `${s.upcoming || 0} upcoming · <b style="color:var(--status-good)">${s.met || 0}</b> met</div>`;
    for (const mi of ms.milestones) {
      const row = document.createElement("div"); row.className = "meta"; row.style.margin = "1px 0";
      const out = mi.days_out == null ? "" : mi.days_out < 0 ? ` (${-mi.days_out}d ago)` : ` (in ${mi.days_out}d)`;
      row.innerHTML = `<span style="color:${statusColor(mi.status)}">◆</span> ${mi.name}`
        + ` · <span class="meta">${mi.date ?? "no date"}${out}</span> · ${mi.status.replace("_", " ")}`;
      msBody.appendChild(row);
    }
  }).catch(() => { msBody.innerHTML = `<div class="meta">Milestones unavailable.</div>`; });
  ctx.root.appendChild(msCard);

  // CPM summary line (critical path + float)
  const cpmBox = document.createElement("div"); cpmBox.className = "meta"; cpmBox.style.margin = "0 0 8px";
  cpmBox.textContent = "Computing critical path…"; ctx.root.appendChild(cpmBox);
  // EST-1: seed/refresh trade durations straight from the model's measured QTO takeoff
  const estBtn = document.createElement("button"); estBtn.className = "file-btn";
  estBtn.textContent = "⚙ Durations from model (QTO)"; estBtn.style.margin = "0 0 8px";
  estBtn.title = "Run the QTO-driven labour estimate and upsert one EST activity per trade "
    + "(crew-day durations, chained FS) into this schedule — re-running refreshes, never duplicates.";
  estBtn.onclick = async () => {
    estBtn.disabled = true; const prev = estBtn.textContent; estBtn.textContent = "Estimating…";
    try {
      const r = await ctx.host.api.scheduleFromEstimate(pid);
      toast(`${r.activities} trade activit${r.activities === 1 ? "y" : "ies"} upserted — `
        + `CPM ${r.cpm_project_duration}d`, "success");
      const c = await ctx.host.api.scheduleCpm(pid);       // refresh the CPM line in place
      // CPM-SILENT — the SECOND renderer of this line, and it said even less than the first: no
      // cycle mention at all, so a loop introduced by the activities this button just inserted
      // rendered as `project 0d`. Both go through `cpmLine` now.
      const note2 = issuesLine(c);
      cpmBox.innerHTML = `<b${noDates(c) ? ` style="color:var(--status-crit)"` : ""}>${esc(cpmLine(c))}</b>`
        + (note2 ? `<br><span class="meta">${esc(note2)}</span>` : "");
    } catch (e) { toast((e as Error).message, "error"); }
    estBtn.disabled = false; estBtn.textContent = prev;
  };
  ctx.root.appendChild(estBtn);
  void ctx.host.api.scheduleCpm(pid).then((c) => {
    if (!c.activity_count) { cpmBox.textContent = "CPM: no activities with durations yet."; return; }
    // CPM-SILENT. The caption used to append " · ⚠ cycle broken" over `project 0d · 0/N`, which is
    // the behaviour `schedule_cpm._cyclic` deliberately STOPPED having — it computes no dates now —
    // and it never rendered `issues`, so a typo'd predecessor was dropped in silence on a schedule
    // that otherwise looked perfect. `cpmRead` owns both wordings; the escaping stays here because
    // this is the sink.
    //
    // `critical_path` is a list of stored activity REFS (schedule_engine builds it as
    // `[r["ref"] or r["id"] ...]`), so it is user-entered text reaching innerHTML. Escaped AFTER the
    // join because the " → " separator holds nothing escapable. Found by triaging the bare-local
    // class this PR's new rule deliberately leaves out: 134 sites classified, this the one real one.
    const sev = cpmSeverity(c);
    const col = sev === "error" ? "var(--status-crit)" : sev === "warn" ? "var(--status-warn)" : "";
    const head = esc(cpmLine(c));
    const note = issuesLine(c);
    if (noDates(c)) {
      // No dates means no critical path and no duration, so nothing below the headline can be
      // rendered as a figure. The refusal IS the content.
      cpmBox.innerHTML = `<b style="color:${col}">${head}</b>`
        + (note ? `<br><span class="meta" style="color:${col}">${esc(note)}</span>` : "");
      return;
    }
    const cp = esc(c.critical_path.slice(0, 12).join(" → ")) || "—";
    cpmBox.innerHTML = `<b>CPM</b>: project ${c.project_duration}d · ${c.critical_count}/${c.activity_count} on the `
      + `<span style="color:var(--status-crit)">critical path</span><br>`
      + `<span class="meta">Critical: ${cp}</span>`
      + (note ? `<br><span class="meta" style="color:var(--status-warn)">${esc(note)}</span>` : "");
  }).catch(() => { cpmBox.textContent = "CPM unavailable."; });

  // Earned value (schedule performance) — SPI + dollar schedule variance
  const evBox = document.createElement("div"); evBox.className = "meta"; evBox.style.margin = "0 0 8px";
  evBox.textContent = "Computing earned value…"; ctx.root.appendChild(evBox);
  void ctx.host.api.scheduleEarnedValue(pid).then((e) => {
    if (!e.activity_count) { evBox.textContent = "Earned value: add a Budgeted Cost + % to activities."; return; }
    const col = e.status === "ahead" ? "var(--status-good)" : e.status === "behind" ? "var(--status-crit)" : "var(--status-warn)";
    evBox.innerHTML = `<b>Earned value</b>: ${e.percent_complete}% complete · `
      + `SPI <b style="color:${col}">${e.spi ?? "—"}</b> (${e.status.replace("_", " ")}) · `
      + `schedule variance <span style="color:${e.sv < 0 ? "var(--status-crit)" : "var(--status-good)"}">${usd(e.sv)}</span><br>`
      + `<span class="meta">EV ${usd(e.ev)} · PV ${usd(e.pv)} · BAC ${usd(e.bac)}</span>`;
  }).catch(() => { evBox.textContent = "Earned value unavailable."; });

  // Baseline + variance — snapshot the plan, then track slip against it
  const blCard = document.createElement("div"); blCard.className = "dash-card"; blCard.style.marginBottom = "10px";
  const blHead = document.createElement("div"); blHead.className = "section-title";
  blHead.style.cssText = "display:flex;justify-content:space-between;align-items:center";
  blHead.append(Object.assign(document.createElement("span"), { textContent: "Baseline & variance" }));
  const setBtn = document.createElement("button"); setBtn.className = "tool-btn"; setBtn.textContent = "📌 Set baseline";
  blHead.appendChild(setBtn); blCard.appendChild(blHead);
  const blBody = document.createElement("div"); blBody.innerHTML = `<div class="meta">loading…</div>`; blCard.appendChild(blBody);
  const loadVariance = () => {
    blBody.innerHTML = `<div class="meta">loading…</div>`;
    void ctx.host.api.scheduleVariance(pid).then((v) => {
      const s = v.summary;
      blBody.innerHTML = `<div class="meta">Baseline ${v.captured_at} · ${v.baseline_count} activities · `
        + `<b style="color:var(--status-crit)">${s.slipped || 0} slipped</b> · ${s.on_baseline || 0} on plan · `
        + `${s.improved || 0} improved · ${s.added || 0} added · max slip <b>${s.max_slip_days || 0}d</b></div>`;
      for (const a of v.activities.filter((x) => (x.finish_var || 0) !== 0 || x.status === "added" || x.status === "removed").slice(0, 8)) {
        const row = document.createElement("div"); row.className = "meta"; row.style.margin = "1px 0";
        const fv = a.finish_var; const tag = fv == null ? a.status : fv > 0 ? `+${fv}d late` : `${fv}d early`;
        const col = fv != null && fv > 0 ? "var(--status-crit)" : fv != null && fv < 0 ? "var(--status-good)" : "var(--muted)";
        // esc(): activity names and statuses arrive from an imported Primavera P6 (.xer) or
        // MS-Project (.xml) export — a third-party file, so the text in it is not ours to trust.
        row.innerHTML = `<span style="color:${col}">◷</span> ${esc(a.name)} · <span style="color:${col}">${esc(tag)}</span>`;
        blBody.appendChild(row);
      }
    }).catch(() => { blBody.innerHTML = `<div class="meta">No baseline set — click <b>📌 Set baseline</b> to snapshot the current plan and start tracking slip.</div>`; });
  };
  setBtn.onclick = async () => {
    if (!(await confirmModal("Snapshot the current schedule as the baseline? Variance will be measured against it (re-baseline anytime).", ""))) return;
    try { const b = await ctx.host.api.setBaseline(pid); ctx.host.setStatus(`baseline set (${b.count} activities)`); loadVariance(); }
    catch (e) { ctx.host.setStatus(`baseline failed: ${(e as Error).message}`); }
  };
  ctx.root.appendChild(blCard); loadVariance();

  // Gantt + Line-of-Balance, fetched as inline SVG
  for (const [kind, title] of [["gantt", "Gantt"], ["lob", "Line of Balance (linear)"]] as const) {
    const card = document.createElement("div"); card.className = "dash-card"; card.style.marginBottom = "10px";
    card.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: title }));
    const holder = document.createElement("div"); holder.style.overflowX = "auto";
    holder.innerHTML = `<div class="meta">loading ${esc(title)}…</div>`;
    card.appendChild(holder); ctx.root.appendChild(card);
    void ctx.host.api.scheduleSvg(pid, kind).then((svg) => { holder.innerHTML = svg; })
      .catch(() => { holder.innerHTML = `<div class="meta">No ${title.toLowerCase()} yet — add activities with start/finish dates.</div>`; });
  }

  // Takt — actual vs plan: the line-of-balance takt chart with the actual ascent overlaid, plus a
  // per-trade variance table (floors ahead/behind, achieved vs planned production rate) + PPC.
  const taktCard = document.createElement("div"); taktCard.className = "dash-card"; taktCard.style.marginBottom = "10px";
  taktCard.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "Takt — actual vs plan" }));
  const taktChart = document.createElement("div"); taktChart.style.overflowX = "auto";
  taktChart.setAttribute("role", "img");
  taktChart.setAttribute("aria-label", "Takt line-of-balance chart: planned trade ascent floor-by-floor, with actual progress overlaid when trades have completed floors");
  taktChart.innerHTML = `<div class="meta">loading takt chart…</div>`;
  const taktBody = document.createElement("div"); taktBody.style.marginTop = "6px";
  taktCard.appendChild(taktChart); taktCard.appendChild(taktBody); ctx.root.appendChild(taktCard);
  void ctx.host.api.taktSvg(pid).then((svg) => { taktChart.innerHTML = svg; })
    .catch(() => { taktChart.innerHTML = `<div class="meta">No takt chart yet — the model's storey count drives the plan.</div>`; });
  void ctx.host.api.taktProgress(pid).then((tp) => {
    const pg = tp.progress;
    const color = (s: string) => s === "ahead" ? "var(--status-good)" : s === "behind" ? "var(--status-warn)" : "var(--text)";
    const head = `<div class="meta">Overall <b style="color:${color(pg.overall_status)}">${pg.overall_status}</b>`
      // A TRADE NAME IS USER-ENTERED TEXT, and this was unescaped — found by the innerHTML ratchet
      // the moment CPM-SILENT's renderer happened to introduce a local also called `head`.
      // `innerHtmlGuard`'s one-hop follower keys `bound` on the NAME, file-wide, so it collects from
      // every `const head = …` in the file once any one of them reaches innerHTML as a bare
      // identifier. *Whether this sink was visible depended on what an unrelated function a hundred
      // lines away called its local* — which is a reach defect in the scanner, recorded here because
      // the finding it surfaced is real and the mechanism that surfaced it was luck.
      + ` · lead ${esc(pg.lead_trade ?? "—")} at <b>${pg.lead_actual_floors_per_week}</b> vs plan <b>${pg.planned_floors_per_week}</b> floors/wk`
      + ` · PPC <b>${Math.round((tp.ppc.ppc ?? 0) * 100)}%</b> (${tp.ppc.rating})</div>`;
    const rows = pg.rows.map((r) =>
      `<tr><td>${esc(r.trade)}</td><td style="text-align:right">${r.floors_done}/${r.planned_done}</td>`
      + `<td style="text-align:right;color:${color(r.status)}">${r.variance_floors > 0 ? "+" : ""}${r.variance_floors}</td>`
      + `<td style="text-align:right">${r.actual_floors_per_week}</td><td style="text-align:right">${r.planned_floors_per_week}</td></tr>`).join("");
    taktBody.innerHTML = head + (pg.rows.length
      ? `<table class="mini-table" style="margin-top:4px;width:100%;font-size:11px"><thead><tr>`
        + `<th scope="col">Trade</th><th scope="col" style="text-align:right">Done/plan</th><th scope="col" style="text-align:right">Var</th>`
        + `<th scope="col" style="text-align:right">Act fl/wk</th><th scope="col" style="text-align:right">Plan fl/wk</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<div class="meta">No completed floors yet — mark schedule activities complete (per trade) to track actual vs takt.</div>`);
  }).catch(() => { taktBody.innerHTML = `<div class="meta">actual-vs-takt unavailable</div>`; });
}

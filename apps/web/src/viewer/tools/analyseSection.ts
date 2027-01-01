import * as THREE from "three";

import { type ApiClient } from "../../api/client";
import { enqueueAndWait, isJobStillRunning } from "../../api/waitForJob";
import { LayerManager } from "../../tools/layers";
import { LogisticsOverlay } from "../draft/logisticsOverlay";
import { kvTable, resultNote, showResult } from "../../ui/result";
import { citedAnswerButton } from "./citedAnswer";
import { remotenessReading, sprinklerCell } from "./codeAnalysisRead";
import {
  sequenceCoverage, sequenceHeadline, sequenceTone, supportCoverageNote,
  unscheduledGuids, unscheduledPageNote, unscheduledRows,
} from "./sequenceClashRead";
import { codeReadinessButton } from "./codeReadiness";
import { recipeLogButton } from "./recipeLogTool";
import { escapeHtml, toast, withLoading } from "../../ui/feedback";
import { populate4dPanel } from "../fourD";
import type { LogisticsResource } from "../../api/client";

/**
 * R39-DECOMP-VIEWER — the code / cost / 4D analyse section, out of `app.ts`.
 *
 * `lastPoint` arrives as an ACCESSOR: it is a `let` in `app.ts` holding the last point clicked in the model, and every tool in here that places something reads it at CLICK time. A value would pin it to whatever was current when the panel was built.
 *
 * The body is byte-identical to what it replaced and deliberately NOT re-indented: re-indenting
 * risks silently changing the content of a multi-line template literal inside what is meant to be
 * a no-behaviour-change move. `tsc` is the parity gate for the threading; `toolsSplit.test.ts`,
 * which reads section SOURCE, is the gate for "no control was dropped" — this file is listed in
 * its `SECTION_SOURCES` for that reason.
 */

export interface AnalyseDeps {
  section: (key: string, title: string,
            opts?: { requires?: "project" | "sourceIfc"; tool?: boolean }) => HTMLElement | null;
  toolBtn2: (label: string, onClick: () => void) => HTMLButtonElement;
  api: ApiClient;
  pid: string;
  projectId: string | null;
  notify: (msg: string, kind?: "info" | "success" | "error") => void;
  /** ACCESSOR: `lastPoint` is a `let` in app.ts, read at click time by the placement tools. */
  lastPoint: () => THREE.Vector3 | null;
  /**
   * A REF, not an accessor — and the distinction is the point.
   *
   * The 4D playback teardown is the one piece of state this section **writes** as well as reads
   * (`fourD.dispose = populate4dPanel(...)`, then `dispose4d?.(); dispose4d = null` on close). A getter
   * cannot express a write, and moving the `let` into this module would change its lifetime: it
   * lives in the viewer-app closure and must survive `buildToolsPanel` running again on a persona
   * change. So ownership stays in `app.ts` and a mutable ref crosses the seam.
   *
   * **This is the only place the moved body is not byte-identical** — two lines now say
   * `fourD.dispose` where they said `dispose4d`. Stated rather than buried, because "verbatim move"
   * is a claim and this is its one exception.
   */
  fourD: { dispose: (() => void) | null };
  container: HTMLElement;
  logisticsOverlay: LogisticsOverlay;
  layerMgr: LayerManager;
  refreshIssues: () => Promise<void | boolean>;
}

export function buildAnalyseSection(d: AnalyseDeps): void {
  const { section, toolBtn2, api, pid, projectId, notify, container, logisticsOverlay,
          layerMgr, refreshIssues, fourD } = d;
  // NOT a value. `d.lastPoint()` here would pin the point to whatever was current when the panel was
  // BUILT — which is null, because the panel is built before the user has clicked anything. Caught by
  // tools/accessorNotCollapsed.test.ts, which found this in three sections at once, each under a
  // docstring explaining why it could not happen.
  const lastPoint = () => d.lastPoint();
        const b = section("analyse", "Analyze & Coordinate · code, cost & 4D", { requires: "sourceIfc", tool: true });
        if (!b) return;
        const out = document.createElement("div"); out.className = "meta"; out.style.marginTop = "4px";
        b.appendChild(toolBtn2("🏗 Site logistics (4D timeline)", async () => {
          if (!projectId) { notify("connect a project first", "error"); return; }
          let resources: LogisticsResource[];
          try { resources = (await api.getLogistics(pid)).resources; }
          catch { toast("Could not load logistics", "error"); return; }
          logisticsOverlay.render(resources); logisticsOverlay.showAll();
          showResult("Site logistics — time-phased on the 4D timeline", (body) => {
            body.appendChild(resultNote(`Temporary construction resources (cranes / laydown / gates / fencing / haul routes) placed in project coordinates with a schedule window — they show + hide as the timeline advances. Click in the model first to set a point, then add a resource there. <b>${resources.length}</b> placed.`, "ok"));
            const list = document.createElement("div"); list.style.margin = "6px 0";
            const status = document.createElement("div"); status.className = "meta"; status.style.marginTop = "6px";
            const draw = () => {
              list.innerHTML = "";
              resources.forEach((r, i) => {
                const row = document.createElement("div"); row.className = "selset-row";
                const s = document.createElement("span"); s.className = "selset-name"; s.style.cursor = "default";
                s.textContent = `${r.kind} · ${r.label || r.id}${r.start ? ` · ${r.start}→${r.end || "…"}` : ""}`;
                const del = document.createElement("button"); del.className = "selset-del"; del.textContent = "✕";
                del.onclick = () => { resources.splice(i, 1); logisticsOverlay.render(resources); draw(); };
                row.append(s, del); list.appendChild(row);
              });
              if (!resources.length) { const e = document.createElement("div"); e.className = "meta"; e.textContent = "No resources yet."; list.appendChild(e); }
            };
            draw(); body.appendChild(list);
            // add form
            const form = document.createElement("div"); form.style.cssText = "display:flex;flex-wrap:wrap;gap:2px;align-items:center;margin:6px 0";
            const kind = document.createElement("select"); kind.className = "portal-filter"; kind.style.cssText = "font-size:12px;margin:2px";
            for (const k of ["crane", "hoist", "laydown", "gate", "fence", "haul_route", "trailer", "parking"]) { const o = document.createElement("option"); o.value = k; o.textContent = k; kind.appendChild(o); }
            const mk = (ph: string) => { const i = document.createElement("input"); i.className = "portal-filter"; i.placeholder = ph; i.style.cssText = "font-size:12px;margin:2px;flex:0 1 110px;min-width:0"; return i; };
            const label = mk("label"); const startI = mk("start YYYY-MM-DD"); const endI = mk("end YYYY-MM-DD");
            const add = document.createElement("button"); add.className = "mini-btn"; add.textContent = "＋ at last point";
            add.onclick = () => {
              const lp = lastPoint();
              if (!lp) { notify("click a point in the model first", "error"); return; }
              const id = `r${Date.now().toString(36)}`;
              const e = lp.x, n = -lp.z;                 // world (E, y, -N) → E, N
              const r: LogisticsResource = { id, kind: kind.value, label: label.value.trim() || kind.value, position: [e, n, 0], start: startI.value.trim() || undefined, end: endI.value.trim() || undefined };
              if (kind.value === "crane") r.radius = 25;
              resources.push(r); logisticsOverlay.render(resources); label.value = ""; draw();
              status.textContent = `added ${kind.value} at E ${e.toFixed(1)}, N ${n.toFixed(1)}`;
            };
            form.append(kind, label, startI, endI, add); body.appendChild(form);
            // time-phase + save
            const actions = document.createElement("div"); actions.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;align-items:center";
            const dateI = mk("show at date"); dateI.style.flex = "0 1 130px";
            const phase = document.createElement("button"); phase.className = "mini-btn"; phase.textContent = "⏱ Show at date";
            phase.onclick = async () => {
              try { const st = await api.putLogistics(pid, resources).then(() => api.logisticsState(pid, dateI.value.trim() || undefined));
                logisticsOverlay.showActive(new Set(st.active.map((x) => x.id)));
                status.textContent = `${st.active_count} of ${st.total} active${st.date ? ` on ${st.date}` : ""}`;
              } catch (e) { notify((e as Error).message, "error"); }
            };
            const showAll = document.createElement("button"); showAll.className = "mini-btn"; showAll.textContent = "👁 Show all";
            showAll.onclick = () => { logisticsOverlay.showAll(); status.textContent = ""; };
            const save = document.createElement("button"); save.className = "mini-btn on"; save.textContent = "💾 Save";
            save.onclick = async () => { try { await api.putLogistics(pid, resources); notify("logistics saved", "success"); } catch (e) { notify((e as Error).message, "error"); } };
            actions.append(dateI, phase, showAll, save); body.append(actions, status);
          });
        }));
        b.appendChild(toolBtn2("⏱ 4D construction sequence (playback)", () => {
          if (!projectId) { notify("connect a project first", "error"); return; }
          // teardown rides the modal's onClose (✕/Esc/backdrop/replaced) — stops the play timer and
          // restores visibility, so closing mid-play never leaves the model isolated (HARDEN-2 B5).
          showResult("4D construction sequence", (body) => {
            fourD.dispose = populate4dPanel(body, { api, pid, layers: layerMgr, notify });
          }, () => { fourD.dispose?.(); fourD.dispose = null; });
        }));
        b.appendChild(toolBtn2("🔀 Sequence clash (4D · space + support)", () => withLoading(container, "Checking sequence clashes", async () => {
          let r;
          try { r = await api.sequenceClash(pid); }
          catch { toast("Needs a project with a schedule", "error"); return; }
          // `clean` is true of the activities the engine COULD analyse AND the support pairs it
          // could DATE — two populations with different coverage, and until SEQ-UNSCHED only the
          // first reached this line. `sequenceClashRead` holds both, with the measured fixture:
          // 2 pairs, 0 dated, `clean: true` printed here as a bare "clean" in green.
          out.textContent = sequenceHeadline(r);
          showResult("Sequence clash — space contention + install-before-support", (body) => {
            body.appendChild(resultNote(
              `${r!.analyzed} dated locatable activit${r!.analyzed === 1 ? "y" : "ies"} · `
              + `<b>${r!.finding_count}</b> space contention · <b>${r!.support_finding_count}</b> install-before-support`
              + (r!.support_pairs
                ? ` · support dated on <b>${r!.support_evaluated}</b> of ${r!.support_pairs} pair(s)`
                : "")
              + `.`,
              // Green requires BOTH populations complete. As shipped this read
              // `clean && !skipped_count`, so a project whose every support pair was undated
              // painted var(--status-good) under the word "clean".
              sequenceTone(r!)));
            if (r!.skipped_count) {
              // The engine names WHY each one was skipped, which makes the gap fixable rather than
              // merely reported — every reason is a missing field on a schedule activity.
              const why = new Map<string, number>();
              for (const s of r!.skipped) why.set(s.reason, (why.get(s.reason) ?? 0) + 1);
              body.appendChild(resultNote(
                `<b>${r!.skipped_count}</b> activit${r!.skipped_count === 1 ? "y was" : "ies were"} `
                + `not checked at all: `
                + [...why].map(([reason, count]) => `${count} ${escapeHtml(reason)}`).join(" · ")
                + `. Sequence clash can only see activities with a location and both dates.`,
                "warn"));
            }
            if (r!.findings.length) {
              body.appendChild(kvTable(r!.findings.slice(0, 40).map((f) => ({
                k: f.location,
                v: `${f.a.trade} × ${f.b.trade} · ${f.overlap_days}d · ${f.window.start}→${f.window.finish}`,
              }))));
            }
            if (r!.support_findings.length) {
              body.appendChild(kvTable(r!.support_findings.slice(0, 40).map((f) => ({
                k: f.grade,
                v: `${f.supported.name || f.supported.guid} @ ${f.supported.start} before `
                  + `${f.support.name || f.support.guid} finishes ${f.support.finish}`,
              }))));
              const guids = [...new Set(r!.support_findings.flatMap(
                (f) => [f.support.guid, f.supported.guid]))];
              if (guids.length) {
                body.appendChild(toolBtn2(`◎ Isolate ${guids.length} sequenced element(s)`,
                  () => { void layerMgr.isolateGuids(guids); }));
              }
            }
            // The pairs the support half could not reach, and WHICH GUIDs they are: the count was
            // already on screen and a count says there is work without saying where it is.
            const cover = supportCoverageNote(r!);
            if (cover) {
              body.appendChild(resultNote(escapeHtml(cover),
                sequenceCoverage(r!).supportVacuous ? "warn" : ""));
              const rows = unscheduledRows(r!);
              if (rows.length) body.appendChild(kvTable(rows));
              const page = unscheduledPageNote(r!);
              if (page) body.appendChild(resultNote(escapeHtml(page), ""));
              const undated = unscheduledGuids(r!);
              if (undated.length) {
                body.appendChild(toolBtn2(`◎ Isolate ${undated.length} element(s) in undated pairs`,
                  () => { void layerMgr.isolateGuids(undated); }));
              }
            }
            body.appendChild(resultNote(r!.not_covered, ""));
            // The engine's own account of which populations `clean` ruled on. Rendered rather than
            // paraphrased — the asymmetry between `skipped` and `support_unscheduled` is a design
            // decision and the engine is where it is decided.
            body.appendChild(resultNote(escapeHtml(r!.clean_scope), ""));
          });
        })));
        b.appendChild(toolBtn2("🏛 Occupancy & egress (IBC pre-check)", () => withLoading(container, "Computing occupancy load + egress", async () => {
          let r;
          try { r = await api.codecheckEgress(pid); }
          catch { toast("Needs a source IFC with IfcSpaces", "error"); return; }
          const load = r.building.occupant_load;
          out.textContent = `${load} occ · egress ${r.egress.adequate === false ? "SHORT" : "ok"}`;
          showResult("Occupancy load & egress — IBC pre-check", (body) => {
            body.appendChild(resultNote(`Computed from <b>${r!.building.spaces}</b> spaces + doors — <b>${load}</b> total occupants over ${r!.building.area_ft2.toLocaleString()} ft². `
              + `Required egress width <b>${r!.egress.required_width_in} in</b> vs <b>${r!.egress.provided_width_in} in</b> provided → `
              + `<b>${r!.egress.adequate == null ? "n/a" : r!.egress.adequate ? "adequate" : "SHORT — add egress width"}</b>.`,
              r!.egress.adequate === false ? "bad" : "ok"));
            if (r!.building.spaces_missing_area) body.appendChild(resultNote(`${r!.building.spaces_missing_area} space(s) have no floor-area quantity and were skipped — add areas for a complete count.`, ""));
            if (r!.by_occupancy.length) body.appendChild(kvTable(r!.by_occupancy.map((o) => ({ k: `${o.occupancy} (1:${o.factor} ${o.basis})`, v: `${o.load} occ · ${o.spaces} space(s) · ${o.area_ft2.toLocaleString()} ft²` }))));
            if (r!.doors.below_min_32in) {
              body.appendChild(resultNote(`${r!.doors.below_min_32in} of ${r!.doors.checked} doors are below the 32 in (0.81 m) minimum clear width (IBC 1010.1.1).`, "bad"));
              body.appendChild(toolBtn2("◎ Isolate narrow doors in 3D", () => { void layerMgr.isolateGuids(r!.doors.fail_guids); }));
            }
            const twoExit = r!.spaces.filter((s) => s.needs_2_exits);
            if (twoExit.length) body.appendChild(resultNote(`${twoExit.length} space(s) exceed 49 occupants → two exits required (IBC 1006.2): ${twoExit.slice(0, 6).map((s) => s.name || "space").join(", ")}${twoExit.length > 6 ? "…" : ""}.`, ""));
            body.appendChild(resultNote(r!.disclaimer + " Cited: " + r!.citations.join("; ") + ".", ""));
            const nFindings = r!.doors.below_min_32in + (r!.egress.adequate === false ? 1 : 0) + r!.spaces.filter((s) => s.needs_2_exits).length;
            if (nFindings) {
              const bcf = toolBtn2(`📌 Promote ${nFindings} finding${nFindings === 1 ? "" : "s"} to BCF issues`, async () => {
                try { const res = await api.codecheckEgressBcf(pid); notify(`created ${res.created} BCF issue${res.created === 1 ? "" : "s"} — see the Issues panel`, "success"); await refreshIssues(); }
                catch (e) { notify((e as Error).message, "error"); }
              });
              bcf.title = "Create trackable BCF topics from the code findings (below-min doors, egress shortfall, two-exit spaces)";
              body.appendChild(bcf);
            }
          });
        })));
        // EGRESS-TRAVEL-DARK — IBC 1017 travel distance, which the tool ABOVE deliberately excludes
        // ("travel-distance / performance-based egress are out of scope", codecheck_egress.py). It
        // sits here, immediately after it, because the two together are what a plan reviewer needs
        // and the gap between them was invisible while one had a button and the other did not.
        // EGRESS-TRAVEL-DARK — IBC 1017 travel distance, which the tool ABOVE deliberately
        // excludes ("travel-distance / performance-based egress are out of scope",
        // codecheck_egress.py). It sits here, immediately after it, because the two together are
        // what a plan reviewer needs and the gap between them was invisible while one had a button
        // and the other did not. The card is rendered INSIDE the lazily-imported module: this file
        // is in the eager chunk and the thirty lines of card-building were what put the shell over
        // its budget, not the reading.
        b.appendChild(toolBtn2("🚪 Travel distance to exit (IBC 1017, routed)", () =>
          withLoading(container, "Routing travel distance over the floor plate", async () => {
            const { egressReading, renderEgressCard } = await import("./egressTravel");
            let r;
            try { r = await api.egressRoutes(pid); }
            catch (e) { toast((e as Error).message, "error"); return; }
            out.textContent = egressReading(r).kind === "refused" ? "not routed"
              : `${(r.over_limit ?? 0) + (r.unreachable ?? 0)} egress finding(s)`;
            renderEgressCard(r, { showResult, resultNote, kvTable, toolBtn2, esc: escapeHtml,
                                  isolate: (g) => { void layerMgr.isolateGuids(g); },
                                  planUrl: () => api.egressPlanUrl(pid) });
          })));
        const runCodeAnalysis = (jur: string) => withLoading(container, "Assembling the IBC code-analysis summary", async () => {
          let r;
          try { r = await api.codeAnalysis(pid, jur ? { jurisdiction: jur } : {}); }
          catch { toast("Needs a source IFC with IfcSpaces", "error"); return; }
          const ed = r.code_context.ibc_edition;
          out.textContent = `${r.occupancy.group} · ${r.construction_type.split(" ")[0]} · ${r.building.stories} st${ed ? ` · IBC ${ed}` : ""}`;
          showResult("Code analysis — permit-set G-series summary", (body) => {
            const cc = r!.code_context;
            body.appendChild(resultNote(`Code edition: <b>IBC ${cc.ibc_edition ?? "—"}</b> `
              + (cc.resolved ? `(${cc.jurisdiction} adoption, as-of ${cc.as_of})` : "(national baseline — enter your state below)")
              + `. <i>${cc.verify}</i>`, cc.resolved ? "ok" : ""));
            body.appendChild(resultNote(`The IBC <b>code-analysis summary</b> a permit set carries on its G-series code sheet, assembled from the model. `
              + `Verify allowable area/height against the actual Table 506.2 with the AHJ.`, "ok"));
            body.appendChild(kvTable([
              { k: "Occupancy group", v: `${r!.occupancy.group}${r!.occupancy.primary && r!.occupancy.primary !== "—" ? ` — ${r!.occupancy.primary}` : ""}` },
              { k: "Occupancy mix", v: r!.occupancy.mix.length ? r!.occupancy.mix.join(", ") : "—" },
              { k: "Construction type", v: r!.construction_type },
              // SPRINKLER-UNASKED: this read `r.sprinklered ? "yes" : "no"` over a value this panel
              // has never sent and the route defaulted to `false` — so every model ever analysed here
              // printed "no", and the §506/§504 increase read "not applied" on every project. The
              // three-state reading lives in `codeAnalysisRead.ts` so something can assert it.
              { k: "Sprinklered (NFPA-13)", v: sprinklerCell(r!).text },
              { k: "Stories", v: String(r!.building.stories) },
              { k: "Gross area", v: `${r!.building.gross_area_ft2.toLocaleString()} ft²` },
              { k: "Computed occupant load", v: `${r!.building.occupant_load} occ` },
            ]));
            body.appendChild(resultNote(`Egress width required <b>${r!.egress.required_width_in} in</b> vs <b>${r!.egress.provided_width_in} in</b> provided → `
              + `<b>${r!.egress.adequate == null ? "n/a" : r!.egress.adequate ? "adequate" : "SHORT"}</b>. `
              + `Doors checked ${r!.doors.checked}${r!.doors.below_min_32in ? ` · ${r!.doors.below_min_32in} below 32 in` : ""}.`,
              r!.egress.adequate === false || r!.doors.below_min_32in ? "bad" : "ok"));
            if (r!.occupant_load_by_occupancy.length) body.appendChild(kvTable(r!.occupant_load_by_occupancy.map((o) => ({ k: o.occupancy, v: `${o.load} occ · ${o.area_ft2.toLocaleString()} ft²` }))));
            // EXIT-REMOTE: remoteness of the exits, measured from the model's own stairs. Rendered
            // ABOVE allowable area because it is the only life-safety verdict on this panel, and the
            // withheld verdict is shown as the open question it is rather than folded into a pass.
            // `storey` names and the engine's note are file-derived free text reaching an innerHTML
            // sink, so the whole headline is escaped.
            const xr = remotenessReading(r!.exit_separation);
            body.appendChild(resultNote(escapeHtml(xr.headline), xr.tone));
            body.appendChild(resultNote(escapeHtml(`Coverage: ${xr.coverage}.`), ""));
            body.appendChild(resultNote(`<b>Allowable area & height</b> — ${r!.allowable.note} Sprinkler increase: <b>${r!.allowable.sprinkler_increase}</b>. `
              + `Governing sections: ${r!.allowable.sections.join("; ")}.`, ""));
            // CODE-1/3: set the jurisdiction → re-run the analysis edition-aware (cites the adopted IBC).
            const jurWrap = document.createElement("div"); jurWrap.style.cssText = "display:flex;gap:6px;align-items:center;margin:6px 0";
            const jurLbl = document.createElement("span"); jurLbl.className = "meta"; jurLbl.textContent = "Jurisdiction (US state):";
            const jurIn = document.createElement("input"); jurIn.className = "portal-filter"; jurIn.placeholder = "e.g. CA"; jurIn.maxLength = 2; jurIn.value = cc.jurisdiction || ""; jurIn.style.cssText = "width:80px;font-size:12px";
            const jurBtn = document.createElement("button"); jurBtn.className = "mini-btn"; jurBtn.textContent = "↻ Re-check for this state";
            jurBtn.onclick = () => { void runCodeAnalysis(jurIn.value.trim().toUpperCase()); };
            jurIn.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); void runCodeAnalysis(jurIn.value.trim().toUpperCase()); } };
            jurWrap.append(jurLbl, jurIn, jurBtn); body.appendChild(jurWrap);
            body.appendChild(resultNote(r!.disclaimer, ""));
          });
        });
        // CODE-READY-DARK: the PRESENCE-only half of the code pre-check, beside the depth layer
        // above it. `/elements/code-check` had no client caller, and its summary silently drops
        // every rule whose subject class is absent from the model.
        b.appendChild(codeReadinessButton({ toolBtn2, api, pid, container, layerMgr, toast }));
        // CITED-ASK-DARK: the answer whose every claim traces to the GUIDs it came from, which no
        // screen called. Here rather than beside the Query-select tool it extends, because
        // `qaSection.ts` sits one line under its size pin — the ratchet's whole point is that the
        // next feature finds another home rather than spending the last line.
        b.appendChild(citedAnswerButton({ toolBtn2, api, pid, container, notify }));
        b.appendChild(toolBtn2("🏛 Code analysis (G-series summary)", () => { void runCodeAnalysis(""); }));
        // CLASSIFY-DARK: all three `/classify/*` routes had no client method, and were invisible to
        // the reachability gate in three DIFFERENT ways — `proposals` frozen in `KNOWN_UNCALLED`,
        // `coverage` in `LEAF_COLLISION_BLIND`, and `plan` below `MIN_SEGMENT` so it appeared in no
        // list at all. *One capability's parts in three frozen lists each read as somebody else's
        // gap.* Whole body behind the import: this file is in the eager chunk.
        const runClassify = (system: string) =>
          withLoading(container, "Reading the model's classification coverage", async () => {
            const m = await import("./classifyAssist");
            let r;
            try { r = await api.classifyCoverage(pid, system); }
            catch (e) { toast((e as Error).message, "error"); return; }
            out.textContent = `${r.classified_pct ?? "—"}% coded · ${r.unmapped} unmapped`;
            m.renderClassifyCard(r, {
              showResult, resultNote, kvTable, toolBtn2, esc: escapeHtml, notify,
              isolate: (g) => { void layerMgr.isolateGuids(g); },
              proposals: (sys, basis) => api.classifyProposals(pid, sys, { basis }),
              plan: (accept, sys) => api.classifyPlan(pid, accept, sys),
              apply: (steps) => api.editBatch(pid, steps).then(() => undefined),
              reload: (sys) => { void runClassify(sys); },
            });
          });
        b.appendChild(toolBtn2("🏷 Classification coverage (cost codes)",
                               () => { void runClassify("masterformat"); }));
        // CODE-EBC — existing-building scope classifier (IEBC Work Area Method), inferred from phasing
        const runEbc = (jur: string) => withLoading(container, "Classifying the existing-building scope (IEBC)", async () => {
          let r;
          try { r = await api.ebcClassify(pid, { infer: true, ...(jur ? { jurisdiction: jur } : {}) }); }
          catch { toast("Needs a source IFC to infer scope from phasing", "error"); return; }
          out.textContent = r.classification ? `${r.classification}${r.code.edition ? ` · IEBC ${r.code.edition}` : ""}` : "no scope";
          showResult("Existing-building scope — IEBC Work Area Method", (body) => {
            body.appendChild(resultNote(`Inferred from the model's <b>phasing</b> (existing vs new/demolish). `
              + `The IEBC governs renovation/adaptive-reuse; this classifies the <b>scope of work</b> → which provisions apply.`, ""));
            if (!r!.ok) {
              body.appendChild(resultNote(r!.reason || "No scope classified.", "bad"));
            } else {
              body.appendChild(resultNote(`Classification: <b>${r!.classification}</b>`
                + (r!.work_area_pct != null ? ` · work area ≈ <b>${Math.round(r!.work_area_pct)}%</b>` : "")
                + `. <span class="meta">${r!.gist || ""}</span>`, "ok"));
              body.appendChild(resultNote(`Compliance method: <b>${r!.method}</b> (${r!.method_cite}). `
                + `Code edition: <b>IEBC ${r!.code.edition ?? "—"}</b> `
                + (r!.code.adoption_resolved ? `(${r!.code.jurisdiction} adoption)` : "(national baseline — set your state below)")
                + `.`, r!.code.adoption_resolved ? "ok" : ""));
              if (r!.applies?.length) body.appendChild(kvTable(r!.applies.map((a) => ({ k: a.classification, v: `${a.section} · ${a.requirements}` }))));
              if (r!.basis?.length) body.appendChild(resultNote(`<b>How this was inferred:</b> ${r!.basis.join(" ")}`, ""));
              if (r!.notes?.length) body.appendChild(resultNote(r!.notes.join(" "), ""));
            }
            // jurisdiction re-check (edition-aware) — mirror the code-analysis flow
            const jurWrap = document.createElement("div"); jurWrap.style.cssText = "display:flex;gap:6px;align-items:center;margin:6px 0";
            const jurLbl = document.createElement("span"); jurLbl.className = "meta"; jurLbl.textContent = "Jurisdiction (US state):";
            const jurIn = document.createElement("input"); jurIn.className = "portal-filter"; jurIn.placeholder = "e.g. CA"; jurIn.maxLength = 2; jurIn.value = r!.code.jurisdiction || ""; jurIn.style.cssText = "width:80px;font-size:12px";
            const jurBtn = document.createElement("button"); jurBtn.className = "mini-btn"; jurBtn.textContent = "↻ Re-check for this state";
            jurBtn.onclick = () => { void runEbc(jurIn.value.trim().toUpperCase()); };
            jurIn.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); void runEbc(jurIn.value.trim().toUpperCase()); } };
            jurWrap.append(jurLbl, jurIn, jurBtn); body.appendChild(jurWrap);
            body.appendChild(resultNote(r!.disclaimer, ""));
          });
        });
        b.appendChild(toolBtn2("🏚 Existing-building code (IEBC scope)", () => { void runEbc(""); }));
        // EST-1 — rough labour cost + duration from the model's quantities (productivity rates)
        b.appendChild(toolBtn2("💰 Cost estimate (labour · material · equipment)", () => withLoading(container, "Queueing cost estimate", async () => {
          let e;
          try {
            e = await enqueueAndWait(api, pid, "labor_estimate", {
              loading: "commercial", rate: 25, full: true,
            }) as Awaited<ReturnType<ApiClient["laborEstimate"]>>;
          } catch (err) { if (isJobStillRunning(err)) throw err; toast("Needs a source IFC", "error"); return; }
          const grand = e.total_cost ?? e.total_labor_cost;
          out.textContent = `${e.total_man_hours.toLocaleString()} mh · $${Math.round(grand).toLocaleString()}`;
          showResult("Cost estimate — productivity rates", (body) => {
            body.appendChild(resultNote(`Rough <b>cost</b> takeoff from the model (${e!.line_count} activity(ies), `
              + `${e!.loading} loading ×${e!.loading_factor}, $${e!.hourly_rate}/hr labour): `
              + `<b>${e!.total_man_hours.toLocaleString()} man-hours</b>.`, e!.line_count ? "ok" : ""));
            if (!e!.line_count) body.appendChild(resultNote("No estimable quantities yet — author walls / slabs / columns.", ""));
            if (e!.has_material_equipment) {
              body.appendChild(kvTable([
                { k: "Labour", v: `$${Math.round(e!.total_labor_cost).toLocaleString()}` },
                { k: "Material", v: `$${Math.round(e!.total_material_cost ?? 0).toLocaleString()}` },
                { k: "Equipment", v: `$${Math.round(e!.total_equipment_cost ?? 0).toLocaleString()}` },
                { k: "Total (excl. overhead/profit)", v: `$${Math.round(e!.total_cost ?? 0).toLocaleString()}`, strong: true },
              ]));
            }
            if (e!.lines.length) {
              body.appendChild(kvTable(e!.lines.map((l) => ({
                k: `${l.activity.replace(/_/g, " ")} (${l.group})`,
                v: `${l.quantity} ${l.unit} → ${l.man_hours} mh · ${l.crew_days} cd`
                  + (l.line_total != null ? ` · $${Math.round(l.line_total).toLocaleString()}` : ` · $${Math.round(l.labor_cost).toLocaleString()}`) }))));
            }
            body.appendChild(resultNote(e!.note, ""));
          });
        })));
        b.appendChild(toolBtn2("⚡ Envelope energy (UA · EUI)", () => withLoading(container, "Queueing envelope energy", async () => {
          let e;
          try {
            e = await enqueueAndWait(api, pid, "energy_analyze") as unknown as Awaited<ReturnType<ApiClient["energy"]>>;
          } catch (err) { if (isJobStillRunning(err)) throw err; toast("Needs a source IFC", "error"); return; }
          // GROUND-DATUM. `eui_kwh_m2_yr` is `total_annual / conditioned_floor_area`, and when that
          // denominator is zero the engine returns **0.0**, which this panel printed in GREEN as
          // "EUI 0". *An EUI of zero reads as a perfect building, not as a sum nobody could do.*
          // The engine has always known; `basis.eui_meaningful` is what says so, and until this
          // change nothing on the page read it. Blank projects hit exactly this: the drawing datum
          // used to supply a bogus 900 m² footprint, so the number looked plausible; now that the
          // datum is correctly excluded, a model with walls and no slab honestly has no area.
          const ok = e.basis?.eui_meaningful !== false;
          out.textContent = ok ? `EUI ${e.eui_kwh_m2_yr} kWh/m²·yr` : "EUI — not computed";
          showResult("Envelope energy — UA + degree-day", (body) => {
            body.appendChild(resultNote(
              ok ? `Annual <b>${Math.round(e!.annual_kwh.total).toLocaleString()} kWh</b> · EUI <b>${e!.eui_kwh_m2_yr}</b> kWh/m²·yr.`
                 : `<b>EUI could not be computed.</b> ${escapeHtml(e!.basis?.note ?? "The conditioned floor area came out as zero.")}`,
              ok ? "ok" : "warn"));
            body.appendChild(kvTable([
              { k: "Heating load", v: `${e!.loads.design_heating_kw} kW` },
              { k: "Cooling load", v: `${e!.loads.design_cooling_kw} kW` },
              { k: "Heating (annual)", v: `${Math.round(e!.annual_kwh.heating).toLocaleString()} kWh` },
              { k: "Cooling (annual)", v: `${Math.round(e!.annual_kwh.cooling).toLocaleString()} kWh` },
              // The basis sits in the table on EVERY path, not only the bad one: a reader who
              // wants to know what the figure was measured over should not have to break it first.
              { k: "Conditioned area from", v: e!.basis?.floor_area_from ?? "—" },
              { k: "Drawing datums excluded", v: String(e!.basis?.datums_excluded ?? 0) },
            ]));
          });
        })));
        // RFI-0 NL-QA — ask a plain-language question, get a cited answer from the model's own data
        const qaWrap = document.createElement("div");
        qaWrap.style.cssText = "display:flex;gap:4px;margin:4px 2px";
        const qaInput = document.createElement("input");
        qaInput.type = "text";
        qaInput.placeholder = "Ask: what governs <element>? · what's blocking approval?";
        qaInput.style.cssText = "flex:1;min-width:0;font-size:11px;padding:3px 6px";
        qaInput.setAttribute("aria-label", "Ask a question about the model");
        const qaBtn = document.createElement("button");
        qaBtn.className = "tool-btn"; qaBtn.textContent = "Ask"; qaBtn.style.cssText = "font-size:11px;padding:3px 10px";
        const askQa = () => {
          const q = qaInput.value.trim();
          if (!q) return;
          void withLoading(container, "Asking the model", async () => {
            let r;
            try { r = await api.rfiQa(pid, q); }
            catch { toast("Needs a source IFC", "error"); return; }
            out.textContent = r.answer.slice(0, 60);
            showResult("Ask the model — cited answer", (body) => {
              body.appendChild(resultNote(r!.answer, r!.ready === false ? "bad" : "ok"));
              if (r!.citations.length) {
                body.appendChild(kvTable(r!.citations.map((c) => ({ k: c.kind, v: c.ref }))));
                const guids = r!.citations.flatMap((c) => c.guids || []);
                if (guids.length) body.appendChild(toolBtn2(`◎ Isolate ${guids.length} cited element(s)`, () => { void layerMgr.isolateGuids(guids); }));
              }
              body.appendChild(resultNote(r!.disclaimer, ""));
            });
          });
        };
        qaBtn.onclick = askQa;
        qaInput.onkeydown = (e) => { if (e.key === "Enter") askQa(); };
        qaWrap.append(qaInput, qaBtn);
        // RECIPE-LOG-DARK — the edit-recipe log reader. Two placements were wrong before this one.
        // The authoring section is where the capability belongs by SUBJECT, and it sets
        // `dataset.cap = "edit"` on its whole group, while `/recipes/log` is VIEWER-gated: mounting
        // it there makes a read reachable for everyone who does not need it and nobody who does.
        // `qaSection.ts` is the right gate and sits at its extraction ratchet in
        // `services/api/test_file_sizes.py`, and **a ratchet is not raised to accommodate a mount**.
        // Both sections render under the same "Analyze & Coordinate" heading, so the user-visible
        // home is the same one either way.
        b.appendChild(recipeLogButton({ api, pid, notify, toolBtn2 }));
        b.appendChild(qaWrap);
        b.appendChild(out);
}

import type { ApiClient, ProformaResult, FinancialStatements, StatementLine, Appraisal } from "../api/client";
import { escapeHtml } from "../ui/feedback";
import { askText } from "../ui/prompt";
import { signedBars, donut, lineChart, stackedBar, tornado, groupedBar, money as cmoney } from "../ui/charts";
import { showQrModal } from "../ui/qr";
import { provenanceLine } from "./provenanceLine";
import { drawPackageLines } from "./drawPackage";
import { money, pct } from "./format";
import { renderMassingTab } from "./massingTab";
import { basisNote, disciplineRows, SYNC_CSS, syncFailure, vintageNote } from "./modelSyncCard";
import { areaRows, occupancyLine, occupancyText } from "./rentRollBasis";
import { applyLandBasis, landBasis, renderResidualLandCard, type LandLine } from "./residualLandCard";
import { renderAdmissibilityCard } from "./admissibilityCard";
import { renderAuthorityCard } from "./authorityCard";
import { renderCompTierCard } from "./compTierCard";
import { renderCovenantCard } from "./covenantCard";
import { renderDecisionGateCard } from "./decisionGateCard";
import { renderHoldSellCard } from "./holdSellCard";
import { renderRentRollQuality } from "./rentRollQuality";
import {
  governanceReading, IMMUTABLE_STATES, renderGovernanceCard, type ReviewAction, type ReviewStatus,
} from "./scenarioGovernance";
import { renderSupplyCard } from "./supplyCard";
import { renderT12Card } from "./t12Card";
import { renderTestFitTab } from "./testfitTab";
import { downloadPostedPdf, camStatementPath } from "../api/downloadPdf";
import { toast } from "../ui/feedback";
import { degenerate, drawScope, histogram, probReading, undefinedNote } from "./mcRead";
import { type Tone, TONE_CSS, basisLine, investorRows, returnsLine, splitNote, uncalledNote } from "./waterfallRead";
import {
  TONE_CSS as CAP_TONE, commitColumnTotal, commitHeadline, ownershipRows, workflowNote,
} from "./capTableRead";

/**
 * Real-estate development finance (Proforma) view — edit the key deal drivers, solve live,
 * and read the capital stack, returns and JV waterfall. Spreadsheet-familiar but live: the
 * pure Python engine solves S&U (with interest-reserve circularity), construction loan,
 * XIRR/NPV/EM and the waterfall server-side in <100ms.
 */
const DEFAULT = {
  timing: { construction_months: 18, leaseup_months: 12, hold_years: 5, start_date: "2026-01-01" },
  cost_lines: [
    { category: "land", name: "Land", amount: 4_000_000, curve: "upfront", start_month: 0, end_month: 0 },
    { category: "hard", name: "Construction", amount: 20_000_000, curve: "scurve", start_month: 1, end_month: 17 },
    { category: "soft", name: "Soft costs", amount: 3_000_000, curve: "linear", start_month: 0, end_month: 17 },
    { category: "contingency", name: "Contingency", amount: 1_000_000, curve: "scurve", start_month: 1, end_month: 17 },
  ],
  debt: { ltc: 0.65, rate: 0.085, points: 0.01, funding: "equity_first", max_ltv: null as number | null, min_dscr: null as number | null },
  equity: { lp_pct: 0.9, gp_pct: 0.1 },
  // COMMERCIAL-OCC: `commercial_income_annual` is ground-floor BASE RENT and takes `commercial_occ`,
  // its own occupancy — it must not ride the residential lease-up curve or `stabilized_occ`, which a
  // shop on a ten-year lease has nothing to do with. `other_income_annual` stays ancillary (parking,
  // laundry, storage) and does still follow residents.
  operations: { potential_rent_annual: 3_600_000, other_income_annual: 120_000, opex_annual: 1_300_000, reserves_annual: 0, stabilized_occ: 0.94, credit_loss_pct: 0.02, commercial_income_annual: 0, commercial_occ: 1 },
  exit: { exit_cap: 0.055, selling_cost_pct: 0.02 },
  waterfall: { pref_rate: 0.08, style: "american", clawback: false, tiers: [{ hurdle: 0.12, lp: 0.8, gp: 0.2 }, { hurdle: 0.18, lp: 0.7, gp: 0.3 }, { hurdle: null, lp: 0.6, gp: 0.4 }] },
  discount_rate: 0.1,
};

// editable drivers: [label, path, kind] — kind 'pct' shows/edits as %
type Field = [string, string, "money" | "pct" | "num"];
const FIELDS: Field[] = [
  ["Land $", "cost_lines.0.amount", "money"],
  ["Hard cost $", "cost_lines.1.amount", "money"],
  ["Soft cost $", "cost_lines.2.amount", "money"],
  ["Contingency $", "cost_lines.3.amount", "money"],
  ["LTC", "debt.ltc", "pct"],
  ["Loan rate", "debt.rate", "pct"],
  ["Constr. months", "timing.construction_months", "num"],
  ["Hold years", "timing.hold_years", "num"],
  ["Rent / yr", "operations.potential_rent_annual", "money"],
  ["OpEx / yr", "operations.opex_annual", "money"],
  ["Reserves / yr", "operations.reserves_annual", "money"],
  ["Stab. occ", "operations.stabilized_occ", "pct"],
  // Editable because GROUND-USE SEEDS them from the drawn model, and a seeded assumption nobody can
  // override is the read-but-never-written shape this repo keeps closing. (`other_income_annual` is
  // still absent from this list — a pre-existing gap, left alone on purpose: one correction at a time.)
  ["Retail rent / yr", "operations.commercial_income_annual", "money"],
  ["Retail occ", "operations.commercial_occ", "pct"],
  ["Exit cap", "exit.exit_cap", "pct"],
  ["LP / GP", "equity.lp_pct", "pct"],
  ["Pref", "waterfall.pref_rate", "pct"],
];

function get(obj: any, path: string): any {
  return path.split(".").reduce((o, k) => o?.[k], obj);
}
function set(obj: any, path: string, val: any): void {
  const ks = path.split("."); const last = ks.pop()!;
  ks.reduce((o, k) => o[k], obj)[last] = val;
}

export class ProformaUI {
  private a = structuredClone(DEFAULT);
  private timer = 0;
  private lastResult?: ProformaResult;   // latest solve, for the Overview command center
  private overviewEl?: HTMLElement;       // the Overview tab's container (re-rendered on each solve)
  private memoryEl?: HTMLElement;         // R35 deal-memory strip — repainted on every hard-cost edit
  private basisEl?: HTMLElement;          // PF-INCOME-BASIS — income provenance, repainted with the rent
  private opsEpoch = 0;                   // OPS-REENTRY — which Operations render owns the host

  constructor(private root: HTMLElement, private api: ApiClient,
              private setStatus: (m: string) => void,
              private projectId: () => string | null = () => null) {}

  async init() {
    this.render();
    await this.solve();
  }

  private render() {
    this.root.innerHTML = `<div class="section-title">Proforma — development underwriting</div>`;
    const form = document.createElement("div"); form.className = "pf-form";
    for (const [label, path, kind] of FIELDS) {
      const wrap = document.createElement("label"); wrap.className = "pf-field";
      wrap.innerHTML = `<span>${escapeHtml(label)}</span>`;
      const inp = document.createElement("input"); inp.type = "number"; inp.step = "any";
      const raw = get(this.a, path);
      inp.value = String(kind === "pct" ? +(raw * 100).toFixed(3) : raw);
      inp.oninput = () => {
        const v = parseFloat(inp.value); if (isNaN(v)) return;
        set(this.a, path, kind === "pct" ? v / 100 : v);
        if (path === "equity.lp_pct") set(this.a, "equity.gp_pct", 1 - v / 100);
        clearTimeout(this.timer);
        // The deal-memory strip rides the SAME debounce as the solve, because it describes the same
        // numbers. It used to be painted once by `renderBudget()`, so editing "Hard cost $" left a
        // $/SF comparison on screen for the PREVIOUS hard cost — a number describing an input that is
        // no longer there, next to the one that replaced it.
        this.timer = window.setTimeout(() => { void this.solve(); this.refreshDealMemory(); this.refreshIncomeBasis(); }, 350);
      };
      wrap.appendChild(inp); form.appendChild(wrap);
    }
    // optional debt-sizing constraints (blank = off → loan sized by LTC only)
    const sizingField = (label: string, path: string, scale: number, placeholder: string) => {
      const wrap = document.createElement("label"); wrap.className = "pf-field";
      wrap.innerHTML = `<span>${escapeHtml(label)}</span>`;
      const inp = document.createElement("input"); inp.type = "number"; inp.step = "any"; inp.placeholder = placeholder;
      const raw = get(this.a, path);
      inp.value = raw == null ? "" : String(+(raw * scale).toFixed(3));
      inp.oninput = () => {
        const v = parseFloat(inp.value);
        set(this.a, path, inp.value.trim() === "" || isNaN(v) ? null : v / scale);
        clearTimeout(this.timer);
        this.timer = window.setTimeout(() => { void this.solve(); this.refreshDealMemory(); this.refreshIncomeBasis(); }, 350);
      };
      wrap.appendChild(inp); form.appendChild(wrap);
    };
    sizingField("Max LTV", "debt.max_ltv", 100, "off");
    sizingField("Min DSCR", "debt.min_dscr", 1, "off");
    // sticky returns summary bar — always visible, re-solved live (populated by renderResult)
    const bar = document.createElement("div"); bar.id = "pf-returns-bar"; bar.className = "pf-returns-bar";
    bar.innerHTML = `<span class="meta">Edit assumptions to solve the deal…</span>`;
    this.root.appendChild(bar);

    // sub-tabs — Overview is the executive command center (default landing), then the detail panels
    const TABS: [string, string][] = [["over", "Overview"], ["feas", "Feasibility"], ["cap", "Budget & Capital"],
                                      ["uw", "Underwriting"], ["fin", "Statements"], ["appr", "Valuation"],
                                      ["ops", "Operations"], ["asset", "Asset Mgmt"], ["inv", "Investors"], ["deliver", "Deliverables"]];
    const tabbar = document.createElement("div"); tabbar.className = "pf-subtabs";
    const sections: Record<string, HTMLElement> = {}; const tabBtns: Record<string, HTMLButtonElement> = {};
    for (const [key, label] of TABS) {
      const b = document.createElement("button"); b.className = "pf-subtab"; b.textContent = label; b.dataset.k = key;
      b.onclick = () => showTab(key); tabbar.appendChild(b); tabBtns[key] = b;
      const s = document.createElement("div"); s.className = "pf-section"; sections[key] = s;
    }
    this.root.appendChild(tabbar);
    for (const [key] of TABS) { const s = sections[key]; if (s) this.root.appendChild(s); }
    const showTab = (k: string) => {
      for (const [key] of TABS) { const s = sections[key]; const btn = tabBtns[key]; if (!s || !btn) continue; s.style.display = key === k ? "block" : "none"; btn.classList.toggle("active", key === k); }
      localStorage.setItem("pf-tab", k);
      if (k === "fin" && sections.fin) void this.renderStatements(sections.fin);   // (re)compute statements from the live deal
      if (k === "appr" && sections.appr) void this.renderAppraisal(sections.appr);  // tri-approach valuation + disposition
      if (k === "ops" && sections.ops) void this.renderOperations(sections.ops);   // hold-phase rent roll
      if (k === "asset" && sections.asset) void this.renderAssetMgmt(sections.asset); // reserve study + CIP + CAM true-up
      if (k === "inv" && sections.inv) void this.renderInvestors(sections.inv);    // cap table + capital + statements
    };
    // route each panel into its section by temporarily pointing this.root at the section
    const self = this as unknown as { root: HTMLElement };
    const into = (el: HTMLElement, fn: () => void) => { const r = self.root; self.root = el; try { fn(); } finally { self.root = r; } };
    this.overviewEl = sections.over; this.renderOverview();
    if (sections.feas) into(sections.feas, () => {
      this.renderMassing(); this.renderTestFit(); this.renderResidualLand(); this.renderProperty();
      // Beside the residual: what you can pay for the dirt is an argument about absorption, and
      // absorption is an argument about who else is delivering into the same window.
      renderSupplyCard(this.root, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
    });
    if (sections.cap) into(sections.cap, () => {
      this.renderBudget(); this.renderSourcesUses(); this.renderSpecialty();
      // Beside the facility it is about: renderSourcesUses prints the loan amount and its fees.
      renderCovenantCard(this.root, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
    });
    const uwSec = sections.uw;
    if (uwSec) into(uwSec, () => {
      uwSec.appendChild(form);
      const out = document.createElement("div"); out.id = "pf-out"; uwSec.appendChild(out);
      const sens = document.createElement("div"); sens.id = "pf-sens"; uwSec.appendChild(sens);
      const mc = document.createElement("div"); mc.id = "pf-mc"; uwSec.appendChild(mc);
      // COMPTIER-DARK, BEFORE the gates: the comps band is an INPUT to a value conclusion, and the
      // two cards below it are gates over conclusions. Reading order is inputs, then gates.
      renderCompTierCard(uwSec, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
      // The authority table is the gate on whether any figure on this tab should be trusted, so it
      // sits with the underwriting rather than beside one of the things it governs.
      renderAuthorityCard(uwSec, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
      // PROVENANCE-DARK: immediately before the decision gate, because the gate's FIRST check is
      // `sourced` — citation coverage against a floor — and this is the three-leg provenance verdict
      // that answers the same family of question at the deal level. Reading them in this order is
      // the order an IC reads them: can the record be cited, then is the package ready.
      renderAdmissibilityCard(uwSec, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
      // Last on the tab, because it is the gate over everything above it: the readiness check reads
      // the evidence the other cards produce rather than the conclusions they draw.
      renderDecisionGateCard(uwSec, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      });
      this.renderDraws();
    });
    if (sections.deliver) into(sections.deliver, () => { this.renderDeliverables(); this.renderModelLink(); });
    showTab(localStorage.getItem("pf-tab") || "over");
  }

  /** Statements tab: income statement · balance sheet · cash-flow statement · tax, from the live deal. */
  private async renderStatements(host: HTMLElement) {
    host.innerHTML = `<div class="meta">Computing financial statements…</div>`;
    let f: FinancialStatements;
    try { f = await this.api.financials(this.a); }
    catch (e) { host.innerHTML = `<div class="meta">Couldn't compute statements: ${escapeHtml((e as Error).message)}</div>`; return; }
    host.innerHTML = "";
    const a = f.assumptions;
    const note = document.createElement("div"); note.className = "meta"; note.style.marginBottom = "8px";
    note.innerHTML = `Tax basis — income <b>${(a.income_tax_rate * 100).toFixed(0)}%</b> · depreciation `
      + `<b>${a.depreciation_years}-yr</b> straight-line · capital gains <b>${(a.capital_gains_rate * 100).toFixed(0)}%</b> + NIIT `
      + `· recapture <b>${(a.recapture_rate * 100).toFixed(0)}%</b>. Estimate, not tax advice.`;
    host.appendChild(note);

    const stmt = (title: string, lines: StatementLine[]) => {
      const box = document.createElement("div"); box.className = "fin-card";
      box.innerHTML = `<div class="section-title" style="margin:0 0 4px">${escapeHtml(title)}</div>`;
      const t = document.createElement("table"); t.className = "fin-table";
      for (const ln of lines) {
        const tr = document.createElement("tr");
        if (ln.total) tr.className = "fin-total"; else if (ln.subtotal) tr.className = "fin-sub";
        tr.innerHTML = `<td>${escapeHtml(ln.label)}</td><td class="num">${money(ln.amount)}</td>`;
        t.appendChild(tr);
      }
      box.appendChild(t); return box;
    };
    const grid = document.createElement("div"); grid.className = "fin-grid"; host.appendChild(grid);

    // income statement (stabilized) + operating-by-year
    const isCard = stmt("Income statement — stabilized year", f.income_statement.lines);
    grid.appendChild(isCard);

    // two-sided budget (Uses | Sources)
    const tb = f.two_sided_budget;
    const budCard = document.createElement("div"); budCard.className = "fin-card";
    budCard.innerHTML = `<div class="section-title" style="margin:0 0 4px">Development budget — Uses &amp; Sources `
      + `${tb.balanced ? '<span class="badge" style="background:var(--accent-soft)">balanced</span>' : ""}</div>`;
    const two = document.createElement("div"); two.className = "fin-twoside";
    const col = (head: string, lines: StatementLine[], total: number) => {
      const c = document.createElement("table"); c.className = "fin-table";
      c.innerHTML = `<tr class="fin-sub"><td>${escapeHtml(head)}</td><td class="num"></td></tr>`
        + lines.map((l) => `<tr><td>${escapeHtml(l.label)}</td><td class="num">${money(l.amount)}</td></tr>`).join("")
        + `<tr class="fin-total"><td>Total</td><td class="num">${money(total)}</td></tr>`;
      return c;
    };
    two.append(col("Uses", tb.uses, tb.total_uses), col("Sources", tb.sources, tb.total_sources));
    budCard.appendChild(two); grid.appendChild(budCard);

    // balance sheet (final year)
    const bs = f.balance_sheet.by_year[f.balance_sheet.by_year.length - 1];
    if (bs) grid.appendChild(stmt(`Balance sheet — year ${bs.year} ${f.balance_sheet.balanced ? "✓" : "⚠"}`, [
      { label: "Land", amount: bs.assets.land },
      { label: "Improvements (net of depreciation)", amount: bs.assets.improvements_net },
      { label: "Capitalized financing", amount: bs.assets.capitalized_financing },
      { label: "Total assets", amount: bs.assets.total, total: true },
      { label: "Loan", amount: bs.liabilities.total },
      { label: "Paid-in capital", amount: bs.equity.paid_in_capital },
      { label: "Retained earnings", amount: bs.equity.retained_earnings },
      { label: "Liabilities + equity", amount: bs.liabilities.total + bs.equity.total, total: true },
    ]));

    // cash-flow statement
    const c = f.cash_flow_statement;
    grid.appendChild(stmt("Cash-flow statement (life)", [
      { label: "Operating (after-tax)", amount: c.operating.after_tax_operating_cash_flow, subtotal: true },
      { label: "Development cost", amount: c.investing.development_cost },
      { label: "Net sale proceeds", amount: c.investing.net_sale_proceeds },
      { label: "Sale tax", amount: c.investing.sale_tax },
      { label: "Investing", amount: c.investing.total, subtotal: true },
      { label: "Financing (net)", amount: c.financing.total, subtotal: true },
      { label: "Net change in cash", amount: c.net_change_in_cash, total: true },
    ]));

    // tax at sale
    const st = f.tax.sale;
    grid.appendChild(stmt("Tax at sale", [
      { label: "Net sale price", amount: st.net_sale },
      { label: "Adjusted basis", amount: st.adjusted_basis },
      { label: "Total gain", amount: st.total_gain, subtotal: true },
      { label: `Depreciation recapture (${(a.recapture_rate * 100).toFixed(0)}%)`, amount: st.recapture_tax },
      { label: "Capital-gains tax (+NIIT)", amount: st.capital_gains_tax },
      { label: "Total sale tax", amount: st.total_sale_tax, total: true },
    ]));

    // operating summary by year (full-width)
    const yr = document.createElement("div"); yr.className = "fin-card fin-wide";
    const at = f.after_tax_returns;
    yr.innerHTML = `<div class="section-title" style="margin:0 0 4px">Operating summary by year · `
      + `after-tax equity IRR <b>${at.equity_irr != null ? (at.equity_irr * 100).toFixed(1) + "%" : "—"}</b>`
      + `${at.equity_multiple != null ? ` · ${at.equity_multiple}× EM` : ""}</div>`;
    const yt = document.createElement("table"); yt.className = "fin-table";
    yt.innerHTML = `<tr class="fin-sub"><td>Year</td><td class="num">NOI</td><td class="num">Interest</td>`
      + `<td class="num">Deprec.</td><td class="num">Taxable</td><td class="num">Income tax</td><td class="num">Net income</td></tr>`
      + f.income_statement.by_year.map((y) => `<tr><td>${y.year}</td><td class="num">${money(y.noi)}</td>`
        + `<td class="num">${money(y.interest)}</td><td class="num">${money(y.depreciation)}</td>`
        + `<td class="num">${money(y.taxable_income)}</td><td class="num">${money(y.income_tax)}</td>`
        + `<td class="num">${money(y.net_income)}</td></tr>`).join("");
    yr.appendChild(yt); grid.appendChild(yr);

    // trend charts: NOI vs net income (line) + cash flow by year (stacked)
    const by = f.income_statement.by_year, cfy0 = f.cash_flow_statement.by_year;
    const trends = document.createElement("div"); trends.className = "fin-card fin-wide";
    trends.innerHTML = `<div class="section-title" style="margin:0 0 4px">Operating trend &amp; cash flow</div>`;
    const trendRow = document.createElement("div"); trendRow.className = "fin-twoside";
    const c1 = document.createElement("div");
    c1.innerHTML = `<div class="meta">NOI vs net income by year</div>` + lineChart([
      { name: "NOI", values: by.map((y) => y.noi) },
      { name: "Net income", values: by.map((y) => y.net_income) },
    ], { title: "NOI vs net income", fmt: cmoney, xlabels: by.map((y) => "Yr " + y.year), height: 150 });
    const c2 = document.createElement("div");
    c2.innerHTML = `<div class="meta">Cash flow by year (operating · investing · financing)</div>` + stackedBar(
      cfy0.map((r) => ({ label: "Yr " + r.year, segments: [
        { name: "Operating", value: r.operating }, { name: "Investing", value: r.investing },
        { name: "Financing", value: r.loan_repayment + r.distributions },
      ] })), { title: "Cash flow by year", fmt: cmoney, height: 150 });
    trendRow.append(c1, c2); trends.appendChild(trendRow); grid.appendChild(trends);

    // per-year columnar statements (years across the top) — the standard financial-statement layout
    const columnar = (title: string, yrs: number[], rows: { label: string; values: number[]; cls?: string }[]) => {
      const card = document.createElement("div"); card.className = "fin-card fin-wide";
      card.innerHTML = `<div class="section-title" style="margin:0 0 4px">${escapeHtml(title)}</div>`;
      const t = document.createElement("table"); t.className = "fin-table";
      t.innerHTML = `<tr class="fin-sub"><td></td>${yrs.map((y) => `<td class="num">Yr ${escapeHtml(y)}</td>`).join("")}</tr>`
        + rows.map((r) => `<tr class="${r.cls ?? ""}"><td>${escapeHtml(r.label)}</td>`
          + r.values.map((v) => `<td class="num">${money(v)}</td>`).join("") + "</tr>").join("");
      card.appendChild(t); return card;
    };
    const bsy = f.balance_sheet.by_year;
    grid.appendChild(columnar(`Balance sheet by year ${f.balance_sheet.balanced ? "✓" : "⚠"}`,
      bsy.map((b) => b.year), [
        { label: "Land", values: bsy.map((b) => b.assets.land) },
        { label: "Improvements (net)", values: bsy.map((b) => b.assets.improvements_net) },
        { label: "Capitalized financing", values: bsy.map((b) => b.assets.capitalized_financing) },
        { label: "Total assets", values: bsy.map((b) => b.assets.total), cls: "fin-sub" },
        { label: "Loan", values: bsy.map((b) => b.liabilities.total) },
        { label: "Paid-in capital", values: bsy.map((b) => b.equity.paid_in_capital) },
        { label: "Retained earnings", values: bsy.map((b) => b.equity.retained_earnings) },
        { label: "Liabilities + equity", values: bsy.map((b) => b.liabilities.total + b.equity.total), cls: "fin-total" },
      ]));
    const cfy = f.cash_flow_statement.by_year;
    grid.appendChild(columnar("Cash flow by year", cfy.map((r) => r.year), [
      { label: "Operating (after-tax)", values: cfy.map((r) => r.operating) },
      { label: "Investing", values: cfy.map((r) => r.investing) },
      { label: "Loan repayment", values: cfy.map((r) => r.loan_repayment) },
      { label: "Distributions", values: cfy.map((r) => r.distributions) },
      { label: "Net change in cash", values: cfy.map((r) => r.net_change_in_cash), cls: "fin-total" },
    ]));
  }

  /** Valuation tab: tri-approach appraisal (cost + income + sales) + disposition (listing, share). */
  private async renderAppraisal(host: HTMLElement) {
    const pid = this.projectId();
    if (!pid) { host.innerHTML = `<div class="meta">Open or save a project to value it and create a listing.</div>`; return; }
    host.innerHTML = `<div class="meta">Computing valuation…</div>`;
    let v: Appraisal;
    try { v = await this.api.appraisal(pid); }
    catch (e) { host.innerHTML = `<div class="meta">Couldn't value this project: ${escapeHtml((e as Error).message)}.<br>Save a proforma scenario (Underwriting) and add Comparables (Finance) first.</div>`; return; }
    host.innerHTML = "";
    const rec = v.reconciliation;
    // `reconcile()` DROPS any approach whose value is zero or absent, and returns 0.0 when none is
    // usable. This panel used to print `money(rec.value)` unconditionally, so a project nothing could
    // value rendered "$0" in 28px as an opinion of value — a property that could not be appraised
    // shown as a property worth nothing. The PDF built from the SAME response has always printed an
    // explicit "(insufficient data)" row; the screen was the dishonest one of the pair.
    const used = rec.approaches_used ?? [];
    const head = document.createElement("div"); head.className = "fin-card";
    head.innerHTML = `<div class="section-title">Opinion of value</div>`;
    if (!used.length) {
      head.innerHTML += `<div style="font-size:28px;font-weight:800">—</div>`
        + `<div class="meta">Insufficient data — no approach produced a value.`
        + (v.inputs.has_proforma ? "" : " No proforma is saved, so the cost and income approaches have nothing to work from.")
        + ` Add an estimate or proforma, or import comparables, then re-open this tab.</div>`;
    } else {
      head.innerHTML += `<div style="font-size:28px;font-weight:800">${money(rec.value)}</div>`
        + `<div class="meta">Range ${money(rec.range.low)} – ${money(rec.range.high)} · spread ${pct(rec.range.spread_pct)} · `
        + `${v.comp_count} comparable${v.comp_count === 1 ? "" : "s"}</div>`
        // WHICH approaches reconciled into that number. The server has always said so and the PDF has
        // always printed it as a KPI; nothing on this screen read the field.
        + `<div class="meta">Reconciled from ${used.length} of 3 approaches: `
        + `${escapeHtml(used.map((a) => a.replace(/_/g, " ")).join(", "))}`
        + (used.length < 3 ? ` — the rest produced no value and were excluded` : "")
        + `</div>`;
    }
    // An EXCLUDED comparable is the appraiser's stated decision, and the server names them for
    // exactly this reason: a valuation whose sample shrank without saying so reads as a thinner
    // market rather than as a choice somebody made. The field was declared nowhere in this client.
    const dropped = v.excluded_comparables ?? [];
    if (dropped.length) {
      head.innerHTML += `<div class="meta" style="color:#b45309">${dropped.length} comparable`
        + `${dropped.length === 1 ? " was" : "s were"} excluded by the appraiser and did not reach `
        + `the sales approach: ${escapeHtml(dropped.map((d) => d.ref || d.id || "unnamed").join(", "))}</div>`;
    }
    host.appendChild(head);

    // bar: indicated value by approach
    if (rec.contributions.length) {
      const chart = document.createElement("div"); chart.className = "fin-card";
      chart.innerHTML = `<div class="section-title">Indicated value by approach</div>` + groupedBar(
        rec.contributions.map((c) => ({ label: c.approach.replace(/_/g, " "), bars: [{ name: "Value", value: c.value }] })),
        { fmt: cmoney, height: 180 });
      host.appendChild(chart);
    }

    // three approach cards
    const cards = document.createElement("div"); cards.className = "fin-grid";
    const row = (a: string, b: string) => `<tr><td>${a}</td><td class="num">${b}</td></tr>`;
    /** The median that actually produced the sales value — the one matching `basis`.
     *
     *  The card used to hard-code "Median $/SF". `sales_comparison()` prefers $/SF, falls back to
     *  $/unit, then to the raw median price, so on a per-unit basis the row read "Median $/SF —"
     *  while `median_price_per_unit` — the number the value was computed from — was never shown.
     *  The card then displayed a basis and no median for it. */
    const medianRow = (sc: Appraisal["sales_comparison"]) =>
      sc.basis === "$/unit"
        ? row("Median $/unit", sc.median_price_per_unit ? money(sc.median_price_per_unit) : "—")
        : sc.basis === "median price"
          ? row("Median sale price", money(sc.value))
          : row("Median $/SF", sc.median_price_psf ? money(sc.median_price_psf) : "—");
    cards.innerHTML = `
      <div class="fin-card"><div class="section-title">Cost approach</div><table class="fin-table">
        ${row("Replacement cost new", money(v.cost.replacement_cost_new))}
        ${row("Less depreciation", "-" + money(v.cost.depreciation_amount)
              // `!= null`, NOT truthiness. `cost_approach` always sends a number and the PDF prints
              // the percentage unconditionally, so a truthy guard omits "(0%)" exactly where the PDF
              // shows it — and 0% is NEW CONSTRUCTION, the default case for a development tool
              // rather than an edge one. The first version of this fix used `?` and reintroduced the
              // very asymmetry this change exists to remove. Caught in review.
              + (v.cost.depreciation_pct != null ? ` (${(v.cost.depreciation_pct * 100).toFixed(0)}%)` : ""))}
        ${row("Plus land", money(v.cost.land_value))}
        <tr class="fin-total"><td>Value</td><td class="num">${money(v.cost.value)}</td></tr></table></div>
      <div class="fin-card"><div class="section-title">Income approach</div><table class="fin-table">
        ${row("Stabilized NOI", money(v.income.stabilized_noi))}
        ${row("Cap rate", v.income.cap_rate ? (v.income.cap_rate * 100).toFixed(2) + "%" : "—")}
        <tr class="fin-total"><td>Value (direct cap)</td><td class="num">${money(v.income.value)}</td></tr></table></div>
      <div class="fin-card"><div class="section-title">Sales comparison</div><table class="fin-table">
        ${row("Comps used", String(v.sales_comparison.comp_count))}
        ${row("Basis", escapeHtml(v.sales_comparison.basis))}
        ${medianRow(v.sales_comparison)}
        ${row("Implied cap rate", v.sales_comparison.implied_cap_rate
              ? (v.sales_comparison.implied_cap_rate * 100).toFixed(2) + "%" : "—")}
        <tr class="fin-total"><td>Value</td><td class="num">${money(v.sales_comparison.value)}</td></tr></table></div>`;
    host.appendChild(cards);

    // comps import — paste CSV (or upload) to bulk-load comparables that feed the sales approach
    const impCard = document.createElement("div"); impCard.className = "fin-card";
    impCard.innerHTML = `<div class="section-title">Import comparables</div>`
      + `<div class="meta">Paste CSV (headers like address, price, price_psf, cap_rate, sqft, sale_date) — RESO field names also work — to add comps to the sales-comparison approach.</div>`;
    const ta = document.createElement("textarea"); ta.placeholder = "address,price,price_psf,cap_rate,sale_date\n123 Main St,5200000,310,5.4,2026-02-01";
    ta.setAttribute("aria-label", "Comparables CSV");
    ta.style.cssText = "width:100%;min-height:70px;margin-top:6px;font-family:monospace;font-size:12px";
    const ib = document.createElement("div"); ib.style.cssText = "display:flex;gap:8px;align-items:center;margin-top:6px";
    const imp = document.createElement("button"); imp.className = "file-btn"; imp.textContent = "Import CSV";
    const file = document.createElement("input"); file.type = "file"; file.accept = ".csv,text/csv"; file.setAttribute("aria-label", "Upload comparables CSV"); file.style.fontSize = "12px";
    file.onchange = async () => { if (file.files?.[0]) ta.value = await file.files[0].text(); };
    imp.onclick = async () => {
      const csv = ta.value.trim(); if (!csv) return;
      imp.disabled = true;
      try {
        const r = await this.api.importComparables(pid, { csv });
        this.setStatus(`Imported ${r.imported} comparable${r.imported === 1 ? "" : "s"}.`);
        await this.renderAppraisal(host);   // recompute the sales approach with the new comps
      } catch (e) { this.setStatus("Comps import failed: " + (e as Error).message); imp.disabled = false; }
    };
    ib.append(imp, file); impCard.append(ta, ib); host.appendChild(impCard);

    // reconciliation weights — editable, persisted
    const recCard = document.createElement("div"); recCard.className = "fin-card";
    recCard.innerHTML = `<div class="section-title">Reconciliation weights</div>`;
    const wrap = document.createElement("div"); wrap.className = "pf-form";
    const wKeys: [string, string][] = [["income", "Income"], ["sales_comparison", "Sales"], ["cost", "Cost"]];
    const inputs: Record<string, HTMLInputElement> = {};
    const cur: Record<string, number> = {};
    for (const c of rec.contributions) cur[c.approach] = c.weight;
    for (const [k, label] of wKeys) {
      const f = document.createElement("label"); f.className = "pf-field";
      f.innerHTML = `<span>${escapeHtml(label)} %</span>`;
      const inp = document.createElement("input"); inp.type = "number"; inp.step = "any";
      inp.value = String(Math.round((cur[k] ?? 0) * 100)); inputs[k] = inp; f.appendChild(inp); wrap.appendChild(f);
    }
    recCard.appendChild(wrap);
    const save = document.createElement("button"); save.className = "file-btn"; save.textContent = "Save weights & recompute";
    save.onclick = async () => {
      const weights: Record<string, number> = {};
      for (const [k] of wKeys) { const inp = inputs[k]; if (!inp) continue; const n = parseFloat(inp.value); if (!isNaN(n)) weights[k] = n / 100; }
      save.disabled = true;
      try { await this.api.saveAppraisal(pid, { weights }); await this.renderAppraisal(host); }
      catch (e) { this.setStatus("Save failed: " + (e as Error).message); save.disabled = false; }
    };
    recCard.appendChild(save);
    host.appendChild(recCard);

    // (rent roll → Operations tab; investor cap table → Investors tab)

    // disposition: reports + create-listing + share
    const disp = document.createElement("div"); disp.className = "fin-card";
    disp.innerHTML = `<div class="section-title">Disposition &amp; marketing</div>`
      + `<div class="meta">Valuation report and a BIM-native listing kit — generated from the model + proforma.</div>`;
    const bar = document.createElement("div"); bar.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
    const link = (label: string, href: string) => { const a = document.createElement("a"); a.className = "file-btn"; a.textContent = label; a.href = href; a.target = "_blank"; a.rel = "noopener"; return a; };
    bar.appendChild(link("⬇ Valuation report (PDF)", this.api.reportUrl(pid, "appraisal", "pdf")));
    bar.appendChild(link("⬇ Valuation (Excel)", this.api.reportUrl(pid, "appraisal", "xlsx")));
    bar.appendChild(link("⬇ Listing fact sheet (PDF)", this.api.reportUrl(pid, "listing_factsheet", "pdf")));
    bar.appendChild(link("⬇ Marketing flyer (PDF)", this.api.reportUrl(pid, "marketing_flyer", "pdf")));
    const mk = document.createElement("button"); mk.className = "file-btn"; mk.textContent = "✚ Auto-fill & create listing";
    mk.onclick = async () => {
      mk.disabled = true;
      try {
        const { data } = await this.api.listingAutofill(pid);
        const rec2 = await this.api.createModuleRecord(pid, "listing", { data });
        this.setStatus(`Listing ${rec2.ref} created (auto-filled from the proforma).`);
        const share = await this.api.shareListing(pid, rec2.id);
        await showQrModal(this.api.url(share.url), "Share listing");
      } catch (e) { this.setStatus("Couldn't create listing: " + (e as Error).message); }
      finally { mk.disabled = false; }
    };
    bar.appendChild(mk);
    // Syndicate to WPRealWise / MLS — pushes the RESO-serialized listing out (Phase 4 bridge).
    const synd = document.createElement("button"); synd.className = "file-btn"; synd.textContent = "⤴ Syndicate to WPRealWise";
    synd.onclick = async () => {
      synd.disabled = true;
      try {
        const st = await this.api.reSyndicationStatus();
        const listings = await this.api.moduleRecords(pid, "listing");
        const lastListing = listings[listings.length - 1];
        let lid = lastListing ? lastListing.id : null;
        if (!lid) {
          const { data } = await this.api.listingAutofill(pid);
          lid = (await this.api.createModuleRecord(pid, "listing", { data })).id;
        }
        if (!st.enabled) {
          this.setStatus(st.message);   // actionable: how to configure REALWISE_URL + key
          return;
        }
        const res = await this.api.syndicateListing(pid, lid);
        this.setStatus(`Syndicated to ${res.target}${res.remote_id ? ` (id ${res.remote_id})` : ""} — ${res.fields_pushed} RESO fields pushed.`);
      } catch (e) { this.setStatus("Syndication failed: " + (e as Error).message); }
      finally { synd.disabled = false; }
    };
    bar.appendChild(synd);
    disp.appendChild(bar);
    host.appendChild(disp);
  }

  /** Operations tab: the hold-phase rent roll (occupancy / WALT / in-place income). */
  private async renderOperations(host: HTMLElement) {
    const pid = this.projectId();
    if (!pid) { host.innerHTML = `<div class="meta">Open or save a project to track operations.</div>`; return; }
    // THE OPERATIONS TAB RE-RENDERS ON EVERY CLICK, INTO THE SAME HOST. `showTab("ops")` calls this
    // again each time the tab is selected, so clicking away and back leaves two renders in flight
    // against one element and the SLOWER one wins the DOM — the panel can end up painted from the
    // older request. An epoch makes the stale render stand down at every point it would otherwise
    // write: the panel, the status bar, the error line, the lease card.
    //
    // This is also the THIRD thing that invalidates a pending quality paint, and the only one the
    // per-closure generation token cannot see: a new render builds a NEW closure with its own
    // `qualityGen`, so the old closure's guard still answers yes about its own last generation.
    // *A guard scoped to one invocation cannot see the invocation that replaced it.*
    const epoch = ++this.opsEpoch;
    const live = () => epoch === this.opsEpoch;
    host.innerHTML = `<div class="meta">Computing rent roll…</div>`;
    try {
      const rr = await this.api.rentRoll(pid);
      if (!live()) return;
      host.innerHTML = "";
      // AN EMPTY ROLL NO LONGER TAKES THE T-12 CARD WITH IT. This was an early `return`, so a
      // project with no leases could not reach the seller's-T-12 card at all — and that card needs
      // no lease: it normalises a PASTED statement. In an acquisition the T-12 arrives before any
      // lease exists in this system, so the card was unreachable in precisely the case it is for.
      // *An early return written for one card silenced every card below it.*
      const empty = rr.lease_count === 0;
      if (empty) {
        host.insertAdjacentHTML("beforeend",
          `<div class="meta">No active leases yet — add them under `
          + `Construction ▸ Operations ▸ Leases. The seller's T-12 below does not need them.</div>`);
      }
      // RENTROLL-BASIS. `${rr.occupancy_pct}%` printed 100% on any project whose rentable area is
      // unset, because the engine's denominator falls back to the leased area. The three areas are
      // now rows of their own, so the denominator is on screen instead of implied, and the
      // percentage is withheld rather than invented when there was never a denominator.
      const rc = document.createElement("div"); rc.className = "fin-card";
      const occBasis = occupancyLine(rr);
      rc.innerHTML = `<div class="section-title">Rent roll (operating)</div>`
        + `<table class="fin-table">`
        // Escaped although every one of these is a number or a fixed English label today. The
        // innerHTML ratchet's own lesson is that "a false positive is only cheap when the
        // suggested fix is safe" — here it IS safe (none of these holds assembled markup), so
        // escaping beats a BASELINE entry, which would freeze a judgement about what
        // `rentRollBasis` happens to return this week.
        + `<tr><td>Occupancy</td><td class="num">${escapeHtml(occupancyText(rr))}</td></tr>`
        + areaRows(rr).map((a) => `<tr><td>${escapeHtml(a.label)}</td><td class="num">${escapeHtml(a.value)}</td></tr>`).join("")
        + `<tr><td>Leases</td><td class="num">${rr.lease_count}</td></tr>`
        + `<tr><td>Base rent / yr</td><td class="num">${money(rr.base_rent_annual)}</td></tr>`
        + `<tr><td>In-place income</td><td class="num">${money(rr.in_place_gross_income)}</td></tr>`
        + `<tr class="fin-total"><td>WALT</td><td class="num">${rr.walt_years} yrs</td></tr></table>`
        + (occBasis ? `<div class="meta" style="color:var(--status-warn);margin-top:6px">${escapeHtml(occBasis)}</div>` : "");
      const rb = document.createElement("div"); rb.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
      const rl = document.createElement("a"); rl.className = "file-btn"; rl.textContent = "⬇ Rent roll (PDF)"; rl.href = this.api.reportUrl(pid, "rent_roll", "pdf"); rl.target = "_blank"; rl.rel = "noopener";
      const rx = document.createElement("a"); rx.className = "file-btn"; rx.textContent = "⬇ Excel"; rx.href = this.api.reportUrl(pid, "rent_roll", "xlsx"); rx.target = "_blank"; rx.rel = "noopener";
      const rrv = document.createElement("button"); rrv.className = "file-btn"; rrv.textContent = "Value from rent roll";
      rrv.title = "Re-run the appraisal income approach off in-place income";
      rrv.onclick = async () => {
        try { const v = await this.api.appraisalFromRentRoll(pid); this.setStatus(`Income approach (in-place): ${money(v.income.value)}`); }
        catch (e) { this.setStatus("Couldn't value from rent roll: " + (e as Error).message); }
      };
      rb.append(rl, rx, rrv); rc.appendChild(rb);
      if (!empty) host.appendChild(rc);
      // The card above is FACE rent. These qualify it: what the roll is worth after concessions,
      // which diligence checks could actually run against it, and the seller's own T-12 tied out.
      // All three engines shipped with R20 and had no caller — see rentRollQuality.ts / t12Card.ts.
      const quality = document.createElement("div"); host.appendChild(quality);

      // ONE PAINT PATH, GENERATION-GUARDED, for every reason the quality cards are redrawn.
      //
      // `renderRentRollQuality` appends its cards only after three requests settle, so the first
      // version cleared the host synchronously and fired it again on a second click: both runs
      // appended into the same cleared node, giving two NER cards and two scrub cards from
      // different runs under one heading. Staging into a detached node and committing only the
      // newest generation fixes that and removes the empty-panel flash while the requests fly.
      //
      // **And a generation that advances only on a new SCRUB is not enough**, which review caught:
      // a scrub still in flight from one T-12 would land under a NEWLY normalised one, captioned
      // *"run against the normalised T-12 above"* — a figure attributed to a statement it was never
      // computed from, which is the one thing this pair of cards exists to prevent. Every
      // normalisation advances it too, and repaints the baseline without income, because a scrub
      // run against the previous statement is not a scrub of the one now on screen.
      let qualityGen = 0;
      const paintQuality = (income?: Record<string, number>) => {
        const gen = ++qualityGen;
        const fresh = () => live() && gen === qualityGen;
        const staged = document.createElement("div");
        // The engine's own status write sits OUTSIDE the `.then()` below — `renderRentRollQuality`
        // calls `setStatus` when both engines reject — so the guard has to be handed to it rather
        // than applied after it. A superseded run whose two calls both fail would otherwise print
        // "rent-roll quality unavailable" over cards a newer run had just rendered successfully.
        // *Guarding the DOM commit is not guarding the report*, and passing a guarded `setStatus`
        // covers every status write the engine may ever add rather than the one it makes today.
        const setStatus = (m: string) => { if (fresh()) this.setStatus(m); };
        return renderRentRollQuality(staged, pid, { api: this.api, setStatus }, income)
          .then(() => { if (fresh()) quality.replaceChildren(...staged.childNodes); });
      };

      if (!empty) await paintQuality();
      if (!live()) return;
      renderT12Card(host, {
        api: this.api, projectId: this.projectId, setStatus: this.setStatus,
        // Re-render the two quality cards against the normalised T-12: the scrub's coverage is the
        // thing that moves, and it has to be visibly the same cards rather than a second opinion
        // appearing further down the page.
        scrubWithIncome: (income) => { void paintQuality(income); },
        onNormaliseStart: () => { if (!empty) void paintQuality(); },
      });
      // AND THIS ONE IS GENUINELY LEASE-DEPENDENT — measured, because the T-12 card above was not
      // and the same gate was wrong for it. `leasemgmt.lease_management` reads exactly one register,
      // `lease`, and feeds all three of its sections from that list: the renewal pipeline, the
      // escalation schedule and the CAM reconciliation. At zero leases every figure it can return
      // is structurally zero, so the gate is right here. *A gate that was wrong for one card is not
      // thereby wrong for its neighbour; both are questions about where the inputs come from.*
      if (!empty) await this.renderLeaseManagement(host, pid, live);
    } catch (e) {
      // A stale render's failure must not wipe a live panel: the error line is a write like any
      // other. `rentRoll` rejecting for the render the user has already navigated away from would
      // otherwise replace the one they are looking at with that message.
      if (live()) host.innerHTML = `<div class="meta">${escapeHtml((e as Error).message)}</div>`;
    }
  }

  /** Lease-management card (under Operations): renewal pipeline, escalation steps, CAM recovery. */
  private async renderLeaseManagement(host: HTMLElement, pid: string, live: () => boolean) {
    try {
      const lm = await this.api.leaseManagement(pid);
      if (!live()) return;
      const card = document.createElement("div"); card.className = "fin-card"; card.style.marginTop = "10px";
      const ex = lm.renewals.expiring;
      const esc = lm.escalations;
      const stepPct = esc.current_base_rent ? Math.round((esc.projected_base_rent / esc.current_base_rent - 1) * 1000) / 10 : 0;
      card.innerHTML = `<div class="section-title">Lease management</div>`
        + `<table class="fin-table">`
        + `<tr><td>Expiring ≤90 / ≤180 / ≤365 d</td><td class="num">${ex["<=90d"]?.count ?? 0} / ${ex["<=180d"]?.count ?? 0} / ${ex["<=365d"]?.count ?? 0}</td></tr>`
        + `<tr><td>Holdover · options outstanding</td><td class="num">${lm.renewals.holdover_count} · ${lm.renewals.options_outstanding}</td></tr>`
        + `<tr><td>Rent at risk (≤365 d)</td><td class="num">${money(lm.renewals.at_risk_rent)}</td></tr>`
        + `<tr><td>Base rent now → yr ${esc.years}</td><td class="num">${money(esc.current_base_rent)} → ${money(esc.projected_base_rent)} (+${stepPct}%)</td></tr>`
        + `<tr class="fin-total"><td>Recoverable income (CAM/NNN)</td><td class="num">${money(lm.cam.recoverable_income)}</td></tr>`
        + `</table>`;
      const lb = document.createElement("div"); lb.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
      const ll = document.createElement("a"); ll.className = "file-btn"; ll.textContent = "⬇ Lease management (PDF)";
      ll.href = this.api.reportUrl(pid, "lease_management", "pdf"); ll.target = "_blank"; ll.rel = "noopener";
      const lx = document.createElement("a"); lx.className = "file-btn"; lx.textContent = "⬇ Excel";
      lx.href = this.api.reportUrl(pid, "lease_management", "xlsx"); lx.target = "_blank"; lx.rel = "noopener";
      lb.append(ll, lx); card.appendChild(lb); host.appendChild(card);
    } catch { /* leases optional — omit the card if it can't load */ }
  }

  /** Asset Mgmt tab: reserve study (replacement schedule + funding adequacy), CIP, CAM true-up. */
  private async renderAssetMgmt(host: HTMLElement) {
    const pid = this.projectId();
    if (!pid) { host.innerHTML = `<div class="meta">Open or save a project to manage the asset.</div>`; return; }
    host.innerHTML = "";
    const intro = document.createElement("div"); intro.className = "meta"; intro.style.marginBottom = "8px";
    intro.textContent = "Hold-phase capital stewardship: the reserve study projects component replacements "
      + "(asset register: install date + expected life + replacement cost) and open capital-plan items over "
      + "the horizon and tests funding adequacy; the CAM reconciliation trues up tenant recoveries against "
      + "actual operating expenses with a variable-only gross-up.";
    host.appendChild(intro);

    // --- reserve study card ---------------------------------------------------------------------
    const rcard = document.createElement("div"); rcard.className = "fin-card";
    rcard.innerHTML = `<div class="section-title">Reserve study</div>`;
    const form = document.createElement("div"); form.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;align-items:end;margin-bottom:8px";
    const num = (label: string, value: string, width = 110) => {
      const wrap = document.createElement("label"); wrap.className = "meta"; wrap.style.cssText = "display:flex;flex-direction:column;gap:2px";
      const inp = document.createElement("input"); inp.type = "number"; inp.value = value; inp.style.width = `${width}px`;
      wrap.textContent = label; wrap.appendChild(inp);
      return { wrap, inp };
    };
    const bal = num("Reserve balance ($)", "0");
    const contrib = num("Annual contribution ($)", "0");
    const horizon = num("Horizon (yrs)", "25", 70);
    const infl = num("Inflation (%)", "3", 70);
    const solveBtn = document.createElement("button"); solveBtn.className = "file-btn"; solveBtn.textContent = "Run study";
    form.append(bal.wrap, contrib.wrap, horizon.wrap, infl.wrap, solveBtn);
    rcard.appendChild(form);
    const rout = document.createElement("div"); rcard.appendChild(rout);
    host.appendChild(rcard);
    const runStudy = async () => {
      rout.innerHTML = `<div class="meta">Projecting replacements…</div>`;
      try {
        const rs = await this.api.reserveStudy(pid, {
          horizonYears: Number(horizon.inp.value) || 25, openingBalance: Number(bal.inp.value) || 0,
          annualContribution: Number(contrib.inp.value) || 0, inflationPct: Number(infl.inp.value) || 0,
        });
        rout.innerHTML = "";
        // RESERVE-SUGGESTION-UNVERIFIED. The server SOLVES the level contribution and then RE-RUNS it
        // against the schedule to confirm it clears; `suggestion_clears_horizon` is that second
        // answer. This banner printed the number in bold as a recommendation and never read the
        // flag, so a suggestion that does not actually clear looked exactly like one that does — at
        // the precise moment someone would act on it.
        //
        // Read as `=== false`, never falsily: the field is optional, and an older server that omits
        // it means "not checked", which must not render as "does not work". Inventing a warning from
        // an absent field is its own wrong answer.
        //
        // The wording says only what the flag actually licenses. `reserve.py` computes `need` as the
        // EXACT closed-form minimum — `max` over k of `(cum - opening) / k`, then ceiled — so a failed
        // verification does NOT mean "no flat contribution clears this horizon". It means the solved
        // figure disagreed with the schedule when re-run, i.e. a residual. The first draft of this
        // sentence explained a cause it could not know, which is the same defect it exists to fix.
        const unverified = rs.suggestion_clears_horizon === false;
        const banner = document.createElement("div"); banner.className = "meta";
        banner.style.cssText = `padding:6px 8px;border-left:3px solid var(${rs.adequately_funded && !unverified ? "--status-good" : "--status-warn"});margin-bottom:6px`;
        banner.innerHTML = rs.adequately_funded
          ? `<b>Adequately funded</b> through ${rs.horizon.to} at this contribution.`
          : `<b>Underfunded</b> — reserve balance goes negative in <b>${rs.first_underfunded_year}</b>. `
            + `Suggested level contribution: <b>${money(rs.suggested_level_contribution)}/yr</b>`
            + (unverified
              ? ` — <b>which did not clear the horizon when re-run.</b> Treat this figure as `
                + `unreliable rather than as a target.`
              : `.`);
        rout.appendChild(banner);
        const meta = document.createElement("div"); meta.className = "meta"; meta.style.marginBottom = "6px";
        meta.textContent = `${rs.components} component(s) in the study · ${rs.components_missing_data} missing `
          + `life/cost data · total projected outflows ${money(rs.total_outflows)} through ${rs.horizon.to}.`;
        rout.appendChild(meta);
        if (rs.events.length) {
          const t = document.createElement("table"); t.className = "fin-table";
          t.innerHTML = `<tr><th style="text-align:left">Year</th><th style="text-align:left">Replacement</th><th class="num">Cost (escalated)</th></tr>`
            + rs.events.slice(0, 20).map((e) => `<tr><td>${e.year}</td><td>${escapeHtml(e.item)}${e.source === "cip" ? " <span class=\"meta\">(CIP)</span>" : ""}</td>`
              + `<td class="num">${money(e.cost_escalated)}</td></tr>`).join("")
            + (rs.events.length > 20 ? `<tr><td colspan="3" class="meta">… ${rs.events.length - 20} more event(s)</td></tr>` : "");
          rout.appendChild(t);
        } else {
          rout.insertAdjacentHTML("beforeend", `<div class="meta">No components with expected life + replacement cost yet — `
            + `fill the Reserve Study fields on Asset Register records (Construction ▸ Closeout ▸ Asset Register).</div>`);
        }
      } catch (e) { rout.innerHTML = `<div class="meta">${escapeHtml((e as Error).message)}</div>`; }
    };
    solveBtn.onclick = () => void runStudy();
    void runStudy();

    // --- capital plan (CIP) ---------------------------------------------------------------------
    try {
      // Served from cache when we have one. Deliberately NO `onFresh` re-render: this block appends
      // into the shared panel host and has no container of its own to reset, so repainting it would
      // duplicate the card. The background revalidation still runs and writes through, so the next
      // open is current — and the age is shown meanwhile, which is the part that must not be skipped.
      const { freshnessLabel } = await import("../api/recordCache");
      const gotCips = await this.api.moduleRecordsCached(pid, "capital_plan");
      const cips = gotCips.value;
      const cipNote = freshnessLabel(gotCips);
      if (cips.length) {
        const card = document.createElement("div"); card.className = "fin-card"; card.style.marginTop = "10px";
        card.innerHTML = `<div class="section-title">Capital plan (CIP)</div>`
          + (cipNote ? `<div class="meta" style="font-size:11px;color:var(--muted)">${cipNote}</div>` : "")
          + `<table class="fin-table"><tr><th style="text-align:left">Ref</th><th style="text-align:left">Item</th>`
          + `<th class="num">Year</th><th class="num">Cost</th><th>Priority</th><th>State</th></tr>`
          + cips.map((r) => {
            const d = (r.data || {}) as Record<string, string>;
            return `<tr><td>${escapeHtml(r.ref || "")}</td><td>${escapeHtml(d.subject || "")}</td>`
              + `<td class="num">${escapeHtml(String(d.planned_year || ""))}</td><td class="num">${money(Number(d.cost) || 0)}</td>`
              + `<td>${escapeHtml((d.priority || "").split(" (")[0])}</td><td>${escapeHtml(r.workflow_state || "")}</td></tr>`;
          }).join("") + `</table>`;
        host.appendChild(card);
      }
    } catch { /* CIP module optional */ }

    // --- CAM reconciliation ---------------------------------------------------------------------
    const ccard = document.createElement("div"); ccard.className = "fin-card"; ccard.style.marginTop = "10px";
    ccard.innerHTML = `<div class="section-title">CAM reconciliation</div>`;
    const cout = document.createElement("div"); ccard.appendChild(cout); host.appendChild(ccard);
    try {
      const rec = await this.api.camReconciliation(pid);
      if (!rec.expense_lines.length && !rec.tenants.length) {
        cout.innerHTML = `<div class="meta">No CAM expenses or leases yet — add expense lines under `
          + `Construction ▸ Operations ▸ CAM Expenses and leases with rentable SF.</div>`;
      } else {
        cout.innerHTML = `<table class="fin-table">`
          + `<tr><td>Operating year · occupancy</td><td class="num">${rec.year} · ${rec.occupancy_pct}%</td></tr>`
          + `<tr><td>Operating expenses (budget → actual)</td><td class="num">${money(rec.budget_total)} → ${money(rec.actual_total)}</td></tr>`
          + `<tr class="fin-total"><td>Recoverable pool (grossed to ${rec.gross_up_to_pct}%)</td><td class="num">${money(rec.recoverable_pool)}</td></tr></table>`;
        if (rec.tenants.length) {
          const t = document.createElement("table"); t.className = "fin-table"; t.style.marginTop = "6px";
          t.innerHTML = `<tr><th style="text-align:left">Tenant</th><th class="num">SF</th><th class="num">Share</th>`
            + `<th class="num">Owed</th><th class="num">Paid (est.)</th><th class="num">True-up</th><th></th></tr>`
            + rec.tenants.map((tn) => `<tr><td>${escapeHtml(tn.tenant || tn.ref)}</td>`
              + `<td class="num">${tn.rentable_sf.toLocaleString()}</td><td class="num">${tn.share_pct}%</td>`
              + `<td class="num">${money(tn.share_of_expenses)}</td><td class="num">${money(tn.estimated_paid)}</td>`
              + `<td class="num">${tn.balance_due >= 0 ? money(tn.balance_due) + " due" : money(-tn.balance_due) + " cr"}</td>`
              + `<td><button type="button" class="file-btn" data-cam-rid="${escapeHtml(tn.id)}">⬇ Statement</button></td></tr>`).join("");
          t.querySelectorAll<HTMLButtonElement>("[data-cam-rid]").forEach((b) => {
            b.onclick = () => {
              const rid = b.dataset.camRid || "";
              void downloadPostedPdf(this.api, camStatementPath(pid, rid), `cam-statement-${rid}.pdf`)
                .catch((e) => toast(`Statement failed: ${(e as Error).message}`, "error"));
            };
          });
          cout.appendChild(t);
        }
        const note = document.createElement("div"); note.className = "meta"; note.style.marginTop = "6px";
        note.textContent = rec.note; cout.appendChild(note);
      }
    } catch (e) { cout.innerHTML = `<div class="meta">${escapeHtml((e as Error).message)}</div>`; }

    // --- hold versus sell -----------------------------------------------------------------------
    // HOLDSELL-UNMEASURED. This tab is hold-phase stewardship, and the disposition question belongs
    // at its end rather than with the underwriting: by the time it is asked, the reserve study and
    // the capital plan above are the capex a hold has to fund. `holdSell` was callerless.
    renderHoldSellCard(host, {
      api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      // Prefilled from the LIVE deal, so an asset manager is not retyping the underwriting — the
      // exit cap and the selling cost are assumptions already on the form, and the NOI is what the
      // solve produced. A missing value is left blank rather than defaulted to zero: a zero NOI is
      // the one input the engine refuses on, and inventing it would turn a blank form into a refusal.
      prefill: () => ({
        noi: this.lastResult?.operations?.stabilized_noi_annual ?? null,
        cap: this.a.exit.exit_cap ?? null,
        sellingCostPct: this.a.exit.selling_cost_pct ?? null,
      }),
    });
  }

  /** Investors tab: cap table, capital calls / distributions, per-investor statement. */
  private async renderInvestors(host: HTMLElement) {
    const pid = this.projectId();
    if (!pid) { host.innerHTML = `<div class="meta">Open or save a project to manage investors.</div>`; return; }
    host.innerHTML = `<div class="meta">Loading cap table…</div>`;
    try {
      const ct = await this.api.capTable(pid);
      const pack = await this.api.k1Pack(pid).catch(() => null);
      host.innerHTML = "";
      if (pack) {
        const k1 = document.createElement("div"); k1.className = "fin-card";
        const k1h = document.createElement("div"); k1h.className = "section-title";
        k1h.textContent = "K-1 preparation pack (not a tax document)";
        const k1m = document.createElement("div"); k1m.className = "meta";
        const nInv = pack.investor_count;
        const closes = pack.allocation_check.closes ? "ownership closes" : "ownership residual";
        k1m.textContent = `${nInv} investor(s) · period ${pack.period} · ${closes}. `
          + `${pack.not_included.length} items this pack does not include (income allocation, basis, state).`;
        k1.append(k1h, k1m);
        host.appendChild(k1);
      }
      if (ct.investor_count === 0) { host.insertAdjacentHTML("beforeend", `<div class="meta">No investors yet — add them under Construction ▸ Capital ▸ Investors.</div>`); return; }
      const cc = document.createElement("div"); cc.className = "fin-card";
      // CAPTABLE-PIPELINE. The rows were `Record<string, unknown>` and cast to `any` here, so the
      // per-row `counts_toward_ownership` and `status` the engine deliberately carries were never
      // read — and the Commit column summed to $16,000,000 under a Total row of $6,000,000, the
      // $10,000,000 difference being the undeclared `pipeline_commitment`. Measured on a live
      // server. `apps/web/src/proforma/capTableRead.ts` holds the readings.
      const head = commitHeadline(ct, money);
      const wfNote = workflowNote(ct);
      const colTotal = commitColumnTotal(ct, money);
      const rows = ownershipRows(ct).map((r) => `<tr><td>${escapeHtml(r.investor)}</td>`
        + `<td style="color:${CAP_TONE[r.tone]}">${escapeHtml(r.state)}</td>`
        + `<td class="num">${money(r.commitment)}</td><td class="num">${escapeHtml(r.pct)}</td>`
        + `<td class="num">${money(r.unreturned)}</td>`
        + `<td><a class="file-btn" style="padding:1px 6px;font-size:11px" target="_blank" rel="noopener" href="${this.api.investorStatementUrl(pid, r.id)}">⬇</a>`
        + ` <button class="file-btn" style="padding:1px 6px;font-size:11px" data-share="${escapeHtml(r.id)}" title="Mint a no-login link to this investor's statement">🔗</button></td></tr>`).join("");
      cc.innerHTML = `<div class="section-title">Investor cap table</div>`
        + `<div class="meta" style="color:${CAP_TONE[head.tone]}">${escapeHtml(head.text)}</div>`
        + (wfNote ? `<div class="meta">${escapeHtml(wfNote)}</div>` : "")
        + `<table class="fin-table"><tr><th style="text-align:left">Investor</th><th style="text-align:left">State</th><th>Commit</th><th>Own %</th><th>Unreturned</th><th>Stmt</th></tr>`
        + rows + `<tr class="fin-total"><td>Committed</td><td></td><td class="num">${money(ct.total_commitment)}</td><td></td>`
        + `<td class="num">${money(ct.total_unreturned)}</td><td></td></tr></table>`
        + (colTotal ? `<div class="meta">${escapeHtml(colTotal)}</div>` : "");
      const tools = document.createElement("div"); tools.style.cssText = "display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:8px";
      const amt = document.createElement("input"); amt.type = "number"; amt.placeholder = "Amount"; amt.setAttribute("aria-label", "Capital call / distribution amount"); amt.style.cssText = "width:120px;padding:4px";
      const out = document.createElement("div"); out.className = "meta"; out.style.marginTop = "6px";
      const run = (kind: "call" | "distribution", persist: boolean) => async () => {
        const n = parseFloat(amt.value); if (isNaN(n)) return;
        try {
          const r = kind === "call" ? await this.api.capitalCall(pid, n, persist) : await this.api.distribution(pid, n, persist);
          out.innerHTML = `<b>${persist ? "Recorded " : "Preview "}${kind === "call" ? "capital call" : "distribution"} ${money(r.amount)}</b> — `
            + r.allocations.map((a) => `${escapeHtml(a.investor)}: ${money(a.amount)}`).join(" · ");
          if (persist) await this.renderInvestors(host);   // refresh totals
        } catch (e) { out.textContent = (e as Error).message; }
      };
      const callBtn = document.createElement("button"); callBtn.className = "file-btn"; callBtn.textContent = "Preview call"; callBtn.onclick = run("call", false);
      const distBtn = document.createElement("button"); distBtn.className = "file-btn"; distBtn.textContent = "Preview dist."; distBtn.onclick = run("distribution", false);
      const recCall = document.createElement("button"); recCall.className = "file-btn"; recCall.textContent = "Record call"; recCall.title = "Post the call to each investor's contributed total"; recCall.onclick = run("call", true);
      const recDist = document.createElement("button"); recDist.className = "file-btn"; recDist.textContent = "Record dist."; recDist.title = "Post the distribution to each investor's distributed total"; recDist.onclick = run("distribution", true);
      const cl = document.createElement("a"); cl.className = "file-btn"; cl.textContent = "⬇ Cap table (PDF)"; cl.href = this.api.reportUrl(pid, "cap_table", "pdf"); cl.target = "_blank"; cl.rel = "noopener";
      const cx = document.createElement("a"); cx.className = "file-btn"; cx.textContent = "⬇ Excel"; cx.href = this.api.reportUrl(pid, "cap_table", "xlsx"); cx.target = "_blank"; cx.rel = "noopener";
      tools.append(amt, callBtn, distBtn, recCall, recDist, cl, cx); cc.append(tools, out); host.appendChild(cc);
      // per-row "🔗 share statement": mint a signed, expiring no-login link to that investor's statement
      cc.addEventListener("click", async (e) => {
        const btn = (e.target as HTMLElement).closest("[data-share]") as HTMLElement | null;
        if (!btn) return;
        const iid = btn.dataset.share!;
        btn.setAttribute("disabled", "true");
        try {
          const s = await this.api.shareInvestorStatement(pid, iid);
          await showQrModal(this.api.url(s.url), "Investor statement link");
        } catch (err) { this.setStatus("Couldn't create share link: " + (err as Error).message); }
        finally { btn.removeAttribute("disabled"); }
      });
      this.renderWaterfall(host, pid);
      void this.renderSyndication(host, pid);
    } catch (e) { host.innerHTML = `<div class="meta">${escapeHtml((e as Error).message)}</div>`; }
  }

  /** Capital-markets syndication card (under Investors): export the cap table as a neutral investor-
   *  platform package, and — if the connector is configured — sync positions into a securitization /
   *  investor-management platform. Ledger sync only: this never moves money. */
  private async renderSyndication(host: HTMLElement, pid: string) {
    const card = document.createElement("div"); card.className = "fin-card"; card.style.marginTop = "10px";
    card.innerHTML = `<div class="section-title">Capital-markets syndication</div>`
      + `<div class="meta">Export the cap table as a neutral investor-platform package, or sync positions into a `
      + `securitization / investor-management platform. Ledger sync only — this connector never moves money.</div>`;
    const bar = document.createElement("div"); bar.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center";
    const dl = document.createElement("a"); dl.className = "file-btn"; dl.textContent = "⬇ Syndication package (JSON)";
    dl.href = this.api.url(`/projects/${pid}/securities/package`); dl.target = "_blank"; dl.rel = "noopener";
    dl.title = "The cap table serialized to the investor-platform schema — importable anywhere";
    const sync = document.createElement("button"); sync.className = "file-btn"; sync.textContent = "⤴ Sync to investor platform";
    sync.onclick = async () => {
      sync.disabled = true;
      try {
        const st = await this.api.securitiesSyndicationStatus();
        if (!st.enabled) { this.setStatus(st.message); return; }  // actionable: how to configure the platform URL + key
        const res = await this.api.syndicateSecurities(pid);
        this.setStatus(`Synced to ${res.target}${res.remote_id ? ` (id ${res.remote_id})` : ""} — ${res.positions_pushed} positions (ledger only, no funds moved).`);
      } catch (e) { this.setStatus("Sync failed: " + (e as Error).message); }
      finally { sync.disabled = false; }
    };
    bar.append(dl, sync);
    const status = document.createElement("span"); status.className = "meta"; status.style.marginLeft = "4px";
    bar.append(status);
    card.appendChild(bar); host.appendChild(card);
    try {
      const st = await this.api.securitiesSyndicationStatus();
      status.textContent = st.enabled ? `● ${st.target} connected` : "○ connector not configured";
      status.style.color = st.enabled ? "var(--ok, #2e7d32)" : "var(--muted, #888)";
    } catch { /* status is best-effort */ }
  }

  /** Equity-waterfall scenario card (under Investors): model a distribution / exit through the
   *  pref → return-of-capital → promote tiers and see each investor's take. */
  private renderWaterfall(host: HTMLElement, pid: string) {
    const card = document.createElement("div"); card.className = "fin-card"; card.style.marginTop = "10px";
    card.innerHTML = `<div class="section-title">Distribution waterfall (scenario)</div>`
      + `<div class="meta">Model a one-time distribution / exit through pref → return of capital → promote.</div>`;
    const ctl = document.createElement("div"); ctl.style.cssText = "display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:8px";
    const amt = document.createElement("input"); amt.type = "number"; amt.placeholder = "Exit / distribution $"; amt.setAttribute("aria-label", "Exit or distribution amount"); amt.style.cssText = "width:160px;padding:4px";
    const yrs = document.createElement("input"); yrs.type = "number"; yrs.value = "5"; yrs.title = "Years held (contribution → exit)"; yrs.setAttribute("aria-label", "Years held"); yrs.style.cssText = "width:70px;padding:4px";
    // WF-SPLIT. Which share a distribution follows is an operating-agreement TERM, and the engine
    // now reads it (`assumptions.waterfall.split_basis`) instead of hardcoding commitments. A term
    // only the engine can read is a term nobody can set, which is the dark-capability pattern this
    // repository keeps closing — so the screen where the money is decided can state it per run.
    //
    // The first option sends NOTHING, so the default path is byte-identical to what shipped and the
    // project's own stored term still governs. *A control that cannot be left alone is a change of
    // default wearing a dropdown.* Persisting the choice belongs with the scenario assumptions,
    // which is where `pref_rate` and `style` live; this is the compare-then-decide step before it.
    const basisSel = document.createElement("select");
    basisSel.setAttribute("aria-label", "Distribution split basis");
    basisSel.title = "Which share each investor's distribution follows — an operating-agreement term";
    basisSel.style.cssText = "padding:4px";
    for (const [value, label] of [["", "Split: per this project's agreement"],
                                  ["commitment", "Split: pro-rata to commitments"],
                                  ["contributed", "Split: pro-rata to capital funded"]] as const) {
      const o = document.createElement("option"); o.value = value; o.textContent = label;
      basisSel.appendChild(o);
    }
    const go = document.createElement("button"); go.className = "file-btn"; go.textContent = "Run waterfall";
    const out = document.createElement("div"); out.className = "meta"; out.style.marginTop = "6px";
    go.onclick = async () => {
      const n = parseFloat(amt.value); if (isNaN(n)) return;
      const heldYears = Math.max(1, parseInt(yrs.value) || 5);
      const today = new Date();
      const c0 = `${today.getFullYear() - heldYears}-${String(today.getMonth() + 1).padStart(2, "0")}-01`;
      const exit = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-01`;
      go.disabled = true;
      try {
        const w = await this.api.waterfallScenario(pid, {
          exit_amount: n, contribution_date: c0, exit_date: exit,
          ...(basisSel.value ? { split_basis: basisSel.value } : {}),
        });
        if (w.note) { out.innerHTML = `<span class="meta">${escapeHtml(w.note)}</span>`; return; }
        // WF-BASIS. This printed the distributions, both IRRs, both multiples, the pref and the
        // style — and not the capital base all five rest on. The engine falls back from contributed
        // to COMMITTED capital silently, so a deal nobody has funded produced the identical screen
        // to one fully funded: LP $18,302,056 at IRR 17.99% either way, measured.
        const basis = basisLine(w);
        const uncalled = uncalledNote(w);
        const split = splitNote(w);
        const line = (html: string, tone: Tone = "") =>
          `<div class="meta" style="margin-top:3px${tone ? `;color:${TONE_CSS[tone]}` : ""}">${html}</div>`;
        out.innerHTML = `<b>${escapeHtml(returnsLine(w))}</b>`
          + (basis ? line(escapeHtml(basis.text), basis.tone) : "")
          + (uncalled ? line(escapeHtml(uncalled), "crit") : "")
          + (split ? line(escapeHtml(split), "warn") : "")
          + investorRows(w).map((r) => line(
              `${escapeHtml(r.investor)}: <b>${escapeHtml(r.distribution)}</b>`
              + ` <span class="meta">(${escapeHtml(r.commitment)} committed, `
              + `${escapeHtml(r.contributed)} in — ${escapeHtml(r.shares)})</span>`, r.tone)).join("");
      } catch (e) { out.textContent = (e as Error).message; }
      finally { go.disabled = false; }
    };
    ctl.append(amt, yrs, basisSel, go); card.append(ctl, out); host.appendChild(card);
  }

  /** Deliverables tab: the investor outputs (investment memo + pitch deck PDFs). */
  private renderDeliverables() {
    const pid = this.projectId();
    const host = document.createElement("div");
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">📑 Investor deliverables</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to generate the memo / deck.</div>`); this.root.appendChild(host); return; }
    const row = document.createElement("div"); row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap";
    const memo = document.createElement("button"); memo.className = "file-btn"; memo.textContent = "📄 Investment memo (PDF)";
    const openDoc = (path: string, name: string) => async () => {
      const { openPdfUrl, saveToDocuments } = await import("../drawings/openPdf");
      await openPdfUrl(this.api, this.api.url(path), name, { saveLabel: "Save to Documents", onSave: saveToDocuments(this.api, pid) });
    };
    memo.onclick = openDoc(`/projects/${pid}/investment-memo.pdf`, "investment-memo.pdf");
    const deck = document.createElement("button"); deck.className = "file-btn"; deck.textContent = "📊 Pitch deck (PDF)";
    deck.onclick = openDoc(`/projects/${pid}/investment-deck.pdf`, "pitch-deck.pdf");
    row.append(memo, deck); host.appendChild(row); this.root.appendChild(host);
  }

  /** Zoning → model: enter a lot + zoning envelope (FAR, setbacks, height) and generate a real IFC
   *  massing model + a starter acquisition proforma in one click. The IFC-native answer to TestFit/
   *  Forma feasibility — the generated model flows into the viewer, drawings, QTO and this proforma. */
  private renderMassing() {
    // extracted to massingTab.ts along the LCOM4 seam; this stays as the coordinator's seam
    // (the into() root-swap and the characterization tests both call it here)
    renderMassingTab(this.root, {
      api: this.api, projectId: this.projectId, setStatus: this.setStatus,
      adoptAssumptions: (a) => { this.a = structuredClone(a) as typeof this.a; this.render(); void this.solve(); },
    });
  }

  /** Test Fit: compare unit-mix schemes on a floor plate — yield (units, efficiency, NSF) + parking,
   *  ranked. The TestFit-style "explore scenarios, find the deal that pencils" surface. */
  private renderTestFit() {
    // extracted to testfitTab.ts along the LCOM4 seam; delegation keeps the into() root-swap
    renderTestFitTab(this.root, { api: this.api, setStatus: this.setStatus });
  }

  /** Residual land value — the inverse of this whole tab: the most you can pay for the site and
   *  still clear a target return. `ApiClient.residualLand()` and the engine behind it shipped with
   *  FIN-CALC and had no caller until this card. */
  private renderResidualLand() {
    renderResidualLandCard(this.root, {
      api: this.api,
      assumptions: () => this.a,
      // Both halves go through the land-basis helpers, which address the basis the way
      // `proforma/residual.py` defines it rather than the way the driver form's "Land $" field is
      // bound — see their docstrings in residualLandCard.ts.
      currentLand: () => landBasis((this.a as { cost_lines?: LandLine[] }).cost_lines ?? []),
      applyLandValue: (v) => {
        if (!applyLandBasis((this.a as { cost_lines: LandLine[] }).cost_lines ?? [], v)) return;
        this.render();
        void this.solve();
      },
      setStatus: this.setStatus,
    });
  }

  /** Property & tax assumptions: parcel/areas/purchase/taxes; taxes → OPEX, price → acquisition. */
  private renderProperty() {
    const host = document.createElement("div"); host.id = "pf-property";
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    const pid = this.projectId();
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">🏢 Property & tax assumptions</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to set property facts.</div>`); this.root.appendChild(host); return; }
    const body = document.createElement("div"); body.innerHTML = `<div class="meta">loading…</div>`; host.appendChild(body); this.root.appendChild(host);
    void this.api.property(pid).then((resp) => {
      const prop = resp.property as Record<string, number> & { taxes?: Record<string, number> };
      let timer = 0; const save = () => { clearTimeout(timer); timer = window.setTimeout(() => void this.api.saveProperty(pid, prop).then((r) => { sumEl.textContent = summary(r.summary.total_taxes, r.summary.purchase_price); }), 500); };
      const grid = document.createElement("div"); grid.className = "pf-form";
      const field = (label: string, key: string, taxes = false) => {
        const w = document.createElement("label"); w.className = "pf-field"; w.innerHTML = `<span>${escapeHtml(label)}</span>`;
        const i = document.createElement("input"); i.type = "number"; i.step = "any";
        i.value = String(taxes ? (prop.taxes?.[key] ?? 0) : (prop[key] ?? 0));
        i.oninput = () => { const v = parseFloat(i.value) || 0; if (taxes) { prop.taxes = prop.taxes || {}; prop.taxes[key] = v; } else prop[key] = v; save(); };
        w.appendChild(i); grid.appendChild(w);
      };
      field("Purchase price $", "purchase_price"); field("Building SF", "building_sf"); field("Land SF", "land_sf");
      field("School tax $", "school", true); field("County tax $", "county", true); field("Town tax $", "town", true); field("Fire tax $", "fire", true);
      const summary = (tax: number, price: number) => `Total taxes ${money(tax)}/yr → OPEX · purchase ${money(price)} → acquisition`;
      const sumEl = document.createElement("div"); sumEl.className = "meta"; sumEl.style.marginTop = "4px";
      sumEl.textContent = summary(resp.summary.total_taxes, resp.summary.purchase_price);
      const apply = document.createElement("button"); apply.className = "file-btn"; apply.style.marginTop = "6px"; apply.textContent = "Apply to proforma";
      apply.onclick = async () => {
        const r = await this.api.saveProperty(pid, prop); const d = r.summary.deltas;
        const a = this.a as { cost_lines: { name: string; amount: number }[]; operations: { opex_annual: number } };
        if (d.acquisition_amount) { const land = a.cost_lines.find((c) => /acquisition|land/i.test(c.name)); if (land) land.amount = d.acquisition_amount; }
        a.operations.opex_annual = (a.operations.opex_annual || 0) + d.opex_annual_add;
        this.render(); void this.solve(); this.setStatus(`applied property: ${money(d.acquisition_amount)} acquisition, ${money(d.opex_annual_add)}/yr taxes`);
      };
      body.innerHTML = ""; body.append(grid, sumEl, apply);
    }).catch(() => { body.innerHTML = `<div class="meta">property unavailable (API offline)</div>`; });
  }

  /** Sources & Uses: the capital plan from the cost budget — grouped uses vs sized debt + equity. */
  private renderSourcesUses() {
    const host = document.createElement("div"); host.id = "pf-su";
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    const pid = this.projectId();
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">🏦 Sources &amp; Uses</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to see the capital plan.</div>`); this.root.appendChild(host); return; }
    const body = document.createElement("div"); body.innerHTML = `<div class="meta">loading…</div>`;
    host.appendChild(body); this.root.appendChild(host);
    void this.api.sourcesUses(pid).then((su) => {
      const rows = (items: { label: string; amount: number }[]) =>
        items.map((i) => `<tr><th style="text-align:left;font-weight:400">${escapeHtml(i.label)}</th><td style="text-align:right">${money(i.amount)}</td></tr>`).join("");
      body.innerHTML =
        `<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px">`
        + `<div><div class="section-title" style="font-size:12px;margin:0 0 2px">Uses</div>`
        + `<table class="sens-table" style="font-size:12px">${rows(su.uses)}`
        + `<tr style="font-weight:700"><th style="text-align:left">Total uses</th><td style="text-align:right">${money(su.total_uses)}</td></tr></table></div>`
        + `<div><div class="section-title" style="font-size:12px;margin:0 0 2px">Sources</div>`
        + `<table class="sens-table" style="font-size:12px">${rows(su.sources)}`
        + `<tr style="font-weight:700"><th style="text-align:left">Total sources</th><td style="text-align:right">${money(su.total_sources)}</td></tr></table></div>`
        + `</div>`
        + `<div class="meta" style="margin-top:6px">${(su.ltc * 100).toFixed(0)}% LTC · debt sized by ${su.binding_constraint} · ${su.balanced ? "✓ balanced" : "⚠ unbalanced"}</div>`;
    }).catch(() => { body.innerHTML = `<div class="meta">Sources &amp; Uses unavailable — build a cost budget first.</div>`; });
  }

  /** Specialty assets: on-site energy (solar/wind/battery/rainwater) + vertical-farm (PFAL) tower
   *  revenue. Capex + annual revenue/opex/energy-offset flow into the proforma — the thesis-grounded
   *  differentiator tying the physical program to the deal economics. */
  private renderSpecialty() {
    const host = document.createElement("div"); host.id = "pf-specialty";
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    const pid = this.projectId();
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">⚡ Specialty: energy & vertical farm</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to model on-site energy + farm revenue.</div>`); this.root.appendChild(host); return; }
    const bodyEl = document.createElement("div"); host.appendChild(bodyEl); this.root.appendChild(host);
    bodyEl.innerHTML = `<div class="meta">loading…</div>`;

    void this.api.specialty(pid).then((resp) => {
      const params = resp.params as Record<string, Record<string, number> & { [k: string]: unknown }> & { energy_enabled?: boolean; pfal_enabled?: boolean };
      let timer = 0;
      const save = () => { clearTimeout(timer); timer = window.setTimeout(() => void this.api.saveSpecialty(pid, params).then((r) => paint(r.summary)), 500); };
      // [label, group, key]
      const FIELDS: [string, "energy" | "pfal", string][] = [
        ["Solar SF", "energy", "solar_sf"], ["$/panel", "energy", "cost_per_panel"],
        ["Battery units", "energy", "battery_units"], ["Rainwater $", "energy", "rainwater_capex"],
        ["PFAL SF", "pfal", "pfal_sf"], ["Greens $/lb", "pfal", "green_price_lb"], ["Herbs $/lb", "pfal", "herb_price_lb"],
      ];
      const paint = (sum?: import("../api/specialty").SpecialtySummary) => {
        bodyEl.innerHTML = "";
        // enable toggles
        const tog = document.createElement("div"); tog.style.cssText = "display:flex;gap:14px;margin-bottom:6px";
        for (const [k, lbl] of [["energy_enabled", "On-site energy"], ["pfal_enabled", "Vertical farm (PFAL)"]] as const) {
          const w = document.createElement("label"); w.style.cssText = "display:flex;align-items:center;gap:5px;font-size:12px";
          const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = params[k] !== false;
          cb.onchange = () => { (params as Record<string, unknown>)[k] = cb.checked; save(); paint(); };
          w.append(cb, document.createTextNode(lbl)); tog.appendChild(w);
        }
        bodyEl.appendChild(tog);
        const grid = document.createElement("div"); grid.className = "pf-form";
        for (const [label, group, key] of FIELDS) {
          params[group] = params[group] || {};
          const wrap = document.createElement("label"); wrap.className = "pf-field"; wrap.innerHTML = `<span>${escapeHtml(label)}</span>`;
          const inp = document.createElement("input"); inp.type = "number"; inp.step = "any";
          inp.value = String((params[group] as Record<string, number>)[key] ?? 0);
          inp.oninput = () => { (params[group] as Record<string, number>)[key] = parseFloat(inp.value) || 0; save(); };
          wrap.appendChild(inp); grid.appendChild(wrap);
        }
        bodyEl.appendChild(grid);
        if (sum) {
          const s = document.createElement("div"); s.className = "meta"; s.style.marginTop = "6px";
          s.innerHTML = `Capex <b>${money(sum.capex_total)}</b>`
            + (sum.energy ? ` · ${sum.energy.solar_panels.toLocaleString()} panels` : "")
            + (sum.pfal ? ` · ${sum.pfal.towers.toLocaleString()} towers` : "")
            + `<br>Produce revenue <b>${money(sum.annual_revenue)}</b>/yr · energy offset ${money(sum.annual_energy_offset)}/yr · farm opex ${money(sum.annual_opex)}/yr`
            + `<br>Net operating contribution <b>${money(sum.annual_net_contribution)}</b>/yr`;
          bodyEl.appendChild(s);
        }
        const apply = document.createElement("button"); apply.className = "file-btn"; apply.style.marginTop = "6px";
        apply.textContent = "Apply to proforma";
        apply.onclick = async () => {
          const r = await this.api.saveSpecialty(pid, params);
          const d = r.deltas;
          const a = this.a as { cost_lines: { category: string; name: string; amount: number }[]; operations: { other_income_annual: number; opex_annual: number } };
          if (d.cost_line) {
            const ex = a.cost_lines.find((c) => c.name === d.cost_line!.name);
            if (ex) ex.amount = d.cost_line.amount; else a.cost_lines.push({ ...d.cost_line, start_month: 0, end_month: 0 } as never);
          }
          a.operations.other_income_annual = (a.operations.other_income_annual || 0) + d.other_income_annual_add;
          a.operations.opex_annual = (a.operations.opex_annual || 0) + d.opex_annual_add;
          this.render(); void this.solve();
          this.setStatus(`applied specialty assets: ${money(r.summary.capex_total)} capex, ${money(r.summary.annual_net_contribution)}/yr net`);
        };
        bodyEl.appendChild(apply);

        // U4 depth: a multi-year P&L with production ramp + specialty-only IRR + blended-deal lift
        const pnl = document.createElement("button"); pnl.className = "tool-btn"; pnl.style.cssText = "margin:6px 0 0 6px";
        pnl.textContent = "P&L + ramp";
        const pnlOut = document.createElement("div"); pnlOut.className = "meta"; pnlOut.style.marginTop = "6px";
        pnl.onclick = async () => {
          pnlOut.innerHTML = `<span class="meta">modelling ramp…</span>`;
          try {
            await this.api.saveSpecialty(pid, params);           // persist edits so the P&L reflects them
            const { proforma: pf } = await this.api.specialtyProforma(pid, { years: 10, ramp_years: 3 });
            const irr = pf.specialty_irr == null ? "—" : pct(pf.specialty_irr);
            const rows = pf.rows.map((r) =>
              `<tr><td>Y${r.op_year}</td><td style="text-align:right">${Math.round(r.ramp * 100)}%</td>`
              + `<td style="text-align:right">${money(r.revenue + r.energy_offset)}</td>`
              + `<td style="text-align:right">${money(r.net)}</td>`
              + `<td style="text-align:right;color:${r.cumulative < 0 ? "var(--status-crit)" : "var(--accent)"}">${money(r.cumulative)}</td></tr>`).join("");
            // blend into the live deal's equity to show the IRR lift (this.a is the RE-only proforma)
            let blendLine = "";
            try {
              const { blended: b } = await this.api.specialtyBlended(pid, this.a, { years: 10, ramp_years: 3 });
              if (b.blended_irr != null && b.re_only_irr != null)
                blendLine = `<div style="margin-top:4px">Deal IRR <b>${pct(b.re_only_irr)}</b> → blended <b>${pct(b.blended_irr)}</b>`
                  + (b.irr_lift != null ? ` <span style="color:var(--accent)">(+${(b.irr_lift * 100).toFixed(1)} pts)</span>` : "") + `</div>`;
            } catch { /* deal not solved yet — show the standalone P&L only */ }
            pnlOut.innerHTML =
              `<div>Specialty IRR <b>${irr}</b> · capex ${money(pf.capex_total)} · stabilized ${money(pf.stabilized_net_annual)}/yr`
              + ` · payback ${pf.payback_op_year ? "Y" + pf.payback_op_year : "—"} · terminal ${money(pf.terminal_value)}</div>`
              + `<table class="mini-table" style="margin-top:4px;width:100%;font-size:11px"><thead><tr>`
              + `<th>Yr</th><th style="text-align:right">Ramp</th><th style="text-align:right">Rev+offset</th>`
              + `<th style="text-align:right">Net</th><th style="text-align:right">Cum.</th></tr></thead><tbody>${rows}</tbody></table>`
              + blendLine;
          } catch (e) { pnlOut.innerHTML = `<div class="meta" style="color:var(--status-crit)">${escapeHtml((e as Error).message)}</div>`; }
        };
        bodyEl.appendChild(pnl); bodyEl.appendChild(pnlOut);

        // U4 depth: Monte-Carlo the risk discount → distribution of blended deal IRR
        const risk = document.createElement("button"); risk.className = "tool-btn"; risk.style.cssText = "margin:6px 0 0 6px";
        risk.textContent = "Risk sim";
        risk.title = "Monte-Carlo the specialty risk discount → distribution of blended deal IRR";
        risk.onclick = async () => {
          pnlOut.innerHTML = `<span class="meta">running 500 risk draws…</span>`;
          try {
            await this.api.saveSpecialty(pid, params);
            const r = await this.api.specialtyMonteCarlo(pid, {
              assumptions: this.a,
              variables: [
                { path: "risk_discount", dist: { kind: "triangular", low: 0.2, mode: 0.35, high: 0.6 } },
                { path: "pfal.green_price_lb", dist: { kind: "normal", mean: 5.0, std: 1.0, min: 2.0 } },
              ],
              iterations: 500, targets: { blended_irr: 0.15 },
            });
            const b = r.metrics.blended_irr, s = r.metrics.specialty_irr;
            if (!b || !s) { pnlOut.innerHTML = `<div class="meta">no risk-sim result</div>`; return; }
            // MC-UNDEFINED. `r.iterations` is the draws REQUESTED — worse than the main card's
            // `solved`, because the specialty engine publishes no solved count at all. The
            // percentiles describe `b.n`, and the difference is the draws where the blended deal
            // never returned capital: the worst scenarios, left out of the band that was captioned
            // with their number.
            const dead = degenerate(b, r.iterations, "blended IRR");
            if (dead) {
              pnlOut.innerHTML =
                `<div class="meta" style="color:var(--status-crit)">${escapeHtml(dead)}</div>`
                + `<div class="meta">risk discount 20–60%, greens $/lb σ=1 · seed ${r.seed}</div>`;
              return;
            }
            const prob = probReading(b);
            const bScope = drawScope(b, r.iterations), sScope = drawScope(s, r.iterations);
            const bNote = undefinedNote(b, "blended IRR"), sNote = undefinedNote(s, "specialty IRR");
            pnlOut.innerHTML =
              `<div>Blended IRR across ${escapeHtml(bScope.text)} (risk discount 20–60%, greens $/lb σ=1):</div>`
              + `<div style="margin-top:2px">P5 <b>${pct(b.p5 ?? null)}</b> · P50 <b>${pct(b.p50 ?? null)}</b> · P95 <b>${pct(b.p95 ?? null)}</b>`
              + ` · P[≥15%] <b>${escapeHtml(prob.headline)}</b></div>`
              + (bNote ? `<div class="meta" style="margin-top:2px;color:var(--status-warn)">${escapeHtml(bNote)}</div>` : "")
              + (prob.gap ? `<div class="meta">P[≥15%] is ${escapeHtml(prob.gap)}</div>` : "")
              + `<div class="meta" style="margin-top:2px">specialty-only IRR over ${escapeHtml(sScope.text)}: `
              + `P5 ${pct(s.p5 ?? null)} · P50 ${pct(s.p50 ?? null)} · P95 ${pct(s.p95 ?? null)}</div>`
              + (sNote ? `<div class="meta" style="color:var(--status-warn)">${escapeHtml(sNote)}</div>` : "")
              // The seed, so two readers comparing a P50 can tell whether they ran the same stream.
              // It is a fixed default (42) today, which makes the run reproducible — and a reader
              // who cannot see it has no way to know that.
              + `<div class="meta">seed ${r.seed} · ${r.variables.length} variable(s) sampled</div>`;
          } catch (e) { pnlOut.innerHTML = `<div class="meta" style="color:var(--status-crit)">${escapeHtml((e as Error).message)}</div>`; }
        };
        bodyEl.appendChild(risk);
      };
      paint(resp.summary);
    }).catch(() => { bodyEl.innerHTML = `<div class="meta">specialty assets unavailable (API offline)</div>`; });
  }

  /**
   * Repaint the income-provenance strip. Same shape as `refreshDealMemory` and for the same reason:
   * it describes a number the user can edit, so painting it once would leave a claim about the rent
   * that USED to be there.
   */
  private refreshIncomeBasis() {
    const el = this.basisEl;
    const pid = this.projectId();
    if (!el || !pid || !el.isConnected) return;
    const declared = Number((this.a.operations as { potential_rent_annual?: number }).potential_rent_annual) || undefined;
    const asked = declared;
    void this.api.proformaIncomeBasis(pid, declared).then((r) => {
      // A late reply for a rent the user has already changed must not overwrite the current one —
      // the same two-in-flight race `refreshDealMemory` documents one strip up.
      const now = Number((this.a.operations as { potential_rent_annual?: number }).potential_rent_annual) || undefined;
      if (!el.isConnected || now !== asked) return;
      const unavailable = r.basis === "unavailable";
      const why = r.reason || r.derived_unavailable_reason || "";
      el.innerHTML = `Income basis: <b${unavailable ? ` style="color:var(--status-warn)"` : ""}>`
        + `${escapeHtml(r.basis)}</b> — ${escapeHtml(r.basis_meaning)}`
        + (why && why !== r.basis_meaning ? ` <span style="opacity:.8">(${escapeHtml(why)})</span>` : "")
        + (r.derived != null && r.declared_annual != null && r.derived !== r.declared_annual
          ? ` · rent roll derives <b>${money(r.derived)}</b> against a declared <b>${money(r.declared_annual)}</b>`
          : "");
    }).catch(() => { el.style.display = "none"; });
  }

  /** Repaint the deal-memory strip from the CURRENT assumptions. Safe to call when it is not mounted.
   *
   *  Only $/SF is asked for. A realised cost VARIANCE has no counterpart among these fields — the
   *  nearest is a contingency, and "your contingency should cover our historical overrun" is a claim
   *  this product would be making, not a unit conversion — and a realised schedule VARIANCE is not a
   *  duration, so putting it beside `construction_months` would be a category error in matching units.
   */
  private refreshDealMemory() {
    const memory = this.memoryEl;
    const pid = this.projectId();
    if (!memory || !pid || !memory.isConnected) return;
    // Summed by CATEGORY, not read from `cost_lines[1]`. The default deal happens to put hard cost
    // second; a budget synced from the GC's does not, and an index would have quietly compared the
    // wrong line against the firm's history.
    const hardCost = (this.a.cost_lines as { category: string; amount: number }[])
      .filter((c) => c.category === "hard").reduce((t, c) => t + (Number(c.amount) || 0), 0);
    if (!hardCost) { memory.style.display = "none"; return; }
    memory.style.display = "";
    memory.textContent = "checking your own closed projects…";
    void this.api.dealMemoryBeside(pid, hardCost).then((m) => {
      // A late reply for a hard cost the user has already changed must not overwrite the current
      // one. Same defect as the stale strip, one layer down: two in-flight requests, and the SLOWER
      // one wins by arriving last.
      if (m.hard_cost != null && m.hard_cost !== hardCost) return;
      // Every non-ok status is SHOWN, not hidden. They are different answers with different remedies
      // — load a model, close more projects, capture a disposition — and a blank strip reads as "we
      // checked and there is nothing to say", which is true of none of them.
      if (m.status === "ok") {
        const at = m.position === "within_iqr" ? "inside" : m.position === "below_p25" ? "below" : "above";
        const col = m.position === "within_iqr" ? "var(--status-good)" : "var(--status-warn)";
        memory.innerHTML = `🏛 Your own history: this deal's hard cost is <b>$${m.entered}/SF</b> `
          + `(${money(m.hard_cost ?? 0)} ÷ ${Math.round(m.gfa_sf ?? 0).toLocaleString()} SF) — `
          + `<span style="color:${escapeHtml(col)}">${at}</span> the range your <b>${m.count}</b> closed `
          + `project(s) landed in ($${m.p25}–$${m.p75}, median $${m.median}). `
          + `A comparison, not a verdict. <button class="tool-btn" id="pf-dm-more" `
          + `style="font-size:10px;padding:1px 6px">which projects?</button>`;
        // "cost/SF BY VINTAGE" is in the roadmap item's own words, and a range with no projects
        // behind it cannot be argued with — the reader cannot tell whether it is six comparable
        // buildings or six unrelated ones. On demand: the range is the answer, the list is evidence.
        const more = memory.querySelector<HTMLButtonElement>("#pf-dm-more");
        if (more) more.onclick = () => {
          more.disabled = true; more.textContent = "loading…";
          void this.api.portfolioDealMemory().then((mem) => {
            const withSf = mem.projects.filter((p) => p.cost_per_sf != null)
              .sort((a, b) => (b.vintage ?? 0) - (a.vintage ?? 0));
            const rows = withSf.map((p) =>
              `<tr><td>${escapeHtml(p.name)}</td><td class="num">${p.vintage ?? "—"}</td>`
              + `<td class="num">$${p.cost_per_sf}</td></tr>`).join("");
            const box = document.createElement("div"); box.style.marginTop = "4px";
            // The excluded count travels with the list. Showing six projects out of eight without
            // saying so makes a partial comp set read as the whole history.
            box.innerHTML = `<table class="fin-table"><tr><th>Project</th><th class="num">Vintage`
              + `</th><th class="num">$/SF</th></tr>${rows}</table>`
              + (mem.excluded_count
                ? `<div class="meta" style="font-size:10px">${mem.excluded_count} project(s) `
                  + `excluded — no actual spend recorded, so counting them as zero variance would `
                  + `drag the range toward "we were exactly right".</div>`
                : "");
            more.replaceWith(box);
          }).catch(() => { more.disabled = false; more.textContent = "which projects?"; });
        };
      } else if (m.status === "no_gfa") {
        memory.textContent = "🏛 Your own history: load this project's model to compare its hard "
          + "cost per square foot against your closed projects.";
      } else if (m.status === "insufficient_history") {
        memory.textContent = "🏛 Your own history: not enough closed projects yet to show a $/SF "
          + "range — it fills in as they close, and a range from too few is noise wearing a dollar sign.";
      } else {
        memory.textContent = `🏛 Your own history: ${m.note ?? m.status}`;
      }
    }).catch(() => { memory.style.display = "none"; });   // endpoint absent → say nothing false
  }

  /** Developer cost budget: line-item hard/soft/acquisition costs (description × $/unit × qty) with
   *  per-category contingency, that roll into the proforma's cost_lines. The institutional gap the
   *  flat cost drivers don't cover. */
  private renderBudget() {
    this.root.querySelector("#pf-budget")?.remove();   // idempotent — re-render replaces, never duplicates
    const host = document.createElement("div"); host.id = "pf-budget";
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    const pid = this.projectId();
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">🧱 Cost budget (hard / soft)</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to build a line-item cost budget.</div>`); this.root.appendChild(host); return; }
    const body = document.createElement("div"); host.appendChild(body); this.root.appendChild(host);
    body.innerHTML = `<div class="meta">loading…</div>`;

    // GC GMP ↔ developer hard-cost reconciliation — ties the underwriting to the live construction number
    const recon = document.createElement("div"); recon.style.cssText = "margin:0 0 8px;padding:6px 8px;border:1px solid var(--line);border-radius:6px";
    host.insertBefore(recon, body); recon.innerHTML = `<div class="meta">checking GC GMP…</div>`;
    const refreshRecon = () => {
      void this.api.gmpReconciliation(pid).then((g) => {
        if (!g.gc_gmp) { recon.style.display = "none"; return; }
        const col = g.in_sync ? "var(--status-good)" : (g.delta > 0 ? "var(--status-crit)" : "var(--status-warn)");
        recon.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">`
          + `<span class="meta">🤝 GC GMP <b>${money(g.gc_gmp)}</b> · EAC ${money(g.gmp_eac)} vs hard cost <b>${money(g.dev_hard_cost)}</b> · `
          + `<span style="color:${escapeHtml(col)}">${g.in_sync ? "in sync" : (g.delta > 0 ? "GMP over by " : "GMP under by ") + money(Math.abs(g.delta))}</span></span>`
          + `<button class="tool-btn" id="pf-sync-gmp"${g.in_sync ? " disabled" : ""}>⤵ Set hard cost = GMP</button></div>`;
        const btn = recon.querySelector<HTMLButtonElement>("#pf-sync-gmp");
        if (btn) btn.onclick = async () => {
          btn.disabled = true; btn.textContent = "syncing…";
          try {
            await this.api.syncGmpToHard(pid);
            // close the loop: flow the synced budget into the proforma assumptions and re-solve, so
            // the GMP reaches Sources & Uses + returns (not just the line-item budget)
            const r = await this.api.devBudgetCostLines(pid);
            (this.a as { cost_lines: unknown[] }).cost_lines = r.cost_lines.map((c) => ({ ...c, start_month: 0, end_month: 0 }));
            this.setStatus(`hard cost synced to GC GMP → applied to proforma (${money(r.summary.grand_total)} uses)`);
            this.render(); void this.solve();
          } catch (e) { this.setStatus(`sync failed: ${(e as Error).message}`); refreshRecon(); }
        };
      }).catch(() => { recon.style.display = "none"; });   // no GMP / endpoint absent → hide quietly
    };
    refreshRecon();

    // MODELSYNC-DARK — the other side of the same question, and the one this product is actually
    // about. `sync-gmp` ties the underwriting to the GC's number; this ties it to the MODEL:
    // IFC quantities × unit rates through the project's pinned cost vintage, instead of a flat
    // GFA×$/sf assumption. Its route docstring calls it "the model↔proforma disconnect" and it had
    // no caller anywhere in the app, frozen as uncalled since 2026-08-20 while its sibling has had
    // a button since it shipped.
    //
    // Always offered, never gated on "is there a model": the route answers 409 with a sentence that
    // says which refusal it is, and `syncFailure` keeps the two apart — a disabled button would
    // have to guess at the same condition from a different screen's data.
    const msync = document.createElement("div");
    msync.style.cssText = "margin:0 0 8px;padding:6px 8px;border:1px solid var(--line);border-radius:6px";
    host.insertBefore(msync, body);
    msync.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">`
      + `<span class="meta">🧮 Hard cost from the <b>model takeoff</b> — IFC quantities × unit rates `
      + `at the project's cost vintage, rather than a GFA×$/sf assumption.</span>`
      + `<button class="tool-btn" id="pf-sync-model">⤵ Set hard cost = model takeoff</button></div>`
      + `<div id="pf-sync-model-out"></div>`;
    const msOut = msync.querySelector<HTMLElement>("#pf-sync-model-out")!;
    const msBtn = msync.querySelector<HTMLButtonElement>("#pf-sync-model")!;
    msBtn.onclick = async () => {
      msBtn.disabled = true; msBtn.textContent = "taking off the model…";
      msOut.innerHTML = `<div class="meta">reading the IFC and pricing it — this can take a while on a large model.</div>`;
      try {
        const r = await this.api.syncBudgetFromModel(pid);
        // WHAT THE NUMBER MEANS, before the number. On the benchmark branch `by_discipline` is the
        // element pricing and does NOT decompose the committed cost, and nothing but `basis` says so.
        const bn = basisNote(r);
        const rows = disciplineRows(r);
        msOut.innerHTML = `<div style="margin-top:4px"><b>${money(r.hard_cost)}</b> committed as the construction hard cost.</div>`
          + `<div class="meta" style="margin-top:2px;color:${escapeHtml(SYNC_CSS[bn.tone])}">${escapeHtml(bn.text)}</div>`
          + `<div class="meta" style="margin-top:2px">${escapeHtml(vintageNote(r))}</div>`
          + (rows.length
            ? `<table class="portal-table" style="width:100%;font-size:11px;margin-top:4px">`
              + `<thead><tr><th scope="col" style="text-align:left">Discipline</th><th scope="col">Element pricing</th></tr></thead><tbody>`
              + rows.map((d) => `<tr><td>${escapeHtml(d.discipline)}</td>`
                + `<td style="text-align:right">${money(d.amount)}</td></tr>`).join("")
              + `</tbody></table>`
            : "");
        // close the loop the same way the GMP button does, so the synced cost reaches Sources &
        // Uses and the returns rather than stopping at the line-item budget.
        const cl = await this.api.devBudgetCostLines(pid);
        (this.a as { cost_lines: unknown[] }).cost_lines = cl.cost_lines.map((c) => ({ ...c, start_month: 0, end_month: 0 }));
        this.setStatus(`hard cost synced from the model takeoff → applied to proforma (${money(cl.summary.grand_total)} uses)`);
        this.render(); void this.solve();
      } catch (e) {
        const f = syncFailure((e as Error).message);
        msOut.innerHTML = `<div class="meta" style="margin-top:4px;color:${escapeHtml(SYNC_CSS.warn)}">${escapeHtml(f.text)}</div>`;
        msBtn.disabled = false;
        msBtn.textContent = f.retryable ? "⟳ Re-run against the current model" : "⤵ Set hard cost = model takeoff";
      }
    };

    // R35-DEAL-MEMORY — the firm's OWN realised $/SF, beside the hard cost being entered.
    //
    // The engine and `/portfolio/deal-memory` shipped with the item; `deal_memory.beside()` — the
    // function whose docstring says it is "the shape the underwriting screen wants" — had no caller
    // anywhere. This is that caller. Painting lives in `refreshDealMemory()` so the same code runs
    // on first render AND on every debounced hard-cost edit; it was inline here until review pointed
    // out that a strip painted once describes whatever the hard cost USED to be.
    const memory = document.createElement("div"); memory.className = "meta";
    memory.style.cssText = "margin:0 0 8px;font-size:11px";
    host.insertBefore(memory, body);
    this.memoryEl = memory;
    this.refreshDealMemory();

    // PF-INCOME-BASIS — where the "Rent / yr" figure came from, beside the figure itself.
    //
    // `/proforma/income-basis` has been live and callerless: it reconciles a declared income against
    // the rent roll and reports which one the proforma should use. The case worth surfacing is
    // `unavailable`, whose own text is *"income is UNKNOWN, which is not the same as zero and must
    // not be underwritten as zero"* — and an underwriter reading a solved proforma has no other way
    // to tell a real rent roll from a figure somebody typed.
    const basisEl = document.createElement("div"); basisEl.className = "meta";
    basisEl.style.cssText = "margin:0 0 8px;font-size:11px";
    host.insertBefore(basisEl, body);
    this.basisEl = basisEl;
    this.refreshIncomeBasis();

    // construction draw schedule — sourced from the GC's cost-loaded schedule (relational tie)
    const draws = document.createElement("div"); draws.className = "meta"; draws.style.cssText = "margin:0 0 8px;font-size:11px";
    host.insertBefore(draws, body);
    void this.api.constructionDraws(pid).then((d) => {
      if (!d.projected_total) { draws.style.display = "none"; return; }
      draws.innerHTML = `📉 Construction draws (from GC schedule): <b>${money(d.projected_total)}</b> over ${d.months} mo`
        + ` · peak ${money(d.peak_month_cost)}/mo · billed ${money(d.actual_billed)} (${d.pct_billed}%)`;
    }).catch(() => { draws.style.display = "none"; });

    const CATS: [string, string][] = [["acquisition", "Acquisition"], ["hard", "Hard costs"], ["soft", "Soft costs"]];
    void this.api.devBudget(pid).then((resp) => {
      const lines = resp.budget.lines.slice();
      const contingency: Record<string, number> = { hard: 0.1, soft: 0.1, acquisition: 0, ...resp.budget.contingency };
      let timer = 0;
      //: The revision this screen was shown, echoed back on every save. "Sync GMP" and "Sync from
      //: model" REPLACE the hard lines; a debounced save built from a form loaded before one of
      //: those puts the old hard lines straight back, and without `rev` both calls return 200 and
      //: the sync is simply gone. The server answers 409 instead, and this reloads rather than
      //: retrying -- a retry carrying the fresh `rev` would re-send exactly the body it refused.
      let rev: string | null = resp.rev ?? null;
      //: Returns its promise, so the save flow can hold the in-flight slot across it — see `flush`.
      //: A failed reload is reported rather than swallowed: the panel is then showing a budget the
      //: server has already refused to accept, which is worse than a save error and reads the same
      //: as nothing happening.
      //:
      //: EDITING IS CLOSED WHILE IT RUNS. Holding the request slot stops a save from LEAVING during
      //: the reload; it does nothing about the keystroke itself. `lines.splice` replaces the array
      //: and `paint` rebuilds the inputs from it, so an edit typed in that window is gone from both
      //: the model and the screen — and the queued follow-up then saves the server's copy back.
      //: *Serialising the requests still leaves the EDITOR racing the state.* The honest fix is to
      //: stop accepting input rather than to invent a merge: reconciling a keystroke against a list
      //: that has just been replaced wholesale needs a rule nobody has chosen, and guessing one
      //: silently is how a budget acquires a number no one typed. Raised in review.
      let reloading = false;
      const setEditable = () => {
        body.querySelectorAll("input").forEach((el) => { el.disabled = reloading; });
        body.querySelectorAll("button").forEach((el) => { el.disabled = reloading; });
      };
      const reloadAfterConflict = () => {
        reloading = true; setEditable();
        return this.api.devBudget(pid).then((fresh) => {
          lines.splice(0, lines.length, ...fresh.budget.lines);
          for (const k of Object.keys(contingency)) delete contingency[k];
          Object.assign(contingency, { hard: 0.1, soft: 0.1, acquisition: 0, ...fresh.budget.contingency });
          rev = fresh.rev ?? null;
          reloading = false;                      // before `paint`, which re-enables through `setEditable`
          paint(fresh);
          this.setStatus("the development budget changed elsewhere (a GMP or model sync, or another editor) — reloaded; re-apply your edit");
        }).catch(() => {
          reloading = false; setEditable();
          this.setStatus("the development budget changed elsewhere and could not be reloaded — refresh before editing further");
        });
      };
      //: ONE SAVE IN FLIGHT AT A TIME. `clearTimeout` cancels a save that has not LEFT yet; it does
      //: nothing to one already on the wire. Two overlapping saves both carry the rev the screen
      //: last heard about, the server commits the first and refuses the second — so on a slow
      //: connection this panel produced its own 409, told the user somebody else had edited the
      //: budget, and reloaded over the keystroke that caused it. *A staleness token turns a lost
      //: write into a refused one; it does not decide WHOSE write is stale, and a client racing
      //: itself supplies the stale one.* Raised in review against the `rev` work in this same PR —
      //: the precondition was correct and the caller was the thing violating it.
      //: A second edit during a save sets `again` rather than queueing a second request: the body
      //: is built when the request STARTS, from the live `lines`, so one follow-up send carries
      //: every edit made while the first was in flight. A chain would send the same final state N
      //: times.
      let inFlight = false;
      let again = false;
      const settle = () => { inFlight = false; if (again) flush(); };
      const flush = () => {
        if (inFlight) { again = true; return; }
        inFlight = true; again = false;
        void this.api.saveDevBudget(pid, { lines, contingency, rev })
          .then((r) => { rev = r.rev ?? null; paint(r); settle(); })
          .catch((e: unknown) => {
            //: Neither a conflict nor a failure is worth re-sending immediately. After a 409 the
            //: reload REPLACES `lines`, so a follow-up would save the server's own copy back over
            //: the user's; after any other error, re-sending the body that just failed is a loop.
            //: A later keystroke calls `save()` again, which is the right trigger.
            again = false;
            const status = (e as { status?: unknown } | null | undefined)?.status;
            if (status === 409) {
              //: THE PENDING TIMER, AND THE SLOT HELD ACROSS THE RELOAD — two separate leaks, both
              //: raised in review against the coalescing fix one round earlier. `again` covers a
              //: send this flow queued; it says nothing about a `setTimeout` the debounce armed
              //: while the save was on the wire. That timer fires during the reload carrying the
              //: pre-conflict `lines` and the stale `rev` — another self-inflicted 409 — or after
              //: it, carrying the server's own copy straight back. And the reload is ASYNCHRONOUS,
              //: so releasing the slot when the save settles lets a keystroke start a save against
              //: a `lines` that is mid-replacement. *Serialising the REQUESTS is not serialising the
              //: STATE, and the reload mutates the state every request is built from.*
              clearTimeout(timer);
              void reloadAfterConflict().then(settle, settle);
              return;
            }
            this.setStatus("Budget save failed: " + (e as Error).message);
            settle();
          });
      };
      const save = () => { clearTimeout(timer); timer = window.setTimeout(flush, 500); };
      const num = (v: string) => { const n = parseFloat(v); return isNaN(n) ? 0 : n; };

      const paint = (r?: import("../api/types").DevBudgetResponse) => {
        const sum = r?.summary;
        body.innerHTML = "";
        for (const [cat, label] of CATS) {
          const head = document.createElement("div"); head.className = "section-title"; head.style.cssText = "margin:8px 0 2px;font-size:12px";
          const subtotal = sum?.categories[cat];
          head.innerHTML = `${escapeHtml(label)} <span class="meta" style="font-weight:400">${subtotal ? "· " + money(subtotal.subtotal) + (subtotal.contingency ? " + " + money(subtotal.contingency) + " contingency" : "") : ""}</span>`;
          body.appendChild(head);
          const tbl = document.createElement("table"); tbl.className = "sens-table"; tbl.style.fontSize = "12px";
          tbl.innerHTML = `<tr><th style="text-align:left">Description</th><th>$/unit</th><th>Qty</th><th>Total</th><th></th></tr>`;
          lines.forEach((ln, i) => {
            if (ln.category !== cat) return;
            const tr = document.createElement("tr");
            const tot = (ln.unit_cost || 0) * (ln.quantity || 1);
            tr.innerHTML = `<td><input data-i="${escapeHtml(i)}" data-k="description" value="${escapeHtml(ln.description || "")}" style="width:150px"></td>`
              + `<td><input data-i="${escapeHtml(i)}" data-k="unit_cost" type="number" step="any" value="${ln.unit_cost || 0}" style="width:90px"></td>`
              + `<td><input data-i="${escapeHtml(i)}" data-k="quantity" type="number" step="any" value="${ln.quantity ?? 1}" style="width:60px"></td>`
              + `<td style="text-align:right">${money(tot)}</td><td><button class="tool-btn" data-rm="${escapeHtml(i)}" title="Remove">✕</button></td>`;
            tbl.appendChild(tr);
          });
          body.appendChild(tbl);
          const addRow = document.createElement("div"); addRow.style.cssText = "display:flex;gap:8px;align-items:center;margin:3px 0 2px";
          const add = document.createElement("button"); add.className = "tool-btn"; add.textContent = "+ line";
          add.onclick = () => { lines.push({ category: cat as "hard", description: "New line", unit_cost: 0, quantity: 1 }); save(); paint(); };
          const cw = document.createElement("label"); cw.className = "meta"; cw.style.fontSize = "11px";
          cw.innerHTML = `contingency % <input type="number" step="any" value="${+((contingency[cat] ?? 0) * 100).toFixed(2)}" style="width:56px">`;
          (cw.querySelector("input") as HTMLInputElement).oninput = (e) => { contingency[cat] = num((e.target as HTMLInputElement).value) / 100; save(); };
          addRow.append(add, cw); body.appendChild(addRow);
        }
        body.querySelectorAll<HTMLInputElement>("input[data-i]").forEach((inp) => {
          inp.oninput = () => {
            const i = +inp.dataset.i!, k = inp.dataset.k!;
            (lines[i] as unknown as Record<string, unknown>)[k] = k === "description" ? inp.value : num(inp.value);
            save();
            if (k !== "description") paint();   // refresh totals
          };
        });
        body.querySelectorAll<HTMLButtonElement>("button[data-rm]").forEach((b) => {
          b.onclick = () => { lines.splice(+b.dataset.rm!, 1); save(); paint(); };
        });
        const foot = document.createElement("div"); foot.style.cssText = "display:flex;justify-content:space-between;align-items:center;margin-top:8px";
        foot.innerHTML = `<b>Total uses ${money(sum?.grand_total ?? 0)}</b>`
          + `<span class="meta" style="font-size:11px">${sum ? `hard ${(sum.hard_pct * 100).toFixed(0)}% / soft ${(sum.soft_pct * 100).toFixed(0)}%` : ""}</span>`;
        const apply = document.createElement("button"); apply.className = "file-btn"; apply.textContent = "Apply to proforma";
        apply.onclick = async () => {
          const r = await this.api.devBudgetCostLines(pid);
          (this.a as { cost_lines: unknown[] }).cost_lines = r.cost_lines.map((c) => ({ ...c, start_month: 0, end_month: 0 }));
          this.render(); void this.solve();
          this.setStatus(`applied cost budget: ${money(r.summary.grand_total)} total uses`);
        };
        const fwrap = document.createElement("div"); fwrap.style.marginTop = "6px"; fwrap.append(apply);
        body.append(foot, fwrap);
        //: LAST, because this rebuilt every control above it. `paint` is also what the reload calls
        //: when it finishes, so the same line re-enables editing; a disable applied anywhere else
        //: would be undone by the next repaint.
        setEditable();
      };
      paint(resp);
    }).catch(() => { body.innerHTML = `<div class="meta">cost budget unavailable (API offline)</div>`; });
  }

  /** Model → proforma: pull GFA from the project's source IFC and seed hard cost + rent from it,
   *  so the deal underwrites against the real model instead of hand-keyed numbers. */
  private renderModelLink() {
    const host = document.createElement("div"); host.id = "pf-model";
    host.style.cssText = "margin:8px 0;padding:8px 10px;border:1px dashed var(--line);border-radius:8px";
    const pid = this.projectId();
    host.innerHTML = `<div class="section-title" style="margin:0 0 6px">📐 From model</div>`;
    if (!pid) { host.insertAdjacentHTML("beforeend", `<div class="meta">Open a project to seed the proforma from its IFC.</div>`); this.root.appendChild(host); return; }
    const btn = document.createElement("button"); btn.className = "tool-btn"; btn.textContent = "Pull model metrics";
    const body = document.createElement("div"); body.style.marginTop = "6px";
    btn.onclick = async () => {
      body.innerHTML = `<span class="meta">reading model…</span>`;
      let m;
      try { m = await this.api.proformaModelMetrics(pid); }
      catch { body.innerHTML = `<div class="meta">No source IFC yet — open an IFC in the Model workspace, then retry.</div>`; return; }
      const sf = m.net_floor_area_sf;
      body.innerHTML =
        `<div class="meta" style="margin-bottom:6px"><b>${sf.toLocaleString()} sf</b> net floor area · ${m.space_count} spaces · ${m.storey_count} storeys</div>` +
        `<div class="pf-form">` +
        `<label class="pf-field"><span>Hard cost $/sf</span><input id="pf-hard-rate" type="number" step="any" value="250"></label>` +
        `<label class="pf-field"><span>Rent $/sf·yr</span><input id="pf-rent-rate" type="number" step="any" value="36"></label>` +
        `</div><button class="file-btn" id="pf-apply-model" style="margin-top:6px">Apply to proforma</button>`;
      (body.querySelector("#pf-apply-model") as HTMLButtonElement).onclick = () => {
        const hard = parseFloat((body.querySelector("#pf-hard-rate") as HTMLInputElement).value) || 0;
        const rent = parseFloat((body.querySelector("#pf-rent-rate") as HTMLInputElement).value) || 0;
        set(this.a, "cost_lines.1.amount", Math.round(sf * hard));      // hard cost line
        set(this.a, "operations.potential_rent_annual", Math.round(sf * rent));
        this.render();                                                   // refresh the driver inputs
        void this.solve();
        this.setStatus(`seeded from model: ${sf.toLocaleString()} sf → hard ${money(sf * hard)}, rent ${money(sf * rent)}/yr`);
      };
    };
    host.append(btn, body);
    this.root.appendChild(host);
  }

  /** Actuals / draw bridge — enter actual-to-date per cost line, re-forecast IRR vs underwritten. */
  private renderDraws() {
    const host = document.createElement("div"); host.id = "pf-draws";
    const lines = this.a.cost_lines as any[];
    let html = `<div class="section-title">Actuals / Draw — re-forecast vs underwritten</div>` +
      `<table class="sens-table"><tr><th>Cost line</th><th>Budget</th><th>Actual to date</th></tr>`;
    lines.forEach((ln, i) => {
      html += `<tr><th style="text-align:left">${ln.name}</th><td>${money(ln.amount)}</td>` +
        `<td><input class="pf-actual" data-i="${i}" type="number" step="any" value="0" style="width:90px"></td></tr>`;
    });
    html += `</table>`
      + `<button class="file-btn" id="pf-pull-draws" title="Fill construction actuals from the GC's owner-invoice draws to date">⤵ Pull actuals from GC draws</button>`
      + ` <button class="file-btn" id="pf-reforecast" style="margin-top:6px">Re-forecast</button>`
      + `<div id="pf-draws-note" class="meta" style="font-size:11px;margin-top:3px"></div>`
      + `<div id="pf-loan-draws" class="meta" style="font-size:11px;margin-top:3px"></div>`
      + `<div id="pf-draw-comp" class="meta" style="font-size:11px;margin-top:3px"></div>`
      + `<div id="pf-fc-out"></div>`;
    host.innerHTML = html;
    this.root.appendChild(host);
    (host.querySelector("#pf-reforecast") as HTMLButtonElement).onclick = () => this.reforecast();
    (host.querySelector("#pf-pull-draws") as HTMLButtonElement).onclick = () => this.pullGcDraws();

    // per-cost-code draw composition — what the construction draw is for, from the GC's SOV
    const comp = host.querySelector("#pf-draw-comp") as HTMLElement;
    const pidc = this.projectId();
    if (pidc) void this.api.constructionDraws(pidc).then((cd) => {
      if (!cd.by_cost_code || !cd.by_cost_code.length) { comp.style.display = "none"; return; }
      const top = cd.by_cost_code.slice(0, 6);
      comp.innerHTML = "Draw by cost code: " + top.map((x) =>
        `<b>${x.code}</b> ${money(x.billed)}`).join(" · ")
        + (cd.by_cost_code.length > top.length ? ` · +${cd.by_cost_code.length - top.length} more` : "");
    }).catch(() => { comp.style.display = "none"; });

    // construction-loan draw status — owner invoices funded equity-first then debt vs the sized stack
    const pid = this.projectId();
    const ld = host.querySelector("#pf-loan-draws") as HTMLElement;
    if (pid) void this.api.loanDraws(pid).then((l) => {
      if (!l.loan_amount && !l.equity) { ld.style.display = "none"; return; }
      ld.innerHTML = `🏦 Construction loan: drawn <b>${money(l.drawn_to_date)}</b> of ${money(l.loan_amount + l.equity)} `
        + `(${l.pct_capital_drawn}%) — equity ${money(l.equity_drawn)}/${money(l.equity)} · `
        + `loan ${money(l.loan_drawn)}/${money(l.loan_amount)} · available ${money(l.loan_available)}`
        + (l.accrued_interest ? ` · <span style="color:var(--status-crit)">accrued interest ${money(l.accrued_interest)}</span> @ ${(l.interest_rate * 100).toFixed(2)}% (outstanding ${money(l.outstanding_with_interest)})` : "")
        + ` `;
      // interest re-forecast vs the underwritten reserve — is the live carrying cost on plan?
      if (l.budgeted_interest_reserve || l.forecast_interest) {
        const iv = l.interest_variance;
        const ic = iv < 0 ? "var(--status-crit)" : "var(--status-good)";
        const il = document.createElement("div"); il.style.marginTop = "2px";
        il.innerHTML = `↳ Interest re-forecast: reserve <b>${money(l.budgeted_interest_reserve)}</b> vs forecast <b>${money(l.forecast_interest)}</b> `
          + `(accrued ${money(l.accrued_interest)} + to-go) · <span style="color:${ic}">${iv >= 0 ? "under" : "over"} ${money(Math.abs(iv))}</span>`;
        ld.appendChild(il);
      }
      const dr = document.createElement("button"); dr.className = "tool-btn"; dr.textContent = "⬇ Lender draw request (PDF)";
      dr.style.fontSize = "10px"; dr.onclick = async () => {
        try { const blob = await this.api.loanDrawRequestPdf(pid, 1);
          const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "draw-request-1.pdf"; a.click(); URL.revokeObjectURL(a.href);
          this.setStatus("lender draw request generated"); }
        catch (e) { this.setStatus(`draw request failed: ${(e as Error).message}`); }
      };
      ld.appendChild(dr);
    }).catch(() => { ld.style.display = "none"; });
  }

  /** Actuals loop: pull the GC's owner-invoice draws to date into the construction line's actual,
   *  so the developer's re-forecast runs against what's really been billed (not hand-keyed). */
  private async pullGcDraws() {
    const pid = this.projectId();
    const note = document.getElementById("pf-draws-note");
    if (!pid) { if (note) note.textContent = "Open a project with a GC budget to pull draws."; return; }
    this.setStatus("pulling GC draws…");
    let d;
    try { d = await this.api.constructionDraws(pid); }
    catch (e) { this.setStatus(`pull failed: ${(e as Error).message}`); return; }
    const lines = this.a.cost_lines as { name: string; category?: string }[];
    let idx = lines.findIndex((l) => l.category === "hard");
    if (idx < 0) idx = lines.findIndex((l) => /hard|construction/i.test(l.name));
    if (idx < 0) idx = Math.min(1, lines.length - 1);
    const inp = document.querySelector<HTMLInputElement>(`.pf-actual[data-i="${idx}"]`);
    if (inp) inp.value = String(d.actual_billed);
    if (note) note.innerHTML = `Pulled <b>${money(d.actual_billed)}</b> billed to date (${d.pct_billed}% of `
      + `${money(d.projected_total)} projected draws, ${d.invoice_count} owner invoice${d.invoice_count === 1 ? "" : "s"}) → construction actual.`;
    this.setStatus(`pulled GC draws: ${money(d.actual_billed)} (${d.pct_billed}%)`);
    void this.reforecast();
  }

  private async reforecast() {
    const inputs = [...document.querySelectorAll<HTMLInputElement>(".pf-actual")];
    const actuals = (this.a.cost_lines as any[]).map((_, i) => {
      const v = parseFloat(inputs.find((x) => +x.dataset.i! === i)?.value || "0") || 0;
      return { actual_to_date: v, committed: 0 };
    });
    this.setStatus("re-forecasting against actuals…");
    let f;
    try { f = await this.api.forecast(this.a, actuals, 9); }
    catch (e) { this.setStatus(`forecast error: ${(e as Error).message}`); return; }
    const uw = f.underwritten_returns.equity_irr, fc = f.forecast_returns.equity_irr;
    const delta = f.irr_delta == null ? "" : `${f.irr_delta >= 0 ? "+" : ""}${(f.irr_delta * 100).toFixed(1)}pp`;
    const dColor = (f.irr_delta ?? 0) >= 0 ? "#2ecc71" : "#e74c3c";
    const rows = f.lines.map((L) =>
      `<tr><th style="text-align:left">${escapeHtml(L.name)}</th><td>${money(L.budget)}</td>` +
      `<td>${money(L.actual_to_date)}</td><td>${money(L.forecast_at_completion)}</td>` +
      `<td style="color:${L.variance_to_budget > 0 ? "#e74c3c" : "#2ecc71"}">${L.variance_to_budget >= 0 ? "+" : ""}${money(L.variance_to_budget)}</td></tr>`).join("");
    document.getElementById("pf-fc-out")!.innerHTML =
      `<div class="kpi-grid" style="grid-template-columns:1fr 1fr 1fr">` +
      `<div class="kpi"><div class="kpi-v">${pct(uw)}</div><div class="kpi-l">Underwritten IRR</div></div>` +
      `<div class="kpi"><div class="kpi-v">${pct(fc)}</div><div class="kpi-l">Re-forecast IRR</div></div>` +
      `<div class="kpi"><div class="kpi-v" style="color:${dColor}">${delta}</div><div class="kpi-l">Δ IRR</div></div></div>` +
      `<table class="sens-table"><tr><th>Line</th><th>Budget</th><th>Actual</th><th>Forecast</th><th>Var</th></tr>${rows}` +
      `<tr><th style="text-align:left">TOTAL</th><td>${money(f.totals.budget)}</td><td>${money(f.totals.actual_to_date)}</td>` +
      `<td>${money(f.totals.forecast_at_completion)}</td><td style="color:${f.totals.variance_to_budget > 0 ? "#e74c3c" : "#2ecc71"}">${money(f.totals.variance_to_budget)}</td></tr></table>`;
    this.setStatus(`re-forecast IRR ${pct(fc)} (was ${pct(uw)})`);

    // bridge to the GC portal: turn this cost tree + draws into an AIA G702/G703 pay app
    const pid = this.projectId();
    if (pid) {
      const btn = document.createElement("button");
      btn.className = "file-btn"; btn.textContent = "↓ Generate G702 draw package"; btn.style.marginTop = "8px";
      btn.onclick = async () => {
        this.setStatus("generating lender draw package…");
        try {
          const actuals = [...document.querySelectorAll<HTMLInputElement>(".pf-actual")]
            .sort((a, b) => +a.dataset.i! - +b.dataset.i!)
            .map((x) => ({ actual_to_date: parseFloat(x.value) || 0 }));
          const sc = await this.api.createScenario("Draw package", pid, this.a);
          const dp = await this.api.drawPackage(sc.id, { project_id: pid, actuals, as_of_month: 9, app_no: 1 });
          // The status used to stop at the payment due. `g703_totals` is the schedule of values that
          // figure is computed from, and `forecast_returns` is the re-forecast IRR the whole bridge
          // exists to produce — both arrived on every draw and neither was shown.
          this.setStatus(drawPackageLines(dp).join("  ·  "));
          { const { openPdfUrl, saveToDocuments } = await import("../drawings/openPdf");
            await openPdfUrl(this.api, this.api.url(dp.g702_pdf), "G702-draw.pdf", { saveLabel: "Save to Documents", onSave: saveToDocuments(this.api, pid) }); }
        } catch (e) { this.setStatus(`draw package error: ${(e as Error).message}`); }
      };
      document.getElementById("pf-fc-out")!.appendChild(btn);
    }
  }

  private async solve() {
    this.setStatus("solving proforma…");
    let r: ProformaResult | undefined;
    const pid = this.projectId();
    try {
      // with a project open, solve project-scoped so the guardrails also validate the exit cap
      // against the deal's own sale comps (U3); otherwise the plain stateless solve
      r = pid ? await this.api.solveProformaForProject(pid, this.a) : await this.api.solveProforma(this.a);
    } catch (e) { this.setStatus(`proforma error: ${(e as Error).message}`); return; }
    this.lastResult = r;
    this.renderResult(r);
    this.renderOverview();           // refresh the executive command center with the new solve
    this.setStatus(`equity IRR ${pct(r.returns.equity_irr)} · EM ${r.returns.equity_multiple}`);
    void this.renderSensitivity();
    this.renderMonteCarloPrompt();   // on-demand: a 1000-solve run shouldn't fire on every edit
  }

  /** Sticky returns bar: the headline KPIs + underwriting guardrail badges, always visible. */
  private updateReturnsBar(r: ProformaResult) {
    const bar = document.getElementById("pf-returns-bar"); if (!bar) return;
    const ret = r.returns;
    const kpi = (v: string, l: string) => `<div class="pf-rk"><b>${v}</b><span>${l}</span></div>`;
    let html = kpi(pct(ret.equity_irr), "Equity IRR") + kpi(`${ret.equity_multiple}×`, "Equity mult.")
      + kpi(pct(ret.yield_on_cost), "Yield on cost") + kpi(money(ret.npv), "NPV");
    const g = r.guardrails;
    if (g && g.flags.length) {
      const worst = g.flags.find((f) => f.level === "high") || g.flags.find((f) => f.level === "med") || g.flags[0];
      if (worst) html += `<span class="pf-guard ${worst.level === "info" ? "ok" : worst.level}" title="${g.flags.map((f) => f.message).join(" · ").replace(/"/g, "'")}">`
        + `${worst.level === "info" ? "✓ within market bands" : (worst.level === "high" ? "⚠ check assumptions" : "△ review") + ` · ${worst.message.slice(0, 60)}…`}</span>`;
    }
    bar.innerHTML = html;

    // construction status from the GC (GMP + draws) — the developer's on-cost view next to returns,
    // so the returns bar answers "on returns AND on cost?" the way the PX band does on-schedule/budget
    const pid = this.projectId();
    if (pid) {
      const chip = document.createElement("span"); chip.className = "pf-guard ok"; chip.textContent = "construction…";
      bar.appendChild(chip);
      void Promise.all([
        this.api.gmpReconciliation(pid).catch(() => null),
        this.api.constructionDraws(pid).catch(() => null),
      ]).then(([g, d]) => {
        if (!g || !g.gc_gmp) { chip.remove(); return; }
        const sync = g.in_sync ? "in sync" : (g.delta > 0 ? `GMP +${money(Math.abs(g.delta))}` : `GMP −${money(Math.abs(g.delta))}`);
        chip.className = `pf-guard ${g.in_sync ? "ok" : "med"}`;
        chip.textContent = `🏗 GMP ${money(g.gc_gmp)} · ${sync}` + (d && d.projected_total ? ` · draws ${d.pct_billed}% billed` : "");
        chip.title = `GC GMP ${money(g.gc_gmp)} · EAC ${money(g.gmp_eac)} · committed ${money(g.gmp_committed)} · VAC ${money(g.gmp_variance_at_completion)}`;
      });
    }
  }

  /** Cheap placeholder with a Run button — Monte Carlo (~1000 solves) runs only when asked,
   *  so editing assumptions stays snappy (solve + sensitivity are the live-updating views). */
  private renderMonteCarloPrompt() {
    const host = document.getElementById("pf-mc");
    if (!host) return;
    host.innerHTML = `<div class="section-title">Monte Carlo — Equity IRR risk</div>`
      + `<div class="meta">Probabilistic downside on exit cap × hard cost × rent.</div>`;
    const btn = document.createElement("button");
    btn.className = "tool-btn"; btn.textContent = "▶ Run risk simulation (1000 draws)";
    btn.style.cssText = "display:block;margin:6px 0;width:100%;text-align:left";
    btn.onclick = () => void this.renderMonteCarlo();
    host.appendChild(btn);
  }

  /** Monte Carlo risk: sample exit cap, hard cost, and rent; show the equity-IRR distribution. */
  private async renderMonteCarlo() {
    const host = document.getElementById("pf-mc");
    if (!host) return;
    host.innerHTML = `<div class="section-title">Monte Carlo — Equity IRR risk</div>`
      + `<div class="meta">running 1000 draws…</div>`;
    const cap = get(this.a, "exit.exit_cap") as number;
    const hard = get(this.a, "cost_lines.1.amount") as number;
    const rent = get(this.a, "operations.potential_rent_annual") as number;
    const target = 0.15;
    let mc;
    try {
      mc = await this.api.monteCarlo({
        assumptions: this.a,
        iterations: 1000,
        variables: [
          // exit cap & cost skew worse than base; rent is symmetric — a realistic downside tilt
          { path: "exit.exit_cap", dist: { kind: "triangular", low: cap - 0.005, mode: cap, high: cap + 0.012 } },
          { path: "cost_lines.1.amount", dist: { kind: "triangular", low: hard * 0.95, mode: hard, high: hard * 1.2 } },
          { path: "operations.potential_rent_annual", dist: { kind: "normal", mean: rent, std: rent * 0.06, min: rent * 0.8 } },
        ],
        metrics: ["returns.equity_irr"],
        targets: { "returns.equity_irr": target },
      });
    } catch { this.renderMonteCarloPrompt(); return; }
    const m = mc.metrics["returns.equity_irr"];
    if (!m) { this.renderMonteCarloPrompt(); return; }
    // MC-UNDEFINED. `!m.n` used to send the reader back to the prompt, which reads as "the sim did
    // not run" — and `n === 0` with a non-zero `undefined` means it ran and **every** scenario
    // failed to return capital. That is the strongest finding this card can carry, and it was the
    // one case it refused to render.
    const dead = degenerate(m, mc.solved, "equity IRR");
    if (dead) {
      host.innerHTML =
        `<div class="section-title">Monte Carlo — Equity IRR</div>`
        + `<div class="meta" style="color:var(--status-crit)">${escapeHtml(dead)}</div>`
        + `<div class="meta">downside-tilted: exit cap and hard cost skew worse than base; rent ±6%.</div>`;
      return;
    }
    const hist = histogram(m);
    const bars = !hist ? "" : hist.counts.map((c, i) => {
      const lo = hist.edges[i] ?? 0;
      return `<span class="pf-bar" title="${(lo * 100).toFixed(1)}%: ${c}" style="height:${Math.round((c / Math.max(...hist.counts, 1)) * 48) + 1}px"></span>`;
    }).join("");
    const prob = probReading(m);
    // The title names the draws the PERCENTILES describe, not the draws attempted. `mc.solved` is
    // the attempted figure here (the engine publishes it); the percentiles cover `m.n`.
    const scope = drawScope(m, mc.solved);
    const undef = undefinedNote(m, "equity IRR");
    host.innerHTML =
      `<div class="section-title">Monte Carlo — Equity IRR (${escapeHtml(scope.text)}: exit cap × hard cost × rent)</div>` +
      `<div class="kpi-grid">` +
      [["P10", pct(m.p10 ?? null)], ["P50 (median)", pct(m.p50 ?? null)], ["P90", pct(m.p90 ?? null)],
       [`P(IRR ≥ ${target * 100}%)`, prob.headline]]
        .map(([l, v]) => `<div class="kpi"><div class="kpi-v">${escapeHtml(v)}</div><div class="kpi-l">${escapeHtml(l)}</div></div>`).join("") +
      `</div>` +
      `<div class="pf-hist" title="equity IRR distribution (P10 → P90)">${bars}</div>` +
      (undef ? `<div class="meta" style="color:var(--status-warn)">${escapeHtml(undef)}</div>` : "") +
      (prob.gap ? `<div class="meta">P(IRR ≥ ${target * 100}%) is ${escapeHtml(prob.gap)}</div>` : "") +
      `<div class="meta">downside-tilted: exit cap and hard cost skew worse than base; rent ±6%.</div>`;
  }

  /** Two-variable data table: Equity IRR vs exit cap × hard cost (around the base case). */
  private async renderSensitivity() {
    const host = document.getElementById("pf-sens");
    if (!host) return;
    const baseCap = get(this.a, "exit.exit_cap") as number;
    const baseHard = get(this.a, "cost_lines.1.amount") as number;
    const xs = [-0.01, -0.005, 0, 0.005, 0.01].map((d) => +(baseCap + d).toFixed(4));
    const ys = [-0.1, -0.05, 0, 0.05, 0.1].map((d) => Math.round(baseHard * (1 + d)));
    let s;
    try {
      s = await this.api.sensitivity({
        assumptions: this.a,
        x: { path: "exit.exit_cap", values: xs },
        y: { path: "cost_lines.1.amount", values: ys },
        metric: "returns.equity_irr",
      });
    } catch { return; }
    const flat = s.matrix.flat().filter((v): v is number => v != null);
    const lo = Math.min(...flat), hi = Math.max(...flat);
    const color = (v: number | null) => {
      if (v == null) return "#333";
      const t = hi > lo ? (v - lo) / (hi - lo) : 0.5;          // red→green
      return `hsl(${Math.round(t * 120)} 55% 32%)`;
    };
    const head = `<tr><th>IRR</th>${s.x_values.map((x) => `<th>${(x * 100).toFixed(1)}%</th>`).join("")}</tr>`;
    const rows = s.matrix.map((row, j) =>
      `<tr><th>$${((s.y_values[j] ?? 0) / 1e6).toFixed(1)}M</th>` +
      row.map((v) => `<td style="background:${color(v)}">${v == null ? "—" : (v * 100).toFixed(1)}</td>`).join("") +
      `</tr>`).join("");
    // one-way tornado, derived from the same matrix for free: the middle row sweeps exit cap at the
    // base hard cost; the middle column sweeps hard cost at the base exit cap.
    const midR = Math.floor(s.matrix.length / 2), midC = Math.floor((s.x_values.length) / 2);
    const base = s.matrix[midR]?.[midC];
    const rowVals = s.matrix[midR]?.filter((v): v is number => v != null) ?? [];
    const colVals = s.matrix.map((r) => r[midC]).filter((v): v is number => v != null);
    let torn = "";
    if (base != null && rowVals.length && colVals.length) {
      torn = `<div class="section-title" style="margin-top:8px">Tornado — IRR drivers</div>`
        + tornado([
            { label: "Exit cap", low: Math.min(...rowVals), high: Math.max(...rowVals) },
            { label: "Hard cost", low: Math.min(...colVals), high: Math.max(...colVals) },
          ], { base, fmt: (v) => (v * 100).toFixed(1) + "%", title: "IRR sensitivity tornado" });
    }
    host.innerHTML =
      `<div class="section-title">Sensitivity — Equity IRR (exit cap × hard cost)</div>` +
      `<table class="sens-table">${head}${rows}</table>` + torn;
  }

  /**
   * Load the project's scenarios and drive the FIN-GOV review workflow (FIN-GOV-DARK).
   *
   * **Every action re-fetches rather than patching the row in place.** A review action can change
   * what the OTHER rows may do — publishing one is the moment "not committed" becomes "committed",
   * and `multiple_published` is a warning about the set, not about a row — so a local mutation
   * would leave the summary line describing the state before the click. The list is small and the
   * fetch is one request.
   *
   * A failure is REPORTED, never swallowed into an empty card: the 409 from an edit or an illegal
   * transition is the server explaining the governance rule, and it is the most useful sentence this
   * screen can show. An unreachable list leaves the previous render standing with the reason beside
   * it, because a card that empties itself on a network blip reads as "this project has no
   * scenarios".
   */
  private async renderScenarioGovernance(host: HTMLElement, pid: string): Promise<void> {
    let rows;
    try {
      rows = await this.api.listScenarios(pid);
    } catch (e) {
      // Replace, never append. `again()` re-enters this function with the SAME host after every
      // action, so an appending error path stacks one message per failed retry — and the second
      // copy reads as a second fault. The previous render is not kept here either: this branch runs
      // only when the list could not be read at all, so leaving stale rows under a fresh error
      // would show a record that may no longer be true beside the news that it could not be read.
      host.innerHTML = "";
      const why = document.createElement("div");
      why.className = "meta";
      why.style.color = "var(--status-warn)";
      why.textContent = `could not load the scenario record: ${(e as Error).message}`;
      host.appendChild(why);
      return;
    }
    const reading = governanceReading(rows.map((r) => ({
      id: r.id, name: r.name,
      review_status: (r.review_status || "draft") as ReviewStatus,
      returns: r.returns ?? null,
    })));
    const again = () => void this.renderScenarioGovernance(host, pid);
    renderGovernanceCard(host, reading, {
      review: (sid: string, action: ReviewAction) => void (async () => {
        try {
          const out = await this.api.reviewScenario(sid, action);
          this.setStatus(`scenario is now ${out.review_status}`
            + (IMMUTABLE_STATES.includes(out.review_status as ReviewStatus)
              ? " — its assumptions are immutable in place; use Revise to iterate" : ""));
        } catch (e) { this.setStatus(`${action} refused: ${(e as Error).message}`); }
        again();
      })(),
      clone: (sid: string, name: string) => void (async () => {
        try {
          const c = await this.api.cloneScenario(sid, name);
          // `resolved` is the server saying it computed this revision's result rather than copying
          // the parent's. Reported because a revision showing returns it never solved was the
          // defect half of FIN-GOV-DARK, and a silent fix teaches nobody which number they have.
          const irr = c.returns?.equity_irr;
          this.setStatus(`revised as “${c.name}” (draft)`
            + (c.resolved
              ? ` — re-solved: ${irr != null ? `${(irr * 100).toFixed(1)}% equity IRR` : "no returns"}`
              : " — not solved; open it and save to solve"));
        } catch (e) { this.setStatus(`revise failed: ${(e as Error).message}`); }
        again();
      })(),
      updateFromCurrent: (sid: string, name: string) => void (async () => {
        try {
          const out = await this.api.updateScenario(sid, name, pid, this.a);
          // `changed_assumptions` is the route's own diff, and an EMPTY list is a distinct outcome:
          // the save succeeded and nothing differed. Reporting both as "saved" would tell somebody
          // their edit landed when the panel was already showing exactly what was stored.
          this.setStatus(out.changed_assumptions.length
            ? `“${name}” updated and re-solved — changed: ${out.changed_assumptions.join(", ")}`
            : `“${name}” already matched the solve on screen — nothing changed`);
        } catch (e) { this.setStatus(`update refused: ${(e as Error).message}`); }
        again();
      })(),
      askName: (suggested: string) =>
        askText("Revise scenario", { label: "Name this revision:", value: suggested }),
    });
  }

  /** Developer command center (Overview tab) — the executive landing, mirroring the GC dashboard:
   *  an "on returns & on cost" health band + KPI cards + capital-stack drawdown + Sources & Uses +
   *  underwriting guardrails. Re-rendered on every solve. */
  private renderOverview() {
    const host = this.overviewEl; if (!host) return;
    host.innerHTML = "";
    const r = this.lastResult;
    if (!r) { host.innerHTML = `<div class="meta">Solving the deal…</div>`; return; }
    const ret = r.returns, su = r.sources_uses;
    const pid = this.projectId();
    const TARGET = 0.15;                              // hurdle for the "on returns" read
    const card = () => { const d = document.createElement("div"); d.className = "dash-card"; return d; };
    const irrColor = ret.equity_irr == null ? "var(--muted)" : ret.equity_irr >= TARGET ? "var(--status-good)" : ret.equity_irr >= TARGET * 0.8 ? "var(--status-warn)" : "var(--status-crit)";

    // toolbar — save the current solve as a scenario (so it rolls into the Portfolio returns)
    const tools = document.createElement("div"); tools.style.cssText = "display:flex;gap:6px;align-items:center;margin-bottom:8px";
    const save = document.createElement("button"); save.className = "file-btn"; save.textContent = "💾 Save scenario";
    save.title = "Save this solve as a named scenario — it then appears in the Portfolio with its returns";
    save.onclick = async () => {
      if (!pid) { this.setStatus("open a project to save a scenario"); return; }
      const name = await askText("Save scenario", { label: "Save scenario as:", value: "Base case" }); if (!name) return;
      // The route solves the assumptions server-side and hands that solve back as `result`. The
      // reply was typed as `{id}` alone, so the only thing this could report was that a POST had
      // succeeded — a scenario that solved to nothing looked exactly like one that solved well,
      // until somebody opened the Portfolio. The returns are already here; say what was saved.
      try {
        const sc = await this.api.createScenario(name, pid, this.a);
        const r = sc.result?.returns;
        const irr = r?.equity_irr != null ? `${(r.equity_irr * 100).toFixed(1)}% equity IRR` : null;
        const mult = r?.equity_multiple != null ? `${r.equity_multiple.toFixed(2)}× equity` : null;
        const solved = [irr, mult].filter(Boolean).join(" · ");
        this.setStatus(`saved scenario “${name}” — ${solved || "solved with no returns"} · now in the Portfolio`);
      } catch (e) { this.setStatus(`save failed: ${(e as Error).message}`); }
    };
    tools.append(save, Object.assign(document.createElement("span"), { className: "meta",
      textContent: pid ? "Saved scenarios roll into the Portfolio's developer returns." : "Open a project to save scenarios." }));
    host.appendChild(tools);

    // FIN-GOV-DARK — the review workflow, which shipped on the server and was reachable from
    // nowhere. Placed directly under the save button because this is where a scenario is BORN: the
    // thing a developer does after saving one is submit it, and the thing they do to a committed one
    // is revise it. See `scenarioGovernance.ts` for why the three dark routes are one defect.
    const gov = document.createElement("div");
    gov.id = "pf-scenario-gov";
    host.appendChild(gov);
    if (pid) void this.renderScenarioGovernance(gov, pid);

    // KPI cards
    const kpis = document.createElement("div"); kpis.className = "dash-cols"; kpis.style.marginBottom = "10px";
    const kpi = (label: string, val: string, color?: string) => {
      const c = card(); c.style.flex = "1";
      c.innerHTML = `<div class="meta">${escapeHtml(label)}</div><div style="font-size:18px;font-weight:700${color ? `;color:${escapeHtml(color)}` : ""}">${escapeHtml(val)}</div>`;
      return c;
    };
    kpis.append(kpi("Equity IRR", pct(ret.equity_irr), irrColor), kpi("Equity multiple", `${ret.equity_multiple}×`),
                kpi("Yield on cost", pct(ret.yield_on_cost)), kpi("NPV", money(ret.npv)));
    host.appendChild(kpis);

    // investment-health band — on returns (vs hurdle) + on cost (construction); pill set after the fetch
    const health = card(); health.style.marginBottom = "10px";
    const hh = document.createElement("div"); hh.className = "section-title";
    hh.style.cssText = "display:flex;justify-content:space-between;align-items:center";
    hh.append(Object.assign(document.createElement("span"), { textContent: "Investment health — on returns & on cost" }));
    const pillEl = document.createElement("span"); pillEl.className = "ball-badge"; hh.appendChild(pillEl); health.appendChild(hh);
    const cols = document.createElement("div"); cols.className = "dash-cols";
    const rCol = card(); rCol.style.flex = "1";
    rCol.innerHTML = `<div class="meta">📈 On returns</div>`
      + `<div style="font-size:15px;font-weight:700;color:${irrColor}">IRR ${pct(ret.equity_irr)}</div>`
      + `<div class="meta">vs ${pct(TARGET)} hurdle · ${ret.equity_multiple}× EM · ${Math.round(ret.dev_spread * 1e4)} bps spread</div>`;
    const cCol = card(); cCol.style.flex = "1";
    cCol.innerHTML = `<div class="meta">🏗 On cost (construction)</div><div class="meta">loading GC status…</div>`;
    cols.append(rCol, cCol); health.appendChild(cols); host.appendChild(health);

    const onReturns = ret.equity_irr == null || ret.equity_irr >= TARGET;
    const setPill = (onCost: boolean | null) => {
      const ok = onReturns && (onCost !== false);
      const warn = onReturns !== (onCost !== false);
      const [lbl, col] = ok ? ["On plan", "var(--status-good)"] : warn ? ["Watch", "var(--status-warn)"] : ["Off plan", "var(--status-crit)"];
      pillEl.textContent = lbl; pillEl.style.cssText = `background:${col}22;color:${col};border-color:${col}`;
    };
    setPill(null);
    if (pid) {
      void Promise.all([this.api.gmpReconciliation(pid).catch(() => null), this.api.loanDraws(pid).catch(() => null)]).then(([g, l]) => {
        if (g && g.gc_gmp) {
          const sync = g.in_sync ? "in sync with underwriting" : (g.delta > 0 ? `GMP ${money(Math.abs(g.delta))} over hard cost` : `GMP ${money(Math.abs(g.delta))} under hard cost`);
          cCol.innerHTML = `<div class="meta">🏗 On cost (construction)</div>`
            + `<div style="font-size:15px;font-weight:700;color:${g.in_sync ? "var(--status-good)" : "var(--status-warn)"}">GMP ${money(g.gc_gmp)}</div>`
            + `<div class="meta">${sync}${l && l.drawn_to_date ? ` · drawn ${money(l.drawn_to_date)} (${l.pct_capital_drawn}%)` : ""}</div>`;
          setPill(g.in_sync);
        } else { cCol.innerHTML = `<div class="meta">🏗 On cost (construction)</div><div class="meta">No GC budget linked yet.</div>`; setPill(null); }
      });
    } else { cCol.innerHTML = `<div class="meta">🏗 On cost (construction)</div><div class="meta">Open a project to link the GC budget.</div>`; }

    // capital stack drawdown (from loan-draws)
    if (pid) {
      const cap = card(); cap.style.marginBottom = "10px";
      cap.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "Capital stack" }));
      const cb = document.createElement("div"); cb.className = "meta"; cb.textContent = "loading…"; cap.appendChild(cb); host.appendChild(cap);
      void this.api.loanDraws(pid).then((l) => {
        if (!l.loan_amount && !l.equity) { cap.style.display = "none"; return; }
        cb.innerHTML = `Loan <b>${money(l.loan_amount)}</b> · equity <b>${money(l.equity)}</b> · drawn ${money(l.drawn_to_date)} (${l.pct_capital_drawn}%)`
          + ` — equity ${money(l.equity_drawn)} · loan ${money(l.loan_drawn)} · available ${money(l.loan_available)}`
          + (l.accrued_interest ? ` · <span style="color:var(--status-crit)">accrued interest ${money(l.accrued_interest)}</span>` : "");
      }).catch(() => { cap.style.display = "none"; });
    }

    // Sources & Uses + guardrails
    const su2 = card(); su2.style.marginBottom = "10px";
    su2.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "Sources & Uses" }));
    su2.insertAdjacentHTML("beforeend", `<div class="portal-kv">`
      + `<div class="k">Total uses</div><div class="v">${money(su.total_uses)}</div>`
      + `<div class="k">Senior loan</div><div class="v">${money(su.loan_amount)}</div>`
      + `<div class="k">Equity (LP / GP)</div><div class="v">${money(su.equity)} (${money(su.lp_contribution)} / ${money(su.gp_contribution)})</div>`
      + `</div>`);
    host.appendChild(su2);
    if (r.guardrails && r.guardrails.flags.length) {
      const gc = card();
      gc.appendChild(Object.assign(document.createElement("div"), { className: "section-title", textContent: "Underwriting guardrails" }));
      for (const f of r.guardrails.flags.slice(0, 5)) {
        const col = f.level === "high" ? "var(--status-crit)" : f.level === "med" ? "var(--status-warn)" : "var(--status-good)";
        gc.insertAdjacentHTML("beforeend", `<div class="meta" style="margin:1px 0"><span style="color:${col}">${f.level === "info" ? "✓" : "△"}</span> ${f.message}</div>`);
      }
      host.appendChild(gc);
    }
    // How much of the answer above rests on numbers nobody supplied. The server computes this on
    // every solve and the client type had omitted it, so a deal could report an equity IRR with no
    // way to tell an underwritten input from an engine default — which is what makes a pro forma
    // reviewable or not. Sits under the guardrails because it is the same kind of caveat.
    const prov = provenanceLine(r.provenance);
    if (prov) {
      const pc = card();
      pc.appendChild(Object.assign(document.createElement("div"),
        { className: "section-title", textContent: "Input provenance" }));
      const col = prov.level === "warn" ? "var(--status-warn)" : "var(--status-good)";
      const line = Object.assign(document.createElement("div"), { className: "meta" });
      line.style.margin = "1px 0";
      const mark = Object.assign(document.createElement("span"),
        { textContent: prov.level === "warn" ? "△ " : "✓ " });
      mark.style.color = col;
      // textContent, not innerHTML: `defaulted_inputs` are assumption paths from the request body,
      // so they are caller-controlled strings and have no business being parsed as markup.
      line.append(mark, document.createTextNode(prov.text));
      pc.appendChild(line);
      host.appendChild(pc);
    }
  }

  private renderResult(r: ProformaResult) {
    const su = r.sources_uses, ret = r.returns, wf = r.waterfall;
    this.updateReturnsBar(r);
    const kpis: [string, string][] = [
      ["Project IRR", pct(ret.project_irr)], ["Equity IRR", pct(ret.equity_irr)],
      ["Equity Mult.", `${ret.equity_multiple}×`], ["NPV", money(ret.npv)],
      ["Yield on Cost", pct(ret.yield_on_cost)], ["Dev Spread", `${Math.round(ret.dev_spread * 1e4)} bps`],
    ];
    const out = document.getElementById("pf-out")!;
    out.innerHTML =
      `<div class="kpi-grid">` +
      kpis.map(([l, v]) => `<div class="kpi"><div class="kpi-v">${escapeHtml(v)}</div><div class="kpi-l">${escapeHtml(l)}</div></div>`).join("") +
      `</div>` +
      `<div class="section-title">Sources & Uses</div>` +
      `<div class="portal-kv">` +
      `<div class="k">Total uses</div><div class="v">${money(su.total_uses)}</div>` +
      `<div class="k">Senior loan (${pct(su.effective_ltc ?? su.ltc)} LTC)</div><div class="v">${money(su.loan_amount)}</div>` +
      this.sizingRow(r) +
      // SCREEN-VS-REPORT — the PDF's Sources & Uses itemises Loan fees and this table did not, so
      // the points the deal pays were invisible on screen while sitting INSIDE two numbers it does
      // show: `solve.py` adds them to `total_uses` and funds them from `equity`. The rows therefore
      // reconciled and told you nothing about how much of the equity is a financing fee. *A total
      // that balances is not the same as a total that is explained.*
      `<div class="k" title="Origination points — inside Total uses above, and funded by equity">Loan fees</div>`
      + `<div class="v">${money(su.loan_fees)}</div>` +
      `<div class="k">Interest reserve</div><div class="v">${money(su.interest_reserve)}</div>` +
      `<div class="k">Equity</div><div class="v">${money(su.equity)}</div>` +
      `<div class="k">LP / GP</div><div class="v">${money(su.lp_contribution)} / ${money(su.gp_contribution)}</div>` +
      `</div>` +
      `<div class="section-title">JV Waterfall (${wf.style})</div>` +
      `<div class="portal-kv">` +
      `<div class="k">LP</div><div class="v">IRR ${pct(wf.lp_irr)} · ${wf.lp_equity_multiple}× · ${money(wf.lp_distributions)}</div>` +
      `<div class="k">GP</div><div class="v">IRR ${pct(wf.gp_irr)} · ${wf.gp_equity_multiple}× · ${money(wf.gp_distributions)}</div>` +
      `</div>` +
      // capital stack (sources) + JV split + equity cash flow — the at-a-glance visuals
      `<div class="fin-grid" style="margin-top:8px">`
      + `<div><div class="section-title" style="margin:0 0 2px">Capital stack</div>`
      + donut([
          { label: "Senior debt", value: su.loan_amount },
          { label: "LP equity", value: su.lp_contribution },
          { label: "GP equity", value: su.gp_contribution },
        ], { title: "Capital stack", center: cmoney(su.total_uses), height: 150 }) + `</div>`
      + `<div><div class="section-title" style="margin:0 0 2px">JV distributions (LP vs GP)</div>`
      + donut([
          { label: "LP", value: wf.lp_distributions }, { label: "GP", value: wf.gp_distributions },
        ], { title: "JV distributions", height: 150 }) + `</div>`
      + `</div>`
      + `<div class="section-title">Equity cash flow</div>`
      + signedBars(r.cash_flow.equity, { title: "Equity cash flow", fmt: cmoney });
  }

  /** "Loan sizing" row: which constraint bound the loan + the resulting DSCR/LTV. */
  private sizingRow(r: ProformaResult): string {
    const ds = r.debt_sizing;
    if (!ds) return "";
    const label: Record<string, string> = { ltc: "LTC", ltv: "LTV", dscr: "DSCR", debt_yield: "Debt yield" };
    const metrics = [
      ds.actual_dscr != null ? `DSCR ${ds.actual_dscr.toFixed(2)}×` : "",
      ds.actual_ltv != null ? `LTV ${(ds.actual_ltv * 100).toFixed(0)}%` : "",
      ds.actual_debt_yield != null ? `DY ${(ds.actual_debt_yield * 100).toFixed(1)}%` : "",
    ].filter(Boolean).join(" · ");
    const bound = ds.binding_constraint === "ltc" ? "" : ` <span class="meta">(binds)</span>`;
    return `<div class="k">Loan sizing</div><div class="v">${label[ds.binding_constraint] ?? ds.binding_constraint}${bound} — ${metrics}</div>`;
  }

}

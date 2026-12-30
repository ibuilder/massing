/**
 * Characterization tests for ProformaUI's massing + test-fit render paths — the safety net the
 * Repowise plan requires BEFORE the god-class split (health 1.65, top-1% change entropy, 4
 * bug-fixes in 180 d). These pin the two tabs that are about to be extracted along the LCOM4
 * seam, through the seam itself: the render methods, driven with a mocked ApiClient.
 *
 * What is pinned, deliberately: the form's field inventory and defaults (what `params()` derives),
 * the estimate flow's request payload and result summary, the no-project guard on generate, the
 * ESCAPED error path (the 2026-08-02 innerHTML XSS fix — a server error detail can quote the
 * caller's own input), and the unit-mix editor's default mix + localStorage round-trip. When the
 * extraction lands, these tests move with the code and must not change behavior.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../api/client";
import { ProformaUI } from "./proforma";

/** A ProformaUI whose root is a fresh container and whose api is a per-test mock. */
function mount(api: Partial<Record<string, unknown>>, pid: string | null = null) {
  const root = document.createElement("div");
  document.body.replaceChildren(root);
  const setStatus = vi.fn();
  const ui = new ProformaUI(root, api as unknown as ApiClient, setStatus, () => pid);
  // the private render methods ARE the seam the split will cut along — reach them deliberately
  return { root, ui: ui as unknown as { renderMassing(): void; renderTestFit(): void }, setStatus };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

const btn = (root: HTMLElement, text: string): HTMLButtonElement => {
  const b = [...root.querySelectorAll("button")].find((x) => x.textContent === text);
  if (!b) throw new Error(`no button ${text}`);
  return b;
};

/** The canned massing result the estimate/generate paths summarize. */
const RESULT = {
  metrics: {
    floors: 5, building_height_m: 17.5, buildable_gfa_sf: 64583, units: 64,
    footprint_m2: 1200, binding_constraint: "coverage", far_achieved: 3.0,
  },
  proforma: {
    assumptions: {},
    returns: { equity_irr: 0.182, equity_multiple: 2.1 },
    sources_uses: { total_uses: 20_000_000, equity: 7_000_000 },
  },
};

describe("renderMassing (characterization)", () => {
  beforeEach(() => localStorage.clear());

  it("builds the zoning form: use-type select, 14 numeric fields with the documented defaults, 6 toggles, parking, 2 actions", () => {
    const { root, ui } = mount({});
    ui.renderMassing();
    const host = root.querySelector("#pf-massing") as HTMLElement;
    expect(host).toBeTruthy();
    expect(host.querySelectorAll("select").length).toBe(1);
    const nums = [...host.querySelectorAll(".pf-form input[type=number]")] as HTMLInputElement[];
    expect(nums.length).toBe(14);
    expect(nums[0]?.value).toBe("50");                       // lot width (m)
    expect(nums.map((i) => i.value)).toContain("225");       // hard $/sf default
    expect(host.querySelectorAll("input[type=checkbox]").length).toBe(7); // dome/frame/units/envelope/core/corridor/rooms
    expect(btn(host, "Estimate yield")).toBeTruthy();
    expect(btn(host, "Generate IFC model + apply")).toBeTruthy();
  });

  it("estimate: sends params derived from the form (height_limit 0 → null) and summarizes the result", async () => {
    const previewMassing = vi.fn().mockResolvedValue(RESULT);
    const { root, ui } = mount({ previewMassing });
    ui.renderMassing();
    btn(root, "Estimate yield").click();
    await flush();
    expect(previewMassing).toHaveBeenCalledTimes(1);
    const sent = previewMassing.mock.calls[0]?.[0];
    expect(sent).toMatchObject({ use_type: "residential", lot_width: 50, lot_depth: 40, far: 3,
                                 height_limit: null, frame: false, units: false });
    expect(sent.parking).toBeUndefined();                    // 0 stalls → key omitted
    const out = root.querySelector("#pf-massing")?.textContent ?? "";
    expect(out).toContain("5 floors");
    expect(out).toContain("64,583 sf");
    expect(out).toContain("bound by coverage");
    expect(out).toContain("18.2%");                          // equity IRR formatted
  });

  // PARCEL-SHAPE — the wiring claim, end to end through the real tab. `parcelBoundary.test.ts`
  // proves the control; this proves the tab SENDS what the control holds. Deleting
  // `if (parcel) p.lot_polygon = parcel.ring` leaves every assertion in this file green but one.
  it("estimate with a parcel loaded: sends the RING, and says which lot the figures are on", async () => {
    const previewMassing = vi.fn().mockResolvedValue(RESULT);
    const parcelAnalyze = vi.fn().mockResolvedValue({
      ring_m: [[0, 0], [50, 0], [50, 20], [20, 20], [20, 50], [0, 50]],
      area_m2: 1600, area_acres: 0.395, bounding_rect_m2: 2500,
      lot_width_m: 50, lot_depth_m: 50, vertices: 6, coordinates_were_lonlat: false,
    });
    const { root, ui } = mount({ previewMassing, parcelAnalyze });
    ui.renderMassing();
    const host = root.querySelector("#pf-massing") as HTMLElement;
    (host.querySelector("textarea") as HTMLTextAreaElement).value =
      '{"type":"Polygon","coordinates":[[[1000,2000],[1050,2000],[1050,2020],[1020,2020],[1020,2050],[1000,2050]]]}';
    btn(host, "Use this parcel").click();
    await flush();
    expect(parcelAnalyze).toHaveBeenCalledTimes(1);
    // The two rectangle inputs are superseded, not silently left showing a stale 50 x 40.
    const nums = [...host.querySelectorAll(".pf-form input[type=number]")] as HTMLInputElement[];
    expect(nums[0]?.value).toBe("50");
    expect(nums[1]?.value, "lot depth becomes the parcel's own bbox extent").toBe("50");
    expect(nums[0]?.disabled && nums[1]?.disabled, "and neither can be edited past the parcel")
      .toBe(true);

    btn(host, "Estimate yield").click();
    await flush();
    const sent = previewMassing.mock.calls[0]?.[0];
    expect(sent.lot_polygon, "the ring is what makes the server offset a real parcel")
      .toEqual([[0, 0], [50, 0], [50, 20], [20, 20], [20, 50], [0, 50]]);
    const out = host.textContent ?? "";
    expect(out, "a GFA on 1,600 m2 and one on 2,500 m2 look identical unless the panel says")
      .toContain("on the real parcel");
    expect(out).toContain("1,600 m²");
    expect(out).toContain("2,500 m²");
  });

  it("estimate with NO parcel: no lot_polygon key at all, and no claim about a parcel", async () => {
    // Without this the case above passes for the wrong reason: a tab that always sent some polygon
    // would satisfy it, and would then overrule the rectangle the user actually typed.
    const previewMassing = vi.fn().mockResolvedValue(RESULT);
    const { root, ui } = mount({ previewMassing });
    ui.renderMassing();
    btn(root, "Estimate yield").click();
    await flush();
    expect(previewMassing.mock.calls[0]?.[0].lot_polygon).toBeUndefined();
    expect(root.querySelector("#pf-massing")?.textContent ?? "").not.toContain("on the real parcel");
  });

  it("generate without a project: guard message, api never called", async () => {
    const generateMassing = vi.fn();
    const { root, ui } = mount({ generateMassing }, null);
    ui.renderMassing();
    btn(root, "Generate IFC model + apply").click();
    await flush();
    expect(generateMassing).not.toHaveBeenCalled();
    expect(root.querySelector("#pf-massing")?.textContent).toContain("Open or create a project first");
  });

  it("an error detail is ESCAPED into the output, never parsed as markup (2026-08-02 XSS regression)", async () => {
    const previewMassing = vi.fn().mockRejectedValue(new Error('<img src=x onerror="window.__pwned=1">'));
    const { root, ui } = mount({ previewMassing });
    ui.renderMassing();
    btn(root, "Estimate yield").click();
    await flush();
    const host = root.querySelector("#pf-massing") as HTMLElement;
    expect(host.querySelector("img")).toBeNull();            // markup neutralized…
    expect(host.textContent).toContain("<img src=x");        // …but the message still shown verbatim
    expect((window as unknown as Record<string, unknown>).__pwned).toBeUndefined();
  });

  it("the generate error path escapes too (sink 2 of 4 from the same fix)", async () => {
    const generateMassing = vi.fn().mockRejectedValue(new Error("<b>422</b> detail quoting caller input"));
    const { root, ui } = mount({ generateMassing }, "p1");
    ui.renderMassing();
    btn(root, "Generate IFC model + apply").click();
    await flush();
    const host = root.querySelector("#pf-massing") as HTMLElement;
    expect(host.querySelector("b")).toBeNull();
    expect(host.textContent).toContain("<b>422</b>");
  });

  // The four sinks fixed on 2026-08-02 took `(e as Error).message` into innerHTML unescaped.
  // Two are exercised above; the other two live in panels that need a deep api mock to drive,
  // so pin ALL of them at the source level, DERIVED not enumerated: an interpolation of an
  // error message into innerHTML must go through `escapeHtml` (textContent/setStatus are exempt —
  // they don't parse markup). Down-to-zero is the required state; any new unescaped sink fails.
  //
  // THE ESCAPE FUNCTION IS RESOLVED THROUGH THE FILE'S OWN IMPORT, NOT MATCHED BY NAME. The first
  // version required the literal spelling `escapeHtml(...)`, and this directory imports it under two
  // names: `escapeHtml` in `massingTab.ts` and `proforma.ts`, `escapeHtml as esc` in `testfitTab.ts`
  // and `residualLandCard.ts`. So a line that escapes CORRECTLY under the conventional alias was
  // reported as an unescaped XSS sink — and `residualLandCard.ts` is what met it.
  //
  // *A check keyed on the local NAME cannot see a call that is about the BINDING*, and this one failed
  // in the direction that costs the most trust: not a miss, a confident accusation about a safe line.
  // Renaming the import to suit the regex was the tempting repair and it is the wrong one — the
  // convention it would bend to is the regex's, not the directory's, and the next person to write
  // `esc` meets the same false alarm with a message telling them they have an XSS.
  /** Local names bound to `ui/feedback`'s `escapeHtml` in this source — `esc` counts, an alias to
   *  something else does not. Empty when the file imports no escaper, which makes every sink in it an
   *  offender, as it should. */
  const escapeNames = (src: string): string[] => {
    const out: string[] = [];
    for (const m of src.matchAll(/import\s*\{([^}]*)\}\s*from\s*["'][^"']*ui\/feedback["']/g)) {
      for (const spec of m[1]!.split(",")) {
        const parts = spec.trim().split(/\s+as\s+/);
        if (parts[0]?.trim() === "escapeHtml") out.push((parts[1] ?? parts[0]).trim());
      }
    }
    return out;
  };

  /** Lines in `src` taking an error message into innerHTML without passing it through an escaper. */
  const unescapedSinks = (src: string): number[] => {
    const names = escapeNames(src);
    const hits: number[] = [];
    for (const [i, line] of src.split("\n").entries()) {
      if (!/innerHTML\s*[+]?=/.test(line) || !/\((e|err) as Error\)\.message/.test(line)) continue;
      const escaped = names.some((n) =>
        new RegExp(`\\b${n}\\(\\((e|err) as Error\\)\\.message\\)`).test(line));
      if (!escaped) hits.push(i + 1);
    }
    return hits;
  };

  it("SELF-TEST: the source pin resolves the escaper through the import, under either spelling", () => {
    const sink = (call: string) => `import { escapeHtml as esc } from "../ui/feedback";\n`
      + `x.innerHTML = \`<div>\${${call}}</div>\`;\n`;
    // An aliased escaper IS escaping. This is the case that misfired on residualLandCard.ts.
    expect(unescapedSinks(sink("esc((e as Error).message)")), "an aliased escape read as a sink").toEqual([]);
    // The un-aliased spelling, in a file that aliases it, is bound to nothing — flag it.
    expect(unescapedSinks(sink("escapeHtml((e as Error).message)")), "an unbound name read as safe").toEqual([2]);
    // And the defect itself is still found, which is the only reason the check exists.
    expect(unescapedSinks(sink("(e as Error).message")), "the raw sink was missed").toEqual([2]);
    // A file importing no escaper at all cannot be escaping.
    expect(unescapedSinks("x.innerHTML = `${esc((e as Error).message)}`;\n"),
           "a sink in a file with no escaper import read as safe").toEqual([1]);
  });

  it("SOURCE PIN: every error-message innerHTML sink in proforma/ stays on the escaped path", async () => {
    const { readFileSync, readdirSync } = await import("node:fs");
    const { join } = await import("node:path");
    const files = readdirSync(__dirname).filter((n) => n.endsWith(".ts") && !n.endsWith(".test.ts"));
    // The scan must reach the directory, or "no offenders" is a fact about an empty list.
    expect(files.length, "the proforma/ source scan found no files").toBeGreaterThan(4);
    const offenders: string[] = [];
    let sinks = 0;
    for (const f of files) {
      const src = readFileSync(join(__dirname, f), "utf-8");
      sinks += src.split("\n").filter((l) => /innerHTML\s*[+]?=/.test(l)
                                             && /\((e|err) as Error\)\.message/.test(l)).length;
      offenders.push(...unescapedSinks(src).map((n) => `${f}:${n}`));
    }
    // …and it must still be looking at sinks. Zero offenders out of zero sinks proves nothing, and
    // that is how this pin would quietly stop meaning anything if the panels were refactored.
    expect(sinks, "no error-message innerHTML sinks found at all").toBeGreaterThan(4);
    expect(offenders).toEqual([]);
  });
});

describe("renderTestFit (characterization)", () => {
  beforeEach(() => localStorage.clear());

  it("renders the plate form and the default Studio/1BR/2BR mix summing to 100%", () => {
    const { root, ui } = mount({});
    ui.renderTestFit();
    const host = root.querySelector("#pf-testfit") as HTMLElement;
    expect(host).toBeTruthy();
    const plates = [...host.querySelectorAll(".pf-form input[type=number]")] as HTMLInputElement[];
    expect(plates.map((i) => i.value)).toEqual(["40", "18", "6"]);   // width / depth / floors
    const names = [...host.querySelectorAll("input:not([type=number]):not([type=checkbox])")]
      .map((i) => (i as HTMLInputElement).value);
    expect(names).toEqual(["Studio", "1BR", "2BR"]);         // the default mix, one text input per row
    expect(host.textContent).toContain("mix Σ 100%");
  });

  it("the mix editor adds a unit type and Save persists it for the next mount", () => {
    const first = mount({});
    first.ui.renderTestFit();
    let host = first.root.querySelector("#pf-testfit") as HTMLElement;
    btn(host, "+ unit type").click();
    expect(host.textContent).toContain("mix Σ 110%");        // 100% + the new 10% row, flagged live
    btn(host, "Save mix").click();
    expect(first.setStatus).toHaveBeenCalledWith("unit mix saved");

    const second = mount({});
    second.ui.renderTestFit();
    host = second.root.querySelector("#pf-testfit") as HTMLElement;
    expect(host.textContent).toContain("mix Σ 110%");        // round-tripped through localStorage
  });
});

/**
 * RESERVE-SUGGESTION-UNVERIFIED — the banner must not present an unverified figure as a target.
 *
 * `reserve.py` solves the level contribution and then RE-RUNS it against the schedule to confirm it
 * clears; `suggestion_clears_horizon` is that second answer. This banner printed the number in bold
 * as a recommendation and never read the flag, so a figure that failed verification looked exactly
 * like one that passed — at the moment a user would act on it.
 *
 * Read as `=== false`. The field is optional, and an older server that omits it means "not checked",
 * which must not render as "does not work".
 */
const STUDY = {
  horizon: { from: 2026, to: 2051 }, components: 12, components_missing_data: 0,
  events: [], schedule: [], total_outflows: 900_000,
  first_underfunded_year: 2033, adequately_funded: false,
  suggested_level_contribution: 42_000, note: "",
};

describe("reserve study — an unverified suggestion says so", () => {
  const mountAsset = async (study: Record<string, unknown>) => {
    const { root, ui } = mount({ reserveStudy: vi.fn(async () => study) }, "P1");
    const host = document.createElement("div"); root.appendChild(host);
    await (ui as unknown as { renderAssetMgmt(h: HTMLElement): Promise<void> }).renderAssetMgmt(host);
    await flush(); await flush();
    return host;
  };

  it("warns when the solved figure did not clear the horizon", async () => {
    const host = await mountAsset({ ...STUDY, suggestion_clears_horizon: false });
    expect(host.textContent).toContain("did not clear the horizon when re-run");
    expect(host.textContent, "the figure is still shown — it is unreliable, not absent")
      .toContain("42,000");
  });

  it("stays silent when the figure verified — the paired control", async () => {
    // Without this the assertion above could pass with the warning rendered unconditionally.
    const host = await mountAsset({ ...STUDY, suggestion_clears_horizon: true });
    expect(host.textContent).toContain("42,000");
    expect(host.textContent).not.toContain("did not clear the horizon");
  });

  it("stays silent when the server did not answer — absent is not failed", async () => {
    // An older server omits the field. Inventing a warning from a missing value is its own wrong
    // answer, and one false alarm here costs trust in the figure every other time it is right.
    const host = await mountAsset(STUDY);
    expect(host.textContent).toContain("42,000");
    expect(host.textContent).not.toContain("did not clear the horizon");
  });

  it("says only what the flag licenses — no invented cause", async () => {
    // The first draft read "No flat contribution does; the shortfall needs a higher opening
    // balance...". That is FALSE: `need` is the exact closed-form minimum, so a failed verification
    // means the solved figure disagreed with the schedule, not that the horizon is unclearable.
    // Explaining a cause it cannot know is the same defect this banner exists to fix.
    const host = await mountAsset({ ...STUDY, suggestion_clears_horizon: false });
    expect(host.textContent).not.toContain("No flat contribution");
    expect(host.textContent).toContain("unreliable");
  });
});

/**
 * R35-DEAL-MEMORY — the $/SF strip must describe the hard cost that is on screen NOW.
 *
 * Review finding, 2026-08-27: the strip was painted once by `renderBudget()`, so editing
 * "Hard cost $" left a comparison for the PREVIOUS hard cost sitting beside the new number. That is
 * the defect class this whole release is about — a report that misdescribes what it reports on —
 * and it is worse on an underwriting screen than most places, because the two numbers are adjacent
 * and the stale one looks like it was computed from the fresh one.
 *
 * Driven through `refreshDealMemory`, the seam the fix created, rather than through a keystroke:
 * the debounce is `window.setTimeout` and pinning a timer would test the scheduler, not the sum.
 */
describe("the deal-memory strip follows the hard cost", () => {
  function mountBudget(pid: string | null = "P1") {
    const api = {
      dealMemoryBeside: vi.fn().mockResolvedValue({
        metric: "cost_per_sf", status: "insufficient_history", entered: null,
      }),
    };
    const root = document.createElement("div");
    document.body.replaceChildren(root);
    const ui = new ProformaUI(root, api as unknown as ApiClient, vi.fn(), () => pid);
    const priv = ui as unknown as {
      a: { cost_lines: { category: string; amount: number }[] };
      memoryEl?: HTMLElement;
      refreshDealMemory(): void;
    };
    // mount a connected element for the strip — `refreshDealMemory` refuses to paint a detached one
    const el = document.createElement("div"); root.appendChild(el); priv.memoryEl = el;
    return { api, priv };
  }

  it("sends the CURRENT hard-cost total, not the one from first render", () => {
    const { api, priv } = mountBudget();
    priv.refreshDealMemory();
    expect(api.dealMemoryBeside).toHaveBeenLastCalledWith("P1", 20_000_000);

    // the edit the reviewer described: change the hard line, refresh, expect the NEW total
    const hard = priv.a.cost_lines.find((c) => c.category === "hard")!;
    hard.amount = 26_500_000;
    priv.refreshDealMemory();
    expect(api.dealMemoryBeside).toHaveBeenLastCalledWith("P1", 26_500_000);
  });

  it("sums every hard line rather than reading cost_lines[1]", () => {
    // The default deal happens to put hard cost second. A budget synced from the GC's does not, and
    // an index would have compared the wrong line against the firm's own history — silently, since
    // any number looks plausible in a $/SF strip.
    const { api, priv } = mountBudget();
    priv.a.cost_lines.push({ category: "hard", amount: 1_000_000 } as never);
    priv.refreshDealMemory();
    expect(api.dealMemoryBeside).toHaveBeenLastCalledWith("P1", 21_000_000);
  });

  it("asks nothing when there is no project", () => {
    const { api, priv } = mountBudget(null);
    priv.refreshDealMemory();
    expect(api.dealMemoryBeside).not.toHaveBeenCalled();
  });
});

/**
 * DEAD-FIELD / renderAppraisal — the valuation panel says what the PDF of the same response says.
 *
 * Found by a TYPE-AWARE unread-field pass (the TS compiler API resolving each property access to its
 * declaring `PropertySignature`, rather than matching identifiers). Every field asserted below is one
 * the server computes, `report_builders/finance.py` prints, and this screen did not read — so a user
 * comparing the on-screen valuation with the exported valuation report saw less on screen.
 *
 * The worst case is the first test. `reconcile()` drops any approach whose value is zero and returns
 * `value: 0.0` when none is usable, and the panel printed `money(0)` — "$0" in 28px as an opinion of
 * value. A property that could not be appraised was displayed as a property worth nothing, while the
 * PDF printed "(insufficient data)". It is reachable with no exception in the way: `appraisal_inputs`
 * coalesces every input through `float(x or 0.0)` and `income_approach` guards its own divide.
 */
describe("renderAppraisal — the screen no longer says less than the PDF", () => {
  const ZERO_APPROACH = { approach: "", value: 0 };
  const base = (over: Record<string, unknown> = {}) => ({
    inputs: { replacement_cost_new: 0, land_value: 0, depreciation_pct: 0, stabilized_noi: 0,
              cap_rate: 0, subject_sqft: 0, subject_units: null, has_proforma: false },
    cost: { ...ZERO_APPROACH, approach: "cost", replacement_cost_new: 0, depreciation_pct: 0,
            depreciation_amount: 0, depreciated_improvements: 0, land_value: 0 },
    income: { ...ZERO_APPROACH, approach: "income", stabilized_noi: 0, cap_rate: 0,
              method: "direct_capitalization" },
    sales_comparison: { ...ZERO_APPROACH, approach: "sales_comparison", comp_count: 0, basis: "none",
                        median_price_psf: null, median_price_per_unit: null, implied_cap_rate: null },
    reconciliation: { value: 0, contributions: [], approaches_used: [],
                      range: { low: 0, high: 0, spread_pct: 0 } },
    comp_count: 0,
    ...over,
  });

  /** Render the valuation tab against a canned appraisal response and return its text. */
  const paint = async (v: Record<string, unknown>) => {
    const { root, ui } = mount({ appraisal: vi.fn().mockResolvedValue(v), reportUrl: () => "#" }, "p1");
    const host = document.createElement("div"); root.appendChild(host);
    await (ui as unknown as { renderAppraisal(h: HTMLElement): Promise<void> }).renderAppraisal(host);
    await flush();
    /** The value cell of the approach-table row whose label cell is exactly `label`.
     *
     *  Reading the row rather than the page text on purpose: adjacent `<td>`s concatenate with no
     *  separator, so `textContent` gives "Cap rate—" and an assertion written the natural way silently
     *  never matches. Worse, a substring assertion over the whole panel can be satisfied by a DIFFERENT
     *  card — "$0" appears in all three — so it would pass whatever the row under test said. */
    const cell = (label: string): string | null => {
      for (const tr of host.querySelectorAll("tr")) {
        const [k, val] = tr.querySelectorAll("td");
        if (k?.textContent?.trim() === label) return val?.textContent?.trim() ?? null;
      }
      return null;
    };
    return { host, cell, txt: (host.textContent ?? "").replace(/\s+/g, " ") };
  };

  it("a project nothing could value shows an em dash and why — never '$0' as an opinion of value", async () => {
    const { host, txt } = await paint(base());
    expect(txt).toContain("Insufficient data");
    expect(txt).toContain("No proforma is saved");                 // reads `inputs.has_proforma`
    // The headline itself must not be a money figure. Assert on the ELEMENT, not the page text:
    // "$0" appears legitimately in the approach cards below, and matching the whole panel would pass
    // whatever the headline said.
    const headline = host.querySelector('div[style*="font-size:28px"]');
    expect(headline?.textContent).toBe("—");
  });

  it("names which approaches reconciled into the value, and says the rest were excluded", async () => {
    const { txt } = await paint(base({
      inputs: { ...base().inputs, has_proforma: true },
      cost: { ...base().cost, value: 4_000_000 },
      income: { ...base().income, value: 5_000_000, cap_rate: 0.055, stabilized_noi: 275_000 },
      reconciliation: { value: 4_600_000, approaches_used: ["income", "cost"],
                        contributions: [{ approach: "income", value: 5_000_000, weight: 0.6 },
                                        { approach: "cost", value: 4_000_000, weight: 0.4 }],
                        range: { low: 4_000_000, high: 5_000_000, spread_pct: 0.217 } },
    }));
    expect(txt).toContain("Reconciled from 2 of 3 approaches: income, cost");
    expect(txt).toContain("the rest produced no value and were excluded");
  });

  it("does not claim approaches were excluded when all three reconciled", async () => {
    const { txt } = await paint(base({
      reconciliation: { value: 5_000_000, approaches_used: ["income", "sales_comparison", "cost"],
                        contributions: [], range: { low: 4e6, high: 6e6, spread_pct: 0.4 } },
    }));
    expect(txt).toContain("Reconciled from 3 of 3 approaches");
    expect(txt).not.toContain("were excluded");
  });

  it("shows the median that MATCHES the basis — a $/unit basis is not a blank $/SF row", async () => {
    const { cell } = await paint(base({
      sales_comparison: { ...base().sales_comparison, basis: "$/unit", comp_count: 4,
                          median_price_psf: null, median_price_per_unit: 210_000, value: 8_400_000 },
      reconciliation: { value: 8_400_000, approaches_used: ["sales_comparison"], contributions: [],
                        range: { low: 8_400_000, high: 8_400_000, spread_pct: 0 } },
    }));
    expect(cell("Median $/unit")).toBe("$210,000");
    expect(cell("Median $/SF"), "the $/SF row must be GONE, not merely blank").toBeNull();
  });

  it("labels a raw-median basis as a sale price rather than a $/SF that is not one", async () => {
    const { cell } = await paint(base({
      sales_comparison: { ...base().sales_comparison, basis: "median price", comp_count: 3,
                          value: 3_100_000 },
    }));
    expect(cell("Median sale price")).toBe("$3,100,000");
    expect(cell("Median $/SF")).toBeNull();
  });

  it("shows the implied cap rate the comparables carry, and a dash when they carry none", async () => {
    const withCap = await paint(base({
      sales_comparison: { ...base().sales_comparison, basis: "$/SF", median_price_psf: 310,
                          implied_cap_rate: 0.0545, comp_count: 5, value: 5_100_000 },
    }));
    expect(withCap.cell("Implied cap rate")).toBe("5.45%");
    const without = await paint(base());
    expect(without.cell("Implied cap rate")).toBe("—");
  });

  it("shows the depreciation PERCENTAGE beside the amount deducted", async () => {
    const { cell } = await paint(base({
      cost: { ...base().cost, replacement_cost_new: 10_000_000, depreciation_pct: 0.15,
              depreciation_amount: 1_500_000, depreciated_improvements: 8_500_000, value: 8_500_000 },
    }));
    expect(cell("Less depreciation")).toBe("-$1,500,000 (15%)");
  });

  it("shows 0% depreciation rather than omitting it — new construction is the DEFAULT case", async () => {
    // The assertion that would have caught the first version of this fix, which used a truthy guard
    // and dropped "(0%)" precisely where `report_builders/finance.py` prints it unconditionally.
    // For a development tool most subjects ARE new construction, so this is the common path.
    const { cell } = await paint(base({
      cost: { ...base().cost, replacement_cost_new: 9_000_000, depreciation_pct: 0,
              depreciation_amount: 0, depreciated_improvements: 9_000_000, value: 9_000_000 },
    }));
    expect(cell("Less depreciation")).toBe("-$0 (0%)");
  });

  it("shows a cap rate of zero as a dash, not as a 0.00% capitalisation rate", async () => {
    const { cell, txt } = await paint(base());
    expect(cell("Cap rate")).toBe("—");
    expect(txt).not.toContain("0.00%");
  });

  it("names comparables the appraiser excluded, so a shrunken sample is a decision and not a mood", async () => {
    const { txt } = await paint(base({
      excluded_comparables: [{ id: "c1", ref: "COMP-004", reason: "excluded by the appraiser" },
                             { id: "c2", ref: "COMP-009", reason: "excluded by the appraiser" }],
    }));
    expect(txt).toContain("2 comparables were excluded by the appraiser");
    expect(txt).toContain("COMP-004, COMP-009");
  });

  it("says nothing about exclusions when the server named none", async () => {
    const { txt } = await paint(base());
    expect(txt).not.toContain("excluded by the appraiser");
  });
});

describe("renderOperations — an empty rent roll must not take the T-12 card with it", () => {
  // The early `return` on `rr.lease_count === 0` silenced every card below it, including the
  // seller's-T-12 card — which needs no lease at all: it normalises a PASTED statement. In an
  // acquisition the T-12 arrives before any lease exists in this system, so the card was
  // unreachable in precisely the case it is for. *An early return written for one card silenced
  // every card below it.* Found by review, on a line the diff never touched.
  const EMPTY_ROLL = {
    lease_count: 0, occupancy_pct: 0, base_rent_annual: 0, in_place_gross_income: 0, walt_years: 0,
  };
  const FULL_ROLL = { ...EMPTY_ROLL, lease_count: 4, occupancy_pct: 92, base_rent_annual: 1_200_000 };

  const ops = async (rentRoll: unknown) => {
    const api = {
      rentRoll: async () => rentRoll,
      reportUrl: () => "#",
      netEffectiveRent: async () => { throw new Error("no roll"); },
      rentRollScrub: async () => { throw new Error("no roll"); },
      dealAuthority: async () => ({ entries: [], gate: { blocking: [] } }),
      leaseManagement: async () => { throw new Error("none"); },
    };
    const { root, ui } = mount(api, "p1");
    const host = document.createElement("div");
    root.appendChild(host);
    await (ui as unknown as { renderOperations(h: HTMLElement): Promise<void> })
      .renderOperations(host);
    await flush();
    return host;
  };

  it("THE DEFECT: the T-12 card mounts even with no active leases", async () => {
    const host = await ops(EMPTY_ROLL);
    expect(host.textContent).toContain("No active leases yet");
    expect(host.textContent).toContain("Seller's T-12");
    // ...and says so, rather than leaving the reader to wonder why it is there
    expect(host.textContent).toContain("does not need them");
  });

  it("...and the rent-roll card itself is still withheld, because it has nothing to say", async () => {
    const host = await ops(EMPTY_ROLL);
    expect(host.textContent).not.toContain("Rent roll (operating)");
  });

  it("a populated roll still renders both", async () => {
    const host = await ops(FULL_ROLL);
    expect(host.textContent).toContain("Rent roll (operating)");
    expect(host.textContent).toContain("Seller's T-12");
    expect(host.textContent).not.toContain("No active leases yet");
  });
});

describe("renderOperations — a normalisation invalidates the quality cards", () => {
  // The caller's generation token advanced only on a new SCRUB, so a scrub in flight from one T-12
  // could land under a newly normalised one, captioned "run against the normalised T-12 above".
  // `t12Card.test.ts` proves the card FIRES `onNormaliseStart`; this proves the caller acts on it,
  // which is a different claim — and the mutation that wires the hook to nothing passed until this
  // existed. *A hook tested only at its source is a hook nobody has shown is connected.*
  //
  // NEITHER OF THOSE TWO MEASURES THE TOKEN ITSELF, which went unnoticed until OPS-REENTRY's
  // mutation run: ignoring `gen === qualityGen` passed both. The discrimination is pinned in
  // "the generation token must DISCRIMINATE, not merely exist" at the end of this file — do not
  // read this block as coverage of it.
  it("THE POINT: normalising repaints the quality cards from scratch", async () => {
    let nerCalls = 0;
    const api = {
      rentRoll: async () => ({
        lease_count: 4, occupancy_pct: 92, base_rent_annual: 1_200_000,
        in_place_gross_income: 1_100_000, walt_years: 5,
      }),
      reportUrl: () => "#",
      netEffectiveRent: async () => { nerCalls++; throw new Error("not the subject"); },
      rentRollScrub: async () => { throw new Error("not the subject"); },
      dealAuthority: async () => ({ entries: [], gate: { blocking: [] } }),
      leaseManagement: async () => { throw new Error("none"); },
      normalizeT12: async () => ({
        stopped: false, tie_out: { reconciles: true, deltas: {}, tolerance: 1 },
        source_totals: { income: 3_600_000, expense: 240_000, noi: 3_360_000 },
        mapped_totals: { income: 3_600_000, expense: 240_000, noi: 3_360_000 },
        line_count: 2, unmapped_count: 0, unmapped: [], categories: {},
      }),
    };
    const { root, ui } = mount(api, "p1");
    const host = document.createElement("div");
    root.appendChild(host);
    await (ui as unknown as { renderOperations(h: HTMLElement): Promise<void> })
      .renderOperations(host);
    await flush();
    expect(nerCalls, "the initial paint").toBe(1);

    const ta = host.querySelector("textarea")!;
    ta.value = "Gross potential rent, 3600000\nRepairs, 240000";
    const go = [...host.querySelectorAll("button")]
      .find((b) => /Normalise/i.test(b.textContent ?? ""))!;
    go.click();
    await flush();
    await flush();
    expect(nerCalls, "and a repaint once a NEW statement is normalised").toBe(2);
  });
});

describe("renderOperations — OPS-REENTRY: two renders racing for one host", () => {
  // `showTab("ops")` calls `renderOperations(sections.ops)` on EVERY click of the Operations tab,
  // into the same element. Click away and back while the first render's requests are in flight and
  // two renders are live against one host — whichever finishes LAST wins the DOM, the status bar
  // and the error line. These four pin the stale render standing down at each of those writes.
  //
  // It is also the third invalidator of a pending quality paint, and the one the per-closure
  // generation token above cannot see: a second render builds a new closure with its own
  // `qualityGen`, so the FIRST closure's guard still answers yes about its own last generation.
  function deferred<T>() {
    let resolve!: (v: T) => void;
    let reject!: (e: unknown) => void;
    const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
  }

  /** Wait for a condition rather than counting microtask turns — the number of turns between a
   *  rejection and the next request depends on how many `await`s sit between them, so a hard-coded
   *  flush count is a test that breaks when the code it watches is refactored, for no real reason. */
  const until = async (what: string, p: () => boolean) => {
    for (let i = 0; i < 100 && !p(); i++) await flush();
    if (!p()) throw new Error(`timed out waiting for ${what}`);
  };

  /** Resolve to whether a render FINISHED, instead of awaiting it. A superseded render must stand
   *  down, which means it must also terminate: with the epoch guard broken it carries on into
   *  requests the test will never answer and a bare `await` hangs for ever. *A mutation that hangs
   *  the suite is a worse signal than one that fails it*, so the property is asserted. */
  const settled = async (p: Promise<unknown>) => {
    let done = false;
    const mark = () => { done = true; };
    void p.then(mark, mark);
    for (let i = 0; i < 100 && !done; i++) await flush();
    return done;
  };

  const roll = (occupancy_pct: number) => ({
    lease_count: 4, occupancy_pct, base_rent_annual: 1_200_000,
    in_place_gross_income: 1_100_000, walt_years: 5,
  });
  const LM = {
    renewals: { expiring: {}, holdover_count: 0, options_outstanding: 0, at_risk_rent: 0 },
    escalations: { current_base_rent: 1_000, projected_base_rent: 1_100, years: 5 },
    cam: { recoverable_income: 0 },
  };

  function harness(opts: { deferLease?: boolean } = {}) {
    const rolls: ReturnType<typeof deferred<unknown>>[] = [];
    const ners: ReturnType<typeof deferred<unknown>>[] = [];
    const leases: ReturnType<typeof deferred<unknown>>[] = [];
    const api = {
      rentRoll: () => { const d = deferred<unknown>(); rolls.push(d); return d.promise; },
      netEffectiveRent: () => { const d = deferred<unknown>(); ners.push(d); return d.promise; },
      rentRollScrub: async () => { throw new Error("not the subject"); },
      dealAuthority: async () => ({ entries: [], gate: { blocking: [] } }),
      leaseManagement: () => {
        if (!opts.deferLease) return Promise.reject(new Error("none"));
        const d = deferred<unknown>(); leases.push(d); return d.promise;
      },
      reportUrl: () => "#",
    };
    const { root, ui, setStatus } = mount(api, "p1");
    const host = document.createElement("div");
    root.appendChild(host);
    const ops = ui as unknown as { renderOperations(h: HTMLElement): Promise<void> };
    return { host, setStatus, rolls, ners, leases, until, settled,
             run: () => ops.renderOperations(host) };
  }

  it("THE DEFECT: the older render must not repaint the host after the newer one has", async () => {
    const h = harness();
    const a = h.run();                       // first click — its rent roll never comes back yet
    const b = h.run();                       // second click supersedes it
    h.rolls[1]!.resolve(roll(92));
    await until("the newer render to reach its quality paint", () => h.ners.length === 1);
    h.ners[0]!.reject(new Error("not the subject"));
    expect(await h.settled(b), "the render terminates").toBe(true);
    await flush();
    expect(h.host.textContent, "the newer render owns the panel").toContain("92%");

    h.rolls[0]!.resolve(roll(11));           // the stale render's data finally arrives
    expect(await h.settled(a), "the render terminates").toBe(true);
    await flush();
    expect(h.host.textContent, "and the stale one does not take it back").not.toContain("11%");
    expect(h.host.textContent).toContain("92%");
  });

  it("a stale quality run's status write is suppressed — guarding the commit is not guarding the report", async () => {
    const h = harness();
    const a = h.run();
    h.rolls[0]!.resolve(roll(92));
    await until("the first render to reach its quality paint", () => h.ners.length === 1);
    const b = h.run();                       // supersede it while its NER is still in flight
    h.rolls[1]!.resolve(roll(92));
    await until("the second render to reach its own", () => h.ners.length === 2);
    h.ners[1]!.reject(new Error("down"));    // B: both engines rejected → one status line
    expect(await h.settled(b), "the render terminates").toBe(true);
    await flush();
    const said = () => h.setStatus.mock.calls.filter((c) => /quality unavailable/.test(String(c[0]))).length;
    expect(said(), "B reports its own failure").toBe(1);

    h.ners[0]!.reject(new Error("down"));    // A's failure lands after B rendered
    expect(await h.settled(a), "the render terminates").toBe(true);
    await flush();
    expect(said(), "the superseded run stays quiet").toBe(1);
    // And it carries on past its quality paint into the rest of the render, so the guard has to be
    // re-asked there too: `renderT12Card` mounts synchronously and would append a SECOND seller's
    // T-12 card into the panel this render no longer owns.
    expect(h.host.querySelectorAll("textarea").length,
           "one T-12 card, from the render that owns the host").toBe(1);
  });

  it("a stale render's error line must not wipe the live panel", async () => {
    const h = harness();
    const a = h.run();
    const b = h.run();
    h.rolls[1]!.resolve(roll(92));
    await until("the newer render to reach its quality paint", () => h.ners.length === 1);
    h.ners[0]!.reject(new Error("not the subject"));
    expect(await h.settled(b), "the render terminates").toBe(true);
    await flush();

    h.rolls[0]!.reject(new Error("stale boom"));
    expect(await h.settled(a), "the render terminates").toBe(true);
    await flush();
    expect(h.host.textContent, "the error belongs to a render nobody is watching").not.toContain("stale boom");
    expect(h.host.textContent).toContain("92%");
  });

  it("a stale lease card must not append into the live panel", async () => {
    const h = harness({ deferLease: true });
    const a = h.run();
    h.rolls[0]!.resolve(roll(92));
    await until("the first render to reach its quality paint", () => h.ners.length === 1);
    h.ners[0]!.reject(new Error("not the subject"));
    await until("the first render to request lease management", () => h.leases.length === 1);
    const b = h.run();
    h.rolls[1]!.resolve(roll(92));
    await until("the second render to reach its own quality paint", () => h.ners.length === 2);
    h.ners[1]!.reject(new Error("not the subject"));
    await until("the second render to request lease management", () => h.leases.length === 2);
    h.leases[1]!.reject(new Error("none"));  // B renders no lease card
    expect(await h.settled(b), "the render terminates").toBe(true);
    await flush();
    expect(h.host.textContent).not.toContain("Lease management");

    h.leases[0]!.resolve(LM);                // the stale render's card finally arrives
    expect(await h.settled(a), "the render terminates").toBe(true);
    await flush();
    expect(h.host.textContent, "it belongs to a render that was replaced").not.toContain("Lease management");
  });
});

describe("renderOperations — the generation token must DISCRIMINATE, not merely exist", () => {
  // CR-REVIEW-3 made every normalisation advance `qualityGen`, and the test beside it asserts the
  // card FIRES `onNormaliseStart` and that the caller repaints. Both are about the hook. **Neither
  // is about the token**: a mutation reducing `fresh()` to the panel-level epoch alone — so the
  // token is computed and ignored — passed all of those tests. *A guard can be load-bearing and
  // have no mutation that reds, and the hook tests read exactly like coverage of it.*
  //
  // The property is that the OLDER quality run does not commit after the newer one has, within one
  // render. Two NER calls, resolved out of order, with different Face GPR so the committed card
  // says which generation wrote it.
  function deferred<T>() {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((res) => { resolve = res; });
    return { promise, resolve };
  }
  const ner = (face_gpr_annual: number) => ({
    lease_count: 2, skipped_count: 0, excluded_not_active: 0, skipped: [], leases: [],
    face_gpr_annual, discount_rate: 0.08, ner_gpr_annual_discounted: face_gpr_annual,
    ner_gpr_annual_straight_line: face_gpr_annual, concession_load_pct: 0,
    face_to_ner_delta_annual: 0, face_to_ner_delta_pct: 0, lc_included: true,
  });

  it("THE POINT: a superseded quality run does not overwrite the newer one's cards", async () => {
    const ners: ReturnType<typeof deferred<unknown>>[] = [];
    const api = {
      rentRoll: async () => ({
        lease_count: 4, occupancy_pct: 92, base_rent_annual: 1_200_000,
        in_place_gross_income: 1_100_000, walt_years: 5,
      }),
      netEffectiveRent: () => { const d = deferred<unknown>(); ners.push(d); return d.promise; },
      rentRollScrub: async () => { throw new Error("not the subject"); },
      dealAuthority: async () => ({ entries: [], gate: { blocking: [] } }),
      leaseManagement: async () => { throw new Error("none"); },
      reportUrl: () => "#",
      normalizeT12: async () => ({
        stopped: false, tie_out: { reconciles: true, deltas: {}, tolerance: 1 },
        source_totals: { income: 3_600_000, expense: 240_000, noi: 3_360_000 },
        mapped_totals: { income: 3_600_000, expense: 240_000, noi: 3_360_000 },
        line_count: 2, unmapped_count: 0, unmapped: [], categories: {},
        // `incomeFromT12` reads THIS, and without it the hand-off button stays hidden — which the
        // first draft of this test did not notice, because the button exists in the DOM from the
        // start with `display:none` and a text match found it anyway. *A control located is not a
        // control shown*, and clicking a hidden one is a click that quietly does nothing.
        by_category: [
          { category: "gross_potential_rent", amount: 3_600_000 },
          { category: "bad_debt", amount: 12_000 },
        ],
      }),
    };
    const { root, ui } = mount(api, "p1");
    const host = document.createElement("div");
    root.appendChild(host);
    const run = (ui as unknown as { renderOperations(h: HTMLElement): Promise<void> })
      .renderOperations(host);

    const spin = async (what: string, p: () => boolean) => {
      for (let i = 0; i < 100 && !p(); i++) await flush();
      if (!p()) throw new Error(`timed out waiting for ${what}`);
    };
    // The render AWAITS its first quality paint before mounting the T-12 card, so generation 1 has
    // to land before there is a Normalise button to press at all — which is itself why the token's
    // discrimination is only observable from the second normalisation onwards.
    await spin("the first quality run", () => ners.length === 1);
    ners[0]!.resolve(ner(900_900));
    await spin("the T-12 card to mount", () => host.querySelector("textarea") !== null);

    // Two more paints, from the card's two hooks: `onNormaliseStart` when a normalisation begins,
    // and `scrubWithIncome` when the reader takes the normalised statement into the scrub — a
    // separate button, which is why this needs two clicks rather than one. Generations 2 and 3.
    const click = (re: RegExp) => [...host.querySelectorAll("button")]
      .find((b) => re.test(b.textContent ?? ""))!.click();
    const ta = host.querySelector("textarea")!;
    ta.value = "Gross potential rent, 3600000\nRepairs, 240000";
    click(/Normalise/i);
    await spin("the paint the normalisation starts", () => ners.length === 2);
    await spin("the scrub hand-off to be SHOWN", () => [...host.querySelectorAll("button")]
      .some((b) => /Use in the rent-roll scrub/i.test(b.textContent ?? "")
                   && (b as HTMLButtonElement).style.display !== "none"));
    click(/Use in the rent-roll scrub/i);
    await spin("the paint the hand-off starts", () => ners.length === 3);

    ners[2]!.resolve(ner(222_222));            // the newer generation commits first
    await spin("the newer generation to paint", () => /222,222/.test(host.textContent ?? ""));

    ners[1]!.resolve(ner(111_111));            // the superseded one lands late
    await flush(); await flush(); await flush();
    expect(host.textContent, "the superseded generation does not take the card back")
      .not.toContain("111,111");
    expect(host.textContent, "and the newer one still holds it").toContain("222,222");
    await run;
  });
});

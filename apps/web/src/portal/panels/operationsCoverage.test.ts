/**
 * CMMS-TRUNC — the maintenance panel must render the BASIS of the two scanned KPIs.
 *
 * `services/api/test_verdict_coverage.py` derives, from the server source, which engines return a
 * verdict over a subset and which screens read the coverage beside it. That derivation is
 * source-level: it can see that the panel names `pm_scanned`, and it CANNOT see a render wrapped in
 * `if (false)`. This is the other half, written down rather than discovered later — the same bargain
 * the eighteenth gate's own docstring records.
 */
import { describe, expect, it, vi } from "vitest";

import type { PanelContext } from "../panelContext";
import { renderOperations } from "./operations";

const KPIS = {
  total: 1200, open: 400, completed: 800, overdue: 37,
  open_by_priority: { High: 12, Medium: 300, Low: 88 },
  by_type: { Preventive: 900, Corrective: 300 },
  pm_compliance_pct: 81.2, mttr_days: 3.5,
  pm_scanned: 2000, mttr_scanned: 2000, scan_truncated: true,
};

function ctx(api: Record<string, unknown>): PanelContext {
  const root = document.createElement("div");
  return {
    root,
    host: { projectId: () => "p1", api } as unknown as PanelContext["host"],
    mods: [],
    activeKey: "__operations__",
    bar: (title: string) => { const b = document.createElement("div"); b.textContent = title; return b; },
    buildNav: () => undefined,
    renderHome: async () => undefined,
    openModule: async () => undefined,
    navigate: () => undefined,
    hasDest: () => true,
  } as unknown as PanelContext;
}

function api(kpis: Record<string, unknown>) {
  return {
    cmmsKpis: vi.fn().mockResolvedValue(kpis),
    fcaIndex: vi.fn().mockResolvedValue({ elements: 0, open_deficiencies: 0, fci_pct: 0, band: "unknown", note: "" }),
    moduleRecordsCached: vi.fn().mockResolvedValue({ value: [], cachedAt: null }),
    moduleRecords: vi.fn().mockResolvedValue([]),
  };
}

describe("CMMS-TRUNC — the maintenance KPI basis is on the screen", () => {
  it("names what PM compliance and MTTR were measured over, and says when the scan was cut", async () => {
    const c = ctx(api(KPIS));
    await renderOperations(c);
    const text = c.root.textContent ?? "";
    expect(text).toContain("81.2%");
    expect(text).toContain("2000");                 // the coverage, not only the metric
    expect(text).toMatch(/longer than the scan/);   // and that the window is a recent one
  });

  it("an untruncated scan still states its denominator rather than going silent", async () => {
    const c = ctx(api({ ...KPIS, pm_scanned: 14, mttr_scanned: 6, scan_truncated: false }));
    await renderOperations(c);
    const text = c.root.textContent ?? "";
    expect(text).toContain("14");
    expect(text).toContain("exact counts");
    expect(text).not.toMatch(/longer than the scan/);
  });

  it("the exact counts are rendered from the server's totals, never a page length", async () => {
    const c = ctx(api(KPIS));
    await renderOperations(c);
    const text = c.root.textContent ?? "";
    expect(text).toContain("400");   // open = total - completed, computed in SQL
    expect(text).toContain("37");    // overdue, an exact COUNT with the nonempty guard
  });
});

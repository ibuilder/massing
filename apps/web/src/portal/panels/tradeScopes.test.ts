// @vitest-environment happy-dom
import { describe, expect, it, vi } from "vitest";

import type { ScopeCoverage } from "../../api/procurement";

import { findings, renderTradeScopes } from "./tradeScopes";

const clean: ScopeCoverage = {
  packages: [{ id: "a", ref: "BP-001", name: "Plumbing", trade: "Plumbing", division: "22", budget: null, basis: "building type", section_count: 14 }],
  model_checked: true, finding_count: 0, missing_trades: [], gaps: [], dropped_shared: [], overlaps: [], shared: [], handoffs: [],
  by_others: [], same_division: [], unrecognised: [], unbudgeted: ["Plumbing"], decisions: ["Fire pump: depends"], note: "Advisory.",
  unassigned: [], wrong_facade: [], facade: "masonry", facade_basis: "brick veneer on CMU", facade_ruled_out: [],
};
const broken: ScopeCoverage = { ...clean, finding_count: 7,
  unassigned: [{ section: "25 50 00", title: "Facility Controls", division: "25", packages: [], division_name: "Integrated Automation" }],
  wrong_facade: [{ section: "04 20 00", title: "Unit Masonry", division: "04", packages: ["Masonry"], chosen: "curtain_wall" }],
  missing_trades: [{ division: "26", name: "Electrical", trade: "Electrical", discipline: "Electrical", cost_code: null, basis: "building type", why: "Needed", sections: 11 }],
  gaps: [{ section: "21 13 13", title: "Wet-Pipe", division: "21", packages: [] }],
  handoffs: [{ package: "HVAC", division: "26", division_name: "Electrical", text: "<img src=x>" }],
  dropped_shared: [{ section: "07 84 13", title: "Firestopping", division: "07", packages: ["Fire Protection"] }],
  overlaps: [{ section: "22 40 00", title: "Fixtures", division: "22", packages: ["A", "B"] }] };

async function mount(c: ScopeCoverage, created: string[] = []) {
  const api = { scopeCoverage: vi.fn().mockResolvedValue(c), exhibitDocxUrl: (_p: string, k: string, r: string) => `/${k}/${r}.docx`,
    writeTradeScopes: vi.fn().mockResolvedValue({ created, already_present: [], decisions: [], coverage: clean }) };
  const host = document.createElement("div"), open = vi.fn(), changed = vi.fn();
  await renderTradeScopes(host, api as never, "p", open, changed);
  return { host, open, changed, api };
}

describe("trade scopes panel", () => {
  it("states every kind of finding once, and as text", async () => {
    expect(findings(broken)).toHaveLength(broken.finding_count);
    const { host } = await mount(broken);
    for (const s of ["No package for Electrical", "Nobody carries 21 13 13", "HVAC leaves work to Division 26",
      "Fire Protection should carry its own Firestopping", "Bought twice: 22 40 00",
      // FACADE-SCOPE: a section that applies in a division with no package, and cladding still
      // carried for a wall the project is not building. Both are counted by the engine, so both
      // must appear here — the length check above is what makes that non-optional.
      "25 50 00 Facility Controls applies and is in nobody's contract",
      "Division 25 Integrated Automation has no package",
      "Masonry still carries 04 20 00 Unit Masonry, which is not the curtain_wall wall system",
    ]) expect(host.textContent).toContain(s);
    expect(host.querySelector("img")).toBeNull();
    expect(host.textContent).not.toContain("No gaps");
  });
  it("claims no gaps only when the building was read", async () => {
    expect((await mount(clean)).host.textContent).toContain("No gaps or double-buys found");
    const blind = (await mount({ ...clean, model_checked: false })).host.textContent;
    expect(blind).not.toContain("No gaps");
    expect(blind).toContain("missing trades can't be checked");
  });
  it("says which exterior wall the scopes were written for, and that undecided is a state", async () => {
    // FACADE-SCOPE: the chosen wall is named with the standard it came from...
    expect((await mount(clean)).host.textContent).toContain("Exterior wall: masonry — brick veneer on CMU.");
    // ...and with nothing chosen the panel says the cladding is in nobody's contract rather than
    // leaving a blank, which is what a reader would otherwise take for "no facade needed".
    const none = (await mount({ ...clean, facade: null, facade_basis: "", facade_ruled_out: ["unit masonry"] })).host.textContent;
    expect(none).toContain("Exterior wall: not chosen, so no package carries the cladding");
    expect(none).toContain("Ruled out: unit masonry.");
    // without a model the wall is not claimed either way: the register alone cannot say.
    expect((await mount({ ...clean, facade: null, facade_basis: "", model_checked: false })).host.textContent)
      .not.toContain("Exterior wall:");
  });
  it("opens the package's Word exhibit, and refreshes the picker after writing", async () => {
    const { host, open, changed } = await mount(clean, ["Electrical"]);
    host.querySelector<HTMLButtonElement>("details button")!.click();
    expect(open).toHaveBeenCalledWith("/bid_package/a.docx");
    host.querySelector<HTMLButtonElement>("button")!.click();
    await vi.waitFor(() => expect(host.textContent).toContain("Added: Electrical."));
    expect(changed).toHaveBeenCalledTimes(1);
  });
});

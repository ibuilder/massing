// @vitest-environment happy-dom
import { describe, expect, it, vi } from "vitest";

import type { ScopeCoverage } from "../../api/procurement";

import { findings, renderTradeScopes } from "./tradeScopes";

const clean: ScopeCoverage = {
  packages: [{ id: "a", ref: "BP-001", name: "Plumbing", trade: "Plumbing", division: "22", budget: null, basis: "building type", section_count: 14 }],
  model_checked: true, finding_count: 0, missing_trades: [], gaps: [], dropped_shared: [], overlaps: [], shared: [], handoffs: [],
  by_others: [], same_division: [], unrecognised: [], unbudgeted: ["Plumbing"], decisions: ["Fire pump: depends"], choices: { wall_system: null, stairs_by: null }, note: "Advisory.",
};
const broken: ScopeCoverage = { ...clean, finding_count: 5,
  missing_trades: [{ division: "26", name: "Electrical", trade: "Electrical", discipline: "Electrical", cost_code: null, basis: "building type", why: "Needed", sections: 11 }],
  gaps: [{ section: "21 13 13", title: "Wet-Pipe", division: "21", packages: [] }],
  handoffs: [{ package: "HVAC", division: "26", division_name: "Electrical", text: "<img src=x>" }],
  dropped_shared: [{ section: "07 84 13", title: "Firestopping", division: "07", packages: ["Fire Protection"] }],
  overlaps: [{ section: "22 40 00", title: "Fixtures", division: "22", packages: ["A", "B"] }] };

async function mount(c: ScopeCoverage, created: string[] = []) {
  const api = { scopeCoverage: vi.fn().mockResolvedValue(c), exhibitDocxUrl: (_p: string, k: string, r: string) => `/${k}/${r}.docx`,
    setScopeChoices: vi.fn(), writeTradeScopes: vi.fn().mockResolvedValue({ created, already_present: [], decisions: [], coverage: clean }) };
  const host = document.createElement("div"), open = vi.fn(), changed = vi.fn();
  await renderTradeScopes(host, api as never, "p", open, changed);
  return { host, open, changed, api };
}

describe("trade scopes panel", () => {
  it("states every kind of finding once, and as text", async () => {
    expect(findings(broken)).toHaveLength(broken.finding_count);
    const { host } = await mount(broken);
    for (const s of ["No package for Electrical", "Nobody carries 21 13 13", "HVAC leaves work to Division 26",
      "Fire Protection should carry its own Firestopping", "Bought twice: 22 40 00"]) expect(host.textContent).toContain(s);
    expect(host.querySelector("img")).toBeNull();
    expect(host.textContent).not.toContain("No gaps");
  });
  it("claims no gaps only when the building was read", async () => {
    expect((await mount(clean)).host.textContent).toContain("No gaps or double-buys found");
    const blind = (await mount({ ...clean, model_checked: false })).host.textContent;
    expect(blind).not.toContain("No gaps");
    expect(blind).toContain("missing trades can't be checked");
  });
  it("sends one choice, says what changed, and puts the old answer back when refused", async () => {
    const { host, api, changed } = await mount(clean);
    const wall = () => host.querySelector<HTMLSelectElement>("[data-choice=wall_system]")!;
    const pick = (v: string) => { wall().value = v; wall().dispatchEvent(new Event("change")); };
    expect(wall().selectedOptions[0]!.text).toBe("Not decided");
    const picked = { ...clean, choices: { wall_system: "masonry" as const, stairs_by: null } };
    api.setScopeChoices.mockResolvedValueOnce({ changed: ["Doors"], created: ["Masonry"], coverage: picked });
    pick("masonry");
    await vi.waitFor(() => expect(host.textContent).toContain("Added: Masonry. Updated: Doors."));
    expect(api.setScopeChoices).toHaveBeenCalledWith("p", { wall_system: "masonry" });
    expect(changed).toHaveBeenCalledTimes(1);
    expect([...wall().options].map((o) => o.text)).not.toContain("Not decided");
    api.setScopeChoices.mockRejectedValueOnce(new Error("Already closed or bid on: Doors."));
    pick("panel");
    await vi.waitFor(() => expect(host.textContent).toContain("Already closed or bid on: Doors."));
    expect(wall().value).toBe("masonry");
    expect(wall().disabled).toBe(false);
  });
  it("offers no choice when there is no model to write scopes from", async () => {
    expect((await mount({ ...clean, model_checked: false })).host.querySelector("select")).toBeNull();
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

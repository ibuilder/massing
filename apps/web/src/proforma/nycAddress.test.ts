// @vitest-environment happy-dom
import { describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../api/client";

import { renderMassingTab } from "./massingTab";

const site = {
  match: { bbl: "3016410059", label: "645 MADISON STREET, Brooklyn", borough: "Brooklyn", lat: 40.6, lon: -73.9, exact: false, confidence: 0.8 },
  bbl: "3016410059", address: "645 MADISON STREET", zip: "11221", lot_area_sf: 6500, frontage_ft: 65, depth_ft: 100,
  districts: ["R6B"], far: { residential: 2, commercial: 0, facility: 2 }, far_affordable_residential: 2.4,
  transit_zone: null, flags: ["Irregular lot: <b>x</b>"], blocked: null,
  massing: { lot_area: 603.87, lot_width: 19.812, lot_depth: 30.48, far: 2, use_type: "residential" as const },
  needs_input: [{ field: "height_limit", why: "" }], source: { dataset: "", name: "", version: "26v3" }, note: "Preliminary.",
};

async function run(answer: unknown) {
  const previewMassing = vi.fn().mockRejectedValue(new Error("stop"));
  const nycLookup = vi.fn().mockResolvedValue(answer);
  const root = document.createElement("div");
  renderMassingTab(root, { api: { previewMassing, nycLookup } as unknown as ApiClient, projectId: () => null,
    setStatus: () => undefined, adoptAssumptions: () => undefined });
  const form = root.querySelector("form")!;
  form.querySelector("input")!.value = "645 Madison Street";
  form.dispatchEvent(new Event("submit", { cancelable: true }));
  await vi.waitFor(() => expect(root.textContent).toContain("Preliminary."));
  const click = async () => {
    [...root.querySelectorAll("button")].find((b) => b.textContent === "Estimate yield")!.click();
    await vi.waitFor(() => expect(previewMassing).toHaveBeenCalled());
    return previewMassing.mock.lastCall![0];
  };
  return { root, click, nycLookup };
}

describe("NYC address lookup in the massing tab", () => {
  it("sends the looked-up lot and turns on the fitted layout", async () => {
    const { root, click, nycLookup } = await run(site);
    expect(nycLookup).toHaveBeenCalledWith("645 Madison Street", "residential");
    expect(root.textContent).toContain("placeholders: height limit");
    expect(root.textContent).toContain("not an exact one");
    expect(root.querySelector("b")?.textContent).not.toBe("x");
    expect(await click()).toMatchObject({ lot_width: 19.812, lot_depth: 30.48, lot_area: 603.87, far: 2,
      units: true, core: true, unit_layout: "corridor" });
  });
  it("drops the recorded lot area once the user types a different lot", async () => {
    const { root, click } = await run(site);
    const width = [...root.querySelectorAll("label")].find((l) => l.textContent === "Lot width (m)")!.querySelector("input")!;
    width.value = "40";
    expect((await click()).lot_area).toBeUndefined();
  });
  it("leaves the form alone when the use is not allowed", async () => {
    const { click } = await run({ ...site, blocked: "No floor area.", massing: null });
    expect(await click()).toMatchObject({ lot_width: 50, far: 3 });
  });
});

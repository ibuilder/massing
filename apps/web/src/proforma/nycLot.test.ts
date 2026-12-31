import { describe, expect, it, vi } from "vitest";

import type { ApiClient, CodeScreen, NycLot } from "../api/client";

import { renderMassingTab } from "./massingTab";
import { codeScreenHtml } from "./nycLot";

const lot = (over: Partial<NycLot> = {}): NycLot => ({
  bbl: "3051500001", address: "201 EAST 19 STREET", borough: "Brooklyn", zip: "11226", zoning: ["R7A"], overlays: [],
  special_districts: [], lot_area_sf: 15146, lot_front_ft: 125, lot_depth_ft: 121.17,
  far: { residential: 4, commercial: null, facility: 4 }, built_far: 3, lat: null, lon: null,
  massing_inputs: { lot_width: 38.1, lot_depth: 36.93, lot_area: 1407.1, far: 4, height_limit: 25.91,
    coverage_max: 0.8, rear_setback: 9.14 },
  notes: ["Rear yard is set to 30 ft (ZR 23-342)."], source: "NYC PLUTO 26v3", ...over });

const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };

function tab(answer: { lot: NycLot | null; candidates: NycLot[] }) {
  const nycLot = vi.fn().mockResolvedValue(answer);
  const previewMassing = vi.fn().mockRejectedValue(new Error("stop here"));
  const root = document.createElement("div");
  renderMassingTab(root, { api: { nycLot, previewMassing } as unknown as ApiClient, projectId: () => null,
    setStatus: () => {}, adoptAssumptions: () => {} });
  const button = (t: string) => [...root.querySelectorAll("button")].find((b) => b.textContent?.includes(t));
  const box = root.querySelector<HTMLInputElement>('input[aria-label^="New York City"]');
  return { root, nycLot, previewMassing, button, box: box as HTMLInputElement,
    search: async (t: string) => { (box as HTMLInputElement).value = t; button("Look up lot")?.click(); await flush(); },
    sent: async () => { button("Estimate yield")?.click(); await flush(); return previewMassing.mock.calls.at(-1)?.[0]; } };
}

describe("NYC lot lookup in the massing tab", () => {
  it("sends the lot's figures, its true area and the NYC screen", async () => {
    const t = tab({ lot: lot(), candidates: [] });
    await t.search("201 East 19th St, Brooklyn");
    expect(t.nycLot).toHaveBeenCalledWith({ address: "201 East 19th St, Brooklyn" }, "residential");
    expect(await t.sent()).toMatchObject({ lot_width: 38.1, lot_depth: 36.93, lot_area: 1407.1, far: 4,
      height_limit: 25.91, coverage_max: 0.8, rear_setback: 9.14, jurisdiction: "nyc" });
    expect(t.root.textContent).toContain("Rear yard is set to 30 ft");
  });

  it("drops the recorded area once a dimension is edited", async () => {
    const t = tab({ lot: lot(), candidates: [] });
    await t.search("201 East 19th St");
    const width = [...t.root.querySelectorAll("label")].find((l) => l.textContent === "Lot width (m)")?.querySelector("input");
    width!.value = "20"; width!.dispatchEvent(new Event("input"));
    const p = await t.sent();
    expect(p.lot_width).toBe(20);
    expect(p.lot_area).toBeUndefined();
  });

  it("offers an ambiguous address and changes nothing until one is picked", async () => {
    const t = tab({ lot: null, candidates: [lot(), lot({ borough: "Bronx" })] });
    await t.search("201 East 19 St");
    expect(await t.sent()).not.toHaveProperty("jurisdiction");
    t.button("Bronx")?.click();
    expect(await t.sent()).toMatchObject({ far: 4, jurisdiction: "nyc" });
  });

  it("blanks dimensions the next lot does not record", async () => {
    const t = tab({ lot: lot(), candidates: [] });
    await t.search("201 East 19th St");
    t.nycLot.mockResolvedValue({ lot: lot({ massing_inputs: { lot_area: 400, far: 2 } }), candidates: [] });
    await t.search("9 Other St");
    const p = await t.sent();
    expect(p).toMatchObject({ lot_area: 400, far: 2 });
    expect(p.lot_width).toBeUndefined();
    expect(p.lot_depth).toBeUndefined();
  });

  it("never sizes a lot on the last one's zoning", async () => {
    const t = tab({ lot: lot(), candidates: [] });
    const box = (l: string) => [...t.root.querySelectorAll("label")].find((x) => x.textContent === l)!.querySelector("input")!;
    await t.search("201 East 19th St");
    t.nycLot.mockResolvedValue({ lot: lot({ zoning: ["M1-1"], massing_inputs: { lot_width: 30, lot_depth: 30, lot_area: 900 } }), candidates: [] });
    await t.search("9 Factory St");
    expect([box("FAR").value, box("Coverage max").value, box("Rear setback (m)").value]).toEqual(["", "0.6", "6"]);
    expect(await t.sent()).toBeUndefined();
    expect(t.root.textContent).toContain("Enter the FAR");
    box("FAR").value = "1";
    expect(await t.sent()).toMatchObject({ far: 1, coverage_max: 0.6, rear_setback: 6, lot_area: 900 });
  });

  it("keeps a coverage typed by hand when a lot does not supply one", async () => {
    const t = tab({ lot: lot({ massing_inputs: { lot_width: 30, lot_depth: 30, far: 2 } }), candidates: [] });
    [...t.root.querySelectorAll("label")].find((x) => x.textContent === "Coverage max")!.querySelector("input")!.value = "0.7";
    await t.search("9 Other St");
    expect(await t.sent()).toMatchObject({ far: 2, coverage_max: 0.7 });
  });

  it("recognises a BBL", async () => {
    const t = tab({ lot: lot(), candidates: [] });
    await t.search("3-05150-0001");
    expect(t.nycLot).toHaveBeenCalledWith({ bbl: "3-05150-0001" }, "residential");
  });
});

it("shows failures first, links the section, and always prints what was not checked", () => {
  const c = (id: string, status: "ok" | "fail" | "verify") => ({ id, name: id, status, value: status === "verify" ? null : 1,
    limit: 2, unit: "ft", section: "BC 1020.4", source: "https://www.nyc.gov/x.pdf", note: "" });
  const s: CodeScreen = { jurisdiction: "nyc", checks: [c("passes", "ok"), c("asks", "verify"), c("<b>breaks", "fail")],
    counts: { ok: 1, fail: 1, verify: 1 }, assumes: ["sprinklered"], not_covered: ["Multiple Dwelling Law"], note: "not a review" };
  const d = document.createElement("div"); d.innerHTML = codeScreenHtml(s);
  expect([...d.querySelectorAll("ul")][0]?.textContent).toMatch(/breaks.*asks.*not known.*passes/s);
  expect(d.querySelector("details")?.open).toBe(true);
  expect(d.querySelector("a")?.href).toBe("https://www.nyc.gov/x.pdf");
  expect(d.textContent).toContain("Multiple Dwelling Law");
  expect(d.querySelector("ul b")).toBeNull();
});

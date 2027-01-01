// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { StartFloor, StartOption, StartUnit } from "../api/entitlements";
import { HttpError } from "../api/httpCore";
import type { NycLot } from "../api/types";

vi.mock("./model3d", () => ({ mountModel: () => () => undefined }));
import { drawFloor, drawKey, drawLot, drawSite, liftWords, lyingDown, steelSlider, systemsKey } from "./draw";
import { mountStart } from "./start";

const ROOMS: Pick<StartUnit, "baths" | "rooms" | "partitions" | "fixtures"> = {
  baths: 1, rooms: [{ name: "Living and kitchen", rect: [-14, 1, -8, 10], area_m2: 54 }, { name: "Bedroom", rect: [-7.9, 1, -4, 10], area_m2: 35 }],
  partitions: [{ a: [-7.95, 1], b: [-7.95, 10], t: 0.1, core: false, doors: [{ at: [-7.95, 2], w: 0.86 }] }], fixtures: [{ name: "Tub", rect: [-6, 1, -4.5, 1.8] }],
};
const floor = (bedrooms: number): StartFloor => ({ units: [{ rect: [-14, 1, -4, 10], area_m2: 85, bedrooms, ...ROOMS }], corridor: [-14, -1, 14, 1],
  core: [-4, 1, 4, 10], lift: [-3, 1, -1, 3], stairs: [[1, 1, 4, 6]],
  walls: [{ a: [-14, 1], b: [-4, 1], t: 0.2, core: false, doors: [{ at: [-10, 1], w: 0.9 }] }] });
const option = (over: Partial<StartOption> = {}): StartOption => ({
  id: "idea", title: "Closest to your idea", units: 20, floors: 4, mix: { "2BR": 8, "1BR": 12 }, height_ft: 41, gross_sf: 22500,
  avg_unit_sf: 823, far_used: 2.25, notes: ["<img src=x>"], plate: [28, 20], floor_height_m: 3.1,
  layouts: [floor(2), floor(1)], layout_of: [0, 0, 0, 1],
  cost: 12_774_705, equity: 5e6, rent_year: 880_000, pencils: false, exit_cap: 0.05, yield_on_cost: 0.0404, irr: 0, equity_multiple: 1,
  rents: [{ kind: "1BR", units: 12, avg_sf: 700, rent_month: 3150, given: false }, { kind: "2BR", units: 8, avg_sf: 1000, rent_month: 5200, given: true }],
  request: { far: 2.25 }, walkup: false, ...over });
const brief = { units: 30, floors: null, avg_unit_m2: 85, heard: ["30 apartments"], not_drawn: ["parking"],
  ground_use: "", other_use: null };

const lot = (over: Partial<NycLot> = {}): NycLot => ({ bbl: "3018180001", address: "645 MADISON STREET", borough: "Brooklyn", zip: "11221",
  zoning: ["R6B"], overlays: [], special_districts: [], lot_area_sf: 2000, lot_front_ft: 40, lot_depth_ft: 100,
  far: { residential: 2, commercial: null, facility: 2 }, built_far: null, lat: null, lon: null,
  massing_inputs: { lot_width: 12.19, lot_depth: 30.48, lot_area: 185.8, far: 2, height_limit: 16.76, coverage_max: 0.8, rear_setback: 6.1 },
  notes: ["R6B allows 55 ft."], source: "NYC PLUTO", ...over });

function mount(over: Record<string, unknown> = {}) {
  const api = {
    startBrief: vi.fn().mockResolvedValue(brief), startOptions: vi.fn().mockResolvedValue({ options: [option(), option({ id: "most", units: 60 })], reason: null }),
    startPackage: vi.fn().mockResolvedValue(new Blob(["x"])), nycLot: vi.fn(), createProject: vi.fn().mockResolvedValue({ id: "p1" }),
    generateMassing: vi.fn().mockResolvedValue({}), deleteProject: vi.fn().mockResolvedValue({}),
    startOffer: vi.fn().mockResolvedValue({ priced: false, open: false, price_cents: null, currency: "usd", support: null, mail: false }),
    startCheckout: vi.fn().mockResolvedValue({ url: "https://checkout.stripe.com/c/pay/1" }), startOrder: vi.fn(), startOrderPackage: vi.fn(), startOrderMail: vi.fn(), ...over };
  const root = document.createElement("div"), go = vi.fn();
  document.body.replaceChildren(root);
  mountStart(root, api as never, go);
  const input = (n: string) => root.querySelector<HTMLInputElement>(`input[name=${n}]`)!;
  const type = (n: string, v: string) => { input(n).value = v; input(n).dispatchEvent(new Event("input")); };
  const press = (t: string) => [...root.querySelectorAll("button")].find((b) => b.textContent === t)!.click();
  const send = () => root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
  const fill = () => { type("width", "100"); type("depth", "100"); type("far", "3"); };
  return { root, api, go, input, type, press, send, fill };
}

describe("start page", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("asks for what is missing instead of sending a half-filled lot", async () => {
    const { root, api, send, input } = mount();
    send();
    await vi.waitFor(() => expect(root.textContent).toContain("Depth (ft): enter a number"));
    expect(api.startOptions).not.toHaveBeenCalled();
    expect(input("width").getAttribute("aria-invalid")).toBe("true");
  });

  it("carries a shop from the sentence into the planner request", async () => {
    // The sentence is read on the server and the options are asked for in a SECOND call: the use has to
    // travel between them. It did not, so the page said it had heard a shop and then planned without one.
    const { api, send, fill } = mount();
    api.startBrief.mockResolvedValue({ ...brief, ground_use: "cafe", heard: ["30 apartments", "a cafe at street level"] });
    fill(); send();
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalled());
    expect(api.startOptions.mock.lastCall![0]).toMatchObject({ ground_use: "cafe", rent_psf_year: 38 });
  });

  it("asks for no ground use when the sentence named none", async () => {
    const { api, send, fill } = mount();
    fill(); send();
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalled());
    expect(api.startOptions.mock.lastCall![0]).not.toHaveProperty("ground_use");
  });

  it("gives a shop at street level its own area and its own rent, beside the apartment rent", async () => {
    const { root, api, send, fill } = mount();
    api.startOptions.mockResolvedValue({ options: [option({
      ground_use: "retail", commercial_sf: 3278, commercial_rent_year: 124_549, ground_floor_height_m: 4.3,
    })], reason: null });
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    const said = root.textContent!;
    expect(said).toContain("Shop at street level");
    expect(said).toContain("3,278 sq ft, floor 14.1 ft high");
    expect(said).toContain("Rent a year from the shop");
    // the apartment rent keeps its own row and its own number: the shop is not folded into it
    expect(said).toContain("Rent a year from the apartments");
    expect(said).not.toContain("Rent a year from the shop$880,000");
    expect(said).toContain("building cost, rent, street-level rent and cap rate");
  });

  it("sends the street-level rent that was typed, and stops doubting it", async () => {
    const { root, api, send, fill, type } = mount();
    api.startBrief.mockResolvedValue({ ...brief, ground_use: "retail" });
    api.startOptions.mockResolvedValue({ options: [option({ ground_use: "retail", commercial_sf: 3278 })], reason: null });
    fill(); type("shop", "62.50"); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.startOptions.mock.lastCall![0]).toMatchObject({ rent_psf_year: 62.5 });
    expect(root.textContent).toContain("Not your numbers yet: land price, building cost, rent and cap rate.");
  });

  it("plans without a shop rent, and keeps the one that was sent when the box changes during the wait", async () => {
    const { root, api, send, fill, type } = mount();
    api.startBrief.mockResolvedValue({ ...brief, ground_use: "retail" });
    api.startOptions.mockResolvedValue({ options: [option({ ground_use: "retail", commercial_sf: 3278 })], reason: null });
    fill(); type("shop", ""); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.startOptions.mock.lastCall![0]).not.toHaveProperty("rent_psf_year");
    expect(root.textContent).toContain("street-level rent");
    send(); type("shop", "50");                       // typed too late: this run used the starting rate, and says so
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(root.textContent).toContain("You changed something"));
    expect(root.textContent).toContain("street-level rent");
    send(); type("shop", "");
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalledTimes(3));
    expect(api.startOptions.mock.lastCall![0]).toMatchObject({ rent_psf_year: 50 });
  });

  it("says nothing about a shop on a building that has none", async () => {
    const { root, fill, send } = mount();
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(root.textContent).not.toContain("at street level");
    expect(root.textContent).toContain("Rent a year from the apartments");
  });

  it("shows the options, what was missed, and which limits are still placeholders", async () => {
    const { root, api, send, fill, type } = mount();
    fill(); type("rear", "25"); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.startOptions.mock.lastCall![0]).toMatchObject({ far: 3, units: 30, exit_cap: 0.05, coverage_max: 0.6 });
    expect(api.startOptions.mock.lastCall![0].lot_width).toBeCloseTo(30.48);
    expect(api.startOptions.mock.lastCall![0]).not.toHaveProperty("height_limit");
    const said = root.textContent!;
    expect(said).toContain("You asked for parking. That isn't in these plans or costs.");
    expect(said).toContain("You asked for 30 apartments. The closest that fits these limits is 20.");
    expect(said).toContain("Not checked against zoning: height limit, lot coverage, front setback and side setbacks.");
    expect(said).toContain("worth less than it costs");
    expect(root.querySelector(".st-check img")).toBeNull();
  });

  it("sends the rents that were filled in, and stops doubting the rent once every size has one", async () => {
    const all = option({ id: "most", rents: [{ kind: "2BR", units: 20, avg_sf: 1000, rent_month: 5200, given: true }] });
    const { root, api, send, fill, type } = mount({ startOptions: vi.fn().mockResolvedValue({ options: [option(), all], reason: null }) });
    fill(); type("2BR", "$5,200"); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.startOptions.mock.lastCall![0].rent_by_beds).toEqual({ "2BR": 5200 });
    expect([...root.querySelectorAll(".st-rents tr")].map((r) => [...r.children].map((c) => c.textContent))).toEqual([
      ["Type", "Number", "Average size", "Rent a month, each"], ["One-bedroom", "12", "700 sq ft", "$3,150"], ["Two-bedroom", "8", "1,000 sq ft", "$5,200"]]);
    expect(root.textContent).toContain("Not your numbers yet: land price, building cost, rent and cap rate.");
    root.querySelectorAll<HTMLButtonElement>(".st-picks button")[1]!.click();
    expect(root.textContent).toContain("Not your numbers yet: land price, building cost and cap rate.");
  });

  it("packages the option on screen, not the edited form", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x"); URL.revokeObjectURL = vi.fn();
    const { root, api, send, fill, type, press } = mount();
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Download the package"));
    type("far", "9");
    expect(root.textContent).toContain("You changed something");
    press("Download the package");
    await vi.waitFor(() => expect(root.textContent).toContain("Downloaded:"));
    expect(api.startPackage.mock.lastCall![1]).toEqual({ far: 2.25 });
  });

  it("says so when something was edited while the buildings were being worked out", async () => {
    let answer!: (r: unknown) => void;
    const { root, api, send, fill, type } = mount({ startOptions: vi.fn().mockReturnValue(new Promise((r) => { answer = r; })) });
    fill(); type("2BR", "5200"); send();
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalled());
    type("2BR", "6000");
    answer({ options: [option({ rents: [{ kind: "2BR", units: 20, avg_sf: 1000, rent_month: 5200.5, given: true }] })], reason: null });
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(root.textContent).toContain("You changed something");
    expect(root.querySelector(".st-rents")!.textContent).toContain("$5,200.50");
  });

  it("asks about the form as it was when the button was pressed", async () => {
    let read!: (r: unknown) => void;
    const { root, api, send, fill, type } = mount({ startBrief: vi.fn().mockReturnValue(new Promise((r) => { read = r; })) });
    fill(); send();
    await vi.waitFor(() => expect(api.startBrief).toHaveBeenCalled());
    type("width", "");
    read(brief);
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.startOptions.mock.lastCall![0].lot_width).toBeCloseTo(30.48);
    expect(root.textContent).toContain("You changed something");
  });

  it("saves a project, and removes it again when the building can't be made", async () => {
    const ok = mount(); ok.fill(); ok.send();
    await vi.waitFor(() => expect(ok.root.textContent).toContain("Save as a project"));
    ok.press("Save as a project");
    await vi.waitFor(() => expect(ok.go).toHaveBeenCalledWith("./?project=p1"));
    const bad = mount({ generateMassing: vi.fn().mockRejectedValue(new Error("no")) }); bad.fill(); bad.send();
    await vi.waitFor(() => expect(bad.root.textContent).toContain("Save as a project"));
    bad.press("Save as a project");
    await vi.waitFor(() => expect(bad.api.deleteProject).toHaveBeenCalledWith("p1"));
    expect(bad.go).not.toHaveBeenCalled();
    const out = mount({ createProject: vi.fn().mockRejectedValue(new HttpError("x", 401)) }); out.fill(); out.send();
    await vi.waitFor(() => expect(out.root.textContent).toContain("Save as a project"));
    out.press("Save as a project");
    await vi.waitFor(() => expect(out.root.textContent).toContain("Sign in to Massing first"));
  });

  it("stops at an address it can't find, and says why nothing fits", async () => {
    const lost = mount({ nycLot: vi.fn().mockRejectedValue(new Error("the feed could not be reached")) });
    lost.fill(); lost.root.querySelector<HTMLInputElement>("input[placeholder^='645']")!.value = "1 Nowhere"; lost.send();
    await vi.waitFor(() => expect(lost.root.textContent).toContain("The lot isn't settled yet"));
    expect(lost.api.startOptions).not.toHaveBeenCalled();
    const none = mount({ startOptions: vi.fn().mockResolvedValue({ options: [], reason: "No apartment building fits." }) });
    none.fill(); none.send();
    await vi.waitFor(() => expect(none.root.textContent).toContain("No apartment building fits."));
  });

  it("fills the form from a city lot, screens it against the city's code, and stops calling those limits placeholders", async () => {
    const { root, api, input, press, send, type } = mount({ nycLot: vi.fn().mockResolvedValue({ lot: lot(), candidates: [] }) });
    const address = root.querySelector<HTMLInputElement>("input[placeholder^='645']")!;
    address.value = "645 Madison St, Brooklyn"; press("Find lot");
    await vi.waitFor(() => expect(input("width").value).toBe("40"));
    expect(["depth", "far", "height", "coverage", "rear"].map((k) => input(k).value)).toEqual(["100", "2", "55", "80", "20"]);
    send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    expect(api.nycLot).toHaveBeenCalledTimes(1);                      // found already, so not looked up again
    expect(api.startOptions.mock.lastCall![0]).toMatchObject({ lot_area: 185.8, jurisdiction: "nyc", coverage_max: 0.8 });
    expect(root.textContent).toContain("Not checked against zoning: front setback and side setbacks.");
    expect(root.textContent).toContain("R6B allows 55 ft.");
    type("width", "50"); send();                                       // the recorded area belongs to the recorded size
    await vi.waitFor(() => expect(api.startOptions).toHaveBeenCalledTimes(2));
    expect(api.startOptions.mock.lastCall![0]).not.toHaveProperty("lot_area");
  });

  it("says so when the lots offered are neighbours of the address, not matches for it", async () => {
    const { root, api, press } = mount({ nycLot: vi.fn().mockResolvedValue({ lot: null, candidates: [lot()], near: true }) });
    root.querySelector<HTMLInputElement>("input[placeholder^='645']")!.value = "643 Madison St"; press("Find lot");
    await vi.waitFor(() => expect(root.textContent).toContain("no lot under that exact address"));
    expect(root.querySelectorAll(".st-found button")).toHaveLength(1); expect(api.startOptions).not.toHaveBeenCalled();
  });

  it("never picks between lots, and clears the last lot's figures when a new one lacks them", async () => {
    const bare = lot({ address: "647 MADISON STREET", massing_inputs: { lot_width: 7.62, lot_depth: 30.48 }, notes: [] });
    const { root, api, input, press, send } = mount({ nycLot: vi.fn().mockResolvedValue({ lot: null, candidates: [lot(), bare] }) });
    root.querySelector<HTMLInputElement>("input[placeholder^='645']")!.value = "645 Madison St"; send();
    await vi.waitFor(() => expect(root.textContent).toContain("Which of these lots?"));
    expect(api.startOptions).not.toHaveBeenCalled(); expect(input("width").value).toBe("");
    press("645 MADISON STREET, Brooklyn 11221 (BBL 3018180001)");
    expect(input("far").value).toBe("2");
    root.querySelector<HTMLInputElement>("input[placeholder^='645']")!.value = "647 Madison St"; press("Find lot");
    await vi.waitFor(() => expect(root.querySelectorAll(".st-found button")).toHaveLength(2));
    press("647 MADISON STREET, Brooklyn 11221 (BBL 3018180001)");
    expect(["width", "far", "height", "coverage", "rear"].map((k) => input(k).value)).toEqual(["25", "", "", "60", "30"]);
    expect(root.textContent).toContain("missing some figures");
  });

  it("shows a plan for each different floor, named by the floors it covers", async () => {
    const { root, send, fill, press } = mount(); fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Yield on cost"));
    press("Floor plan");
    expect([...root.querySelectorAll("figcaption")].map((c) => c.textContent!.split(".")[0])).toEqual(["Floors 1 to 3", "Floor 4"]);
  });

  const SITE: NonNullable<StartOption["site"]> = { notes: ["Fence: about 300 ft"], needs: ["Sidewalk shed permit"], unknown: ["The street is assumed"],
    shapes: [{ kind: "road", label: "Roadway", rect: [-20, -24, 20, -14] }, { kind: "lot", label: "", rect: [-7, -10, 7, 20] },
      { kind: "fence", label: "", line: [-7, -10, 3, -10] }, { kind: "crane_reach", label: "", circle: [0, -16, 25] }] };

  it("shows how the building goes up, street at the bottom, with what to get and what is not known", async () => {
    const svg = drawSite(SITE.shapes)!;
    expect(["rect", "line", "circle"].map((t) => svg.querySelectorAll(t).length)).toEqual([2, 1, 1]);
    const [road, lotBox] = [...svg.querySelectorAll("rect")].map((r) => Number(r.getAttribute("y")));
    expect(road!).toBeGreaterThan(lotBox!);
    expect(drawSite([])).toBeNull();
    // on a narrow lot the two gates' names go one above the other
    const gates = (truck: number) => [...drawSite([...SITE.shapes, { kind: "door", line: [-2, -12, -0.8, -12], label: "Worker gate" },
      { kind: "gate", line: [truck, -12, truck + 4, -12], label: "Truck gate" }])!.querySelectorAll("text")].slice(-2).map((t) => t.getAttribute("y"));
    expect(new Set(gates(0)).size).toBe(2);
    expect(new Set(gates(20)).size).toBe(1);
    const { root, send, fill, press } = mount({ startOptions: vi.fn().mockResolvedValue({ options: [option({ site: SITE }), option()], reason: null }) });
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Sidewalk shed permit"));
    expect(root.querySelector("details")!.textContent).toContain("The street is assumed");
    press("Building it");
    expect(root.querySelector(".st-draw svg")!.getAttribute("aria-label")).toContain("Site plan");
  });

  it("shows what reaches the building from the street, each line named with its size", async () => {
    const services: NonNullable<StartOption["services"]> = { notes: ["Water: about 47 gallons a minute"], needs: ["DOT street opening permit"], unknown: ["Where the mains are"],
      key: [["water", "Water, 2 in."], ["siamese", "Hose connection"], ["tank", "Stormwater tank"]],
      shapes: [...SITE.shapes.slice(0, 2), { kind: "water", label: "", line: [0, -19, 0, 1] }, { kind: "siamese", label: "", circle: [1, 0, 0.45] }] };
    expect([...drawKey(services.shapes, services.key).children].map((r) => r.textContent)).toEqual(["Water, 2 in.", "Hose connection"]);      // nothing drawn, nothing named
    const { root, send, fill, press } = mount({ startOptions: vi.fn().mockResolvedValue({ options: [option({ services })], reason: null }) });
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("DOT street opening permit"));
    press("Fire and utilities");
    expect(root.querySelector(".st-draw svg")!.getAttribute("aria-label")).toContain("Water, 2 in.");
    expect(root.querySelector(".st-key")!.textContent).toContain("Hose connection");
    press("Building it");
    expect(root.querySelector(".st-key")).toBeNull();
  });

  it("names the pipes and ducts inside, and lets each be hidden", async () => {
    const systems: NonNullable<StartOption["systems"]> = { key: [["drain", "Drains", "#4f5d2f"], ["cold", "Cold water", "#1769aa"]], notes: ["Drains: 4 stacks"],
      unknown: ["Fittings are not drawn"], groups: [{ floors: [0, 1], runs: [[0, 0, 0, 0, 0, 0, 3, 0, 0.1]], gear: [] }] };
    const show = vi.fn(), key = systemsKey(systems.key, show), [, cold] = [...key.querySelectorAll("button")];
    expect(key.textContent).toBe("DrainsCold water");
    cold!.click(); expect(cold!.getAttribute("aria-pressed")).toBe("false"); cold!.click();
    expect(show.mock.calls).toEqual([[1, false], [1, true]]);
    const { root, send, fill, press } = mount({ startOptions: vi.fn().mockResolvedValue({ options: [option({ systems }), option()], reason: null }) });
    fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("Drains: 4 stacks"));
    expect([...root.querySelectorAll("details")].find((d) => d.textContent!.includes("4 stacks"))!.querySelectorAll("h3")).toHaveLength(2);      // no permits of its own
    press("Pipes and ducts");
    [...root.querySelectorAll<HTMLButtonElement>(".st-picks button")][1]!.click();
    expect(root.querySelector(".st-draw")!.textContent).toContain("no pipes and ducts");
  });

  it("takes a steel frame from the sentence, until somebody picks one on the form", async () => {
    const said = vi.fn().mockResolvedValue({ ...brief, steel: true }), { root, api, send, fill } = mount({ startBrief: said });
    const [concrete, steel] = [...root.querySelectorAll<HTMLInputElement>("input[name=frame]")] as [HTMLInputElement, HTMLInputElement];
    const asked = async (n: number) => { send(); await vi.waitFor(() => { expect(api.startOptions).toHaveBeenCalledTimes(n); expect(root.querySelector<HTMLButtonElement>(".st-go")!.disabled).toBe(false); });
      return vi.mocked(api.startOptions).mock.lastCall![0].steel; };
    fill(); expect(await asked(1)).toBe(true);
    expect(steel.checked).toBe(true); expect(root.textContent).toContain("30 apartments and a steel frame");
    said.mockResolvedValue(brief); expect(await asked(2)).toBeUndefined(); expect(concrete.checked).toBe(true);
    said.mockResolvedValue({ ...brief, steel: true }); concrete.click();      // already chosen, so no "change"
    expect(await asked(3)).toBeUndefined(); expect(root.textContent).not.toContain("and a steel frame");
  });

  it("puts the steel up one lift at a time, and only offers it for a steel building", async () => {
    const steel: NonNullable<StartOption["steel"]> = { days: 4, notes: ["The frame: 80 tons"], needs: ["Two bolts wrench-tight"], unknown: ["Fireproofing"], marks: ["C1, W10x49", "G1, W16x31"],
      lifts: [[0, 0, 0, 0, 0, 0, 7, 0.25, 0.25, 550, 26, 1], [1, 0, 0, 3, 6, 0, 3, 0.4, 0.14, 280, 24, 3]],
      steps: [{ from: 0, to: 1, zone: 1, what: "floor 2", crane: [0, -18] }, { from: 1, to: 2, zone: 2, what: "the roof", crane: [5, -18] }] };
    expect(liftWords(steel, 0)).toContain("No steel is up yet");
    expect(liftWords(steel, 2)).toBe("Day 3, zone 2, the roof. Lift 2 of 2: girder G1, W16x31, 620 lb, 79 ft from the crane.");
    const show = vi.fn(), { node, stop } = steelSlider(steel, show), bar = node.querySelector("input")!, play = node.querySelector("button")!;
    expect(show).toHaveBeenLastCalledWith(2);
    bar.value = "1"; bar.dispatchEvent(new Event("input")); expect(show).toHaveBeenLastCalledWith(1);
    vi.useFakeTimers(); play.click(); expect(play.textContent).toBe("Pause"); vi.advanceTimersByTime(250);
    expect(show).toHaveBeenLastCalledWith(2); expect(play.textContent).toBe("Play"); stop(); vi.useRealTimers();
    const { root, api, send, fill } = mount({ startOptions: vi.fn().mockResolvedValue({ options: [option({ steel }), option()], reason: null }) });
    root.querySelectorAll<HTMLInputElement>("input[name=frame]")[1]!.click(); fill(); send();
    await vi.waitFor(() => expect(root.textContent).toContain("The frame: 80 tons"));
    expect(vi.mocked(api.startOptions).mock.calls[0]![0].steel).toBe(true);
    const tab = root.querySelector<HTMLButtonElement>("[data-view=steel]")!; expect(tab.hidden).toBe(false); tab.click();
    [...root.querySelectorAll<HTMLButtonElement>(".st-picks button")][1]!.click();
    expect(tab.hidden).toBe(true); expect(root.querySelector("[data-view=model]")!.getAttribute("aria-pressed")).toBe("true");
  });

  it("draws the lot and the floor from the numbers", () => {
    // where the apartment's own label lands when no rooms are laid out, so only its outline can place it
    const nameAt = (o: Parameters<typeof option>[0]) => {
      const plain = o!.layouts!.map((f) => ({ ...f, units: f.units.map((u) => ({ ...u, rooms: [], partitions: [], fixtures: [] })) }));
      const name = [...drawFloor(option({ ...o, layouts: plain }))!.querySelectorAll("text")].find((t) => t.textContent === "Not laid out")!;
      return Number(name.getAttribute("x"));
    };
    const lot = drawLot({ width: 100, depth: 80, front: 5, rear: 30, side: 0 }, [15.24, 9.144]);
    expect([...lot.querySelectorAll("rect")].map((r) => Math.round(Number(r.getAttribute("height"))))).toEqual([80, 45, 30]);
    expect(drawFloor(option())!.textContent).toContain("2 bedroom");
    expect(drawFloor(option(), option().layouts[1])!.textContent).toContain("1 bedroom");
    expect(drawFloor(option())!.textContent).toContain("Bed");
    const bare = { ...floor(0), units: [{ ...floor(0).units[0]!, rooms: [], partitions: [], fixtures: [] }] };
    expect(drawFloor(option({ layouts: [bare] }))!.textContent).toContain("Not laid out");
    expect(drawFloor(option({ layouts: [] }))).toBeNull();
    // a street level with a cafe has rooms with names and no apartments
    const street = drawFloor(option({ layouts: [{ ...bare, units: [], rooms: [
      { name: "Cafe", rect: [-9, -9, 14, 0], area_m2: 200 }, { name: "Residential lobby", rect: [-14, -9, -9, 0], area_m2: 20 }], storefront: [[-9, -8.9], [14, -8.9]] }] }))!;
    expect([...street.querySelectorAll("text")].map((t) => t.textContent)).toEqual(["Cafe", "2,153 sq ft", "Lobby"]);
    expect(street.getAttribute("aria-label")).toContain("cafe, residential lobby");
    expect(street.outerHTML).not.toMatch(/Infinity|NaN/);
    // a walk-up: no elevator cross, a way in at the ground floor, and a label clear of the stair
    const flat = floor(2), tall = { walkup: true, layouts: [{ ...flat, lift: null, stairs: [[-14, 1, -11, 5]], entry: [-14, -9, -12, 1],
      units: [{ ...flat.units[0]!, poly: [[-4, 1], [-4, 10], [-14, 10], [-14, 5], [-11, 5], [-11, 1]] as [number, number][] }] }] }, svg = drawFloor(option(tall as never))!;
    expect(svg.getAttribute("aria-label")).toContain("one stair and no elevator");
    expect(svg.querySelectorAll("rect")).toHaveLength(6);      // the tub is the sixth
    expect(nameAt(tall as never)).toBeGreaterThan(-11);
    // a compact building: one stair or two, its services room and columns, and a label inside the apartment's real outline
    const mid = { ...flat, lift: [-1, -3, 1, -1], stairs: [[-3, 2, 3, 3], [-3, 3.2, 3, 4.2]], entry: null, service: [-14, -9, -10, -3],
      columns: [[0, 8.6]] as [number, number][], walls: [],
      units: [{ rect: [-14, 1, 0, 9], poly: [[-3, 1], [-3, 5], [0, 5], [0, 9], [-14, 9], [-14, 1]] as [number, number][], area_m2: 90, bedrooms: 1, ...ROOMS }] };
    const two = drawFloor(option({ compact: true, layouts: [mid] }))!;
    expect(two.getAttribute("aria-label")).toContain("an elevator and two stairs");
    expect(drawFloor(option({ compact: true, layouts: [{ ...mid, stairs: [mid.stairs[0]!] }] }))!.getAttribute("aria-label")).toContain("an elevator and one stair");
    expect(two.querySelectorAll("rect")).toHaveLength(9);
    expect(nameAt({ compact: true, layouts: [mid] } as never)).toBeLessThan(-3);
    // a deep plan lies down with the street at the left, and an empty room is labelled in its middle
    const deep = option({ plate: [8, 20], layouts: [{ ...flat, walls: [], units: [{ rect: [-4, -10, 4, 0], area_m2: 80, bedrooms: 1, ...ROOMS, rooms: [], partitions: [], fixtures: [] }] }] });
    expect([lyingDown(deep), lyingDown(option())]).toEqual([true, false]);
    const label = drawFloor(deep)!.querySelector("text")!;
    expect([label.getAttribute("x"), label.getAttribute("y")].map(Number)).toEqual([-5, 0]);
  });
});

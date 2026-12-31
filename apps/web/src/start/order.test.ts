// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { StartOffer, StartOption } from "../api/entitlements";

vi.mock("./model3d", () => ({ mountModel: () => () => undefined }));
import { mountOrder, orderKey } from "./order";
import { mountStart } from "./start";

const KEY = `${"a".repeat(32)}.${"b".repeat(64)}`;
const OPEN: StartOffer = { priced: true, open: true, price_cents: 19900, currency: "usd", support: "help@example.com", mail: true };
const back = (api: Record<string, unknown>, hash = `#order=${KEY}`, offer: StartOffer | null = OPEN) => {
  const box = document.createElement("div"); document.body.replaceChildren(box);
  mountOrder(box, api as never, Promise.resolve(offer), hash, () => Promise.resolve());
  return { box, button: (t: string) => [...box.querySelectorAll("button")].find((b) => b.textContent === t)! };
};
const until = (f: () => void) => vi.waitFor(f);

describe("coming back from the payment page", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("waits for the server to say it is paid, whatever the browser came back with", async () => {
    const startOrder = vi.fn().mockResolvedValueOnce({ name: "Elm St", status: "pending", support: null }).mockResolvedValue({ name: "Elm St", status: "paid", support: null });
    const startOrderPackage = vi.fn().mockResolvedValue(new Blob(["x"]));
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => undefined }));
    const { box, button } = back({ startOrder, startOrderPackage });
    expect(button("Download the full package").hidden).toBe(true);
    await until(() => expect(button("Download the full package").hidden).toBe(false));
    expect(box.textContent).toContain("Paid: Elm St");
    expect(startOrder).toHaveBeenCalledTimes(2);
    button("Download the full package").click();
    await until(() => expect(box.textContent).toContain("Downloaded."));
    expect(startOrderPackage).toHaveBeenCalledWith(KEY);
  });

  it("stops asking, and never offers the download, when the payment does not arrive or was given back", async () => {
    for (const [status, words] of [["pending", "isn't confirmed yet"], ["refunded", "was refunded"], ["disputed", "on hold"]] as const) {
      const startOrder = vi.fn().mockResolvedValue({ name: "Elm St", status, support: "help@example.com" });
      const { box, button } = back({ startOrder });
      await until(() => expect(box.textContent).toContain(words));
      expect(box.textContent).toContain("help@example.com");
      expect(button("Download the full package").hidden).toBe(true);
      expect(startOrder.mock.calls.length).toBeLessThanOrEqual(20);
    }
  });

  it("asks nothing about a link that is cut short", async () => {
    const startOrder = vi.fn();
    const { box } = back({ startOrder }, `#order=${KEY.slice(0, 60)}`);
    await until(() => expect(box.textContent).toContain("not complete"));
    expect(startOrder).not.toHaveBeenCalled();
    expect(orderKey("#order=../../etc")).toBeNull();
  });

  it("mails a lost link only where mail works", async () => {
    expect(back({}, "", { ...OPEN, mail: false }).box.childElementCount).toBe(0);
    const startOrderMail = vi.fn().mockResolvedValue({ ok: true });
    const { box } = back({ startOrderMail }, "");
    await until(() => expect(box.querySelector("form")).toBeTruthy());
    box.querySelector("input")!.value = "a@b.co";
    box.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await until(() => expect(box.textContent).toContain("If that address bought a package"));
    expect(startOrderMail).toHaveBeenCalledWith("a@b.co");
  });
});

describe("buying from the start page", () => {
  const option = { id: "idea", title: "Closest", units: 2, floors: 1, mix: {}, height_ft: 10, gross_sf: 1000, avg_unit_sf: 500, far_used: 1, notes: [], plate: [10, 10], floor_height_m: 3,
    layouts: [{ units: [], corridor: [0, 0, 0, 0], core: [0, 0, 0, 0], lift: null, stairs: [], walls: [] }], layout_of: [0], cost: 1, equity: 1, rent_year: 1, pencils: true, exit_cap: 0.05,
    yield_on_cost: 0.06, irr: 0.1, equity_multiple: 1, rents: [], request: { far: 1 }, walkup: false } as unknown as StartOption;
  const show = async (offer: StartOffer, over: Record<string, unknown> = {}) => {
    const root = document.createElement("div"), go = vi.fn(); document.body.replaceChildren(root);
    const api = { startOffer: vi.fn().mockResolvedValue(offer), startBrief: vi.fn().mockResolvedValue({ units: null, floors: null, avg_unit_m2: null, heard: [], not_drawn: [], other_use: null }),
      startOptions: vi.fn().mockResolvedValue({ options: [option], reason: null }), startCheckout: vi.fn().mockResolvedValue({ url: "https://checkout.stripe.com/c/1" }), ...over };
    mountStart(root, api as never, go);
    for (const [k, v] of [["width", "50"], ["depth", "100"], ["far", "2"]] as const) root.querySelector<HTMLInputElement>(`input[name=${k}]`)!.value = v;
    root.querySelector<HTMLFormElement>("form.st-form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    const button = (t: string) => [...root.querySelectorAll("button")].find((b) => b.textContent === t);
    await until(() => expect(button("Download the free study") ?? button("Download the package")).toBeTruthy());
    return { root, api, go, button };
  };

  it("sells the option on screen and goes to the payment page", async () => {
    const { api, go, button, root } = await show(OPEN);
    expect(button("Save as a project")).toBeUndefined();
    expect(root.textContent).toContain("not a permit set. An architect");
    button("Buy the full package for $199")!.click();
    await until(() => expect(go).toHaveBeenCalledWith("https://checkout.stripe.com/c/1"));
    expect(api.startCheckout).toHaveBeenCalledWith("First study", { far: 1 });
  });

  it("shows the price to the cent, because that is what gets charged", async () => {
    const { button } = await show({ ...OPEN, price_cents: 4950 });
    expect(button("Buy the full package for $49.50")).toBeTruthy();
  });

  it("goes nowhere when the address is not a secure one", async () => {
    const { go, button, root } = await show(OPEN, { startCheckout: vi.fn().mockResolvedValue({ url: "javascript:alert(1)" }) });
    button("Buy the full package for $199")!.click();
    await until(() => expect(root.textContent).toContain("could not be opened"));
    expect(go).not.toHaveBeenCalled();
  });

  it("offers nothing to buy where the price is set and the rest is not, or where it is free", async () => {
    const held = await show({ ...OPEN, open: false, price_cents: null });
    expect(held.root.textContent).toContain("Buying it isn't open yet.");
    const free = await show({ ...OPEN, priced: false, open: false, price_cents: null });
    expect(free.button("Save as a project")).toBeTruthy();
    expect(free.root.textContent).not.toContain("Buy");
  });
});

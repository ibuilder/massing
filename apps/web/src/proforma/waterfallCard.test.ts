/**
 * WF-SPLIT — the split-basis selector on the distribution waterfall card, driven through the
 * render seam with a mocked ApiClient.
 *
 * This exists because the rest of the item is gated at the two places a rule can be wrong (the
 * engine, in `services/api/test_distwaterfall.py`, and the reading of its response, in
 * `waterfallRead.test.ts`) and NEITHER of them can see whether the control that sets the term is
 * wired. A term only the engine can read is a term nobody can set — the dark-capability shape this
 * repository keeps closing — and "it typechecks and the bundle builds" is not an answer to it.
 * *A control is wired when something has clicked it, not when it compiles.*
 *
 * The load-bearing assertion is the FIRST option: it must send no `split_basis` at all, so the
 * default path is byte-identical to what shipped and the project's own stored term still governs.
 * A selector whose neutral choice quietly posts "commitment" is a change of default wearing a
 * dropdown, and it would be invisible to every other test here.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../api/client";
import { ProformaUI } from "./proforma";

const SCENARIO = {
  total_distributable: 2_000_000, lp_distributions: 1_800_000, gp_distributions: 200_000,
  lp_irr: 0.18, gp_irr: null, lp_equity_multiple: 2.2, gp_equity_multiple: 0.9,
  lp_unreturned: 0, pref_rate: 0.08, style: "american", periods: [],
  per_investor: [
    { id: "a", investor: "LP Big", investor_class: "LP", commitment: 8_000_000,
      contributed: 1_000_000, distribution: 1_349_062,
      commitment_share: 0.8, contributed_share: 0.333333, split_basis: "commitment" },
  ],
  lp_basis: "contributed", gp_basis: "committed",
  lp_contrib: 3_000_000, gp_contrib: 0, lp_commitment: 10_000_000, gp_commitment: 1_000_000,
  split_basis: "commitment", lp_split_basis: "commitment", gp_split_basis: "commitment",
  split_basis_notes: [], split_mismatch: [],
  basis_split: [{ side: "LP", split_basis: "commitment", waterfall_basis: "contributed" }],
};

function mount() {
  const root = document.createElement("div");
  document.body.replaceChildren(root);
  const waterfallScenario = vi.fn().mockResolvedValue(SCENARIO);
  const api = { waterfallScenario } as unknown as ApiClient;
  const ui = new ProformaUI(root, api, vi.fn(), () => "p1");
  // `renderWaterfall` is private and takes its own host — the same deliberate reach into the
  // render seam that `proforma.render.test.ts` documents and uses.
  const host = document.createElement("div");
  (ui as unknown as { renderWaterfall(h: HTMLElement, pid: string): void })
    .renderWaterfall(host, "p1");
  return { host, waterfallScenario };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

async function run(host: HTMLElement, basis: string) {
  const amt = host.querySelector<HTMLInputElement>('input[aria-label="Exit or distribution amount"]')!;
  const sel = host.querySelector<HTMLSelectElement>('select[aria-label="Distribution split basis"]')!;
  amt.value = "2000000";
  sel.value = basis;
  [...host.querySelectorAll("button")].find((b) => b.textContent === "Run waterfall")!.click();
  await flush();
}

describe("WF-SPLIT — the split-basis selector is wired, not merely compiled", () => {
  beforeEach(() => localStorage.clear());

  it("offers the three choices, neutral first", () => {
    const { host } = mount();
    const sel = host.querySelector<HTMLSelectElement>('select[aria-label="Distribution split basis"]');
    expect(sel).not.toBeNull();
    expect([...sel!.options].map((o) => o.value)).toEqual(["", "commitment", "contributed"]);
    // The neutral choice is the one the control starts on, so leaving it alone is the default.
    expect(sel!.value).toBe("");
  });

  it("sends NO split_basis on the neutral choice, so the stored term still governs", async () => {
    const { host, waterfallScenario } = mount();
    await run(host, "");
    expect(waterfallScenario).toHaveBeenCalledTimes(1);
    const body = waterfallScenario.mock.calls[0]![1] as Record<string, unknown>;
    expect("split_basis" in body).toBe(false);
    expect(body.exit_amount).toBe(2_000_000);
  });

  it("sends the chosen basis when one is chosen", async () => {
    const { host, waterfallScenario } = mount();
    await run(host, "contributed");
    expect((waterfallScenario.mock.calls[0]![1] as Record<string, unknown>).split_basis)
      .toBe("contributed");
  });

  it("renders the disagreement the response reports, on the one screen where it costs money",
    async () => {
      const { host } = mount();
      await run(host, "");
      const text = host.textContent ?? "";
      expect(text).toContain("split pro-rata to commitment");
      expect(text).toContain("Confirm the basis against the operating agreement");
      // ...and the row says which share its own dollars followed.
      expect(text).toContain("split by commitments");
    });
});

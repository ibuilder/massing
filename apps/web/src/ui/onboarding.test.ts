import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";

/** START-LINK — `/start.html` shipped with nothing in the app leading to it.
 *
 *  The page is the one entry point that needs neither a project nor an account: describe a
 *  building, or give a lot size or a New York address, and get up to three buildings and a package.
 *  It was named in `README.md`, `docs/user-guide/authoring.md` and the CHANGELOG — and nowhere in
 *  `apps/web/src`, so the only way in was to type the URL.
 *
 *  Two things are asserted, and the second is the one that would have shipped broken:
 *
 *  **1.** The welcome dialog offers it, as a real `<a href>` resolved against `BASE_URL` rather than
 *  a hardcoded `/`, so a subpath deploy still lands on the page.
 *
 *  **2.** It is HIDDEN in the GitHub Pages build. `vite.config.ts` omits the `start` rollup input
 *  when `VITE_PAGES` is set, so the page is not built there at all — a link would be a 404 offered
 *  to every first-run visitor of the public demo, which is the most-seen build there is. *The
 *  absence is a property of the BUILD, not of the UI*, which is why this asserts the flag rather
 *  than trusting the comment beside it.
 */
const ctx = () => ({
  openSample: () => {}, generate: () => {}, newProject: () => {},
  connected: true, signedIn: true,
});

async function render(demo: boolean) {
  document.body.innerHTML = "";
  localStorage.clear();
  vi.resetModules();
  if (demo) vi.stubEnv("VITE_PAGES", "1");
  else vi.stubEnv("VITE_PAGES", "");
  const mod = await import("./onboarding");
  mod.showWelcome(ctx());
  return document.querySelector(".ob-welcome") as HTMLElement;
}

describe("the welcome dialog leads to the start page", () => {
  beforeEach(() => vi.unstubAllEnvs());

  it("offers it in the ordinary build, as a link resolved against BASE_URL", async () => {
    const ov = await render(false);
    expect(ov, "the welcome dialog did not render").toBeTruthy();
    const links = [...ov.querySelectorAll("a")] as HTMLAnchorElement[];
    const start = links.find((a) => a.getAttribute("href")?.includes("start.html"));
    expect(start, `no start.html link among ${links.map((a) => a.getAttribute("href"))}`).toBeTruthy();
    // getAttribute, not .href: jsdom resolves .href to an absolute URL and would hide a bare "/"
    expect(start!.getAttribute("href")).toBe(`${import.meta.env.BASE_URL}start.html`);
    // ...and that assertion ALONE is vacuous for the thing it claims. Under vitest `BASE_URL` is
    // "/", so `${BASE_URL}start.html` and a hardcoded "/start.html" are the same string: a mutation
    // replacing one with the other passed. *Comparing a value against the expression that produced
    // it cannot fail.* BASE_URL is fixed at build time and cannot be restated here, so the subpath
    // claim is checked at source level — the same bargain the URL-literal audits make.
    const src = readFileSync(resolve(__dirname, "onboarding.ts"), "utf8");
    expect(src, "the href no longer resolves against BASE_URL, so a subpath deploy 404s")
      .toContain("${import.meta.env.BASE_URL}start.html");
    expect(start!.textContent).toMatch(/start/i);
    expect(start!.title).toMatch(/no project or account/i);
  });

  it("hides it in the Pages build, where the page is not built at all", async () => {
    const ov = await render(true);
    expect(ov, "the welcome dialog did not render in the demo build").toBeTruthy();
    const hrefs = [...ov.querySelectorAll("a")].map((a) => a.getAttribute("href") || "");
    expect(hrefs.some((h) => h.includes("start.html")),
      `the Pages build offered a link to a page it does not build: ${hrefs}`).toBe(false);
    // ...and the dialog is otherwise intact, so this is not passing because nothing rendered
    expect(hrefs.some((h) => h.includes("massing.build")), "the guides link went too").toBe(true);
  });

  it("keeps the three quick-start tiles as in-app actions, not navigations", async () => {
    // The start link sits beside Guides rather than in the grid because the tiles run a callback
    // and stay in the app. If a tile ever becomes an <a>, that distinction has been lost.
    const ov = await render(false);
    const tiles = [...ov.querySelectorAll("button")].filter((b) => b.style.minHeight === "128px");
    expect(tiles.length, "expected the three quick-start tiles").toBe(3);
    expect(tiles.every((t) => t.tagName === "BUTTON")).toBe(true);
  });
});

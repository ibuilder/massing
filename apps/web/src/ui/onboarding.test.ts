import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { showWelcome } from "./onboarding";

const open = (connected: boolean) => {
  showWelcome({ connected, newProject: vi.fn(), generate: vi.fn(), openSample: vi.fn() });
  return document.querySelector<HTMLAnchorElement>(".ob-welcome a[href='/start.html']");
};
afterEach(() => document.body.replaceChildren());

describe("START-LINK: the welcome dialog leads to the start page", () => {
  it("links to it when there is a server to answer", () => {
    expect(open(true)?.textContent).toContain("New York address");
  });
  it("leaves it out without a server, as in the public demo, which does not ship the page", () => {
    expect(open(false)).toBeNull();
  });

  it("reads the BUILD flag too, not just the server, because the page may not exist", () => {
    // `connected` is a proxy: the public demo happens to have no API, but the reason the link must
    // not appear there is that `vite.config.ts` never builds `start.html` under VITE_PAGES. Keying on
    // the server alone also hides a page that exists and works whenever the API is merely down, and
    // would offer a 404 the day the demo gained a backend. Source-level, because `import.meta.env`
    // is frozen per build: the gate is that the flag is consulted at all.
    const src = readFileSync(resolve(__dirname, "onboarding.ts"), "utf8");
    // The READ, not the word: matching /VITE_PAGES/ alone passes on the prose above this gate, so
    // stubbing `IS_DEMO = false` left it green. A pattern that a comment can satisfy is not an
    // assertion about code.
    expect(src, "onboarding.ts no longer reads VITE_PAGES, so the start link is gated on a proxy for "
      + "the public demo rather than on whether the page was built")
      .toMatch(/IS_DEMO = !!import\.meta\.env\.VITE_PAGES/);
    expect(src, "the start link is no longer gated on the build flag").toMatch(/ctx\.connected && !IS_DEMO/);
  });
});

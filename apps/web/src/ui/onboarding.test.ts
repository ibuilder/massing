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
});

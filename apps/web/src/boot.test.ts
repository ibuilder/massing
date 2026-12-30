import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, expect, it, vi } from "vitest";

/**
 * The entry module evaluates to the end.
 *
 * `main.ts` paints the room strip partway down its own top level. On 2026-12-29 that paint read a `let`
 * declared a thousand lines further on, so every page load threw a ReferenceError and the viewer never
 * mounted, while typecheck, lint, the build and 5,013 tests passed. TypeScript does not report a
 * use-before-declaration that goes through a function call, and nothing imported this file.
 * So this imports it, against the real `index.html`, with a server that never answers.
 */
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; });

it("main.ts boots against index.html without throwing", async () => {
  const html = readFileSync(resolve(process.cwd(), "index.html"), "utf8");
  const page = new DOMParser().parseFromString(html, "text/html");
  page.querySelectorAll("script").forEach((s) => s.remove());
  document.body.replaceChildren(...page.body.childNodes);
  expect(document.querySelector("#container"), "index.html did not load; the import below would prove nothing").toBeTruthy();
  vi.stubGlobal("fetch", () => new Promise<Response>(() => undefined));
  await import("./main");
  expect(document.querySelectorAll('[role="tab"]').length, "the room strip was never painted").toBeGreaterThan(0);
}, 60_000);

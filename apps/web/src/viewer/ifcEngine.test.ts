import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { useSingleThreadedIfcEngine } from "./ifcEngine";

describe("the browser IFC engine", () => {
  it("never starts web-ifc's threaded build, and patches only once", async () => {
    const init = vi.fn(async (..._args: unknown[]) => {});
    const api = { prototype: { Init: init } };
    useSingleThreadedIfcEngine(api as never);
    const once = api.prototype.Init;
    useSingleThreadedIfcEngine(api as never);
    expect(api.prototype.Init).toBe(once);
    const locate = (p: string) => p;
    await (api.prototype.Init as unknown as (l: unknown) => Promise<void>).call({}, locate);
    expect(init).toHaveBeenCalledWith(locate, true);
  });

  it("is applied before the loader can parse anything", () => {
    const src = readFileSync("src/viewer/loader.ts", "utf8");
    const ctor = src.slice(src.indexOf("constructor(viewer"));
    expect(ctor.indexOf("useSingleThreadedIfcEngine()")).toBeGreaterThan(0);
    expect(ctor.indexOf("useSingleThreadedIfcEngine()")).toBeLessThan(ctor.indexOf("this.importer.wasm"));
  });
});

describe("the model workspace grid", () => {
  it("pins the viewport's column so a hidden side panel cannot blank it", () => {
    const css = readFileSync("src/style.css", "utf8");
    expect(css).toMatch(/#ws-model > #container \{ grid-column: 3; \}/);
    const narrow = css.slice(css.indexOf("/* tablet/mobile: rail panel + props become overlays */"));
    expect(narrow.slice(0, 900)).toMatch(/#ws-model > #container \{ grid-column: 2; \}/);
    expect(css).toMatch(/body\.embed #ws-model > #container \{ grid-column: 1; \}/);
  });
});

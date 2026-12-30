import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: string[] = [];
let failNext = false;
vi.mock("web-ifc", () => ({
  IfcAPI: class {
    SetWasmPath(path: string, absolute: boolean) { calls.push(`path ${path} ${absolute}`); }
    async Init(_locate: unknown, forceSingleThread: boolean) {
      calls.push(`init single=${forceSingleThread}`);
      if (failNext) { failNext = false; throw new Error("offline"); }
    }
  },
}));

const { singleThreadIfc } = await import("./singleThreadIfc");
const read = (rel: string) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");

beforeEach(() => { calls.length = 0; });

describe("opening an IFC on a cross-origin-isolated page", () => {
  it("initialises web-ifc single-threaded, from the local wasm folder, only once", async () => {
    const prime = singleThreadIfc("/app/wasm/");
    await Promise.all([prime(), prime()]);
    expect(calls).toEqual(["path /app/wasm/ true", "init single=true"]);
  });

  it("tries again after a failed load", async () => {
    const prime = singleThreadIfc("/wasm/");
    failNext = true;
    await expect(prime()).rejects.toThrow("offline");
    await expect(prime()).resolves.toBeUndefined();
  });

  it("runs before the importer, which would otherwise pick the threaded build", () => {
    const body = read("./loader.ts").split("async loadIfc(")[1]!;
    const prime = body.indexOf("await this.primeIfc()");
    expect(prime).toBeGreaterThan(-1);
    expect(prime).toBeLessThan(body.indexOf("this.importer.process("));
  });
});

describe("collapsing the side panel", () => {
  it("keeps the viewport in its own grid column, and only where that column exists", () => {
    // #rail-panel is display:none when collapsed, so without this the viewport auto-places into the
    // panel's zero-width column and the 3D view disappears. The narrow layout has two columns.
    const css = read("../style.css");
    const [wide, narrow] = css.split("/* tablet/mobile: rail panel + props become overlays */");
    expect(wide).toContain("#app.rail-collapsed #container { grid-column: 3; }");
    expect(narrow).toContain("#app.rail-collapsed #container { grid-column: auto; }");
  });
});

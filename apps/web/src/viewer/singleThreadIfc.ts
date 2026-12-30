import { IfcAPI } from "web-ifc";

/**
 * Make web-ifc choose its single-threaded WASM build, once, before anything else initialises it.
 *
 * On a cross-origin-isolated page (the GitHub Pages demo, via coi-serviceworker) web-ifc picks the
 * multi-threaded build. Once bundled, that build cannot work out its own script URL, starts its
 * pthread workers from the URL "undefined", and waits for them forever: "Open IFC…" never finishes.
 *
 * web-ifc makes the choice once per page and keeps it at module level, and `IfcImporter` gives no way
 * to pass `forceSingleThread` through. So the first `Init` on the page has to be this one.
 */
export function singleThreadIfc(wasmPath: string): () => Promise<void> {
  let ready: Promise<void> | undefined;
  return () => (ready ??= (async () => {
    const api = new IfcAPI();
    api.SetWasmPath(wasmPath, true);
    await api.Init(undefined, true);
  })().catch((err) => { ready = undefined; throw err; }));
}

import { IfcAPI } from "web-ifc";

/**
 * Keep web-ifc on its single-threaded build.
 *
 * On a cross-origin-isolated page (nginx sends COOP/COEP; the Pages build injects the
 * coi-serviceworker) web-ifc picks its threaded build. That build starts each thread from
 * `document.currentScript.src`, which is empty inside a bundled ES module, so it asks for a worker
 * at `/undefined`, never hears back, and `Init()` never settles: opening an IFC hung on "loading"
 * for good. `IfcImporter` calls `Init()` with no arguments and offers no setting for this, so the
 * flag web-ifc already has is set here.
 *
 * Only small files are parsed in the browser (large ones convert on the server), so threads would
 * gain little even if they started.
 */
const PATCHED = Symbol.for("massing.web-ifc.single-thread");
type Init = IfcAPI["Init"];

export function useSingleThreadedIfcEngine(api: { prototype: { Init: Init } } = IfcAPI): void {
  const proto = api.prototype as { Init: Init; [PATCHED]?: true };
  if (proto[PATCHED]) return;
  const init = proto.Init;
  proto.Init = function (this: IfcAPI, locate) { return init.call(this, locate, true); };
  proto[PATCHED] = true;
}

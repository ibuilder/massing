import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";

/** The smallest file with a shape in it: one wall, a 4 x 0.2 x 3 m block. */
const IFC = `ISO-10303-21;
HEADER;FILE_DESCRIPTION((''),'2;1');FILE_NAME('','',(''),(''),'','','');FILE_SCHEMA(('IFC4'));ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCAXIS2PLACEMENT3D(#1,$,$);
#3=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,#2,$);
#4=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#5=IFCUNITASSIGNMENT((#4));
#6=IFCPROJECT('0000000000000000000001',$,'p',$,$,$,$,(#3),#5);
#7=IFCCARTESIANPOINT((0.,0.));
#8=IFCAXIS2PLACEMENT2D(#7,$);
#9=IFCRECTANGLEPROFILEDEF(.AREA.,$,#8,4.,0.2);
#10=IFCDIRECTION((0.,0.,1.));
#11=IFCEXTRUDEDAREASOLID(#9,#2,#10,3.);
#12=IFCSHAPEREPRESENTATION(#3,'Body','SweptSolid',(#11));
#13=IFCPRODUCTDEFINITIONSHAPE($,$,(#12));
#14=IFCLOCALPLACEMENT($,#2);
#15=IFCWALL('0000000000000000000002',$,'w',$,$,#14,#13,$,$);
ENDSEC;
END-ISO-10303-21;`;

/**
 * The browser's IFC parser is two files, and Node uses a different pair. web-ifc 0.0.78 shipped a browser
 * binary built before its own JavaScript: every shape call threw, no IFC opened in the browser, and every
 * test here stayed green. So this opens a file with the pair a browser gets, the way the importer does.
 */
describe("the IFC parser a browser gets", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads the shape of a wall", async () => {
    const { findPackageDir } = await import(/* @vite-ignore */ pathToFileURL(resolve("scripts/wasmSources.mjs")).href);
    const dir: string = findPackageDir("web-ifc", process.cwd());
    const shipped = readFileSync("public/wasm/web-ifc.wasm");
    expect(shipped.equals(readFileSync(`${dir}/web-ifc.wasm`)), "run `npm run copy-wasm`").toBe(true);
    vi.stubGlobal("fetch", async () => new Response(shipped, { headers: { "content-type": "application/wasm" } }));
    const { IfcAPI, IFCWALL } = await import(/* @vite-ignore */ pathToFileURL(`${dir}/web-ifc-api.js`).href) as typeof import("web-ifc");
    const api = new IfcAPI();
    api.SetWasmPath("/", true);
    // It refuses to start where it sees Node.
    vi.stubGlobal("process", Object.create(process, { versions: { value: {} } }));
    await api.Init(undefined, true);
    const model = api.OpenModel(new TextEncoder().encode(IFC));
    const walls = api.GetLineIDsWithType(model, IFCWALL);
    const parts: number[] = [];
    api.StreamMeshes(model, [walls.get(0)], (mesh) => {
      const g = api.GetGeometry(model, mesh.geometries.get(0).geometryExpressID);
      parts.push(g.GetIndexDataSize() / 3);
    });
    expect(parts).toEqual([12]);
  });
});

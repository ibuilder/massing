import * as THREE from "three";
import { describe, expect, it } from "vitest";
import { LogisticsOverlay } from "./logisticsOverlay";

/** Positions are [east, north, up], the order the swing check and the generator use. */
describe("site logistics overlay", () => {
  it("draws a crane and its reach where the plan puts them", () => {
    const o = new LogisticsOverlay(new THREE.Scene());
    o.render([{ id: "c", kind: "crane", label: "Crane", position: [4, -20, 0], radius: 30 }]);
    const at = o.group.children[0]!.children.filter((c) => c instanceof THREE.Mesh).map((c) => [c.position.x, c.position.z]);
    expect(at).toEqual([[4, 20], [4, 20]]);
  });
});

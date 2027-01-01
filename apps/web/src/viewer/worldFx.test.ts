import * as THREE from "three";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { describe, expect, it } from "vitest";
import { presentationPasses, setEverydayLights } from "./world";

// RENDER-BLANK. Render mode showed an empty view: the chain began with the shading pass, which darkens a picture
// that is already there, and nothing had drawn one.
describe("render mode's effect chain", () => {
  const make = () => presentationPasses(new THREE.Scene(), new THREE.PerspectiveCamera(), new THREE.Vector2(64, 48));

  it("draws the scene before anything reads the picture", () => {
    const { passes, ssao } = make();
    expect(passes[0]).toBeInstanceOf(RenderPass);
    expect(passes.indexOf(ssao)).toBeGreaterThan(0);
  });

  it("moves every pass that holds a camera when the view changes camera", () => {
    const { passes, setCamera } = make();
    const next = new THREE.PerspectiveCamera();
    setCamera(next);
    const held = passes.filter((p) => "camera" in p && p.camera) as unknown as { camera: THREE.Camera }[];
    expect(held.length).toBe(2);
    for (const p of held) expect(p.camera).toBe(next);
  });

  it("turns only the ordinary lights off, and back on again", () => {
    const scene = new THREE.Scene();
    const ordinary = new THREE.AmbientLight();
    const sun = new THREE.DirectionalLight();
    sun.name = "aec-sun";
    scene.add(ordinary, sun);
    setEverydayLights(scene, false);
    expect([ordinary.visible, sun.visible]).toEqual([false, true]);
    setEverydayLights(scene, true);
    expect([ordinary.visible, sun.visible]).toEqual([true, true]);
  });
});

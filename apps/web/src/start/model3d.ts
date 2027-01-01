/** The chosen building in 3D, drawn from the planned floors rather than from an IFC: this page never parses a
 *  model in the browser. Loaded only when somebody looks at it, because three.js is most of the page's weight. */
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

import type { StartOption, SteelPlan } from "../api/entitlements";

export interface Model { stop(): void; /** Hide or show one system, by its place in the key. */ show(kind: number, on: boolean): void; /** Show the first `n` pieces of steel. */ lift(n: number): void }

/** With `steel`, only the concrete, the ground and the steel are drawn, so it can go up piece by piece. With `inside`, the building turns to a pale shell and the pipes, ducts and feeders in it are drawn. */
export function mountModel(host: HTMLElement, o: StartOption, inside?: StartOption["systems"], steel?: SteelPlan): Model {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });     // throws without WebGL
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  const canvas = renderer.domElement;
  canvas.tabIndex = 0;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", `3D view: ${steel ? "the steel frame going up" : inside ? "the pipes, ducts and feeders inside" : `${o.floors} floors, ${o.units} apartments`}. Drag to turn it.`);
  host.replaceChildren(canvas);

  const scene = new THREE.Scene(), made: { dispose(): void }[] = [];
  const mat = (color: number, extra: THREE.MeshStandardMaterialParameters = {}) => {
    const m = new THREE.MeshStandardMaterial({ color, roughness: 0.85, ...extra }); made.push(m); return m;
  };
  const pale = (opacity: number) => mat(0x15303f, { transparent: true, opacity, depthWrite: false });
  const slab = inside ? pale(0.07) : mat(0xfffbe8), wall = mat(0xe8dcae), core = inside ? pale(0.1) : mat(steel ? 0xb9b4a0 : 0x15303f), ground = mat(0xd9c571, { transparent: true, opacity: 0.5, depthWrite: false }), base = inside ? pale(0.12) : mat(0x8a7f5c);
  const glass = mat(0x2f7690, { transparent: true, opacity: 0.42, roughness: 0.2, depthWrite: false });
  const building = new THREE.Group(); scene.add(building);
  const [w, d] = o.plate, h = o.floor_height_m;
  // a shop at street level has a taller storey, so every floor over it sits that much higher
  const extra = (o.ground_floor_height_m ?? h) - h, z = (i: number) => i * h + (i ? extra : 0), tall = (i: number) => i ? h : h + extra;
  const unit = new THREE.BoxGeometry(1, 1, 1); made.push(unit);
  const boxes = (m: THREE.Material, list: [number, number, number, number, number, number, number][]) => {
    // [x, up, y, width, height, depth, turn], one instanced mesh per material
    const mesh = new THREE.InstancedMesh(unit, m, list.length), t = new THREE.Object3D();
    list.forEach(([x, up, y, bw, bh, bd, turn], i) => {
      t.position.set(x, up + bh / 2, -y); t.rotation.set(0, turn, 0); t.scale.set(bw, bh, bd); t.updateMatrix();
      mesh.setMatrixAt(i, t.matrix);
    });
    building.add(mesh); made.push(mesh); return mesh;
  };
  type B = [number, number, number, number, number, number, number];
  const slabs: B[] = [], walls: B[] = [], cores: B[] = [], panes: B[] = [];
  for (let i = 0; i <= (steel ? 0 : o.floors); i++) slabs.push([0, z(i) - 0.3, 0, w + 0.24, 0.3, d + 0.24, 0]);
  for (let i = 0; i < o.floors; i++) {
    if (steel) {                                                      // the core and the second stair, whose walls brace it
      const fl = o.layouts[o.layout_of[i] ?? 0];
      for (const r of fl ? [fl.core, ...fl.stairs.slice(1)] : []) cores.push([(r[0]! + r[2]!) / 2, z(i), (r[1]! + r[3]!) / 2, r[2]! - r[0]!, tall(i), r[3]! - r[1]!, 0]);
      continue;
    }
    panes.push([0, z(i), d / 2, w, tall(i) - 0.3, 0.08, 0], [0, z(i), -d / 2, w, tall(i) - 0.3, 0.08, 0]);
    // the side walls of a walk-up or a compact building are solid and carry the floors
    (o.walkup || o.compact ? cores : panes).push([w / 2, z(i), 0, 0.08, tall(i) - 0.3, d, 0], [-w / 2, z(i), 0, 0.08, tall(i) - 0.3, d, 0]);
    const fl = o.layouts[o.layout_of[i] ?? 0];
    for (const [x, y] of fl?.columns ?? []) cores.push([x, z(i), y, 0.4, tall(i) - 0.3, 0.4, 0]);
    for (const wl of fl ? [...fl.walls, ...fl.units.flatMap((u) => u.partitions)] : []) {
      const dx = wl.b[0] - wl.a[0], dy = wl.b[1] - wl.a[1];
      (wl.core ? cores : walls).push([(wl.a[0] + wl.b[0]) / 2, z(i), (wl.a[1] + wl.b[1]) / 2,
        Math.hypot(dx, dy), tall(i) - 0.3, wl.t, Math.atan2(dy, dx)]);
    }
  }
  const top = o.layouts[o.layout_of[o.floors - 1] ?? 0], below = o.foundation, roof = z(o.floors);
  // The foundation stops under the ground slab: with both tops at the same height the two flicker through each other.
  const under = (below?.boxes ?? []).map(([x0, y0, x1, y1, lo, hi]) => [x0, y0, x1, y1, lo, Math.min(hi!, -0.3)]);
  const footings: B[] = under.map(([x0, y0, x1, y1, lo, hi]) =>
    [(x0! + x1!) / 2, lo!, (y0! + y1!) / 2, x1! - x0!, hi! - lo!, y1! - y0!, 0]);
  if (below && !steel) {
    walls.push([0, roof, d / 2, w + 0.2, 1.1, 0.2, 0], [0, roof, -d / 2, w + 0.2, 1.1, 0.2, 0],
      [w / 2, roof, 0, 0.2, 1.1, d, 0], [-w / 2, roof, 0, 0.2, 1.1, d, 0]);                     // the parapet
    for (const [x0, y0, x1, y1] of below.bulkheads) cores.push([(x0! + x1!) / 2, roof, (y0! + y1!) / 2, x1! - x0!, 3, y1! - y0!, 0]);
  } else if (!steel && top?.lift) {
    const [x0, y0, x1, y1] = top.lift as [number, number, number, number];
    cores.push([(x0 + x1) / 2, roof, (y0 + y1) / 2, x1 - x0, 2.4, y1 - y0, 0]);      // the lift overrun
  }
  boxes(slab, slabs); if (walls.length && !inside) boxes(wall, walls); if (cores.length) boxes(core, cores); if (footings.length) boxes(base, footings); if (!inside && !steel) boxes(glass, panes);
  const systems = inside?.key.map(([, , color], kind) => {
    const list: B[] = [];
    for (const g of inside.groups) for (const i of g.floors) {
      for (const [k, x0, y0, z0, x1, y1, z1, wide, thick] of g.runs as [number, number, number, number, number, number, number, number, number][]) {
        if (k !== kind) continue;
        // a phone shows the whole building in about 300 px, so a thin pipe is drawn a little thicker than it is
        const t = Math.max(thick, 0.05), across = Math.max(wide, t);
        list.push([(x0 + x1) / 2, z(i) + Math.min(z0, z1) - (z0 === z1 ? t / 2 : 0), (y0 + y1) / 2,
          Math.abs(x1 - x0) || across, Math.abs(z1 - z0) || t, Math.abs(y1 - y0) || across, 0]);
      }
      for (const [k, x, y, up, bw, bd, bh] of g.gear as [number, number, number, number, number, number, number][]) if (k === kind) list.push([x, z(i) + up, y, bw, bh, bd, 0]);
    }
    return list.length ? boxes(mat(Number.parseInt(color.slice(1), 16), { roughness: 0.6 }), list) : null;
  }) ?? [];
  const iron = steel ? boxes(mat(0x7d3427, { roughness: 0.6 }), steel.lifts.map(([, x0, y0, z0, x1, y1, z1, deep, wide]) => {
    const up = z0 !== z1, across = Math.max(0.14, wide!), t = Math.max(0.2, deep!);
    return [(x0! + x1!) / 2, up ? Math.min(z0!, z1!) : z0! - t / 2, (y0! + y1!) / 2, Math.abs(x1! - x0!) || across, up ? Math.abs(z1! - z0!) : t, Math.abs(y1! - y0!) || (up ? t : across), 0] as B;
  })) : null;
  const hot = steel ? new THREE.Mesh(unit, mat(0xe08a1e, { emissive: 0xb35c00 })) : null, rig = steel ? new THREE.Mesh(unit, mat(0xa93119)) : null;
  const boom = steel ? new THREE.Mesh(unit, rig!.material) : null, rope = steel ? new THREE.Mesh(unit, rig!.material) : null;
  if (steel) building.add(hot!, rig!, boom!, rope!);
  const high = z(o.floors), reach = Math.max(w, d, high);
  const land = new THREE.Mesh(unit, ground); land.scale.set(reach * 1.2, 0.2, reach * 1.2); land.position.y = -0.2; scene.add(land);
  scene.add(new THREE.HemisphereLight(0xffffff, 0xcdb964, 2.1));
  const sun = new THREE.DirectionalLight(0xffffff, 2.2); sun.position.set(reach, reach * 1.6, reach * 0.7); scene.add(sun);

  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, reach * 20);
  camera.position.set(reach * 1.5, high * 0.5 + reach * 0.95, reach * 1.95);
  const controls = new OrbitControls(camera, canvas);
  controls.target.set(0, high * 0.42, 0); controls.enablePan = false; controls.enableZoom = false;
  controls.maxPolarAngle = Math.PI / 2 - 0.03;
  let alive = true, frame = 0;
  const draw = () => { if (alive) renderer.render(scene, camera); };
  controls.addEventListener("change", draw);
  const fit = () => {
    const { clientWidth: cw, clientHeight: ch } = host;
    if (!cw || !ch) return;
    renderer.setSize(cw, ch, false); camera.aspect = cw / ch;
    camera.fov = cw < ch ? 46 : 32; camera.updateProjectionMatrix(); draw();
  };
  const seen = new ResizeObserver(fit); seen.observe(host);
  controls.update(); fit();
  if (!steel && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const t0 = performance.now();                                  // it goes up once, when it is chosen
    const rise = (t: number) => {
      const k = Math.min(1, (t - t0) / 650);
      building.scale.y = Math.max(0.02, 1 - (1 - k) ** 3); draw();
      if (k < 1 && alive) frame = requestAnimationFrame(rise);
    };
    frame = requestAnimationFrame(rise);
  }
  canvas.addEventListener("keydown", (e) => {
    const step = e.key === "ArrowLeft" ? 0.2 : e.key === "ArrowRight" ? -0.2 : 0;
    if (!step) return;
    e.preventDefault(); camera.position.applyAxisAngle(new THREE.Vector3(0, 1, 0), step); controls.update(); draw();
  });
  const lift = (n: number) => {
    if (!steel || !iron) return;
    iron.count = n; const at = steel.lifts[n - 1], step = steel.steps.find((s) => n > s.from && n <= s.to) ?? steel.steps[0]!;
    hot!.visible = boom!.visible = rope!.visible = !!at && n < steel.lifts.length;
    const [cx, cy] = step.crane;
    rig!.position.set(cx, 0.9, -cy); rig!.scale.set(3, 1.8, 5);
    if (at) {
      const m = new THREE.Matrix4(); iron.getMatrixAt(n - 1, m); m.decompose(hot!.position, hot!.quaternion, hot!.scale); hot!.scale.multiplyScalar(1.03);
      // the boom leans from the crane to a hook a few metres over the piece
      const foot = new THREE.Vector3(cx, 1.8, -cy), hook = hot!.position.clone(); hook.y = Math.max(hook.y + 5, high * 0.4);
      const run = hook.clone().sub(foot), len = run.length();
      boom!.position.copy(foot).addScaledVector(run, 0.5); boom!.scale.set(0.35, len, 0.35); boom!.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), run.normalize());
      rope!.position.set(hook.x, (hook.y + hot!.position.y) / 2, hook.z); rope!.scale.set(0.08, hook.y - hot!.position.y, 0.08);
    }
    draw();
  };
  const stop = () => {
    alive = false; cancelAnimationFrame(frame); seen.disconnect(); controls.dispose();
    made.forEach((m) => m.dispose()); renderer.dispose(); canvas.remove();
  };
  return { stop, lift, show: (kind, on) => { const m = systems[kind]; if (m) { m.visible = on; draw(); } } };
}

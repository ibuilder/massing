/** Two measured drawings for the start page: the lot with its limits, and the planned floor.
 *  Everything is in feet or metres straight from the numbers, so a drawing cannot disagree with them. */
import type { SiteShape, StartFloor, StartOption, SteelPlan } from "../api/entitlements";

const NS = "http://www.w3.org/2000/svg";
const INK = "#15303f", RED = "#a93119", TRACE = "#f6e7a6";
const M_TO_FT = 1 / 0.3048;

type Attrs = Record<string, string | number>;
function add(parent: Element, tag: string, attrs: Attrs, text?: string): SVGElement {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  if (text !== undefined) el.textContent = text;
  parent.appendChild(el);
  return el;
}

export interface Lot { width: number; depth: number; front: number; rear: number; side: number }

/** The lot in feet, street at the bottom. `plate` (metres) adds the chosen building's footprint. */
export function drawLot(lot: Lot, plate?: [number, number]): SVGElement {
  const pad = Math.max(lot.width, lot.depth) * 0.16;
  const W = lot.width + 2 * pad, H = lot.depth + 2 * pad, f = Math.max(W, H) / 30, thin = f / 14;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Lot ${lot.width} by ${lot.depth} feet with its setbacks`);
  add(svg, "rect", { x: pad, y: pad, width: lot.width, height: lot.depth, fill: "none", stroke: INK, "stroke-width": thin * 2.4 });
  const bw = lot.width - 2 * lot.side, bd = lot.depth - lot.front - lot.rear;
  if (bw > 0 && bd > 0) {
    add(svg, "rect", { x: pad + lot.side, y: pad + lot.rear, width: bw, height: bd, fill: "none", stroke: RED,
      "stroke-width": thin * 1.6, "stroke-dasharray": `${f / 2} ${f / 3}` });
    if (plate) {
      const [w, d] = [plate[0] * M_TO_FT, plate[1] * M_TO_FT];
      add(svg, "rect", { x: pad + lot.width / 2 - w / 2, y: pad + lot.depth - lot.front - d, width: w, height: d,
        fill: INK, "fill-opacity": 0.82 });
    }
  }
  const label = { "font-size": f, "text-anchor": "middle" };
  add(svg, "text", { ...label, x: W / 2, y: pad + lot.depth + f * 1.3 }, `${lot.width} ft along the street`);
  add(svg, "text", { ...label, x: 0, y: 0, transform: `translate(${pad - f * 0.6} ${H / 2}) rotate(-90)` }, `${lot.depth} ft deep`);
  return svg;
}

/** kind -> [fill, line, line width in label heights, dashed] */
const SITE: Record<string, [string, string, number, boolean]> = {
  road: ["#d9cf98", "none", 0, false], sidewalk: ["#fbf5d8", INK, 0.03, false], lot: ["none", INK, 0.1, false],
  building: [INK, INK, 0.05, false], laydown: ["none", INK, 0.05, true], shed: ["#8fae8a", "#2f5a2a", 0.06, true],
  pump: ["#e0a45e", INK, 0.05, false], mixer: ["#efcf9d", INK, 0.05, false], crane: ["none", RED, 0.13, false],
  fence: ["none", "#2f5a2a", 0.2, false], gate: ["none", RED, 0.26, false], door: ["none", RED, 0.26, false],
  pump_reach: ["none", "#8a4a0c", 0.05, true], crane_reach: ["none", RED, 0.06, true],
  electric: ["none", "#a87400", 0.14, false], data: ["none", "#6a4c93", 0.12, true], water: ["none", "#1769aa", 0.16, false],
  fire: ["none", RED, 0.18, false], sewer: ["none", "#4f5d2f", 0.2, false], siamese: [RED, RED, 0.05, false], tank: ["#cfe3f1", "#1769aa", 0.06, true],
  truck: ["#e7a19a", RED, 0.05, false], bulkhead: ["#93a1aa", INK, 0.05, false], roof_path: ["#fbf5d8", INK, 0.04, true],
};

const drawn = (shapes: SiteShape[], key: [string, string][]) => key.filter(([kind]) => shapes.some((s) => s.kind === kind));

/** What each line and box on a site drawing is, as text to read under it. */
export function drawKey(shapes: SiteShape[], key: [string, string][]): HTMLElement {
  const list = document.createElement("ul");
  list.className = "st-key";
  for (const [kind, name] of drawn(shapes, key)) {
    const row = document.createElement("li"), mark = document.createElementNS(NS, "svg"), [fill, stroke, wide, dash] = SITE[kind]!;
    mark.setAttribute("viewBox", "0 0 24 12"); mark.setAttribute("aria-hidden", "true");
    if (fill === "none") add(mark, "line", { x1: 0, x2: 24, y1: 6, y2: 6, stroke, "stroke-width": wide * 20, ...(dash ? { "stroke-dasharray": "6 4" } : {}) });
    else add(mark, "rect", { x: 1, y: 1, width: 22, height: 10, fill, stroke });
    row.append(mark, name); list.append(row);
  }
  return list;
}

/** The systems drawn inside the building, each a switch: press one to hide or show it. */
export function systemsKey(key: [string, string, string][], show: (kind: number, on: boolean) => void): HTMLElement {
  const list = document.createElement("ul");
  list.className = "st-key is-switch";
  key.forEach(([, name, color], i) => {
    const row = document.createElement("li"), b = document.createElement("button"), mark = document.createElementNS(NS, "svg");
    mark.setAttribute("viewBox", "0 0 24 12"); mark.setAttribute("aria-hidden", "true");
    add(mark, "line", { x1: 0, x2: 24, y1: 6, y2: 6, stroke: color, "stroke-width": 5 });
    b.type = "button"; b.setAttribute("aria-pressed", "true"); b.append(mark, name);
    b.onclick = () => { const on = b.getAttribute("aria-pressed") !== "true"; b.setAttribute("aria-pressed", String(on)); show(i, on); };
    row.append(b); list.append(row);
  });
  return list;
}

const KIND = ["column", "girder", "beam", "filler beam"];

/** What has happened after `n` lifts, in words. */
export function liftWords(s: SteelPlan, n: number): string {
  if (!n) return "The footings and the concrete core are ready. No steel is up yet.";
  const i = n - 1, l = s.lifts[i]!, step = s.steps.find((t) => i >= t.from && i < t.to)!;
  return `Day ${l[11]}, zone ${step.zone}, ${step.what}. Lift ${n} of ${s.lifts.length}: ${KIND[l[0]!]} ${s.marks[i]}, `
    + `${(Math.round(l[9]! * 0.22046) * 10).toLocaleString()} lb, ${Math.round(l[10]! * M_TO_FT)} ft from the crane.`;
}

/** The slider that puts the steel up, one lift at a time. `stop` ends the playing. */
export function steelSlider(s: SteelPlan, show: (n: number) => void): { node: HTMLElement; stop: () => void } {
  const node = document.createElement("div"), said = document.createElement("p"), bar = document.createElement("input"), play = document.createElement("button"), row = document.createElement("div");
  node.className = "st-steel"; row.className = "st-steel-row"; said.className = "st-hint"; play.type = "button";
  bar.type = "range"; bar.min = "0"; bar.max = String(s.lifts.length); bar.setAttribute("aria-label", "Steel lifted so far");
  let timer = 0;
  const set = (n: number) => { bar.value = String(n); said.textContent = liftWords(s, n); bar.setAttribute("aria-valuetext", said.textContent); show(n); };
  const stop = () => { window.clearInterval(timer); timer = 0; play.textContent = "Play"; };
  play.onclick = () => {
    if (timer) { stop(); return; }
    if (Number(bar.value) >= s.lifts.length) set(0);
    play.textContent = "Pause";
    timer = window.setInterval(() => {                       // about fifteen seconds for the whole frame, whatever its size
      const n = Math.min(s.lifts.length, Number(bar.value) + Math.max(1, Math.round(s.lifts.length / 150)));
      set(n); if (n >= s.lifts.length) stop();
    }, 100);
  };
  bar.oninput = () => { stop(); set(Number(bar.value)); };
  row.append(play, bar); node.append(row, said); stop(); set(s.lifts.length);
  return { node, stop };
}

/** The lot and the street in front, street at the bottom: how the building goes up, or, with a `key` for its lines, what reaches it. */
export function drawSite(shapes: SiteShape[], key: [string, string][] = []): SVGElement | null {
  const road = shapes.find((s) => s.kind === "road")?.rect, lot = shapes.find((s) => s.kind === "lot")?.rect;
  if (!road || !lot) return null;
  const [x0, x1] = [road[0]!, road[2]!], [low, high] = [road[1]!, lot[3]!], W = x1 - x0, H = high - low, f = Math.max(W, H) / 34;
  const svg = document.createElementNS(NS, "svg");
  const rows = drawn(shapes, key);
  svg.setAttribute("viewBox", `${x0} ${-high - f} ${W} ${H + f}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", rows.length ? `Fire access and utilities, with the street at the bottom: ${rows.map(([, name]) => name).join("; ")}`
    : "Site plan: fence, gates, sidewalk shed, concrete pump and crane, with the street at the bottom");
  const names: [string, number, number, string][] = [];
  let gates = -Infinity;                                   // where the last gate's name ends
  for (const s of shapes) {
    const [fill, stroke, wide, dash] = SITE[s.kind] ?? ["none", INK, 0.05, false];
    const look = { fill, stroke, "stroke-width": wide * f, ...(dash ? { "stroke-dasharray": `${f / 2} ${f / 3}` } : {}) };
    if (s.rect) {
      const [a, b, c, d] = s.rect as [number, number, number, number];
      add(svg, "rect", { x: a, y: -d, width: c - a, height: d - b, ...look, ...(s.kind === "building" ? { "fill-opacity": 0.82 } : {}) });
      const strip = s.kind === "road" || s.kind === "sidewalk";
      if (s.label && s.kind !== "shed") names.push([s.label, strip ? a + f / 2 : (a + c) / 2,
        s.kind === "road" || s.kind === "crane" ? -b - f * 0.4 : s.kind === "sidewalk" ? -d + f : -(b + d) / 2 + f * 0.3, strip ? "start" : "middle"]);
      if (s.kind === "shed") names.push([s.label, (a + c) / 2, -(b + d) / 2 + f * 0.3, "middle"]);
    } else if (s.line) {
      const [a, b, c, d] = s.line as [number, number, number, number];
      add(svg, "line", { x1: a, y1: -b, x2: c, y2: -d, ...look });
      if (s.label) {
        const wide = s.label.length * f * 0.45, from = s.kind === "door" ? a : c - wide;       // about how wide it draws
        names.push([s.label, s.kind === "door" ? a : c, -b - f * (from >= gates ? 0.35 : 1.3), s.kind === "door" ? "start" : "end"]);
        gates = from + wide + f / 3;
      }
    } else if (s.circle) add(svg, "circle", { cx: s.circle[0]!, cy: -s.circle[1]!, r: s.circle[2]!, ...look });
  }
  for (const [text, x, y, anchor] of names) add(svg, "text", { x, y, "font-size": f * 0.85, "text-anchor": anchor, fill: INK,
    "paint-order": "stroke", stroke: "#fffbe8", "stroke-width": f / 5 }, text);
  return svg;
}

/** Where in a room a label sits clearest: the point farthest from any wall, sideways counting double because
 *  the text is wider than it is tall, and nearest the middle among equals. All in screen directions. */
function openSpot([x0, y0, x1, y1]: [number, number, number, number], walls: { a: [number, number]; b: [number, number] }[],
  shape?: [number, number][]): [number, number] {
  const mid: [number, number] = [(x0 + x1) / 2, (y0 + y1) / 2];
  let best = mid, room = -1;
  // a room that steps around the stair has corners of its box that belong to something else
  const inside = ([x, y]: [number, number]) => !shape || shape.reduce((odd, [ax, ay], i) => {
    const [bx, by] = shape[(i + 1) % shape.length]!;
    return (ay > y) !== (by > y) && x < ax + (y - ay) * (bx - ax) / (by - ay) ? !odd : odd;
  }, false);
  const off = (p: [number, number]) => Math.hypot(p[0] - mid[0], p[1] - mid[1]);
  for (let i = 1; i < 10; i++) for (let j = 1; j < 10; j++) {
    const p: [number, number] = [x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * j / 10];
    if (!inside(p)) continue;
    let near = Math.min(p[0] - x0, x1 - p[0], 2 * (p[1] - y0), 2 * (y1 - p[1]));
    for (const { a, b } of walls) {
      const dx = b[0] - a[0], dy = b[1] - a[1], len = dx * dx + dy * dy || 1;
      const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len));
      near = Math.min(near, Math.hypot(p[0] - a[0] - t * dx, 2 * (p[1] - a[1] - t * dy)));
    }
    if (near > room + 1e-6 || (near > room - 1e-6 && off(p) < off(best))) { room = near; best = p; }
  }
  return best;
}

/** Which floors use layout `i`, in words: "Floors 1 to 3", or "Floor 4". Layouts run in unbroken stretches. */
export function floorsOf(o: StartOption, i: number): string {
  const at = o.layout_of.flatMap((l, f) => l === i ? [f + 1] : []);
  return at.length > 1 ? `Floors ${at[0]} to ${at[at.length - 1]}` : `Floor ${at[0] ?? ""}`;
}

/** A deep, narrow building is easier to read lying down, with the street at the left. */
export const lyingDown = (o: StartOption): boolean => o.plate[1] > o.plate[0] * 1.3;

/** One planned floor in metres. y runs to the back of the lot in the plan and down on screen, hence the flip:
 *  the street is at the bottom, as it is in the lot drawing, unless the plan is `lyingDown`. */
export function drawFloor(o: StartOption, fl: StartFloor | undefined = o.layouts[0]): SVGElement | null {
  if (!fl) return null;
  const [w, d] = o.plate, pad = 0.6;
  const turn = lyingDown(o);
  const svg = document.createElementNS(NS, "svg");
  const [W, H] = turn ? [d, w] : [w, d];
  svg.setAttribute("viewBox", `${-W / 2 - pad} ${-H / 2 - pad} ${W + 2 * pad} ${H + 2 * pad}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${floorsOf(o, o.layouts.indexOf(fl))}: ${fl.rooms?.length ? fl.rooms.map((m) => m.name.toLowerCase()).join(", ") : `${fl.units.length} ${fl.units.length === 1 ? "apartment" : "apartments"}`}, ${o.walkup ? "one stair and no elevator" : fl.stairs.length > 1 ? "an elevator and two stairs" : "an elevator and one stair"}`);
  const at = ([x, y]: [number, number]): [number, number] => turn ? [y, x] : [x, -y];
  const box = (r: number[], attrs: Attrs) => {
    const [a, b] = [at([r[0]!, r[1]!]), at([r[2]!, r[3]!])];
    return add(svg, "rect", { x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), width: Math.abs(a[0] - b[0]),
      height: Math.abs(a[1] - b[1]), ...attrs });
  };
  const line = (a: [number, number], b: [number, number], attrs: Attrs) => {
    const [p, q] = [at(a), at(b)];
    add(svg, "line", { x1: p[0], y1: p[1], x2: q[0], y2: q[1], ...attrs });
  };
  box([-w / 2, -d / 2, w / 2, d / 2], { fill: "#fffbe8", stroke: INK, "stroke-width": 0.24 });
  box(fl.corridor, { fill: "#e4d284" });
  box(fl.core, { fill: "#e4d284" });
  if (fl.entry) box(fl.entry, { fill: "#e4d284" });
  if (fl.service) box(fl.service, { fill: "#efe3ae" });
  for (const s of fl.stairs) {
    box(s, { fill: "none", stroke: INK, "stroke-width": 0.06 });
    const [x0, y0, x1, y1] = s as [number, number, number, number], along = x1 - x0 > y1 - y0;
    const n = Math.floor((along ? x1 - x0 : y1 - y0) / 0.3);
    for (let i = 1; i < n; i++) {
      if (along) line([x0 + i * 0.3, y0], [x0 + i * 0.3, y1], { stroke: INK, "stroke-width": 0.035 });
      else line([x0, y0 + i * 0.3], [x1, y0 + i * 0.3], { stroke: INK, "stroke-width": 0.035 });
    }
  }
  if (fl.lift) {
    const [l0, l1, l2, l3] = fl.lift as [number, number, number, number];
    box(fl.lift, { fill: "none", stroke: INK, "stroke-width": 0.06 });
    line([l0, l1], [l2, l3], { stroke: INK, "stroke-width": 0.05 });
    line([l0, l3], [l2, l1], { stroke: INK, "stroke-width": 0.05 });
  }
  for (const u of fl.units) for (const f of u.fixtures) box(f.rect, { fill: "none", stroke: INK, "stroke-width": 0.04, "stroke-opacity": 0.6 });
  const walls = [...fl.units.flatMap((u) => u.partitions), ...fl.walls];
  for (const wl of walls) line(wl.a, wl.b, { stroke: INK, "stroke-width": wl.t, "stroke-linecap": "square" });
  for (const wl of walls) {
    const len = Math.hypot(wl.b[0] - wl.a[0], wl.b[1] - wl.a[1]) || 1;
    const [ux, uy] = [(wl.b[0] - wl.a[0]) / len, (wl.b[1] - wl.a[1]) / len];
    for (const dr of wl.doors) line([dr.at[0] - ux * dr.w / 2, dr.at[1] - uy * dr.w / 2],
      [dr.at[0] + ux * dr.w / 2, dr.at[1] + uy * dr.w / 2], { stroke: TRACE, "stroke-width": wl.t + 0.1 });
  }
  if (fl.storefront) line([fl.storefront[0][0], -d / 2], [fl.storefront[1][0], -d / 2], { stroke: TRACE, "stroke-width": 0.1 });      // glass in the outer wall
  for (const [x, y] of fl.columns ?? []) box([x - 0.2, y - 0.2, x + 0.2, y + 0.2], { fill: INK });
  // a phone shows the whole floor in about 270 px, so its labels are larger in metres, up to what an apartment holds
  const narrowest = Math.min(...fl.units.map(({ rect: r }) => turn ? r[3]! - r[1]! : r[2]! - r[0]!));
  const size = window.innerWidth < 640 ? Math.max(0.5, Math.min(W / 24, narrowest / 5.6)) : Math.min(0.85, Math.max(0.5, W / 42));
  const lines = walls.map((wl) => ({ a: at(wl.a), b: at(wl.b) }));
  const screen = (r: number[]): [number, number, number, number] => {
    const [p, q] = [at([r[0]!, r[1]!]), at([r[2]!, r[3]!])];
    return [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.max(p[0], q[0]), Math.max(p[1], q[1])];
  };
  for (const room of fl.rooms ?? []) {                       // a street level with no apartments
    // the lobby is a passage round the stair, so it gets its name alone and only where that fits
    const s = screen(room.rect), name = room.name.replace("Residential lobby", "Lobby"), small = Math.min(size, (s[2] - s[0]) / (name.length * 0.62));
    const stair = fl.stairs.map(screen).flatMap(([a, b, c, e]) => [b, (b + e) / 2, e].map((y) => ({ a: [a, y] as [number, number], b: [c, y] as [number, number] })));
    const c = openSpot(s, [...lines, ...stair]);
    const base = { x: c[0], "text-anchor": "middle", "font-size": small, "paint-order": "stroke", stroke: "#fffbe8", "stroke-width": small / 3 };
    add(svg, "text", { ...base, y: c[1] }, name);
    if (name !== "Lobby") add(svg, "text", { ...base, y: c[1] + small * 1.15 }, `${Math.round(room.area_m2 * 10.7639).toLocaleString()} sq ft`);
  }
  for (const u of fl.units) {
    const [x0, y0, x1, y1] = u.rect as [number, number, number, number];
    // the label goes in the living room when it fits there, clear of the partitions
    const living = u.rooms.filter((r) => r.name.startsWith("Living")).map((r) => screen(r.rect)).find((r) => r[2] - r[0] > size * 4.8);
    const c = living ? openSpot(living, lines) : openSpot(screen([x0, y0, x1, y1]), fl.walls.map((wl) => ({ a: at(wl.a), b: at(wl.b) })), u.poly?.map(at));
    if (living && window.innerWidth >= 640) for (const r of u.rooms) {
      const name = ({ Bedroom: "Bed", Bath: "Bath", Storage: "Store" } as Record<string, string>)[r.name], s = screen(r.rect);
      if (name) add(svg, "text", { x: (s[0] + s[2]) / 2, y: (s[1] + s[3]) / 2 + size * 0.25, "text-anchor": "middle", "font-size": size * 0.72, fill: INK, "paint-order": "stroke", stroke: "#fffbe8", "stroke-width": size / 3 }, name);
    }
    const base = { x: c[0], "text-anchor": "middle", "font-size": size, "paint-order": "stroke", stroke: "#fffbe8", "stroke-width": size / 3 };
    add(svg, "text", { ...base, y: c[1] }, !u.rooms.length ? "Not laid out" : u.bedrooms ? `${u.bedrooms} bedroom` : "Studio");
    add(svg, "text", { ...base, y: c[1] + size * 1.15 }, `${Math.round(u.area_m2 * 10.7639)} sq ft`);
  }
  return svg;
}

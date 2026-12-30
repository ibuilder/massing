/**
 * Read-only demo data layer for the GitHub Pages (VITE_PAGES) viewer build, which has no backend.
 *
 * `demoData.json` is a snapshot of one seeded "Demo Tower" project (captured by
 * services/api/build_demo_data.py). When VITE_PAGES is set, ApiClient routes its reads here so the
 * GC portal, Budget/GMP, Schedule and Finance panels render with real sample data offline. Writes
 * are rejected with a friendly message — the demo is look-but-don't-touch.
 */
import type { PinsEnvelope } from "../api/types";
import demoData from "./demoData.json";

const MAP = demoData as Record<string, unknown>;

/** True in the viewer-only Pages/demo build. */
export const IS_DEMO = !!import.meta.env.VITE_PAGES;

/** The demo project has no model, so it has nowhere to stand a pin. */
const NO_PINS: PinsEnvelope = {
  pins: [], shown: 0, total: 0, total_counts_candidates: false, truncated: false, unlocated: 0, model_available: false,
};

const READONLY_MSG =
  "This is the read-only viewer demo — changes aren't saved here. Get the free app to edit live data.";

/** Serve a JSON read from the snapshot. Non-GET methods are rejected (read-only). Uncaptured GETs
 *  (a handful of model-derived endpoints that need a source IFC) degrade to an empty list so panels
 *  show an empty state rather than crash. */
export function demoJson<T>(path: string, init?: RequestInit): T {
  const method = (init?.method ?? "GET").toUpperCase();
  // a few reads are computed server-side via POST; serve their captured result so the demo's
  // Finance > Proforma tab still populates (the figures are static — editing won't re-solve).
  if (method === "POST") {
    const canned = MAP[`POST ${path}`];
    if (canned !== undefined) return canned as T;
    throw new Error(READONLY_MSG);
  }
  if (method !== "GET") throw new Error(READONLY_MSG);
  const hit = MAP[`GET ${path}`];
  if (hit !== undefined) return hit as T;
  // fall back to the query-stripped path: fixtures are captured without query strings, but panels
  // often call with defaults (`/topics/board?group_by=status`) — serve the base capture rather than
  // an empty state. Exact matches (captured WITH a query) still win above.
  const q = path.indexOf("?");
  if (q > 0) {
    const base = MAP[`GET ${path.slice(0, q)}`];
    if (base !== undefined) return base as T;
  }
  // An envelope, not a list: the `[]` below made the viewer report "pins did not load" on every demo visit.
  if (/^\/projects\/[^/]+\/pins\/all$/.test(path)) return NO_PINS as unknown as T;
  if (import.meta.env.DEV) console.warn("[demo] no fixture for", path);
  return [] as unknown as T;
}

/** Serve a captured text read (e.g. an inline schedule SVG). Throws if absent. */
export function demoTextOr(path: string, fallback: string): string {
  const hit = MAP[`GET ${path}`];
  return typeof hit === "string" ? hit : fallback;
}

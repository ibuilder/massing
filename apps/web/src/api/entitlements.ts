import type { MassingParams } from "./authoring";
import { HttpCore, HttpError } from "./httpCore";
import type {
  DepthPoint,
  EgressResult,
  EntitlementConditions,
  NycLotLookup,
  OpendataPermit,
  OptScheme,
  ReviewCycles,
} from "./types";

/** What `/start/brief` took from a sentence. `other_use` is a building type the page does not plan. */
export interface StartBrief {
  units: number | null; floors: number | null; avg_unit_m2: number | null;
  heard: string[]; not_drawn: string[]; other_use: string | null; steel?: boolean;
  /** A use the page now DRAWS at street level, rather than refusing. Empty when none was asked for. */
  ground_use: "" | "retail" | "cafe" | "office";
}
/** Whether the full building model is for sale, and for how much. */
export interface StartOffer { priced: boolean; open: boolean; price_cents: number | null; currency: string; support: string | null; mail: boolean }
export interface StartCheckout { url: string }
export interface StartMailed { ok: boolean }
export interface StartOrderState { name: string; status: "pending" | "paid" | "refunded" | "disputed"; support: string | null }
/** A lot and its limits in metres, what was asked for, and the money assumptions. */
export interface StartRequest {
  lot_width: number; lot_depth: number; lot_area?: number; far: number; coverage_max: number;
  front_setback: number; rear_setback: number; side_setback: number; height_limit?: number;
  units?: number; floors?: number; avg_unit_m2?: number; jurisdiction?: "" | "nyc";
  ground_use?: "" | "retail" | "cafe" | "office";
  land_cost: number; hard_cost_psf: number; rent_psf_month: number; exit_cap: number;
  /** Rent for a shop, cafe or offices at street level, $ per sq ft a year. */
  rent_psf_year?: number;
  /** A steel frame where the layout has a frame, instead of concrete. */
  steel?: boolean;
  /** Monthly rent for the sizes somebody has a figure for. The others earn `rent_psf_month` on their area. */
  rent_by_beds?: Partial<Record<"Studio" | "1BR" | "2BR" | "3BR", number>>;
}
type Point = [number, number];
/** A wall centre line in metres, `t` thick, with the doors in it. */
export interface StartWall { a: Point; b: Point; t: number; core: boolean; doors: { at: Point; w: number }[] }
/** One apartment and the rooms laid out in it. `rooms` is empty when it was too tight to lay out. */
export interface StartUnit {
  rect: number[]; poly?: Point[]; area_m2: number; bedrooms: number; baths: number;
  rooms: { name: string; rect: number[]; area_m2: number }[];
  partitions: StartWall[]; fixtures: { name: string; rect: number[] }[];
}
/** One planned floor in metres, origin at the plate centre, y towards the back of the lot. A walk-up has no
 *  `lift`. Walk-ups and compact buildings have an `entry` passage on the ground floor and apartments whose real
 *  outline is `poly`; a compact one can also have a `service` room and `columns`. */
export interface StartFloor {
  units: StartUnit[];
  corridor: number[]; core: number[]; lift: number[] | null; entry?: number[] | null; service?: number[] | null; stairs: number[][];
  columns?: Point[];
  walls: StartWall[];
  /** Only a street level with a shop, cafe or offices: its rooms, and its front glass as a line. */
  rooms?: { name: string; rect: number[]; area_m2: number }[]; storefront?: [Point, Point];
}
/** One building. Floors can hold different numbers of apartments, so `layouts` lists each different floor
 *  once and `layout_of[i]` says which one floor `i` uses. `request` regenerates exactly this building. */
export interface StartOption {
  id: string; title: string; units: number; floors: number; mix: Record<string, number>;
  height_ft: number; gross_sf: number; avg_unit_sf: number; far_used: number; notes: string[];
  plate: Point; floor_height_m: number; layouts: StartFloor[]; layout_of: number[];
  cost: number | null; equity: number | null; rent_year: number; pencils: boolean; exit_cap: number;
  yield_on_cost: number | null; irr: number | null; equity_multiple: number | null;
  /** `boxes` are [x0, y0, x1, y1, bottom, top] in metres, the ground at 0; `bulkheads` are plan rectangles on the roof. */
  foundation?: { system: string; soil_tsf: number; depth_ft: number; borings: number; boxes: number[][]; bulkheads: number[][] };
  /** What each kind of apartment in `mix` earns. `given` is false where it came from the rent per square foot. */
  rents: { kind: string; units: number; avg_sf: number; rent_month: number; given: boolean }[];
  /** How it goes up: plan shapes in metres (street along the bottom), and what the plan works out in sentences. */
  site?: { shapes: SiteShape[]; notes: string[]; needs: string[]; unknown: string[] };
  /** Fire access and the lines to the street. `key` names each kind of line or box, with its size. */
  services?: { shapes: SiteShape[]; key: [string, string][]; notes: string[]; needs: string[]; unknown: string[] };
  /** The pipes, ducts and feeders. `key` is [kind, name, colour]. Each group repeats on its `floors`, with heights above that
   *  floor: a run is [kind number, x, y, z, x, y, z, width or 0, thickness], and gear [kind number, x, y, z, width, depth, height]. */
  systems?: { key: [string, string, string][]; groups: { floors: number[]; runs: number[][]; gear: number[][] }[]; notes: string[]; unknown: string[] };
  /** A steel frame in the order it goes up. A lift is [0 column, 1 girder, 2 beam or 3 filler beam, x, y, z, x, y, z, depth, width, kilograms,
   *  metres from the crane, working day]. `steps` run from lift `from` up to `to`, with the crane at `crane`. */
  steel?: SteelPlan | null;
  request: MassingParams; walkup: boolean; compact?: boolean; stairs?: number;
  /** Present only with a shop, cafe or office at street level. `rent_year` stays APARTMENT rent on
   *  every option, with or without one, so the commercial rent is a second figure rather than a
   *  silent widening of the first. */
  ground_use?: "retail" | "cafe" | "office"; commercial_sf?: number;
  commercial_rent_year?: number; ground_floor_height_m?: number;
}

export interface SteelPlan {
  lifts: number[][]; marks: string[]; days: number; notes: string[]; needs: string[]; unknown: string[];
  steps: { from: number; to: number; zone: number; what: string; crane: Point }[];
}

/** One thing on the site plan: a rectangle [x0, y0, x1, y1], a line [x0, y0, x1, y1] or a circle [x, y, radius]. */
export interface SiteShape { kind: string; label: string; rect?: number[]; line?: number[]; circle?: number[] }

/** The buildings offered, or none and why. */
export interface StartOptions { options: StartOption[]; reason: string | null }

/**
 * Entitlements — the `/projects/{pid}/entitlements/…` route group.
 *
 * SCALE-SEAM ㉑, forced rather than chosen: adding `entitlementConditions` put `client.ts` at 3,136
 * against a 3,129 ratchet. That pin's own comment says the friction should buy a cluster out of the
 * file instead of buying the pin a higher number, and `/entitlements` is a clean route group — the
 * rule ⑫–⑳ used, applied to two methods rather than seven.
 *
 * Both answer R22-ENTITLEMENT's question — the hole between "we underwrite the deal" and "we build
 * it" — from opposite ends: `entitlementReviewCycles` measures the time an application has already
 * spent and whose court held it; `entitlementConditions` tracks what an approval obliges us to do
 * afterwards. Neither ever reports a condition satisfied or a round scored on incomplete data.
 *
 * SCALE-SEAM ㊽ adds open-data municipal filings — *which permits exist near this site?*
 * Cities catalog, query, import into the GC permit module. `permitReadiness` stayed — that
 * is a model-submission checklist, not a city feed.
 *
 * SCALE-SEAM ❼ adds zoning feasibility — *what can we legally build on this site?*
 * Envelope plus scheme compare. `qualitySummary` sat below and did **not** come.
 *
 * SCALE-SEAM ⓸ adds land context — *what's on and around this site?* OSM site-context plus parcel analyze / screen / data-status. Preflight stayed.
 */
type Ctor<T> = new (...args: any[]) => T;

/** A zip, or the reason in words that there is none. */
async function startZip(url: string, auth: Record<string, string>, body: unknown): Promise<Blob> {
  const res = await fetch(url, { method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", ...auth } });
  if (res.ok) return res.blob();
  const said = await res.json().then((b: { detail?: unknown }) => b.detail).catch(() => undefined);
  throw new HttpError(typeof said === "string" ? said : `The package could not be made (${res.status}).`, res.status);
}

export function withEntitlements<TBase extends Ctor<HttpCore>>(Base: TBase) {
  return class Entitlements extends Base {
  /** R22-ENTITLEMENT review rounds, split by whose court held them. See {@link ReviewCycles}. */
  entitlementReviewCycles(pid: string, application?: string) {
    return this.json<ReviewCycles>(`/projects/${pid}/entitlements/review-cycles`
      + (application ? `?application=${encodeURIComponent(application)}` : ""));
  }

  /** R22-ENTITLEMENT — an approval's conditions as tracked items rather than one paragraph.
   *  Nothing is ever reported satisfied: a condition whose topic and quantity cannot be read is
   *  `unparsed`, because an approval condition silently treated as met is a building put up out of
   *  compliance while the report said it was fine. */
  entitlementConditions(pid: string) {
    return this.json<EntitlementConditions>(`/projects/${pid}/entitlements/conditions`);
  }

  /** R22-ENTITLEMENT ② — approval conditions checked against the model (height max, parking min).
   *  Anything unevaluable is `not_checkable`, never a pass. Refused entitlements are listed, not scored. */
  entitlementConditionChecks(pid: string) {
    return this.json<{
      project_id: string;
      model_facts: { height_m: number | null; storeys: number | null; parking_spaces: number | null };
      entitlements: {
        entitlement_id: string; ref: string | null; workflow_state: string; refused: boolean;
        exceeds_count: number; not_checkable_count: number; checked_count?: number;
        exceeds?: { topic: string; note?: string }[];
        not_checkable?: { topic: string; reason?: string }[];
      }[];
      in_force_count: number;
      refused: { ref: string | null; workflow_state: string }[];
      total_exceeds: number; total_not_checkable: number; note: string;
    }>(`/projects/${pid}/entitlements/condition-checks`);
  }

  /** permitCities — open-data permit sources this deployment can query. */
  permitCities() {
    return this.json<{ cities: { id: string; label: string; region: string; authority: string; geo: boolean }[] }>(
      "/opendata/permit-cities");
  }
  /** What a plain sentence about a building asks for, and which parts of it will not be drawn. */
  startBrief(text: string) {
    return this.json<StartBrief>("/start/brief", { method: "POST", body: JSON.stringify({ text }) });
  }
  /** Up to three buildings for a lot, each with its planned floors and first-cut returns. */
  startOptions(body: StartRequest) {
    return this.json<StartOptions>("/start/options",
      { method: "POST", body: JSON.stringify(body) });
  }
  /** The start page's package: one option as a zip with its model, drawings, pro forma, trade scopes. */
  async startPackage(name: string, request: MassingParams): Promise<Blob> {
    return startZip(this.url("/start/package"), this.authHeaders(), { name, request });
  }
  /** startOffer: whether the full model is for sale here. `priced` without `open` means it is held back and can't be bought yet. */
  startOffer() { return this.json<StartOffer>("/start/offer"); }
  /** startCheckout: the address of the payment page for one option. */
  startCheckout(name: string, request: MassingParams) {
    return this.json<StartCheckout>("/start/checkout", { method: "POST", body: JSON.stringify({ name, request }) });
  }
  /** startOrder: what the holder of a private link bought, and whether it is paid. */
  startOrder(key: string) {
    return this.json<StartOrderState>("/start/order", { method: "POST", body: JSON.stringify({ key }) });
  }
  /** startOrderPackage: the full package for a paid order. */
  startOrderPackage(key: string): Promise<Blob> { return startZip(this.url("/start/order/package"), this.authHeaders(), { key }); }
  /** startOrderMail: mail the links bought with an address back to it. */
  startOrderMail(email: string) {
    return this.json<StartMailed>("/start/order/mail", { method: "POST", body: JSON.stringify({ email }) });
  }
  /** nycLot — a New York City address or BBL to its tax lot, zoning and massing inputs. */
  nycLot(where: { address: string } | { bbl: string }, useType: "residential" | "commercial" = "residential") {
    const qs = new URLSearchParams({ ...where, use_type: useType });
    return this.json<NycLotLookup>(`/opendata/nyc-lot?${qs}`);
  }
  /** opendataPermits — a city's filings near a point / by text. */
  opendataPermits(pid: string, opts: { city: string; lat?: number; lon?: number; radius?: number; address?: string; q?: string; limit?: number }) {
    const qs = new URLSearchParams({ city: opts.city });
    for (const k of ["lat", "lon", "radius", "address", "q", "limit"] as const)
      if (opts[k] !== undefined && opts[k] !== "") qs.set(k, String(opts[k]));
    return this.json<{ city: string; count: number; permits: OpendataPermit[] }>(
      `/projects/${pid}/opendata/permits?${qs}`);
  }
  /** importOpendataPermits — import a city's filings into the GC permit module (source-tagged, deduped). */
  importOpendataPermits(pid: string, body: { city: string; lat?: number; lon?: number; radius?: number; address?: string; q?: string; max?: number }) {
    return this.json<{ imported: number; skipped: number; found: number; refs: string[] }>(
      `/projects/${pid}/opendata/permits/import`, { method: "POST", body: JSON.stringify(body) });
  }

  /** feasibility — zoning envelope: max buildable GFA, unit yield, parking, vs model GFA. */
  feasibility(pid: string, gfa?: number) {
    const qs = gfa != null ? `?gfa=${gfa}` : "";
    return this.json<{ error?: string; site?: string; jurisdiction?: string; use_type?: string;
      site_area_sf?: number; site_area_acres?: number; buildable_footprint_sf?: number | null;
      max_floors?: number | null; far_gfa_sf?: number | null; envelope_gfa_sf?: number | null;
      allowed_gfa_sf?: number | null; binding_constraint?: string | null; net_buildable_sf?: number | null;
      unit_yield?: number | null; parking_required?: number | null; open_space_required_sf?: number | null;
      constraints?: { constraint: string; limit_gfa_sf: number; basis: string }[];
      model?: { actual_gfa_sf: number; far_used: number; pct_of_allowed: number;
        headroom_gfa_sf: number; status: string } | null; warnings?: string[]; ref?: string }>(
      `/projects/${pid}/feasibility${qs}`);
  }
  /** feasibilityCompare — zoning schemes ranked by buildable yield.
   *
   *  TOTAL-EXCLUDED — `count` is the LIVE schemes only: `feasibility.py` drops SUPERSEDED records
   *  from the ranking and names them in `superseded_excluded`, with its own `note` saying so in as
   *  many words. Neither field was declared here, so the screen printed `count` as the size of the
   *  field. Declared now so the panel can state what the number is over.
   *
   *  DRAFT-BASELINE — `workflow_state` was sent on every scenario and undeclared, and it is NESTED
   *  on `scenarios[]`, so the response-key gate (which compares a route's top-level keys) could not
   *  see it. Deltas are measured against whichever scheme ranks first, and a DRAFT can rank first:
   *  the engine's own note says so on purpose. `error` is the module-not-installed refusal, which
   *  arrives beside an empty `scenarios` and is otherwise indistinguishable from a bare register. */
  feasibilityCompare(pid: string) {
    return this.json<{ count: number; best_ref?: string | null; warnings?: string[];
      superseded_excluded?: { ref?: string | null; zoning_id?: string | null }[]; note?: string;
      error?: string;
      scenarios: { ref?: string; workflow_state?: string; site?: string; use_type?: string; far?: number | null;
        max_floors?: number | null; allowed_gfa_sf?: number | null; binding_constraint?: string | null;
        net_buildable_sf?: number | null; unit_yield?: number | null; parking_required?: number | null;
        delta_units?: number; delta_gfa_sf?: number }[] }>(
      `/projects/${pid}/feasibility/compare`);
  }

  // --- Test fit: what fits on this plate, and what is the best scheme? ---
  /** Test-fit: compare unit-mix schemes on a floor plate (yield + parking, ranked). */
  testFitCompare(params: { plate_w: number; plate_d: number; floors: number; schemes?: unknown[]; with_defaults?: boolean }) {
    return this.json<{ best: string | null; schemes: { name: string; total_units: number; efficiency: number; daylight_efficiency: number; daylight_limited: boolean; total_nsf: number; total_gsf: number; avg_unit_sf: number; parking_stalls: number; mix: Record<string, number> }[]; egress?: EgressResult }>(
      "/test-fit/compare", { method: "POST", body: JSON.stringify(params) });
  }
  /** Generative design: sweep schemes (× optional plate depths), filter by targets, rank by yield-on-cost.
   * Pass `depths` or `targets.sweep_depth` to make daylight-limited plate depth an optimize dimension. */
  testFitOptimize(params: { plate_w: number; plate_d: number; floors: number;
    targets?: Record<string, number | string | boolean>; econ?: Record<string, number>; depths?: number[] }) {
    return this.json<{ considered: number; feasible: number; objective: string; best: OptScheme | null;
      ranked: OptScheme[]; swept_depths: number[]; depth_curve: DepthPoint[]; best_depth_m: number | null }>(
      "/test-fit/optimize", { method: "POST", body: JSON.stringify(params) });
  }
  /** SITE-1: OSM site context (buildings/roads/land-use) as GeoJSON — fetched once server-side,
   *  cached for offline use afterwards. Omit lat/lon to use the model's IfcSite georeference. */
  siteContext(pid: string, opts: { lat?: number; lon?: number; radius?: number; refresh?: boolean } = {}) {
    const q = new URLSearchParams();
    if (opts.lat !== undefined) q.set("lat", String(opts.lat));
    if (opts.lon !== undefined) q.set("lon", String(opts.lon));
    if (opts.radius !== undefined) q.set("radius", String(opts.radius));
    if (opts.refresh) q.set("refresh", "true");
    const qs = q.toString();
    return this.json<{ lat: number; lon: number; radius: number; attribution: string;
      counts: Record<string, number>; geojson: { features: { properties: Record<string, unknown>;
      geometry: { type: string; coordinates: unknown } }[] } }>(
      `/projects/${pid}/site-context${qs ? "?" + qs : ""}`);
  }
  /** Parcel geometry analyze — area, centroid, optional zoning slack. */
  parcelAnalyze(body: {
    geojson?: unknown; wkt?: string; parcel_id?: string;
    zoning?: { max_far?: number; max_coverage?: number; max_height_m?: number };
    proposal?: { gfa_m2?: number; footprint_m2?: number; height_m?: number };
  }) {
    type Check = { metric: string; value: number; limit: number | null; ok: boolean | null; slack: number | null; max_gfa_m2?: number | null };
    return this.json<{
      parcel_id: string | null; vertices: number; coordinates_were_lonlat: boolean;
      area_m2: number; area_acres: number; perimeter_m: number;
      centroid: { x: number; y: number }; bbox: { minx: number; miny: number; maxx: number; maxy: number };
      /** The boundary in metres, origin-shifted to its own bounding box and OPEN — feed it
       *  straight to `previewMassing`/`generateMassing` as `lot_polygon`. */
      ring_m: number[][];
      /** The bounding rectangle a user would otherwise have typed, and its area — always
       *  ≥ `area_m2`, which is the whole reason the ring is worth sending. */
      lot_width_m: number; lot_depth_m: number; bounding_rect_m2: number;
      compliance?: { checks: Check[]; ok: boolean | null; violations: string[] }; note: string;
    }>(`/parcels/analyze`, { method: "POST", body: JSON.stringify(body) });
  }
  /** Parcel screening — match a list against zoning / flood / acres criteria. */
  parcelsScreen(parcelList: unknown[], criteria: Record<string, unknown>) {
    return this.json<{ matches: { id: string; acres: number; zoning?: string; flood_zone?: string;
      price?: number | null; buildable: { acres: number; max_gfa_sf?: number | null;
      conceptual_cost?: number; land_cost_per_buildable_sf?: number } }[];
      rejected: { id: string; failed: string[] }[]; match_count: number; screened: number;
      message?: string | null }>(`/parcels/screen`, { method: "POST",
      body: JSON.stringify({ parcels: parcelList, criteria }) });
  }
  /** Parcel data-source status — whether a provider is wired. */
  parcelsDataStatus() {
    return this.json<{ enabled: boolean; provider: string | null; message: string }>(`/parcels/data-status`);
  }
  };
}

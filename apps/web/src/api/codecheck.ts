/** Code compliance: IBC code analysis, egress/occupant load, IEBC existing-building classification,
 *  adopted code editions, and the plan-reviewer approvability pre-flight.
 *
 *  SCALE-SEAM ㉖. Grouped by what the methods ANSWER rather than by a single route prefix, which is
 *  a departure from ㉔ and ㉕ and is deliberate: the group spans `/projects/{pid}/codecheck`,
 *  `/codes/adoptions` and `/codes/ebc/pathways`, and splitting it on the prefix would have put
 *  `ebcClassify` and `ebcPathways` — two halves of one screen — in two files. **The route prefix was
 *  never the point; it was a cheap proxy for "one feature", and here it stops being one.**
 *
 *  Two RFI methods sat INSIDE this run in `client.ts` (`rfiReadiness`, `rfiReadinessBcf`) and did not
 *  come with it. Adjacency in a file is not a relationship — the same lesson ㉕ recorded about
 *  `MaterialEntry`, met a second time and acted on the same way.
 *
 *  A mixin, so every call site resolves unchanged. `api/surface.test.ts` is what proves it.
 */
import { HttpCore } from "./httpCore";
import { withJurisdiction } from "./jurisdiction";

type Ctor<T> = new (...args: any[]) => T;

/** The three shared query parameters, built once so the JSON summary and the drawing cannot drift
 *  apart — a plan showing one grid resolution beside a table computed on another is worse than
 *  either alone. */
function _egressQuery(o: { elevation?: number; maxTravelM?: number; cell?: number }): string {
  const q = new URLSearchParams();
  if (o.elevation != null) q.set("elevation", String(o.elevation));
  if (o.maxTravelM != null) q.set("max_travel_m", String(o.maxTravelM));
  if (o.cell != null) q.set("cell", String(o.cell));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/**
 * W11 D1 — the IBC code-analysis summary for the G-series code sheet.
 *
 * Declared as a NAMED interface rather than inline at the call site, because an inline
 * `this.json<{…}>` shape is invisible to every audit built over declarations — dead-field,
 * re-spelled-shape and coverage alike. EXIT-REMOTE added `exit_separation` and the sprinkler
 * premise here, and those are exactly the fields that must not be droppable in silence, so they
 * are declared where the audits can reach them. *Shrinking the inline blind spot is the only
 * free direction* — `apps/web/src/api/deadFieldTyped.test.ts` asks for this by name.
 */
export interface CodeAnalysis { code_context: { jurisdiction: string | null; ibc_edition: number | null; resolved: boolean; as_of: number | null; verify: string };
      occupancy: { group: string; primary: string; mix: string[] };
      construction_type: string;
      /**
       * EXIT-REMOTE / SPRINKLER-UNASKED — **`null` is a real value**: the model records no
       * fire-suppression system and nobody has stated one, so the IFC does not say. That is NOT the
       * same as `false`, and the difference is load-bearing: it moves the IBC 1007.1.1 exit-separation
       * threshold from ½ the plate diagonal to ⅓ and decides the §506/§504 area increase. Render the
       * three states as three states.
       */
      sprinklered: boolean | null;
      /** How `sprinklered` was decided: `stated` (caller/project), `modelled` (suppression elements
       *  found), `not_modelled` (nothing in the IFC — unresolved, not "no"). */
      sprinkler_basis: "stated" | "modelled" | "not_modelled" | string;
      /** The sentence to show a reader beside the value — what it rests on and what to do about it. */
      sprinkler_note: string;
      /** Fire-suppression elements counted in the model; `null` when the caller stated the premise. */
      suppression_elements: number | null;
      /** IBC 1007.1.1, measured between modelled `IfcStair` positions per storey. `compliant` is
       *  `null` while `depends_on_sprinklers` — the separation clears ⅓ of the diagonal and not ½,
       *  so the verdict hangs on a premise the model does not carry. */
      exit_separation: {
        code: string; compliant: boolean | null; depends_on_sprinklers: boolean;
        /** EXIT-REVIEW — whether `compliant` was decided over EVERY storey. `compliant` has two
         *  reasons to be `null` (the sprinkler premise is open, or a storey could not be measured),
         *  and a consumer that reads the sentinel instead of the reason states the wrong one: the
         *  code panel printed "depends on the sprinkler premise" on a model with 36 heads modelled.
         *  Declared here, not only on the wire, because an undeclared field is one no audit over
         *  declarations can reach. */
        covers_all_storeys: boolean;
        levels_evaluated: number; levels_unevaluated: number; flags: string[]; note: string;
        /** The premise, repeated here so a consumer reading only this block can tell which of the
         *  two thresholds applied without reaching back up to the response root. */
        sprinklered: boolean | null; sprinkler_basis: string; sprinkler_note: string;
        suppression_elements: number | null;
        worst: { storey: string; separation_m: number; diagonal_m: number;
                 required_half_m: number; required_third_m: number;
                 meets_half: boolean; meets_third: boolean } | null;
        levels: { storey: string; stairs: number; separation_m: number; diagonal_m: number;
                  required_half_m: number; required_third_m: number;
                  meets_half: boolean; meets_third: boolean; ok: boolean | null }[];
        unevaluated: { storey: string; stairs: number; reason: string; detail: string }[];
      };
      building: { gross_area_ft2: number; stories: number; occupant_load: number };
      occupant_load_by_occupancy: { occupancy: string; load: number; area_ft2: number }[];
      egress: { required_width_in: number; provided_width_in: number; adequate: boolean | null };
      doors: { checked: number; below_min_32in: number };
      allowable: { note: string; sections: string[]; sprinkler_increase: string };
      citations: string[]; disclaimer: string }

/**
 * The routed-egress response. Declared once; `egress_route.analyze` returns it and the route strips
 * its two SVG-only keys (`path` per space, and the private `_exits_xy`).
 *
 * `routed: false` carries `note` and nothing else meaningful — the summary fields are absent, which
 * is why they are optional here rather than zero. *A refusal that types as 0 spaces and 0 exits is a
 * refusal a consumer will render as a clean building.*
 */
export interface EgressRoutes {
  routed: boolean;
  note: string;
  elevation?: number;
  cell_m?: number;
  max_travel_m?: number;
  exits?: number;
  spaces?: number;
  /** Reachable spaces within the limit. NOT `spaces - over_limit`: `unreachable` is a third state. */
  compliant?: number;
  over_limit?: number;
  /** No route to any exit at all — a worse finding than over-limit, and never folded into it. */
  unreachable?: number;
  worst_travel_m?: number | null;
  max_detour_ratio?: number | null;
  results?: {
    guid: string; name: string | null;
    straight_line_m: number;
    travel_m: number | null;
    compliant: boolean;
    unreachable: boolean;
    detour_ratio?: number | null;
    detail?: string;
  }[];
}

/**
 * `withJurisdiction` is composed HERE rather than in `client.ts`'s top-level chain, and not for
 * tidiness: that chain sits at TypeScript's instantiation ceiling, and a fifty-first `withX()` on it
 * fails the build with TS2589 ("type instantiation is excessively deep"). `api/cost.ts` records the
 * same remedy. It also belongs here on the merits — jurisdiction packs are a code-compliance answer
 * about a place, which is what every other method in this file is.
 */
export function withCodeCheck<TBase extends Ctor<HttpCore>>(Base: TBase) {
  return class CodeCheck extends withJurisdiction(Base) {
  // W9-2 computed occupancy load (IBC 1004) + egress capacity (IBC 1005) — pre-check assist
  codecheckEgress(pid: string, sprinklered?: boolean) {
    const q = sprinklered == null ? "" : `?sprinklered=${sprinklered}`;
    return this.json<{
      building: { occupant_load: number; area_ft2: number; spaces: number; spaces_missing_area: number };
      egress: { required_width_in: number; provided_width_in: number; adequate: boolean | null; factor_in_per_occ: number; code: string };
      doors: { checked: number; below_min_32in: number; fail_guids: string[]; min_clear_m: number; code: string };
      by_occupancy: { occupancy: string; factor: number; basis: string; spaces: number; area_ft2: number; load: number }[];
      spaces: { guid: string; name: string | null; occupancy: string; area_ft2: number | null; load: number | null; needs_2_exits?: boolean; note?: string }[];
      /** EXIT-REMOTE — IBC 1007.1.1, measured between the modelled stairs. Same tri-state as
       *  `CodeAnalysis.exit_separation`: `compliant` is null while `depends_on_sprinklers`. */
      exit_separation: CodeAnalysis["exit_separation"];
      citations: string[]; disclaimer: string;
    }>(`/projects/${pid}/codecheck/egress${q}`);
  }

  /** W11 D1: the IBC code-analysis summary (occupancy, construction type, area/stories, occupant load,
   *  egress, governing sections) for the G-series code sheet. */
  codeAnalysis(pid: string, opts: { occupancy_group?: string; construction_type?: string; sprinklered?: boolean; jurisdiction?: string } = {}) {
    const q = new URLSearchParams();
    if (opts.occupancy_group) q.set("occupancy_group", opts.occupancy_group);
    if (opts.construction_type) q.set("construction_type", opts.construction_type);
    // `opts.sprinklered === false` must reach the server as `false`, not vanish: omitting it now means
    // "let the model answer", so a truthiness test would make "unsprinklered, stated" unsendable.
    if (opts.sprinklered != null) q.set("sprinklered", String(opts.sprinklered));
    if (opts.jurisdiction) q.set("jurisdiction", opts.jurisdiction);
    return this.json<CodeAnalysis>(`/projects/${pid}/codecheck/analysis?${q.toString()}`);
  }

  /** CODE-1: resolve a jurisdiction (USPS state code) to its adopted code editions (baseline fallback). */
  codeAdoptions(jurisdiction: string) {
    return this.json<{ jurisdiction: string | null; resolved: boolean; as_of: number | null;
      codes: { family: string; edition: number; name: string; source: string }[];
      primary: { IBC: number | null; IECC: number | null; "A117.1": number | null }; verify: string }>(
      `/codes/adoptions?jurisdiction=${encodeURIComponent(jurisdiction)}`);
  }

  /** CODE-1: the USPS state codes that have a specific adoption seed — everywhere else resolves to
   *  the national baseline. The route shipped with `codeAdoptions` and had no client method at all,
   *  which is what made that method's refusal a dead end: "nothing is seeded for WY" reads as a
   *  claim about Wyoming until you can see the list it is missing from. */
  codeSeeded() {
    return this.json<{ jurisdictions: string[] }>(`/codes/seeded`);
  }

  /** CODE-EBC: classify an existing-building scope under the IEBC Work Area Method. `infer` first-guesses
   * the scope from the model's phasing (existing vs new/demolish); explicit flags override the guess. */
  ebcClassify(pid: string, opts: { jurisdiction?: string; infer?: boolean; adds_area?: boolean;
    changes_occupancy?: boolean; reconfigures_space?: boolean; alters_openings?: boolean;
    alters_systems?: boolean; adds_equipment?: boolean; replaces_same_purpose?: boolean;
    repair_only?: boolean; work_area_pct?: number } = {}) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(opts)) {
      if (v !== undefined && v !== "") q.set(k, String(v));
    }
    return this.json<{ ok: boolean; classification: string | null; classification_key?: string;
      method?: string; method_cite?: string; gist?: string; reason?: string;
      work_area_pct?: number | null; triggers?: string[];
      code: { family: string; edition: number | null; name?: string; jurisdiction: string | null; adoption_resolved?: boolean };
      applies?: { classification: string; section: string; requirements: string }[];
      citations?: { classification: string; section: string; requirements: string }[];
      methods: { key: string; name: string; cite: string; gist: string }[];
      notes?: string[]; inferred?: Record<string, unknown>; basis?: string[];
      phase_counts?: Record<string, number>; verify: string; disclaimer: string }>(
      `/projects/${pid}/codecheck/ebc?${q.toString()}`);
  }

  /** CODE-EBC: the IEBC reference catalog — compliance methods + Work-Area classifications with citations. */
  ebcPathways() {
    return this.json<{ code: { family: string; name: string };
      methods: { key: string; name: string; cite: string; gist: string }[];
      classifications: { key: string; label: string; class_cite: string; req_cite: string; gist: string }[];
      work_area_threshold_pct: number; verify: string; disclaimer: string }>(`/codes/ebc/pathways`);
  }

  /** W11 D8: plan-reviewer approvability pre-flight (egress, door widths, occupancy, rated assemblies). */
  approvability(pid: string) {
    return this.json<{ checks: { check: string; citation: string; status: string; detail: string; guids?: string[] }[];
      summary: { passed: number; failed: number; gating: number; ready: boolean; score_pct: number | null };
      disclaimer: string }>(`/projects/${pid}/codecheck/approvability`);
  }

  /**
   * EGRESS-TRAVEL — routed travel distance to the nearest exit, per space (IBC 1017).
   *
   * **This is the measurement `codecheckEgress` deliberately excludes.** `codecheck_egress.py` says
   * in its own header that *"travel-distance / performance-based egress are out of scope"*, and the
   * only travel number anywhere else in the app is `testFitCompare`'s — a formula over an idealised
   * rectangle (`plate_w / (2 · stairs) + plate_d / 2`) for the massing stage. This routes over the
   * **actual floor plate** from the IFC.
   *
   * Three states, and a consumer must keep them apart. `routed: false` is a refusal with a reason —
   * no geometry, or no door marked `IsExternal`, where the engine declines to route to an arbitrary
   * door rather than produce confident meaningless distances. `unreachable` is a space with no route
   * to any exit, a worse finding than being over the limit and never folded in with it. And
   * `detour_ratio` is routed ÷ straight-line: how much a straight line understated that walk.
   *
   * `max_travel_m` is a parameter because the IBC limit is occupancy- and sprinkler-dependent; 61 m
   * (200 ft) is 1017.2 sprinklered Business. `cell_m` comes back in the response because a grid
   * cannot resolve a gap narrower than one cell.
   *
   * The per-space polylines are NOT here — `egressPlanUrl` is their surface.
   */
  egressRoutes(pid: string, opts: { elevation?: number; maxTravelM?: number; cell?: number } = {}) {
    return this.json<EgressRoutes>(`/projects/${pid}/egress/routes${_egressQuery(opts)}`);
  }
  /** The routed egress plan as SVG — walls, exits and each space's path, coloured by outcome. */
  egressPlanUrl(pid: string, opts: { elevation?: number; maxTravelM?: number; cell?: number } = {}) {
    return this.url(`/projects/${pid}/egress/plan.svg${_egressQuery(opts)}`);
  }

  codecheckEgressBcf(pid: string) {
    return this.json<{ created: number; topics: string[] }>(`/projects/${pid}/codecheck/egress/bcf`, { method: "POST", body: "{}" });
  }

  codeComplianceCheck(pid: string, description: string, context?: string) {
    return this.json<{ topics: { code: string; section: string; title: string; requirement: string }[];
      detected?: { occupancy?: { group: string; label: string } | null; area_sf?: number | null;
      stories?: number | null }; source: string; message?: string }>(
      `/projects/${pid}/codecheck`, { method: "POST", body: JSON.stringify({ description, context }) });
  }

  /** GOLDEN-THREAD — requirement → evidence → sign-off rollup, plus the broken-thread list. */
  goldenThread(pid: string) {
    return this.json<{
      total: number; signed_off: number; evidenced: number;
      completeness_pct: number; evidenced_pct: number;
      by_outcome: Record<string, number>; by_category: Record<string, number>;
      broken_count: number;
      broken_thread: { ref: string; requirement: string; category: string; outcome: string;
        state: string; has_evidence: boolean; risk: string }[];
      note: string;
    }>(`/projects/${pid}/golden-thread`);
  }
  /** CODE-4 — local-amendment overlay plus the resolved code context with it applied. */
  codeAmendments(pid: string) {
    return this.json<{
      amendments: { family: string; edition?: number; section?: string }[];
      context: Record<string, unknown> | null;
    }>(`/projects/${pid}/code/amendments`);
  }
  };
}

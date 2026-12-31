/** Authoring: server-side IFC edit recipes, the family/content shelf, the compute graph, the
 *  massing generator, and saved recipe macros — the endpoints that WRITE to the model rather
 *  than read from it.
 *
 *  SCALE-SEAM (85) adds `raisePlan` — *turn this 2D plan into authored walls?* It is a multipart
 *  upload and sat among four other uploads in `client.ts`, but it is here for what it DOES: it
 *  takes a wall height and thickness and returns `wall_count` and total wall length. It writes to
 *  the model, which is what this file is for. The other four uploads went elsewhere.
 *
 *  SCALE-SEAM ㊳ adds editGraph plus the four macro methods that answer *run this parameterized
 *  authoring chain?* Property-override layers sat immediately below in `client.ts` and did
 *  **not** come — those compose properties, they do not write recipes.
 *
 *  SCALE-SEAM ⓻ adds family types — *what families can I place?* List, inspector,
 *  create, edit, material-layer set. Groups sat below and did **not** come with that slice.
 *
 *  SCALE-SEAM ⓼ adds groups and assemblies — *how are these elements grouped?*
 *  List, inspector, create group/assembly, parametric array. Detailing stayed.
 *
 *  **SCALE-SEAM (99) adds the CONTENT half of the shelf this file's own first line already claimed.**
 *  `contentCatalog`, `placeContent`, `importContent` — *what pre-made content can I place, and place
 *  it.* The witness is a ROLE-FOR-ROLE PARALLEL with the family shelf already here, derived from the
 *  signatures rather than from the shared word "shelf":
 *
 *    catalog reader    `familyCatalog()`  {count, categories: Record<..>}   |  `contentCatalog()`  {count, note, groups: Record<..>}
 *    placer            `placeFamily(pid, family, position)`                 |  `placeContent(pid, category, point, name)`
 *    multipart import  `async importFamilies(pid, file, ..)`                |  `async importContent(pid, file, opts)`
 *
 *  Three roles, three methods each, matching shapes and matching arities. *A parallel between two
 *  method TRIPLES is structural; "both are shelves" would have been a word, which is the grouping
 *  (88) and (89) each had to reject.*
 *
 *  **The header above was wrong until this commit, and that is the small finding.** Line 1 has said
 *  "the family/content shelf" while this file held **zero** content methods — the only other
 *  occurrences of the word were an HTTP header and a sentence about IFC *type* content. So the
 *  docstring described an intended scope as though it were a fact. *That is the same class as every
 *  drift the project instructions warn about, at the smallest possible scale: prose asserting an
 *  arrangement nothing checked.* It is corroboration that was FALSE, not evidence — the parallel
 *  above is what carries the slice.
 *
 *  **SCALE-SEAM (97) adds the UNDO STACK — *what has been done to this model, and can I take it
 *  back?*** `editHistory` (can_undo/can_redo + depths), `editUndo` and `editRedo`. They belong in
 *  THIS file because `editIfc` — already here — is the PUSH they pop: `authoring.py` records the
 *  pre-edit version on every `/edit` call *"so this edit can be undone"*, `_restore_version` pops
 *  that stack, and `edit_history.state()` reads its depths. One stack, and the operation that fills
 *  it was already in this mixin.
 *
 *  *The writers hand back the reader's answer:* both return `{ restored, state: { can_undo,
 *  can_redo } }`, and `state` is `editHistory`'s return type minus the depths. That is a type-level
 *  relation, not a shared `/edit/` prefix — the prefix is real here but is exactly the grouping ㊻
 *  was caught using, so it corroborates and does not decide.
 *
 *  **A hypothesis TESTED AND WITHDRAWN, because it looked right.** "Undo restores the prior model
 *  version" makes `model.ts` the obvious home — it owns `modelVersions`, `versionDiff` and
 *  `versionCostDelta`. It is the wrong home: those read `/projects/{pid}/versions` out of `bim.py`,
 *  while undo pops a **different stack** in the `edit_history` sidecar (a list of file paths, per
 *  `recipe_log.py`: *"No recipe, no parameters, no actor"*). Two stacks, one word. *(93) had to
 *  withdraw a forecast the same way; a plausible destination is a hypothesis to check against the
 *  backend, not an instruction to carry out.*
 *
 *  *Bounded by a UI unit rather than a function, and that is weaker on purpose:* `app.ts`'s S4
 *  undo/redo block wires `refreshUndo` (calling only `editHistory`) and `doUndoRedo` (calling only
 *  `editUndo`/`editRedo`), so the union is exactly these three. Unlike (96)'s `openAsBuiltPanel`,
 *  the unit is a block delimited by reading, not a closure the braces define — so it is stated as
 *  corroboration, not as a boundary.
 *
 *  First extraction of roadmap SCALE-SEAM. `client.ts` was measured at 4,956 lines with 152 commits
 *  in a fortnight and 631 methods on one class: it had to be opened to add any endpoint, so every
 *  change to it competed with every other change. The server solved this long ago by splitting into
 *  `routers/*.py`; the client kept the seams as comments and never cut along them.
 *
 *  This is a **mixin**, not a separate client, so `api.editIfc(...)` still resolves exactly as it did
 *  — no call site in the app changes. `api/surface.test.ts` asserts that: it captures the runtime
 *  method surface and fails if an extraction drops one, which a typecheck cannot catch (deleting a
 *  method and deleting its last caller both compile clean).
 *
 *  Chosen as the first cut because it reaches nothing but HttpCore's `json`/`url`/`authHeaders`.
 *  The SSE methods cannot follow yet: they call the `private` `liveStream`, and a mixin cannot see a
 *  sibling's private member — that has to move into HttpCore first.
 */
import { HttpCore, HttpError } from "./httpCore";
import type { AssemblyRow, EditMacro, GroupRow, RecipeDiff, RecipeLogExport, RecipeLogPage,
  RecipeReplayPlan, TypeDetail, TypeRow } from "./types";

type Ctor<T> = new (...args: any[]) => T;

export function withAuthoring<TBase extends Ctor<HttpCore>>(Base: TBase) {
  return class Authoring extends Base {
    /** `wantGuid` — adopt the GUID the preview fragment already carries, so the kept delta geometry
     *  and the committed element are one element. See `adopt_guid` in the data engine. */
    editIfc(pid: string, recipe: string, params: Record<string, unknown>, publish = true,
            wantGuid?: string) {
      return this.json<{ recipe: string; changed: number | string; published: unknown }>(
        `/projects/${pid}/edit`,
        // `want_guid` is omitted, not sent as null, when there is no preview to match: the route
        // treats absence as "mint a fresh id", which is the pre-existing behaviour every other
        // caller relies on.
        { method: "POST", body: JSON.stringify(wantGuid ? { recipe, params, publish, want_guid: wantGuid }
                                                        : { recipe, params, publish }) });
    }

    /**
     * S4 — apply a SEQUENCE of authoring steps as ONE version.
     *
     * **The route's own docstring says it exists "so a multi-step NL command undoes as a single
     * step", and the NL command path looped `editIfc` instead.** The model opens once, every step
     * runs in memory, one file is written, one edit-history entry is pushed, and every step is
     * guard-prechecked before anything runs — so a bad step aborts the batch with **nothing
     * written**. Looping single applies gave the opposite of all four: N undo entries, N opens, no
     * lock check between steps, and a failure at step k leaving k-1 steps written to the model.
     *
     * `baseSource` is the COLLAB-1 optimistic lock: the source filename the plan was built against.
     * Omitted, the batch applies to whatever the current version is — which is the single-apply
     * behaviour, so leaving it out is no worse than today and passing it is strictly better.
     *
     * One thing it does NOT carry, stated because it is a real trade: the engine runs the guard
     * precheck on every step but **no model-aware precheck**, because a step may legally reference
     * an element a PRIOR step in the same batch creates. A single apply gets the full model
     * precheck. What that costs is the quality of the error message, not the all-or-nothing
     * property — a step that references something absent raises before the file is written.
     */
    editBatch(pid: string, steps: { recipe: string; params: Record<string, unknown> }[],
              publish = true, baseSource?: string) {
      return this.json<{ steps: { recipe: string; changed: number | string }[];
        step_count: number; out: string; publish?: string }>(
        `/projects/${pid}/edit/batch`,
        { method: "POST", body: JSON.stringify(baseSource
            ? { steps, publish, base_source: baseSource }
            : { steps, publish }) });
    }

    // --- Raise a 2D plan into authored walls ---
    /** 2D -> BIM raise: turn an uploaded DXF floor plan into an IFC model (walls + spaces). `preview`
     *  just parses (returns wall/room counts); otherwise registers a "2D Raise" discipline model. */
    async raisePlan(pid: string, file: File, opts: { wallHeight?: number; wallThickness?: number; preview?: boolean } = {}) {
      const fd = new FormData(); fd.append("file", file);
      if (opts.wallHeight != null) fd.append("wall_height", String(opts.wallHeight));
      if (opts.wallThickness != null) fd.append("wall_thickness", String(opts.wallThickness));
      if (opts.preview) fd.append("preview", "true");
      const res = await fetch(this.url(`/projects/${pid}/raise-plan`), {
        method: "POST", credentials: "include", headers: this.authHeaders(), body: fd });
      if (!res.ok) throw new HttpError((await res.json().catch(() => ({}))).detail || `raise failed (${res.status})`, res.status);
      return res.json() as Promise<{ id?: string; discipline?: string; units: string;
        wall_count: number; space_count?: number; room_count?: number;
        total_wall_length_m: number; total_floor_area_m2: number;
        wall_height_m?: number; wall_thickness_m?: number }>;
    }
    /**
     * R38-SOLVER-LOCKS — solve a dimensional-lock system. Pure computation: the route neither reads
     * nor writes the model, so the caller supplies the variables and applies the result itself.
     *
     * Lives beside `editIfc` because that is what Apply writes through, and the two are always used
     * together. The endpoint shipped in v0.3.701 with no client caller at all.
     *
     * `solved` is false when a REQUIRED row cannot hold or a clearance is violated; `conflicts` names
     * the pair. A weaker tier yielding is the system working as designed, not a failure.
     */
    solveConstraints(pid: string, variables: Record<string, number>,
                     constraints: Record<string, unknown>[]) {
      return this.json<{
        values: Record<string, number>; dof: number; solved: boolean;
        conflicts: { a?: string; b?: string; detail?: string }[];
        violations: Record<string, unknown>[]; note?: string;
      }>(`/projects/${pid}/constraints/solve`,
        { method: "POST", body: JSON.stringify({ variables, constraints }) });
    }
    modelMaintenance(pid: string) {
      return this.json<{ total_entities: number; cleanable: number;
        recipes: { recipe: string; label: string; removable: number; sample: string[] }[] }>(
        `/projects/${pid}/model/maintenance`);
    }
    /** Incremental one-element preview fragment (real geometry, fast) while the full model republishes.
     *  Returns the fragment bytes + new element GUID, or null (fail-open → the viewer keeps its proxy). */
    async editPreview(pid: string, recipe: string, params: Record<string, unknown>):
        Promise<{ frag: ArrayBuffer; guid: string } | null> {
      try {
        const res = await fetch(this.url(`/projects/${pid}/edit-preview`), {
          method: "POST", headers: { "Content-Type": "application/json", ...this.authHeaders() },
          body: JSON.stringify({ recipe, params }),
        });
        if (!res.ok) return null;
        return { frag: await res.arrayBuffer(), guid: res.headers.get("X-Element-Guid") || "" };
      } catch { return null; }
    }
    /** Drafting grid (real IfcGrid or derived from columns) + snap intersections + storey levels. */
    modelGrid(pid: string) {
      return this.json<{
        grid: { source: string;
          axes: { tag: string; dir: "u" | "v"; start: [number, number]; end: [number, number] }[];
          intersections: { x: number; y: number; label: string }[];
          bounds: { min: [number, number]; max: [number, number] } | null; note?: string };
        /**
         * `guid` is the IfcBuildingStorey's GlobalId, and it has been served since this endpoint
         * shipped — `storey_elevations` returns `{name, elevation, guid}`. It was simply not declared
         * here, so no caller could reach it, and R36 slice 6 was scoped as needing a server change to
         * carry a level identity down to the plan cut. It does not.
         *
         * Third instance of one defect shape in a day: the sheet routes were SENT keys they ignore,
         * the spec manual's `elements` were IGNORED though sent, and this. A response type narrower
         * than the response is invisible — nothing fails, the field just cannot be used.
         *
         * It matters that this is the GUID and not the name: levels are renameable here, and markup
         * or state keyed on a name orphans silently on rename. The non-negotiable is GlobalId.
         *
         * Declared REQUIRED, not optional, and that was checked rather than assumed. The route
         * is `/projects/{pid}/model/grid`, which does NOT call `storey_elevations` directly —
         * it calls `grid.grid_and_levels`, which imports it. Traced end to end against
         * `samples/school_str.ifc`: keys are `elevation, guid, name` with a non-empty guid on
         * all five levels. `guid?:` would understate that, and an optional field forces every
         * caller into a defensive branch for a case that cannot occur — which is precisely
         * where a `?? level.name` fallback gets written, reintroducing the rename orphan this
         * field exists to prevent.
         */
        levels: { name: string | null; elevation: number; guid: string }[];
      }>(`/projects/${pid}/model/grid`);
    }
    familyCatalog() {
      return this.json<{ count: number; categories: Record<string, FamilyItem[]> }>("/families/catalog");
    }
    /** The shippable IFC family library: the generated parametric catalog (grouped) plus the
     *  generated `library.ifc` and any curated external `.ifc` files. */
    familyLibrary() {
      return this.json<{ count: number; categories: Record<string, FamilyItem[]>;
        generated_library: { exists: boolean; size_bytes: number };
        external: { name: string; size_bytes: number }[];
        shelf: { count: number; manifest: boolean;
          totals: { packs: number; families: number; types: number; size_bytes: number; undescribed: number };
          packs: FamilyPack[] } }>("/families/library");
    }
    /** Import a family pack already on the server's external shelf — no download-and-re-upload round
     *  trip. `pack` is a plain file name from `familyLibrary().shelf.packs`. */
    importFamilyPack(pid: string, pack: string, publish = false) {
      return this.json<{ imported: string[]; count: number; pack: string; sha256: string;
        described: boolean; discipline?: string | null; declared_types?: number | null;
        note?: string; publish?: string }>(
        `/projects/${pid}/families/import-pack`,
        { method: "POST", body: JSON.stringify({ pack, publish }) });
    }
    /** Place a library family (thin wrapper over the add_family recipe).
     *
     *  `storey` is the LEVEL NAME to place onto, and omitting it is not neutral: the recipe falls
     *  through to `_first_storey(model, None)`, which returns the LOWEST storey by elevation — so a
     *  family placed with no storey lands on the ground floor at Z=0 whatever level the user is on.
     *  Measured on a three-storey model: with the storey, `('Level 3', (7, 5, 8.0))`; without it,
     *  `('Level 1', (5, 5, 0.0))`. The route has accepted `storey` all along
     *  (`routers/authoring.py::place_family`); this method could not send one. */
    placeFamily(pid: string, family: string, position?: [number, number] | null,
                storey?: string | null) {
      return this.json<{ recipe: string; changed: number | string; publish?: string }>(
        `/projects/${pid}/families/place`, { method: "POST",
        body: JSON.stringify({ family, position: position || undefined,
                               storey: storey || undefined, publish: true }) });
    }
    /** Place a starter-library family on a storey (optionally at an [E,N] point in metres), then
     *  publish the round-trip. Reuses the `add_family` edit recipe. */
    addFamily(pid: string, family: string, position?: [number, number] | null, storey?: string | null) {
      const params: Record<string, unknown> = { family };
      if (position) params.position = position;
      if (storey) params.storey = storey;
      return this.editIfc(pid, "add_family", params, true);
    }
    /** Import external IFC type content (manufacturer / 3rd-party families) from an uploaded IFC into
     *  the project; imported types then appear in the place-family picker. */
    async importFamilies(pid: string, file: File, publish = true) {
      const fd = new FormData(); fd.append("file", file);
      const res = await fetch(this.url(`/projects/${pid}/families/import?publish=${publish}`), {
        method: "POST", body: fd, headers: this.authHeaders() });
      if (!res.ok) { const e = await res.json().catch(() => ({ detail: res.statusText })); throw new HttpError(e.detail || `import -> ${res.status}`, res.status); }
      return res.json() as Promise<{ imported: { guid: string; name: string; ifc_class: string }[]; count: number; publish?: string }>;
    }
    /**
     * Re-run the pipeline. `reconvert: false` reindexes WITHOUT rebuilding fragments — the index and
     * version snapshot go current while the rendered geometry stays at the previous publish.
     *
     * THE BODY IS A BARE BOOLEAN, NOT AN OBJECT, and that is not a style choice. The route declares
     * `reconvert: bool = Body(default=True)` with no `embed`, so FastAPI takes the whole body as the
     * value. This method sent `{"reconvert": true}` from the day it was written and every call
     * **422'd** — `⟳ Republish` in the rail and the AI plan's Apply were both dead. Nothing caught
     * it: the failure is a rejected promise in a click handler, so the button just never finished.
     */
    publish(pid: string, reconvert = true) {
      return this.json<{ state: string; reconvert?: boolean }>(
        `/projects/${pid}/publish`, { method: "POST", body: JSON.stringify(reconvert) });
    }
    /** Computational-graph (M4) node palette — each node's input/output ports for the visual editor. */
    computeNodes() {
      return this.json<{ nodes: ComputeNodeSpec[] }>("/compute/nodes");
    }
    /** Run a {nodes, edges} compute graph; returns each node's outputs + the execution order. */
    runGraph(graph: ComputeGraph) {
      return this.json<{ order: string[]; results: Record<string, Record<string, unknown>>; node_count: number }>(
        "/compute/graph", { method: "POST", body: JSON.stringify(graph) });
    }
    /** Poll the async publish job. `at` is the ISO timestamp the current state was written — the
     *  server already relies on it to declare an interrupted worker dead after 900 s, and it is the
     *  only thing that lets a client tell "converting, two minutes in" from a poll loop that has
     *  been saying `running` since the page loaded. Absent on the `{state: "idle"}` reply. */
    publishStatus(pid: string) {
      return this.json<{ state: "idle" | "running" | "done" | "error"; detail?: Record<string, unknown>;
        at?: string }>(
        `/projects/${pid}/publish/status`);
    }
    /** Generative massing — zoning envelope → program (+ proforma) WITHOUT writing a model. Instant. */
    previewMassing(params: MassingParams) {
      return this.json<MassingResult>("/generate/massing/preview", { method: "POST", body: JSON.stringify(params) });
    }
    /** Generate an IFC massing model from a zoning envelope, set it as the project's source IFC,
     *  publish it (off-thread), and return the program + a starter acquisition proforma. */
    generateMassing(pid: string, params: MassingParams) {
      return this.json<MassingResult & { source_ifc: string; publish: string }>(
        `/projects/${pid}/generate/massing`, { method: "POST", body: JSON.stringify(params) });
    }
    /** massingOptioneer — ranked envelope options over a lever sweep (yield, GFA, units). */
    massingOptioneer(envelope: Record<string, unknown>, opts?: { levers?: Record<string, number[]>; objective?: string; limit?: number }) {
      type Opt = { id: string; levers: Record<string, number>; floors: number; height_m: number;
        gfa_m2: number; gfa_sf: number; net_sellable_m2: number; units: number; far_achieved: number;
        binding_constraint: string; on_frontier: boolean;
        proforma: { total_cost: number; noi: number; stabilized_value: number; profit: number;
          yield_on_cost: number; profit_margin: number } };
      return this.json<{
        scenarios: Opt[]; frontier: string[]; best: string | null; objective: string;
        count: number; shown: number; levers_swept: Record<string, number[]>; note: string;
      }>(`/massing/optioneer`, { method: "POST", body: JSON.stringify({ envelope, levers: opts?.levers ?? null, objective: opts?.objective ?? "yield_on_cost", limit: opts?.limit ?? 24 }) });
    }
    /** massingOptionRecipes — emit a ranked option as the blank-model bootstrap plus edit-recipe steps. */
    massingOptionRecipes(envelope: Record<string, unknown>, option?: string,
                         opts?: { levers?: Record<string, number[]>; objective?: string; limit?: number }) {
      return this.json<{
        option: string; floors: number; floor_to_floor: number; plate_m2: number; plate_side_m: number;
        core_side_m: number;
        bootstrap: { name: string; storeys: number; storey_height: number; ground_size: number };
        steps: { recipe: string; params: Record<string, unknown> }[]; step_count: number; note: string;
      }>(`/massing/optioneer/recipes`, { method: "POST", body: JSON.stringify({
        envelope, option: option ?? "", levers: opts?.levers ?? null,
        objective: opts?.objective ?? "yield_on_cost", limit: opts?.limit ?? 24 }) });
    }
    /** Create a blank authoring model (base IFC + levels + ground datum) — the from-scratch start for
     *  the in-browser modeler; sets it as the project's source IFC + publishes. */
    createBlankModel(pid: string, opts?: { name?: string; storeys?: number; storey_height?: number }) {
      return this.json<{ storeys: number; storey_height: number; source_ifc: string; publish: string }>(
        `/projects/${pid}/model/blank`, { method: "POST", body: JSON.stringify(opts || {}) });
    }
    /** Live recipe coverage by concern — derived from `edit.RECIPES`, not a hand list.
     *
     *  `reach` says what can INVOKE each recipe, which is a different question from what the engine
     *  can author and the one a coverage claim is actually making: `cad+ai` (the curated
     *  `nlauthor.RECIPE_SPECS`, which the CAD line and the AI planner dispatch from), `ui` (a panel,
     *  a router or MCP), or `none` — implemented, tested, and reachable by nobody. */
    authoringMatrix() {
      return this.json<{
        recipe_count: number; category_count: number; uncategorized: string[];
        cad_ai_count: number; unreached_count: number; unreached: string[];
        superseded_count: number; superseded: Record<string, string>;
        by_category: Record<string, {
          count: number;
          recipes: { recipe: string; category: string; produces: string; reach: "cad+ai" | "ui" | "none" }[];
        }>;
        note: string;
      }>("/reference/authoring-matrix");
    }
    /** Per-IfcSpace rule pack folded into `/rules/run` (dimensional / daylight / wet-wall). */
    spacePack(pid: string) {
      return this.json<{ pack: Record<string, unknown> | null }>(
        `/projects/${pid}/rules/space-pack`);
    }

    /** editGraph — execute a visual recipe graph as one GUID-stable authoring pass. */
    editGraph(pid: string, graph: unknown, opts?: { publish?: boolean; baseSource?: string }) {
      return this.json<{ node_count: number; order: string[]; outputs: Record<string, unknown>; publish?: string }>(
        `/projects/${pid}/edit/graph`,
        { method: "POST", body: JSON.stringify({ graph, publish: opts?.publish ?? false, base_source: opts?.baseSource ?? null }) });
    }
    /** listMacros — saved, parameterized chained edit-recipes for this project. */
    listMacros(pid: string) {
      return this.json<{ macros: EditMacro[]; seeded: boolean }>(`/projects/${pid}/macros`);
    }
    /** saveMacros — replace the project's saved recipe-macro list. */
    saveMacros(pid: string, macros: EditMacro[]) {
      return this.json<{ saved: number; macros: EditMacro[] }>(
        `/projects/${pid}/macros`, { method: "PUT", body: JSON.stringify({ macros }) });
    }
    /** expandMacro — expand one macro plus args into GUID-stable recipe steps. */
    expandMacro(pid: string, macroId: string, args: Record<string, unknown>) {
      return this.json<{ macro: string; name: string; steps: { recipe: string; params: Record<string, unknown> }[]; step_count: number }>(
        `/projects/${pid}/macros/${encodeURIComponent(macroId)}/expand`, { method: "POST", body: JSON.stringify({ args }) });
    }
    /** runMacro — run a saved recipe chain as one GUID-stable version.
     *
     *  Declared rather than erased (it was `Record<string, unknown>`, which is what kept `mepTrayFill`'s
     *  defect out of reach of every declaration-derived audit here). `changed` stays `unknown` and that
     *  is a different thing: five recipes answer five shapes — a count, a GUID, a list — so `unknown`
     *  is the honest type for that one field rather than the absence of a type for all of them.
     *
     *  `baseSource` is the COLLAB-1 optimistic lock: the model signature this client loaded, from
     *  `collabSnapshot().model.source`. Pass it and the route refuses a stale edit with 409 instead of
     *  overwriting another editor's publish — a guard that does nothing unless the caller opts in. */
    runMacro(pid: string, macroId: string, args: Record<string, unknown>, opts?: { publish?: boolean; baseSource?: string }) {
      return this.json<{
        steps: { recipe: string; changed: unknown }[]; step_count: number; out: string;
        macro: string; publish?: string;
      }>(
        `/projects/${pid}/macros/${encodeURIComponent(macroId)}/run`,
        { method: "POST", body: JSON.stringify({ args, publish: opts?.publish ?? false, base_source: opts?.baseSource ?? null }) });
    }
    /** Placeable types ("families") in the project's source IFC, for the place-family picker and the
     *  type browser. Carries PredefinedType + how many occurrences reference each type. */
    types(pid: string) {
      return this.json<{ types: TypeRow[] }>(`/projects/${pid}/types`);
    }
    /** W10-1 type inspector: class, predefined, box dims, type Psets, material layers, occurrences. */
    typeDetail(pid: string, typeGuid: string) {
      return this.json<TypeDetail>(`/projects/${pid}/types/${encodeURIComponent(typeGuid)}`);
    }
    /** W10-1: author a custom family type (class + optional [w,d,h] box + PredefinedType + type Psets).
     *  Returns the new type GUID in `changed`. Versioned + GUID-stable via the /edit recipe path. */
    createType(pid: string, ifc_class: string, name: string, dims?: [number, number, number] | null,
               predefined?: string | null, psets?: Record<string, Record<string, unknown>> | null,
               publish = true) {
      return this.editIfc(pid, "create_type", { ifc_class, name, dims, predefined, psets }, publish);
    }
    /** W10-1: edit a type's params. Changing `dims` propagates to EVERY placed occurrence at once
     *  (shared RepresentationMap), GUID-stable — no re-placement. */
    editType(pid: string, type_guid: string, patch: { name?: string; dims?: [number, number, number];
               predefined?: string; psets?: Record<string, Record<string, unknown>> }, publish = true) {
      return this.editIfc(pid, "edit_type_params", { type_guid, ...patch }, publish);
    }
    /** W10-1: give a type an ordered IfcMaterialLayerSet ([{material, thickness(m)}]); occurrences inherit. */
    assignMaterialSet(pid: string, type_guid: string,
                      layers: { material: string; thickness: number }[], publish = true) {
      return this.editIfc(pid, "assign_material_set", { type_guid, layers }, publish);
    }
    /** W10-3: every IfcGroup (named set) and IfcElementAssembly (part-of whole) with member counts. */
    groups(pid: string) {
      return this.json<{ groups: GroupRow[]; assemblies: AssemblyRow[] }>(`/projects/${pid}/groups`);
    }
    /** W10-3 inspector: the members/parts of one group or assembly. */
    groupDetail(pid: string, guid: string) {
      return this.json<{ guid: string; kind: "group" | "assembly"; name: string; member_count: number;
        members: { guid: string; name: string; ifc_class: string }[] }>(
        `/projects/${pid}/groups/${encodeURIComponent(guid)}`);
    }
    /** W10-3: author an IfcGroup (named set) over the given element GUIDs (re-using a name adds to it). */
    createGroup(pid: string, name: string, guids: string[], publish = true) {
      return this.editIfc(pid, "create_group", { name, guids }, publish);
    }
    /** W10-3: aggregate the given elements into an IfcElementAssembly (a real part-of whole). */
    createAssembly(pid: string, name: string, guids: string[], predefined?: string | null, publish = true) {
      return this.editIfc(pid, "create_assembly", { name, guids, predefined }, publish);
    }
    /** W10-3: rectangular parametric array — nx×ny copies at pitch (dx,dy) m (dz per column). */
    arrayElement(pid: string, guid: string, nx: number, ny: number, dx: number, dy: number, dz = 0, publish = true) {
      return this.editIfc(pid, "array_element", { guid, nx, ny, dx, dy, dz }, publish);
    }
  /** S4: whether the model can be undone / redone + stack depths. */
  editHistory(pid: string) {
    return this.json<{ can_undo: boolean; can_redo: boolean; undo_depth: number; redo_depth: number }>(
      `/projects/${pid}/edit/history`);
  }
  /** S4: undo the last authoring edit — restore the prior model version, and republish only when
   *  `publish` (the default). With `publish: false` the source IFC is swapped and no publish runs,
   *  so `publish` is absent from the response. */
  editUndo(pid: string, publish = true) {
    return this.json<{ restored: string; state: { can_undo: boolean; can_redo: boolean };
      publish?: string }>(
      `/projects/${pid}/edit/undo`, { method: "POST", body: JSON.stringify({ publish }) });
  }
  /** S4: redo an undone edit — same `publish` semantics as `editUndo`. */
  editRedo(pid: string, publish = true) {
    return this.json<{ restored: string; state: { can_undo: boolean; can_redo: boolean };
      publish?: string }>(
      `/projects/${pid}/edit/redo`, { method: "POST", body: JSON.stringify({ publish }) });
  }
  /** CONTENT-1: the curated content catalog (logistics / furniture / landscaping → IFC class + phase). */
  contentCatalog() {
    return this.json<{ count: number; note: string; groups: Record<string, { key: string; ifc_class: string;
      phase: string | null; classification: string; default_dims_m: number[] }[]> }>(`/content/catalog`);
  }
  /** CONTENT-1: place a catalogued content item at an [E,N] point (optionally with a supplied mesh).
   *  `storey` carries the active level — see `placeFamily` for what omitting it costs; the
   *  `place_content` recipe has taken a storey since it was written and this method could not send
   *  one. */
  placeContent(pid: string, category: string, point: [number, number], name?: string, publish = true,
               storey?: string | null) {
    return this.editIfc(pid, "place_content",
      { category, point, ...(name ? { name } : {}), ...(storey ? { storey } : {}) }, publish);
  }
  /** CONTENT-1 (import): upload a detailed mesh (glTF/GLB/OBJ/STL/PLY) → auto-classified + placed as the
   *  right IFC via place_content. Category auto-detected from the filename unless given. */
  async importContent(pid: string, file: File, opts: { category?: string; e?: number; n?: number;
      scale?: number; name?: string; storey?: string } = {}) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(opts)) if (v !== undefined && v !== "") q.set(k, String(v));
    const fd = new FormData(); fd.append("file", file);
    const r = await fetch(this.url(`/projects/${pid}/content/import?${q.toString()}`),
      { method: "POST", body: fd, headers: this.authHeaders() });
    if (!r.ok) throw new HttpError((await r.text()) || `HTTP ${r.status}`, r.status);
    return r.json() as Promise<{ guid: string; ifc_class: string; category: string; faces: number; publish?: string }>;
  }
  // --- R23-RECIPE-ARTIFACT: the edit-recipe log ------------------------------------------------
  //
  // RECIPE-LOG-DARK — these four are the FIRST client methods this capability has ever had. It has
  // recorded the recipe, parameters, actor and time of every authored edit since it shipped, and all
  // four read routes were invisible to both reachability gates at once: `test_route_reachability.py`
  // by leaf length (`log`, `diff` are under its `MIN_SEGMENT`) and by two explicit freezes, and
  // `apps/web/src/api/clientCallers.test.ts` because a method that does not exist is not in its
  // population. *A gate for each side of a seam is not a gate for the seam.*
  /**
   * The log, newest first. `recipe` narrows SERVER-SIDE on purpose: `total`, `elided` and the ring
   * `note` are answers about the filtered set, and filtering the page in hand would print the
   * unfiltered total beside a filtered list.
   */
  recipeLog(pid: string, opts: { limit?: number; offset?: number; recipe?: string } = {}) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(opts)) if (v !== undefined && v !== "") q.set(k, String(v));
    const qs = q.toString();
    return this.json<RecipeLogPage>(`/projects/${pid}/recipes/log${qs ? `?${qs}` : ""}`);
  }
  /** The whole log as a portable document, **oldest first** — the provenance artifact. Carries
   *  `replayable` AND `replay_coverage`; the boolean alone is a claim about a window. */
  recipeLogExport(pid: string) {
    return this.json<RecipeLogExport>(`/projects/${pid}/recipes/export`);
  }
  /** Compare two entries by index in the EXPORT (oldest-first) order — not the page order. */
  recipeDiff(pid: string, a: number, b: number) {
    return this.json<RecipeDiff>(`/projects/${pid}/recipes/diff?a=${a}&b=${b}`);
  }
  /** Ordered `{recipe, params}` steps to re-run the logged edits against ANOTHER model. A plan: it
   *  does not execute, and it 422s rather than replay an entry whose parameters were elided.
   *  `indices` omitted means the whole log. */
  recipeReplayPlan(pid: string, indices?: number[]) {
    return this.json<RecipeReplayPlan>(`/projects/${pid}/recipes/replay-plan`,
      { method: "POST", body: JSON.stringify(indices ? { indices } : {}) });
  }
  };
}

export interface FamilyItem {
  key: string; label: string; ifc_class: string; category: string; dims: [number, number, number];
}
export interface FamilyPack {
  name: string; size_bytes: number; described: boolean;
  discipline?: string; families?: number; types?: number; tiers?: string[];
  licence?: string; version?: string;
}
export interface ComputeNodeSpec {
  key: string; label: string; category: string; doc: string;
  inputs: { name: string; default: number | string | null }[];
  outputs: string[];
}
export interface ComputeGraph {
  nodes: { id: string; type: string; params: Record<string, number | string> }[];
  edges: { from: string; from_port: string; to: string; to_port: string }[];
}
export interface MassingParams {
  name?: string; use_type?: "residential" | "commercial";
  lot_width?: number | null; lot_depth?: number | null; lot_area?: number | null;
  /** The real parcel ring, [[x,y],…] in metres and OPEN (no repeated closing vertex) — as
   *  `parcelAnalyze` returns it in `ring_m`. When present the server offsets this polygon
   *  inward for the true buildable footprint and ignores `lot_width`/`lot_depth`, whose
   *  bounding rectangle always overstates the lot. */
  lot_polygon?: number[][] | null;
  far?: number; coverage_max?: number; front_setback?: number; rear_setback?: number;
  side_setback?: number; height_limit?: number | null; floor_to_floor?: number;
  efficiency?: number; avg_unit_m2?: number;
  frame?: boolean; bay_m?: number; units?: boolean; envelope?: boolean; wwr?: number; core?: boolean;
  /** Lay out rooms in each corridor, walk-up or compact apartment. */
  rooms?: boolean;
  /** Footings, foundation walls, elevator pit, roof, parapet and bulkheads, on soil assumed to carry `soil_tsf` tons per sq ft. */
  foundation?: boolean; soil_tsf?: number;
  /** Fence, sidewalk shed, concrete pump and crane. Needs a rectangular lot. */
  logistics?: boolean;
  /** Make the frame steel. With `logistics`, the order it goes up in as well. */
  steel?: boolean;
  /** Pipes, sprinklers, ducts and feeders. Needs units, rooms, a core and logistics. */
  systems?: boolean;
  /** Setbacks run to the outside walls' outer face, not their centre line. */
  walls_inside_lot?: boolean;
  unit_layout?: "grid" | "corridor" | "walkup" | "compact"; parking?: number;
  shape?: "box" | "dome"; dome_radius?: number;
  /** "nyc" adds `metrics.code_screen`. */
  jurisdiction?: "" | "nyc";
  land_cost?: number; hard_cost_psf?: number; rent_per_unit_month?: number; rent_psf_year?: number;
  /** Monthly rent by drawn bedrooms ("Studio", "1BR", "2BR", "3BR", "Open"), used with `rooms`. */
  rent_by_beds?: Record<string, number>;
  exit_cap?: number; ltc?: number; rate?: number;
}
/** An early-design check of the generated floor against cited NYC code sections. */
export interface CodeScreen {
  jurisdiction: "nyc";
  checks: { id: string; name: string; status: "ok" | "fail" | "verify"; value: number | null; limit: number;
    unit: string; section: string; source: string; note: string }[];
  counts: { ok: number; fail: number; verify: number };
  assumes: string[]; not_covered: string[]; note: string;
}
export interface MassingMetrics {
  lot_area_m2: number; far: number; far_achieved: number; footprint_m2: number;
  plate_w: number; plate_d: number; floors: number; floor_to_floor: number;
  building_height_m: number; buildable_gfa_m2: number; buildable_gfa_sf: number;
  net_sellable_m2: number; units: number; binding_constraint: string;
  /** The zoning-math count, present when floors are laid out in units; `units` is what the plan holds. */
  units_program?: number; avg_unit_drawn_m2?: number;
  code_screen?: CodeScreen;
  structure?: { system: string; lateral_system: string; rationale: string; load_path: string;
    slenderness: number; members_mm: { slab: number; beam_depth: number; column: number; uses_beams: boolean };
    column_schedule?: { floor: number; floors_carried: number; side_mm: number }[];
    base_column_mm?: number; top_column_mm?: number;
    lateral_core?: { provided: boolean; plan_w_m: number; plan_d_m: number; wall_mm: number; note: string };
    flags: string[] };
}
export interface MassingResult {
  metrics: MassingMetrics;
  proforma: { assumptions: Record<string, unknown>;
    returns?: { equity_irr?: number; equity_multiple?: number } | null;
    sources_uses?: { total_uses?: number; equity?: number; loan_amount?: number } | null;
    solve_error?: string };
}

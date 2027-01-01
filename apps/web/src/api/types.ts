/** Shared API DTO types for the backend client. Extracted from client.ts so the type surface
 *  (imported across the app) lives apart from the ~2.6k-line ApiClient implementation.
 *  client.ts re-exports everything here (`export * from "./types"`) for import-path compatibility. */
import type { HttpCore } from "./httpCore";

export interface ElementProps {
  guid: string;
  ifc_class: string;
  name: string | null;
  type_name: string | null;
  storey: string | null;
  /** GlobalId of the containing IfcBuildingStorey. Present from index_schema 2 on.
   *  The `storey` NAME above is a label and is not unique: two buildings on one site each having a
   *  "Level 2" is the ordinary case, not the exotic one, and grouping on the string silently merges
   *  them. Group on this. */
  storey_guid?: string | null;
  /** IFC's own subtype discriminator, resolved through USERDEFINED to ObjectType. Absent rather
   *  than "NOTDEFINED" when the author did not state one. */
  predefined_type?: string | null;
  /** Server-computed A/S/M/P/E/FP discipline bucket, when the index provides it. */
  discipline?: string | null;
  psets: Record<string, Record<string, unknown>>;
  qtos: Record<string, Record<string, unknown>>;
}

/** One node of the IFC spatial hierarchy, as `GET /projects/{pid}/spatial-tree` serves it.
 *
 *  Built server-side from the file's own `IfcRelAggregates` chain, so every node has a GlobalId and
 *  two same-named storeys in different buildings stay two nodes. `elevation` is in the IFC project's
 *  own length unit — very often millimetres — which is why `elevationUnit` travels with it instead
 *  of the number being silently converted. */
export interface SpatialNode {
  ref: { modelId: string; guid: string };
  ifcClass: string;
  name: string;
  elevation?: number;
  elevationUnit?: string;
  children: SpatialNode[];
}

/** Property sets for one element, as `POST /projects/{pid}/elements/properties` returns them.
 *  A guid the server did not answer for is ABSENT from the array — that is "no such element", and
 *  it is deliberately distinguishable from an entry whose `psets` is `{}` ("no properties"). */
export interface ElementPropertiesRow {
  guid: string;
  ifcClass: string;
  name?: string;
  predefinedType?: string;
  psets: Record<string, Record<string, unknown>>;
}

/** The unified discipline tree (served on `GET /reference/disciplines`, `tree` key) — the single
 *  vocabulary the viewer, model browser, plan poché, and sheet generator all color/group by. */
export interface DisciplineNode {
  code: string; name: string; color: string;
  divisions: { code: string; title: string }[];
  uniformat: { code: string; title: string }[];
  sheet_series: string[];
  ifc_classes: string[];
}
export interface DisciplineTree {
  disciplines: DisciplineNode[];
  series: { code: string; name: string; color: string }[];
  /** IFC class → NCS discipline code (e.g. "IfcSprinkler" → "F"). */
  ifc_class_discipline: Record<string, string>;
  /** discipline code → hex color. */
  colors: Record<string, string>;
}

/** A property-normalization rule (W9-1): remap a source pset/prop onto a target structure. */
export interface PropMapRule {
  from_pset: string; from_prop: string;
  to_pset?: string; to_prop: string;
  cast?: "string" | "number" | "bool";
  keep_source?: boolean;
}

/** A temporary site-logistics resource on the 4D timeline (W9-5). */
export interface LogisticsResource {
  id: string; kind: string; label?: string;
  position?: [number, number, number]; polygon?: [number, number][]; radius?: number;
  start?: string; end?: string;
}

/** One IFC5-style non-destructive property-override layer (W9-3). */
export interface PropLayer {
  name: string;
  enabled: boolean;
  overrides: { guid: string; pset: string; prop: string; value: unknown }[];
}

/** RECIPE-MACROS: a named, parameterized chain of authoring-recipe steps runnable as one version. */
export interface EditMacroParam { name: string; label?: string; default?: unknown; required?: boolean }
export interface EditMacro {
  id: string;
  name: string;
  description?: string;
  params: EditMacroParam[];
  steps: { recipe: string; params: Record<string, unknown> }[];
}

/** UX-ACT: a one-click resolve-action descriptor paired with a computed diagnostic (over-budget code, etc). */
export interface ResolveAction {
  kind: "open_module" | "navigate" | "open_record" | "select_elements";
  label: string;
  module?: string;   // open_module | open_record
  q?: string;        // open_module free-text filter
  target?: string;   // navigate destination key
  ref?: string;      // open_record record id
  guids?: string[];  // select_elements — capped; see `total` / `truncated`
  total?: number;    // select_elements — the TRUE count, which may exceed guids.length
  truncated?: boolean;
  selector?: string; // select_elements — the QUERY-DSL the guids came from, for re-evaluation
}

/** Project-scoped capability role, least→most privileged. */
export type ProjectRole = "viewer" | "reviewer" | "editor" | "admin";

/** One admin integration setting (AI/email/SSO). Secret values are never sent to the client. */
export interface IntegrationKey {
  key: string; label: string; secret: boolean; configured: boolean; value?: string;
}
export interface IntegrationGroup { group: string; keys: IntegrationKey[] }

/** A markup pin on a 2D sheet (intrinsic sheet coords); topic_id set once promoted to an RFI. */
export interface DrawingMarkupItem {
  id: string; sheet_id: string; x: number; y: number; note: string | null;
  author: string | null; topic_id: string | null; created_at: string;
  kind?: string; data?: { pts?: { x: number; y: number }[]; value?: number; unit?: string; page?: number; text?: string; nx?: number; ny?: number;
    /** IFC GlobalId when the pin was dropped on identified linework (R38-SHEET-MARKUP ③). */
    guid?: string;
    /** MARKUP-2a slip-sheet: the register revision the markup was made against, and (after a sheet
     *  revise) the superseded revision it was carried forward from — "verify against current". */
    rev?: string; carried_from?: string } | null;
}

/** One markup in a bulk save from the 2D editor (pin or a structured takeoff markup). `nx`/`ny` are the
 *  page-normalized (0..1) anchor — the shared coordinate space that lets the SVG sheet viewer place a
 *  PDF-editor markup in its own content box. */
export interface SheetMarkupIn {
  x: number; y: number; note?: string | null; kind?: string;
  data?: { pts: { x: number; y: number }[]; value: number; unit: string; page: number; text?: string; nx?: number; ny?: number };
}

/** An A/E/C stamp template from the server library (review / inspection / status / seal). */
export interface StampTemplate {
  id: string; name: string; category: "review" | "inspection" | "status" | "seal";
  dispositions?: string[]; disclaimer?: boolean; color: string; size: [number, number];
  discipline?: string;
  fields: { key: string; label: string; type: "text" | "multiline" | "date" | "user" }[];
}

/** A PE/RA licence held by the signed-in user. The seal is derived from one of these server-side —
 *  the UI offers a choice among the caller's own licences instead of a free-text name/number, because
 *  a seal attests that a specific licensed person was in responsible charge. */
export interface ProfessionalLicense {
  id: string; user: string; name_on_seal: string; license_no: string; state: string;
  discipline?: string | null; expiration?: string | null;
  verified_by?: string | null; verified_at?: string | null;
}

/** A registered data-source connection (local DB / Postgres / Supabase / Procore). */
export interface ConnectionItem {
  id: string; name: string; type: string; builtin?: boolean;
  config: Record<string, unknown>;
  status?: { ok: boolean; detail: string };
}

/** `/opendata/nyc-lot`: one match in `lot`, or several in `candidates` with `lot` null.
 *  `near`: those candidates are filed under a different house number than the one asked for. */
export interface NycLotLookup { lot: NycLot | null; candidates: NycLot[]; near?: boolean }
/** A New York City tax lot with the inputs it settles for the massing form (metres). */
export interface NycLot {
  bbl: string; address: string | null; borough: string | null; zip: string | null;
  zoning: string[]; overlays: string[]; special_districts: string[];
  lot_area_sf: number | null; lot_front_ft: number | null; lot_depth_ft: number | null;
  far: { residential: number | null; commercial: number | null; facility: number | null };
  built_far: number | null; lat: number | null; lon: number | null;
  massing_inputs: { lot_width?: number; lot_depth?: number; lot_area?: number; far?: number;
    height_limit?: number; coverage_max?: number; rear_setback?: number };
  notes: string[]; source: string;
}
/** A normalized municipal building-permit filing from a city's open data feed. */
export interface OpendataPermit {
  source: string; city: string; authority: string;
  permit_number: string | null; permit_type: string | null; status: string | null;
  address: string | null; lat: number | null; lon: number | null;
  owner: string | null; applicant: string | null; contractor: string | null;
  units: number | null; floor_area: number | null; est_cost: number | null; fee: number | null;
  filed_date: string | null; issued_date: string | null; expires_date: string | null;
  description: string | null; url: string | null;
}

/** A recurring Procore→modules auto-sync schedule. */
export interface SyncScheduleItem {
  id: string; connection_id: string; procore_project_id: string; kinds: string[];
  interval_minutes: number; enabled: boolean; push: boolean;
  last_run: string | null; last_result: { imported_total?: number; error?: string } | null;
}

/** A user's membership of one project: capability role + optional workflow party + company. */
export interface ProjectMember {
  user: string;
  role: ProjectRole;
  party_role: string | null;
  company: string | null;
}

/** A folder node in the standard document taxonomy (with per-project counts + gaps). */
export interface DocFolderNode {
  path: string; label: string; depth: number; owner_role: string | null;
  discipline: string | null; cde_default: string; required: boolean;
  count: number; direct_count: number; gap: boolean;
}
/** One filed document (a revision of a document in a folder). */
export interface DocFile {
  id: string; folder: string; name: string; orig_name: string; title: string;
  discipline: string; doc_type: string; revision: string; cde_state: string; status: string;
  owner_role: string | null; size: number; uploaded_by: string; uploaded_at: string;
  superseded?: boolean; superseded_by?: string | null;
}

/** One row of the server audit trail (admin-readable). */
export interface AuditEntry {
  id: string;
  ts: string;
  actor: string | null;
  action: string;
  method: string | null;
  path: string | null;
  topic_id: string | null;
  detail: Record<string, unknown> | null;
}

/** A global account (identity). Per-project authorization lives in project members. */
export interface AccountUser {
  username: string;
  role: "admin" | "user";
  active: boolean;
  email: string | null;
  created_at: string;
}

export interface Topic {
  id: string;
  guid: string;
  project_id: string;
  type: "rfi" | "punch" | "clash" | "info";
  title: string;
  description: string | null;
  status: string;
  priority: string | null;
  assignee: string | null;
  anchor: { x: number; y: number; z: number } | null;
  element_guids: string[] | null;
}

export interface Viewpoint {
  id: string;
  guid: string;
  topic_id: string;
  camera: { type?: string; position?: Vec3; target?: Vec3; fov?: number } | null;
  components: string[] | null;
  visibility: { default_visibility: boolean; exceptions: string[] } | null;
  /** R17 BCF-VIEWPOINT: active section planes captured at issue creation (restored on reopen). */
  clipping_planes?: { normal: Vec3; point: Vec3 }[] | null;
  snapshot?: string | null;
}

export interface Vec3 { x: number; y: number; z: number; }

/** MOD-FILTER — the operators a per-field register filter may use. Mirrors `modules_query.FILTER_OPS`;
 *  the server rejects anything else with a 400 rather than ignoring it. */
export type ModuleFilterOp = "eq" | "ne" | "gte" | "lte" | "contains" | "in" | "empty" | "nonempty";

export interface ModuleField {
  name: string; label: string; type: string; required?: boolean; options?: string[];
  module?: string;   // for type:"reference" — the target module key
  fieldset?: string; // F1 — labeled form section this field groups under
  /** MOD-SWEEP — the unit a numeric value is measured in ("ft", "yr", "days", "kWh").
   *
   *  The sweep found 170 numeric fields with no unit anywhere in the config, most of them encoding it
   *  in the field NAME instead — `elevation_ft`, `expected_life_years`, `ld_per_day`. A unit in a name
   *  is a unit only a human can read: it cannot be shown next to an input, appended in a table cell,
   *  converted, or checked. Declaring it makes the number self-describing, which is most of the
   *  difference between a form and a tool. */
  unit?: string;
  /** MOD-FIELDATTRS — numeric bounds. Rendered as input attributes AND enforced server-side; the
   *  HTML attribute is advice to one browser and nothing to a CSV import or an integration. */
  min?: number;
  max?: number;
  /** Hint text inside an empty input. Only on types that HAVE a text box to put it in. */
  placeholder?: string;
  /** Pre-filled on a NEW record only — re-filling on update would make "empty" unreachable. */
  default?: string | number | boolean;
  /** MOD-TABLE — the columns of a `table` field (line items). Absent on every other type. */
  columns?: ModuleColumn[];
  /** Numeric column summed into a footer total. Validated server-side to name a numeric column. */
  total_column?: string;
}

/** MOD-TABLE — one column of a `table` field. A row is not a record: no workflow, no ref, no
 *  attachments, no id, so a column carries only what is needed to render and read a cell.
 *  Allowed types mirror `module_schema.TABLE_COLUMN_TYPES`. */
export interface ModuleColumn {
  name: string; label?: string; required?: boolean;
  type: "text" | "number" | "currency" | "percent" | "date" | "select" | "checkbox" | "reference";
  options?: string[]; unit?: string; width?: string;
  /** MOD-TABLEREF — the register a `reference` column points at. Required for that type, and
   *  `validate_module` rejects it on any other, so the two can never disagree about what a column is. */
  module?: string;
}

export interface ModuleDef {
  key: string; name: string; section: string; icon: string; pinnable: boolean;
  // a module can belong to one or more workspaces; multi-membership is a "|"-separated list
  // (e.g. "construction|design") so shared A/E↔GC registers (RFIs, submittals) show in both.
  workspace?: string;
  title_field?: string; ref_prefix?: string;
  fields: ModuleField[];
  workflow: { initial: string; states: string[]; transitions: WorkflowTransition[] };
  // MOD-COMPLETE ③: `relations` removed 2026-08-01. The API served it as `[]` to every client since
  // Modules Phase 1 — no `module.json` declared it, no schema defined it, nothing populated it, and
  // nothing here read it. Cross-module links are `"type": "reference"` FIELDS, used by 85 modules.
  list_columns?: string[];
  /** MOD-COMPLETE ② — workflow states that REQUIRE at least one attachment before a record may enter
   *  them. This is **enforced server-side** (`modules.py`, the evidence gate: entering one of these
   *  states with zero attachments is a 400). It is declared here so the UI can say so in advance —
   *  #151 made the API serve it, but nothing read it, so a user still learned the rule by having their
   *  transition rejected. Serving a key is step one of two. */
  close_requires_attachment?: string[];
  /** The module's own explanatory text, authored in `module.json`. Surfaced as the register's
   *  description rather than left to each panel to invent one. */
  help?: string;
  revisable?: boolean;
  /** R30-TOOLS — first-class destinations that operate on this register. The inverse of `Dest.needs`:
   *  `needs` lets a panel say which register it requires, `tools` lets a register say which panels
   *  can act on it. Both directions are needed, and only one existed. `moduleTools.test.ts` asserts
   *  every `dest` here resolves against `ALL_DESTS`. */
  tools?: { dest: string; label: string; scope?: "register" | "record" }[];
  /** R26 — the ONE canonical room this module lives in ("model" | "cost" | "schedule" | "deal").
   *  Served by the API from a single section→room table, so no shell has to invent its own
   *  taxonomy — inventing one per workspace is how four different rails came to exist. */
  room?: string | null;
}
/** R26-INSPECTOR — one state of the six-state element lifecycle strip.
 *  `unknown` means the platform could not consult that state. It is NOT `none`: an element nobody
 *  priced and an element priced at zero are different facts, and so are "no" and "we did not ask". */
export type StripStatus = "done" | "none" | "unknown";
export interface StripState {
  key: string; label: string; status: StripStatus;
  means: string; detail: string; advance: string | null;
}
export interface LifecycleStrip {
  guid: string | null;
  states: StripState[];
  /** The furthest CONTIGUOUS state — a later state cannot flatter an incomplete earlier one. */
  reached: string | null;
  done_count: number; unknown_count: number;
  next: { key: string; advance: string | null } | null;
  /** Out-of-order combinations ("verified but never installed") — real data defects, reported. */
  inconsistencies: string[];
  note?: string;
  evidence?: Record<string, unknown>;
}

/** R31-DESIGN-GROUPS: `groups` is the room's second navigation level, keyed on the same `section`
 *  that decides the room — one table, refined, never a parallel one. Largest group first. */
export interface RoomGroup { section: string; count: number; modules: string[] }
export interface RoomDef { id: string; label: string; job: string; count: number; modules: string[]; groups?: RoomGroup[] }
export interface RoomAllocation {
  rooms: RoomDef[]; placed: number;
  /** Must always be empty — a module with no room is one nobody can reach. */
  unplaced: { key: string; section: string }[]; unplaced_count: number;
}
export interface WorkflowTransition { from: string; to: string; action: string; party: string[] }
export interface RecordBrief {
  module: string; module_name: string; id: string; ref: string; title: string | null; state: string;
}
/** PHOTO-PIN — attachment count per record of one module, from `…/attachment-counts`.
 *
 *  Declared here as a NAMED interface rather than inline at the call site, deliberately: an inline
 *  response type is outside the named population every declaration-based audit derives from, so its
 *  fields are invisible to the dead-field, respelled-shape and schema-agreement checks. Adding one
 *  raises `deadFieldTyped`'s ratchet; declaring one does not.
 *
 *  `counts` omits records with no attachment — read a missing key as 0. Use `records` for "how many
 *  rows carry a file" rather than summing, so a caller never assumes the map spans the register. */
export interface AttachmentCounts {
  module: string;
  counts: Record<string, number>;
  records: number;
  attachments: number;
}

/** ATTACH-SEALED — one file hanging off a BCF topic: the site photo, marked-up PDF or drawing that
 *  belongs to an RFI, a punch item or a clash.
 *
 *  Distinct from `AttachmentCounts` above, which counts files on MODULE RECORDS. The two live in
 *  different tables (`attachments` keyed to a topic, `record_attachments` keyed to a project +
 *  module + row) and are served by different routes, and conflating them is how the topic half
 *  stayed dark: both paths end in the segment `attachments`, so every URL-shaped audit in this
 *  repository read the module route's caller as proof that the topic route had one. */
export interface TopicAttachment {
  id: string;
  topic_id: string;
  filename: string;
  content_type: string | null;
  size: number;
  /** drawing | photo | pdf | file — set by the uploader, not sniffed from the bytes. */
  kind: string;
  storage_key: string;
  created_at: string;
}

/** A topic's attachments, newest first, with the denominator a caller needs to be honest.
 *
 *  `total` is the TOPIC's count and `attachments` is at most one capped page of it. A caller that
 *  prints `attachments.length` as the total is the TRUNC-COUNTED defect; `truncated` says plainly
 *  whether the page is the whole of it. */
export interface TopicAttachments {
  attachments: TopicAttachment[];
  total: number;
  truncated: boolean;
}

/** A minted short-lived download URL, as `signing.sign_path` really returns it.
 *
 *  Declared rather than written inline at the call site: an inline response shape is invisible to
 *  every audit this repository builds over declarations, which is the whole of
 *  `apps/web/src/api/deadFieldTyped.test.ts`'s ratchet.
 *
 *  **All four keys, because the server sends four.** The first draft declared `url` alone and
 *  `apps/web/src/api/responseUndeclared.test.ts` named the other three immediately — the gate
 *  working exactly as intended on a type written from what the caller happened to need rather than
 *  from what the route serves. `url` already carries `?sig=…&exp=…`, so `sig` and `exp` are its
 *  components rather than extra work for a caller; `expires_in` is the only one that tells a reader
 *  something the URL does not, and the link's tooltip shows it. */
export interface SignedUrl {
  /** The download path with the signature and expiry already in its query string. */
  url: string;
  sig: string;
  exp: number;
  /** Seconds the link stays valid from the moment it was minted. */
  expires_in: number;
}

export interface ModuleRecord {
  id: string; ref: string; title: string | null; workflow_state: string;
  party_owner: string | null; assignee?: string | null; created_by: string | null; created_at: string;
  modified_at?: string | null;   // for the optimistic lock (send back as expected_modified_at)
  anchor: Vec3 | null; element_guids: string[] | null;
  links: { module: string; id: string; ref: string }[];
  data: Record<string, unknown>;
  data_refs?: Record<string, RecordBrief>;   // resolved reference fields
  //: COURT-SPLIT. Whose move it is, computed by the SERVER from the workflow's declared primary
  //: transition — the same value `court_party` gives every report. The register used to work this
  //: out itself by unioning every outgoing transition's parties, and 10 states in 9 modules
  //: disagreed with the reports as a result. Sent by the register LIST route AND the single-record
  //: route, both enriched in `routers/modules.py` rather than in `mod_engine.list_records` — that
  //: engine has 274 call sites, and widening its row to fix one screen would have changed all of
  //: them. Optional because an older server sends it from neither. `null` means nobody owes a move
  //: (a terminal or a resting state), and is sent as `null` rather than omitted: a key that appears
  //: only sometimes is indistinguishable from one the server forgot.
  //:
  //: *This comment said "only the register LIST route" until review caught it.* The detail-route
  //: enrichment was added after the comment was written, and a comment naming one of two routes
  //: invites someone to delete the other — the same drift as a stale number, in prose.
  ball_in_court?: string | null;
  revision?: { number: number; revises: RecordBrief | null; superseded_by: RecordBrief | null };
  //: R41-SCHEMA-STALE. Sent on EVERY read, not only when something is wrong — a key that appears
  //: only on failure is indistinguishable from a key the server forgot to send. `stale` means this
  //: record's payload no longer means what the current schema says: `orphaned` values belong to
  //: fields that were renamed or removed (unreachable from the form), `mistyped` ones no longer
  //: match their declared type. `changed` alone is NOT stale — an added field leaves old records
  //: correct, and flagging those would train everyone to ignore the badge.
  schema?: {
    version: string; stored: string | null; changed: boolean; epoch_behind: boolean;
    orphaned: string[]; mistyped: string[]; stale: boolean;
  };
  attachments?: RecordAttachmentMeta[];
  activity?: { ts: string; actor: string; party: string; action: string; detail: unknown }[];
  // `id` and `topic_id` are R22-ENTITLEMENT ⑤: a comment must be addressable to be promoted into
  // an RFI, and `topic_id` is present ONLY once it has been — absent means not promoted, which
  // a build predating the column reports identically rather than claiming a false `null`.
  comments?: { id?: string; author: string | null; text: string; created_at: string;
               topic_id?: string }[];
  available_actions?: { action: string; to: string; party: string[]; requires?: string[] }[];
}
export interface RecordAttachmentMeta {
  id: string; filename: string; size: number; content_type: string | null;
  uploaded_by: string | null; created_at: string | null;
}
export interface RelatedRecords {
  outgoing: (RecordBrief & { label: string })[];
  incoming: RecordBrief[];
}
/**
 * BOARD-SHIPPED — the kanban board, and the three things it could not say.
 *
 * Measured against a live route on the `rfi` register:
 *
 * 1. **The column head printed a page length.** 205 records in `draft` → the column serves the
 *    capped **200** cards while `counts.draft` is **205**, and the head rendered
 *    `columns[state].length`. `counts` was undeclared here, so the screen could not say otherwise —
 *    TRUNC-COUNTED, on the board shared across ~139 modules, with the engine's own docstring
 *    stating the consequence: *"A column deeper than the cap shows count > len(cards)."*
 * 2. **A record in an undeclared state was invisible, not merely uncounted.** `columns` was keyed
 *    over the union of declared states and states the data holds; `states` was the declared list
 *    alone. On three records with one moved to `retired`, the board drew **2 of 3**.
 * 3. **`transitions` were the SHIPPED workflow while `transition` honours the CONFIGURED one.**
 *    With RFI overridden to `draft → answered (fast_answer)`, every drag the board offered 409'd
 *    (`draft → open` posts `submit`: *"action 'submit' not allowed from state 'draft'"*) and the one
 *    that worked was refused client-side for having no shipped transition. *The board was inverted.*
 */
export interface ModuleBoard {
  /** Declared order, then any state the DATA holds. Iterate this and every record has a column. */
  states: string[];
  /** The module's own states, without the data-only ones. */
  declared_states?: string[];
  /** States holding records that the module does not declare — worth labelling, not hiding. */
  extra_states?: string[];
  columns: Record<string, { id: string; ref: string; title: string | null; assignee: string | null; party_owner: string | null }[]>;
  /** TRUE per-state totals from a SQL GROUP BY. `columns[state]` is a page of at most `per_state_cap`. */
  counts?: Record<string, number>;
  /** The project's EFFECTIVE transitions — what `transition` will actually honour. */
  transitions: WorkflowTransition[];
  /** True when this project overrides the shipped workflow, so a UI can say the states are theirs. */
  workflow_overridden?: boolean;
  per_state_cap?: number;
  counts_basis?: string;
}
export interface WorkItem {
  module: string; module_name: string; icon: string; id: string; ref: string;
  title: string | null; state: string; assignee: string | null; reason: string;
}
/** R26-WORK-QUEUE — a work item with its due date, urgency bucket and the actions this caller can run. */
export interface QueueItem extends WorkItem {
  due: string | null;
  bucket: string;
  actions: string[];
  /** Actions the module gates behind required fields — they need the record, not one click. */
  blocked_actions: string[];
}
export interface WorkQueue {
  buckets: { key: string; label: string; means: string; count: number; items: QueueItem[] }[];
  total: number;
  /** Items you can move. `no_action` is the rest — in your court but waiting on someone else. */
  actionable: number;
  no_action: number;
  note?: string;
}
export interface NotifItem {
  module: string; module_name: string; icon: string; record_id: string; ref: string;
  title: string | null; action: string; actor: string | null; ts: string | null; reason: string;
}
export interface SavedViewDef {
  id: string; name: string;
  config: { q?: string; state?: string; sort?: { col: string; dir: 1 | -1 } };
  /** `private` — only the owner lists it. `project` — anyone who can read this project's registers. */
  scope: "private" | "project";
  /** The identity that owns the row (the key, not a display name). */
  owner: string;
  /** Whether the CALLER owns it. Sent per row rather than derived from `owner === me` because the
   *  two disagree the moment a display name is not the identity key — and this is what decides
   *  whether Delete is offered, which has to match what the server will actually allow. */
  mine: boolean;
}
export interface DueItem {
  module: string; module_name: string; icon: string; id: string; ref: string;
  title: string | null; state: string; assignee: string | null; due_date: string; days: number;
}
export interface DueFeed {
  overdue: DueItem[]; due_soon: DueItem[];
  counts: { overdue: number; due_soon: number }; as_of: string; horizon_days: number;
}
export interface EscalationItem {
  module: string; module_name: string | null; icon: string | null; id: string; ref: string | null;
  title: string | null; state: string | null; assignee: string | null; due_date: string | null;
  days_overdue: number; level: number; applied_level: number; court: string | null; needs_escalation: boolean;
}
export interface EscalationScan {
  as_of: string | null; count: number; pending: number;
  by_level: Record<string, number>; items: EscalationItem[];
}
export interface SmartView {
  id?: string;
  name: string;
  selector: string;
  mode: "isolate" | "color" | "hide";
  color?: string | null;
}
export interface ModelCiReport {
  overall: string; badge: string; ran_at?: string; note?: string;
  total_checks?: number; passed?: number; failed?: number; warned?: number; created_topics?: number;
  checks: { key: string; label: string; status: string; summary: string; metrics?: Record<string, unknown> }[];
}
export interface EscalationRun {
  as_of: string | null; escalated: number; by_level: Record<string, number>;
  items: { module: string; id: string; ref: string | null; title: string | null; level: number; days_overdue: number; court: string | null }[];
}

export interface StatementLine { label: string; amount: number; subtotal?: boolean; total?: boolean }
export interface FinancialStatements {
  scenario?: { id: string; name: string };
  assumptions: { income_tax_rate: number; depreciation_years: number; capital_gains_rate: number; niit_rate: number; recapture_rate: number; land: number; depreciable_basis: number };
  income_statement: {
    lines: StatementLine[];
    by_year: { year: number; noi: number; interest: number; depreciation: number; taxable_income: number; loss_carryforward_used: number; loss_carryforward_end: number; income_tax: number; net_income: number; after_tax_cash_flow: number }[];
    note: string;
  };
  balance_sheet: {
    balanced: boolean;
    by_year: { year: number; assets: { land: number; improvements_net: number; accumulated_depreciation: number; capitalized_financing: number; cash: number; total: number };
      liabilities: { loan: number; total: number }; equity: { paid_in_capital: number; retained_earnings: number; total: number }; balanced: boolean }[];
  };
  cash_flow_statement: {
    operating: { after_tax_operating_cash_flow: number; note: string };
    investing: { development_cost: number; net_sale_proceeds: number; sale_tax: number; total: number };
    financing: { loan_proceeds: number; equity_contributions: number; loan_repayment: number; distributions: number; total: number };
    net_change_in_cash: number;
    by_year: { year: number; operating: number; investing: number; loan_repayment: number; distributions: number; net_change_in_cash: number }[];
  };
  tax: {
    depreciation_by_year: number[];
    suspended_loss_at_sale: number;
    sale: { sale_price: number; selling_costs: number; net_sale: number; adjusted_basis: number; total_gain: number; suspended_loss_used: number; taxable_gain: number; depreciation_recaptured: number; recapture_tax: number; capital_gain: number; capital_gains_tax: number; total_sale_tax: number };
  };
  after_tax_returns: { equity_irr: number | null; equity_multiple: number | null; total_income_tax: number; total_sale_tax: number; suspended_loss_at_sale: number };
  two_sided_budget: { uses: StatementLine[]; sources: StatementLine[]; total_uses: number; total_sources: number; balanced: boolean };
}

export interface Appraisal {
  inputs: { replacement_cost_new: number; land_value: number; depreciation_pct: number;
    stabilized_noi: number; cap_rate: number; subject_sqft: number; subject_units: number | null; has_proforma: boolean };
  cost: { approach: string; replacement_cost_new: number; depreciation_pct: number; depreciation_amount: number;
    depreciated_improvements: number; land_value: number; value: number };
  income: { approach: string; stabilized_noi: number; cap_rate: number; value: number; method: string };
  sales_comparison: { approach: string; comp_count: number; basis: string; median_price_psf: number | null;
    median_price_per_unit: number | null; implied_cap_rate: number | null; value: number };
  reconciliation: { value: number; contributions: { approach: string; value: number; weight: number }[];
    approaches_used: string[]; range: { low: number; high: number; spread_pct: number } };
  comp_count: number;
  /** Comparables the appraiser EXCLUDED, named rather than silently dropped.
   *
   *  `marketing.compute_appraisal` has returned this since the exclusion fix, with a comment saying
   *  why: *"a valuation whose sample shrank without saying so reads as a thinner market rather than
   *  as a decision somebody made"*. It was **declared nowhere in this client** until 2026-09-10 —
   *  not here, not in the generated `schema.d.ts` — so the disclosure the server went out of its way
   *  to compute reached no user. A field the client never declares is worse than one it declares and
   *  ignores: no type error, no lint and no unread-field audit can see it, because every such audit
   *  starts from the interfaces. */
  excluded_comparables?: { id?: string; ref?: string; reason: string }[];
}

export interface ProformaResult {
  sources_uses: { total_uses: number; loan_amount: number; loan_fees: number; interest_reserve: number; equity: number; ltc: number; effective_ltc: number; lp_contribution: number; gp_contribution: number };
  debt_sizing?: { binding_constraint: string; stabilized_value: number; actual_dscr: number | null; actual_debt_yield: number | null; actual_ltv: number | null; caps: Record<string, number> };
  operations: { stabilized_noi_annual: number; reversion: Record<string, number> };
  returns: { project_irr: number | null; equity_irr: number | null; equity_multiple: number; npv: number; yield_on_cost: number; dev_spread: number; total_contributions: number; total_distributions: number };
  waterfall: { lp_irr: number | null; gp_irr: number | null; lp_equity_multiple: number; gp_equity_multiple: number; lp_distributions: number; gp_distributions: number; style: string };
  cash_flow: { dates: string[]; equity: number[]; project: number[]; noi_monthly: number[] };
  guardrails?: { ok: boolean; flags: { level: "high" | "med" | "info"; metric: string; message: string }[] };
  /** Input provenance: for every headline figure, which assumptions the CALLER declared and which
   *  the ENGINE defaulted. Computed on every solve and, until now, undeclared here — so a deal
   *  showed an IRR with no way to say how much of it rested on numbers nobody supplied.
   *  `defaulted_inputs` is the server's own "the number a reviewer actually wants". */
  provenance?: ProformaProvenance;
}

/** @see ProformaResult.provenance — `services/api/src/aec_api/proforma/provenance.py`. */
export interface ProformaProvenance {
  figure_count: number;
  /** How many figures rest on each basis: `declared` | `defaulted` | `mixed` | `none`. */
  by_basis: Record<string, number>;
  /** Every assumption path the engine had to default, deduped across figures and sorted, so two
   *  runs of the same deal diff cleanly. */
  defaulted_inputs: string[];
  defaulted_input_count: number;
  figures: Record<string, {
    value: number | null;
    basis: string;
    declared: { path: string; value: unknown }[];
    defaulted: { path: string; value: null }[];
    declared_count: number;
    defaulted_count: number;
    /** Always null, with the reason beside it — never a guessed terminus. */
    element_link: null;
    element_link_reason: string;
  }>;
  note: string;
}

export interface ProformaForecast {
  as_of_month: number;
  lines: { name: string; category: string; budget: number; committed: number; actual_to_date: number; budget_to_date: number; forecast_at_completion: number; variance_to_budget: number; pct_drawn: number }[];
  totals: { budget: number; committed: number; actual_to_date: number; forecast_at_completion: number; variance_to_budget: number };
  underwritten_returns: { equity_irr: number | null; equity_multiple: number };
  forecast_returns: { equity_irr: number | null; equity_multiple: number };
  irr_delta: number | null;
}

/** One metric's distribution across a Monte-Carlo run — **and the draws it could not describe.**
 *
 *  `proforma/monte_carlo._summary` is explicit that `mean`/`std`/`min`/`max`/`pN` *"describe THESE
 *  draws only"*: a draw that solved but produced no value for the metric carries `NaN`, is
 *  **counted rather than dropped**, and the percentiles are necessarily over the defined ones.
 *  `undefined` is published so that gap is visible. **MC-UNDEFINED declares it, because the client
 *  type omitted it and neither of the two consumers could read it** — one captioned its percentiles
 *  `${solved} draws` and the other `${iterations} draws`, where the honest denominator is `n`.
 *
 *  An undefined equity IRR is *"a scenario where the deal never returned capital, which is the worst
 *  outcome rather than a missing one"*, so the draws left out of a percentile are the bad ones and
 *  omitting them flatters the distribution. The direction is what makes a missing denominator
 *  dangerous here rather than untidy.
 *
 *  **Everything but `n` and `undefined` is OPTIONAL, and that is a fact about the server, not
 *  caution.** When every draw is undefined the engine returns `{n: 0, undefined: total}` and
 *  nothing else — no percentiles, no histogram. The old declaration said those were required, so a
 *  consumer written against it rendered four em-dashes for the single most important risk finding
 *  a sim can produce: *in no scenario did this deal return capital.* */
export interface MonteCarloMetric {
  /** Draws with a DEFINED value — the population every percentile below describes. */
  n: number;
  /** Draws counted in the run that produced no value for this metric. `n + undefined` is the
   *  run's solved-draw count. */
  undefined?: number;
  mean?: number; std?: number; min?: number; max?: number;
  p5?: number; p10?: number; p25?: number; p50?: number; p75?: number; p90?: number; p95?: number;
  target?: number;
  /** Over ALL solved draws, because an undefined metric cannot clear a target and counts against.
   *  The engine's comment: dividing by the defined draws instead *"flatters a deal exactly when it
   *  is at its riskiest."* */
  prob_at_least?: number;
  /** `P[metric ≥ target | metric is defined]` — published ALONGSIDE, never instead, *"so a reader
   *  can see the gap between the two"*. Present only when `undefined` is non-zero. */
  prob_at_least_of_defined?: number;
  histogram?: { counts: number[]; edges: number[] };
}
export interface MonteCarloResult {
  iterations: number; solved: number; failures: number; seed: number;
  variables: { path: string; dist: Record<string, unknown> }[];
  metrics: Record<string, MonteCarloMetric>;
}

export interface EnergyResult {
  areas_m2: Record<string, number>;
  ua_w_per_k: Record<string, number>;
  loads: { design_heating_kw: number; design_cooling_kw: number };
  annual_kwh: { heating: number; cooling: number; total: number };
  eui_kwh_m2_yr: number;
  element_counts: Record<string, number>;
  /**
   * GROUND-DATUM — what the figures above were measured over.
   *
   * `eui_kwh_m2_yr` is `annual total / conditioned floor area`, and the engine returns **0.0**
   * when that denominator is zero. An EUI of zero reads as a perfect building, not as a sum
   * nobody could do, so `eui_meaningful` is the field a screen must consult before printing the
   * headline. The engine has reported all of this since GROUND-DATUM; this interface not carrying
   * it is why no property access resolved and no type error could point at the omission.
   */
  basis?: {
    /** False => no geometry was read at all; every area and load above is a zero standing in. */
    geometry_read: boolean;
    /** "footprint x storeys" | "ground-floor slab" | "nothing measurable" */
    floor_area_from: string;
    storeys: number;
    /** Drawing datums left out on purpose — a datum plane is not a floor. */
    datums_excluded: number;
    has_walls: boolean;
    has_windows: boolean;
    /** Read this before rendering `eui_kwh_m2_yr` as a number anyone should act on. */
    eui_meaningful: boolean;
    note: string;
  };
}

export interface Dashboard {
  party: string;
  kpis: Record<string, number>;
  cost: { budget: number; committed: number; actual: number; projected_over_under: number } | null;
  /** A page of at most 100; `action_item_count` is how many are actually in this party's court. */
  action_items: { module: string; module_name: string; id: string; ref: string; title: string | null; state: string; actions: string[] }[];
  action_item_count: number;
  by_module: { key: string; name: string; section: string; count: number; by_state: Record<string, number> }[];
  /** DASH-TERMINAL — which states each module counts as open and which as finished, keyed by
   *  module, resolved from the workflow IN FORCE for this project.
   *
   *  **The two halves are asymmetric on purpose.** `terminal` is DECLARED — "no transition leaves
   *  this state" is the one question a workflow can answer. `open` is OBSERVED: the states this
   *  project's records actually sit in, minus the terminal ones. Taking `open` from the declared
   *  live states instead was a defect this item shipped and `test_trunc_counted` caught: a record
   *  in a state the workflow no longer declares (written before a workflow change, or imported)
   *  fell into neither half and so vanished from every open KPI — this item's own defect, one
   *  layer along. The complement over the observed set fails in the safe direction instead: an
   *  unrecognised state shows up as work rather than disappearing.
   *
   *  The KPIs above used to run on two sets hardcoded in `dashboard.build` and applied to all 139
   *  modules, and both were wrong in both directions: 74 (module, state) pairs were terminal in
   *  their own module and missing from the terminal set — so a `rejected` COR or an `expired`
   *  lease with a past due date inflated `overdue` — and 140 pairs were live and in neither set,
   *  so no KPI counted them (76 of 139 modules affected; `pending_change_orders` missed `approved`
   *  CORs, `open_punchlist` missed `ready`, and so on).
   *
   *  On the wire because this side cannot derive it: a project may replace a module's transitions,
   *  and terminal-ness is a property of the transitions, not of the state names. Only the modules
   *  that contributed a record are listed, so it is the same population as `by_module`. */
  kpi_basis: Record<string, { open: string[]; terminal: string[] }>;
}

export interface RespRow {
  id: string; ref: string | null; activity: string;
  phase: string | null; category: string | null; milestone: string | null; reference: string | null;
  assignments: Record<string, string>;
}
export interface ResponsibilityMatrix {
  mode: "RACI" | "DACI"; letters: string[]; doer: string;
  roles: string[]; rows: RespRow[]; count: number;
  validation: {
    missing_accountable: { ref: string | null; activity: string; count: number }[];
    no_responsible: { ref: string | null; activity: string }[];
    unknown_role: { ref: string | null; role: string }[];
    accountable_load: Record<string, number>; clean: boolean;
  };
  summary: { activities: number; clean: boolean; issues: number };
}

/**
 * One pin from `GET /projects/{pid}/pins/all` — the union of BCF topics and anchored register
 * records. PIN-ONE-CALL: the overlay used to make two calls and draw two shapes; this is the one
 * shape, so a pin's *kind* is data rather than a branch in the renderer.
 *
 * `icon` and `source_name` are server-supplied for BOTH kinds deliberately. A register's come from
 * its `module.json`; a topic's from the glyph table beside `resolve_pins`, which used to be a
 * literal in `pins.ts`. The alternative — looking them up client-side — needs `/modules`, which the
 * viewer does not fetch, so it would have traded one request for another.
 *
 * `x`/`y`/`z` are null when the pin is attached to an element the open model cannot place; the
 * envelope's `unlocated` counts those rather than dropping them silently.
 */
export interface ResolvedPin {
  /** `"topic"`, or the module key for a register record. Decides the click behaviour. */
  source: string;
  id: string;
  guid: string;
  /** Topic type (`rfi`/`punch`/`clash`/`info`) or the module key. Drives the CSS class only. */
  kind: string;
  label: string;
  status: string | null;
  element_guid: string | null;
  icon: string;
  source_name: string;
  x: number | null;
  y: number | null;
  z: number | null;
}

/** The `/pins/all` envelope. `total` is the PROJECT's count, `shown` the returned window — a list
 *  that silently returns fewer pins than exist is the failure this envelope was added to end. */
export interface PinsEnvelope {
  pins: ResolvedPin[];
  shown: number;
  total: number;
  total_counts_candidates: boolean;
  truncated: boolean;
  unlocated: number;
  model_available: boolean;
}

export interface ModulePin {
  module: string;
  module_name: string;
  icon: string;
  id: string;
  ref: string;
  title: string | null;
  status: string;
  anchor: Vec3;
  element_guids: string[] | null;
}

/** One check row in the pre-flight issuance gate. */
export interface PreflightCheck {
  key: string;
  label: string;
  status: "pass" | "warn" | "fail";
  detail: string;
  score?: number;
  count?: number;
  guids?: string[];
  link?: string | null;
  /** DRAWQA-UNMEASURED — what the check was able to evaluate, when that is not everything.
   *
   *  `drawing_qa` runs four groups and the last two need a loaded model; when it will not open the
   *  engine returns CLEAN over the register alone and says so here. DECLARED AND RENDERED in the same
   *  change, deliberately: a field added to a response and read by nobody is the DEAD-FIELD class
   *  this document tracks, and adding one in the commit that corrects a reachability gate would be a
   *  poor joke. */
  coverage?: string | null;
}

/** The pre-flight issuance gate — PASS/HOLD verdict + deep-linked checklist. */
export interface PreflightGate {
  ready: boolean;
  verdict: string;
  overall_score: number | null;
  band: string | null;
  blocking: number;
  warnings: number;
  checks: PreflightCheck[];
  disclaimer: string;
}

/** DOCHEALTH-VACUOUS — document-control health, declared so the lists behind the percentages can be
 *  rendered. Named, not inline, per DEADFIELD-INLINE. */
export interface DocRenamed {
  id: string;
  /** What the uploader called it. */
  orig_name: string;
  /** What it is filed as — generated by the server to the information standard. */
  name: string;
}

export interface DocOrphan {
  id: string;
  name: string;
  folder: string;
}

export interface DocumentsHealth {
  total_files: number;
  by_cde_state: Record<string, number>;
  /** Over the FILED name, which the server generates — so it answers whether the auto-namer worked
   *  and is 100% by construction. `naming_basis` says so. */
  naming_compliance_pct: number | null;
  /** The number about the PROJECT: how many arrived already conforming, from the stored
   *  `orig_name`. */
  named_at_source_pct: number | null;
  renamed_on_intake: number;
  renamed: DocRenamed[];
  renamed_truncated: boolean;
  naming_basis: string;
  revision_control_pct: number | null;
  required_coverage_pct: number | null;
  /** The denominator, so the percentage can be checked rather than taken. */
  required_total: number;
  required_missing: string[];
  orphans: DocOrphan[];
  orphan_count: number;
  orphans_truncated: boolean;
  orphan_basis: string;
  superseded_kept: number;
  note: string;
}

/** CASCADE-DARK — the ISO 19650 information-requirement flow-down, declared so the FLOW can be
 *  rendered. `nodes` and `children` are the tree; the card was named "Requirement flow-down" and
 *  showed three numbers and a list of failures, because neither key was declared.
 *
 *  Named, not inline, per DEADFIELD-INLINE. */
export interface CascadeNode {
  id: string;
  ref: string | null;
  title: string | null;
  /** The requirement class, short: OIR / PIR / AIR / EIR / MIDP / TIDP / Other. */
  type: string;
  /** 0 is the top of the cascade. 9 is a type this engine does not place. */
  tier: number;
  state: string | null;
  /** As STORED — it may name a record that no longer exists, which is what separates a dangling
   *  reference from a requirement nobody has linked. */
  derives_from: string | null;
}

export interface CascadeBrief {
  id: string;
  ref: string | null;
  type: string;
  title: string | null;
}

/** A requirement whose `derives_from` names a record that is gone. Somebody DID link it and the
 *  link was silently undone, so the repair is re-pointing a broken reference rather than making a
 *  first link — which is why it cannot share a list with `orphans`. */
export interface CascadeDangling extends CascadeBrief {
  missing_parent: string;
}

export interface InfoRequirementsCascade {
  total: number;
  /** The requirements ISO 19650 says must trace up — everything below the top tier. `coverage_pct`
   *  is over THIS, never over `total`: a root is not a coverage failure, and counting one made a
   *  textbook three-tier cascade read 66.7% and a one-OIR project read 0.0% beside zero orphans. */
  expected: number;
  /** How many of `expected` resolve to a parent. Never larger than `expected` by construction. */
  linked: number;
  /** `null` when nothing is expected to trace up — not 0, which reads as a failure. */
  coverage_pct: number | null;
  coverage_basis: string;
  nodes: CascadeNode[];
  nodes_truncated: boolean;
  max_nodes: number;
  /** parent id → child ids, sorted. */
  children: Record<string, string[]>;
  /** The top of the cascade: organizational intent, legitimately unlinked. */
  roots: CascadeBrief[];
  /** Expected to trace up and never linked. */
  orphans: CascadeBrief[];
  orphan_count: number;
  dangling: CascadeDangling[];
  dangling_count: number;
  /** Links that point at an equal-or-lower tier — a flow-down running the wrong way. */
  misdirected: { id: string; ref: string | null; type: string; parent_type: string }[];
  note: string;
}

/** NAMING-UNREAD — the ISO 19650 / NCS naming audit, declared so the violations can be rendered.
 *
 *  Named rather than inline per DEADFIELD-INLINE: `apps/web/src/api/deadFieldTyped.test.ts` builds
 *  its population from exported interface declarations, so a response declared in a `this.json<{…}>`
 *  type argument is outside every dead-field audit in the tree. */
export interface NamingConventions {
  container: { pattern: string; separator: string; fields: string[]; note: string };
  sheet: { pattern: string; note: string };
}

/** One register row whose recorded name does not satisfy the convention. `ref` is what makes it
 *  findable; `name` is the string that was ruled on, which is NOT the title. */
export interface NamingViolation {
  ref: string;
  title: string;
  name: string;
  issues: string[];
}

/** One register row with no name recorded at all — outside `compliance_pct` in both directions.
 *  It carries no `issues`, because there is no name to have an issue with. */
export interface NamingUnnamed {
  ref: string;
  title: string;
}

/** `total` is the register. `named` is the rows that had a name to rule on. `compliance_pct` is
 *  over `named`, and `unnamed_count` is the gap — the two numbers only read honestly together. */
export interface NamingRegisterAudit {
  total: number;
  named: number;
  compliant: number;
  compliance_pct: number | null;
  violations: NamingViolation[];
  violations_count: number;
  violations_truncated: boolean;
  unnamed: NamingUnnamed[];
  unnamed_count: number;
  unnamed_truncated: boolean;
}

export interface NamingAudit {
  /** The basis the audit ruled against, carried BY the verdict. It used to be fetched from
   *  `/naming/conventions` on a second request the card could lose (`.catch(() => null)`) while
   *  still printing the percentages — so the convention was optional and the number was not. */
  conventions: NamingConventions;
  containers: NamingRegisterAudit;
  sheets: NamingRegisterAudit;
  /** The server's own cap on each bounded list, so the client names the bound it is subject to
   *  rather than hardcoding a second copy of 200. */
  max_violations: number;
}

/** One name checked on demand against the convention — the fix loop for a violation row.
 *  `fields` is what the parser READ, which is what teaches the convention; on a sheet ID it is the
 *  NCS parse (discipline code, sheet type, sequence) rather than the five container fields. */
export interface NamingCheck {
  name: string;
  kind: string;
  valid: boolean;
  fields: Record<string, string | number>;
  issues: string[];
}

/** The compact gate stamp an issuance record carries. */
export interface PreflightSummary {
  ready: boolean;
  verdict: string;
  overall_score: number | null;
  blocking: number;
  warnings: number;
  blocking_checks: string[];
}

/**
 * R26-VITALS — the six numbers the bottom strip renders.
 *
 * `value: null` is a first-class result meaning "this project has not got there yet", and `note`
 * says what it is waiting on. It must never be rendered as 0 — a zero float reads as "no slack" and
 * a zero IRR as "worthless", which are claims about a project, not about missing data.
 */
export interface Vital {
  value: number | string | null;
  unit: string;
  note?: string | null;
  band?: string | null;
}
export interface VitalsPayload {
  order: string[];
  [key: string]: Vital | string[] | undefined;
}

/**
 * R24-JOB-TRAY — one background job, exactly as `jobs.job_dict` returns it.
 *
 * The queue has existed server-side for a long while (`routers/jobs.py`: enqueue, poll, list,
 * artifact; seven registered kinds; crash recovery resets orphaned `running` rows). Until v0.3.779
 * **no client had ever called it** — `grep -rn "/jobs" apps/web/src` returned nothing. So the
 * findings that heavy work has "background work with foreground UI" and that COBie exports and
 * compiled sets block the user were never a missing engine; they were a missing path to one.
 *
 * `state` is the whole contract: `queued → running → done | error`. There is no cancel, because the
 * server has none — a tray that offers one would be lying about what it can do.
 */
export type JobState = "queued" | "running" | "done" | "error";

export interface Job {
  id: string;
  kind: string;
  project_id: string | null;
  state: JobState;
  params: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  error: string | null;
  actor: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

/**
 * R22-OPTION-OBJECT — a design option as ONE comparable record across the five axes.
 *
 * `axes` values are `null` when the axis is ABSENT, never 0. That distinction is the whole point of
 * the record: `option_score` once coerced a missing `cost_per_sf` to 0.0 and, on a lower-is-better
 * axis, scored it 100 — the best possible mark, awarded for having no data. Render an absent axis as
 * absent; do not fall back to `?? 0`, and do not sort on an axis without checking `axis_status`.
 *
 * There is no rank, score or recommendation here, deliberately — `option_score` owns ranking and
 * does it honestly. `comparable_count` below the option count means some massing is being evaluated
 * without its returns, and `incomparable` says which.
 */
export type OptionAxis = "geometry" | "unit_mix" | "cost" | "carbon" | "returns";
export type OptionAxisStatus = "present" | "absent";

export interface OptionRecord {
  id: string;
  name: string;
  state: string | null;
  axes: Record<OptionAxis, number | null>;
  axis_status: Record<OptionAxis, OptionAxisStatus>;
  /** How each engine got its number: declared / benchmark / derived / unlinked / unavailable. */
  carbon_basis: string | null;
  economics_basis: string | null;
  /**
   * OPTION-DISAGREE — the IRR somebody TYPED on this option, kept beside `axes.returns`.
   *
   * `null` when nothing was typed, which is the ordinary case for a linked scheme. It is never
   * promoted into `returns` and never overwritten by it: both exist so `returns_agree` can be
   * false, which is the state a basis label cannot express.
   */
  declared_returns: number | null;
  /**
   * `false` when the typed figure and the solved one disagree by more than the engine's 0.5pt
   * tolerance — the scheme is being quoted at a return its own deal does not solve to.
   * `null` when there is nothing to compare (no typed figure, or nothing derived).
   */
  returns_agree: boolean | null;
  /** Typed minus solved, in percentage points. Positive means the typed figure is the optimistic one. */
  returns_delta_pct: number | null;
  missing_axes: OptionAxis[];
  comparable: boolean;
  note: string;
}

export interface OptionRecordSet {
  options: OptionRecord[];
  option_count: number;
  /** Options comparable on ALL five axes. Below `option_count` is the number worth surfacing. */
  comparable_count: number;
  incomparable: { id: string; name: string; missing_axes: OptionAxis[] }[];
  axes: OptionAxis[];
  /**
   * OPTION-DISAGREE — schemes whose typed IRR their own proforma scenario does not solve to.
   *
   * `option_economics`'s header calls this *"the single most useful thing this module can
   * surface"*, and it was surfaced only on `/design/options/economics`, which has no caller
   * anywhere in this tree. Measured on two schemes sharing one scenario — one that typed nothing
   * and one that typed **45.0%** against a solved **32.16%**, 1,284 basis points apart — both
   * arrived as `returns: 32.16 · economics_basis: derived`, *byte-identical on the screen where a
   * scheme is chosen.*
   *
   * Derived from `options` server-side rather than copied from the economics payload, so the list
   * and the per-row flags cannot disagree.
   */
  declared_disagrees: { id: string; name: string; declared_returns: number | null;
    derived_returns: number | null; delta_pct: number | null }[];
  declared_disagrees_count: number;
  /** What `returns` is, and what `declared_returns` is for. The engine's own sentence. */
  returns_basis_note: string;
  project_id?: string;
  note: string;
}

/**
 * R39-VIEWER-OBS — one viewer model-load, as it goes over the wire.
 *
 * Defined here rather than in `viewer/loadTimings.ts` so there is exactly one definition: the
 * producer and the client method would otherwise hold structurally-identical copies that compile
 * happily while drifting apart, which is the read/write-symmetry failure this repo has been bitten
 * by before. The viewer module imports this and aliases it.
 */
export interface ViewerLoadTiming {
  modelId: string;
  bytes: number;
  bucket: string;
  /** `ok` | `invisible` (drawn into a zero-sized canvas) | `stalled` | `failed`. */
  outcome: string;
  fetchMs: number | null;
  parseMs: number | null;
  firstFrameMs: number | null;
  totalMs: number;
  canvasW: number | null;
  canvasH: number | null;
}

/**
 * The 3-part project manual (`GET /projects/{pid}/spec/manual`), in whichever classification system
 * the model uses — see `SpecManual.system`.
 *
 * `elements` is capped at **50 per section** server-side (`specmanual.py`) while `element_count` is
 * the true total. The two must be shown together or the shorter list reads as the whole set — and
 * "this element has no spec section" then gets asserted about elements past the cap, which is a
 * statement about the payload masquerading as one about the model. `viewer/specPane.ts` carries the
 * lookup that keeps them distinct.
 *
 * The field was SERVED from the day the endpoint shipped and simply undeclared here, so no caller
 * could reach it: the section-to-element link looked like unbuilt work for months.
 */
export interface SpecSection {
  code: string;
  title: string;
  element_count: number;
  part1_general: string;
  part2_products: string[];
  part3_execution: string[];
  elements: { guid: string | null; name: string; ifc_class: string }[];
}

export interface SpecDivision {
  division: string;
  title: string;
  sections: SpecSection[];
}

export interface SpecManual {
  /**
   * The classification system the manual was actually built for — resolved from the MODEL, not
   * assumed. The route's `system` query param overrides it.
   *
   * This used to be MasterFormat for every project, because `project_manual` defaulted to it and the
   * route passed nothing. Not one of this repository's 58 tracked IFC files declares MasterFormat
   * (57 Uniclass, 1 OmniClass), so the manual returned zero sections for every model the project
   * ships — and an empty manual is exactly what an *unclassified* model returns, so nothing looked
   * wrong. Read this field rather than assuming CSI: `division` is a CSI division number only when
   * `system` is MasterFormat or OmniClass; for Uniclass it is the table code (`Pr`, `Ss`, `EF`…).
   */
  system: string;
  section_count: number;
  division_count: number;
  note: string;
  divisions: SpecDivision[];
  /** Every system the model carries, and how many references each has — so a UI can offer the
   *  choice instead of guessing. Present since the system became resolvable. */
  available_systems: Record<string, number>;
}

/** A citation returned by the extractive document QA (`doc_text.answer`, `rfi_qa`).
 *
 * R31-CITE-HIGHLIGHT. The server has emitted seven fields since v0.3.877; the two panels that
 * render citations each declared their own inline `{ page, snippet }` and dropped the other five —
 * including `doc_id` and `openable`, the two the "make the citation a control" work depends on.
 * A response type narrower than the response is invisible from both ends: the server looks like it
 * is not sending the data, and the UI looks like it has nothing to render, so a shipped capability
 * reads as unbuilt. `citationContract.test.ts` now asserts this type against `doc_text.py`.
 *
 * `openable` is computed server-side (from `source_kind`) rather than re-derived per caller —
 * three callers deriving one predicate is three chances to disagree.
 */
export interface DocCitation {
  page: number;
  snippet?: string;
  doc?: string;
  doc_id?: string | null;
  section?: string | null;
  title?: string | null;
  /** True when a stored source document exists, so the citation can be opened. */
  openable?: boolean;
}

/**
 * The bid tab — a levelled `bid_package`.
 *
 * Lives here rather than inline in `client.ts` because that file is under an extraction ratchet
 * that only goes down, and a response type is a DTO. `non_responsive` is the half decided BEFORE
 * price: no addenda acknowledged means the bid is against superseded documents, no bid bond may
 * mean no contract, and neither has anything to do with being cheap.
 */
export interface BidLevelingDetail {
  package: string;
  vendors: string[];
  base_stats: { count: number; low?: number; high?: number; median?: number; average?: number;
    spread_pct?: number };
  outliers: string[];
  scope_rows: { item: string; example: string; included_by: string[]; excluded_by: string[];
    gap: boolean }[];
  gaps: { item: string; included_by: string[]; excluded_or_silent: string[] }[];
  recommendation: { apparent_low: string; base: number; is_outlier: boolean;
    missing_scope: string[]; responsiveness: string[]; note: string } | null;
  /** Bidders disqualified before price is compared at all. */
  non_responsive: { bidder: string; issues: string[] }[];
  bids: { bidder: string; ref?: string; base?: number; alternates: string[]; bond: boolean;
    responsiveness: string[]; qualifications: string[] }[];
  source: string;
  message?: string;
}

/**
 * R22-PRE-ACQ — the pre-acquisition go/no-go, as the readiness route returns it.
 *
 * Moved out of `client.ts` by the `test_file_sizes` extraction ratchet, which fired when
 * `entitlementReviewCycles` was added. The ratchet's stated purpose is to force the question "should
 * this live somewhere else?", and for a response DTO the answer is already written down: new DTOs go
 * in this file. So the pin was paid for by doing the thing it asks for rather than by raising it.
 */
export interface DiligenceReadiness {
  due_diligence: { total: number; cleared: number; flagged: number;
    by_category: Record<string, { total: number; cleared: number; flagged: number; open: number }>;
    high_risk: { ref: string; item: string; risk: string; category: string; state: string }[] };
  entitlements: { total: number; by_state: Record<string, number>; approved: number;
    pending: number; denied: number;
    expiring_within_180d: { ref: string; application: string; expires: string }[] };
  go: boolean;
}

/**
 * R22-ENTITLEMENT — review rounds split by whose court the time sat in.
 *
 * **`available: false` is a refusal, not an empty result**, and the counts are `null` rather than 0
 * in that case: "nobody has submitted" and "the agency was instantaneous" must not render alike.
 * `agency_share_pct` is `null` whenever either side has no closed leg — a share of an unknown total
 * is not a share — so a caller must not coerce it with `?? 0`. `rounds_open` counts rounds that are
 * NAMED but deliberately not scored: an open leg has no end date, and calling that zero days would
 * report a submission the agency has held for months as instantaneous.
 */
export interface ReviewCycles {
  available: boolean; status: string; reason?: string;
  rounds: number | null; rounds_closed: number | null; rounds_open: number | null;
  rounds_undated: number;
  open_detail: { round: number | null; held_by: string; since: string }[];
  days_with_agency: number | null; days_with_applicant: number | null;
  agency_share_pct: number | null;
  mean_agency_turnaround_days: number | null; mean_applicant_turnaround_days: number | null;
  total_comments: number | null; rounds_out_of_order: string[];
  /** Always "calendar" when available — a statutory review clock does not pause for a weekend. */
  days_basis: string | null; note?: string;
}

/** GET /projects/{id}/master-builder/brief — 8 protocol steps, optionally scoped for a home strip. */
export interface MasterBuilderStep {
  n: number; key: string; title: string; why: string; link: string; dest: string;
  status: "ready" | "partial" | "gap";
  findings: { label: string; detail: string }[]; gaps: string[];
}
export interface MasterBuilderBrief {
  project: string | null; jurisdiction: string | null; grounded_in_place: boolean;
  place_grounding: { code_family: string | null; hemisphere: string | null; climate_band: string | null;
    coordinates: { latitude: number; longitude: number } | null; hazards_to_verify: string[] };
  reframe_prompt: string; readiness_pct: number; ready_steps: number; gap_steps: number;
  step_count: number; steps: MasterBuilderStep[]; disclaimer: string; note: string;
  scope?: { workspace: string; persona: string; keys: string[] };
}

/** `GET /projects/{id}/pulse` — already mapped to what `buildPulse` consumes. */
export interface ProjectPulse {
  model?: { score?: number | null; issues?: number | null; blocking?: string | null } | null;
  cost?: { variancePct?: number | null; unpricedChanges?: number | null; exposurePct?: number | null } | null;
  schedule?: { floatDays?: number | null; atRisk?: string | null } | null;
  work?: { open?: number | null; mine?: number | null; overdue?: string[] | null } | null;
  deal?: {
    irrPct?: number | null; band?: [number, number] | null; staleSince?: string | null;
    reserveSuggestionFails?: boolean | null; nothingRenovated?: string | null;
  } | null;
}

/** `GET /schedule/make-ready` — READY-AGENT's forward constraint register. */
export interface MakeReady {
  window_days: number;
  ready: number;
  blocked: number;
  note: string;
  activities: {
    ref: string;
    name: string;
    start: string;
    trade: string | null;
    ready: boolean;
    /** Why it cannot start — each carries the EVIDENCE, not just a flag. */
    blockers: {
      kind: "predecessor" | "submittals";
      ref?: string;
      count?: number;
      evidence: string;
      refs?: string[];
    }[];
  }[];
}

/** `GET /entitlements/conditions` — an approval's conditions as tracked items, never auto-satisfied. */
export interface EntitlementConditions {
  project_id: string;
  entitlement_count?: number;
  /** Approved entitlements whose conditions field is EMPTY — reported as unrecorded, not clean. */
  unrecorded: string[];
  /** Entitlements NOT refused. `total_open`/`total_unparsed` are sums over rows whose refused
   *  members contribute zero, so they are totals over THIS count, not over `entitlement_count` —
   *  and the engine states the identity `live_count + refused.length === entitlement_count`.
   *  Undeclared until COND-REFUSED, which is why the card printed the totals with no denominator. */
  live_count?: number;
  /** DENIED entitlements, listed with their conditions rather than dropped: those conditions are
   *  what the agency would have required, and an appeal puts them back in play. The engine zeroes
   *  their counts so a refused row cannot read "3 open" — so a consumer that reads only the counts
   *  renders a refusal as **`0 open`**, the most reassuring row on the card. */
  refused?: { ref: string; workflow_state: string | null; condition_count: number }[];
  total_open?: number;
  total_unparsed?: number;
  note: string;
  entitlements: {
    entitlement_id: string;
    ref: string | null;
    workflow_state: string | null;
    /** `tracked` · `no_conditions` · `unrecorded` · `refused`.
     *
     *  **This comment listed three of the four until COND-REFUSED**, and `refused` was the missing
     *  one — so nothing branched on it and a denied approval rendered through the `tracked` path as
     *  `0 open`. *An enumeration in a doc comment is the only specification a `string` field has,
     *  and one short value reads exactly like a complete list.* */
    status: string;
    open_count: number;
    unparsed_count: number;
    discharged_count?: number;
    fully_discharged?: boolean;
    note: string;
    conditions: {
      seq: number;
      text: string;
      topic: string | null;
      quantities: { value: number; unit: string }[];
      /** `open` · `unparsed` · `discharged`. **Never set to discharged by the reader.** */
      status: string;
      note: string;
    }[];
  }[];
}

/** `GET /risk-digest` — the risk narrative WITH the drivers it was computed from. */
export interface RiskDigest {
  headline: string;
  risks: { level: string; text: string }[];
  source: string | null;
  ai_enabled: boolean;
  /** What the narrative rests on. `/ai/risk-summary` returns the prose without this. */
  drivers: {
    schedule: Record<string, number | string | null>;
    cost: Record<string, number | null>;
    top_alerts: { severity?: string; message?: string; text?: string }[];
  };
}

/** One `takeoff_scope` summary — the answer to *which drawing on the sheet is this on?*
 *
 *  Note there is no boolean "ok": `scoped` / `unscoped` / `ambiguous` / `unknown` are four outcomes
 *  and only the first may be priced. `unreadable_viewports` is carried deliberately — an `unscoped`
 *  trace means something different when a viewport rectangle could not be read, and a client that
 *  cannot see it would report "not on any drawing" when the truth is "we could not read the drawing".
 *
 *  Here rather than in `client.ts` because two mixins need it (`estimate` consumes the scope,
 *  `drawingSheets` produces the layout), and a type declared in `client.ts` would make the domain
 *  modules import back from the file they were extracted out of. */
export type TakeoffScope = {
  regions: { index: number; scope: "scoped" | "unscoped" | "ambiguous" | "unknown";
             viewport?: number | null; scale?: number | null; detail?: string }[];
  viewport_count: number;
  unreadable_viewports: number;
  scoped: number[]; unscoped: number[]; ambiguous: number[]; unknown: number[];
  priceable: number;
  all_scoped: boolean;
  note: string;
};

/** The `sheet_regions` payload `GET /drawings/sheet-regions` produces and `POST /takeoff/2d` consumes.
 *  Passed straight back through — no client reads inside it, so it is deliberately opaque. */
export type SheetLayout = { regions: unknown[]; [k: string]: unknown };

/** Optional sheet-scoping inputs for `takeoff2d`.
 *
 *  `pxPerPoint` is required for any scoping to happen at all: without it the server reports that
 *  NOTHING was checked, which is not the same as everything having passed. */
export type Takeoff2dScopeOpts = {
  layout?: SheetLayout;
  pxPerPoint?: number;
  annotations?: { id?: string; kind?: string; x?: number; y?: number; points?: [number, number][] }[];
};


/** Response of `GET /projects/{pid}/rfi/register`.
 *
 *  `voided_count` is a SUBSET of `closed_count`, not a third bucket beside it, and it is the
 *  population `cost_impacted_count` / `schedule_impacted_count` / `avg_response_days` exclude: a
 *  withdrawn RFI is a question the team retracted, so it carries no exposure and never received a
 *  response. `open_count + closed_count === rfi_count`. */
export interface RfiRegister {
  rfi_count: number; open_count: number; closed_count: number; overdue_count: number;
  cost_impacted_count: number; schedule_impacted_count: number; avg_response_days: number | null;
  voided_count: number; withdrawn_excluded: string[];
  ball_in_court: Record<string, number>; by_state: Record<string, number>;
  by_discipline: Record<string, number>; by_priority: Record<string, number>;
  rows: Record<string, unknown>[];
}

/** Response of `GET /projects/{pid}/specs/submittal-log`.
 *
 *  `enforced_spec_count + withdrawn_excluded.length === spec_count`, and every total is taken over
 *  the enforced sections only — a VOID section requires nothing and can be missing nothing, though
 *  it stays in `rows` so the log reads as a section somebody withdrew rather than one nobody wrote. */
export interface SpecSubmittalLog {
  spec_count: number; enforced_spec_count: number;
  withdrawn_excluded: { ref: string; section_number: string; title: string;
    would_require: number }[];
  required_total: number; logged_total: number; missing_total: number;
  coverage_pct: number | null;
  by_type: Record<string, number>; by_division: Record<string, number>;
  rows: Record<string, unknown>[];
}

/** Response of `GET /projects/{pid}/prequal/scores`.
 *
 *  `pool_count + not_in_pool.length === count`. `high_risk` counts among the POOL, so a sub the
 *  team has already rejected cannot inflate the project's risk headline; rejected subs stay listed
 *  in `subs` with their score intact. */
export interface PrequalScores {
  subs: { company?: string; trade?: string; ref?: string; score: number; risk_band: string;
    factors: { factor: string; points: number; of: number; note: string }[]; flags: string[];
    workflow_state: string | null; in_pool: boolean }[];
  count: number; pool_count: number; high_risk: number;
  not_in_pool: { company?: string; ref?: string; workflow_state: string | null }[];
}

/** Response of `GET /projects/{pid}/spine/traceability`.
 *
 *  `spec_count` is every section on the job; `coverage.specs` is the enforced population the
 *  percentages are taken over, so `spec_count === coverage.specs + withdrawn_excluded.length`. A
 *  withdrawn section is not an unpackaged one — it is not in the chain at all. */
export interface SpineTraceability {
  disciplines: { discipline: string; code: string | null; sheets: number; specs: number;
    packages: number; cost_codes: number; budget: number }[];
  coverage: { specs: number; bid_packages: number; cost_codes: number; sheets: number;
    specs_packaged_pct: number | null; packages_costed_pct: number | null;
    sheets_specced_pct: number | null; spec_to_budget_pct: number | null };
  spec_count: number;
  withdrawn_excluded: { ref: string; section: string; title: string }[];
  /** The three lists are PAGES (100 each); `counts` is the population each was taken from. The
   *  `*_pct` values above were always computed over the full lists, so a screen summing the array
   *  lengths contradicted the percentages printed beside them. */
  gaps: { specs_without_bid_package: { ref: string; section: string; title: string }[];
    bid_packages_without_cost_code: { ref: string; name: string }[];
    sheets_without_spec: { ref: string; sheet: string }[];
    counts: { specs_without_bid_package: number; bid_packages_without_cost_code: number;
      sheets_without_spec: number; total: number } };
  chain_count: number;
  chain: { spec: string; section: string; title: string; discipline: string | null;
    bid_package: string | null; bid_package_name: string | null; cost_code: string | null;
    cost_code_value: string | null; linked: boolean }[];
  note: string;
}

/** A family type row (W10-1 type browser) — placeable IfcTypeProduct with its occurrence count. */
export interface TypeRow {
  guid: string; name: string; ifc_class: string; predefined: string | null;
  has_geometry: boolean; occurrence_count: number;
}
/** A named set of elements (W10-3) — IfcGroup with its member count. */
export interface GroupRow { guid: string; name: string; kind: string; members: number; }
/** A part-of whole (W10-3) — IfcElementAssembly with its part count. */
export interface AssemblyRow { guid: string; name: string; predefined: string | null; parts: number; }
/** Full type inspector (W10-1) — dims, type Psets, material layers, and placed occurrences. */
export interface TypeDetail {
  guid: string; name: string; ifc_class: string; predefined: string | null;
  dims: [number, number, number] | null; has_geometry: boolean;
  psets: Record<string, Record<string, unknown>>;
  materials: { material: string | null; thickness: number | null }[];
  occurrence_count: number;
  occurrences: { guid: string; name: string; ifc_class: string }[];
}

/** The development budget: author-editable lines plus the server-computed category rollup.
 *  Moved here from `client.ts` by SCALE-SEAM (84), when `withProforma` took the dev-budget
 *  methods: a type used by a mixin cannot live in the class that mixin is a base of. */
export interface DevBudgetLine {
  category: "acquisition" | "hard" | "soft";
  description: string; unit_cost: number; quantity: number; cost_code?: string | null;
}
export interface DevBudgetCategory {
  subtotal: number; contingency: number; contingency_pct: number; total: number;
  lines: { description: string; unit_cost: number; quantity: number; total: number; cost_code?: string | null }[];
}
export interface DevBudgetSummary {
  categories: Record<string, DevBudgetCategory>;
  grand_total: number; hard_pct: number; soft_pct: number; line_count: number;
}
export interface DevBudgetResponse {
  budget: { lines: DevBudgetLine[]; contingency: Record<string, number> };
  summary: DevBudgetSummary;
  /** Content-derived revision of `budget`. Echo it back on the next save so the server can refuse a
   *  write built from a screen that a GMP/model sync has since overwritten. Optional on the type
   *  because an older server does not send it; the client then saves as it always did. */
  rev?: string;
}

/** Test-fit schemes and the material palette, moved here from `client.ts` by SCALE-SEAM (87)
 *  when `withEntitlements` took test fit and `withElements` took the palette: a type used by a
 *  mixin cannot live in the class that mixin is a base of. */
export interface OptScheme {
  name: string; mix_preset: string; parking_ratio: number; total_units: number;
  efficiency: number; total_nsf: number; parking_stalls: number; yield_on_cost: number;
  plate_d?: number; daylight_efficiency?: number; core_efficiency?: number;
  daylight_limited?: boolean; dev_spread_bps?: number;
}

export interface DepthPoint {
  plate_d: number; yield_on_cost: number; daylight_efficiency: number;
  core_efficiency: number; total_units: number; dev_spread_bps: number;
}

export interface MaterialEntry {
  name: string; category: string; color: [number, number, number]; transparency: number;
}

export interface MaterialPaletteResult {
  default: Record<string, MaterialEntry>;
  overrides: Record<string, MaterialEntry>;
  effective: Record<string, MaterialEntry>;
}

export interface EgressResult {
  compliant: boolean; flags: string[]; max_travel_m: number; limit_m: number;
  occupant_load_per_floor: number; min_exits_required: number;
  exit_separation_m: number; required_separation_m: number;
}

/** What a mixin needs from `withAuthoring` when it calls `editIfc` without defining it.
 *
 *  SCALE-SEAM (92) discovered why 24 edit recipes had sat in `client.ts` through eleven slices:
 *  `editIfc` is declared on the `Authoring` mixin rather than on `HttpCore`, so a mixin typed
 *  `Ctor<HttpCore>` cannot see it and the extraction does not compile, with nothing saying why.
 *  Any mixin declaring this as its base requirement must be composed OUTSIDE `withAuthoring`.
 *
 *  **It lives here, shared, rather than being redeclared per mixin.** (92) wrote it inline in
 *  `annotate.ts`; (93) needed the same shape in `mep.ts`, and two hand-copied signatures are exactly
 *  the drift the #409 review had to check for by hand — a copy subtly WIDER than the real `editIfc`
 *  typechecks at the mixin and still breaks at a call site. One definition cannot drift from itself.
 *
 *  *This replaces the follow-up (92) recommended, which was to move `editIfc` down into `HttpCore`.
 *  That was a forecast, and (93) tested it: `httpCore.ts` says it owns "the base URL, the bearer
 *  token, and the low-level fetch helpers", keeping "transport concerns separate from the endpoint
 *  surface", and every method on it is transport. `editIfc` is a domain endpoint — POST
 *  `/projects/{pid}/edit`. Moving it there would contradict that file's stated purpose and the very
 *  layering SCALE-SEAM exists to establish.* */
export type NeedsEditIfc = HttpCore & {
  editIfc(pid: string, recipe: string, params: Record<string, unknown>, publish?: boolean,
          wantGuid?: string): Promise<{ recipe: string; changed: number | string; published: unknown }>;
};

/**
 * R23-RECIPE-ARTIFACT — one entry in a project's edit-recipe log.
 *
 * The log is the only place in this product that keeps an edit's **inputs**: the audit log records
 * an edit's outputs and the undo stack records file paths, so before it existed no replay, diff or
 * provenance trail was possible. Declared here rather than inline on the mixin because both the
 * mixin and `viewer/tools/recipeLogTool.ts` read the shape, and `api/noRespelledShapes.test.ts`
 * reds a second declaration of the same name — one definition cannot drift from itself.
 */
export interface RecipeLogEntry {
  recipe: string;
  /** The recipe's arguments. A value replaced by `{ __elided__: true, … }` was too large to store
   *  (or its key looked like a credential), which is what `params_elided` reports. */
  params: Record<string, unknown>;
  /** Any value elided ⇒ this entry **cannot be replayed faithfully**, and `replay-plan` refuses it
   *  by name rather than calling the recipe with a descriptor that resembles the argument. */
  params_elided: boolean;
  actor: string | null;
  at: string | null;
  /** Basenames, not paths — the log is exported, and a server filesystem layout is not something to
   *  hand out. */
  source_in: string | null;
  source_out: string | null;
  outputs?: unknown;
  /** Present when the edit arrived as one step of a `/edit/batch`. */
  batch?: string;
}

/** `GET /projects/{pid}/recipes/log` — newest first, and a PAGE: `returned` is not `total`. */
export interface RecipeLogPage {
  version: number;
  total: number;
  returned: number;
  offset: number;
  entries: RecipeLogEntry[];
  /** Distinct recipe names across the WHOLE log, for narrowing — not just this page. */
  recipes: string[];
  elided: number;
  bounded_at: number;
  /** The engine's own ring warning, or null. Render it verbatim: it is the one sentence that says
   *  history has been dropped. */
  note: string | null;
}

/**
 * `GET /projects/{pid}/recipes/export` — the whole log, OLDEST first, as the provenance artifact.
 *
 * `replayable` and `replay_coverage` are two different claims and both are needed. The first is
 * about the entries the log HOLDS; the second says whether it holds all of them, because the log is
 * a ring bounded at `bounded_at`. Reading the boolean alone is the CLASH-TRUNC defect — a guard is
 * only as sound as the evidence it is handed — and `services/api/test_verdict_coverage.py` is the
 * gate that enforces a consumer reading the coverage.
 */
export interface RecipeLogExport {
  version: number;
  project: string;
  order: "oldest_first";
  count: number;
  entries: RecipeLogEntry[];
  elided: number;
  replayable: boolean;
  replay_coverage: {
    entries: number;
    elided: number;
    replayable_entries: number;
    /** Entries the ring has dropped, counted since the counter existed. */
    dropped: number;
    /** `unknown` is a real third state, not a default: a log written before the drop counter cannot
     *  distinguish "exactly `bounded_at` edits, none lost" from "that many kept, an unknown number
     *  dropped", and folding it into either answer would be a guess. */
    history: "complete" | "truncated" | "unknown";
    reason: string;
  };
  bounded_at: number;
}

/** `GET /projects/{pid}/recipes/diff` — two entries of the SAME recipe, compared field by field.
 *  `comparable: false` carries the engine's reason; everything after it is absent in that case. */
export interface RecipeDiff {
  comparable: boolean;
  reason?: string;
  recipe?: string;
  changed?: { param: string; before: unknown; after: unknown }[];
  unchanged?: string[];
  identical?: boolean;
  elided?: boolean;
  /** Why a diff over elided parameters means less than it looks: a descriptor compares by hash, so
   *  an unchanged one means the value was identical and a changed one only means it differed. */
  elided_warning?: string | null;
}

/** `POST /projects/{pid}/recipes/replay-plan` — a PLAN, not an execution. Apply through
 *  `POST /projects/{pid}/edit/batch`, which is what `note` says and why this carries no result. */
export interface RecipeReplayPlan {
  steps: { recipe: string; params: Record<string, unknown> }[];
  count: number;
  note: string;
}

/** One section↔detail cross-reference. A RESOLVED edge and a DANGLING one are the same shape; the
 *  `reason` is present only on the dangling ones, and it is the field that decides what to do. */
export interface DetailRefEdge {
  from_sheet: string;
  to_sheet: string;
  detail: string;
  /** `detail/sheet`, the form a callout is written in on a drawing. */
  label: string;
  /** `sheet_not_in_set` — a typo, or a sheet never issued. `detail_not_on_sheet` — almost always a
   *  renumber that was not propagated, which is why the engine splits them: the fix differs. */
  reason?: "sheet_not_in_set" | "detail_not_on_sheet";
  /** The detail numbers that ARE on the target sheet — only on `detail_not_on_sheet`, and the
   *  shortest route to the right number. Capped at 20 by the engine. */
  available?: string[];
}

/** A detail nothing points at. Not an error on its own — but a detail nobody can reach is a detail
 *  nobody will look at, and in an issued set that is usually a deleted callout. */
export interface DetailRefOrphan {
  sheet: string;
  detail: string;
  title: string;
  scale: string;
}

/** A callout whose text could not be parsed as a reference at all. */
export interface DetailRefUnparseable {
  from_sheet: string;
  text: string;
}

/**
 * `GET /projects/{pid}/drawing-set/references` — the cross-reference graph of an issued set.
 *
 * `navigable` is `assessed and not dangling and not orphans and not unparseable`, and **`assessed`
 * leads deliberately**: NEGATED-VERDICT found this verdict reporting `True` on a register with no
 * references at all, with `test_detail_refs.py` asserting exactly that beside the word *"vacuously"*.
 * A reader asking "is my set navigable?" was told yes by a set that had never been checked. So
 * `assessed` is the declared coverage (`# COVERAGE: assessed` at the engine) and a consumer that
 * renders the verdict without it is reported by `services/api/test_verdict_coverage.py`.
 */
export interface DetailRefGraph {
  sheet_count: number;
  detail_count: number;
  /** Resolved + dangling. Not `edges.length` — that is the resolved half only. */
  reference_count: number;
  resolved: number;
  edges: DetailRefEdge[];
  dangling: DetailRefEdge[];
  orphans: DetailRefOrphan[];
  unparseable: DetailRefUnparseable[];
  /** Was there anything to rule on? False means UNCHECKED, which is not the same as clean. */
  assessed: boolean;
  navigable: boolean;
  /** The engine's own sentence for why nothing could be assessed. Render it verbatim. */
  unassessed_reason: string | null;
}

/** One row of the `design_standard` register: a keyword a firm standardises on, and its status. */
export interface DesignStandardItem {
  name: string;
  category: string;
  /** `approved` · `preferred` · `prohibited`. A row with any other status is declared and inert —
   *  the engine buckets only these three, so the audit never sees it. */
  status: string;
  discipline: string;
  /** The keyword matched against an element's type name, material and material-ish psets. **A row
   *  with no keyword cannot match anything**, which is why the engine filters prohibited rows on it
   *  and why the counts below can be 0 with rules declared. */
  match_keyword: string;
  spec_reference: string;
}

/** `GET /projects/{pid}/design/standards` — the ruleset as declared, before any model. */
export interface DesignStandardRuleset {
  count: number;
  items: DesignStandardItem[];
  /** Keyed by the three statuses the engine buckets. */
  by_status: Record<string, DesignStandardItem[]>;
  note?: string;
}

/** One flagged element. `issue` is the engine's own sentence — it names the standard that fired. */
export interface DesignStandardViolation {
  guid: string;
  type: string;
  issue: string;
}

/**
 * What the counts do NOT say. Supplied by the engine rather than reconstructed per screen, because
 * the engine is the only place that knows both the cap and the total.
 */
export interface DesignStandardCoverage {
  /** `prohibited_hits + unapproved` — the complete total, NOT `violations.length`. The loop stops
   *  appending unapproved rows at `cap` while still counting them, so the list is short by design. */
  flagged: number;
  listed: number;
  truncated: boolean;
  cap: number;
  /** Approved + preferred rows carrying a match keyword. **At 0, `unapproved` counts nothing** —
   *  which is a different answer from "every element matched something approved". */
  approved_declared: number;
  /** Prohibited rows carrying a match keyword. At 0, `prohibited_hits` counts nothing. */
  prohibited_declared: number;
  reason: string;
}

/**
 * `GET /projects/{pid}/design/standards/check` — the model audited against the ruleset.
 *
 * `model_scored: false` is the state a consumer must not render as a pass: the response then carries
 * `prohibited_hits: 0` and `unapproved: 0` beside the ruleset, two zeros that look exactly like a
 * clean audit on a project with no model loaded.
 */
export interface DesignStandardCheck {
  model_scored: boolean;
  elements: number;
  prohibited_hits: number;
  unapproved: number;
  violations: DesignStandardViolation[];
  ruleset: DesignStandardRuleset;
  coverage: DesignStandardCoverage;
  note: string;
}

/**
 * `GET /projects/{pid}/cv-progress/status` — CV-BRIDGE-DARK.
 *
 * The site-photo progress bridge is feature-flagged and the platform never runs a vision model
 * itself, so this route answers two operator questions and nothing else: *is it enabled*, and
 * *what contract does my vision vendor implement*. Its two siblings — `…/ingest` and
 * `…/ingest-batch` — are INBOUND machine doors with no browser caller by design, which is why
 * only this one gains a client method.
 */
export interface CvBridgeStatus {
  feature: string;
  enabled: boolean;
  note: string;
  /** One estimate's fields, as the engine describes them: `{field: meaning}`. */
  contract: Record<string, string>;
  /** The sweep's envelope, same shape. */
  batch_contract: Record<string, string>;
  reference_adapter: string;
}


/**
 * `GET /projects/{pid}/compliance/expiring` and `.../warranties/expiring` — EXPIRY-UNDATED.
 *
 * What the window did NOT look at. The counts RECONCILE to the population
 * (`considered + missing_date + unreadable_date + skipped === population`), which is what makes
 * them checkable rather than just more numbers: a reader who finds an empty `expiring` list can
 * tell "nothing is lapsing" from "nothing was looked at".
 *
 * `missing_date` and `unreadable_date` stay separate because they ask different things of the
 * reader — a blank field needs somebody to find the certificate, an unreadable one needs somebody
 * to retype a date they believe they already entered.
 */
export interface ExpiryCoverage {
  population: number;
  considered: number;
  missing_date: number;
  unreadable_date: number;
  unevaluated: number;
  /** Present only where the route excludes records for a reason of its own (a closed permit). */
  skipped?: number;
  skipped_reason?: string;
  reason: string;
}


/** One party in the stakeholder register, as the grid reports it. */
export interface StakeholderBrief {
  ref?: string;
  name?: string;
  organization?: string;
  category?: string;
  stance?: string;
  /** `null` when the register field is blank — which is why `unassessed` exists. */
  power: string | null;
  interest: string | null;
}

export interface StakeholderQuadrant {
  label: string;
  advice: string;
  count: number;
  stakeholders: StakeholderBrief[];
}

/**
 * `GET /projects/{pid}/stakeholders/analysis` — STAKEHOLDER-MEDIUM.
 *
 * The grid is a 2×2 and the register's `power` / `interest` are THREE-option selects, so `Medium`
 * sits on the low side of both axes. `grid` states that split and the distribution under it, so a
 * screen can say "12 of 15 are Medium" rather than presenting a wall of "Monitor" as a finding.
 */
export interface StakeholderGrid {
  high_level: string;
  levels: string[];
  by_level: { power: Record<string, number>; interest: Record<string, number> };
  /** Values outside the register's options, per axis — blank counts here too. */
  unrecorded: { power: number; interest: number };
  unassessed: number;
  reason: string;
}

export interface StakeholderAnalysis {
  total: number;
  assessed: number;
  /** Four Mendelow quadrants plus `unassessed`, which is NOT one of them. */
  quadrants: Record<string, StakeholderQuadrant>;
  stance: Record<string, number>;
  supporter_pct: number | null;
  by_category: Record<string, number>;
  /** Every Blocker, at any power level. */
  blockers: StakeholderBrief[];
  /** The high-power subset of `blockers` — a subset, not a substitute. */
  high_power_blockers: StakeholderBrief[];
  grid: StakeholderGrid;
  note: string;
}


/**
 * One activity's standing as of a data date — `POST /projects/{pid}/schedule/status`.
 *
 * EVERY key is present on EVERY row whatever branch produced it, filled with `null` where it does
 * not apply. That uniformity is the server's `_ROW_KEYS` contract and it was briefly untrue:
 * `future_actual_ignored` was missing from the blank branch, so reading it raised server-side.
 * ROWKEY-SUPERSET closed that, which is why this type can be non-optional here.
 */
export interface ScheduleStatusRow {
  ref: string;
  state: "complete" | "in_progress" | "not_started" | "unknown";
  detail: string;
  planned_start: string | null;
  planned_finish: string | null;
  actual_start: string | null;
  actual_finish: string | null;
  /** P6's Expected Finish — entered by the crew, so a CLAIM rather than a measurement. */
  expected_finish: string | null;
  /** Should have begun by the data date and has not. Only meaningful for unstarted work. */
  late_to_start: boolean;
  days_late_to_start: number | null;
  /** Past its planned finish and NOT complete. An activity that finished late is not overdue. */
  overdue: boolean;
  days_overdue: number | null;
  /** What already happened. Only a finished activity has one. */
  actual_slip_days: number | null;
  /** The crew's claim. Reported apart from `actual_slip_days` and never added to it. */
  forecast_slip_days: number | null;
  /** An actual date later than the data date was disregarded — stated, not silent. */
  future_actual_ignored: boolean;
}

export interface ScheduleStatusReport {
  /** `null` exactly when `checked` is false. */
  data_date: string | null;
  activities: ScheduleStatusRow[];
  counts: { complete: number; in_progress: number; not_started: number; unknown: number };
  late_to_start: string[];
  overdue: string[];
  forecast_slipping: string[];
  /**
   * False when no data date was supplied, and then NOTHING was assessed — not "nothing is late".
   * A consumer that renders a clean verdict on `checked: false` prints a page of green over a
   * schedule nobody measured.
   */
  checked: boolean;
  note: string;
}

/**
 * CX-CELL-FLAT — one cell of the commissioning system × phase wall chart.
 *
 * `pass` + `fail` + `conditional` + `no_result` **partition** `total`, which
 * `services/api/test_cx.py` asserts per cell. Before this item the cell carried only `pass` and
 * `fail`, so on ten Functional tests coming back five Conditional, two Pass, one Fail and two with
 * nothing recorded, seven of the ten were in no bucket at all.
 *
 * `tested` and `accepted` are the two halves of the workflow and NOT the same question: `tested` is
 * the contractor's transition, `accepted` is the Owner's. A cell at `0 accepted` over `0 tested` has
 * not been started; one at `0 accepted` over `10 tested` is waiting on an owner signature. The grid
 * rendered both as `0/10`.
 */
export interface CxCell {
  total: number;
  /** Contractor's half — workflow_state is `tested` or `accepted`. */
  tested: number;
  /** Owner's half. `complete_pct` is computed from this, not from `tested`. */
  accepted: number;
  pass: number;
  fail: number;
  /** Accepted with deficiencies — the state that generates the punch work. */
  conditional: number;
  /** No result recorded, or a value outside the declared three. Never read as a pass. */
  no_result: number;
}

export interface CxMatrixRow {
  system: string;
  /** asset_register records carrying this system name. Zero is normal for a system with tests only. */
  assets: number;
  tests: number;
  tested: number;
  accepted: number;
  conditional: number;
  failed: number;
  /** Owner acceptance over every test on the row, including any under an `extra_phases` column. */
  complete_pct: number;
  /** Keyed by every entry of the response's `phases`; `null` where the system has no test in it. */
  phases: Record<string, CxCell | null>;
}

export interface CxMatrix {
  systems: CxMatrixRow[];
  /** The five declared phases plus `extra_phases`, so every counted test has a column. */
  phases: string[];
  /**
   * Phases found in the data that are not among the five — `(unspecified)` for a test with no
   * `test_type`, plus any free-form value. `module_schema.validate_record` treats select options as
   * suggestions rather than a closed enum, so both are ordinary stored data, and a grid built on the
   * five being exhaustive counted them in its row totals and showed them in no column.
   */
  extra_phases: string[];
  system_count: number;
  note: string;
  /** Why an extra column can appear, and why an unreadable `result` is not a pass. */
  test_result_basis: string;
}

/** CMMS-TRUNC — the maintenance KPI payload, declared once rather than spelled inline.
 *
 *  The counts are exact SQL counts over the whole work-order register. `pm_compliance_pct` and
 *  `mttr_days` compare one field to another, which no field-to-value filter can express, so the
 *  engine scans the MOST RECENT rows and reports what it covered. A screen that prints either
 *  metric without its coverage is the defect this shape was named for — see `cmms.py`'s header.
 *
 *  Named rather than inline because an inline response type is outside every audit built on these
 *  declarations (`deadFieldTyped`, `noRespelledShapes`): the fields exist, and nothing can tell
 *  whether anybody reads them. */
export interface CmmsKpis {
  total: number;
  open: number;
  completed: number;
  overdue: number;
  open_by_priority: Record<string, number>;
  by_type: Record<string, number>;
  pm_compliance_pct: number | null;
  mttr_days: number | null;
  /** How many completed preventive work orders `pm_compliance_pct` was measured over. */
  pm_scanned: number;
  /** How many completed corrective/emergency work orders `mttr_days` was measured over. */
  mttr_scanned: number;
  /** True when a scan hit its bound, so both metrics describe a recent window, not the lifetime. */
  scan_truncated: boolean;
}

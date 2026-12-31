"""Which server routes has no client ever called? — a RATCHET, and an honest one.

Seven of eleven engines once shipped with no route at all; `test_reachable.py` closed that by asking
whether a *module* is reachable from a route. **Nothing asked whether a route is reachable from the
product.** Three sibling proforma endpoints — `renovation`, `rollover`, `income-basis` — are built,
tested, and have no client caller; `test_reachable` passes on all three, correctly, because the route
exists. That is the hole this fills.

WHAT THIS IS NOT
    The obvious version — "every server route must be referenced in apps/web/src" — was measured and
    **rejected**: it flags **362 of 894 paths (40%)**, which is not a gap list, it is proof the
    predicate is wrong. Two independent reasons, both evidenced rather than assumed:

    1. **Much of the API is deliberately not for our client.** `/bcf/2.1/*` and `/bcf/3.0/*` are the
       external BIM-tool surface — round-tripping with other tools is a product non-negotiable, not
       an oversight. `/auth/oauth/{provider}/callback` is a browser redirect; `/attachments/{aid}/
       download` is an href. 97 route groups are entirely uncalled because they are *surfaces*.
    2. **Literal matching is unsound for this client**, which builds URLs from template literals with
       placeholders mid-path: `/projects/${pid}/modules/${key}/${rid}/distribution`. Control:
       `modules/attachments` has ZERO literal hits and is obviously used. A gate on contiguous
       literals reports phantom gaps by construction.

THE RULE HERE
    Flag a route only when the **last static segment of its path appears nowhere** in the web source,
    and only when that segment is distinctive (>= 5 chars). That is 54 of 894 — reviewable, and it
    needs no exemption list, which is the signal the population is right.

**THE KNOWN FALSE NEGATIVE, STATED SO NOBODY OVER-TRUSTS A GREEN RUN.** This rule does **not** catch
`/projects/{pid}/proforma/renovation` — the route that started the whole investigation. The word
"renovation" appears in `viewer/app.ts` in unrelated IEBC scope-of-work prose, so a segment match
sees it as referenced. Any route whose distinctive segment coincides with unrelated text is invisible
here. **Widening the predicate to catch it is how you get back to 40% noise** — the narrow rule plus
this stated blind spot beats a wide rule with an exemption list.

It also cannot see **indirection**: `execute_ifc_code` is reachable only via `editIfc` -> the
edit-recipe registry in `edit.py`, which no reference match can follow.

WHAT A PASS MEANS
    Only that no NEW unreachable route arrived. It does **not** mean the 54 below are fine — they are
    frozen because they exist, not because they were judged acceptable. Same contract as
    `test_protected_prefix_coverage`: a ratchet records "this was looked at", never "this is safe".

Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_route_reachability.py
"""
import ast
import collections
import functools
import os
import pathlib
import re
import sys

sys.path.insert(0, "src")

os.environ["DATABASE_URL"] = "sqlite:///./_route_reach.db"
os.environ.setdefault("STORAGE_DIR", "./_route_reach_store")

import web_source as _web_source_mod  # noqa: E402
from aec_api.main import app  # noqa: E402
from web_source import _WEB as _WEB_SRC  # noqa: E402
from web_source import VENDORED, _web_source, strip_comments, web_files  # noqa: E402

_ws_glob = _web_source_mod.glob

FAILED: list[str] = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + str(detail)) if detail and not ok else ''}")
    if not ok:
        FAILED.append(label)


#: Minimum length for a path segment to count as distinctive. Shorter ones ("id", "pdf", "new") occur
#: in unrelated text constantly and would make the rule noise.
#:
#: **WHAT THIS COSTS, measured 2026-08-20: 113 routes are never assessed at all** — a limit stated
#: without its size reads as a minor caveat, and this one is 12% of the surface. `/schedule/eot` is
#: in it (leaf `eot`), and a direct grep confirms **no client code references any EOT endpoint** —
#: so that whole R40-EOT surface is dark and this gate structurally cannot say so.
#:
#: **A longer needle was tried and rejected, with numbers.** Matching the last TWO static segments
#: ("prefab/kits") would cover short leaves — and flags **50** of the 113 as dark, almost all false:
#: the client builds URLs as template literals, `` `/projects/${pid}/ask` ``, so "projects/ask"
#: never appears contiguously. The `${pid}` interpolation is precisely why the leaf alone is the
#: only part that survives, and why this rule cannot be sharpened by lengthening the needle.
#:
#: Of the 113, exactly two were genuinely uncalled: "/projects/{pid}/prefab/kits" and its "/{rid}"
#: sibling. **Both have callers as of 2026-09-11** — the prefab-kit register was built, and the pair
#: went with the `/freeze` route that WAS assessable and was frozen here as dark.
#:
#: *That is the argument for writing a measurement down even where the rule cannot enforce it.* These
#: two could never fail this gate and never will; what made them fixable is that somebody had counted
#: them, in prose, next to the reason the count could not become a check. The names stay in plain
#: quotes rather than backticks because they are routes, not tracked files — `test_claude_md_gates.py`
#: reads backticks as a citation.
#:
#: **The 113 are otherwise still unmeasured**, and re-deriving them is the honest next action for this
#: limit rather than trusting the two-year-old sentence above.
MIN_SEGMENT = 5

#: Frozen: routes whose last static segment appears nowhere in the web source, as of 2026-08-06.
#: **Not an allowlist of acceptable routes** — a record of what existed when the gate was written, so
#: the NEXT one cannot arrive unnoticed. Shrinking this set is always allowed and never fails.
KNOWN_UNCALLED: set[str] = {
    #: PIN-ONE-CALL, added 2026-09-13. `/module-pins` is the NARROWER half of the pin population and
    #: `/pins/all` is its asserted superset (`test_pin_anchor.py`). The viewer's overlay was its only
    #: caller anywhere in `apps/web`; collapsing the overlay to one request left it with none, and
    #: `api.modulePins()` was deleted rather than kept as a client method nothing calls.
    #: The ROUTE is kept: it is a public API surface with its own server tests and it is in
    #: `build_demo_data.py`'s smoke list, so deleting it is a separate decision from collapsing a
    #: client, not a rider on it.
    #: Expiry condition: delete this entry AND the route together, the next time the public API
    #: surface is revised. It is parked work with a name, not a permanent exemption.
    #:
    #: **Worth recording beside it: this gate vouched for `/pins/all` while nothing called it.**
    #: Measured both ways — on `origin/main` the uncalled set has 56 entries and `/pins/all` is not
    #: among them, yet a grep of `apps/web` finds no reference to it at all. Its leaf is the single
    #: common word `all`, and `leaf_is_called` is the rule this file's own comments already call a
    #: standing cost ("a shared leaf decides nothing"; "an English word containing a route leaf,
    #: which no naming convention prevents"). So the dark route was not missed for want of a gate —
    #: it was actively vouched for by one. *A false negative in a reachability gate is worse than no
    #: gate, because the question looks asked.* PIN-ONE-CALL corrects it in both directions at once:
    #: `/pins/all` becomes genuinely called, `/module-pins` genuinely uncalled.
    "/projects/{pid}/module-pins",
    #: CLOUD-SSO, added 2026-08-24. `/auth/cloud/callback` has no web caller and **must not have
    #: one**: it is the OAuth redirect target. massing.cloud sends the user's browser here with the
    #: authorization code after they sign in on the site, so the caller is the *broker*, not this
    #: app. `/auth/cloud/login` — the route the app does navigate to — has a caller
    #: (`cloudLoginUrl` in `apps/web/src/api/cloud.ts`), which is the pair that proves the flow is
    #: wired; a grep of the web source structurally cannot see the other half of a redirect.
    #: Expiry condition: none. This is not parked work — a client caller here would mean the app was
    #: forging its own callback, which is the thing PKCE exists to prevent.
    "/auth/cloud/callback",
    #: R39-VIEWER-OBS, added 2026-08-07 with an expiry condition rather than a shrug. The POST that
    #: WRITES load timings has a caller (`reportViewerLoad` in `apps/web/src/api/model.ts`, called
    #: from the viewer's load path) — it is only this read-side aggregate that has none yet.
    #:
    #: Not parked for convenience: a reader for it belongs in an admin/diagnostics screen, and every
    #: candidate screen lives in Lane A or B while this work is Lane E. Adding one here would put two
    #: sessions in the same file for the sake of satisfying a gate, which is the collision the lane
    #: table exists to prevent. The data is queryable over HTTP today; what is missing is a screen.
    #:
    #: **Remove this entry when that screen lands** — the route is finished and tested
    #: (`test_viewer_load_timing.py` covers p50/p95, the survivorship guard and retention), so this
    #: is a UI gap, not an unfinished endpoint.
    "/projects/{pid}/model/load-timings",
    "/bcf/3.0/projects/{pid}/topics/{guid}/document_references",
    "/cost/datasets/import-custom",
    # "/portfolio/deal-memory" REMOVED v0.3.1112 — it gained a real caller, `portfolioDealMemory` in
    # apps/web/src/api/dealMemory.ts, behind the "which projects?" disclosure on the proforma's cost
    # budget. Recorded because the route it should have been removed for is NOT the route that flagged
    # it: adding `/projects/{pid}/deal-memory/beside` put the substring `deal-memory` into the web
    # source, and this rule matches a leaf against the whole blob, so the frozen entry read as called
    # while nothing called it. **A substring test cannot tell which route a string belongs to** — the
    # same coarseness `MIN_SEGMENT` documents from the other end, met from this one.
    #
    # It was tempting to answer that by sharpening the needle or by shadowing the entry. Both were
    # measured and rejected: a two-segment needle is already rejected above with numbers, and 328 of
    # 941 routes share a leaf with another route, so "a shared leaf decides nothing" would take a
    # third of the surface out of this gate's reach. The real fix was to stop half-wiring the item —
    # R35-DEAL-MEMORY asks for realised outcomes *by vintage*, and only the summary comparison had
    # been built. The gate collision is what made the missing half visible.
    #
    # SECOND INSTANCE, v0.3.1145, and it did not need a route to collide — a WORD did. Adding
    # `/portfolio/resourcing` put the field `fidelity.resourced` into the web source, and `sourced`
    # is the leaf of `/projects/{pid}/schedule/eot/sourced`, so that frozen entry read as called
    # while nothing called it. `strip_comments` was no help: the collision was in an identifier, not
    # in prose. Fixed by renaming the field to `assigned` — which names its SOURCE (records from the
    # `resource_assignment` module) rather than restating an adjective, so it is also the better
    # name. Recorded because the two instances differ in a way that matters: the first was one route
    # path containing another's, and could be read as a naming accident; this one is an ordinary
    # English word containing a route leaf, which no naming convention prevents. **The rule's
    # coarseness is a standing cost of keeping 328 shared-leaf routes in reach, not a bug awaiting a
    # fix** — and the cost is paid by whoever writes the colliding word next.
    #
    # THIRD INSTANCE, 2026-09-12 (SCENARIO-SOURCES), and this one was paid by the author of the note
    # above, in the same pull request that documents the class. A UNION MEMBER did it: a screen about
    # citation currency declared `type Headline = ... | "stale" | ...`, and a bare `"stale"` string
    # literal is a whole path segment, so `/projects/{pid}/coordination/stale` -- frozen here, still
    # callerless -- read as called and this rot check fired within a minute of the file being written.
    # Fixed by renaming the member to `"superseded-sources"`, which matches its sibling
    # `"unreadable-sources"` and is the more precise word anyway: a citation is not stale, the revision
    # it names has been superseded. *Third time, third syntactic category -- a route path, an
    # identifier, and now a string-literal union member. The categories are not a list anyone can
    # finish, which is the argument for the rot check rather than for a naming rule.*
    "/proforma/entitlement-risk",
    # `/proforma/provenance/admissibility` LEFT this list 2026-10-13 (PROVENANCE-DARK) and **not
    # because anything calls it** — which is the whole point of the entry. `projectAdmissibility`
    # wired the SIBLING route `/projects/{pid}/provenance/admissibility`, and the two share the leaf
    # `admissibility`, so this rule now reads the stateless POST as called. *Wiring one route made
    # its sibling invisible to a leaf-based check* — a live demonstration of the coarseness this
    # file's own `MIN_SEGMENT` note documents from the other end.
    #
    # It is NOT reachable: nothing builds that URL. `services/api/test_verdict_reachable.py` matches
    # the full templated path, so it still sees it, and records it in that file's `OPEN_DOORS` with
    # the reason it stays dark on purpose — its body is three other engines' outputs, which the SPA
    # has no reason to assemble when the project route gathers them server-side.
    # "/projects/preview-bundle" REMOVED v0.3.1061 — it gained a real caller in
    # apps/web/src/api/library.ts (the `.mass` preview from PR #336), so freezing it as
    # uncalled had become a false claim. This gate caught it on the merge, which is the
    # direction that matters: an allowlist entry that outlives its reason reads as a
    # deliberate exemption forever.
    # "/projects/{pid}/5d/element-costs" REMOVED v0.3.1137 — Budget reads the live GUID-keyed table.
    # "/projects/{pid}/agent-packs" REMOVED v0.3.1137 — AI Assist lists packs and run history.
    # "/projects/{pid}/clash/clearance-rules" REMOVED v0.3.1134 — SOFT-CLASH-RULES. The table
    # had a route and no caller; the geometry starter set now derives from it, and Clash rail
    # reads the sourced rules. Leaving it frozen would have claimed it was still unreachable.
    # "/projects/{pid}/code/amendments" REMOVED v0.3.1137 — Model Analysis shows the local overlay.
    # "/projects/{pid}/cost-vintage" REMOVED v0.3.1137 — Budget reports the resolved vintage.
    # "/projects/{pid}/dev-budget/sync-from-model" REMOVED 2026-10-14 — MODELSYNC-DARK. The
    # Cost-budget card now has "⤵ Set hard cost = model takeoff" beside the GMP button that
    # has been there since its sibling shipped. This was the route whose own docstring says it
    # "closes the model↔proforma disconnect" — the central claim of the product — and it was
    # reachable from nothing for the eight weeks this entry recorded it as looked-at. *A freeze
    # says "this was looked at", and the longer one sits the more it reads as "this is fine".*
    # "/projects/{pid}/documents/file-model" REMOVED v0.3.1137 — Documents files source.ifc on demand.
    # "/projects/{pid}/documents/model-history" REMOVED v0.3.1137 — Documents lists filed revisions.
    # --- 2026-08-20: MASKED BY THE GENERATED TYPES, not newly broken -----------------------------
    # `api/schema.d.ts` and `api/openapiTypes.ts` are emitted FROM the OpenAPI spec and list every
    # route by construction, so their presence in the blob vouched for these 29. Excluding them took
    # the uncalled count 56 -> 85. Grouped by WHY, because "frozen" without a reason is how an
    # allowlist becomes a fiction:
    #
    #   NOT FOR OUR CLIENT — an external caller or a browser redirect owns these, and a client
    #   caller would be the wrong thing to add:
    "/auth/oauth/{provider}/callback", "/esign/webhook", "/start/stripe",
    "/scim/v2/ResourceTypes", "/scim/v2/ServiceProviderConfig",
    "/projects/{pid}/listings/{lid}/public",
    "/projects/{pid}/investors/{iid}/statement.public.pdf",
    #
    #   SIGNED-URL HANDOFFS — fetched by a redirect or an <a href>, not by the typed client.
    #   **Both entries left on 2026-12-31, for OPPOSITE reasons, and the heading's claim was false
    #   for one of them.** `/attachments/{aid}/signed-url` now has a real typed caller
    #   (`api/topics.ts topicAttachmentUrl`, ATTACH-SEALED) — it was never "fetched by a redirect",
    #   because nothing fetched it at all; the heading described how such a route is USUALLY reached
    #   and was read as a statement about this one. And `/projects/{pid}/model.frag/signed-url` moved
    #   to `LEAF_COLLISION_BLIND`: it has no caller, but the leaf `signed-url` now IS called, so this
    #   rule can no longer judge it. *A frozen reason is a claim, and a plausible one is the kind
    #   nobody re-checks.*
    #
    #   EXPORT / DOWNLOAD ENDPOINTS — a user reaches these by clicking a link the server builds, so
    #   "no client caller" is expected. Listed rather than excluded by pattern: a download nobody
    #   links to is still unreachable, and only a person can tell the two apart.
    # `/exports/{cobie,qto,schedule,spaces}.xlsx` were frozen HERE and are now seen as called
    # (v0.3.1132). They never lacked a caller: `viewer/tools/exportsSection.ts:57` opens
    # `/projects/${projectId}/exports/${file}.xlsx` over a literal four-entry list. The leaf rule
    # could not see it because the STEM is templated, which is the one shape the header's
    # template-literal argument did not cover. Recorded rather than silently deleted: four entries
    # under a heading that says "no client caller is expected" were four false claims, and the
    # heading is what made them look considered.
    # `/model/export.{jsonld,parquet}` left this list in v0.3.1132 — `standards.ts:488-489` links
    # both. They moved to `CALLED_VIA_TEMPLATED_EXT`, which carries their call-site evidence and
    # asserts it still exists.
    # `/projects/{pid}/estimate/gaeb.x83` left here in v0.3.1137 — Budget links `gaebX83Url`.
    # `/modules/{key}/log.pdf` left here in v0.3.1138 — Exports opens `moduleLogPdfUrl` for the RFI log.
    # `/cost/lien-waiver.pdf` left here in v0.3.1135 — Budget now links `lienWaiverPdfUrl`.
    # `/opendata/permits.geojson` left here in v0.3.1138 — Exports opens `permitsGeojsonUrl`.
    # `/schedule/{gantt,lob}.svg` left here in v0.3.1132 for the same reason: `api/schedule.ts:193-4`
    # builds `/projects/${pid}/schedule/${kind}.svg`, and `portal/panels/schedule.ts:731` enumerates
    # both kinds. Two call sites, one blind spot.
    #
    #   GENUINELY UNREACHED CAPABILITIES — these are the ones worth someone's attention, and the
    #   reason this exclusion was worth making. Each is a working engine behind a route the product
    #   never calls:
    # `/procurement/rfq-status`, `/accounting/chart-of-accounts`, `/budget/two-sided`,
    # `/cost/lien-waiver`, `/elements/by-discipline`, `/naming/conventions` left here in v0.3.1135 —
    # each gained a client method and a panel caller. Leaving them frozen would claim they were still
    # unreachable. **`/naming/conventions` CAME BACK on 2026-10-15** (NAMING-UNREAD, see the entry in
    # `UNREACHABLE_ROUTES`): the client method it gained was reading a basis the audit beside it
    # already carried, so wiring it had satisfied this list without adding a capability. *A route can
    # leave a freeze list for a caller that should never have existed*, and the only way that shows
    # is the round trip being measured against the other route's response.
    # `/projects/{pid}/cv-progress/ingest-batch` left this set 2026-10-13 — CV-BRIDGE-DARK, with
    # its sibling `…/ingest`, and for the printed-URL reason given in `LEAF_COLLISION_BLIND` below
    # rather than because anything calls it. Both are now asserted to be in NEITHER set.

    # --- 2026-08-20: MASKED BY THE COMMENT BUG, not newly broken ---------------------------------
    # These five were always uncalled. `uncalled_routes` matched against the raw web source, so a
    # route whose name appears in a doc comment read as called; `strip_comments` above ends that.
    # Frozen rather than wired, per this list's own contract: a ratchet records "this was looked at",
    # never "this is safe". Two are worth someone's attention — `/entitlements/conditions` is
    # R22-ENTITLEMENT's own surface, and `/schedule/make-ready` is the Last Planner constraint list.
    # `/cost/datasets` left here in v0.3.1137 — Budget reads installed vintages.
    # `/drawing-set/compiled.pdf` left here in v0.3.1137 — Exports opens `compiledPdfUrl`.
    # `/projects/{pid}/naming/conventions` arrived here 2026-10-15 — NAMING-UNREAD, by the rule this
    # file already states: `naming.audit` returns `conventions()`, the identical object, verified
    # byte-for-byte in `services/api/test_naming.py`. So this route is a STRICT SUBSET of the audit
    # the same screen fetches, and the client method it had was reading the basis from here with
    # `.catch(() => null)` beside the verdict that basis qualifies — *the convention was optional and
    # the percentage was not.* The method is deleted, not re-pointed: *a route whose payload is a
    # strict subset of another route's is not a second capability*, and giving one a caller to satisfy
    # this list is how a callerless method gets added on purpose. EXPIRY: delete the route when
    # somebody decides whether an embedded or external caller wants the conventions without the
    # audit.
    "/projects/{pid}/naming/conventions",
    "/projects/{pid}/drawing-set/file-drawing-set",
    "/projects/{pid}/drawings/received-regions",
    # `/drawings/schedule.csv` left here in v0.3.1138 — Drawings rail downloads `drawingSchedulesCsvUrl`.
    # `/drawings/sheet-regions` was frozen here and is now WIRED (v0.3.1119): it is the producer for
    # the `layout` that `POST /takeoff/2d` consumes, called via `api.sheetRegions` from the 2D takeoff
    # tool. Its entry is deleted rather than kept, which is this list's own contract working — the
    # freeze recorded "this was looked at", and a frozen route that gains a caller must leave.
    "/projects/{pid}/drawings/sheet.dxf",
    # `/energy/export.{gbxml,idf}` left here in v0.3.1133: `energyExportUrl` is now called from
    # `exportsSection.ts` with both formats. They moved to `CALLED_VIA_TEMPLATED_EXT`.
    # `/entitlements/condition-checks` left here in v0.3.1135 — Design home now runs the model check.
    # `/ffe-bom`, `/golden-thread`, `/k1-pack`, `/lod/handover-readiness`, equipment
    # `{budget-lines,starter-requirements,to-submittals}`, `/model/export.ifcx`, `/model/lod/census`,
    # `/models/{export-qa,footprint.geojson,schema-diag}`, `/quality/turnover-readiness`,
    # `/spec-links`, `/reference/authoring-matrix` left here in v0.3.1136 — each gained a
    # client method on the existing mixin and a panel or export button.
    # `/cost/datasets`, `/benchmarks/unit-rates`, `/5d/element-costs`, `/cost-vintage`,
    # `/estimate/gaeb.x83`, `/code/amendments`, `/agent-packs`, `/documents/{model-history,file-model}`,
    # `/rules/space-pack`, `/project-package.pdf`, `/drawing-set/compiled.pdf` left here in v0.3.1137.
    # `/drawings/schedule.csv`, `/opendata/permits.geojson`, `/modules/{key}/log.pdf`,
    # `/view-templates/{tid}/graphics` left here in v0.3.1138.
    "/projects/{pid}/modules/backfill-references",
    # `/procurement/packages/{rid}/send-rfq` left here in v0.3.1144 — BUYOUT-KEEP. It could not be
    # wired before, and not for a UI reason: the route is keyed on a STORED package's record id, and
    # `/procurement/packages/save` -- the only thing that creates one -- had no caller either. A
    # send-RFQ button on a transient grouping would have had nothing to send for. *A dark route can
    # be dark because the route that feeds it is.*
    # `/project-package.pdf` left here in v0.3.1137 — Exports opens `projectPackagePdfUrl`.
    # `/projects/{pid}/provenance/admissibility` left here 2026-10-13 — PROVENANCE-DARK wired
    # `projectAdmissibility` and the admissibility card on the Underwriting tab. This one IS called.
    # `/projects/{pid}/recipes/replay-plan` left this set 2026-10-13 — RECIPE-LOG-DARK. Wired to
    # `recipeReplayPlan`, which the provenance reader calls to BUILD a plan and never to apply one:
    # the engine returns steps for `POST /edit/batch` on purpose, so that a replay carries one author
    # and one audit row the way the original edit did. Its 422 — the refusal to replay an entry whose
    # parameters were elided — is rendered verbatim, which is the whole capability.
    # `/rules/space-pack` left here in v0.3.1137 — Model Analysis reads the stored pack.
    "/projects/{pid}/verified-progress/from-layout",
    # `/view-templates/{tid}/graphics` left here in v0.3.1138 — Model Analysis reads cut vs projection.

    # ------------------------------------------------------------------------------------------
    # NEWLY VISIBLE 2026-09-11, NOT NEWLY UNREACHABLE. `leaf_is_called` stopped accepting a leaf
    # found inside a longer identifier (see its docstring). These five were already uncalled; what
    # changed is that the rule can now see them, each having been vouched for by a plural or a
    # prefix. Frozen, not judged — nobody has read them, which is exactly what this set records.
    "/pipeline/allocate",                       # 'allocate' was read inside 'allocated'
    # `/projects/{pid}/coordination/stale/recheck` left this set 2026-10-12 — COORD-UNANCHORED:
    # `apps/web/src/viewer/tools/modelReviewPanel.ts` now offers clash freshness per version, and
    # `coordFreshness.recheckPrompt` gates the write behind a confirm naming what it will touch.
    # Its sibling `/coordination/stale` went in the same change; see the note beside its old entry
    # below. **This one was in the NEWLY-VISIBLE group above, and the group's own sentence was the
    # reason it survived**: "frozen, not judged — nobody has read them". It read as a matcher
    # artefact rather than a capability, so the two halves of one feature sat in two different
    # sections of this file for a month, each looking like somebody else's problem.
    "/projects/{pid}/model/columnar/aggregate",     # 'aggregate' was read inside 'aggregates'
    "/projects/{pid}/modules/{key}/aggregate",      # 'aggregate' was read inside 'aggregates'
    "/structure/recommend",                     # 'recommend' was read inside 'recommended'

    # ------------------------------------------------------------------------------------------
    # NEWLY VISIBLE 2026-09-11 (second pass), AGAIN NOT NEWLY UNREACHABLE. `leaf_is_called` now
    # requires the leaf to occupy a PATH SEGMENT INSIDE A STRING, so a leaf can no longer be
    # vouched for by an identifier, a keyword, or an English sentence. These 25 were always dark;
    # what changed is that the rule can see them. Measured: 42 uncalled before, 67 after, ZERO
    # routes lost. Frozen, not judged.
    #
    # Spot-checked while writing this: `scene/manifest`, `edit/batch` and `model/ensure` have NO
    # occurrence anywhere in the web source; `classifications` and `notices` occur only inside
    # prose ("seeded from MasterFormat classifications", "nobody notices"). That is the class.
    #
    # `/auth/saml/metadata` is the likeliest of these to be correct-as-is — SP metadata is handed
    # to an IdP out of band — but "likeliest" is not "read", and this set records what nobody has
    # read rather than what somebody approved.
    "/auth/saml/metadata",
    "/classifications",
    "/estimate/labor/rates",
    "/plugins/reload",
    # `/proforma/scenarios/{sid}/clone` left this set 2026-10-13 — FIN-GOV-DARK. It is the remedy
    # `update_scenario`'s own 409 names (*"immutable in place — clone a revision to iterate"*), and
    # the reason nobody noticed it was dark is that the EDIT path was dark too: no client method for
    # `PUT /proforma/scenarios/{sid}` either, so the 409 never reached a user, so nothing ever asked
    # for the clone. **This set cannot see that half at all** — the PUT shares its leaf with the GET
    # and the DELETE-free `{sid}` family, so a URL-literal rule reads the path as called whatever
    # verb the caller uses. *A per-PATH reachability rule is blind to a missing VERB, and the missing
    # verb was what made the frozen entry here look like a lone gap rather than a severed chain.*
    "/projects/{pid}/accounting/journal",
    # `/projects/{pid}/classify/proposals` left this set 2026-10-12 — CLASSIFY-DARK. All THREE
    # `/classify/*` routes had no client method, and the three were invisible to this gate in three
    # DIFFERENT ways: this one frozen here, `/classify/coverage` in `LEAF_COLLISION_BLIND` below,
    # and `POST /classify/plan` under `MIN_SEGMENT` so it appeared in no list at all.
    # *One capability's parts in three separate records, each reading as somebody else's gap* — the
    # same shape as the `KNOWN_UNCALLED`/`LEAF_COLLISION_BLIND`/sub-`MIN_SEGMENT` split that
    # TURNOVER-UNGATED paid for. Wired by `apps/web/src/viewer/tools/classifyAssist.ts` through
    # `api.classifyProposals`, with the readings asserted in its test file beside it.
    # `/projects/{pid}/coordination/stale` left this set 2026-10-12 — COORD-UNANCHORED. The engine
    # had to be fixed before it could honestly be wired: its whole test is
    # `topic.element_guids INTERSECT changed`, so an open topic with NO element GlobalIds can never
    # be stale, and it was counted among the open issues that did not go stale — which reads as
    # "still valid". `assessable` + `unanchored` now sum to the open count and `comparable` is false
    # when nothing could be assessed. *Wiring a screen to a verdict that cannot distinguish "not
    # stale" from "not assessed" would have shipped the defect to a user instead of leaving it
    # dark.* See `services/api/test_coord_unanchored.py`.
    "/projects/{pid}/design/options/economics",
    # `/projects/{pid}/drawing-set/references` left this set 2026-10-13 — DETAIL-REFS-DARK.
    # `apps/web/src/viewer/tools/detailRefsCard.ts`, from the Drawings rail, renders the
    # cross-reference graph: dangling callouts split by WHY (a sheet not in the set versus a sheet
    # missing the number, which are two different afternoons) and orphan details. **It could not
    # have been wired a month ago**: `navigable` was `not dangling and not orphans and not
    # unparseable`, True on a register with no references at all, and `test_detail_refs.py` asserted
    # that with the word "vacuously" beside it. NEGATED-VERDICT put `assessed` in front of the
    # verdict first. *Wiring a screen to a verdict that cannot distinguish "navigable" from "never
    # checked" would have shipped the defect to a user instead of leaving it dark* — the same
    # sentence this set already carries for `/coordination/stale`, and the second time it decided
    # the order of two pieces of work.
    # `/projects/{pid}/drawings/schedule.svg` left this set 2026-10-12 — SCHEDULE-TRUNC, and it
    # came off as the ESCAPE from a different defect rather than for its own sake. The Schedules
    # button in `apps/web/src/viewer/tools/drawingsSection.ts` has always named this route in its
    # own tooltip — *"Also at GET /drawings/schedule.svg"* — while the on-screen table printed
    # `${t.rows.length} row(s)` directly above `t.rows.slice(0, 60)` with nothing in between. The
    # JSON route returns every row, so the cap was entirely the screen's; the drafted SVG table is
    # now offered beside the CSV when it bites, each labelled with what IT loses (every row with
    # cell text clipped at 22 characters, versus every row in full). *A tooltip naming a route is
    # not a caller, and this gate is the only thing that could have said so.*
    # `/projects/{pid}/edit/batch` left this set 2026-10-12 — BATCH-DARK, and this entry is the one
    # that cost users something every day. Its own docstring names the caller it was built for —
    # *"so a multi-step NL command undoes as a single step"* — and **three** callers looped
    # `editIfc` once per step instead, each paying for the missing batch in a different currency:
    # `tools/scriptThis.ts` (then inline in `app.ts`) HID the partial write behind "apply failed";
    # the AI command bar COMPENSATED for it with a republish and said "stopped after k/n"; the
    # dimensional-lock solver COUNTED and said "Applied k of n". *Three workarounds for one missing
    # call, and none of the three authors found the route built for it.* Wired now in
    # `apps/web/src/api/authoring.ts` as `editBatch`.
    # `/projects/{pid}/egress/routes` left this set 2026-10-12 — EGRESS-TRAVEL-DARK:
    # `apps/web/src/viewer/tools/analyseSection.ts` now offers routed travel distance beside the
    # Occupancy & egress tool, which `codecheck_egress.py`'s own header says EXCLUDES travel
    # distance. Its `/egress/plan.svg` sibling left the blind-spot list below in the same change,
    # and that is the point: they were in two different lists, so each half of one life-safety
    # capability read as somebody else's gap. *Neither list can see the other's half.*
    # `/projects/{pid}/elements/freshness` left this set 2026-10-12 — ELEMENTS-SILENT. It was the
    # starkest entry in this list: a route whose own docstring states the silent wrong answer it
    # exists to prevent — *"a browser can show '5 elements added since this list was built —
    # republish to see them' instead of quietly looking like a smaller building"* — sitting here
    # unreached while the project browser did exactly the quiet thing. `projectPanel.ts` now reads
    # it beside its own `/elements` call, which is also the only way that panel can tell a whole
    # model from the first 5,000 rows of one: `/elements` breaks at its limit and returns a bare
    # array with no total, so `indexed_elements` is the only denominator in the API.
    # *A route written to prevent a silent failure, left dark, is that failure with the fix already
    # paid for.* See `services/api/test_elements_freshness.py`.
    "/projects/{pid}/market/exists",
    "/projects/{pid}/model/ensure",
    # `/projects/{pid}/model/options/{slug}/activate` left this set 2026-10-15 — MODELOPT-DARK,
    # and it was the only one of the five THIS list could see. The capability was split across
    # three records: this entry, two more in `LEAF_COLLISION_BLIND` below (`GET`/`POST
    # /model/options` and `DELETE .../{slug}`), and `.../{slug}/diff` in no list at all — its leaf
    # `diff` appears all over the web source, which is this gate's own documented false-negative
    # class. *One capability's parts, each reading as somebody else's gap*, which is CLASSIFY-DARK's
    # three-way split arriving again on five routes instead of three.
    #
    # **The first draft of this comment claimed the other four appeared in NO freeze list, and the
    # gate refuted it on the next run** by failing on the two it does hold. *A claim about what a
    # gate does not contain is exactly the claim a gate can check* — and it is the argument for
    # keeping the two lists separate: a merged list would have had nothing to disagree with.
    #
    # The whole family is wired now through `apps/web/src/api/modelOptions.ts` and the branch
    # controls in `apps/web/src/viewer/tools/modelOptionsPanel.ts`, mounted from
    # `authoringSection.ts` because `apps/web/src/viewer/app.ts` is exactly on its size pin — the
    # remedy `repairPanel.ts` and `projectSetupPanel.ts` already took.
    # `/projects/{pid}/notices` and `/notices/clauses` left this set 2026-10-12 — NOTICE-CLOCK-DARK.
    # `apps/web/src/portal/panels/noticeClock.ts`, opened from the schedule panel beside the EOT
    # claim, for the reason the claim exists: late notice is what bars it. `/notices/draft` left
    # LEAF_COLLISION_BLIND in the same change, which is the third time on this branch that **one
    # capability had its parts in two different lists**, so each read as somebody else's gap.
    #
    # The engine needed a fix first, and it was not a small one. The register was computed from
    # `me.list_records(db, key, pid, limit=limit)` with `limit` a query parameter defaulting to 500
    # — and `list_records` orders by `created_at` ASCENDING before applying the limit, so the
    # register was assembled from the OLDEST 500 records of each source while the events whose
    # notice periods are still running are by definition the NEWEST. Every other engine over those
    # tables passes `limit=100000`; this one route, on the one register where an omission is a
    # forfeited claim, was the exception. *Wiring a screen to that would have shipped the defect to
    # a user instead of leaving it dark.* See `services/api/test_notice_coverage.py`.
    # `/projects/{pid}/quality/chain` left this set 2026-10-12 — TURNOVER-UNGATED. The Operations
    # turnover tab reads it behind a "Which elements?" button, which is what makes its sibling's
    # count actionable: a reader told "42 element(s) have no quality record" could not see WHICH,
    # and an unverified hold or witness point — the specific thing an ITP exists to stop being
    # skipped — is named by this route and appeared nowhere in the app.
    #
    # Its sibling `/quality/turnover-readiness` HAS had a caller all along, and that is the sharper
    # finding: the readiness verdict was rendered as one line in a detached `.then()` and gated
    # nothing, while the architect's certify button checked only the punch-list readiness from a
    # different route. *A route with a caller is not a capability that is used.* The engine needed
    # nothing — `services/api/test_quality_chain.py` already pins that `ready` is False when no
    # evidence is attached, which is the claim the screen was dropping.
    # `/projects/{pid}/rules/effective` left this set 2026-10-12 — FIRM-RULES-OPTIONAL. The
    # "Standards that apply here" control in `apps/web/src/viewer/tools/qaSection.ts` reads it.
    # It was the starkest kind of entry in this file: not an unfinished endpoint but the ANSWER to
    # a question two live code paths were getting wrong. `firm_standards.effective_rules` states
    # that the failure mode is *"a firm discovering its standards were quietly optional"*, and it
    # had exactly one consumer in the tree — this route — while `model_ci._rules_check` and
    # `/rules/run` both read `rule_library.load(pid) or STARTER_RULES`. So the firm's standards
    # gated nothing, and a project with no library was checked against three samples and the clean
    # result stored as its badge. *A route that exists to prevent a silent wrong answer, left dark,
    # is that wrong answer with the fix already paid for* — the same sentence this file wrote for
    # `/elements/freshness` a few entries up, on the same day.
    #
    # **A measurement this gate cannot make, recorded because nobody else will.** `GET` and `PUT
    # /projects/{pid}/rules` — the rule-library editor — have NO client caller either, and neither
    # appears in any list here, because the leaf `rules` is matched against the whole web blob and
    # `/projects/${pid}/rules/run` puts that substring in it. One route's URL vouches for another's.
    # That is the `deal-memory` failure recorded above met from the other direction: there, adding a
    # route made a frozen entry read as called; here a sibling that has always existed means an
    # entry was never frozen at all. Those two routes are the remaining slice of this item: the
    # library cannot be AUTHORED from the app, so until that lands every rule check in the product
    # is a check against the three samples — which is now at least SAID, in the result and in the
    # stored badge.
    "/projects/{pid}/scene/manifest",
    "/webhooks/deliveries",
    # ---- 6 of 8, added 2026-09-11 when `_SEGMENT` flipped from a blocklist of characters that may
    # NOT follow a leaf to an allowlist of what MAY (see `_SEGMENT` for the measurement: +8, 0 lost).
    # Every one of these was vouched for by an English sentence that happened to start with the
    # leaf — "packs failed: …", "seeded from MasterFormat classifications", "coordinate the
    # drawings", "template must contain {z}/{x}/{y}", "georeference to carry the offset",
    # "…out of the wet/freeze season" — or by "generic/proxy" inside a count. Each was then grepped
    # directly: no caller, in any shape, anywhere in `apps/web/src`.
    #
    # These are not stubs. Freezing a prefab kit writes the GlobalId list that the shop fabricates
    # from; `/jurisdiction/packs` is the whole import path for an authority's data requirements;
    # `/projects/{pid}/georeference` is what tells a user whether their model may be used to set
    # out. **Eight working capabilities with no way to reach them**, and the reason they were never
    # counted is that the gate written to count them was reading prose. Frozen, not judged — the
    # same terms as the 25 above.
    #
    # **The eighth left this set the same day, and that is the point of freezing them.**
    # `/projects/{pid}/prefab/kits/{rid}/freeze` was the one whose absence had a consequence a
    # person could name -- a released kit with no written scope is a live query the shop fabricates
    # against -- so it was built rather than recorded. Its two siblings were never assessed at all
    # (leaf `kits`, under MIN_SEGMENT), and they now have callers too. *A frozen entry is a debt
    # with a name on it, which is why this one could be paid.*
    #
    # **A SECOND left the same day: `/projects/{pid}/model/lod/proxy`.** That one was not merely dark,
    # it was dark beside a PROMISE — `lodCensus` returns `plan.pct_saved` and the standards panel has
    # rendered *"proxy would save N%"* since the census shipped, with no way to act on it. Same shape
    # as the budget card's "1 offline baseline(s) installable" that started this whole line of work.
    #
    # **Triage first, though: not every frozen route here is a gap.** `/projects/{pid}/georeference`
    # was read and DELIBERATELY not wired — "/projects/{pid}/models/georeferencing" already has a
    # caller and returns strictly more (a LoGeoRef level, its label, the map conversion, the CRS and
    # the site), so wiring the simpler one would add a second answer to one question. *A dark route
    # can be a duplicate rather than a hole, and the gate cannot tell the difference.*
    #
    # **A THIRD and FOURTH left on 2026-09-11: both `/jurisdiction/packs` entries.** That was the
    # largest genuine gap of the eight and it was bigger than this set could say -- the two routes
    # that CONSUME a pack are dark too and are invisible here, for the two reasons recorded further
    # down beside the `/asset-rights/verify` blind spot. So the feature was wired end to end rather
    # than in the three-fifths this list could see: `apps/web/src/api/jurisdiction.ts` and the panel
    # in `apps/web/src/portal/panels/jurisdictionPanel.ts`. *A frozen entry undercounts whenever the
    # rule that produced it has a blind spot -- the list is a floor on the debt, never the debt.*
    # **A FIFTH left on 2026-10-12: `/codes/seeded`.** CODE-ADOPT-DARK wired `/codes/adoptions`
    # (which this list could not see, because it HAD a client method and no screen -- the blind spot
    # `apps/web/src/api/clientCallers.test.ts` covers from the other side), and the unseeded answer
    # needed it: *"nothing is seeded for WY"* reads as a claim about Wyoming until the reader can see
    # the list it is missing from. `apps/web/src/api/codecheck.ts` `codeSeeded` plus the governing-code
    # section in `apps/web/src/portal/panels/jurisdictionPanel.ts`. *The two frozen lists catch
    # different halves of one gap, and this route was the half where the CLIENT METHOD was missing
    # while its sibling's was the half where the SCREEN was.*
    "/projects/{pid}/clash/coordinate",
    "/projects/{pid}/documents/template",
    "/projects/{pid}/georeference",

    # --- 2026-09-23: MASKED BY THE VENDORED TREE, not newly broken -------------------------------
    # REACH-VENDOR. `_web_source()` now skips `apps/web/src/vendor/**`, the verbatim copies of
    # `MassingCloud/massingifc` and `MassingCloud/massing-pdf`. 83 files, 708,650 characters of
    # SOMEBODY ELSE'S product, and a route leaf occurring in it says nothing about what this client
    # calls -- the same sentence the generated-types exclusion above makes about the OpenAPI spec.
    #
    # **This file had already written the defect down twice without naming it.** The LEAF-COLLISION
    # note below blames `/projects/{pid}/cost/calibration` on "85 hits of PDF-takeoff SCALE
    # calibration under `vendor/massingpdf/`, a different trade entirely", and the deterministic
    # backtick fixture further down is a line lifted out of
    # `apps/web/src/vendor/massingifc/project-schema/coordination.ts`. The diagnosis stopped at "a
    # leaf that is also a common domain noun" -- true, and one layer short of the cause, because a
    # vendored tree is a bulk supplier of exactly that noun. *Two symptoms written up separately are
    # how one cause stays unnamed.*
    #
    # These two are the WHOLE differential, measured rather than assumed: uncalled 57 -> 59, nothing
    # lost. Both were already frozen in `LEAF_COLLISION_BLIND` -- so this is not new debt, it is two
    # routes moving from "the rule cannot see this" to "the rule reports this", and the ratchet
    # PUNISHES that direction, which is why nothing was ever going to drift into it on its own.
    #
    # Neither has a caller in any shape: grepped `apps/web/src` outside `vendor/`, `.test.` and
    # `demo/` for `project-package` (one hit, and it builds `/project-package.pdf`, a different
    # route) and for `/workflow/` (zero hits).
    "/projects/{pid}/project-package/contents",
    # `/projects/{pid}/workflow/{key}` LEFT this list 2026-10-13 — WORKFLOW-DARK. The note above
    # grepped `/workflow/` and found ZERO hits outside `vendor/`, which was true and is the measurement
    # that mattered: `projectWorkflow`, `saveProjectWorkflow` and `resetProjectWorkflow` in
    # `apps/web/src/api/modules.ts` now build it, and `portal/panels/workflowConfig.ts` is the editor.
    # All three verbs of one surface arrived with no client method at all, which is why this route
    # could sit here while `clientCallers.test.ts` had nothing to say about it either.
    # PORTAL-TXN-DARK (2026-10-13) — frozen for a reason this list has not carried before: **their
    # caller is not in `apps/web` and never can be.** Both are the public, token-authenticated write
    # routes a CLIENT posts to, and a client has no account; the surface that serves them is
    # `client_portal.to_html`, a server-rendered page whose script posts to
    # `location.pathname + "/decision"` and `+ "/comment"`. This gate's population is the web tree,
    # so that caller is invisible to it by construction.
    #
    # They became visible to it by LEAVING: `sharedComment` and `sharedDecision` were deleted from
    # `apps/web/src/api/clientPortal.ts` in the same change, because an SPA method for a route only
    # a no-account recipient posts to could never have had an SPA caller — so the URL literals that
    # had been vouching for these two routes went with them. *The entries that vouched for these
    # routes were themselves unreachable, which is a vouching that proves nothing* — this gate read
    # "called" while `clientCallers.test.ts` read the method as unreachable, for a year.
    #
    # NOT a blind spot and NOT unexamined debt: `services/api/test_portal_public_reach.py` derives
    # the public write routes under `/shared/{token}` and asserts the served page posts to every one
    # of them, in both directions. That gate is the reason these two may be frozen here.
    "/shared/{token}/comment",
    "/shared/{token}/decision",
}

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_WEB = os.path.join(_ROOT, "apps", "web", "src")


def _leaf(route: str) -> str:
    segs = [s for s in route.strip("/").split("/") if not s.startswith("{")]
    return segs[-1] if segs else ""


#: Routes reached through a TEMPLATED EXTENSION — `<dir>/<stem>.${fmt}` — with the value verified at
#: the call site that passes it. **Named, not matched, and that is the whole point.**
#:
#: `api/model.ts:185` builds `/projects/${pid}/model/export.${fmt}`, so a pattern that allowed a
#: templated extension would vouch for every `model/export.*` route at once — which is why this is a
#: list and not a pattern.
#:
#: **THE COUNTS HERE ARE NOT WRITTEN DOWN, THEY ARE ASSERTED.** This sentence used to read "it
#: vouches for six, and only two of them are called. The other four are frozen below" — and by
#: v0.3.1143 that had inverted: four are called (the dict below) and two are frozen (the table
#: below). Nothing caught it, because a count in a comment is not checked by anything. The route
#: lists are pinned by the differential further down, so the numbers live there; the two entries
#: below are named because they are the ones a reader needs, and each is frozen CORRECTLY, because
#: **a signature that accepts a value is not a call site that passes one**:
#:
#:     model/export.ifcx    `modelExportUrl` is typed "csv" | "jsonld" | "parquet" — no caller passes it
#:     drawings/sheet.dxf   `sheetPath` accepts "dxf"; its only caller `openSheet` is ("svg" | "pdf")
#:
#: `energy/export.{gbxml,idf}` LEFT this list in v0.3.1133 — `exportsSection.ts` now passes both
#: formats through `energyExportUrl`. They sit in the named list below, same instrument as jsonld
#: / parquet, because an extension pattern would still vouch for `model/export.ifcx`.
#:
#: So the extension case cannot be a pattern in either direction: matching it would call remaining
#: unreachable `export.*` routes reachable, and refusing it leaves called routes frozen as
#: callerless. A named list whose evidence is asserted below is the honest instrument.
#:
#: `model/export.csv` is absent because it is not flagged at all — it shares its leaf with
#: `/projects/{pid}/modules/{key}/export.csv`, which IS called literally. That is the shared-leaf
#: coarseness `MIN_SEGMENT` documents, working in the forgiving direction for once.
CALLED_VIA_TEMPLATED_EXT: dict[str, str] = {
    #: route -> the call-site text that must still exist for this entry to be true
    "/projects/{pid}/model/export.jsonld": 'modelExportUrl(pid, "jsonld")',
    "/projects/{pid}/model/export.parquet": 'modelExportUrl(pid, "parquet")',
    "/projects/{pid}/energy/export.gbxml": 'energyExportUrl(projectId, "gbxml")',
    "/projects/{pid}/energy/export.idf": 'energyExportUrl(projectId, "idf")',
}


def _templated_stem(route: str) -> "re.Pattern[str] | None":
    """`<parent>/${…}.<ext>` for a route whose leaf is a FILENAME — or None when that shape cannot apply.

    The docstring at the top of this file already knew literal matching is unsound against a client
    that builds URLs from template literals, and answered it with the last-static-segment rule. That
    rule assumes the LAST segment is written out. Six routes are built with the last segment templated
    too, so their leaf appears nowhere and they were frozen as callerless while the UI calls them:

        exportsSection.ts:57   `/projects/${projectId}/exports/${file}.xlsx`   qto · cobie · spaces · schedule
        api/schedule.ts:193-4  `/projects/${pid}/schedule/${kind}.svg`         gantt · lob

    Both call sites enumerate their values as literals in the line above, so all six are genuinely
    reachable. Checked by reading the enumeration, not by matching harder.

    **DELIBERATELY THE STEM ONLY, NEVER THE EXTENSION — and there is a live counterexample.**
    `sheetSpecs.ts:149` builds `/projects/${pid}/drawings/sheet.${fmt}` with `fmt: "svg" | "pdf" |
    "dxf"`, so an extension-templating rule would vouch for `/projects/{pid}/drawings/sheet.dxf`.
    Its only caller is `openSheet`, typed `(fmt: "svg" | "pdf")` — **nothing ever passes "dxf"**.
    That route is correctly frozen, and it is the reason this leniency stops where it does: a
    signature that ACCEPTS a value is not a call site that PASSES one.

    The parent segment must still match literally, so this cannot drift toward the 40% noise the
    header rejects: it widens only for a filename leaf, and only inside the route's own directory.
    Measured: dropping that anchor vouches for **six** further routes, none of which is called.

    **THIS IS NOT THE MATCHER-SHARPENING THIS FILE HAS REJECTED TWICE.** That proposal went the other
    way — replace the substring test with `/leaf`, which was measured at 81 -> 124 frozen, 43 newly
    unreachable, and turned down again during ASSET-VERIFY. This is a narrow *widening* on one shape,
    bounded by a differential below that names every route it vouches for. The two are opposite
    changes to the same rule and the earlier decision does not speak to this one.
    """
    segs = [s for s in route.strip("/").split("/") if not s.startswith("{")]
    if len(segs) < 2 or "." not in segs[-1]:
        return None
    stem, _, ext = segs[-1].rpartition(".")
    if not stem or not ext:
        return None
    return re.compile(rf"{re.escape(segs[-2])}/\$\{{[^}}]*\}}\.{re.escape(ext)}")


def leaf_is_called(leaf: str, code: str) -> bool:
    """Does `leaf` appear as a WHOLE TOKEN in the code, rather than as letters inside a longer one?

    **This was `leaf in code` until 2026-09-11.** A bare substring test cannot tell a route from a
    word that happens to contain it, and this file already records two collisions it caused —
    `resourced` standing in for the leaf of `/schedule/eot/sourced`, and one route path containing
    another's. Both were answered by renaming the colliding identifier, under the reasoning that the
    coarseness is a standing cost of keeping 328 shared-leaf routes in reach.

    **The third instance is what made that unaffordable.** Declaring the response key
    `available_public` in `apps/web/src/api/cost.ts` put the letters `public` in the source and
    instantly "called" `/projects/{pid}/listings/{lid}/public`. The earlier remedy does not reach it:
    the two previous colliders were internal names free to change, and this one is the SERVER'S WIRE
    KEY — renaming it means changing the API to suit a test's regex. *A rule that can only be
    satisfied by renaming things it has no business naming has stopped being a measurement.*

    And it fails OPEN, which is why it survived twice: a coincidence makes an unreachable route look
    reachable, so the headline check — *no route the product cannot call* — comes back clean for a
    route nobody ever called. Only the allowlist's rot check can see it, and only when a frozen entry
    flips.

    **WHY A WORD BOUNDARY AND NOT A PATH BOUNDARY — this cost a wrong answer to find.** The obvious
    fix is to require the leaf to sit after a `/`, since that is how a path is written. Measured, it
    marks **23 routes uncalled that are genuinely called**, because the client assembles paths from
    fragments: `drawingsSection.ts` calls ``openDrawing(`plan.dxf?${q}`)``, so the leaf of
    `/projects/{pid}/drawings/plan.dxf` starts a template fragment with no slash in front of it.
    Freezing those three would have put real callers behind an exemption — the same fail-open
    direction, moved one character along. Allowing any non-identifier prefix (`/`, a quote, a
    backtick) keeps them and still rejects `available_public`, and it costs nothing in reach:
    **0 routes that the substring rule called uncalled become called under this one.**

    **THAT PARAGRAPH USED TO SAY THE QUOTED-WORD CLASS WAS UNFIXABLE HERE, AND 2026-09-11 SPENT IT.**
    It read: *"What it does NOT claim to fix is a leaf that is also an ordinary quoted word — `\"ready\"`
    still vouches for `/ready`."* Two things happened the same day that made the cost of leaving it
    unaffordable.

    First, `/cost/datasets/import` — the offline cost-baseline importer — had **no client method at
    all**, and this gate said nothing, because its leaf is `import`: **2,223 occurrences** in this
    tree as the TypeScript keyword. Not an unlucky word, a *reserved* one, so the collision is
    guaranteed for any route whose leaf is also a keyword. Its sibling `/cost/datasets/import-custom`
    WAS correctly frozen, so the route with the more distinctive name was caught and the one named
    after a keyword vouched for itself.

    Second, the author of that fix wrote three ordinary sentences about the feature — *"Build the
    offline public cost vintage"* — and re-broke `/projects/{pid}/listings/{lid}/public` three times
    in one sitting, the very collision the previous change had *reworded* away. **A rule that makes
    product copy unwritable is a rule that will be re-broken by whoever has not read this file.**

    So the leaf must now occupy a **path segment inside a string literal**: it opens the string, or
    follows a `/` or a closed `${...}`, and no path character continues it. A URL this client builds
    is always a string; a bare identifier never is, and a word in a sentence is preceded by a space.

    **Measured before it was applied, because the two earlier candidate fixes were each wrong in this
    same place.** Against 834 assessed routes: **42 uncalled before, 67 after — 25 newly visible and
    ZERO lost.** Nothing the old rule called uncalled becomes called. Three of the 25 spot-checked
    (`scene/manifest`, `edit/batch`, `model/ensure`) have **no occurrence anywhere** in the web
    source; two more (`classifications`, `notices`) appear only inside English prose — *"seeded from
    MasterFormat classifications"*, *"nobody notices"* — which is precisely the class being removed.

    *The first attempt at this measurement was wrong and reported 36 lost, including `plan.dxf`,
    whose caller is real.* It anchored "start of string" against the text WITH its quote character
    still attached, so `^` could never match and every leading-fragment call site looked lost.
    **The rule was fine; the harness measuring it was not, and the number it produced argued
    convincingly for the wrong decision.**

    **THE TWO BOUNDARIES ARE NOT THE SAME CLASS, AND `$` IS WHY.** `$` is a valid identifier
    character in TypeScript, so `available$public` would hide the leaf `public` exactly as
    `available_public` does — it belongs in the LEADING class. It must NOT be in the trailing one,
    and that asymmetry is load-bearing rather than an oversight: this client appends an optional
    query string by interpolation, ``/projects/${pid}/k1-pack${q}``, so a leaf followed by `$` is
    the single most common shape of a REAL call site. Review suggested `$` on both sides; measured,
    that marks **19 genuinely-called routes uncalled** — `montecarlo`, `layout.dxf`, `price-history`,
    `k1-pack` and a dozen more, every one of them followed by `${`.

    *The same distinction as the slash-versus-token question above, arriving a third time from the
    other side: before the leaf, `$` is part of a NAME; after it, `$` USUALLY begins a SUBSTITUTION.
    One character, two grammars, and a rule that treats them alike is wrong in whichever direction
    it picks.*

    **"USUALLY" is doing real work there, and the first version of this comment said "always".**
    Review caught it: `public$draft` is a single TypeScript identifier, so a leaf followed by a bare
    `$` is a NAME too, and the trailing class has to tell `$draft` from `${q}`. It does that the only
    way the grammar allows — by looking for the `{`. So the trailing guard rejects `$` *unless* it
    opens an interpolation, which keeps all 19 query-string callers and stops `public$draft`.
    Measured: 32 uncalled either way, no route moves. *Getting the asymmetry right was not the end of
    the question; one side of it still had two cases inside it.* All four are asserted below.
    """
    return _SEGMENT(leaf).search(string_blob(code)) is not None


_STRINGS = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|`(?:[^`\\]|\\.)*`", re.S)

#: NUL joins the string bodies and anchors "opens a string". It cannot occur in TypeScript source,
#: so it can never be mistaken for content -- unlike `\n`, which a template literal really does
#: contain and which would make every line of a multi-line template look like the start of a URL.
_NUL = "\x00"


@functools.lru_cache(maxsize=4)
def string_blob(code: str) -> str:
    """Every string and template literal in the source, WITHOUT its quotes, NUL-separated.

    Quotes are stripped so that "opens the string" is a real anchor. The first attempt at this
    matched against the text with the quote still attached, so `^` could never fire -- and the
    measurement it produced argued convincingly for the wrong decision (see `leaf_is_called`).

    Cached because it is asked for once per assessed route, 834 times, over ~4 MB of source. The
    uncached first draft took this gate from seconds to over two minutes.
    """
    #: TERMINATED as well as separated, since 2026-09-11. `_SEGMENT` asks what FOLLOWS the leaf,
    #: and the last literal in the blob has nothing after it -- so without a closing NUL the rule
    #: would need `$` to mean "end of a string", and `$` in a Python regex also matches before a
    #: trailing newline, which a multi-line template literal really can end with. One character
    #: here removes a boundary case rather than documenting it.
    return _NUL + _NUL.join(m[1:-1] for m in _STRINGS.findall(code)) + _NUL


@functools.lru_cache(maxsize=2048)
def _SEGMENT(leaf: str) -> "re.Pattern[str]":
    """The leaf occupying a PATH SEGMENT: it opens a string, or follows a `/`, and what comes next
    is an end of string, another segment, a query/fragment, or an interpolation.

    **This ENUMERATES WHAT MAY FOLLOW, rather than what may not — changed 2026-09-11, by review.**
    The first version was a negative lookahead: anything but `[A-Za-z0-9_.-]` (and a bare `$`)
    ended the segment. Review pointed out that it therefore accepted `:`, `@`, `;`, `~` and `%`, so
    `"import: offline baseline"` vouched for `/cost/datasets/import`. **Adding those five characters
    to the negative set would have fixed the example and nothing else** — measured, it moves the
    uncalled count by zero. The defect is not the five characters, it is the polarity: a blocklist
    of path-continuations is open by construction, and the next word to sit against a leaf is
    whatever prose someone writes tomorrow.

    Flipping to a positive lookahead was measured across all 834 assessed routes before it landed:
    **+8 newly visible, 0 lost.** All eight were English prose at the head of a string —
    `"packs failed: ..."`, `"seeded from MasterFormat classifications"`, `"coordinate the drawings"`,
    `"template must contain {z}/{x}/{y}"`, `"georeference to carry the offset"`,
    `" (${r.generic_elements} generic/proxy)"`, `"...out of the wet/freeze season."` — and a direct
    grep confirms none of the eight routes has a caller. *The blocklist could not have been extended
    to reach them: a leaf followed by a space is not a path, and no list of forbidden punctuation
    says so.*

    **`}` WAS IN THIS SET FOR ONE DAY AND EARNED NOTHING.** The first draft also accepted `}`, on
    the theory that a leaf can follow a closed `${...}` — `` `${base}import` ``. Review pointed out
    that the brace was accepted UNCONDITIONALLY, so the string `"not a URL }import"` vouched for
    `/cost/datasets/import`: *a fail-open hole inside the rule written to close a fail-open hole.*

    Measured all three ways before choosing. Uncalled count is **67 under every one of them** — `}`
    unconditional, `}` only when a real `${...}` precedes it, and no `}` at all. **No route is
    vouched for by a brace today, and none is lost by removing it**, so the special case is deleted
    rather than made more careful: a sentinel that collapses real interpolations would be more
    machinery for the same answer, and it would still accept `${x}import`.

    If a caller ever does write `` `${base}import` ``, this rule reads the route as uncalled and the
    gate goes red until someone looks — which is the direction this file wants to fail in.
    """
    return re.compile(rf"(?:{_NUL}|/){re.escape(leaf)}(?={_NUL}|/|[?#]|\$\{{)")


def uncalled_routes(paths, blob: str) -> set[str]:
    """Routes whose distinctive last static segment appears nowhere in the web source's CODE.

    A filename leaf may also be reached through a templated stem — see `_templated_stem`, which
    carries the evidence and the counterexample that bounds it.
    """
    code = strip_comments(blob)
    out = set()
    for r in paths:
        leaf = _leaf(r)
        if len(leaf) < MIN_SEGMENT or leaf_is_called(leaf, code):
            continue
        if r in CALLED_VIA_TEMPLATED_EXT:
            continue
        pat = _templated_stem(r)
        if pat is not None and pat.search(code):
            continue
        out.add(r)
    return out


PATHS = set(app.openapi().get("paths", {}))
BLOB = _web_source()
FOUND = uncalled_routes(PATHS, BLOB)

check("the OpenAPI surface is readable and non-trivial", len(PATHS) > 500, len(PATHS))
check("the web source was actually read", len(BLOB) > 100_000, len(BLOB))

# --- the generated-types exclusion is LOAD-BEARING, and until now it was held by nothing ----------
#
# `_web_source()` skips `api/schema.d.ts` and `api/openapiTypes.ts` because they are emitted FROM the
# OpenAPI spec: every route appears in them by construction, so their presence restates the server's
# route table rather than evidencing a caller. That correction landed 2026-08-20 after measuring that
# including them vouched for **29 routes**, dropping the uncalled count 85 -> 56.
#
# It was two `continue` lines and one docstring. **Delete them and this gate gets quietly BETTER** —
# 28 more routes look called and the uncalled count falls by a third, in the direction the ratchet
# rewards, which is the direction nobody investigates.
#
# **The first draft of this comment said every other assertion would still pass. That was wrong, and
# the mutation that was supposed to confirm it disproved it instead.** The frozen-allowlist check
# does fire — 28 entries at once. But read what it *says*: "if it now has a caller, delete the
# entry". Following that instruction is precisely how the regression becomes permanent, because it
# empties the allowlist to match a blob that is vouching for itself. So the pre-existing protection
# is real and points the reader at the wrong remedy, which is worth less than it looks and is the
# actual argument for the two checks below: they name the cause rather than a symptom.
#
# So the exclusion is now asserted two ways, and the second is the one that matters:
#   1. the generated files are genuinely out of the blob (a marker unique to them is absent), and
#   2. putting them BACK changes the answer — proving the exclusion still does work rather than
#      having become decorative because the generator's output shape drifted.
# (2) is the self-test: if the generated types ever stop naming routes, (1) keeps passing while the
# exclusion protects nothing, and only a differential measurement can tell those apart.
_GENERATED = [os.path.join(_WEB, "api", "schema.d.ts"), os.path.join(_WEB, "api", "openapiTypes.ts")]
_gen_present = [p for p in _GENERATED if os.path.exists(p)]
check("the generated type files are on disk, so this comparison is measuring something",
      len(_gen_present) == len(_GENERATED),
      f"missing: {[p for p in _GENERATED if not os.path.exists(p)]}")

#: PER FILE, not over the concatenation. The first version of this check tested `_gen_blob[:2000]`
#: — the prefix of the two files joined — which is the prefix of `schema.d.ts` alone. If
#: `openapiTypes.ts` stopped being excluded while `schema.d.ts` stayed out, the assertion still
#: passed, because the file that regressed was never inside the window being tested. Caught in
#: review; recorded because it is the same defect this whole block exists to fix, one level down: a
#: check whose SCOPE is narrower than its CLAIM.
_gen_contents = {p: open(p, encoding="utf-8", errors="replace").read() for p in _gen_present}
_leaked = [os.path.basename(p) for p, text in _gen_contents.items() if text[:2000] in BLOB]
check("  generated types are EXCLUDED from the web source the rule reads — each file checked alone",
      _gen_contents and not _leaked,
      f"inside the blob: {_leaked} — the exclusion in _web_source() is not taking effect for these")

#: THE TWO FILES ARE NOT IN THE SAME POSITION, and the differential below only speaks for one of
#: them. Measured 2026-08-29, and the numbers decide the shape of this assertion:
#:
#:     schema.d.ts      961,864 chars   would hide 28 routes
#:     openapiTypes.ts    1,777 chars   would hide  0 routes
#:
#: So the exclusion's whole value today is `schema.d.ts`; `openapiTypes.ts` names no route at all and
#: excluding it is PRECAUTIONARY. That is why this is an aggregate check and not a per-file one — a
#: per-file load-bearing assertion would be **false** for `openapiTypes.ts` and would fail on a
#: correct tree, which is how a gate gets switched off. The per-file assertion that IS true (absence
#: from the blob) is the one above, and it is what covers the smaller file.
_with_generated = uncalled_routes(PATHS, BLOB + "\n" + "\n".join(_gen_contents.values()))
check("  and the exclusion is LOAD-BEARING: including them would vouch for routes nothing calls",
      len(_with_generated) < len(FOUND),
      f"uncalled {len(FOUND)} excluded vs {len(_with_generated)} included — no difference means the "
      f"exclusion protects nothing today; find out why before trusting this gate's number")
print(f"  generated-types exclusion worth {len(FOUND) - len(_with_generated)} routes "
      f"({len(FOUND)} uncalled, {len(_with_generated)} if the generated types were counted)")

# --- and the VENDOR exclusion, asserted the same two ways and for the same reason ----------------
#
# `apps/web/src/vendor/**` holds verbatim copies of two other repositories (`VENDOR.md` in each, "no
# local edits"). A route leaf occurring there is evidence about somebody else's product. The
# argument is identical to the generated types above; only the subject differs, and so the assertion
# is the same pair: the vendored text is genuinely out of the blob, AND putting it back changes the
# answer.
#
# **(2) is the one that matters, and here it is the one that could plausibly go quiet.** The
# generated types are machine-emitted and will keep naming every route; a vendored tree drifts on its
# own schedule, and the day a re-sync stops mentioning any of our route leaves, (1) keeps passing
# while the exclusion protects nothing. Only a differential can tell those apart -- and a
# differential that has fallen to zero is a fact worth knowing, not a check to delete.
_VENDOR = os.path.join(_WEB, "vendor")
_vendor_files = sorted(
    os.path.join(dp, f)
    for dp, _dn, fn in os.walk(_VENDOR) for f in fn
    if f.endswith((".ts", ".tsx")) and ".test." not in f)
check("the vendored tree is on disk, so this comparison is measuring something",
      len(_vendor_files) > 50, f"{len(_vendor_files)} vendored source files found under {_VENDOR}")

#: PER FILE, as the generated-types check above had to be taught to be. A prefix test over the
#: CONCATENATION only ever proves something about the first file, and "the vendored tree is out"
#: is a claim about 83 of them. Sampled rather than exhaustive -- every file's full text is already
#: in `_vendor_text` below, and the differential is what carries the load -- but sampled ACROSS the
#: two packages, because they were vendored on different dates from different repositories and a
#: single `continue` covering one and not the other is precisely the shape the earlier bug had.
_vendor_probe = {}
for _vf in _vendor_files:
    _pkg = "massingifc" if "/massingifc/" in _vf.replace("\\", "/") else "massingpdf"
    _vendor_probe.setdefault(_pkg, _vf)
_vendor_leaked = [os.path.basename(f) for f in _vendor_probe.values()
                  if open(f, encoding="utf-8", errors="replace").read()[:2000] in BLOB]
check("  the vendored tree is EXCLUDED from the web source the rule reads — both packages probed",
      len(_vendor_probe) == 2 and not _vendor_leaked,
      f"probed {sorted(_vendor_probe)}, inside the blob: {_vendor_leaked} — the exclusion in "
      "web_source.web_files() is not taking effect for these")

_vendor_text = "\n".join(open(f, encoding="utf-8", errors="replace").read() for f in _vendor_files)
_with_vendor = uncalled_routes(PATHS, BLOB + "\n" + _vendor_text)
check("  and the exclusion is LOAD-BEARING: counting the vendored tree would vouch for routes "
      "nothing here calls",
      len(_with_vendor) < len(FOUND),
      f"uncalled {len(FOUND)} excluded vs {len(_with_vendor)} included — no difference means the "
      f"exclusion protects nothing today; find out why before trusting this gate's number")

#: THE DIFFERENTIAL IS NAMED, NOT JUST COUNTED. The generated-types check above asserts only that the
#: number moves; that was enough there, because putting 29 routes back is visible in the totals. Here
#: it is two, and two is small enough that a DIFFERENT pair silently swapping in would leave every
#: check on this page green. So the pair is written down: if the vendored tree starts vouching for
#: something else, that is a new fact about the exclusion and it must be read, not absorbed.
#: `/projects/{pid}/workflow/{key}` left this set with WORKFLOW-DARK (2026-10-13): it is wired now,
#: so it is no longer vouched for by anything, vendored or otherwise.
_VENDOR_VOUCHED = {"/projects/{pid}/project-package/contents"}
check("  ...and it vouches for exactly the two routes REACH-VENDOR named",
      FOUND - _with_vendor == _VENDOR_VOUCHED,
      f"vendor vouches for {sorted(FOUND - _with_vendor)}, recorded {sorted(_VENDOR_VOUCHED)} — "
      "a route joining or leaving this pair is a change in what the vendored copies say about our "
      "API, and it needs a person")
#: AND THE EXCLUSION IS NAMED, NOT A PARENT-DIRECTORY MATCH -- the two checks below are the ones the
#: differential above cannot perform on itself. It asks what restoring the vendored text vouches for;
#: a FIRST-PARTY file wrongly excluded is absent from both sides of that subtraction, so it changes
#: nothing and is invisible. Concretely, with the first draft's `"/src/vendor/" in q`, a real caller
#: added under `apps/web/src/vendor/` for `/projects/{pid}/workflow/{key}` would be dropped from the
#: blob, the vendored copies would go on vouching for that same route, the difference would still be
#: exactly the recorded pair, and the route would stay frozen as uncalled while the client calls it.
#: Raised in review. *A differential over what an exclusion REMOVES says nothing about what it
#: removes WRONGLY.*
_VENDOR_DIR = os.path.join(_WEB_SRC, "vendor")
_MARKED = tuple(sorted(
    f"vendor/{d}/" for d in (os.listdir(_VENDOR_DIR) if os.path.isdir(_VENDOR_DIR) else [])
    if os.path.isfile(os.path.join(_VENDOR_DIR, d, "VENDOR.md"))))
check("the excluded packages are exactly the directories under `vendor/` carrying a `VENDOR.md` -- "
      "the list is literal so a deleted marker cannot change what the blob reads, and derived-checked "
      "so the list cannot drift from the tree",
      tuple(sorted(VENDORED)) == _MARKED,
      f"excluded {sorted(VENDORED)}, marked vendored {list(_MARKED)} — a package added to or removed "
      "from `vendor/` needs the tuple in `services/api/web_source.py` updated with it")


def _vendor_glob(pat, recursive=False):          # noqa: ARG001 -- signature must match
    """Three files under `vendor/`: the two vendored packages, and one that is NOT vendored."""
    if not pat.endswith("*.ts"):
        return []
    return [os.path.join(_WEB_SRC, "vendor", d, "f.ts")
            for d in ("massingifc", "massingpdf", "firstparty")]


#: The real `glob` is saved HERE rather than reused from the `.tsx` probe further down this file:
#: that binding does not exist yet at this point, and reaching forward to it crashed this block on
#: its first run. A fixture that restores from a name defined later restores nothing.
_unpatched_glob = _ws_glob.glob
_ws_glob.glob = _vendor_glob
try:
    _V_PROBE = [os.path.relpath(f, _WEB_SRC).replace("\\", "/") for f in web_files()]
finally:
    _ws_glob.glob = _unpatched_glob
check("  ...and a file under `vendor/` that is NOT one of them is still READ -- probed with a "
      "synthetic package the tree does not contain, because every real directory there is vendored "
      "and so the tree cannot tell a named exclusion from a parent-directory one",
      _V_PROBE == ["vendor/firstparty/f.ts"],
      f"kept {_V_PROBE} — expected only the non-vendored file; a parent-directory match drops all "
      "three and takes any future first-party caller under `vendor/` with it")

print(f"  vendored-tree exclusion worth {len(FOUND) - len(_with_vendor)} routes "
      f"({len(_vendor_files)} files, {len(_vendor_text):,} chars)")
print(f"  routes {len(PATHS)} · web source {len(BLOB):,} chars · uncalled by this rule {len(FOUND)}")

# --- the templated-stem leniency is PINNED, because it moves the number the wrong way ------------
#
# Every other correction in this file made the gate stricter. This one makes it more permissive, and
# the block above says why that is the dangerous direction: a change that lowers the uncalled count
# is rewarded by the ratchet and therefore not investigated. So the leniency is not trusted to be
# small — it is measured, and the routes it vouches for are named.
#
# `_STRICT` is what the rule said before `_templated_stem` existed. The difference must be exactly
# the six whose call sites were read, one line at a time, in `_templated_stem`'s docstring.
#: Stripped ONCE. The first draft called `strip_comments(BLOB)` inside the comprehension below, so a
#: 3.9 MB blob was re-stripped per candidate route — 943 times — and this gate became the slowest in
#: the suite at 72 s. One variable also guarantees all four checks below compare against the same
#: text as `uncalled_routes` did, which a repeated call only happens to do.
_CODE = strip_comments(BLOB)
_STRICT = {r for r in PATHS
           if len(_leaf(r)) >= MIN_SEGMENT and not leaf_is_called(_leaf(r), _CODE)}
_GAINED = sorted(_STRICT - FOUND)
_STEM_GAIN = [
    "/projects/{pid}/exports/cobie.xlsx", "/projects/{pid}/exports/qto.xlsx",
    "/projects/{pid}/exports/schedule.xlsx", "/projects/{pid}/exports/spaces.xlsx",
    "/projects/{pid}/schedule/gantt.svg", "/projects/{pid}/schedule/lob.svg",
]
check("the two leniencies together vouch for EXACTLY the ten routes whose callers were read",
      _GAINED == sorted(_STEM_GAIN + list(CALLED_VIA_TEMPLATED_EXT)),
      f"gained {_GAINED}, expected {sorted(_STEM_GAIN + list(CALLED_VIA_TEMPLATED_EXT))} — an "
      f"ELEVENTH route is not a smaller number, it is a route nobody has looked at being called "
      f"reachable")

#: ATTRIBUTED, because two mechanisms summing to the right total is not the same as each being right.
#: The pattern must account for the six and the named list for the two; swap them and the aggregate
#: above still passes while both instruments are wrong.
_BY_PATTERN = sorted(r for r in _GAINED
                     if r not in CALLED_VIA_TEMPLATED_EXT
                     and (_p := _templated_stem(r)) is not None and _p.search(_CODE))
check("  ...six of them through the STEM pattern, and the other four only through the named list",
      _BY_PATTERN == sorted(_STEM_GAIN),
      f"the pattern accounts for {_BY_PATTERN}, expected {sorted(_STEM_GAIN)}")

#: THE NAMED LIST'S OWN ROT CHECK. `KNOWN_UNCALLED` has one (a frozen route must still exist);
#: an allowlist asserting the OPPOSITE polarity — "this IS called" — needs the mirror of it, or it
#: outlives its caller exactly the way the six frozen entries outlived theirs. Each entry names the
#: call-site text that makes it true, and that text must still be in the source.
#: The named list is a POPULATION, so its size is asserted rather than described. The comment above
#: it carried a count for one release after that count stopped being true; this is the check that
#: sentence should have been. It is a ratchet with a stated direction: the list may grow as more
#: templated-extension routes gain callers, and each addition must bring its own evidence string,
#: which the staleness check below then holds to.
check("the templated-extension list is exactly the four routes measured at their call sites",
      len(CALLED_VIA_TEMPLATED_EXT) == 4,
      f"{len(CALLED_VIA_TEMPLATED_EXT)} entries — THIS LINE is where the count lives, so change the "
      f"4 here as part of adding or removing a route, and check the block comment above the dict "
      f"still reads true. Editing only the comment cannot satisfy this assertion")

_stale = sorted(r for r, ev in CALLED_VIA_TEMPLATED_EXT.items() if ev not in _CODE)
check("  ...and every named entry's CALL SITE is still there — this list can rot too",
      not _stale,
      f"no longer called: {_stale} — the evidence string is gone, so either the caller moved (update "
      f"the evidence) or the route is genuinely uncalled now (move it to KNOWN_UNCALLED)")

#: THE COUNTEREXAMPLE, AS AN ASSERTION RATHER THAN A SENTENCE.
#: `sheetSpecs.ts:149` builds `/projects/${pid}/drawings/sheet.${fmt}` and its type admits "dxf", so
#: a leniency that also allowed a templated EXTENSION would call this route reachable. Its only
#: caller `openSheet` is typed `(fmt: "svg" | "pdf")` and never passes "dxf". **A signature that
#: accepts a value is not a call site that passes one** — which is exactly the confusion the six
#: above were the other half of, and the reason this rule stops at the stem.
check("  ...and NOT for sheet.dxf, whose EXTENSION is templated but whose caller never passes 'dxf'",
      "/projects/{pid}/drawings/sheet.dxf" in FOUND,
      "sheet.dxf is being read as called — the leniency has reached the extension, and the route it "
      "now vouches for has no caller. Narrow it back to the stem.")
print(f"  templated-URL leniencies worth {len(_STRICT) - len(FOUND)} routes "
      f"({len(_BY_PATTERN)} by the stem pattern, {len(CALLED_VIA_TEMPLATED_EXT)} named; "
      f"{len(_STRICT)} uncalled under the literal-leaf rule alone)")

# --- the leaf rule's own boundary, asserted rather than described ---------------------------------
#
# `leaf_is_called` is the predicate the whole file rests on, and the three collisions recorded in
# KNOWN_UNCALLED above were each found by a route flipping rather than by anyone testing the rule.
# These four cases are the rule's contract: two say what it must REJECT (the collisions), two say
# what it must still ACCEPT (the shapes a real caller writes). Mutating the regex breaks one of each,
# which is the point — a boundary that only rejects is a boundary that has stopped finding callers.
check("the leaf rule rejects a leaf buried inside a longer identifier",
      not leaf_is_called("public", "const x = r.available_public.length")
      and not leaf_is_called("public", "const available$public = true")   # `$` is an identifier char
      and not leaf_is_called("public", "const public$draft = true")       # ...on this side too
      and not leaf_is_called("sourced", "fidelity.resourced")
      and not leaf_is_called("aggregate", "const aggregates = []"),
      "a substring match is back: an unrelated field name is vouching for a route again")
check("  ...and still accepts the shapes a real caller writes",
      leaf_is_called("public", "fetch(`/projects/${pid}/listings/${lid}/public`)")
      and leaf_is_called("plan.dxf", "openDrawing(`plan.dxf?${q.toString()}`)")
      # after the leaf, `$` starts an interpolated query string — 19 live callers look like this
      and leaf_is_called("k1-pack", "this.json(`/projects/${pid}/k1-pack${q}`)"),
      "the boundary has tightened past what the client actually writes — `openDrawing(`plan.dxf…`)` "
      "names the leaf with no slash in front of it, and requiring one freezes three live callers")

# THE SEGMENT RULE'S OWN BOUNDARY, added 2026-09-11 with the rule. The four cases above are about
# what surrounds the leaf CHARACTER by character; these are about WHERE it is allowed to be found at
# all, which is the class that let `/cost/datasets/import` ship unreachable and made product copy
# unwritable. Same shape as above: what it must reject, and what it must still accept.
check("  a real caller's URL shapes stay reachable under the positive lookahead",
      leaf_is_called("import", '"/cost/datasets/import"')
      and leaf_is_called("import", "'/cost/datasets/import'")
      and leaf_is_called("import", '`${base}/cost/datasets/import`')
      and leaf_is_called("import", '"/cost/datasets/import?vintage=2026"')
      and leaf_is_called("import", '"/cost/datasets/import#top"')
      and leaf_is_called("import", '"/cost/datasets/import/dry-run"')
      and leaf_is_called("import", '`/cost/datasets/import${qs}`')
      and leaf_is_called("plan.dxf", '`/projects/${pid}/exports/plan.dxf`'),
      "the positive lookahead has lost a call shape the client really writes — every route whose "
      "leaf is written this way would be reported uncalled, and the gate would be measuring itself")

check("  ...and rejects a leaf that is only a word in a sentence or a bare keyword",
      not leaf_is_called("import", "import { toast } from './feedback';")
      and not leaf_is_called("import", 'toast("Building the offline public cost vintage…")')
      and not leaf_is_called("public", 'row("Share", "The public read-only page for this token.")')
      and not leaf_is_called("notices", "// the one nobody notices has drifted")
      and not leaf_is_called("import", '"/projects/${pid}/schedule/import-xer"')
      # A BARE `}` IS NOT A PATH BOUNDARY. Review found this in the first draft of the rule: `}`
      # was accepted unconditionally, so any string carrying one in front of the leaf vouched for
      # the route -- a fail-open hole inside the fix for a fail-open hole.
      and not leaf_is_called("import", 'label("not a URL }import")')
      and not leaf_is_called("import", 'const s = `${base}import`;')
      # NOR IS A COLON, `@`, `;`, `~` OR `%`. Review's second finding on the same rule: the negative
      # lookahead named the characters a segment may NOT be continued by, so every character nobody
      # thought of ended a segment -- and prose puts one there constantly. These five are the
      # examples; the fix was the polarity, not the five. See `_SEGMENT`.
      and not leaf_is_called("import", '"import: offline baseline"')
      and not leaf_is_called("import", '"import;x"')
      and not leaf_is_called("import", '"import@host"')
      and not leaf_is_called("import", '"import~1"')
      and not leaf_is_called("import", '"import%20now"')
      and not leaf_is_called("packs", '"packs failed: ${(e as Error).message}"'),
      "a route is being vouched for by English or by a keyword again — the class that hid "
      "/cost/datasets/import behind 2,223 occurrences of the TypeScript `import` keyword")
check("  ...while a URL written any of the ways this client writes one still counts",
      leaf_is_called("import", 'this.json("/cost/datasets/import", { method: "POST" })')
      and leaf_is_called("import", "this.json(`${base}/cost/datasets/import`)")
      # a leaf that OPENS a fragment, which is why the quotes must be stripped before anchoring
      and leaf_is_called("plan.dxf", "openDrawing(`plan.dxf?${q}`)")
      and leaf_is_called("k1-pack", "this.json(`/projects/${pid}/k1-pack${q}`)"),
      "the segment rule has tightened past a real call site — the first draft of this rule anchored "
      "against the text WITH its quote attached, so no leading-fragment caller could ever match")

new = sorted(FOUND - KNOWN_UNCALLED)
check("NO NEW UNREACHABLE ROUTE — a route the product cannot call is a feature nobody can use",
      not new,
      f"{len(new)} new: {new[:6]} — either give it a client caller, or add it to KNOWN_UNCALLED "
      f"with a reason. NOTE: a passing run does NOT mean the {len(KNOWN_UNCALLED)} frozen routes are "
      "fine; they are frozen because they existed when this gate was written, not because anyone "
      "judged them acceptable.")

# The OTHER direction, and it was a bare `print` until 2026-08-20 — so the allowlist could rot
# indefinitely while the run stayed green. Its sibling `test_reachable.py` states the principle this
# file was missing: "a KNOWN_UNREACHABLE that becomes reachable ALSO fails — so the list cannot
# quietly rot into a fiction". A frozen entry that nothing matches any more is either a route that
# gained a caller (good news the list should record) or one that was renamed or deleted (a stale
# name pre-authorising whatever reuses it). Both need a human; neither should print and pass.
gone = sorted(KNOWN_UNCALLED - FOUND)
check("no frozen route has quietly become called or vanished — the allowlist cannot rot",
      not gone,
      f"{len(gone)}: {gone[:6]} — if it now has a caller, delete the entry; if the path changed, "
      "update it. Leaving it freezes a name that no longer refers to anything.")

# A SECOND blind spot, measured 2026-08-31 while wiring ASSET-VERIFY, and recorded here rather than
# worked around. `/asset-rights/verify` has NO web caller and is invisible to this gate in **both**
# directions: the leaf `verify` occurs in 25 unrelated web files, so the rule reads it as called —
# and for the same reason it cannot be added to `KNOWN_UNCALLED` either, because the frozen check
# would immediately report it as "quietly become called". A route this rule can neither flag nor
# freeze is one it has no opinion about, and saying so is better than a green tick that means
# nothing.
#
# It has no client caller **by design**: the party who verifies a release is whoever received the
# `.mass`, using their own tooling — the same shape as `/auth/cloud/callback`, whose entry above
# records that it must not have one. A `verifyRelease()` method was written for the client and then
# deleted: nothing in the UI called it, so it would have been an unwired client method added to
# satisfy a reachability check — the exact defect ASSET-VERIFY exists to remove, introduced while
# removing it.
#
# The underlying coarseness is `leaf not in code`, a bare substring test. Measured alternatives, if
# anyone takes this on: matching `/leaf` flags **43** further routes, and a word-boundary match
# flags **5** (`/pipeline/allocate`, `/projects/{pid}/coordination/stale/recheck`,
# `/projects/{pid}/model/columnar/aggregate`, `/projects/{pid}/modules/{key}/aggregate`,
# `/structure/recommend`). That list is left AS MEASURED on the day it was measured, even though
# `/coordination/stale/recheck` has since been wired: it is a record of one measurement, and
# editing it to stay current would destroy the only evidence of what the coarse rule was hiding.
# Both are more accurate than what runs today; neither belongs in a release
# about signed manifests, and each needs those routes triaged rather than bulk-frozen.
check("the ASSET-VERIFY blind spot is still a blind spot, not silent coverage",
      "/asset-rights/verify" not in FOUND and "/asset-rights/verify" not in KNOWN_UNCALLED,
      "if this now fails, the matcher changed — re-triage /asset-rights/verify rather than "
      "assuming the green tick above ever meant it was reachable")

# A SIXTH INSTANCE, 2026-09-11, and it is the first one a PULL REQUEST CREATED rather than found.
# `/benchmarks/vendors` sat in KNOWN_UNCALLED above from the day this gate was written. LEDGER-BROWSE
# wired `/connections/{cid}/erp/{entity}` and `/connections/{cid}/quickbooks/{entity}`, whose entity
# list is `["accounts", "vendors", "bills"]` (`apps/web/src/connections/ledgerBrowse.ts`) — so
# `/connections/{cid}/erp/vendors` is now a URL this client genuinely builds, the leaf `vendors` is
# genuinely called, and the rot check immediately reported `/benchmarks/vendors` as "quietly become
# called". It has not. Its five `/benchmarks/*` siblings all have client methods; it still has none.
#
# This is the `check` collision above — a leaf colliding with a REAL SIBLING ROUTE, not with prose —
# but arriving from the other end, and that difference is the reason it is worth its own paragraph:
#
#   **WIRING ONE ROUTE CAN BLIND THIS GATE TO A DIFFERENT ONE.** Reachability work is supposed to be
#   monotone — each sprint lights another route and the dark set shrinks. It is not. A new URL adds a
#   segment to the corpus, and any dark route sharing that last segment silently leaves the gate's
#   sight in the same commit. The dark set can shrink by one and lose visibility of another, and the
#   run still goes green.
#
# The one mercy is timing: because the rot check fails in BOTH directions, the loss surfaces in the
# pull request that caused it rather than years later. That check earned its keep here — it was a
# bare `print` until 2026-08-20, and under that version this route would have dropped out of the
# frozen list with no output at all.
#
# So it moves out of KNOWN_UNCALLED and is asserted to be in NEITHER set, exactly as with
# `/asset-rights/verify` and the two jurisdiction routes.
#
# **AND IT NOW HAS A CALLER** -- `vendorScorecards` in `apps/web/src/api/cost.ts`, rendered by the
# vendor-scorecard section of `apps/web/src/portal/panels/analytics.ts`, with its wording rules in
# `apps/web/src/portal/panels/vendorScorecard.ts`. VENDOR-SCORECARD wired it deliberately, in the
# pull request that blinded the gate to it, so the blind spot's SUBJECT is gone rather than only its
# record. The two assertions below pass unchanged either way, which is the whole point of leaving
# them here: **this gate could not see the route dark and cannot see it wired.** Its verdict was, and
# remains, no verdict -- exactly as the jurisdiction pair above records. Do not read these PASSes as
# coverage. What proves the wiring is `apps/web/src/api/clientCallers.test.ts`, which refuses an
# unused client method, plus `apps/web/src/portal/panels/vendorScorecard.test.ts`.
check("the LEDGER-BROWSE collision is still a blind spot: /benchmarks/vendors",
      "/benchmarks/vendors" not in KNOWN_UNCALLED,
      "re-triage /benchmarks/vendors rather than re-freezing it — while a sibling route's URL ends "
      "in `vendors`, this rule cannot tell a caller of one from a caller of the other")
# **This check was FAIL-OPEN on its first draft and a review bot caught it.** It read
# `"/benchmarks/vendors" in FOUND or leaf_is_called(...)`. `FOUND` is the set of routes the rule
# flags as UNCALLED, so the left operand is true exactly when the collision is **gone** — an
# assertion named "the collision is REAL" that passed in the state it exists to exclude, and an `or`
# that cannot fail in the direction that matters. *The blind-spot record was itself guarded by a
# check that could not see its own subject*, which is the class the whole file is about, written
# into the entry documenting the class. Both conditions are now required.
check("  ...and the collision is REAL, not a guess: the rule does read that leaf as called",
      "/benchmarks/vendors" not in FOUND and leaf_is_called("vendors", _CODE),
      "the vouching URL is gone — if `ledgerBrowse.ts` no longer offers a `vendors` entity, "
      "/benchmarks/vendors is visible again and belongs back in KNOWN_UNCALLED")

# A THIRD AND FOURTH INSTANCE, measured 2026-09-11 while triaging the eight routes UNREACHED-IMPORT
# froze. R23-JURISDICTION-PACKS is dark in **five** routes, not the three this file freezes. The
# library, import and delete routes are in KNOWN_UNCALLED above; the two that CONSUME a pack --
# `/projects/{pid}/jurisdiction/requirements` and `/projects/{pid}/jurisdiction/check` -- have no
# client caller either, and this rule reads both as reachable. So the frozen list does not merely
# fail to judge what it holds; on this feature it also UNDERCOUNTS it, and a reader taking the three
# as the extent of the gap would wire an import path whose only consumers are still unreachable.
#
# They are invisible for two DIFFERENT reasons, which is why both are recorded rather than one
# standing for the pair:
#   * `check` collides with a REAL SIBLING ROUTE. `apps/web/src/api/model.ts` builds
#     `/projects/${pid}/standards/check` and `/projects/${pid}/rebar/check`, so the leaf is genuinely
#     called -- by something else. No prose is involved and no amount of tidying the source removes
#     it: two routes sharing a last segment is a normal thing for an API to do.
#   * `requirements` collides with UNRELATED TEXT -- a TypeScript union member `"requirements"` in
#     `apps/web/src/vendor/massingpdf/plugins/specs.ts`, which is a spec-PDF view mode and has
#     nothing to do with jurisdictions. That is the `/proforma/renovation` shape asserted below,
#     found a second time.
# The first is the more interesting of the two, because the docstring's stated blind spot is about
# coincidence with *text*, and this one is a collision with a *route*. A leaf is not a name.
#
# Neither can be frozen in KNOWN_UNCALLED -- the rot check above would immediately report them as
# "quietly become called" -- so, exactly as with `/asset-rights/verify`, the honest instrument is to
# assert that they remain outside both sets.
#
# **BOTH NOW HAVE CALLERS** (`apps/web/src/api/jurisdiction.ts`, called from
# `apps/web/src/portal/panels/jurisdictionPanel.ts`), and the assertions below still pass unchanged
# -- which is exactly what makes the point worth leaving here. The gate could not see these routes
# dark and cannot see them wired either; its verdict on them was, and remains, no verdict. Do not
# read the two PASSes below as coverage of this feature. What proves the wiring is
# `apps/web/src/api/clientCallers.test.ts`, which refuses an unused client method, plus the panel
# tests -- not this file.
for _r in ("/projects/{pid}/jurisdiction/requirements", "/projects/{pid}/jurisdiction/check"):
    check(f"the R23-JURISDICTION-PACKS blind spot is still a blind spot: {_r}",
          _r not in FOUND and _r not in KNOWN_UNCALLED,
          "if this fails the matcher changed or the vouching text moved -- re-triage the route "
          "rather than assuming this gate ever had an opinion about it")

# A FIFTH INSTANCE, measured 2026-09-11 while wiring ENV-WIND, and it is invisible for a THIRD
# reason again -- not a collision with text (`requirements`), not a collision with a sibling route
# (`check`), but a leaf too SHORT to be looked at. `MIN_SEGMENT = 5` above drops any route whose last
# static segment is under five characters, and `wind` is four. `/projects/{pid}/env/wind` was
# therefore never in this gate's population at all: not in FOUND, not flaggable, not freezable.
#
# The paragraph at `MIN_SEGMENT` says those routes are "otherwise still unmeasured" and asks for a
# re-derivation rather than trust. **This is that re-derivation, and it holds one sound half.**
#
# 115 of 949 routes fall below the threshold. For 108 of them the leaf DOES occur somewhere in the
# web source -- and that means nothing: `due`, `acs`, `eot` are ordinary words, which is the whole
# reason the threshold exists. But the rule's coarseness runs in ONE direction only. A leaf that
# appears NOWHERE cannot be being called, however short it is; absence is conclusive where presence
# is not. So the seven below are not "probably dark" -- they are dark on the same evidence the main
# rule uses, and freezing them is a real ratchet rather than a number to look at.
#
# It may SHRINK and never grow. A wired route leaves the set by putting its leaf into the source,
# which is what ENV-WIND just did: this list held eight until `envWindScreen`
# (`apps/web/src/api/designPerformance.ts`) landed, called from the wind section of
# `apps/web/src/portal/panels/designMetrics.ts`.
#
# What it does NOT claim: that the other 108 are reachable. This gate has no opinion about them and
# neither does this check. *A sound half of a coarse rule is worth extracting; announcing the other
# half as covered is how a green tick comes to mean nothing.*
CONFIRMED_DARK_SHORT_LEAF = {
    #: The SAML assertion-consumer endpoint. Must have no web caller -- the IdP POSTs the assertion
    #: here, exactly like `/auth/cloud/callback` above. Not parked work.
    "/auth/saml/acs",
    #: Scheduler polls. `/routines/due` and its per-project sibling are read by the server-side
    #: runner, not by a browser.
    "/routines/due", "/projects/{pid}/routines/due",
    #: `/projects/{pid}/cost/g702` and `/cost/g703` LEFT this set in PAY-APP-SCREEN. They sat here
    #: with the note that "a screen that renders the payment application from data rather than
    #: downloading it would use these; none exists yet" — and that note was the whole entry: it named
    #: the missing work, and nothing ever came back to read it. `payAppReviewModal` in
    #: `apps/web/src/portal/panels/payAppReviewPanel.ts` now calls both through `g702`/`g703` in
    #: `apps/web/src/api/cost.ts`, from the "Review pay app" button in the Owner billing card.
    #:
    #: **What it cost to leave them here is measurable.** The over-billing defect PAY-APP fixed lived
    #: in G702 line 7, and line 7 could only be seen inside a PDF blob — so a wrong zero there was
    #: invisible until the next draw re-billed the whole job. *A ratchet entry that records a missing
    #: SCREEN is recording a missing pair of eyes, not just a missing caller.*
    #: `/connections/{cid}/erp/{entity}` LEFT this set in LEDGER-BROWSE — `connectionLedger` in
    #: `apps/web/src/api/connections.ts`, called from the "Books" action in
    #: `apps/web/src/connections/connectionsUI.ts`. Its QuickBooks sibling
    #: `/connections/{cid}/quickbooks/{entity}` was dark for the whole time it sat here and was
    #: never in this set NOR in KNOWN_UNCALLED: a ten-character leaf IS assessed by the main rule,
    #: and the rule believed it called off the word "quickbooks" in a connection-TYPE `<select>`.
    #: **The two halves of one feature were concealed by a list and by a vocabulary word** — the
    #: short-leaf ratchet at least records what it is hiding; `leaf_is_called` records nothing,
    #: which is why its false negatives are the more expensive kind.
    #:
    #: `/projects/{pid}/schedule/eot` LEFT this set in R40-EOT — `scheduleEot` in
    #: `apps/web/src/api/schedule.ts`, called from `apps/web/src/portal/panels/eotClaimPanel.ts`.
    #: It is worth recording what that cost, because the two halves of R40-EOT hid in two different
    #: places: this one was invisible for being three characters long, while its sibling
    #: `/schedule/eot/sourced` was frozen in KNOWN_UNCALLED above and could have been read any day.
    #: **One feature, two concealments, two different lists** — reading either alone would have
    #: wired half a claim.
    #:
    #: CLASSIFY-DARK, 2026-10-12, is the same shape at THREE and is the reason that paragraph is
    #: not a curiosity. `POST /projects/{pid}/classify/plan` was never in this set either, and for
    #: the worse of the two reasons: its leaf `plan` is under `MIN_SEGMENT`, so the main rule does
    #: not assess it — and it is also not in `_SHORT_DARK`, because the word "plan" is written all
    #: over this tree (`planPaneSelection`, `egressPlanUrl`, `planSteps`). *A short leaf that
    #: collides with a common word is hidden twice: once from the rule that would have flagged it
    #: and once from the ratchet that records what the rule cannot see.* Its two siblings were in
    #: `KNOWN_UNCALLED` and `LEAF_COLLISION_BLIND` — three parts of one capability, three records,
    #: and the only one with no record at all was the POST that writes.
}
_SHORT = {r for r in PATHS if len(_leaf(r)) < MIN_SEGMENT}
_SHORT_DARK = {r for r in _SHORT if not leaf_is_called(_leaf(r), _CODE)}
check("the sub-MIN_SEGMENT population is bounded and known, not an unexamined remainder",
      len(_SHORT) <= 130,
      f"{len(_SHORT)} of {len(PATHS)} routes now have a leaf under {MIN_SEGMENT} characters — if the "
      "threshold moved or a family of short-leaf routes landed, re-derive the dark subset below "
      "rather than widening this bound")
check("  no NEW route is confirmed-dark by absence — this ratchet only comes down",
      not (_SHORT_DARK - CONFIRMED_DARK_SHORT_LEAF),
      f"newly dark: {sorted(_SHORT_DARK - CONFIRMED_DARK_SHORT_LEAF)} — a short leaf hides a route "
      "from the main rule, so wire it or record here why it must stay callerless")
_LEFT = sorted(CONFIRMED_DARK_SHORT_LEAF - _SHORT_DARK)
if _LEFT:
    print(f"  (ratchet down: {_LEFT} left the confirmed-dark set — delete the entries above)")

# The stated blind spot, asserted so it cannot be quietly forgotten.
check("the rule's known FALSE NEGATIVE still holds: /proforma/renovation is NOT flagged",
      "/projects/{pid}/proforma/renovation" not in FOUND,
      "renovation is now flagged — if the IEBC prose in viewer/app.ts changed, update the docstring")
# Its siblings WERE flagged when this gate was written — that is how the family was found. Both
# gained client methods in SCALE-SEAM ⑧ (`apps/web/src/api/proforma.ts`), so the rule no longer
# flags them and they have been removed from KNOWN_UNCALLED. **A ratchet that only ever comes down
# is the point**, so this now asserts they stay reachable rather than that they stay broken —
# otherwise the gate would demand the defect it exists to remove.
check("  the siblings that motivated this gate are STILL reachable — the fix must not regress",
      not ({"/projects/{pid}/proforma/rollover", "/projects/{pid}/proforma/income-basis"} & FOUND),
      "a /proforma sibling lost its client caller again; see api/proforma.ts")

# A SEVENTH INSTANCE, measured 2026-09-12 (COST-CALIBRATE), and it is the first that is a CLASS
# rather than a coincidence. The five below were found by screening every route whose leaf this rule
# reads as called but which never appears path-shaped anywhere in the web source. Each one is
# vouched for by THE SAME WORD IN A DIFFERENT SENSE:
#
#   /bsdd/class                            <- ~1,756 `class="..."` HTML attributes. The only two
#                                             `bsdd` occurrences in non-generated web source are a
#                                             RESPONSE FIELD named `bsdd` (`api/model.ts`, read in
#                                             `portal/panels/standards.ts`) -- not a path.
#   /proforma/provenance                   <- `ProformaResult.provenance`, a FIELD (`api/types.ts`).
#   /proforma/scenarios/{sid}/provenance   <- the same field. `api/proforma.ts` builds twenty paths
#                                             and neither of these is among them.
#   /projects/{pid}/cost/calibration       <- 85 hits of PDF-takeoff SCALE calibration under
#                                             `vendor/massingpdf/`, a different trade entirely.
#   /projects/{pid}/workflow/{key}         <- `workflow` as an ordinary domain noun, 70 hits, and
#                                             not one `/workflow/` path build.
#
# The earlier instances were each explained by their own accident -- a sibling route, a union
# member, a short leaf. This one is not an accident: **a route leaf that is also a common domain
# noun will be vouched for by the noun**, every time, and this API has a lot of them. The rule is
# matching a STRING without matching its ROLE, and the four categories above (attribute name, field
# name, other-domain jargon, plain English) are not a list anyone can finish.
#
# `/projects/{pid}/cost/calibration` LEFT this class the day it was written: `costCalibration` in
# `apps/web/src/api/cost.ts` is called from the "Calibrate from this job" button in
# `apps/web/src/portal/panels/budget.ts`. It was worth building rather than recording because its
# absence had a consequence a person could name -- `docs/roadmap-completed.md` records "cost
# calibration (475)" as SHIPPED, and no user has ever been able to reach it in the sixty-odd
# releases since. *A completed-roadmap entry is a claim about an engine; it was read as a claim
# about reach, and nothing distinguishes the two.*
#
# The other four stay here, frozen exactly as `/asset-rights/verify` and the jurisdiction pair are:
# not in FOUND (the rule reads their leaves as called) and not freezable in KNOWN_UNCALLED (the rot
# check would immediately report them as "quietly become called").
#
# **THREE of them are unread; the fourth was read and is a DUPLICATE, not a hole.** *(Count
# superseded 2026-09-12 -- one of the three was wired; see the SCENARIO-SOURCES note below the
# paragraph. Left standing rather than rewritten because the sentence after it is a record of a
# correction, and editing the number in place would destroy what it is a record OF.)* That correction
# is recorded rather than quietly applied, because the line above said "nobody has read them" and
# was falsified by the next thing its own author did. `/proforma/provenance` is R24-TRACE-UI ② --
# `routers/proforma.py` returns `_provenance.derive(declared_from(a), solve(...))`, the
# DECLARED-vs-DEFAULTED shape that `POST /proforma/solve` already returns in its own `provenance`
# field and that `apps/web/src/proforma/provenanceLine.ts` already renders. A client holding a solve
# result already has this data, so wiring it would add a second way to ask one question.
#
# It stays in this list because the list's claim is about VISIBILITY, not about debt: the rule still
# cannot see it, and that is what the checks below assert. But it is not a gap, and a reader taking
# all four as gaps would build something the product already has. *The `/projects/{pid}/georeference`
# case again -- a dark route can be a duplicate rather than a hole, and the gate cannot tell the
# difference.* `/proforma/scenarios/{sid}/provenance` has since been WIRED (SCENARIO-SOURCES), so
# what is left unread is `/bsdd/class` and `/projects/{pid}/workflow/{key}`.
# *(Superseded 2026-09-12: `/bsdd/class` was wired by BSDD-LOOKUP, leaving
# `/projects/{pid}/workflow/{key}` as the only unread entry. Left standing rather than edited for the
# reason the bracket above it gives -- this run of sentences is a RECORD of successive corrections,
# and rewriting each one in place would erase the thing it documents.)*
#: **`/proforma/scenarios/{sid}/provenance` LEFT THIS SET IN SCENARIO-SOURCES**, and it was the one
#: worth building rather than recording: the engine behind it (`assumption_provenance.py`) names WHICH
#: of a deal's material assumptions carry a document citation and which carry none, and an investment
#: committee was acting on returns whose inputs nobody could trace. `scenarioProvenance` in
#: `apps/web/src/api/proforma.ts` is called from the Finance home, beside the IRR it qualifies.
#:
#: Three remain. One of them is READ AND TRIAGED rather than unread -- see the note above -- and two
#: are genuinely unexamined.
#:
#: **`/bsdd/class` LEFT THIS SET IN BSDD-LOOKUP.** `bsddClass` and `bsddSearch` in
#: `apps/web/src/api/ids.ts` back a lookup card in `apps/web/src/portal/panels/standards.ts`: search
#: the dictionary, open a class, read the properties it defines. It was worth building because the
#: same panel already scored *what fraction* of the model carries a bSDD URI and offered no way to
#: look one up -- a coverage number with no means of closing the gap it reports.
#:
#: **And finding it forced two corrections to this section, both about the list rather than the
#: routes.**
#:
#: FIRST: `/bsdd/search` was never in this list, and it is the IDENTICAL case -- same route group,
#: same absent `/bsdd/` fragment, leaf vouched by the English word "search". The screen that produced
#: the five above is described as covering "every route whose leaf this rule reads as called but
#: which never appears path-shaped anywhere in the web source". Re-running exactly that query returns
#: **twenty-six** routes; this list named three of them. Most of the rest are legitimately
#: web-callerless -- `/scim/v2/Users` is for an identity provider, `/bcf/2.1/projects` for external
#: BIM tools -- so twenty-six is an upper bound on candidates and not a defect count. But the gap
#: between "derived by screening every route" and "three entries" is the thing: *a list that
#: DESCRIBES itself as derived, and is in fact hand-curated, reads exactly like a complete one.* The
#: remaining candidates are not triaged here; that is filed as its own axis rather than smuggled into
#: a wiring change.
#:
#: SECOND, and worse: **nothing here could have noticed.** The three per-entry checks below assert
#: the blind spot PERSISTS, and all three stay green after a route is wired -- measured, by wiring
#: `/bsdd/class` and re-running this file unchanged. A fourth check now probes for a real caller and
#: reds when one appears, with a positive control so it cannot pass by measuring nothing.
#: **`/projects/{pid}/workflow/{key}` LEFT THIS SET IN REACH-VENDOR (2026-09-23), and it left by a
#: route none of the corrections above anticipated: the VOUCHING TEXT was deleted rather than the
#: route wired.** Excluding `apps/web/src/vendor/**` from the blob takes it straight into
#: `KNOWN_UNCALLED` -- the rule can see it now, and what it sees is a route with no caller. The
#: entry's reason line said "`workflow` as an ordinary domain noun, 70 hits"; a large share of those
#: hits were `vendor/massingifc`'s clash-and-review vocabulary, which is the same accident as
#: `/projects/{pid}/cost/calibration`'s 85 hits under `vendor/massingpdf/` one paragraph up. *Two
#: entries in a five-entry list shared a cause the list described as "not an accident" and then
#: characterised as plain English.*
#:
#: **What is left is ONE entry, and it is the entry that was READ.** `/proforma/provenance` is the
#: triaged duplicate described above -- a second way to ask a question `POST /proforma/solve` already
#: answers. So this list no longer holds any unexamined route, and a reader should not take its
#: length as a debt count in either direction: it is a record of what this rule cannot see, and today
#: that is one route somebody decided not to build.
LEAF_COLLISION_DARK = (
    "/proforma/provenance",
)


def _wired_probe(route: str) -> str:
    """The substring a real client caller building `route` must contain.

    The longest run of consecutive STATIC segments ending at the last static one, plus a trailing
    slash when the route continues into a template. `/bsdd/class` -> `bsdd/class`;
    `/projects/{pid}/workflow/{key}` -> `workflow/`. Deliberately not the leaf alone: `provenance`
    alone is carried by `/proforma/scenarios/{sid}/provenance`, a DIFFERENT route that IS wired,
    and conflating the two is the very collision this section is about.
    """
    segs = [x for x in route.split("/") if x]
    last_static = max((i for i, x in enumerate(segs) if not x.startswith("{")), default=-1)
    run: list[str] = []
    for i in range(last_static, -1, -1):
        if segs[i].startswith("{"):
            break
        run.insert(0, segs[i])
    probe = "/".join(run)
    return probe + "/" if last_static < len(segs) - 1 else probe


#: WHAT MAY PRECEDE THE PROBE, and what may follow it. Added 2026-10-13, and the reason is that
#: `_wired_probe` above fixed the *leaf-is-a-suffix* half of its own collision and left BOTH ENDS
#: of the probe open to a plain substring test. The docstring says the leaf alone will not do
#: because `provenance` is carried by a longer route; the probe it returns was then matched with
#: `in`, which carries exactly the same way.
_PROBE_LEAD = r"(?:(?<=/)|(?<=\x00))"
#: `/` is NOT here, and that is the whole point: a route ending at a static segment is built by a
#: caller who writes nothing more of the path. A `/` after the probe means the literal is a
#: DIFFERENT, LONGER route. `${` is admitted because the query string is interpolated
#: (``/projects/${pid}/k1-pack${q}``) — the same asymmetry `_SEGMENT` records, for the same reason.
_PROBE_TAIL = r"(?=\x00|[?#]|\$\{)"


@functools.lru_cache(maxsize=2048)
def _PROBE_RX(probe: str) -> "re.Pattern[str]":
    """The probe occupying a whole path position: it opens a literal or follows a `/`, and — when
    the route ends at a static segment — nothing continues the path after it."""
    tail = "" if probe.endswith("/") else _PROBE_TAIL
    return re.compile(_PROBE_LEAD + re.escape(probe) + tail)


def probe_is_built(probe: str, literals: str) -> bool:
    """Does any string literal in the client actually build this path?

    **This was `probe in literals` until 2026-10-13, and it was wrong at BOTH ENDS.** Measured over
    the whole tree the day it changed: **6 routes** that this rule reported as wired have no caller
    at all, and **0** routes lose one. Both of `_blind_spot`'s controls are unmoved.

    The two ends fail for different reasons, which is why both are asserted below rather than one
    standing for the pair:

    * **No leading boundary.** `/templates/{tid}` probes for `templates/`, and
      `/projects/${pid}/view-templates/${tid}/resolve` contains it. That is `available_public`
      vouching for the leaf `public` — the collision `leaf_is_called` spent 2026-09-11 removing —
      re-appearing inside the function written to replace the leaf test. *A fix that moves the
      question one segment up inherits every boundary bug of the question it replaced.*
    * **No trailing boundary.** `/projects/{pid}/design/standards` probes for `design/standards`,
      and its own sibling `/projects/${pid}/design/standards/check` contains it. So **wiring a
      route vouches for every shorter route on its path**, and the shorter one leaves the blind
      spot in the same commit — the LEDGER-BROWSE finding above, one layer down, in the probe
      added to be immune to it.

    The trailing half is the one that cost a false alarm to find: DESIGN-STD-DARK wired
    `/design/standards/check` and the ratchet immediately reported its *sibling* as "quietly become
    called", asking for a correct entry to be deleted. **A fail-open rule guarded by a ratchet
    reports the wrong route, and the instruction it prints is to make the tree worse.**

    The other four were never frozen and never flagged, so nothing had ever reported them: an
    import path in the vendored tree (`../vendor/massingpdf/plugins/search`) vouched for `/plugins`,
    and three routes were vouched for by their own longer siblings. *The ratchet can only fail on
    the entries somebody already wrote down; a silent vouch on a route nobody listed is invisible
    to it* — the registry lesson `test_gap_records.py` records, arriving here as a boundary bug.
    """
    return _PROBE_RX(probe).search(literals) is not None


#: The six shipped vouching literals, FROZEN rather than re-read from the tree, so the proof that
#: the rule rejects them is a claim about a measurement rather than about today's source. Each is
#: the real literal that was vouching on 2026-10-13, with the route it falsely vouched for.
_PROBE_FALSE_VOUCHES: tuple[tuple[str, str], ...] = (
    ("benchmarks", "/benchmarks/vendors"),
    ("plugins", "../vendor/massingpdf/plugins/search"),
    ("design/standards", "/projects/${pid}/design/standards/check"),
    ("doctext", "/projects/${pid}/doctext/${encodeURIComponent(docId)}/source"),
    ("verification", "/projects/${pid}/verification/coverage"),
    ("templates/", "/projects/${pid}/view-templates/${encodeURIComponent(tid)}/graphics"),
)
#: Call shapes a REAL caller writes. A boundary that only rejects is a boundary that has stopped
#: finding callers — the contract `leaf_is_called`'s four cases state, restated for the probe.
_PROBE_REAL_CALLS: tuple[tuple[str, str], ...] = (
    ("bsdd/search", "/bsdd/search"),
    ("benchmarks", "/benchmarks"),
    ("design/standards", "/projects/${pid}/design/standards"),
    ("k1-pack", "/projects/${pid}/k1-pack${q}"),
    ("verification", "/projects/${pid}/verification?status=open"),
    ("templates/", "/templates/${encodeURIComponent(tid)}"),
    ("workflow/", "/projects/${pid}/workflow/${key}"),
)

def _blob_of(*bodies: str) -> str:
    """One `string_blob`-shaped corpus from literal bodies, so the fixtures below are matched
    exactly the way the tree is — NUL-separated AND NUL-terminated."""
    return _NUL + _NUL.join(bodies) + _NUL

_vouched = [(p, lit) for p, lit in _PROBE_FALSE_VOUCHES if probe_is_built(p, _blob_of(lit))]
check("the wired-probe rejects a longer route's URL that merely CONTAINS this route's path",
      not _vouched,
      f"vouching again: {_vouched} — the probe is back to a substring test at one end or the "
      "other, and every route whose path is a prefix of a wired sibling's is being reported "
      "reachable with no caller")

_missed = [(p, lit) for p, lit in _PROBE_REAL_CALLS if not probe_is_built(p, _blob_of(lit))]
check("  ...and still finds the shapes a real caller writes",
      not _missed,
      f"no longer found: {_missed} — the boundary has tightened past the client's own call sites, "
      "so 'no client builds it' has become a sentence that cannot come out false")

#: PROOF OF REACH. Both arms above pass under rules that are wrong in one direction only, so the
#: pre-fix rule is reinstated here and must re-find EVERY one of the six. Asserting that the fixed
#: rule is quiet is not asserting that the broken one was loud.
_replay = [p for p, lit in _PROBE_FALSE_VOUCHES if p in _blob_of(lit)]
check("  ...and the pre-fix substring rule re-finds all six shipped false vouches",
      len(_replay) == len(_PROBE_FALSE_VOUCHES) == 6,
      f"the replay found {len(_replay)} of {len(_PROBE_FALSE_VOUCHES)} — the frozen literals no "
      "longer reproduce what shipped, so the two arms above are proving nothing")
for _r in LEAF_COLLISION_DARK:
    check(f"the LEAF-COLLISION blind spot is still a blind spot: {_r}",
          _r not in FOUND and _r not in KNOWN_UNCALLED,
          "if this fails the matcher changed or the vouching word moved -- re-triage the route "
          "rather than reading the green tick above as coverage")

# --- the blob must be read through `strip_comments`, and the verdict must not depend on FILE ORDER
# A backtick left unpaired in a COMMENT opens a phantom template literal that closes at the next
# comment's backtick. Everything between is then emitted by `string_blob` as one body with its inner
# quotes intact, so a leaf whose vouching occurrence is a quoted word loses the NUL that anchors
# "opens a string" and reads as uncalled. This fixture is the failure reduced to four lines, and it
# is deterministic: it does not depend on anything in the tree.
_BACKTICK_FIXTURE = (
    '//: prose that quotes an identifier in `backticks`, as this tree does everywhere\n'
    '//: ...and one that is left open `\n'
    'export type ClashKind = "hard" | "clearance" | "workflow";\n'
    '//: another stray `\n'
)
check("a stray backtick in a COMMENT hides a quoted leaf from the raw source -- the defect that made "
      "the vouch check above intermittent, reduced to a fixture that cannot depend on the tree",
      not leaf_is_called("workflow", _BACKTICK_FIXTURE),
      "the raw-source hazard is gone, so the `_CODE` argument above no longer earns its comment -- "
      "re-measure before simplifying it away")
check("  ...and reading it through `strip_comments` finds the same leaf, which is the fix",
      leaf_is_called("workflow", strip_comments(_BACKTICK_FIXTURE)),
      "stripping no longer rescues the fixture -- the two arms of this pair must disagree or the "
      "fix below is not being tested")

#: THE GENERAL PROPERTY, asserted on the REAL tree rather than on the fixture: the set of uncalled
#: routes must not depend on the order the files are concatenated in. The fixture proves the
#: mechanism; this proves no OTHER call site is still exposed to it. Rebuilt from `web_files()` so
#: the inclusion rule is not restated here -- a second copy of it would drift toward inventing work.
_REV_BLOB = "\n".join(open(f, encoding="utf-8", errors="replace").read()
                      for f in reversed(web_files()))
check("the uncalled-route verdict is INVARIANT under file order -- a gate that answers differently "
      "on two machines cannot be reproduced from its own failure, which is why the first instance "
      "of this was written off as a flake",
      uncalled_routes(PATHS, _REV_BLOB) == FOUND,
      f"order-dependent: only-in-reversed={sorted(uncalled_routes(PATHS, _REV_BLOB) - FOUND)[:5]} "
      f"only-in-natural={sorted(FOUND - uncalled_routes(PATHS, _REV_BLOB))[:5]}")

#: ...and the file order is STABLE, so a failure can be reproduced from the commit alone. This one
#: gates nothing about correctness on purpose -- dropping `sorted` changes no verdict today, which is
#: precisely why it needs an assertion of its own rather than a comment: *the change nobody can
#: measure is the change nobody notices reverting.*
check("`web_files()` returns a deterministic order, so this gate reads the same blob on every machine",
      web_files() == sorted(web_files()),
      "the glob is unsorted again -- verdicts computed from a concatenation then depend on "
      "filesystem order, and an intermittent red cannot be reproduced from the commit that caused it")

#: ...AND THE CHECK ABOVE IS VACUOUS ON THIS TREE, which is why this probe exists. `web_files()`
#: walks two glob patterns; sorting INSIDE that loop yields `[every .ts sorted] + [every .tsx
#: sorted]`, which is deterministic but not sorted. The assertion above cannot tell that from a
#: global sort, because the tree holds **0 `.tsx` files against 658 `.ts`** -- so the first draft of
#: the fix sorted per pattern, was accidentally right, and was accidentally green. *A check that
#: passes because its population is empty has the same shape as one that passes because the code is
#: correct.* Found in review round 16. The contract is therefore probed on an input the tree cannot
#: supply: one `.tsx` that must sort BEFORE the `.ts`.
_real_glob = _ws_glob.glob


def _mixed_glob(pat, recursive=False):           # noqa: ARG001 -- signature must match
    return [os.path.join(_WEB_SRC, "z.ts")] if pat.endswith("*.ts") else [os.path.join(_WEB_SRC, "a.tsx")]


_ws_glob.glob = _mixed_glob
try:
    _MIXED = web_files()
finally:
    _ws_glob.glob = _real_glob
check("  ...and `web_files()` sorts the WHOLE list rather than once per glob pattern -- probed with "
      "a synthetic `.tsx` that must sort BEFORE a `.ts`, because the real tree has no `.tsx` at all "
      "and so cannot distinguish the two",
      [os.path.basename(f) for f in _MIXED] == ["a.tsx", "z.ts"],
      f"per-pattern order: {[os.path.basename(f) for f in _MIXED]} -- the sort is inside the pattern "
      "loop, so the list is two sorted runs concatenated")

#: AND THE CALL SITE IS PINNED BY READING THIS FILE, because neither check above reds when somebody
#: writes `BLOB` there again. The fixture proves the hazard exists; the invariance check proves
#: `uncalled_routes` is clear of it; only this one proves no CALL passes the raw blob -- and the
#: reason it has to exist is that the failure it prevents is intermittent, so a reviewer running the
#: suite once will not see it. *A static check that still passes with the guard removed is not
#: testing the guard*, and for a 1-in-25 defect "run it again" is not an alternative.
_SELF_SRC = pathlib.Path(__file__).read_text(encoding="utf-8")
_RAW_ARG_CALLS = [
    n.lineno for n in ast.walk(ast.parse(_SELF_SRC))
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    and n.func.id in ("leaf_is_called", "string_blob") and len(n.args) >= 2 - (n.func.id == "string_blob")
    and isinstance(n.args[-1], ast.Name) and n.args[-1].id == "BLOB"
]
check("no call in this file passes the RAW blob to `leaf_is_called` / `string_blob` -- the argument "
      "must be comment-stripped, or the answer depends on which files happened to be read first",
      not _RAW_ARG_CALLS,
      f"raw `BLOB` passed at line(s) {_RAW_ARG_CALLS} -- use `_CODE`. This is the defect that was "
      "filed as a CI transient on 2026-09-23 and cost two red builds before it was read as a bug")
#: ...and the detector must be able to SEE such a call, or the clean result above means nothing.
_PROBE = "leaf_is_called('x', BLOB)\nstring_blob(BLOB)\nleaf_is_called('y', _CODE)\n"
_PROBE_HITS = [
    n.lineno for n in ast.walk(ast.parse(_PROBE))
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    and n.func.id in ("leaf_is_called", "string_blob") and len(n.args) >= 2 - (n.func.id == "string_blob")
    and isinstance(n.args[-1], ast.Name) and n.args[-1].id == "BLOB"
]
check("  ...and that scan can actually find one, planted -- including the `string_blob` spelling, "
      "and NOT the stripped call beside it",
      _PROBE_HITS == [1, 2], f"planted lines found: {_PROBE_HITS}")

# **And the collision is REAL, not a guess.** Asserting only "not in FOUND" would pass just as well
# if the route had quietly stopped existing, or if the rule had stopped examining it for some
# unrelated reason -- the same fail-open that let a green lint step hide 726 unlinted files. So the
# route must still BE a route, and its leaf must still be read as called.
_ALL_ROUTES = set(PATHS)
for _r in LEAF_COLLISION_DARK:
    check(f"  ...and {_r} is still a live route, so 'not flagged' is about the rule, not its absence",
          _r in _ALL_ROUTES,
          "the route was renamed or deleted -- update LEAF_COLLISION_DARK rather than leaving an "
          "entry that passes because its subject is gone")
    #: `_CODE`, NOT `BLOB`. This was the ONE call in this file that handed `leaf_is_called` the RAW
    #: source, and it made the check INTERMITTENT -- green locally, red in CI on 2026-09-23 (run
    #: 35864776147), green on the re-run of a byte-identical tree, red again on the next push. It
    #: was filed as a transient of unknown cause. It is not transient, and the cause is the argument.
    #:
    #: `string_blob`'s template-literal alternative spans newlines, because a real template does.
    #: This tree quotes identifiers in backticks throughout its COMMENTS, so an unpaired backtick in
    #: one comment opens a phantom template that closes at the next comment's backtick -- and
    #: everything between is emitted as a single string body with its inner quotes INTACT. A leaf
    #: whose only vouching occurrence is a quoted word then sits in that body preceded by `"` rather
    #: than by the NUL that anchors "opens a string", and reads as UNCALLED. Which comments pair with
    #: which depends on the CONCATENATION ORDER of ~400 files, and `glob.glob` returns filesystem
    #: order. Measured on this tree: 1 of 25 shuffled orders flips `workflow`, and `string_blob(BLOB)`
    #: ranges from 933k to 2,014k characters across orders; through `_CODE` the derived verdicts are
    #: identical in every order.
    #:
    #: *A gate whose answer depends on directory enumeration order cannot be reproduced from its own
    #: failure*, which is exactly why the first instance was written off as a flake. Three changes,
    #: because the one-word fix is the one that drifts back: this call is stripped, `_web_source`
    #: SORTS so the blob is at least the same blob twice, and both properties are asserted below.
    check(f"  ...and its leaf IS read as called, which is WHY it is invisible: {_leaf(_r)}",
          leaf_is_called(_leaf(_r), _CODE),
          f"the vouching text for {_leaf(_r)!r} is gone, so this route should now be flaggable -- "
          "move it into KNOWN_UNCALLED with a reason, or wire it")

# **AND THE LIST MUST NOTICE WHEN AN ENTRY STOPS BEING DARK.** The three checks above all assert the
# blind spot PERSISTS -- not in FOUND, still a route, leaf still vouched. Every one of them stays
# green after somebody wires the route, because the rule's blindness is a fact about the LEAF
# COLLISION and has nothing to do with whether a caller exists. So the list could only ever decay in
# one direction: toward naming routes that are actually reachable, with nothing to say so. *That was
# measured, not assumed -- BSDD-LOOKUP wired `/bsdd/class` and re-ran this file, and all of its
# checks passed unchanged.* The probe below is the missing direction: it reds when an entry acquires
# a real caller, which is the moment the entry must be deleted.
#: The SAME value as `_CODE`, aliased rather than recomputed. Two names for one thing is how the
#: defect above happened: `BLOB` and `_CODE` were both in scope, one call reached for the wrong one,
#: and nothing said so. *A second spelling of a value is a second chance to pick the wrong one.*
_STRIPPED = _CODE
for _r in LEAF_COLLISION_DARK:
    _p = _wired_probe(_r)
    check(f"  ...and it is still UNWIRED -- no client builds {_p!r}",
          not probe_is_built(_p, string_blob(_STRIPPED)),
          f"{_r} now has a client caller, so it is no longer dark: DELETE it from "
          "LEAF_COLLISION_DARK and record what wired it, the way /bsdd/class and "
          "/projects/{pid}/cost/calibration were recorded when they left this set")

# ---------------------------------------------------------------------------------------------
# THE BLIND SPOT, MEASURED — and it is 70 routes wide, not the two named above.
#
# DARK-LIST-DERIVE. `LEAF_COLLISION_DARK` is a TRIAGED list: routes somebody read, confirmed dark,
# and wrote down. It was never the population. The population is every route this rule cannot see
# AT ALL -- leaf long enough to be checked, leaf vouched by `leaf_is_called` (so the rule stays
# silent), and no caller found by `_wired_probe`. Deriving that set instead of listing it gives
# **70** of 947 routes.
#
# *The previous note put this at 26.* That was measured with a looser probe -- it asked whether the
# route's PARENT fragment appeared (`/lod/`), which any sibling route satisfies, so a called
# `/lod/assessment` vouched for an uncalled `/lod/matrix` exactly the way the English word "matrix"
# vouches for the leaf. **The same collision, one segment up.** 70 is the count when the question is
# "does a caller build THIS path", which is the question that was meant. The 26 is corrected rather
# than quietly replaced, because a number that moves toward the conclusion it supports is the
# hardest kind to notice.
#
# **This is a RECORD, not an allowlist**, on exactly the terms `KNOWN_UNCALLED` above states: 70 is
# not a target and most entries are probably fine. `/scim/v2/Users` is for an identity provider and
# `/bcf/2.1/projects` for external BIM tools -- neither should ever have a web caller. Others are
# reached through a helper that takes a relative suffix (`openDrawing("plan.dxf?…")` in
# `apps/web/src/viewer/tools/drawingsSection.ts` builds `/projects/{pid}/drawings/plan.dxf` without
# the literal ever appearing), which this probe cannot see and which is a FALSE POSITIVE here.
#
# **So why freeze it at all?** Because the alternative is what was here before: a blind spot of
# unknown size, with two of its members written down and nothing able to report the rest. Frozen,
# the set can only shrink, and route 71 arrives with a name instead of silently.
#
# *(**68 since 2026-09-23**, and the two that left did NOT leave the way this paragraph anticipates.
# REACH-VENDOR excluded `apps/web/src/vendor/**` from the blob, so `/projects/{pid}/workflow/{key}`
# and `/projects/{pid}/project-package/contents` stopped being vouched for and are ordinary
# `KNOWN_UNCALLED` entries now -- the rule can see them, and what it sees is two routes nothing
# calls. The checks below offer two exits, "it gained a caller" and "it was renamed"; **deleting the
# TEXT that vouched for it is a third**, and it is the only one of the three that makes the gate
# STRICTER. Corrected here rather than in place, for the reason the 26 -> 70 correction two
# paragraphs up gives -- except that this one moves DOWN, which is the direction a ratchet rewards
# and therefore the direction nobody audits.)* Triaging the 70 is
# its own work and is NOT done here -- no purely syntactic probe can classify them (the leaf is
# vouched, which is the whole problem, and a leaf-based helper search returns 685 hits for
# `projects` and 44 for `status`). Each one needs a read.
LEAF_COLLISION_BLIND: frozenset[str] = frozenset({
    # A SIXTH JOINED ON 2026-12-31, and this one was CAUSED by a change in the app rather than by a
    # change in the rule — the first entry here with that provenance, which is why it is worth
    # reading before adding a caller anywhere:
    #
    #   * `/projects/{pid}/model.frag/signed-url` (`routers/bim.py:1093`) — the viewer streams
    #     `/projects/${pid}/model.frag` directly with an auth header (`viewer/loadProjectModel.ts:62`)
    #     and has never minted a signed URL for it. It was correctly frozen in `KNOWN_UNCALLED`
    #     until ATTACH-SEALED gave `/attachments/{aid}/signed-url` a caller — one literal, in a file
    #     about BCF topics, which made the shared leaf `signed-url` "called" and vouched for a
    #     geometry route in another router. **Wiring one route can silently mark an unrelated one as
    #     reachable, and the ratchet then asks for the CORRECT entry to be deleted** — the same
    #     wrong-route instruction `probe_is_built`'s docstring records from DESIGN-STD-DARK, arriving
    #     this time through the leaf test rather than the probe. `probe_is_built` is not fooled here
    #     (its probe `model.frag/signed-url` is genuinely absent); the leaf test is, and the leaf
    #     test is what decides. Recorded, not repaired: the route still needs triage, and a caller
    #     for it would move it out of this set honestly.
    "/projects/{pid}/model.frag/signed-url",
    # FIVE ENTRIES JOINED THIS SET ON 2026-10-13 WITHOUT ANYTHING CHANGING IN THE APP, because
    # `probe_is_built` replaced the probe's substring test (see its docstring). Each was being
    # reported as WIRED by a literal that builds a DIFFERENT path, so none of them had ever been
    # flagged, frozen or printed: *the ratchet below only fails on entries somebody already wrote
    # down, and a silent vouch on a route nobody listed is invisible to it.* They are recorded, not
    # repaired — this set exists for routes this rule cannot judge, and each still needs triage:
    #
    #   * `/benchmarks` (`routers/research.py:201`) — the research benchmark index. Its five
    #     `/benchmarks/*` siblings all have client methods, which is what was vouching for it.
    #   * `/plugins` (`routers/plugins.py:12`) — vouched for by `../vendor/massingpdf/plugins/search`,
    #     an IMPORT PATH in the vendored tree. Not a URL at all, and the clearest of the five: the
    #     corpus is string literals, and a module specifier is a string literal.
    #   * `/projects/{pid}/doctext` GET (`routers/codecheck.py:323`) — the stored-document list. The
    #     per-document `.../doctext/{id}/source` IS called, and vouched for the list.
    #   * `/projects/{pid}/verification` GET (`routers/verification.py:34`) — the as-built
    #     verification list. `/verification/{guid}`, `/verification/coverage` and
    #     `/verification/deviations` are all called; the list route is not.
    #   * `/templates/{tid}` DELETE (`routers/templates.py:52`) — vouched for by
    #     `/projects/${pid}/view-templates/${tid}/graphics`, a different feature whose path merely
    #     ENDS in the probe `templates/`. That is the leading-boundary half of the defect.
    "/benchmarks",
    "/plugins",
    "/projects/{pid}/doctext",
    "/projects/{pid}/verification",
    "/templates/{tid}",
    "/admin/baseline",
    # PROVENANCE-DARK (2026-10-13). It joined this set the moment its SIBLING was wired: the two
    # routes share the leaf `admissibility`, so `projectAdmissibility` building
    # `/projects/{pid}/provenance/admissibility` makes THIS rule read the stateless POST as called.
    # *Wiring one route made its sibling invisible to a leaf-based check* — the coarseness this
    # file's `MIN_SEGMENT` note documents from the other end, arriving from this one.
    #
    # It is genuinely unreachable and deliberately so: its body is `{assumptions_provenance,
    # estimate_ledger, agent_answers}`, each another engine's OUTPUT, and the SPA has no reason to
    # assemble three leg results when the project route gathers them server-side.
    # `services/api/test_verdict_reachable.py` matches the full templated path, so it still sees this
    # door and records it in that file's `OPEN_DOORS` with that reason.
    "/proforma/provenance/admissibility",
    "/admin/licenses",
    "/admin/licenses/{lid}",
    "/asset-rights/verify",
    "/bcf/2.1/projects",
    "/bcf/3.0/projects",
    "/bcf/versions",
    "/codes/families",
    "/connections/{cid}/quickbooks/{entity}",
    "/contractor-statements/portfolio",
    "/estimate/resources/catalog",
    "/families/coverage",
    # `/firm/rules` left this set 2026-10-12 — FIRM-RULES-OPTIONAL slice ②, and the ratchet coming
    # down is the whole point of the entry having been here: it was blind because the leaf `rules`
    # collides with `/projects/${pid}/rules/run` in the web blob, so nothing could have told anybody
    # that the FIRM's standards had no authoring surface. `portal/panels/ruleStandards.ts` reads and
    # writes it now. Its project-level twin, `GET`/`PUT /projects/{pid}/rules`, was never in ANY list
    # here for the same collision — see the note on `/projects/{pid}/rules/effective` above.
    "/lifecycle/reference",
    "/metrics/budget",
    "/openbim/capabilities",
    "/payments/status",
    "/pricing/status",
    "/proforma/compare",
    "/proforma/provenance",
    "/projects/{pid}/ai/audit",
    "/projects/{pid}/assistant/snapshot",
    "/projects/{pid}/authoring/capabilities",
    "/projects/{pid}/carbon/elements",
    "/projects/{pid}/clash/analyze",
    # `/projects/{pid}/classify/coverage` left this set 2026-10-12 — CLASSIFY-DARK, the second of
    # the three (see the note in `KNOWN_UNCALLED` above). Its leaf `coverage` is a word this tree
    # writes everywhere, so the coarse rule could never see it either way; this entry's removal is
    # the probe below reporting a real caller, not the rule getting sharper.
    # `/projects/{pid}/cost/estimate` left this set 2026-10-14 — ESTIMATE-DARK. The blocker was
    # never a missing screen: the route takes a `rules` body and nothing in this product stored a
    # cost rule set, so a card would have had to invent one. `aec_api.cost_rules` is that store and
    # `apps/web/src/portal/panels/pricedEstimate.ts` is the caller. `/cost/sov` shares
    # `_run_estimate` with it and was unblocked by the same change.
    # `/projects/{pid}/cv-progress/status` left this set 2026-10-13 — CV-BRIDGE-DARK.
    # `apps/web/src/portal/panels/cvBridge.ts`, a card in the Schedule panel, reads it.
    #
    # **ITS TWO SIBLINGS STAY, AND THEY ARE NOT THE SAME KIND OF ENTRY AS ANYTHING ELSE IN THIS
    # FILE.** `…/ingest` (here) and `…/ingest-batch` (in `KNOWN_UNCALLED`) are INBOUND doors: the
    # caller is the operator's own vision service POSTing progress estimates, so a browser caller
    # would be the wrong thing to build, exactly as for `/scim/v2/Users` and `/bcf/2.1/projects`.
    # *This gate records that nobody calls a route, which is a defect for a screen's route and the
    # DESIGN for a webhook's — and it cannot tell the two apart.* So "three dark cv-progress
    # routes" overstated the product gap by two, and the one that was really dark was the only one
    # a person was ever meant to read: *is this wired up, and what do I hand my vision vendor?*
    #
    # **NEITHER SIBLING COULD STAY FROZEN, AND THE REASON IS A THIRD KIND OF FALSE VOUCH.** The
    # card's whole job is to print the contract an integrator implements, so it renders both
    # endpoint URLs — and the literal it builds for DISPLAY,
    # ``/projects/${pid}/cv-progress/ingest``, is character-for-character the literal a fetch
    # would build. The corpus here is string literals, so **this rule cannot tell a URL you CALL
    # from a URL you PRINT**, and both entries were immediately reported as "quietly become
    # called". They have not been; nothing fetches either one.
    #
    # Not fixable by wording, and deliberately not fixed by wording: shortening the displayed path
    # to dodge the probe would make the card worse for the one reader it exists for, and *a rule
    # that can only be satisfied by changing things it has no business naming has stopped being a
    # measurement*. Telling the two apart needs the literal's POSITION — an argument to a fetch,
    # not a template in markup — which is the call-shape matching `leaf_is_called`'s docstring
    # measured and rejected, because 19 real callers pass fragments. So both move out of both sets
    # and are asserted to be in neither, exactly as `/asset-rights/verify` and the jurisdiction
    # pair are. See the block below the `_blind_spot()` derivation.
    # `/projects/{pid}/design/options/board.pdf` left this set 2026-10-13 — OPTION-BOARD-DARK. The
    # GEN-SCORE card in `apps/web/src/portal/panels/analytics.ts` offers the deck once a score has
    # run, through `optionsBoardPath` + `downloadPostedPdf`.
    #
    # **It was in THIS set rather than `KNOWN_UNCALLED` for the sibling-leaf reason, and the leaf
    # was a real one**: `board.pdf` is genuinely built by `/projects/{pid}/pull-plan/board.pdf` in
    # `api/schedule.ts`, so the rule read the leaf as called — by something else. *A leaf is not a
    # name.* The route's own docstring called it "the client-facing artifact of a GEN-SCORE run"
    # while nothing could produce it: an architect could rank four massing options on screen and
    # not take the comparison to the meeting it was made for.
    "/projects/{pid}/design/options/carbon",
    "/projects/{pid}/design/options/compare",
    # `/projects/{pid}/design/standards/check` left this set 2026-10-13 — DESIGN-STD-DARK.
    # `apps/web/src/portal/panels/designStandards.ts`, a card in the CDE / Standards panel, reads
    # the audit. **The input was already authorable and that is the finding**:
    # `design_standards.ruleset` reads the `design_standard` module register, so a firm could record
    # approved / preferred / prohibited assemblies through the generic register UI and nothing would
    # ever check a model against them. *A capability whose WRITE half is reachable and whose READ
    # half is not fails no gate that asks about one side* — `test_stored_standard_writable`'s lesson
    # with the sides swapped, and this set is the only place that could have seen it.
    #
    # **Its sibling `/design/standards` STAYS, and deliberately.** `check()` returns `"ruleset": rs`
    # — the whole ruleset, exactly as the standalone route serves it — so a client method for that
    # route would have had no caller the moment it was written. *A route whose payload is a strict
    # subset of another route's is not a second capability*, and wiring one to satisfy a freeze list
    # is how a callerless method gets added on purpose. Drafted, measured over the app-shell budget,
    # and deleted: `apps/web/src/api/clientCallers.test.ts` would have reported it, and the budget
    # reported it first.
    "/projects/{pid}/design/standards",
    "/projects/{pid}/doctext/search",
    "/projects/{pid}/draft/scope",
    "/projects/{pid}/draft/submittal-summary",
    "/projects/{pid}/drawings/elevation.dxf",
    "/projects/{pid}/drawings/plan.dxf",
    "/projects/{pid}/drawings/section.dxf",
    "/projects/{pid}/drawings/stream",
    # `/projects/{pid}/egress/plan.svg` left this set 2026-10-12 — EGRESS-TRAVEL-DARK. It is the
    # surface for the per-space polylines, which the JSON summary at `/egress/routes` deliberately
    # no longer ships: one path per space at up to 4,000 points each, uncapped across spaces, in a
    # viewer-role GET that wants counts. See `services/api/test_egress_payload.py`.
    "/projects/{pid}/elements/properties",
    "/projects/{pid}/envelope/check",
    "/projects/{pid}/lod/matrix",
    "/projects/{pid}/logistics/clash",
    "/projects/{pid}/mep/graph",
    "/projects/{pid}/mep/schedule",
    "/projects/{pid}/model/connections",
    "/projects/{pid}/model/export.csv",
    # `/projects/{pid}/model/options` (GET + POST) and `/projects/{pid}/model/options/{slug}`
    # (DELETE) left this set 2026-10-15 — MODELOPT-DARK. **The ratchet coming down here corrected
    # the write-up that removed it.** The entry I deleted from `KNOWN_UNCALLED` said the other four
    # routes of this capability "appear in no freeze list anywhere" — TWO of them were right here,
    # in the blind-spot list, and only `.../{slug}/diff` was genuinely unlisted. *A claim about
    # what a gate does NOT contain is the one a gate can refute, and this one did*, which is the
    # argument for keeping both lists rather than merging them. So the capability's five routes
    # were split THREE ways: one named uncalled, two named blind, one unlisted, and one (`POST`
    # sharing the GET's path) covered by the same entry as its sibling.
    # `/projects/{pid}/naming/validate` left this set 2026-10-15 — NAMING-UNREAD. It is the fix loop
    # for the naming audit's violation table: the product could tell a reader their container
    # filename was wrong and had no way to tell them whether the replacement is right. Its sibling
    # `/naming/conventions` went the other way in the same change, into `KNOWN_UNCALLED` rather than
    # here — and the two destinations are the point. *This* set is for a route whose LEAF reads as
    # called; losing the caller for `conventions` made its leaf stop reading as called at all, so it
    # is plainly uncalled and belongs where the plainly uncalled go. **The first draft of that change
    # put it here**, and this gate caught it twice in one run: once as a new unreachable route, once
    # as a frozen blind spot that is no longer blind.
    # `/projects/{pid}/notices/draft` left this set 2026-10-12 — NOTICE-CLOCK-DARK, with the two
    # register routes that were in `KNOWN_UNCALLED` rather than here. The notice-clock panel drafts
    # the letter per register item.
    "/projects/{pid}/notifications/digest/preview",
    "/projects/{pid}/productivity/summary",
    "/projects/{pid}/progress/reconciliation",
    "/projects/{pid}/properties/index",
    # `/projects/{pid}/recipes/export` left this set 2026-10-13 — RECIPE-LOG-DARK. The provenance
    # reader in `apps/web/src/viewer/tools/recipeLogTool.ts` calls `recipeLogExport`, so the leaf
    # collision is no longer what is holding it: it IS called. Its three siblings were silent in
    # three DIFFERENT ways — `log` and `diff` fell under `MIN_SEGMENT`, `replay-plan` was frozen in
    # `UNREACHABLE_ROUTES` — and `clientCallers.test.ts` could see none of the four, because the
    # capability had no client method at all and a method that does not exist is not in its
    # population. *A gate for each side of a seam is not a gate for the seam.*
    "/projects/{pid}/reports/catalog",
    "/projects/{pid}/review/contract",
    "/projects/{pid}/review/scope",
    "/projects/{pid}/scene/package",
    # `/projects/{pid}/schedule/status` left this set 2026-10-14 — SCHED-STATUS-DARK. The
    # "⏳ What is late" button on the Schedule panel reads it, with the reading in
    # `apps/web/src/portal/panels/scheduleStatusReading.ts`.
    #
    # It was dark for long enough that a row-shape defect sat behind it unnoticed: ROWKEY-SUPERSET,
    # where `future_actual_ignored` was absent from the engine's `_ROW_KEYS` and reading it on a
    # blank row raised `KeyError`. *The first consumer is what makes a latent trap live*, so that
    # landed in its own change before this one.
    # `/projects/{pid}/stakeholders/analysis` left this set 2026-10-13 — STAKEHOLDER-MEDIUM. The
    # Mendelow grid card in `apps/web/src/portal/panels/stakeholderGrid.ts` reads it, mounted in the
    # Responsibility panel.
    #
    # **AND THIS ENTRY WAS READ AS "THE CAPABILITY IS DARK", WHICH IT WAS NOT.** The same engine is
    # rendered by `reports/stakeholder_analysis.pdf`, which is in the report catalog and which
    # `apps/web/src/reportCenter.ts` offers as a button — so the grid was being circulated in a
    # document while this list said nothing called it. *This gate's subject is a ROUTE, and a
    # capability can be reachable through a different one*; the item's first framing came from
    # reading the freeze entry as a statement about the feature, and was corrected by opening the
    # report builder. The defect was therefore live on a page a PM hands round, not latent.
    # STAYS FROZEN, with the reason, from EXPIRY-UNDATED (2026-10-13). Its payload is a window —
    # `days_left` within N days — over the register `closeout.warranty_rollup` already serves as
    # one rollup through `/closeout/summary`, which IS wired. *A route whose payload is a view of
    # another route's is not a second capability*, and wiring it would put a second screen on the
    # same question — which is the disagreement this item exists to remove, not to add to. It was
    # FIXED in that change (it gained the same coverage object); what it did not gain is a caller,
    # on purpose. Same reasoning as `/design/standards` under DESIGN-STD-DARK.
    "/projects/{pid}/warranties/expiring",
    "/scim/v2/Users",
    "/scim/v2/Users/{user_id}",
})


def _blind_spot() -> set[str]:
    """Routes this rule is structurally unable to flag: long leaf, leaf vouched, no caller found.

    The probe is matched inside STRING LITERALS, not against all code, for the reason
    `leaf_is_called` gives directly above: a bare substring test cannot tell a route from a token
    that happens to contain it. Matching the whole blob would let a probe appearing in an
    identifier or a non-path string read as a caller and drop that route from the set — and since
    the ratchet below fails on ADDITIONS, a route removed that way is never reported. *That is this
    file's own recurring defect, one level down, inside the derivation written to measure it.*

    Found in review, and the differential was **measured rather than assumed: 0 routes today**, both
    controls unmoved. It is applied anyway because it costs nothing and closes the silent-shrink
    path before something lands in it — the same argument the string-literal restriction above was
    made on in 2026-09-11.
    """
    stripped = strip_comments(BLOB)
    literals = string_blob(stripped)
    out: set[str] = set()
    for r in PATHS:
        if r in FOUND or r in KNOWN_UNCALLED:
            continue
        leaf = _leaf(r)
        if len(leaf) < MIN_SEGMENT or not leaf_is_called(leaf, stripped):
            continue
        probe = _wired_probe(r)
        if probe and probe_is_built(probe, literals):
            continue
        out.add(r)
    return out


_BLIND = _blind_spot()

# The derivation must be able to separate the two answers, or every verdict below is vacuous. Both
# controls are live routes, so neither can pass by naming something that stopped existing.
check("  the blind-spot derivation SEPARATES wired from unwired (controls)",
      "/bsdd/search" not in _BLIND and "/scim/v2/Users" in _BLIND,
      "/bsdd/search was wired by BSDD-LOOKUP and must fall out; /scim/v2/Users has no web caller "
      "by design and must stay in. If either flipped, the derivation is measuring something else")

check(f"no NEW route joined the blind spot ({len(_BLIND)} frozen)",
      not (_BLIND - LEAF_COLLISION_BLIND),
      f"newly blind: {sorted(_BLIND - LEAF_COLLISION_BLIND)[:6]} — this rule cannot see these at "
      "all, so wire one, or add it to LEAF_COLLISION_BLIND. Adding is not an admission of a "
      "defect: most of this set is correctly web-callerless")

# **A departure has to FAIL, not print.** The short-leaf ratchet above prints and passes, and this
# followed it; `KNOWN_UNCALLED`'s own rot check does not, and its reasoning applies here verbatim:
# an entry leaves either because the route gained a caller (good news the list must record) or
# because it was renamed or deleted — and then the frozen name is a stale string pre-authorising
# whatever later reuses that path. *"Both need a human; neither should print and pass."* Raised in
# review; the weaker precedent was the wrong one to copy.
_LEFT_BLIND = sorted(LEAF_COLLISION_BLIND - _BLIND)
check("no frozen blind-spot route has quietly become called or vanished",
      not _LEFT_BLIND,
      f"{len(_LEFT_BLIND)}: {_LEFT_BLIND[:6]} — if it now has a caller, DELETE the entry (that is "
      "the ratchet coming down, and is always welcome); if the path changed, update it. Leaving it "
      "freezes a name that no longer refers to anything")

# A SEVENTH INSTANCE, 2026-10-13, and it is the first one whose vouching literal is on SCREEN.
# CV-BRIDGE-DARK wired `/projects/{pid}/cv-progress/status` and gave its card the job of printing
# the contract an integrator implements -- so `apps/web/src/portal/panels/cvBridge.ts` builds
# ``/projects/${pid}/cv-progress/ingest`` and ``…/ingest-batch`` as DISPLAY TEXT. Those literals
# are indistinguishable from a fetch's, because this file's corpus is string literals and nothing
# about a literal says where it is used.
#
# **The two kinds of entry in this file are not the same claim, and that is the real finding.** For
# a screen's route, "no client builds it" is a defect. For an INBOUND door -- `…/ingest` is POSTed
# by the operator's own vision service, like `/scim/v2/Users` by an identity provider -- it is the
# design. This gate reports the same sentence for both, so a reader taking its cv-progress entries
# as a product gap would have counted three and found one.
#
# Asserted in neither set, the `/asset-rights/verify` treatment, because freezing them makes the
# ratchet above red on the printed URL and deleting them silently would drop two real routes out of
# this file's sight. **And the collision is REAL, not a guess**: the second condition requires the
# probe to still be found, so if the card stops printing the URLs these routes become visible again
# and belong back in their sets. (That `or`-versus-`and` is the fail-open shape a review bot caught
# in the `/benchmarks/vendors` entry above; both conditions are required here from the start.)
_lits = string_blob(_STRIPPED)
for _r in ("/projects/{pid}/cv-progress/ingest", "/projects/{pid}/cv-progress/ingest-batch"):
    check(f"the CV-BRIDGE printed-URL collision is still a blind spot: {_r}",
          _r not in KNOWN_UNCALLED and _r not in LEAF_COLLISION_BLIND
          and probe_is_built(_wired_probe(_r), _lits),
          "either the entry was re-frozen -- which reds the ratchet on a URL the card merely "
          "prints -- or the card stopped printing it, in which case this rule can see the route "
          "again and it belongs back in the set it came from")

# ---------------------------------------------------------------------------------------------
# The probe must be able to SEE a caller, or "no client builds it" is a sentence that can only ever
# come out true -- the can't-fail shape this file exists to prevent. `/bsdd/search`, wired by
# BSDD-LOOKUP in the same change that removed `/bsdd/class` above, is the positive control.
check("  the wired-probe can actually detect a caller (positive control: /bsdd/search)",
      probe_is_built(_wired_probe("/bsdd/search"), string_blob(_STRIPPED)),
      "the probe found no caller for a route this repo demonstrably wired -- it is measuring "
      "nothing, and every 'still unwired' verdict above is vacuous")

# ---------------------------------------------------------------------------------------------
# ATTACH-SEALED, 2026-12-31 — THE PROBE DEGENERATES TO THE LEAF ON AN ALL-PARAMETER PATH, AND THAT
# IS A HOLE IN THE BLIND-SPOT DERIVATION ITSELF, not in the leaf rule it was written to measure.
#
# `_wired_probe`'s docstring is explicit that the leaf alone will not do, because `provenance` alone
# is carried by a different route that IS wired. **But the probe IS the leaf alone whenever a
# `{param}` precedes the last static segment**, because the run of consecutive static segments it
# collects is then one segment long. So for an all-parameter path the probe adds nothing over
# `leaf_is_called`, which `_blind_spot()` has already required to be true — and the route is then
# dropped from the blind set by a probe match that proves nothing.
#
# Measured, which is the only reason this is here: `/projects/{pid}/topics/{tid}/attachments` and
# `/attachments/{aid}/download` are NOT flagged, NOT in `KNOWN_UNCALLED` and NOT in `_BLIND` —
# invisible to this file in every category it has. Their probes are `attachments` and `download`,
# which are also the probes of `/projects/{pid}/modules/{key}/{rid}/attachments` and
# `/module-attachments/{att_id}/download`, both of which have real callers
# (`api/modules.ts:251`, `api/client.ts:536`). *The blind-spot derivation exists precisely to catch
# what the leaf rule cannot see, and for this shape it shares the leaf rule's failure mode exactly.
# A parity check between two derivations that share a failure mode is not a check* — the same
# sentence `test_schema_types_agree.py` paid for when both of its counts broke together.
#
# Behind that hole sat a real defect: both BCF attachment routes 403'd every caller in production
# (`services/api/test_attach_sealed.py`), so a site photo on a punch item was write-only.
#
# **THE OBVIOUS REPAIR WAS MEASURED AND REJECTED.** "Distrust any single-segment probe" adds **221**
# routes, among them `/health`, `/metrics`, `/audit`, `/convert`, `/capabilities` — routes of ONE
# segment total, where the leaf-only probe is the entire path and discriminates perfectly. There is
# no dropped context there to be wrong about. *A predicate aimed at a degeneration has to test for
# the degeneration, not for its symptom.* Two conditions make a probe uninformative, and both are
# required: path context EXISTS and is absent from the probe (a `{param}` immediately precedes the
# last static segment), and some OTHER route shares the leaf, so there is really something for the
# probe to be confused by. That is **87**, every one a genuine collision.
#
# This is deliberately a SECOND ratchet rather than 87 additions to `LEAF_COLLISION_BLIND`. That set
# carries a reason per entry, and 87 undocumented names would dilute it into a list nobody reads —
# the exemption-list failure `apps/web/src/api/noRespelledShapes.test.ts` bounded its population to
# avoid. The class is explained once, here, and the ratchet fails when it GROWS, so the next route
# of this shape is visible on the day it lands instead of after it ships sealed.
def _probe_degenerates(route: str) -> bool:
    """True when `_wired_probe(route)` carries no more identity than the bare leaf.

    Only when context was really dropped: the last static segment must be immediately preceded by a
    `{param}`. A route whose static neighbour is also static has that neighbour IN the probe, and a
    route with nothing before its leaf has no context to lose.
    """
    segs = [x for x in route.split("/") if x]
    last_static = max((i for i, x in enumerate(segs) if not x.startswith("{")), default=-1)
    return last_static >= 1 and segs[last_static - 1].startswith("{")


_LEAF_OWNERS: dict[str, int] = collections.Counter(_leaf(r) for r in PATHS)


def _probe_blind() -> set[str]:
    """Routes vouched for by a probe that cannot tell them from a sibling sharing their leaf."""
    out: set[str] = set()
    for r in PATHS:
        if r in FOUND or r in KNOWN_UNCALLED or r in LEAF_COLLISION_BLIND:
            continue
        leaf = _leaf(r)
        if len(leaf) < MIN_SEGMENT or not leaf_is_called(leaf, _STRIPPED):
            continue
        if not _probe_degenerates(r) or _LEAF_OWNERS[leaf] < 2:
            continue
        if probe_is_built(_wired_probe(r), _lits):
            out.add(r)
    return out


_PROBE_BLIND = _probe_blind()

#: Frozen 2026-12-31, measured not estimated. Grows only by a deliberate edit.
# 87 -> 88 on 2026-12-31: `/attachments/{aid}/signed-url` joined, and it joined because it gained a
# caller. It was in `KNOWN_UNCALLED` (which this derivation subtracts), and ATTACH-SEALED's
# `api/topics.ts topicAttachmentUrl` took it out — leaving a route whose probe degenerates to the
# shared leaf `signed-url`. Hand-confirmed before raising, which is what the failure message asks
# for: the caller is real, and the probe's inability to SEE it is the thing being frozen.
PROBE_BLIND_FROZEN = 88

# SEPARATION FIRST. A set this size is worthless if it cannot tell the two answers apart, and a
# degeneration check is especially easy to write so that it matches everything.
check("  the probe-degeneration rule SEPARATES dropped context from none (controls)",
      _probe_degenerates("/attachments/{aid}/download")
      and not _probe_degenerates("/health")
      and not _probe_degenerates("/bsdd/search"),
      "an all-parameter path must count as degenerate; a whole-path single segment and a route "
      "with a static neighbour must not -- those were the 221-route false positive")

# PROOF OF REACH. The two routes whose invisibility produced this check must be IN the set, or it
# is measuring something other than what it was written for.
for _r in ("/projects/{pid}/topics/{tid}/attachments", "/attachments/{aid}/download"):
    check(f"  ATTACH-SEALED's route is now VISIBLE as probe-blind: {_r}",
          _r in _PROBE_BLIND,
          "this is the route the hole was found on -- if it is absent, the derivation no longer "
          "reaches the shape it exists for")

check(f"the probe-blind set has not grown ({PROBE_BLIND_FROZEN} frozen)",
      len(_PROBE_BLIND) <= PROBE_BLIND_FROZEN,
      f"{len(_PROBE_BLIND)} now: {sorted(_PROBE_BLIND - set())[:4]} — a route of this shape cannot "
      "be told from a sibling that shares its leaf, so confirm by hand that it HAS a caller (and "
      "then raise the frozen count), or give it one")

print()
if FAILED:
    print(f"route_reachability: {len(FAILED)} FAILED — {FAILED}")
    sys.exit(1)
print(f"route_reachability: all checks passed  ({len(_BLIND)} leaf-collision blind, "
      f"{len(_PROBE_BLIND)} probe-blind)")

# Drawings and sheets — how a model becomes a drawing set

*For contributors adding a view kind, debugging a sheet, or wiring a new drawing endpoint. Companion
to [client-vs-server.md](client-vs-server.md): drawing generation is entirely server-side, and this
doc explains what runs where inside that half.*

Everything below was measured against the tree, first at v0.3.913 and again on 2026-12-29, not summarised
from memory. Where the
code and this page could drift, the enforcing test is named — prose is not a check.

---

## The one-paragraph version

A drawing is **derived from the IFC**, never captured from the screen. The model is baked once into
triangle meshes, each keeping its `GlobalId`; a *view* is a geometric operation over those meshes
(cut, project, silhouette) that yields polylines; a *sheet* places views into a page layout with a
title block along the **bottom** edge; a *renderer* writes that layout as SVG, DXF or PDF. Because every stage carries the
GlobalId through, a drawing is clickable and reconcilable against the model — which is the whole
reason it is not a screenshot.

```
 IFC ──bake()──► meshes [(guid, ifc_class, trimesh)]
                    │
                    ├─ cut_baked()          → plan / section polylines
                    ├─ elevation_outlines() → elevation silhouettes (depth-sorted)
                    └─ axon_outlines()      → axonometric silhouettes (depth-sorted)
                    │
                    ▼
              compose()  or  compose_viewports()      ← TWO composers; see below
                    │
                    ▼
              layout dict
                    │
      ┌─────────────┼─────────────┐
      ▼             ▼             ▼
render_sheet_svg  _dxf   render_sheet_pdf
```

`bake()` is the expensive stage and is cached (`bake_cache_stats()` reports hits). Everything
downstream is cheap by comparison, so a sheet with six views costs about what a sheet with one does.

---

## Endpoints

All under `/projects/{pid}/drawings/`.

| Endpoint | Returns |
|---|---|
| `storeys` | the levels available to draw |
| `plan.svg` · `section.svg` · `elevation.svg` | a single view |
| `plan.dxf` · `section.dxf` · `elevation.dxf` | the same, as CAD linework |
| `sheet.svg` · `sheet.dxf` · `sheet.pdf` | a composed sheet with titleblock |
| `layout.svg` · `layout.pdf` | POST paper-space viewports: fixed scale, cropped, class freeze |
| `{drawing_id}/revise` | issue a revision |

The `sheet.*` endpoints take `sheet` (number, e.g. `A-101`), `page`, `purpose`, `rev`, `storey` and `views`.
Leave `views` out and `default_sheet()` chooses: up to four storeys sampled evenly, plus a section and an
elevation. Or name them in order, `views=plan@0,plan@3.5,section:x@12.5,axon`, so a sheet stays a link you can
send. A token it cannot parse is a 400 that names the token; it never drops a view quietly.

Pages are `A0` to `A4` (`A3` is the default) and `ARCH-A` to `ARCH-D`, in points — `PAGES` in
[`services/data/src/aec_data/drawings.py`](../services/data/src/aec_data/drawings.py).

---

## The view-spec vocabulary

A view is requested as a plain dict. The `kind` selects the geometry operation; the other keys are
per-kind.

```jsonc
{"kind": "plan",      "elevation": 0.0, "cut_height": 1.2, "title": "PLAN L1"}
{"kind": "section",   "axis": "x", "offset": 12.5,         "title": "SECTION A-A"}
{"kind": "elevation", "direction": "north",                "title": "NORTH ELEVATION"}
{"kind": "axon",      "azimuth": 45, "elevation_angle": 35.264, "title": "ISO VIEW"}
```

`compose_viewports()` accepts three more keys, which are what make a sheet a real paper-space sheet
rather than a grid of pictures:

```jsonc
{"rect":    [0.5, 0, 0.5, 1],   // fractions of the drawable area
 "scale":   100,                 // 1:100 on paper — CROPS to the rect, does not shrink to fit
 "classes": ["IfcWall"]}         // per-viewport class freeze (structure-only, MEP-only…)
```

### Three traps in this vocabulary

**1. `elevation` means three different things.** A storey height on a plan
(`{"kind":"plan","elevation":0.0}`), a view direction as a kind (`{"kind":"elevation"}`), and a
projection angle — which is why the axonometric's angle had to be called `elevation_angle`. Note also
that the *spec key* is `azimuth`/`elevation_angle` while the *function parameters* on
`axon_outlines()` are `azimuth_deg`/`elevation_deg`. Read the call site, not the neighbouring key.

**2. An unknown `kind` raises.** `_view_for_spec()` refuses a kind it does not know and names the ones it does.
It used to fall through to a plan, so a sheet could be titled ISO VIEW and draw a plan. Keep the refusal: the
title comes from the caller, so nothing on the page would show the substitution.
[`services/api/test_view_kind_dispatch.py`](../services/api/test_view_kind_dispatch.py) holds it.

**3. An axonometric has no paper scale.** It must report `NTS` and must not claim a
denominator — a scale bar on an axonometric is a false statement on a document an engineer may seal.
Enforced by [`services/api/test_axon_view.py`](../services/api/test_axon_view.py).

---

## The two composers

This is the subsystem's one real architectural wrinkle, and it will bite you if you add a view kind.

| | `drawings.compose()` | `sheet_layout.compose_viewports()` |
|---|---|---|
| layout | uniform fit-to-cell grid (`cols`) | paper-space viewports (`rect`, `scale`, `classes`, clipping) |
| dispatch | `_view_for_spec()` | `_view_polys()`, falling back to `_view_for_spec()` |
| knows `axon` | yes | yes |
| used by | `sheet.svg` · `sheet.dxf` · `sheet.pdf` | `layout.svg` · `layout.pdf` · the sheet-regions endpoint, presets |

They share the view dispatcher now, and a test asserts they agree on every kind. **They do not share placement**,
and that is where the next pair of defects hid: both moved the drawing area down by the title block's height while
the renderers draw the block at the bottom, so the last row of views ran through it. A change to margins, the
title block or the drawable area has to be made in both, and `sheet_regions()` has to report the same rectangles.

**If you are adding a view kind:** put it in `_view_for_spec()`, the shared helper, so both composers
see it. Full reasoning and the decision on whether to unify the two:
[ADR-001](internal/adr-001-sheet-composition.md).

---

## Rules that are not negotiable here

- **GlobalId survives every stage.** `bake()` emits `(guid, ifc_class, mesh)` and each outline keeps
  its guid through projection. This is the CLAUDE.md non-negotiable — elements are referenced by
  GUID, never by transient viewer ids — and it is what lets a sheet view be selected, keynoted and
  reconciled. A stage that drops the guid has broken the product, not just the drawing.
- **Drawings are derived, not captured.** There is no raster path in
  [`drawings_render.py`](../services/data/src/aec_data/drawings_render.py) and adding one should be
  argued for explicitly: a captured image has no GlobalIds, so it cannot be clicked, scheduled or
  checked against the model.
- **An incomplete drawing must say so.** `axon_outlines()` logs a warning naming how many silhouettes
  were skipped and calls the result INCOMPLETE. A drawing that is missing elements while looking
  finished is the worst artefact this subsystem can produce.

---

## Where things live

| Concern | File |
|---|---|
| bake, cuts, projections, `compose`, `sheet` | [`services/data/src/aec_data/drawings.py`](../services/data/src/aec_data/drawings.py) |
| SVG / DXF / PDF writers | [`services/data/src/aec_data/drawings_render.py`](../services/data/src/aec_data/drawings_render.py) |
| paper-space viewports | [`services/data/src/aec_data/sheet_layout.py`](../services/data/src/aec_data/sheet_layout.py) |
| routes | [`services/api/src/aec_api/routers/drawings.py`](../services/api/src/aec_api/routers/drawings.py) |
| drawing set / index | [`services/api/src/aec_api/drawingset.py`](../services/api/src/aec_api/drawingset.py) |

**Tests to read before changing any of it** — each encodes a rule this page only describes:
[`test_axon_view.py`](../services/api/test_axon_view.py) (projection correctness, GUID survival, NTS),
[`test_sheet_layout.py`](../services/api/test_sheet_layout.py) (fixed scale, clipping, class freeze),
[`test_sheet_recover.py`](../services/api/test_sheet_recover.py) (degenerate input).

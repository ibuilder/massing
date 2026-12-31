"""Scan-to-BIM deviation analysis — compare an as-built point cloud against the as-designed model and
report where reality departs from the model beyond tolerance (the QA/QC step after a pour or an
erection). For each scan point we take the nearest distance to the model surface (KD-tree over the
model's triangulated vertices), classify it against a tolerance band, and summarize: % within
tolerance, mean/max/p95 deviation, a deviation histogram, and the out-of-tolerance count — the data
behind a red/green heatmap.

Pure over numpy arrays; scipy cKDTree for the nearest-neighbour query. `model_surface_points_capped`
pulls the reference vertices from an opened IFC via ifcopenshell.geom (guarded), and reports whether
its cap was reached — see `analyze`."""
from __future__ import annotations

import contextlib
from typing import Any


def analyze(points: Any, reference: Any, tolerance: float = 0.05, *,
            points_total: int | None = None, reference_truncated: bool = False) -> dict[str, Any]:
    """points / reference: Nx3 arrays (scan points, model surface vertices). Returns the deviation
    summary + histogram. `tolerance` is the in/out threshold in model units (metres).

    **The two truncation arguments are not decoration, and they are not symmetric.**

    `model_surface_points_capped` caps the reference at 200,000 vertices and BREAKS out of the element
    iterator to do it, so whole elements are simply absent from the reference — and which ones is
    whatever order ifcopenshell yielded. Every scan point near an omitted element is then measured
    against the nearest surface that IS present, which can be metres away. Measured on a two-wing
    model built exactly to design:

        full reference                 within_pct 100.0 · 0 out of tolerance · max 0.004 m
        reference truncated to wing A  within_pct  50.0 · 500 out of tolerance · max 50.0 m

    So a truncated reference does not make the answer less precise, it **fabricates as-built
    defects** — and on a QA/QC check that sends a crew to re-survey a wing that is fine. A deviation
    figure computed against a partial model is not a measurement of anything, so `within_pct` and
    the histogram are WITHHELD rather than qualified: there is no reading to caveat.

    `points_total` is different in kind. `parse_point_cloud` caps the scan at 500,000 points, and
    every point that WAS read is still measured correctly — the verdict is true of the part of the
    cloud that was examined. A scan file is written in sweep order, so a prefix is a spatial subset
    rather than a random sample, which is a coverage claim and not a correctness one. It is reported
    beside the verdict, in the shape this repository uses everywhere else for that.
    """
    import numpy as np
    from scipy.spatial import cKDTree

    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    ref = np.asarray(reference, dtype=float).reshape(-1, 3)
    if len(pts) == 0 or len(ref) == 0:
        return {"point_count": int(len(pts)), "reference_count": int(len(ref)),
                "points_total": int(points_total) if points_total is not None else int(len(pts)),
                "points_truncated": False, "reference_truncated": bool(reference_truncated),
                "error": "empty point cloud or reference", "within_pct": None}
    if reference_truncated:
        return {
            "point_count": int(len(pts)), "reference_count": int(len(ref)),
            "tolerance": tolerance,
            "points_total": int(points_total) if points_total is not None else int(len(pts)),
            "points_truncated": points_total is not None and points_total > len(pts),
            "reference_truncated": True, "within_pct": None,
            "error": (f"the model reference was capped at {len(ref):,} surface vertices, so part of "
                      "the model is absent from the comparison. Scan points near an omitted element "
                      "would be measured against whatever surface remains, which reports a correct "
                      "structure as out of tolerance — no deviation figure is produced"),
            "note": "Absence of reference geometry is not evidence of deviation. Compare a smaller "
                    "region, or use /scan/verify-lod500, which queries per element and never "
                    "truncates the model.",
        }
    dist, _ = cKDTree(ref).query(pts, k=1)
    within = int((dist <= tolerance).sum())
    n = int(len(pts))
    # deviation histogram in multiples of the tolerance (0-1x, 1-2x, 2-3x, 3x+)
    edges = [0, tolerance, 2 * tolerance, 3 * tolerance, float("inf")]
    labels = ["≤1×tol", "1–2×tol", "2–3×tol", ">3×tol"]
    hist = [int(((dist >= edges[i]) & (dist < edges[i + 1])).sum()) for i in range(4)]
    truncated_pts = points_total is not None and points_total > n
    return {
        "point_count": n, "reference_count": int(len(ref)),
        "points_total": int(points_total) if points_total is not None else n,
        "points_truncated": bool(truncated_pts),
        "reference_truncated": False,
        "tolerance": tolerance,
        "within_tolerance": within, "within_pct": round(100 * within / n, 1),
        "out_of_tolerance": n - within,
        "mean_deviation": round(float(dist.mean()), 4),
        "max_deviation": round(float(dist.max()), 4),
        "p95_deviation": round(float(np.percentile(dist, 95)), 4),
        "histogram": [{"band": lbl, "count": c} for lbl, c in zip(labels, hist)],
        "note": ("Nearest-surface deviation of each scan point vs the model's triangulated vertices; "
                 "within-tolerance is the share ≤ the tolerance. Feeds a red/green deviation heatmap."
                 + (f" ONLY {n:,} of {points_total:,} readable scan points were examined — a scan "
                    "file is written in sweep order, so this covers a REGION of the cloud rather "
                    "than a sample of it." if truncated_pts else "")),
    }


def per_element_deviation(model, points: Any, tolerance: float = 0.05,
                          min_points: int = 8, max_points_per_element: int = 400) -> dict[str, Any]:
    """Deviation attributed **per element**, which is what LOD 500 verification needs.

    `analyze` compares a cloud against the whole model and returns one aggregate. That answers "how
    close is this building to its model" and cannot answer "is *this wall* where we drew it" — so it
    can never verify an element.

    The query runs the other way round here: for each element's own surface vertices, find the
    nearest **scan** point. That direction is what makes attribution possible, and it also exposes the
    thing that matters most: an element the scanner never saw returns large distances rather than
    small ones, so it is reported as **uncovered** instead of quietly passing.

    Coverage is not correctness. An element with fewer than `min_points` samples inside the coverage
    band is returned with ``covered=False`` and no verdict — the same rule the carbon takeoff uses for
    elements it has no factor for. Silence is not a pass.
    """
    import ifcopenshell.geom as geom
    import numpy as np
    from scipy.spatial import cKDTree

    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    if len(pts) == 0:
        return {"elements": [], "tolerance": tolerance, "scan_points": 0,
                "error": "empty point cloud", "covered": 0, "uncovered": 0,
                "within_tolerance": 0, "out_of_tolerance": 0}
    tree = cKDTree(pts)
    # a vertex further than this from any scan point was simply not scanned; beyond ~5x tolerance the
    # distance stops being a measurement of error and becomes a measurement of absence
    coverage_band = max(tolerance * 5.0, 0.25)

    settings = geom.settings()
    with contextlib.suppress(Exception):
        settings.set(settings.USE_WORLD_COORDS, True)
    out: list[dict[str, Any]] = []
    # num_threads=1 deliberately. This scan SAMPLES (`max_points_per_element`) and BREAKS early, so
    # what it returns depends on the order elements arrive in. ifcopenshell's default is single-
    # threaded file order; letting the shared worker count apply here would make identical requests
    # return different subsets run to run — a nondeterministic answer that still looks like an answer.
    from aec_data.geomconf import bounded_iterator  # type: ignore
    it = bounded_iterator(geom, settings, model, num_threads=1)
    if not it.initialize():
        return {"elements": [], "tolerance": tolerance, "scan_points": int(len(pts)),
                "error": "no geometry in model", "covered": 0, "uncovered": 0,
                "within_tolerance": 0, "out_of_tolerance": 0}
    while True:
        shape = it.get()
        verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
        # Vertices alone are a poor sample of a coarse solid: a box has eight of them and they are
        # all corners, which is exactly where a scan sheet is thinnest. Adding triangle centroids
        # puts sample points in the middle of each face, where a scan actually lands.
        faces = np.asarray(getattr(shape.geometry, "faces", []), dtype=int).reshape(-1, 3)
        if len(faces) and len(verts):
            valid = faces[(faces < len(verts)).all(axis=1)]
            if len(valid):
                verts = np.vstack([verts, verts[valid].mean(axis=1)])
        if len(verts) > max_points_per_element:      # even sampling keeps a big element affordable
            verts = verts[:: max(1, len(verts) // max_points_per_element)]
        row: dict[str, Any] = {"guid": shape.guid, "ifc_class": shape.type,
                               "name": getattr(shape, "name", "") or None}
        if len(verts):
            dist, _ = tree.query(verts, k=1)
            seen = dist[dist <= coverage_band]
            row["sampled"] = int(len(verts))
            row["scanned_points"] = int(len(seen))
            if len(seen) >= min_points:
                row.update(covered=True,
                           mean_deviation=round(float(seen.mean()), 4),
                           max_deviation=round(float(seen.max()), 4),
                           p95_deviation=round(float(np.percentile(seen, 95)), 4),
                           within_tolerance=bool(np.percentile(seen, 95) <= tolerance))
            else:
                row.update(covered=False, within_tolerance=None,
                           note="not enough scan coverage to judge — absence of points is not a pass")
        else:
            row.update(covered=False, within_tolerance=None, sampled=0, scanned_points=0,
                       note="element has no geometry to compare")
        out.append(row)
        if not it.next():
            break

    covered = [r for r in out if r.get("covered")]
    return {
        "elements": out, "tolerance": tolerance, "coverage_band": round(coverage_band, 4),
        "scan_points": int(len(pts)),
        "covered": len(covered), "uncovered": len(out) - len(covered),
        "within_tolerance": sum(1 for r in covered if r["within_tolerance"]),
        "out_of_tolerance": sum(1 for r in covered if not r["within_tolerance"]),
        "note": "Per-element deviation: nearest SCAN point to each element's own surface vertices, so "
                "the result is attributable. An element the scan never covered is reported uncovered "
                "with no verdict — it is not evidence of correctness. The verdict uses p95 rather than "
                "max so one stray return cannot fail an otherwise good element.",
    }


def verify_from_scan(model, deviation: dict[str, Any], verified_by: str = "",
                     date: str | None = None, apply: bool = True) -> dict[str, Any]:
    """Turn a per-element deviation into **LOD 500 verification stamps** — the last link in the chain.

    Until now getting a model to LOD 500 meant asserting verification element by element, by hand, on
    a model with thousands of elements. A scan already contains that evidence; this reads it.

    Three outcomes, and the distinction between them is the whole value:
      * **verified** — covered by the scan and inside tolerance. Gets `Massing_AsBuilt` *and* the
        measured deviation, so the assertion carries a stated accuracy (BIMForum requires accuracy to
        be expressed by means other than the LOD number).
      * **finding** — covered and OUTSIDE tolerance. Deliberately not stamped: the element has been
        verified as wrong, which is a punch item, not a handover.
      * **uncovered** — the scan never saw it. Not stamped and not counted against the model; it needs
        another scan position, and no amount of processing turns absence into evidence.

    `apply=False` returns exactly the same plan without writing, so a team can see what a scan would
    assert before it touches the model.
    """
    from aec_data import edit_asbuilt  # type: ignore

    rows = deviation.get("elements") or []
    verified, findings, uncovered = [], [], []
    for r in rows:
        if not r.get("covered"):
            uncovered.append(r.get("guid"))
        elif r.get("within_tolerance"):
            verified.append(r)
        else:
            findings.append({"guid": r.get("guid"), "ifc_class": r.get("ifc_class"),
                             "p95_deviation": r.get("p95_deviation"),
                             "max_deviation": r.get("max_deviation")})

    stamped = dims = 0
    if apply and verified:
        guids = [r["guid"] for r in verified]
        # LOD-500-LOA: this pipeline HAS the accuracy in hand and used to spend it on a free-text
        # note. The scan's tolerance is the accuracy the survey was performed to, so it is declared
        # as one — label plus a number, which is what makes the claim resolvable by a receiving
        # party. It is deliberately NOT mapped onto a USIBD level: that table is not ours to embed,
        # and a self-describing "p95 <= 15 mm" needs no lookup to be useful.
        _tol_m = float(deviation.get("tolerance") or 0.05)
        stamped = edit_asbuilt.verify_asbuilt(
            model, guids, verified_by=verified_by or "scan", method="laser-scan",
            note=f"p95 deviation within {deviation.get('tolerance')} m", date=date,
            loa_level="measured (scan p95)", tolerance_mm=_tol_m * 1000.0)
        # the measured deviation IS the stated accuracy — without it the stamp claims verification
        # while saying nothing about how closely the model matches what was built
        for r in verified:
            dims += int(edit_asbuilt.record_asbuilt_dimension(
                model, [r["guid"]], "ScanDeviation", float(r["p95_deviation"]),
                design=0.0, tolerance=float(deviation.get("tolerance") or 0.05),
            ).get("stamped") or 0)

    return {
        "applied": bool(apply), "verified": len(verified), "stamped": stamped,
        "accuracy_recorded": dims, "findings": findings, "findings_count": len(findings),
        "uncovered": len(uncovered), "uncovered_guids": uncovered[:200],
        "tolerance": deviation.get("tolerance"),
        "note": "Verified elements are stamped WITH their measured deviation, so the LOD 500 "
                "assertion states its accuracy. Out-of-tolerance elements are returned as findings "
                "and deliberately NOT stamped — verified-as-wrong is a punch item. Uncovered "
                "elements need another scan position; absence of points never becomes evidence.",
    }


def model_surface_points_capped(model, max_points: int = 200000):
    """`(vertices, truncated)` — the triangulated-surface vertices, and whether the cap was reached.

    **The cap breaks out of the element iterator**, so hitting it does not thin the reference
    evenly; it drops whole elements, in whatever order ifcopenshell yielded them. A scan point over
    a dropped element is then measured against the nearest surface still present. `analyze` refuses
    to produce a deviation figure when this is True, and the docstring there has the measurement."""
    import ifcopenshell.geom as geom
    import numpy as np

    from aec_data.geomconf import bounded_iterator, world_settings  # type: ignore
    settings = world_settings(geom)
    verts: list = []
    # Whether the walk stopped with geometry STILL TO COME, which is not the same question as
    # "did we reach the cap". A model whose full geometry totals exactly `max_points` hits the
    # break on its last element, and the first version reported that as truncated — so `analyze`
    # refused to give a deviation figure for a model from which nothing had been dropped.
    # `parse_point_cloud_counted` gets this right by counting past its own cap, so the two
    # producers of the same flag disagreed at the boundary. *A cap reached and a cap exceeded are
    # different facts, and only one of them is a reason to withhold an answer.*
    more_remained = False
    it = bounded_iterator(geom, settings, model, num_threads=1)
    if it.initialize():
        while True:
            shape = it.get()
            v = shape.geometry.verts       # flat [x0,y0,z0, x1,y1,z1, ...]
            if v:
                verts.append(np.asarray(v, dtype=float).reshape(-1, 3))
                if sum(len(a) for a in verts) >= max_points:
                    # Advancing is free here — we are leaving the loop either way — and its answer
                    # is the only way to tell a full model from a truncated one.
                    more_remained = bool(it.next())
                    break
            if not it.next():
                break
    if not verts:
        return np.zeros((0, 3)), False
    stacked = np.vstack(verts)
    return stacked[:max_points], bool(more_remained or len(stacked) > max_points)


def parse_point_cloud(text: str, max_points: int = 500000):
    """Parse an ASCII point cloud (XYZ / CSV — one point per line, first three numbers are x y z).
    Kept for callers that only want the array; `parse_point_cloud_counted` is what the route uses."""
    pts, _ = parse_point_cloud_counted(text, max_points)
    return pts


def parse_point_cloud_counted(text: str, max_points: int = 500000):
    """`(points, readable_total)` — the points KEPT, and how many the file actually contained.

    The old form stopped reading at the cap and returned an array whose length was the cap, so
    `point_count: 500000` was indistinguishable from a file that happened to hold exactly that many.
    Counting continues past the cap while appending does not, so memory stays bounded and the
    response can say what share of the cloud it examined."""
    import numpy as np
    pts = []
    total = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#/":
            continue
        parts = line.replace(",", " ").split()
        if len(parts) >= 3:
            try:
                xyz = (float(parts[0]), float(parts[1]), float(parts[2]))
            except ValueError:
                continue
            total += 1
            if len(pts) < max_points:
                pts.append(xyz)
    arr = np.asarray(pts, dtype=float) if pts else np.zeros((0, 3))
    return arr, total

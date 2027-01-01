/**
 * PHOTO-PIN — the same place, two dates, side by side.
 *
 * The pinning half of PHOTO-PIN was already shipped when this was written, one layer down:
 * `services/api/modules/photo/module.json` declares `"pinnable": true`, so a Photo Library record
 * carries an anchor, `apps/web/src/pins/pins.ts` draws it over the model like any other pin, and
 * `apps/web/src/field/field.ts` captures "Progress photo" straight into it. What had no reader was
 * the COMPARE: one place, two dates. This file is that reader, and it is pure — it takes records
 * the caller already fetched and returns text and rows.
 *
 * ## What counts as "the same place" — the one real design decision here
 *
 * Three candidate groupings, and only one of them is an identity:
 *
 * | basis | what it is | why it is or is not used |
 * |---|---|---|
 * | `location_loc` | a reference to a row in the `location` module | **an identity.** Two records naming it are provably the same place. |
 * | `location` | free text a person typed | **a guess.** "L2 corridor" and "Level 2 Corridor" are one place and two strings. Normalised and used as a fallback. |
 * | `anchor` | `{x,y,z}` in model space | **not comparable with `===`.** Two photos of one wall differ in the last float. Proximity grouping needs a declared tolerance, and inventing a tolerance here would make every series' membership depend on a number nobody chose. Left for a later slice; carried for display only. |
 *
 * So a series states the BASIS it was grouped on, and `seriesBasisNote` says it out loud. *A series
 * grouped on free text and one grouped on a linked location are different strengths of claim, and a
 * card that renders them identically has flattened the distinction* — the same failure WAIVER-FLAT
 * and CX-CELL-FLAT were about, one domain over.
 *
 * ## Four things that are NOT a photo, counted separately
 *
 * A compare is only as good as what it is over, so each exclusion is reported rather than folded in:
 *
 *  - **a record with no attachment** — a caption and a location, no image. It is a note, not a photo.
 *  - **a record with no usable date** — outside every comparison at every pair of dates.
 *  - **a record with no place** — neither a linked location, nor text, nor an anchor.
 *  - **a series of one** — a place photographed once cannot show change. Not an error, and not a
 *    comparison either; `comparablePairs` is 0 and the caller must not draw an empty before/after.
 *
 * `undated` and `unattached` deliberately do NOT disqualify a record from the register's own count:
 * the point is to say "47 records, 44 photos, 2 undated" rather than to quietly answer 44.
 */
import type { ModuleRecord } from "../../api/types";
import { escapeHtml as esc } from "../../ui/feedback";
import type { PanelContext } from "../panelContext";

/** How a series' membership was decided. `anchor` is reserved and unused — see the table above. */
export type PlaceBasis = "location_ref" | "location_text" | "none";

export interface PhotoShot {
  id: string;
  ref: string;
  /** The record's caption (the photo module's `title_field`), or null when it carries none. */
  caption: string | null;
  /** ISO timestamp the comparison orders on. Null when the record carries no usable date. */
  taken_at: string | null;
  /** How many image attachments this record has. 0 means the record is not a photo. */
  images: number;
  anchor: { x: number; y: number; z: number } | null;
}

export interface PhotoSeries {
  /** Display name of the place. */
  place: string;
  /** What the grouping is an identity over. */
  basis: PlaceBasis;
  /** Oldest first — a timeline reads forwards. */
  shots: PhotoShot[];
}

export interface TimelineCoverage {
  records: number;
  /** Records carrying at least one image. */
  photos: number;
  undated: number;
  unattached: number;
  unplaced: number;
  places: number;
  /** Places with two or more dated, imaged shots — the only ones a compare can run on. */
  comparable_places: number;
  /**
   * PHOTO-WINDOW. Whether `records` really is the whole register, or the paging cap stopped first.
   *
   * This card's docstring claimed "Two fetches, both whole-register" and cited this repository's
   * eighteen subset-verdict gates as the thing it had avoided -- while `moduleRecords` sent NO
   * limit and the route defaults to the OLDEST 200 rows ascending. So past 200 photos the compare
   * read the oldest 200, called the 200th-oldest "latest", and the coverage line presented that
   * page as the register. *A docstring that names the defect it is committing is the strongest
   * evidence there is, and it reads as a guarantee.*
   */
  complete: boolean;
}

const _str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null);

/** Normalise free text so "L2 Corridor " and "l2  corridor" land in one series.
 *
 *  Case and run-of-whitespace only. It deliberately does NOT strip punctuation or expand "L2" to
 *  "Level 2": those are guesses about what a person meant, and a grouping built on guesses reports
 *  a confident series that merges two real places. */
export function normalisePlace(s: string): string {
  return s.toLowerCase().replace(/\s+/g, " ").trim();
}

/** The date a shot is ordered on, or null.
 *
 *  `created_at` is when the RECORD was made, which for a field capture uploaded days later is not
 *  when the photo was taken. A `taken_at`/`date` field in the record's own data wins when present,
 *  precisely because the two can differ by the length of a site visit. */
export function shotDate(r: ModuleRecord): string | null {
  const d = r.data ?? {};
  return _str(d.taken_at) ?? _str(d.date) ?? _str(d.observed_date) ?? _str(r.created_at);
}

/** Resolve a record's place and the basis for it. */
export function placeOf(r: ModuleRecord, refName?: (id: string) => string | null):
    { place: string; basis: PlaceBasis; key: string } {
  const d = r.data ?? {};
  const refId = _str(d.location_loc);
  if (refId) {
    return { place: refName?.(refId) ?? refId, basis: "location_ref", key: `ref:${refId}` };
  }
  const text = _str(d.location);
  if (text) return { place: text, basis: "location_text", key: `txt:${normalisePlace(text)}` };
  return { place: "No location given", basis: "none", key: "none" };
}

/** Build the per-place series, oldest first within each, places ordered by most shots first.
 *
 *  `images` must be supplied by the caller — the record row does not carry its attachment count, and
 *  guessing one from the presence of a caption would invent photos. A record absent from the map
 *  counts as 0 images, which is the safe direction: it appears in `unattached` rather than being
 *  silently compared as if it had a picture. */
export function buildSeries(records: ModuleRecord[], images: Record<string, number>,
                            refName?: (id: string) => string | null): PhotoSeries[] {
  const by = new Map<string, PhotoSeries>();
  for (const r of records) {
    const { place, basis, key } = placeOf(r, refName);
    let s = by.get(key);
    if (!s) { s = { place, basis, shots: [] }; by.set(key, s); }
    s.shots.push({
      id: r.id, ref: r.ref, caption: r.title ?? _str((r.data ?? {}).caption),
      taken_at: shotDate(r), images: images[r.id] ?? 0,
      anchor: r.anchor ? { x: r.anchor.x, y: r.anchor.y, z: r.anchor.z } : null,
    });
  }
  for (const s of by.values()) {
    s.shots.sort((a, b) => (a.taken_at ?? "").localeCompare(b.taken_at ?? ""));
  }
  return [...by.values()].sort((a, b) => b.shots.length - a.shots.length || a.place.localeCompare(b.place));
}

/** A shot a comparison can actually use: it has an image AND a date. */
export function usable(s: PhotoShot): boolean {
  return s.images > 0 && !!s.taken_at;
}

export function coverage(records: ModuleRecord[], series: PhotoSeries[],
                         complete = true): TimelineCoverage {
  const shots = series.flatMap((s) => s.shots);
  return {
    complete,
    records: records.length,
    photos: shots.filter((s) => s.images > 0).length,
    undated: shots.filter((s) => !s.taken_at).length,
    unattached: shots.filter((s) => s.images === 0).length,
    unplaced: series.filter((s) => s.basis === "none").reduce((n, s) => n + s.shots.length, 0),
    places: series.filter((s) => s.basis !== "none").length,
    comparable_places: series.filter((s) => s.basis !== "none" && s.shots.filter(usable).length >= 2).length,
  };
}

/** Whole days between two shots, or null when either is undated. */
export function daysApart(a: PhotoShot, b: PhotoShot): number | null {
  if (!a.taken_at || !b.taken_at) return null;
  const ms = Date.parse(b.taken_at) - Date.parse(a.taken_at);
  if (Number.isNaN(ms)) return null;
  return Math.round(Math.abs(ms) / 86_400_000);
}

export interface ComparePair { before: PhotoShot; after: PhotoShot; days: number | null }

/** The default pair for a place: its earliest usable shot against its latest.
 *
 *  Null when fewer than two shots are usable — which is NOT the same as "nothing changed", and the
 *  caller must say so rather than render a blank pair. */
export function defaultPair(s: PhotoSeries): ComparePair | null {
  const u = s.shots.filter(usable);
  if (u.length < 2) return null;
  // Indexed access is checked in this project, and the guard is kept rather than asserted away:
  // `u.length >= 2` and `u[0]` being present are two different facts to the compiler, and the one
  // place a non-null assertion would be "obviously fine" is the place a later edit makes it wrong.
  const before = u[0], after = u[u.length - 1];
  if (!before || !after) return null;
  return { before, after, days: daysApart(before, after) };
}

/** An explicit pair by record id, ordered oldest-first whichever order the caller passed them. */
export function pairOf(s: PhotoSeries, aId: string, bId: string): ComparePair | null {
  const a = s.shots.find((x) => x.id === aId), b = s.shots.find((x) => x.id === bId);
  if (!a || !b || a.id === b.id || !usable(a) || !usable(b)) return null;
  const [before, after] = (a.taken_at ?? "") <= (b.taken_at ?? "") ? [a, b] : [b, a];
  return { before, after, days: daysApart(before, after) };
}

/** What the grouping is worth, said out loud. */
export function seriesBasisNote(s: PhotoSeries): string {
  if (s.basis === "location_ref") {
    return "Grouped on the linked Location record, so every shot here is provably the same place.";
  }
  if (s.basis === "location_text") {
    return "Grouped on the typed location text (case and spacing normalised). Two spellings of one "
      + "place are two series here, and one spelling used for two places is one series — link these "
      + "records to a Location to make the grouping an identity.";
  }
  return "These records name no place at all: no linked Location, no location text. They cannot be "
    + "compared against anything, because there is nothing to say they are the same place.";
}

/** The headline for one place's compare, or the reason there isn't one. */
export function compareHeadline(s: PhotoSeries, p: ComparePair | null): string {
  if (p) {
    const span = p.days == null ? "an unknown interval" : `${p.days} day(s)`;
    return `${s.place}: ${p.before.ref} → ${p.after.ref}, ${span} apart.`;
  }
  const u = s.shots.filter(usable).length;
  if (u === 1) {
    // The remainder is named rather than dropped: "photographed once" over a place holding four
    // more records that happen to carry no image reads as "nobody went back", when what happened
    // is that somebody did and the pictures never arrived. Found by a test that asserted this
    // branch for a place whose only record had no image -- the fixture was wrong, and fixing it
    // showed the message was too.
    const rest = s.shots.length - u;
    const tail = rest ? ` ${rest} further record(s) here carry no image or no date.` : "";
    return `${s.place}: photographed once. One shot cannot show change — this is not "no change".${tail}`;
  }
  return `${s.place}: no two shots here carry both an image and a date, so there is nothing to `
    + `compare. ${s.shots.length} record(s) at this place.`;
}

/** What the compare is over, and what it left out. Always rendered — a coverage line that appears
 *  only when something is wrong trains the reader to read its absence as "all good", and absence is
 *  also what a broken caller produces. */
export function coverageNote(c: TimelineCoverage): string {
  const bits = [`${c.photos} photo(s) across ${c.places} place(s), from ${c.records} Photo Library `
    + `record(s). ${c.comparable_places} place(s) have two or more dated photos and can be compared.`];
  if (c.unattached) {
    bits.push(`${c.unattached} record(s) carry no image — a caption and a location is a note, not a photo.`);
  }
  if (c.undated) {
    bits.push(`${c.undated} record(s) carry no usable date, so they sit outside every comparison.`);
  }
  if (c.unplaced) {
    bits.push(`${c.unplaced} record(s) name no place and are grouped under none.`);
  }
  if (!c.complete) {
    // FIRST, not appended last: a reader who stops after one sentence must not carry away a
    // whole-register reading of a page. Every count above is over the rows actually read.
    bits.unshift(`Read the first ${c.records} Photo Library record(s) only — the register is larger `
      + `than this card reads, so the earliest and latest photo below may not be the register's.`);
  }
  return bits.join(" ");
}


/** Rows per request. Under the route's own ceiling of 1000, so the server never silently narrows
 *  a page and makes a short page read as the end of the register. */
export const PHOTO_PAGE = 500;
/** Pages at most, i.e. 10,000 photos. A cap is needed -- a loop that trusts the server to run out
 *  is a loop that never ends if a page ever comes back full -- but reaching it is reported as
 *  `complete: false` rather than passed off as the register. */
export const PHOTO_MAX_PAGES = 20;

/** Read the whole Photo Library register, page by page, and say whether it got to the end.
 *
 *  A short page is the end: the route caps `limit` at 1000 and `PHOTO_PAGE` is under that, so a
 *  page with fewer rows than asked for cannot be the server narrowing the request. */
export async function allRecords(
  api: { moduleRecordsFiltered(pid: string, key: string,
                               opts: { limit?: number; offset?: number }): Promise<ModuleRecord[]> },
  pid: string,
): Promise<{ records: ModuleRecord[]; complete: boolean }> {
  const records: ModuleRecord[] = [];
  for (let page = 0; page < PHOTO_MAX_PAGES; page++) {
    const batch = await api.moduleRecordsFiltered(pid, "photo",
      { limit: PHOTO_PAGE, offset: page * PHOTO_PAGE });
    records.push(...batch);
    if (batch.length < PHOTO_PAGE) return { records, complete: true };
  }
  return { records, complete: false };
}


/** The card: every place with two or more dated photos, earliest against latest.
 *
 *  A SLOT the host appends synchronously, written late and guarded by `isConnected` — `ctx.root`
 *  belongs to whichever panel rendered last, which is what OPS-REENTRY was about.
 *
 *  Two fetches: the attachment counts (one call, genuinely whole-register) and the records, PAGED.
 *
 *  PHOTO-WINDOW. The records half used to be `moduleRecords(pid, "photo")`, which sends no limit --
 *  and a route that takes no limit does not return everything, it returns its DEFAULT, here the
 *  oldest 200 rows in `created_at` order. The paragraph that stood here claimed both fetches were
 *  whole-register and cited the subset-verdict gates as the defect it had avoided. *A claim that
 *  names the right hazard is not a check that the hazard is absent* -- and nothing was checking,
 *  because every test of this card supplied its own records array.
 *
 *  It now walks the register a page at a time to a declared cap and reports `complete`, so the
 *  coverage line can say which it read. Paging is only sound because the route's ordering ends in a
 *  unique key (ORDER-TIE, `services/api/src/aec_api/modules_query.py`): ordered by `created_at`
 *  alone, rows sharing a timestamp have no defined order between pages and a walk can see one row
 *  twice and another never. *The bound and the tiebreak are one fix in two files.*
 */
export async function renderPhotoTimeline(ctx: PanelContext, host: HTMLElement,
                                          pid: string): Promise<void> {
  let records: ModuleRecord[];
  let complete: boolean;
  let counts: Record<string, number>;
  try {
    const [recs, att] = await Promise.all([
      allRecords(ctx.host.api, pid),
      ctx.host.api.moduleAttachmentCounts(pid, "photo"),
    ]);
    records = recs.records; complete = recs.complete; counts = att.counts ?? {};
  } catch {
    return;                                   // informational card; never a banner
  }
  if (!host.isConnected) return;

  const series = buildSeries(records, counts, (id) => refTitle(records, id));
  const cov = coverage(records, series, complete);

  host.className = "dash-card";
  host.style.margin = "0 0 8px";

  if (!records.length) {
    // An empty register and a register whose photos cannot be compared are different answers.
    host.innerHTML = `<div><b>🕑 Photo timeline (same place, two dates)</b></div>`
      + `<div class="meta" style="margin-top:4px">No Photo Library records yet. Site photos captured `
      + `in the field app land here, and two at one place make a comparison.</div>`;
    return;
  }

  const comparable = series.filter((s) => s.basis !== "none" && defaultPair(s));
  const SHOWN = 8;
  const shown = comparable.slice(0, SHOWN);
  const rows = shown.map((s) => {
    const p = defaultPair(s)!;
    const badge = s.basis === "location_ref" ? "linked" : "typed";
    return `<tr><td>${esc(s.place)} <span class="meta">(${badge})</span></td>`
      + `<td>${esc(p.before.ref)} → ${esc(p.after.ref)}</td>`
      + `<td style="text-align:right">${p.days == null ? "—" : `${p.days}d`}</td>`
      + `<td style="text-align:right">${s.shots.filter(usable).length}</td></tr>`;
  }).join("");

  // The once-photographed places are listed SEPARATELY and never folded into the table above: a
  // place with one shot is not a comparison with a missing half, and showing it as a row with a
  // blank interval would read as one.
  const once = series.filter((s) => s.basis !== "none" && !defaultPair(s));

  host.innerHTML = `<div><b>🕑 Photo timeline (same place, two dates)</b></div>`
    + `<div class="result-note" style="margin-top:4px">${esc(coverageNote(cov))}</div>`
    + (rows
      ? `<table class="mini-table" style="margin-top:6px"><thead><tr><th>Place</th>`
        + `<th>Earliest → latest</th><th style="text-align:right">Apart</th>`
        + `<th style="text-align:right">Shots</th></tr></thead><tbody>${rows}</tbody></table>`
        + (comparable.length > shown.length
          ? `<div class="meta">Showing ${shown.length} of ${comparable.length} comparable `
            + `place(s), most-photographed first.</div>` : "")
      : `<div class="meta" style="margin-top:6px">No place here has two dated photos yet, so there `
        + `is nothing to compare. That is not the same as nothing having changed.</div>`)
    + (once.length
      ? `<div class="meta" style="margin-top:6px">${once.length} place(s) photographed once: `
        + `${esc(once.slice(0, 6).map((s) => s.place).join(", "))}${once.length > 6 ? " …" : ""}. `
        + `One shot cannot show change.</div>` : "");
}

/** Resolve a linked Location id to its title using the records' own resolved references.
 *
 *  `data_refs` is what the server already resolved for this row, so no extra fetch. Falls back to
 *  the raw id rather than to a friendly placeholder: an id a reader can paste into the register is
 *  more use than "Location 3", which names nothing. */
function refTitle(records: ModuleRecord[], id: string): string | null {
  for (const r of records) {
    const b = r.data_refs?.location_loc;
    if (b && (b as { id?: string }).id === id) {
      return (b as { title?: string | null; ref?: string }).title ?? (b as { ref?: string }).ref ?? null;
    }
  }
  return null;
}

import { describe, expect, it } from "vitest";

import type { ModuleRecord } from "../../api/types";
import { PHOTO_MAX_PAGES, PHOTO_PAGE, allRecords, buildSeries, compareHeadline, coverage, coverageNote, daysApart, defaultPair, normalisePlace, pairOf, placeOf, seriesBasisNote, shotDate, usable } from "./photoTimeline";

/** A Photo Library row, shaped as `/projects/{pid}/modules/photo` returns it. Only the fields this
 *  reader touches are filled; the rest are the register's and irrelevant here. */
function rec(id: string, data: Record<string, unknown>, created = "2026-03-01T00:00:00Z",
             anchor: ModuleRecord["anchor"] = null): ModuleRecord {
  return {
    id, ref: `PH-${id}`, title: (data.caption as string) ?? null, workflow_state: "open",
    party_owner: null, created_by: null, created_at: created, anchor, element_guids: null,
    links: [], data,
  } as ModuleRecord;
}

/** Two shots at ONE linked location six weeks apart, a second place named only in text with two
 *  spellings, a record with no image, an undated-by-field record, and one with no place at all. */
const A1 = rec("a1", { caption: "Level 2 corridor, framing", location_loc: "loc-2", taken_at: "2026-02-01T09:00:00Z" });
const A2 = rec("a2", { caption: "Level 2 corridor, boarded", location_loc: "loc-2", taken_at: "2026-03-15T09:00:00Z" });
const B1 = rec("b1", { caption: "Roof plant", location: "Roof  Plant", taken_at: "2026-02-10T09:00:00Z" });
const B2 = rec("b2", { caption: "Roof plant, units set", location: "roof plant", taken_at: "2026-04-02T09:00:00Z" });
const C1 = rec("c1", { caption: "Note, no picture", location_loc: "loc-9", taken_at: "2026-02-20T09:00:00Z" });
const D1 = rec("d1", { caption: "Nowhere in particular" });
const E1 = rec("e1", { caption: "Lift pit, once", location_loc: "loc-7", taken_at: "2026-02-05T09:00:00Z" });
const E2 = rec("e2", { caption: "Lift pit, no picture", location_loc: "loc-7" });
const RECORDS: ModuleRecord[] = [A1, A2, B1, B2, C1, D1, E1, E2];
const IMAGES: Record<string, number> = { a1: 1, a2: 3, b1: 1, b2: 1, c1: 0, d1: 2, e1: 1, e2: 0 };

describe("placing a photo", () => {
  it("prefers the linked Location, which is the only identity of the three", () => {
    expect(placeOf(A1).basis).toBe("location_ref");
    expect(placeOf(A1, (id) => (id === "loc-2" ? "Level 2 Corridor" : null)).place)
      .toBe("Level 2 Corridor");
  });

  it("falls back to typed text, and says that is what it did", () => {
    expect(placeOf(B1).basis).toBe("location_text");
  });

  it("reports no place rather than inventing one", () => {
    expect(placeOf(D1).basis).toBe("none");
  });

  it("normalises case and runs of whitespace, and NOTHING else", () => {
    expect(normalisePlace("Roof  Plant ")).toBe(normalisePlace("roof plant"));
    // "L2" is not expanded to "Level 2": that is a guess about intent, and a grouping built on
    // guesses merges two real places and reports one confident series.
    expect(normalisePlace("L2 corridor")).not.toBe(normalisePlace("Level 2 corridor"));
  });
});

describe("when a photo was taken", () => {
  it("prefers the record's own date over when the row was created", () => {
    // A field capture uploaded after the site visit has a created_at days later than the photo.
    expect(shotDate(rec("x", { taken_at: "2026-01-01T00:00:00Z" }, "2026-01-09T00:00:00Z")))
      .toBe("2026-01-01T00:00:00Z");
  });

  it("falls back to created_at only when the record carries no date of its own", () => {
    expect(shotDate(rec("x", {}, "2026-01-09T00:00:00Z"))).toBe("2026-01-09T00:00:00Z");
  });
});

describe("the series", () => {
  const series = buildSeries(RECORDS, IMAGES);

  it("merges the two spellings of one typed place into one series", () => {
    const roof = series.find((s) => s.basis === "location_text")!;
    expect(roof.shots.map((s) => s.id)).toEqual(["b1", "b2"]);
  });

  it("orders each series oldest first, because a timeline reads forwards", () => {
    const l2 = series.find((s) => s.shots.some((x) => x.id === "a1"))!;
    expect(l2.shots.map((s) => s.id)).toEqual(["a1", "a2"]);
  });

  it("counts a record with no attachment as zero images rather than guessing from the caption", () => {
    const only = series.find((s) => s.shots.some((x) => x.id === "c1"))!;
    expect(only.shots[0]!.images).toBe(0);
    expect(usable(only.shots[0]!)).toBe(false);
  });

  it("treats a record MISSING from the image map as unattached, not as unknown", () => {
    // The safe direction: it lands in `unattached` instead of being compared as if it had a picture.
    const s = buildSeries([rec("z", { location: "Lift lobby", taken_at: "2026-02-01T00:00:00Z" })], {});
    expect(s[0]!.shots[0]!.images).toBe(0);
  });
});

describe("the compare", () => {
  const series = buildSeries(RECORDS, IMAGES);
  const l2 = series.find((s) => s.shots.some((x) => x.id === "a1"))!;
  const roof = series.find((s) => s.basis === "location_text")!;
  const lonely = series.find((s) => s.shots.some((x) => x.id === "c1"))!;

  it("pairs earliest against latest and counts the days between", () => {
    const p = defaultPair(l2)!;
    expect([p.before.id, p.after.id]).toEqual(["a1", "a2"]);
    expect(p.days).toBe(42);                    // 2026-02-01 → 2026-03-15
  });

  it("orders an explicit pair oldest-first whichever way it was asked for", () => {
    expect(pairOf(roof, "b2", "b1")!.before.id).toBe("b1");
  });

  it("refuses a pair where either side has no image", () => {
    expect(pairOf(l2, "a1", "c1")).toBeNull();
  });

  it("refuses to compare a shot with itself", () => {
    expect(pairOf(l2, "a1", "a1")).toBeNull();
  });

  it("returns NO PAIR for a place photographed once, and says that is not 'no change'", () => {
    const once = series.find((s) => s.shots.some((x) => x.id === "e1"))!;
    expect(defaultPair(once)).toBeNull();
    expect(compareHeadline(once, null)).toMatch(/not "no change"/);
    // And it names the rest: a place with one photo and a record whose picture never arrived is
    // NOT the same as a place somebody visited once.
    expect(compareHeadline(once, null)).toMatch(/1 further record\(s\) here carry no image/);
  });

  it("orders places MOST-PHOTOGRAPHED first, then by name — the order the card's caption claims", () => {
    // A truncated list that names an order it does not have is PREFIX-RANKED: the rows shown were
    // chosen before any ranking, and the caption tells the reader they were not. The card says
    // "most-photographed first", so that is asserted here rather than left to the reader of the
    // sort comparator. The first draft of that caption said "most recently photographed first",
    // which this function has never done.
    const counts = series.map((s) => s.shots.length);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
    const twos = series.filter((s) => s.shots.length === 2).map((s) => s.place);
    expect(twos).toEqual([...twos].sort((a, b) => a.localeCompare(b)));   // ties broken by name
  });

  it("distinguishes 'photographed once' from 'nothing here is a photo at all'", () => {
    // `lonely` holds ONE record carrying no image, so it has ZERO usable shots -- a different
    // answer from one usable shot, and the two must not share a sentence.
    expect(defaultPair(lonely)).toBeNull();
    expect(compareHeadline(lonely, null)).toMatch(/no two shots here carry both an image and a date/);
    expect(compareHeadline(lonely, null)).not.toMatch(/photographed once/);
  });

  it("has no days to report when a shot is undated", () => {
    expect(daysApart({ id: "x", ref: "", caption: null, taken_at: null, images: 1, anchor: null },
                     l2.shots[0]!)).toBeNull();
  });
});

describe("what the compare is over", () => {
  const series = buildSeries(RECORDS, IMAGES);
  const c = coverage(RECORDS, series);

  it("counts records, photos and each exclusion separately", () => {
    expect(c.records).toBe(8);
    expect(c.photos).toBe(6);                   // c1 and e2 carry no image
    expect(c.unattached).toBe(2);
    expect(c.unplaced).toBe(1);                 // d1 names no place
    expect(c.places).toBe(4);                   // loc-2, roof plant, loc-9, loc-7 — "none" is not a place
    expect(c.comparable_places).toBe(2);        // loc-9 has no photo at all; loc-7 has exactly one
  });

  it("answers 8 records and 6 photos rather than quietly answering 6", () => {
    expect(coverageNote(c)).toMatch(/6 photo\(s\) across 4 place\(s\), from 8 Photo Library record/);
    expect(coverageNote(c)).toMatch(/2 place\(s\) have two or more dated photos/);
  });

  it("names each exclusion in words, so none of them is silent", () => {
    expect(coverageNote(c)).toMatch(/carry no image/);
    expect(coverageNote(c)).toMatch(/name no place/);
  });

  it("states the coverage line even when nothing is excluded", () => {
    // A line that appears only on trouble teaches the reader that its absence means "all good" —
    // and absence is also what a broken caller produces.
    const clean = coverage([A1, A2], buildSeries([A1, A2], IMAGES));
    expect(coverageNote(clean)).toMatch(/2 photo\(s\) across 1 place\(s\)/);
    expect(coverageNote(clean)).not.toMatch(/carry no image/);
  });
});

describe("the basis is never left implicit", () => {
  it("says a linked-location series is provably one place", () => {
    expect(seriesBasisNote({ place: "p", basis: "location_ref", shots: [] })).toMatch(/provably the same place/);
  });

  it("warns that a text series is a guess in BOTH directions", () => {
    const n = seriesBasisNote({ place: "p", basis: "location_text", shots: [] });
    expect(n).toMatch(/Two spellings of one place are two series/);
    expect(n).toMatch(/one spelling used for two places is one series/);
  });

  it("says an unplaced group cannot be compared with anything at all", () => {
    expect(seriesBasisNote({ place: "p", basis: "none", shots: [] })).toMatch(/nothing to say they are the same place/);
  });
});

/**
 * PHOTO-WINDOW — the register this card reads is the register it claims to read.
 *
 * The defect was invisible to all 25 arms above because every one of them supplies its OWN records
 * array. *A test that supplies its own input cannot discover that nothing upstream supplies it* —
 * the engine was always right and the FETCH was the subset. So these arms drive `allRecords`
 * against a fake API that behaves like the route (default 200, ascending) and assert what comes
 * back, not what the engine does with it.
 */
describe("PHOTO-WINDOW: the fetch reads the register, not its first page", () => {
  /** A register of `n` photos behind a route that caps a page at `cap` and defaults to 200. */
  const fakeApi = (n: number, cap = 1000) => {
    const rows = Array.from({ length: n }, (_, i) => ({ id: `p${i}`, data: {} }) as ModuleRecord);
    const calls: { limit?: number; offset?: number }[] = [];
    return {
      calls,
      moduleRecordsFiltered(_pid: string, _key: string, o: { limit?: number; offset?: number }) {
        calls.push(o);
        const limit = Math.max(1, Math.min(o.limit ?? 200, cap));
        return Promise.resolve(rows.slice(o.offset ?? 0, (o.offset ?? 0) + limit));
      },
    };
  };

  it("reads every row of a register larger than the route's default page", async () => {
    const api = fakeApi(1_237);
    const got = await allRecords(api, "P1");
    expect(got.records).toHaveLength(1_237);
    expect(got.complete).toBe(true);
    // The LAST row must be present: "latest" was the defect, and a walk that stopped early would
    // still return plenty of rows and look like data.
    expect(got.records.at(-1)!.id).toBe("p1236");
    expect(new Set(got.records.map((r) => r.id)).size).toBe(1_237);  // none twice
  });

  it("asks for a page the route will not narrow — a narrowed page would read as the end", async () => {
    const api = fakeApi(10);
    await allRecords(api, "P1");
    expect(PHOTO_PAGE).toBeLessThanOrEqual(1000);
    expect(api.calls[0]).toEqual({ limit: PHOTO_PAGE, offset: 0 });
  });

  it("an exact multiple of the page size still terminates, and is complete", async () => {
    // The off-by-one that matters: a final FULL page is indistinguishable from "more to come"
    // except by asking once more and getting nothing.
    const got = await allRecords(fakeApi(PHOTO_PAGE), "P1");
    expect(got.records).toHaveLength(PHOTO_PAGE);
    expect(got.complete).toBe(true);
  });

  it("reports complete:false at the cap instead of passing a page off as the register", async () => {
    const got = await allRecords(fakeApi(PHOTO_PAGE * PHOTO_MAX_PAGES + 1), "P1");
    expect(got.complete).toBe(false);
    expect(got.records).toHaveLength(PHOTO_PAGE * PHOTO_MAX_PAGES);
  });

  it("and the coverage line SAYS so — the count is over what was read, so it must be qualified", () => {
    const partial = coverage([{ id: "a", data: {} } as ModuleRecord], [], false);
    expect(coverageNote(partial)).toMatch(/register is larger than this card reads/);
    // ...and a complete read claims nothing about a bound it did not hit.
    const whole = coverage([{ id: "a", data: {} } as ModuleRecord], [], true);
    expect(coverageNote(whole)).not.toMatch(/register is larger/);
    // The caveat comes FIRST. A reader who stops after one sentence must not carry away a
    // whole-register reading, and `bits.join(" ")` puts a pushed sentence last.
    expect(coverageNote(partial).indexOf("Read the first")).toBe(0);
  });

  it("MUTATION: the shipped unlimited fetch reds this suite", async () => {
    // `moduleRecords(pid, "photo")` sent no limit at all. Reinstated here as the route's own
    // default, which is what the server actually did with it.
    const api = fakeApi(1_237);
    const unlimited = await api.moduleRecordsFiltered("P1", "photo", {});
    expect(unlimited).toHaveLength(200);            // not 1,237 — the defect, exactly
    expect(unlimited.at(-1)!.id).toBe("p199");      // "latest" was the 200th OLDEST
  });
});

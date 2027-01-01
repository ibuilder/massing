/** WF-BASIS — the capital base, and the four cases the card could not tell apart.
 *
 *  Every fixture below is a measured response from the same $8m LP / $2m GP cap table at a $20m
 *  exit, except the uneven one, which is the measured LP Big / LP Small case.
 */
import { describe, expect, it } from "vitest";
import type { WaterfallScenario } from "../api/finance";
import {
  TONE_CSS, basisLine, investorRows, returnsLine, splitNote, uncalledNote,
} from "./waterfallRead";

const wf = (over: Partial<WaterfallScenario> = {}): WaterfallScenario => ({
  total_distributable: 20_000_000,
  lp_distributions: 18_302_056, gp_distributions: 1_697_944,
  lp_irr: 0.1799, gp_irr: null, lp_equity_multiple: 2.29, gp_equity_multiple: 0.85,
  lp_unreturned: 0, pref_rate: 0.08, style: "american",
  periods: [],
  per_investor: [
    { id: "a", investor: "LP One", investor_class: "LP", commitment: 8_000_000,
      contributed: 8_000_000, distribution: 18_302_056,
      commitment_share: 1, contributed_share: 1, split_basis: "commitment" },
    { id: "b", investor: "GP", investor_class: "GP", commitment: 2_000_000,
      contributed: 2_000_000, distribution: 1_697_944,
      commitment_share: 1, contributed_share: 1, split_basis: "commitment" },
  ],
  lp_basis: "contributed", gp_basis: "contributed",
  lp_contrib: 8_000_000, gp_contrib: 2_000_000,
  lp_commitment: 8_000_000, gp_commitment: 2_000_000,
  split_basis: "commitment", split_mismatch: [],
  // WF-SPLIT: the server sends these on every response now. A fully funded deal flags NOTHING even
  // though its split basis (`commitment`) and waterfall basis (`contributed`) differ by name —
  // every share is 1.0 either way, so the dollars are byte-identical under both. Measured, and the
  // first draft of `basis_split` got exactly this case wrong.
  lp_split_basis: "commitment", gp_split_basis: "commitment",
  split_basis_notes: [], basis_split: [],
  ...over,
});

/** Nothing called. Byte-identical returns to the fully funded case — the whole finding. */
const UNCALLED = wf({
  lp_basis: "committed", gp_basis: "committed",
  per_investor: wf().per_investor.map((p) => ({ ...p, contributed: 0, contributed_share: null })),
});

/** LPs funded, GP not. One waterfall on two bases. */
const MIXED = wf({ gp_basis: "committed" });

/** LP Big $8m committed / $1m funded; LP Small $2m / $2m. The measured allocation. */
const UNEVEN = wf({
  lp_contrib: 3_000_000, lp_commitment: 10_000_000,
  per_investor: [
    { id: "a", investor: "LP Big", investor_class: "LP", commitment: 8_000_000,
      contributed: 1_000_000, distribution: 13_490_617,
      commitment_share: 0.8, contributed_share: 0.333333, split_basis: "commitment" },
    { id: "b", investor: "LP Small", investor_class: "LP", commitment: 2_000_000,
      contributed: 2_000_000, distribution: 3_372_654,
      commitment_share: 0.2, contributed_share: 0.666667, split_basis: "commitment" },
  ],
  split_mismatch: [
    { investor: "LP Big", commitment_share: 0.8, contributed_share: 0.333333 },
    { investor: "LP Small", commitment_share: 0.2, contributed_share: 0.666667 },
  ],
  // WF-SPLIT: the server publishes the disagreement itself now, rather than leaving the card to
  // infer it from the shares. Measured from the same request — `split_basis` "commitment" against a
  // waterfall that priced the LPs on contributed capital.
  lp_split_basis: "commitment", gp_split_basis: "commitment", split_basis_notes: [],
  // Only the LP side: the Sponsor is absent from this fixture's cap table, and on the real project
  // it funded in full, so its two shares coincide and no basis can move its dollars. Measured.
  basis_split: [{ side: "LP", split_basis: "commitment", waterfall_basis: "contributed" }],
});

/**
 * WF-SPLIT — the SAME uneven cap table with the project's operating agreement stated as
 * contributed. Measured: LP Big (funded $1m) $5,621,084.74, LP Small (funded $2m) $11,242,186.33 —
 * the one who funded twice as much now takes twice as much, and `basis_split` is EMPTY because the
 * split and the waterfall are finally on one footing.
 */
const UNEVEN_CONTRIB = wf({
  lp_contrib: 3_000_000, lp_commitment: 10_000_000,
  split_basis: "contributed", lp_split_basis: "contributed", gp_split_basis: "contributed",
  split_basis_notes: [], basis_split: [],
  per_investor: [
    { id: "b", investor: "LP Small", investor_class: "LP", commitment: 2_000_000,
      contributed: 2_000_000, distribution: 11_242_186.33,
      commitment_share: 0.2, contributed_share: 0.666667, split_basis: "contributed" },
    { id: "a", investor: "LP Big", investor_class: "LP", commitment: 8_000_000,
      contributed: 1_000_000, distribution: 5_621_084.74,
      commitment_share: 0.8, contributed_share: 0.333333, split_basis: "contributed" },
  ],
  split_mismatch: [
    { investor: "LP Small", commitment_share: 0.2, contributed_share: 0.666667 },
    { investor: "LP Big", commitment_share: 0.8, contributed_share: 0.333333 },
  ],
});

/** WF-SPLIT — contributed asked for on a deal nobody has funded. There is no denominator. */
const UNEVEN_REFUSED = wf({
  lp_basis: "committed", gp_basis: "committed",
  split_basis: "contributed", lp_split_basis: "commitment", gp_split_basis: "commitment",
  basis_split: [],
  split_basis_notes: [
    "LP: nothing has been called on this class, so there is no contributed share to allocate by "
    + "and the commitment share was used instead",
  ],
  per_investor: wf().per_investor.map((x) => ({ ...x, contributed: 0, contributed_share: null })),
  split_mismatch: [],
});

describe("the capital base is on the card, because every figure rests on it", () => {
  it("names the contributed base and the commitment behind it", () => {
    const b = basisLine(wf({ lp_contrib: 4_000_000, lp_commitment: 8_000_000 }));
    expect(b?.text).toContain("LP $4,000,000 contributed of $8,000,000 committed");
    expect(b?.tone).toBe("");
  });

  it("says COMMITTED, loudly, when nothing has been called", () => {
    // THE DEFECT: this case and the fully funded one produced identical distributions, IRRs and
    // multiples, so the old card showed the same screen for both.
    const b = basisLine(UNCALLED);
    expect(b?.text).toContain("COMMITTED (not yet called)");
    expect(b?.tone).toBe("crit");
  });

  it("names a MIXED basis, because the two sides fall back independently", () => {
    const b = basisLine(MIXED);
    expect(b?.text).toContain("DIFFERENT bases");
    expect(b?.text).toContain("LP $8,000,000 contributed");
    expect(b?.text).toContain("GP $2,000,000 COMMITTED");
    expect(b?.tone).toBe("crit");
  });

  it("omits the 'of X committed' clause when the capital is fully in", () => {
    expect(basisLine(wf())?.text).not.toContain("committed");
  });

  it("is null when the server sends no basis — an older one, or no cap table at all", () => {
    // `distwaterfall` returns `lp_basis: null` on the no-cap-table branch, where no waterfall ran:
    // naming a basis there would describe a calculation that did not happen.
    expect(basisLine(wf({ lp_basis: null, gp_basis: null }))).toBeNull();
    expect(basisLine(wf({ lp_basis: undefined, gp_basis: undefined }))).toBeNull();
  });
});

describe("a committed basis says what it means for the figures above", () => {
  it("names both sides and every figure it affects", () => {
    const n = uncalledNote(UNCALLED);
    expect(n).toContain("LP and GP capital has not been called");
    expect(n).toContain("both sides");
    expect(n).toContain("preferred return");
    expect(n).toContain("money nobody has contributed yet");
    // The comparison that makes it concrete.
    expect(n).toContain("the same figures as one fully funded");
  });

  it("names one side when only one fell back", () => {
    const n = uncalledNote(MIXED);
    expect(n).toContain("GP capital has not been called");
    expect(n).toContain("the GP");
    expect(n).not.toContain("both sides");
  });

  it("is silent when both sides are on contributed capital", () => {
    expect(uncalledNote(wf())).toBeNull();
    expect(uncalledNote(wf({ lp_basis: undefined, gp_basis: undefined }))).toBeNull();
  });
});

describe("the split-basis disagreement is reported, not silently repaired", () => {
  it("names each investor with BOTH shares", () => {
    const n = splitNote(UNEVEN);
    expect(n).toContain("split pro-rata to commitment");
    expect(n).toContain("priced that side on contributed capital");
    expect(n).toContain("LP Big (80.0% of commitments vs 33.3% of capital in)");
    expect(n).toContain("LP Small (20.0% of commitments vs 66.7% of capital in)");
    // The action, which is not "trust this number".
    expect(n).toContain("Confirm the basis against the operating agreement");
    // WF-SPLIT: and where the term lives, so the reader can act on the sentence rather than
    // only worry about it. A note that names a problem and not its setting is half a note.
    expect(n).toContain("waterfall.split_basis");
  });

  it("is silent when the two shares agree, which is the ordinary case", () => {
    expect(splitNote(wf())).toBeNull();
    expect(splitNote(wf({ split_mismatch: undefined }))).toBeNull();
  });

  // --- WF-SPLIT, 2027-01-01 -----------------------------------------------------------------
  it("WF-SPLIT says NOTHING about a deal whose agreement says contributed and is funded", () => {
    // The whole point of the setting. These investors STILL hold different shares of the two
    // bases — `split_mismatch` is non-empty — and the allocation is now correct, so warning here
    // would train the reader to dismiss the warning on the deals that need it.
    expect(UNEVEN_CONTRIB.split_mismatch).toHaveLength(2);
    expect(splitNote(UNEVEN_CONTRIB)).toBeNull();
  });

  it("WF-SPLIT the contributed basis actually moves the money to whoever funded it", () => {
    const rows = investorRows(UNEVEN_CONTRIB);
    const small = rows.find((r) => r.investor === "LP Small")!;
    const big = rows.find((r) => r.investor === "LP Big")!;
    // LP Small funded $2m against LP Big's $1m, so it takes twice as much. Under the shipped
    // commitment basis the same cap table gave LP Big $13,490,617 and LP Small $3,372,654.
    expect(small.distribution).toBe("$11,242,186");
    expect(big.distribution).toBe("$5,621,085");
  });

  it("WF-SPLIT a basis that could not be honoured is SAID, even when nothing disagrees", () => {
    // `basis_split` is empty — commitment split, committed waterfall, on one footing — and the
    // reader still asked for contributed and did not get it. A matching pair does not imply the
    // request was met, and that is a different fact needing its own field.
    expect(UNEVEN_REFUSED.basis_split).toEqual([]);
    const n = splitNote(UNEVEN_REFUSED);
    expect(n).toContain("nothing has been called on this class");
    expect(n).toContain("the commitment share was used instead");
  });

  it("WF-SPLIT rows are NOT ambered on a correctly configured contributed deal", () => {
    // The same failure as `splitNote`, one function over: `investorRows` toned off
    // `split_mismatch`, and on a deal whose agreement says contributed the shares differ on every
    // row of a CORRECT allocation, so every row went amber.
    expect(UNEVEN_CONTRIB.split_mismatch).toHaveLength(2);
    expect(investorRows(UNEVEN_CONTRIB).map((r) => r.tone)).toEqual(["", ""]);
    // ...and the deal that IS on two footings still is.
    expect(investorRows(UNEVEN).every((r) => r.tone === "warn")).toBe(true);
  });

  it("WF-SPLIT a fully funded deal ambers nothing, though its two bases differ by name", () => {
    // `wf()` is the measured fully-funded response: split basis `commitment`, waterfall basis
    // `contributed`, every share 1.0, dollars identical under both. Nothing to warn about.
    expect(wf().lp_basis).toBe("contributed");
    expect(wf().split_basis).toBe("commitment");
    expect(investorRows(wf()).map((r) => r.tone)).toEqual(["", ""]);
  });

  it("WF-SPLIT a contributed-split row says so, and a row without the field says nothing", () => {
    // The contributed case, so the label is not a constant that happens to read correctly.
    const rows = investorRows(UNEVEN_CONTRIB);
    expect(rows[0]!.shares).toContain("split by capital funded");
    expect(rows[0]!.shares).not.toContain("split by commitments");
    // And a row from before the field existed carries no claim at all, rather than a default one.
    const bare = investorRows(wf({
      per_investor: wf().per_investor.map(({ split_basis: _s, ...rest }) => rest),
    }));
    expect(bare.every((r) => !r.shares.includes("split by"))).toBe(true);
  });

  it("WF-SPLIT falls back to the per-investor set on a response with no basis_split", () => {
    // Before this shipped the split was always by commitment, so the old trigger WAS the right
    // one for that data. An absent field is not an answer.
    const { basis_split: _b, ...legacy } = UNEVEN;
    expect(investorRows(legacy as typeof UNEVEN).every((r) => r.tone === "warn")).toBe(true);
  });

  it("WF-SPLIT is silent on an old response that carries none of the new fields", () => {
    // A cached or replayed response from before the setting shipped. Absent is not disagreeing.
    const { basis_split: _b, split_basis_notes: _n, ...legacy } = UNEVEN_CONTRIB;
    expect(splitNote(legacy as typeof UNEVEN_CONTRIB)).toBeNull();
  });
});

describe("each investor row carries both shares, so the figure can be checked", () => {
  it("renders the distribution with the commitment, the capital in, and both shares", () => {
    const rows = investorRows(UNEVEN);
    expect(rows[0]).toEqual({
      investor: "LP Big", distribution: "$13,490,617", commitment: "$8,000,000",
      contributed: "$1,000,000",
      // WF-SPLIT: and WHICH of those two the $13,490,617 followed. Two percentages with neither
      // marked is the question this item is about, printed and left unanswered.
      shares: "80.0% committed / 33.3% funded · split by commitments", tone: "warn",
    });
    // The measured injustice, in two adjacent rows: more funded, less distributed.
    expect(rows[1]!.contributed).toBe("$2,000,000");
    expect(rows[1]!.distribution).toBe("$3,372,654");
  });

  it("marks only the mismatched investors", () => {
    expect(investorRows(wf()).map((r) => r.tone)).toEqual(["", ""]);
  });

  it("renders an em-dash for a funded share that does not exist yet", () => {
    // `contributed_share` is null when nothing has been called on that side; `usd`/`pct` must not
    // turn that into a confident 0%. WF-SPLIT added the basis clause, and on exactly this row it
    // earns its place: one share is an em-dash, so "split by commitments" is the only thing that
    // says the figure rests on the other one rather than on nothing.
    expect(investorRows(UNCALLED)[0]!.shares)
      .toBe("100.0% committed / — funded · split by commitments");
  });
});

describe("the returns line keeps its substance", () => {
  it("renders distributions, IRRs, multiples, pref and style", () => {
    expect(returnsLine(wf())).toBe(
      "LP $18,302,056 (IRR 18.0%, 2.29x) · GP $1,697,944 (0.85x) · pref 8.0% american");
  });

  it("renders an em-dash for a null IRR rather than 0%", () => {
    expect(returnsLine(wf({ lp_irr: null }))).toContain("IRR —");
  });
});

describe("the tone tokens are literal", () => {
  it("names properties the stylesheets define", () => {
    expect(TONE_CSS.crit).toBe("var(--status-crit)");
    expect(TONE_CSS[""]).toBe("");
  });
});

describe("WF-SPLIT review finding B — a Co-GP row keeps its warning", () => {
  // `investor_class` has THREE values (LP, GP, Co-GP) and this reader tested the raw class against
  // a set holding only "LP"/"GP", so every Co-GP row silently lost its warning tone — the same
  // defect the server had in `basis_split`, in two places because the derivation lived in neither.
  // The server now publishes the side it derived; this reads that.
  const coGp = wf({
    lp_contrib: 8_000_000, lp_commitment: 8_000_000,
    gp_contrib: 1_000_000, gp_commitment: 2_000_000,
    basis_split: [{ side: "GP", split_basis: "commitment", waterfall_basis: "contributed" }],
    per_investor: [
      { id: "a", investor: "Fund I", investor_class: "LP", side: "LP", commitment: 8_000_000,
        contributed: 8_000_000, distribution: 14_000_000,
        commitment_share: 1, contributed_share: 1, split_basis: "commitment" },
      { id: "b", investor: "Sponsor co-invest", investor_class: "Co-GP", side: "GP",
        commitment: 1_500_000, contributed: 500_000, distribution: 4_500_000,
        commitment_share: 0.75, contributed_share: 0.5, split_basis: "commitment" },
    ],
  });

  it("tones the Co-GP row from the side the server derived, not its class string", () => {
    const rows = investorRows(coGp);
    const row = rows.find((r) => r.investor === "Sponsor co-invest")!;
    expect(row.tone).toBe("warn");
  });

  it("falls back to the class when a response predates the `side` field", () => {
    // An older response has no `side`; a plain "GP" must still tone, so the fallback is live.
    const legacy = wf({
      ...coGp,
      per_investor: coGp.per_investor.map(({ side: _side, ...rest }) => rest),
    });
    const rows = investorRows(legacy);
    expect(rows.find((r) => r.investor === "Sponsor co-invest")!.tone).toBe("");
    // ...and that is exactly the pre-fix behaviour, which is why the server publishes the side:
    // the fallback cannot classify "Co-GP" and does not pretend to.
  });
});

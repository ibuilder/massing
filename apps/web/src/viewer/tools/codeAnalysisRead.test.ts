/**
 * EXIT-REMOTE / SPRINKLER-UNASKED, the screen half.
 *
 * `services/api/test_exit_remote.py` gates the engine and the doors, and it is source-level about
 * this client — it can see that a coverage field is named in a file, never that a reader would see
 * it. *The complement to a source-level check is the consumer's own test.* These are the three
 * sentences a plan reviewer actually reads, and each asserts a distinction that a boolean would lose.
 *
 * The load-bearing arm is the third state. For as long as this panel has existed it printed
 * "Sprinklered (NFPA-13): no" on every model ever analysed, because it never sent the parameter and
 * the route defaulted to `false`. A render that cannot say "not recorded" puts that back.
 */
import { describe, expect, it } from "vitest";

import type { CodeAnalysis } from "../../api/codecheck";
import { remotenessReading, sprinklerCell } from "./codeAnalysisRead";

type XS = CodeAnalysis["exit_separation"];

const level = (storey: string, sep: number, diag = 38.42) => ({
  storey, stairs: 2, separation_m: sep, diagonal_m: diag,
  required_half_m: +(diag / 2).toFixed(2), required_third_m: +(diag / 3).toFixed(2),
  meets_half: sep >= diag / 2, meets_third: sep >= diag / 3,
  ok: sep >= diag / 2 ? true : sep >= diag / 3 ? null : false,
});

const xs = (o: Partial<XS> = {}): XS => {
  const levels = o.levels ?? [level("Level 1", 13.97)];
  const w = levels[0];
  return {
    code: "IBC 1007.1.1", compliant: o.compliant === undefined ? null : o.compliant,
    depends_on_sprinklers: o.depends_on_sprinklers ?? true,
    levels_evaluated: o.levels_evaluated ?? levels.length,
    levels_unevaluated: o.levels_unevaluated ?? 0,
    flags: o.flags ?? [], note: o.note ?? "measured between modelled stairs",
    sprinklered: o.sprinklered === undefined ? null : o.sprinklered,
    sprinkler_basis: o.sprinkler_basis ?? "not_modelled",
    sprinkler_note: o.sprinkler_note ?? "No fire-suppression elements in the model. This does not mean the building is unsprinklered.",
    suppression_elements: o.suppression_elements ?? 0,
    worst: o.worst === undefined ? (w ? { storey: w.storey, separation_m: w.separation_m, diagonal_m: w.diagonal_m, required_half_m: w.required_half_m, required_third_m: w.required_third_m, meets_half: w.meets_half, meets_third: w.meets_third } : null) : o.worst,
    levels, unevaluated: o.unevaluated ?? [],
    ...o,
  } as XS;
};

describe("sprinklerCell — three states, not two", () => {
  it("says NOT RECORDED when the model is silent, and never 'no'", () => {
    const c = sprinklerCell({ sprinklered: null, sprinkler_basis: "not_modelled", suppression_elements: 0 });
    expect(c.text).toBe("not recorded — the model does not say");
    expect(c.text).not.toMatch(/\bno\b/);          // the shipped defect, in one assertion
    expect(c.resolved).toBe(false);
  });

  it("distinguishes a STATED no from an unrecorded one — they imply opposite thresholds", () => {
    const stated = sprinklerCell({ sprinklered: false, sprinkler_basis: "stated", suppression_elements: null });
    const silent = sprinklerCell({ sprinklered: null, sprinkler_basis: "not_modelled", suppression_elements: 0 });
    expect(stated.text).toBe("no — stated for this project");
    expect(stated.text).not.toBe(silent.text);
    expect(stated.resolved).toBe(true);
  });

  it("counts the modelled system rather than just asserting it", () => {
    expect(sprinklerCell({ sprinklered: true, sprinkler_basis: "modelled", suppression_elements: 412 }).text)
      .toBe("yes — 412 suppression element(s) in the model");
    expect(sprinklerCell({ sprinklered: true, sprinkler_basis: "stated", suppression_elements: null }).text)
      .toBe("yes — stated for this project");
  });
});

describe("remotenessReading — a withheld verdict reads as an open question", () => {
  it("names BOTH thresholds and the premise when the answer hangs on sprinklers", () => {
    const r = remotenessReading(xs());
    expect(r.headline).toContain("13.97 m apart");
    expect(r.headline).toContain("19.21 m (half)");
    expect(r.headline).toContain("12.81 m (a third)");
    expect(r.headline).toContain("depends on the sprinkler premise");
    expect(r.headline).not.toContain("meets the rule");     // not a pass
    expect(r.headline).not.toContain("DOES NOT MEET");      // and not a fail
    expect(r.tone).toBe("");                                // neither green nor red
    expect(r.measured).toBe(true);
  });

  it("resolves to a pass or a fail once the premise is settled", () => {
    expect(remotenessReading(xs({ compliant: true, depends_on_sprinklers: false })).tone).toBe("ok");
    expect(remotenessReading(xs({ compliant: false, depends_on_sprinklers: false })).tone).toBe("bad");
    expect(remotenessReading(xs({ compliant: true, depends_on_sprinklers: false })).headline)
      .toContain("meets the rule");
  });

  it("reports the unmeasured storeys — a verdict over a subset says which subset", () => {
    const r = remotenessReading(xs({ levels_unevaluated: 3 }));
    expect(r.headline).toContain("3 storey(s) could not be measured");
    expect(r.coverage).toBe("1 storey(s) measured, 3 not");
  });

  it("refuses rather than scoring when nothing could be measured at all", () => {
    const r = remotenessReading(xs({
      levels: [], worst: null, levels_evaluated: 0, levels_unevaluated: 2,
      unevaluated: [{ storey: "Level 1", stairs: 1, reason: "one_exit", detail: "only one stair" },
                    { storey: "Level 2", stairs: 1, reason: "one_exit", detail: "only one stair" }],
    }));
    expect(r.measured).toBe(false);
    expect(r.tone).toBe("");
    expect(r.headline).toContain("one_exit");
    expect(r.headline).not.toContain("meets the rule");
    expect(r.coverage).toBe("2 storey(s) unmeasured");
  });
});

describe("EXIT-REVIEW — `compliant: null` now has TWO causes, and the panel must tell them apart", () => {
  // R4 made the building verdict withhold when a storey could not be measured, so `null` stopped
  // meaning one thing. This reader still said "depends on the sprinkler premise" for every null —
  // on a model with 36 heads modelled, where that question is ANSWERED, and the real reason is
  // that one storey was not measurable. *A second cause added to an existing sentinel is a defect
  // in every consumer that reads the sentinel rather than the cause*, and the server publishes the
  // cause (`depends_on_sprinklers`) beside it.
  it("names the unmeasured storey when the sprinkler question is already answered", () => {
    const r = remotenessReading(xs({
      compliant: null, depends_on_sprinklers: false, sprinklered: true,
      suppression_elements: 36, levels_evaluated: 4, levels_unevaluated: 1,
    }));
    expect(r.headline).not.toContain("depends on the sprinkler premise");
    expect(r.headline).toContain("not every storey could be measured");
    expect(r.headline).toContain("1 storey(s) could not be measured");
    expect(r.tone).toBe("");
  });

  it("still names the sprinkler premise when THAT is what the answer turns on", () => {
    const r = remotenessReading(xs({
      compliant: null, depends_on_sprinklers: true, levels_evaluated: 3, levels_unevaluated: 0,
    }));
    expect(r.headline).toContain("depends on the sprinkler premise");
    expect(r.headline).not.toContain("not every storey could be measured");
  });

  it("names BOTH when both are open, rather than picking one", () => {
    // The two causes are not exclusive: an unmeasured storey does not answer the sprinkler
    // question, so a reader who sees only one of them is told to chase the wrong thing.
    const r = remotenessReading(xs({
      compliant: null, depends_on_sprinklers: true, levels_evaluated: 2, levels_unevaluated: 2,
    }));
    expect(r.headline).toContain("depends on the sprinkler premise");
    expect(r.headline).toContain("not every storey could be measured");
  });
});

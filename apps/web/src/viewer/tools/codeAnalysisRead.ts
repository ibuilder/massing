/**
 * EXIT-REMOTE / SPRINKLER-UNASKED — how the code-analysis panel reads the sprinkler premise and the
 * exit-remoteness verdict.
 *
 * Extracted as pure functions rather than left inline in `analyseSection.ts` for one reason: nothing
 * could assert the inline version. The engine half is gated by `services/api/test_exit_remote.py`,
 * and that gate is source-level about the client — it can see that a coverage field is mentioned in
 * a file, never that a reader would see it. *A source-level check's complement is the consumer's own
 * test*, and a consumer with no seam has no test.
 *
 * The distinction these carry is the whole item: `sprinklered` is **three** states, not two, and
 * `compliant` is withheld rather than decided while the premise is open. Fold either into a boolean
 * and the panel goes back to printing "no" on every model ever analysed.
 */
import type { CodeAnalysis } from "../../api/codecheck";

export type SprinklerCell = { text: string; resolved: boolean };

/** The "Sprinklered (NFPA-13)" cell — three states, each naming what the answer rests on. */
export function sprinklerCell(r: Pick<CodeAnalysis, "sprinklered" | "sprinkler_basis" | "suppression_elements">): SprinklerCell {
  if (r.sprinklered === true) {
    return {
      text: r.sprinkler_basis === "modelled"
        ? `yes — ${r.suppression_elements} suppression element(s) in the model`
        : "yes — stated for this project",
      resolved: true,
    };
  }
  if (r.sprinklered === false) return { text: "no — stated for this project", resolved: true };
  // `null`: the IFC does not say and nobody has. NOT "no" — the two imply opposite thresholds
  // downstream, and reading this as "no" is the defect the whole item is about.
  return { text: "not recorded — the model does not say", resolved: false };
}

export type RemotenessReading = {
  headline: string;
  tone: "ok" | "bad" | "";
  /** Present whenever any storey could not be measured — a verdict over a subset says so. */
  coverage: string;
  measured: boolean;
};

/** The IBC 1007.1.1 row. Returns `measured: false` when there is nothing to rule on. */
export function remotenessReading(xs: CodeAnalysis["exit_separation"]): RemotenessReading {
  const unmeasured = xs.levels_unevaluated
    ? ` ${xs.levels_unevaluated} storey(s) could not be measured.`
    : "";
  if (!xs.worst) {
    return {
      headline: xs.levels_unevaluated
        ? `Remoteness of exits (IBC 1007.1.1) — not measured on ${xs.levels_unevaluated} storey(s): `
          + `${xs.unevaluated.map((u) => `${u.storey} (${u.reason})`).join(", ")}. ${xs.note}`
        : "Remoteness of exits (IBC 1007.1.1) — no modelled stairs to measure.",
      tone: "",
      coverage: xs.levels_unevaluated ? `${xs.levels_unevaluated} storey(s) unmeasured` : "nothing measured",
      measured: false,
    };
  }
  const w = xs.worst;
  // Withheld, not decided -- and since EXIT-REVIEW there are TWO reasons it can be withheld, so
  // the panel reads the CAUSE the server publishes rather than the sentinel. (1) The separation
  // clears a third of the diagonal and not a half, so the answer IS the sprinkler question, and a
  // pre-flight that scores that as a pass is the one failure mode a plan reviewer cannot recover
  // from. (2) Every measured storey complies but one could not be measured, so there is no verdict
  // for the BUILDING -- R4. Reading `compliant === null` alone printed reason (1) on a model with
  // 36 heads modelled, where that question is answered: *a second cause added to an existing
  // sentinel is a defect in every consumer that reads the sentinel instead of the cause.* Both are
  // named when both are open, because an unmeasured storey does not answer the sprinkler question
  // and a reader shown one of them chases the wrong thing.
  const withheld = [
    xs.depends_on_sprinklers ? `depends on the sprinkler premise. ${xs.sprinkler_note}` : "",
    xs.levels_unevaluated ? "no verdict for the whole building: not every storey could be measured" : "",
  ].filter(Boolean).join(" Also, ");
  const verdict = xs.compliant === true ? "meets the rule"
    : xs.compliant === false ? "DOES NOT MEET the rule"
    : withheld || "no verdict: the rule could not be decided on this model";
  return {
    headline: `Remoteness of exits (IBC 1007.1.1) — worst storey ${w.storey}: exits `
      + `${w.separation_m.toFixed(2)} m apart on a ${w.diagonal_m.toFixed(2)} m diagonal. `
      + `Required ${w.required_half_m.toFixed(2)} m (half), or ${w.required_third_m.toFixed(2)} m `
      + `(a third) with sprinklers. -> ${verdict}${unmeasured}`,
    tone: xs.compliant === true ? "ok" : xs.compliant === false ? "bad" : "",
    coverage: `${xs.levels_evaluated} storey(s) measured`
      + (xs.levels_unevaluated ? `, ${xs.levels_unevaluated} not` : ""),
    measured: true,
  };
}

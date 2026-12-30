import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * PAGES-GUARD — the public build is measured BEFORE a merge, and its budget cannot drift.
 *
 * The public site deployed nothing between 2026-09-01 and 2026-12-29. Every run that reached the
 * budget step failed, and the cause was not the site: the shell budget existed TWICE — the default in
 * `scripts/bundle-budget.mjs` and an absolute override in `pages.yml` — coupled by a comment reading
 * *"when the default budget moves, move this by the same amount"*. The default moved 220 → 225 and
 * the override did not follow, so the public budget sat BELOW the artefact it gated, for four months.
 *
 * **Two separate failures, and the second is why it lasted.** The budget was wrong, and the only
 * thing that ever built the public configuration was a push to main — so the audience for the failure
 * was main itself, and a red main from a site nobody watches is a red nobody reads. *A check that
 * runs only after the merge reports a defect to the one person who can no longer prevent it.*
 *
 * So this gate rules on both halves:
 *   - the override is the RELATIVE form (`"+121"`), because a relative allowance cannot drift from the
 *     number it is relative to — an absolute here is the defect that shipped, by construction;
 *   - a pull request builds the public configuration and runs the budget on it, publishing nothing.
 *
 * **What it deliberately does NOT do is re-derive the allowance by compressing the corpus.** Measured
 * 2026-12-30: brotli of the minified corpus is 120.8 KB standalone, while its marginal cost inside the
 * entry chunk is 113.3 KB (340.0 public − 226.7 default) — standalone OVERSTATES it, because brotli
 * does better sharing a window with the rest of the chunk. A gate asserting "allowance ≥ standalone
 * cost at the ceiling" would demand +129 and red a tree whose public build passes with 9 KB to spare.
 * *A derivation that is sound in the safe direction is still wrong if it reds correct input*, so the
 * allowance is checked by PROVENANCE instead: it was derived against a stated ceiling, and if that
 * ceiling moves the derivation is stale and must be redone with a build.
 *
 * **Nor does it assert a FLOOR on the allowance, and that omission is deliberate and measured.** An
 * allowance set too low is caught by the pull-request build itself, which is the half this item adds:
 * verified 2026-12-30 on the real public dist — `"+121"` passes at 340.0 of 349 KB, `"+100"` fails
 * with *"shell 340.0 KB exceeds 328 KB"*. Asserting it here as well would need the marginal corpus
 * cost, which needs a build, which is the thing the build already does. *An absent assertion that
 * reads as an oversight costs more than one that is explained*, so: the gate owns the SHAPE of the
 * budget and the REACH of the check; the build owns the number.
 */

const WEB = process.cwd();                                    // apps/web under vitest
const ROOT = join(WEB, "..", "..");
const PAGES = readFileSync(join(ROOT, ".github", "workflows", "pages.yml"), "utf8");
const CI = readFileSync(join(ROOT, ".github", "workflows", "ci.yml"), "utf8");
const SCRIPT = readFileSync(join(WEB, "scripts", "bundle-budget.mjs"), "utf8");
const SIZES = readFileSync(join(ROOT, "services", "api", "test_file_sizes.py"), "utf8");

/**
 * The workflow is read with anchored regexes and no YAML parser, which is what
 * `shell/toolchainDocs.test.ts` already does to this same file — `js-yaml` ships no types, and this
 * repo does not add an `@types` package for one test. The hazard of regex-over-YAML is a pattern that
 * matches NOTHING and reports a clean tree in the same words as a clean tree, so every derivation
 * below is asserted non-empty before anything is concluded from it.
 */
const section = (text: string, start: RegExp, end: RegExp): string => {
  const m = start.exec(text);
  if (!m) return "";
  const rest = text.slice(m.index + m[0].length);
  const e = end.exec(rest);
  return e ? rest.slice(0, e.index) : rest;
};

const TRIGGERS = section(PAGES, /^on:\n/m, /^[a-z]/m);
const PR_BLOCK = section(TRIGGERS, /^ {2}pull_request:\n/m, /^ {2}[a-z_]+:/m);
const CONCURRENCY = section(PAGES, /^concurrency:\n/m, /^[a-z]/m);
const BUILD_JOB = section(PAGES, /^ {2}build:\n/m, /^ {2}deploy:/m);
const DEPLOY_JOB = section(PAGES, /^ {2}deploy:\n/m, /^[a-z]/m);
/** Steps are at six-space indent, so splitting on their dash is the step boundary. */
const STEPS = BUILD_JOB.split(/^ {6}- /m).slice(1);
const stepWith = (needle: string) => STEPS.find((t) => t.includes(needle));
const ifOf = (step: string) => /^\s*if:\s*(.+)$/m.exec(step)?.[1] ?? "";

const budgetStep = stepWith("npm run budget");
const budgetValue = budgetStep ? /^\s*BUNDLE_BUDGET_KB:\s*"([^"]+)"/m.exec(budgetStep)?.[1] ?? "" : "";

describe("PAGES-GUARD: the workflow parsed at all", () => {
  it("found every block the assertions below are about", () => {
    // Without this the whole file is a list of confident statements about an empty string.
    for (const [name, text] of [["on:", TRIGGERS], ["concurrency:", CONCURRENCY],
      ["jobs.build", BUILD_JOB], ["jobs.deploy", DEPLOY_JOB]] as const) {
      expect(text, `${name} did not parse out of pages.yml — this file is measuring nothing`).not.toBe("");
    }
    expect(STEPS.length, "no build steps parsed out of pages.yml").toBeGreaterThan(4);
  });
});

describe("PAGES-GUARD: the public budget is one number, not two", () => {
  it("finds the step it rules on — without this every assertion below is vacuous", () => {
    // `pages.yml` ran NO size check of any kind until 2026-08-06, so "the step is missing" is a state
    // this file has to be able to tell apart from "the step passes".
    expect(budgetStep, "pages.yml no longer runs `npm run budget` — the public build is unmeasured again")
      .toBeDefined();
    expect(budgetValue, "the budget step sets no BUNDLE_BUDGET_KB").not.toBe("");
  });

  it("sets the public budget as a RELATIVE allowance, never an absolute", () => {
    const v = budgetValue.trim();
    expect(v, `BUNDLE_BUDGET_KB=${JSON.stringify(v)} is an absolute budget. That is the defect that `
      + "cost four months of failed deploys: a second copy of the shell budget, coupled to the first "
      + "only by a comment. Write it as \"+N\" — the allowance for the inlined demo corpus — so a "
      + "change to the default carries here by construction.").toMatch(/^\+\s*\d+(\.\d+)?$/);
  });

  it("keeps the default budget in exactly one place", () => {
    // The relative form is only single-source if nothing ELSE overrides it. `ci.yml` measures the
    // default build and must take the script's own number; an override there would reintroduce the
    // same two-copies problem one file over.
    expect(/^\s*const DEFAULT_BUDGET_KB = (\d+)/m.exec(SCRIPT)?.[1],
      "scripts/bundle-budget.mjs no longer declares a single DEFAULT_BUDGET_KB").toBeDefined();
    // Anchored to a real key, not a mention: a comment in ci.yml naming the variable is not an override.
    expect(CI, "ci.yml now overrides BUNDLE_BUDGET_KB, so the shell budget is written down twice again")
      .not.toMatch(/^\s*BUNDLE_BUDGET_KB:/m);
  });

  it("was derived against the demo-corpus ceiling that is still in force", () => {
    // The allowance is `in-shell cost now x (ceiling / corpus now)`, so the corpus GROWING is covered
    // by construction — the product does not move. Only a change to the ceiling invalidates it, and
    // that is the one thing this can check without building.
    const DERIVED_AGAINST = 1_500_000;              // DEMO_MAX_BYTES when +121 was derived, 2026-12-30
    const ceiling = Number(/^DEMO_MAX_BYTES = ([\d_]+)/m.exec(SIZES)?.[1]?.replace(/_/g, ""));
    expect(ceiling, "DEMO_MAX_BYTES was not found in services/api/test_file_sizes.py").toBeGreaterThan(0);
    expect(ceiling, `DEMO_MAX_BYTES moved ${DERIVED_AGAINST} -> ${ceiling}, so the public allowance `
      + "no longer covers the corpus reaching its ceiling and the two ratchets over this one artefact "
      + "may now be unsatisfiable. Re-derive it: build with VITE_PAGES=1 and VITE_BASE=/app/, measure "
      + "both shells, and update the allowance in pages.yml and the constant here together.")
      .toBe(DERIVED_AGAINST);
    // ...and the derivation's own precondition: the corpus is UNDER that ceiling. Scaling to a ceiling
    // the corpus has already passed would under-provision rather than over-provision.
    const corpus = readFileSync(join(WEB, "src", "demo", "demoData.json")).length;
    expect(corpus, "the demo corpus is past DEMO_MAX_BYTES; the allowance's derivation does not hold")
      .toBeLessThanOrEqual(ceiling);
  });
});

describe("PAGES-GUARD: a pull request measures the public build and publishes nothing", () => {
  it("builds the public configuration on pull requests", () => {
    expect(PR_BLOCK, "pages.yml no longer runs on pull requests, so the public build is measured only "
      + "after a merge — which is how a four-month failure stayed invisible").not.toBe("");
    const paths = [...PR_BLOCK.matchAll(/^\s*- "([^"]+)"/gm)].map((m) => m[1]);
    expect(paths.length, "the pull-request trigger lists no paths").toBeGreaterThan(0);
    // The source that can move the shell. The root lockfile is here and in neither deploy filter: a
    // dependency bump is shell bytes and triggers no deploy of its own.
    for (const p of ["apps/web/**", "package-lock.json", ".github/workflows/pages.yml"]) {
      expect(paths, `the pull-request filter no longer covers ${p}`).toContain(p);
    }
  });

  it("builds the PUBLIC configuration, not the default one", () => {
    const build = stepWith("npm run build --workspace apps/web");
    expect(build, "the build step is gone from pages.yml").toBeDefined();
    expect(/^\s*VITE_PAGES:\s*"1"/m.test(build!), "the build step no longer sets VITE_PAGES — a PR "
      + "would measure the default shell and report it as the public one, which is the configuration "
      + "that was unguarded").toBe(true);
  });

  it("does not deploy, configure or upload from a pull request", () => {
    expect(ifOf(DEPLOY_JOB), "the deploy job is no longer gated off pull requests — a PR would "
      + "publish to the live site").toMatch(/pull_request/);
    for (const action of ["actions/configure-pages", "actions/upload-pages-artifact"]) {
      const step = stepWith(action);
      expect(step, `${action} is gone from the build job`).toBeDefined();
      expect(ifOf(step!), `${action} is no longer gated off pull requests`).toMatch(/pull_request/);
    }
  });

  it("gives a pull-request build its own concurrency slot", () => {
    // `cancel-in-progress: true` is right for deploys and catastrophic across events: with one group
    // for everything, a push to any open PR cancels a LIVE deploy of main.
    const group = /^\s*group:\s*(.+)$/m.exec(CONCURRENCY)?.[1] ?? "";
    expect(group, "the concurrency group did not parse").not.toBe("");
    expect(group, "the concurrency group no longer distinguishes a pull request from a push, so a PR "
      + "build and a live deploy share one cancelling slot").toMatch(/pull_request/);
    expect(group, "the pull-request group is not per-branch, so two PRs cancel each other")
      .toMatch(/github\.ref/);
  });
});

describe("PAGES-GUARD: the script resolves the relative form", () => {
  // Behaviour, not source: the assertions above are all about files, and a `+N` that the script does
  // not understand would satisfy every one of them while failing the build with exit 2.
  const fixture = () => {
    const dir = mkdtempSync(join(tmpdir(), "budget-"));
    // The script resolves `cwd/dist`, and the entry is parsed out of `dist/index.html`. The `/app/`
    // prefix is the Pages build's `VITE_BASE`, so the fixture also exercises the segment match that
    // lets one script measure both configurations.
    mkdirSync(join(dir, "dist", "assets"), { recursive: true });
    for (const f of ["index-aaaa.js", "three-bbbb.js", "thatopen-cccc.js"]) {
      writeFileSync(join(dir, "dist", "assets", f), "/* fixture */\n");
    }
    writeFileSync(join(dir, "dist", "index.html"),
      '<script type="module" src="/app/assets/index-aaaa.js"></script>');
    return dir;
  };
  const run = (env: Record<string, string>) => {
    const cwd = fixture();
    try {
      return { out: execFileSync(process.execPath, [join(WEB, "scripts", "bundle-budget.mjs")],
        { cwd, env: { ...process.env, ...env }, encoding: "utf8" }), code: 0 };
    } catch (e) {
      const err = e as { status: number; stdout?: string; stderr?: string };
      return { out: `${err.stdout ?? ""}${err.stderr ?? ""}`, code: err.status };
    }
  };
  const DEFAULT_KB = Number(/^\s*const DEFAULT_BUDGET_KB = (\d+)/m.exec(SCRIPT)![1]);

  it("adds a +N allowance to its own default, and says so", () => {
    const { out, code } = run({ BUNDLE_BUDGET_KB: "+121" });
    expect(code, out).toBe(0);
    expect(out).toContain(`budget ${DEFAULT_KB + 121} KB = ${DEFAULT_KB} + 121`);
  });

  it("still takes an absolute budget, and uses its default with none set", () => {
    expect(run({ BUNDLE_BUDGET_KB: "349" }).out).toContain("budget 349 KB");
    expect(run({ BUNDLE_BUDGET_KB: "" }).out).toContain(`budget ${DEFAULT_KB} KB`);
  });

  it("refuses a value it cannot parse instead of falling back to the default", () => {
    // Falling back would be the whole defect class in miniature: a budget that quietly becomes the
    // wrong one, with a green step over it.
    const { out, code } = run({ BUNDLE_BUDGET_KB: "349 KB" });
    expect(code, out).toBe(2);
    expect(out).toContain("neither a number");
  });
});

"""AUDIT-EMPTY — the npm advisory gate must not believe an EMPTY answer from the registry.

Run: PYTHONPATH="src:../data/src" ./.venv/bin/python test_audit_empty_guard.py

WHY THIS EXISTS
---------------
`scripts/audit_npm_gate.py` was written against the lesson that a broken check must not read as a
clean one, and its own docstring says so. It guarded the two shapes where the ANSWER IS MISSING:

    report does not parse            -> BROKEN CHECK, exit 2
    report has no `vulnerabilities`  -> BROKEN CHECK, exit 2

and not the shape where the answer is PRESENT AND EMPTY, which reads byte-for-byte like a clean
tree. That is the one that shipped. Measured on PR #625:

    19:29:54Z  job 164189198809  npm ci -> "added 621 packages, and audited 623 packages"
                                        -> "3 moderate severity vulnerabilities"   gate FAILED
    19:58:13Z  job 164201573446  npm ci -> "added 621 packages, and audited 623 packages"
                                        -> "found 0 vulnerabilities"               gate PASSED
                 printed: "OK — no fixable npm advisory outside the exemption list
                           (0 unfixed, 0 exempt)."

Same lockfile, same 623 packages, 28 minutes apart. The advisories had NOT been withdrawn: audited
locally four consecutive times afterwards, the same tree reported the same 4 vulnerable packages
(glob, rimraf, vite-plugin-pwa, workbox-build) every time. So the registry served an empty advisory
set for one request and the gate reported it as a clean supply chain.

**A security gate that treats "nobody answered" as "nothing to report" is worse than no gate**, because
its green is read as evidence. And the failure is quiet in the one direction that matters: a
transient red costs a re-run, a transient green is what a release is cut on.

TWO THINGS THE FIX HAD TO GET RIGHT, both learned rather than designed:

1. **A count of audited packages would NOT have caught it.** The obvious precondition — "did the
   audit examine the tree we expected?" — passes: npm audited all 623 packages in BOTH runs and
   said so. The population was right; the VERDICT over it was empty. *A precondition on the input
   cannot see a service that answered about the right input and answered wrongly.*

2. **The evidence has to come from outside the report.** Hence the canary: a throwaway lockfile
   pinning a package that certainly has advisories. If the service reports that one clean too, its
   silence about our tree is worth nothing. The canary is consulted ONLY for an empty report — a
   non-empty one is self-evidencing, so the common path costs no extra call.

The verdict is a PURE function so each arm can be mutated here without reaching the registry, and
this file reinstates the pre-fix `_audit` and requires the false green to come back.
"""
from __future__ import annotations

import ast
import importlib.util
import pathlib
import sys

#: Anchored on __file__, never on the working directory: run_tests.py runs from services/api and
#: ci.yml invokes it from the repo root, and `rglob` over a missing directory raises nothing and
#: yields nothing -- which is how test_scratch_ignored and test_schema_types_agree each shipped a
#: confident number about a tree they never read.
ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
GATE = ROOT / "scripts" / "audit_npm_gate.py"

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"   {detail}" if detail else ""))
    if not ok:
        failures.append(label)


def load_gate():
    spec = importlib.util.spec_from_file_location("audit_npm_gate_under_test", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


assert GATE.is_file(), f"the gate under test is missing: {GATE}"
g = load_gate()
SRC = GATE.read_text()

# --------------------------------------------------------------------------------------------
# PRECONDITION: the thing we are about to assert over actually exists and is reachable.
# --------------------------------------------------------------------------------------------
check("the gate exposes a pure verdict function", callable(getattr(g, "empty_verdict_problem", None)))
check("the gate declares a canary package", isinstance(getattr(g, "CANARY", None), tuple) and len(g.CANARY) == 2,
      f"CANARY={getattr(g, 'CANARY', None)}")

# --------------------------------------------------------------------------------------------
# ① A NON-EMPTY report is self-evidencing -- believed even if the canary says nothing.
#    This arm is what keeps the canary off the hot path; if it inverted, every ordinary red run
#    would make a second registry call and a canary outage would mask real findings.
# --------------------------------------------------------------------------------------------
REAL = {"glob": {"severity": "moderate"}, "rimraf": {"severity": "moderate"}}
check("① a report WITH findings is believed, canary or no canary",
      g.empty_verdict_problem(REAL, True) is None
      and g.empty_verdict_problem(REAL, False) is None
      and g.empty_verdict_problem(REAL, None) is None)

# --------------------------------------------------------------------------------------------
# ② An EMPTY report is believed ONLY when the canary proves the service answers.
# --------------------------------------------------------------------------------------------
check("② empty + canary sees advisories -> believed (a genuinely clean tree still passes)",
      g.empty_verdict_problem({}, True) is None)

# --------------------------------------------------------------------------------------------
# ③ An EMPTY report with a BLIND canary is refused -- the shipped defect.
# --------------------------------------------------------------------------------------------
blind = g.empty_verdict_problem({}, False)
check("③ empty + canary ALSO clean -> refused", isinstance(blind, str) and bool(blind),
      (blind or "")[:90])
check("③ the refusal names the canary, so the reader can check it themselves",
      isinstance(blind, str) and g.CANARY[0] in blind and g.CANARY[1] in blind)

# --------------------------------------------------------------------------------------------
# ④ An EMPTY report with an UNRUNNABLE canary is refused too. Distinct from ③ on purpose: offline,
#    npm missing and a timeout are not evidence of a clean tree either, and collapsing them into
#    "canary is falsy" would be the same conflation the gate's own docstring warns about.
# --------------------------------------------------------------------------------------------
unrun = g.empty_verdict_problem({}, None)
check("④ empty + canary could not run -> refused", isinstance(unrun, str) and bool(unrun),
      (unrun or "")[:90])
check("④ its reason differs from ③'s, so the log says WHICH failure happened",
      isinstance(unrun, str) and isinstance(blind, str) and unrun != blind)

# --------------------------------------------------------------------------------------------
# MUTATION: each refusal must be the function's doing, not the test's wishful reading.
# Delete each arm in turn and require the corresponding check to stop refusing.
# --------------------------------------------------------------------------------------------
def with_source(mutate: str, old: str, new: str):
    assert old in SRC, f"mutation {mutate!r} does not apply -- the gate changed shape: {old!r}"
    mutated = SRC.replace(old, new, 1)
    ns: dict = {"__name__": "audit_npm_gate_mutant", "__file__": str(GATE)}
    exec(compile(mutated, str(GATE), "exec"), ns)   # noqa: S102 - deliberate, see docstring
    return ns


m = with_source("drop the canary-is-False arm", "    if canary is False:", "    if False:")
check("MUTATION ③: with the blind-canary arm gone, the false green comes BACK",
      m["empty_verdict_problem"]({}, False) is None)

m = with_source("drop the canary-is-None arm", "    if canary is None:", "    if False:")
check("MUTATION ④: with the unrunnable-canary arm gone, that false green comes BACK",
      m["empty_verdict_problem"]({}, None) is None)

m = with_source("invert the self-evidencing arm", "    if vulns:\n        return None",
                "    if vulns:\n        pass")
check("MUTATION ①: with the non-empty short-circuit gone, a REAL finding set gets refused",
      m["empty_verdict_problem"](REAL, False) is not None)

# --------------------------------------------------------------------------------------------
# WIRING: a pure function nothing calls is a pure function. Prove _audit consults it, by AST rather
# than by reading the file for the name -- the name appears in this very docstring's prose too.
# --------------------------------------------------------------------------------------------
tree = ast.parse(SRC)
audit_fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_audit"), None)
check("the gate still has an _audit entry point", audit_fn is not None)
called = {n.func.id for n in ast.walk(audit_fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)} if audit_fn else set()
check("_audit calls the verdict function", "empty_verdict_problem" in called, f"calls={sorted(called)}")
check("_audit calls the canary", "_canary_sees_advisories" in called, f"calls={sorted(called)}")

# --------------------------------------------------------------------------------------------
# REPLAY: reinstate the pre-fix _audit -- the two guards it DID have, and not the third -- and
# require the shipped false green to reappear. A fix is only demonstrated against the defect.
# --------------------------------------------------------------------------------------------
def pre_fix_audit(report: dict):
    """`_audit` exactly as it shipped: parse, require the key, return. No emptiness check."""
    if "vulnerabilities" not in report:
        raise SystemExit(2)
    return report


shipped = {"vulnerabilities": {}, "metadata": {"dependencies": {"total": 623},
                                               "vulnerabilities": {"moderate": 0, "total": 0}}}
pre = pre_fix_audit(shipped)
blocking, exempted, unfixed = g.classify(pre, "2026-12-31")
check("REPLAY: the pre-fix gate accepts the 19:58 report and reports a CLEAN supply chain",
      (blocking, exempted, unfixed) == ([], [], []),
      f"blocking={blocking} exempt={exempted} unfixed={unfixed}")
check("REPLAY: and the fixed verdict refuses that very same report",
      g.empty_verdict_problem(shipped["vulnerabilities"], False) is not None)
check("REPLAY: the shipped report carried a FULL package count, so a population check misses it",
      shipped["metadata"]["dependencies"]["total"] == 623)

# --------------------------------------------------------------------------------------------
# The canary fixture must be auditable in principle: a lockfile npm can read with no install.
# Shape only -- no network here, so the suite stays hermetic and offline-safe.
# --------------------------------------------------------------------------------------------
src_fn = SRC[SRC.index("def _canary_sees_advisories"):SRC.index("def empty_verdict_problem")]
check("the canary audits a lockfile WITHOUT installing", "--package-lock-only" in src_fn)
check("the canary runs in a throwaway directory, not the repo", "TemporaryDirectory" in src_fn)
check("the canary cannot hang the build", "timeout=" in src_fn)
check("the canary treats its own crash as 'no evidence', not as 'clean'",
      "return None" in src_fn and src_fn.count("return None") >= 2)

print()
if failures:
    print(f"AUDIT-EMPTY FAILED — {len(failures)} check(s): " + "; ".join(failures))
    sys.exit(1)
print("AUDIT-EMPTY OK - an EMPTY npm advisory report is no longer read as a clean supply chain. The "
      f"gate guarded the report that was MISSING or UNREADABLE and believed the one that was empty; "
      f"that shape went green on PR #625 at 504405b6 with '0 unfixed, 0 exempt' over the same 623 "
      f"packages that reported 3 moderate 28 minutes earlier and 4 locally on every one of four "
      f"runs. A package COUNT would not have caught it -- both runs audited all 623 and said so -- "
      f"so the evidence comes from outside the report: {g.CANARY[0]}@{g.CANARY[1]} must still be "
      f"seen as vulnerable before silence about our own tree is believed. All three refusal arms "
      f"red under their own mutation, and the pre-fix _audit re-finds the false green.")

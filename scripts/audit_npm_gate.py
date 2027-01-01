"""Fail CI when the npm tree carries an advisory that a version bump would fix.

WHY THIS EXISTS — and it is the same defect as `audit_lock_gate.py`, on the other language
--------------------------------------------------------------------------------------------
That file was written because `pip-audit` ran, found a HIGH, and the job reported **success**: the
step carried both `continue-on-error: true` and a trailing `|| true`. The npm step sitting fifty
lines below it in the same workflow had exactly the same two, and nobody looked.

It was worse than that. Measured 2026-08-21:

    npm audit --omit=dev   ->  "found 0 vulnerabilities", exit 0
    npm audit              ->  5 advisories, 2 of them HIGH

**Every advisory in this repo's tree is dev-only, and the CI step omitted dev.** So the step was
neutered three independent ways at once — it could not fail, its output was discarded, and its
population excluded the only packages that had findings. Any one of the three would have been enough
to make it useless; all three together made it look diligent.

What was actually sitting there, green, for as long as anyone had been looking at that summary:

    brace-expansion  2.1.2 / 5.0.7   GHSA-mh99-v99m-4gvg + GHSA-rgw5-rvv9-x895   HIGH   fix in range
    nanoid           3.3.16          GHSA-2v37-7h3g-55p8                          HIGH   fix in range
    uuid             7.0.3           GHSA-w5hq-g745-h8pq                          MODERATE

The two HIGHs were fixed by `npm audit fix --package-lock-only` — a four-line lockfile diff. They
were not hard. They were invisible.

**"dev-only" is not "harmless" here.** This tree builds and signs the desktop and mobile artifacts.
A build tool that can be made to hang or exhaust memory is a supply-chain problem even though not one
byte of it reaches a browser. That is precisely why this gate audits the WHOLE tree and the
report-only step beside it may keep its `--omit=dev` production view.

THE ASYMMETRY THIS GATE IS BUILT ON
-----------------------------------
Same as its Python sibling: it blocks on advisories **with a published fix**, not on all advisories.
An advisory with a fix is always actionable and there is no honest reason to carry one. An advisory
with no fix cannot be answered by a bump, so blocking would only train everyone to add exemptions.

`npm audit --json` states this directly per package:

    fixAvailable: true                     an in-range bump fixes it   -> BLOCKING
    fixAvailable: {isSemVerMajor: true}    needs a major change        -> BLOCKING, exemptible
    fixAvailable: false                    nothing published           -> reported, never blocking

Note the middle case is blocking rather than waved through. npm's "semver-major fix" is sometimes a
**downgrade** — today it proposes rolling `@capacitor/cli` back from 8.5.x to 8.4.2 — and a rule that
quietly excused those would excuse a genuine major fix too. It is exemptible instead, which forces
the analysis to be written down and dated.

EXEMPTIONS
----------
Keyed `package:GHSA-id`, so a NEW advisory on an already-exempt package produces a key nobody has
exempted and blocks. Every entry needs a reason and an EXPIRY, and an expired entry fails the gate
rather than being ignored — an undated exemption is a permanent one wearing a temporary label.

**That claim was FALSE for a release.** The key was per-advisory but the *matching* was not: one
exempt advisory anywhere on a package sent the whole row to `exempted`. Since an exemption exists
precisely because that advisory has no acceptable fix, the exempt advisory persists, and the next one
lands beside it — so the failing case was the normal one, not an edge. `classify()` now classifies
each advisory on a package independently and blocks on the remainder; a row is only reported exempt
when EVERY advisory on it is covered by a live entry.
`services/api/test_npm_advisories.py` checks all of that offline, in the normal suite, so a malformed
or expired exemption goes red without needing the network.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
from datetime import date

#: "package:GHSA-id" -> (expiry ISO date, reason). Near-empty is the target state.
EXEMPT: dict[str, tuple[str, str]] = {}


#: A package/version with long-standing advisories, used to prove the registry's advisory service
#: is ANSWERING before an empty verdict on the real tree is believed. minimist@1.2.0 carries
#: GHSA-vh95-rmgr-6w4m and GHSA-xvch-5gv4-984h, published 2020 and never withdrawn.
CANARY: tuple[str, str] = ("minimist", "1.2.0")


def _canary_sees_advisories() -> bool | None:
    """Audit a throwaway lockfile pinning CANARY, with no install and no repo state.

    True  -- the advisory service reported findings, so it is answering.
    False -- it reported NONE for a package that certainly has some: it is not answering truthfully.
    None  -- the canary could not be run at all (npm missing, offline, unparseable), which is
             likewise not evidence of a clean tree.
    """
    name, version = CANARY
    pkg = {"name": "audit-canary", "version": "1.0.0", "dependencies": {name: version}}
    lock = {"name": "audit-canary", "version": "1.0.0", "lockfileVersion": 3, "requires": True,
            "packages": {"": dict(pkg),
                         f"node_modules/{name}": {"version": version}}}
    with tempfile.TemporaryDirectory() as d:
        (pathlib.Path(d) / "package.json").write_text(json.dumps(pkg))
        (pathlib.Path(d) / "package-lock.json").write_text(json.dumps(lock))
        npm = shutil.which("npm") or "npm"
        try:
            proc = subprocess.run([npm, "audit", "--json", "--package-lock-only"], cwd=d,
                                  capture_output=True, text=True, shell=False, timeout=180)
        except (OSError, subprocess.SubprocessError):
            return None
        try:
            return bool(json.loads(proc.stdout).get("vulnerabilities"))
        except (json.JSONDecodeError, AttributeError):
            return None


def empty_verdict_problem(vulns: dict, canary: bool | None) -> str | None:
    """Why a report must not be believed, or None if it may be.

    PURE on purpose: the guard has to be mutation-testable without reaching the registry, and
    `services/api/test_audit_empty_guard.py` reds the build if any arm of it stops refusing.
    A NON-empty report is self-evidencing -- the service plainly answered -- so the canary is
    consulted only for the empty one, which costs nothing on the path that finds something.
    """
    if vulns:
        return None
    if canary is None:
        return ("npm audit reported ZERO advisories and the CANARY COULD NOT BE RUN, so there is no "
                "evidence the advisory service was reachable at all.")
    if canary is False:
        return (f"npm audit reported ZERO advisories, but auditing a lockfile pinning "
                f"{CANARY[0]}@{CANARY[1]} ALSO came back clean -- that package certainly has "
                f"advisories, so the service is not answering truthfully and this run's silence "
                f"says nothing about the tree.")
    return None


def _audit() -> dict:
    """Run `npm audit --json` over the WHOLE tree. A crash here must NOT read as clean."""
    npm = shutil.which("npm") or "npm"
    proc = subprocess.run([npm, "audit", "--json"], capture_output=True, text=True, shell=False)
    # npm exits non-zero when it FINDS something, which is not an error. It also exits non-zero with
    # no parseable JSON when there is no lockfile or the registry is unreachable. Distinguish them by
    # whether stdout parses, never by the exit code — that conflation is what made the pip-audit
    # version of this check useless in both directions at once.
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print("::error::npm audit produced no parseable report. This is a BROKEN CHECK, not a clean "
              f"one — treating it as a failure.\n{(proc.stderr or proc.stdout)[-2000:]}")
        raise SystemExit(2) from None
    if "vulnerabilities" not in report:
        print("::error::npm audit returned JSON with no `vulnerabilities` key — the report format "
              f"changed. Treating as a failure rather than as zero findings.\n{proc.stdout[:1000]}")
        raise SystemExit(2)
    # The two checks above catch a report that is MISSING or UNREADABLE. An EMPTY one reads exactly
    # like a clean tree and was the shape that actually shipped a false green -- see the docstring.
    problem = empty_verdict_problem(report["vulnerabilities"], _canary_sees_advisories())
    if problem is not None:
        print(f"::error::{problem} This is a BROKEN CHECK, not a clean one — treating it as a "
              f"failure. Re-run the job; if it persists, npm's advisory endpoint is down.")
        raise SystemExit(2)
    return report


def advisories_for(name: str, vulns: dict, _seen: frozenset[str] = frozenset()) -> set[str]:
    """The GHSA ids behind one package's row, resolved through npm's `via` chain.

    npm reports a propagated finding as `via: ["xcode"]` — the NAME of the package it came through,
    not the advisory. Only the row where the advisory originates carries an object with a `url`. So
    an exemption keyed on the advisory id has to walk the chain, or every propagated hop would look
    like a finding with no id and could never be exempted precisely.

    `_seen` guards a cycle. npm should not produce one, but this walks attacker-adjacent data from a
    registry and an infinite loop in a security gate is a broken security gate.
    """
    out: set[str] = set()
    for via in (vulns.get(name, {}).get("via") or []):
        if isinstance(via, dict):
            if url := via.get("url"):
                out.add(url.rsplit("/", 1)[-1])
        elif isinstance(via, str) and via not in _seen and via != name:
            out |= advisories_for(via, vulns, _seen | {name})
    return out


def classify(report: dict, today: str) -> tuple[list[str], list[str], list[str]]:
    """(blocking, exempted, unfixed) — pure, so the test can drive it with a synthetic report."""
    vulns = report.get("vulnerabilities") or {}
    blocking: list[str] = []
    exempted: list[str] = []
    unfixed: list[str] = []
    for name, v in sorted(vulns.items()):
        fix = v.get("fixAvailable")
        sev = str(v.get("severity", "?")).upper()
        ids = sorted(advisories_for(name, vulns)) or ["(no advisory id in report)"]
        how = ("in-range bump" if fix is True
               else f"semver-major -> {fix.get('name')}@{fix.get('version')}" if isinstance(fix, dict)
               else None)
        if how is None:
            unfixed.append(f"{sev:<8} {name}  {', '.join(ids)}  (no fix published)")
            continue

        # EVERY advisory on the package is classified, not just the first one that happens to be
        # exempted.
        #
        # The first version of this was `next((k for k in keys if k in EXEMPT), None)` -- one match
        # anywhere on the package sent the whole row to `exempted`. That is not a near-miss, it is
        # the exact opposite of what the `package:GHSA-id` key exists to do, and it fails in the
        # NORMAL case rather than an exotic one: an exemption exists precisely because that advisory
        # has no acceptable fix, so it persists, and the next advisory to land on the same package
        # arrives ALONGSIDE it. Measured on a synthetic report, a fresh CRITICAL with an in-range fix
        # came back as `blocking = []`.
        #
        # The test that was supposed to pin this passed `via=OTHER`, REPLACING the exempt advisory
        # rather than adding to it -- so it only ever exercised the case where the old advisory had
        # vanished, which is the one that already worked.
        covered: list[str] = []
        expired: list[str] = []
        unexempted: list[str] = []
        for i in ids:
            entry = EXEMPT.get(f"{name}:{i}")
            if entry is None:
                unexempted.append(i)
            elif entry[0] < today:
                expired.append(i)
            else:
                covered.append(i)

        if unexempted or expired:
            # Name only the advisories that actually block, so the message is a work list rather
            # than a row to re-derive by hand.
            bad = ", ".join(sorted(unexempted + expired))
            note = ("  [EXPIRED: " + ", ".join(f"{i} on {EXEMPT[f'{name}:{i}'][0]}"
                                               for i in sorted(expired)) + "]") if expired else ""
            # Say when the rest of the row is still exempt, or the reader sees a package they
            # believed was settled and cannot tell which half moved.
            rest = f"  ({len(covered)} other advisory(ies) here remain exempt)" if covered else ""
            blocking.append(f"{sev:<8} {name}  {bad}  -> {how}{note}{rest}")
        else:
            # Report against the SOONEST expiry on the row: that is the date the row stops being
            # settled, and quoting a later one would overstate how long this is good for.
            soonest = min(covered, key=lambda i: EXEMPT[f"{name}:{i}"][0])
            expiry, why = EXEMPT[f"{name}:{soonest}"]
            exempted.append(f"{sev:<8} {name}  {', '.join(covered)}  "
                            f"[exempt until {expiry}: {why[:70]}...]")
    return blocking, exempted, unfixed


def main() -> int:
    blocking, exempted, unfixed = classify(_audit(), date.today().isoformat())
    for title, rows in (("Blocking (a fix exists)", blocking),
                        ("Exempt", exempted),
                        ("No fix published — reported, not blocking", unfixed)):
        if rows:
            print(f"\n{title}:")
            for r in rows:
                print(f"  {r}")
    if blocking:
        print(f"\n::error::{len(blocking)} npm advisory(ies) have a published fix. For an in-range "
              f"one, `npm audit fix --package-lock-only` at the repo root and commit the lock. For a "
              f"semver-major one, take the bump or add a dated EXEMPT entry in "
              f"scripts/audit_npm_gate.py saying why not.")
        return 1
    print(f"\nOK — no fixable npm advisory outside the exemption list "
          f"({len(unfixed)} unfixed, {len(exempted)} exempt).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

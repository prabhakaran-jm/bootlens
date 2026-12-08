# BootLens — Controlled Demonstration Guide

## 1. Demonstration objective

BootLens verifies before release.

The demonstration explains why successful OS startup
and individually ready services are insufficient to
establish correct application startup behaviour.

BootLens evaluates an explicit startup contract using
controlled QNX execution, native functional readiness
checks, observed dependency ordering and validated
local evidence.

The release gate makes a decision within that contract
scope.

This guide describes a controlled local demonstration.
Expected fixture outcomes are not published actual
evaluation results.

Actual evidence must come from the evaluator's own
permitted local execution.

## 2. Prerequisites

Complete the common installation and actual QNX
prerequisites in [JUDGING.md](JUDGING.md).

The demonstration requires:

- Linux x86-64 and Python 3.12.
- Installed pinned Python dependencies.
- Editable BootLens package installation.
- Separately installed and appropriately licensed QNX SDP 8.0.
- Sourced SDK environment.
- Trusted installed QNX Software Center CLI.
- Available QEMU/KVM acceleration.
- Private storage outside Git.

No hosted application, API keys or paid cloud
services are required.

No guest SSH connection is required for the controlled
release checkpoint.

Do not run the demonstration against a production guest.

Do not publish actual execution evidence, reports or
screenshots without applicable permission.

## 3. Demonstration preparation

Run the full controlled release checkpoint using the
procedure in [JUDGING.md](JUDGING.md).

Complete source verification, checkpoint checksum
verification and read-only checkpoint revalidation.

Do not proceed if the checkpoint fails.

Use the actual RELEASE_ROOT and CHECKPOINT_DIR from
your own successful local execution.

Do not substitute synthetic or historical developer
evidence for fresh actual execution.

If presenting previously captured local results, clearly
identify them as retained results rather than a live boot.

The controlled scenarios must have independent
run identities and independently built images.

## 4. Explain the startup contract

Inspect the contract and registered startup fixtures:

```bash
cat examples/contracts/startup.json

cat examples/startup/healthy.sh

cat examples/startup/broken.sh

cat examples/startup/early-worker.sh
```

The controlled fixture contains two required services:

- config: prerequisite service.
- worker: dependent service.

The worker must not launch before config has
demonstrated functional readiness.

Functional readiness includes checking the expected
IPC response, not merely observing process launch.

The required response in the controlled fixture is 42.

### Dependency graph

```mermaid
flowchart LR
    A[Config launch] --> B[Config functional readiness]
    B --> C[Worker launch]
    C --> D[Worker functional readiness]
```

A launch event and a functional readiness event
represent different observations.

The required dependency relates prerequisite readiness
to consumer launch.

## 5. Demonstrate static analysis

```bash
bootlens analyse \
  --contract examples/contracts/startup.json \
  --startup examples/startup/healthy.sh \
  --json

echo "STATIC_EXIT_CODE: $?"
```

Expected exit code: 0.

Explain:

- The declared services are config and worker.
- The declared dependency is config before worker.
- Static analysis identifies the declared structure.
- Runtime readiness and observed ordering remain unknown.
- Static analysis does not authorise release.

The static result is not actual QNX runtime evidence.

## 6. Select actual demonstration run identities

Use the summary from your own accepted local checkpoint.

```bash
export BASELINE_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["baseline"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"

export FAULTY_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["faulty"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"

export CORRECTED_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["corrected"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"

export EARLY_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["early-launch"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"
```

Verify that all four identities are distinct:

```bash
python - <<'PY'
import os
import uuid

names = [
    "BASELINE_ID",
    "FAULTY_ID",
    "CORRECTED_ID",
    "EARLY_ID",
]

values = [os.environ[name] for name in names]

assert all(str(uuid.UUID(value)) == value for value in values)
assert len(set(values)) == len(values)

print("DEMO_RUN_IDENTITIES: PASS")
PY
```

Retain the original private run workspaces.

## 7. Scenario A — Qualified baseline

Recompute baseline qualification:

```bash
bootlens qualify \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --json

echo "BASELINE_QUALIFICATION_EXIT_CODE: $?"
```

Expected qualification: QUALIFIED.

Expected exit code: 0.

Expected controlled behaviour:

- Config returns the expected functional response.
- Worker returns the expected functional response.
- Config readiness precedes worker launch.
- Required dependency ordering is satisfied.
- Actual evidence is complete and valid.
- SDK identity is known.

Explain that baseline qualification establishes
eligibility for comparison.

It does not independently authorise a release.

## 8. Scenario B — Faulty candidate

Compare the faulty candidate with the qualified baseline:

```bash
bootlens compare \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$FAULTY_ID" \
  --json

echo "FAULTY_COMPARE_EXIT_CODE: $?"
```

Expected comparison exit code: 0.

Comparison success means the evidence is comparable.
It does not mean that the candidate passed.

Evaluate the authoritative release gate:

```bash
bootlens gate \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$FAULTY_ID" \
  --json

echo "FAULTY_GATE_EXIT_CODE: $?"
```

Expected gate verdict: FAIL.

Expected gate exit code: 1.

Expected blocking diagnostics:

- INVALID_RESPONSE.
- PREREQUISITE_FAILED.

The config service is discovered, but its functional
response is 41 instead of the expected 42.

Worker must remain blocked by the failed prerequisite.

Explain that successful endpoint discovery is not
sufficient for functional readiness.

The expected candidate failure is not a failed
demonstration when its exact semantics are verified.

## 9. Scenario C — Corrected independent candidate

The corrected candidate must originate from a separate
actual build and boot.

It must not reuse the baseline run identity, image
or writable disk.

Compare it against the same qualified baseline:

```bash
bootlens compare \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$CORRECTED_ID" \
  --json

echo "CORRECTED_COMPARE_EXIT_CODE: $?"
```

Evaluate the current release gate:

```bash
bootlens gate \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$CORRECTED_ID" \
  --json

echo "CORRECTED_GATE_EXIT_CODE: $?"
```

Expected comparison exit code: 0.

Expected gate verdict: PASS.

Expected gate exit code: 0.

Expected controlled behaviour:

- Both services return 42.
- Required startup dependency ordering is satisfied.
- No blocking regressions remain.
- The candidate is compatible with the qualified baseline.

Only the current gate decision authorises release
within the selected startup contract scope.

Do not describe this decision as production deployment
approval or safety certification.

The corrected fixture is independently evaluated.
BootLens does not automatically apply a repair.

## 10. Scenario F — Dependency-order violation

This scenario demonstrates why individual readiness
checks are insufficient.

Compare the early-launch candidate:

```bash
bootlens compare \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$EARLY_ID" \
  --json

echo "EARLY_COMPARE_EXIT_CODE: $?"
```

Evaluate its release gate:

```bash
bootlens gate \
  --work-root "$RELEASE_ROOT" \
  --baseline "$BASELINE_ID" \
  --candidate "$EARLY_ID" \
  --json

echo "EARLY_GATE_EXIT_CODE: $?"
```

Expected comparison exit code: 0.

Expected gate verdict: FAIL.

Expected gate exit code: 1.

Expected blocking diagnostic:

- DEPENDENCY_ORDER_VIOLATION.

Both required services can become functionally ready.

The worker nevertheless launches before the required
config readiness event.

The dependency-order contract therefore fails.

### Expected distinction

| Check | Corrected | Early launch |
| --- | --- | --- |
| Config functional readiness | PASS | PASS |
| Worker functional readiness | PASS | PASS |
| Required dependency ordering | SATISFIED | VIOLATED |
| Scoped gate | PASS | FAIL |

These are expected controlled fixture outcomes.

Do not represent them as observations unless confirmed
by the current actual evidence.

## 11. Optional additional scenarios

The full release checkpoint also covers:

- Delayed service: IPC_TIMEOUT.
- Missing registration: MISSING_SERVICE.
- Synthetic mixed evidence: rejected with ERROR/2.
- Missing baseline.
- Invalid baseline.
- Self-comparison.

Delayed and missing-service candidates must fail their
release gates.

Invalid evidence cases must return ERROR/2.

The synthetic mixed-evidence fixture is not another
actual QNX boot.

These scenarios can be evaluated through the accepted
release checkpoint records.

## 12. Optional offline reports

Generate reports from the retained candidate gates:

```bash
bootlens report \
  --work-root "$RELEASE_ROOT" \
  --gate "$FAULTY_ID" \
  --json

echo "FAULTY_REPORT_EXIT_CODE: $?"

bootlens report \
  --work-root "$RELEASE_ROOT" \
  --gate "$CORRECTED_ID" \
  --json

echo "CORRECTED_REPORT_EXIT_CODE: $?"

bootlens report \
  --work-root "$RELEASE_ROOT" \
  --gate "$EARLY_ID" \
  --json

echo "EARLY_REPORT_EXIT_CODE: $?"
```

Each successful report generation returns exit code 0.

The displayed gate verdicts must remain FAIL, PASS
and FAIL respectively.

Open the returned report_path locally.

Inspect the following privately after manual acceptance:

- Gate verdict and scoped authorisation.
- Baseline and candidate identities.
- Required service readiness states.
- Observed dependency ordering.
- Blocking diagnostic explanations.
- Internal evidence and source-reference anchors.
- Explicitly unverified investigation suggestions.
- Embedded authoritative gate JSON.

For public demonstrations, use only individually reviewed
application-specific functional results. BootLens-generated
baseline and candidate run UUIDs may remain visible in
reviewed screenshots and demonstration recordings.

Keep complete generated HTML reports, embedded gate JSON,
other private execution metadata, image and disk hashes,
and serial log hashes private.

Do not display restricted SDK content or raw system logs.
Clearly distinguish retained actual results from live
execution and synthetic fixtures.

The report is a historical read-only snapshot.

It contains no remote assets or JavaScript.

Source references are internal HTML anchors, not
direct access to source files.

The browser does not calculate or authorise a gate
decision.

The report does not apply changes or establish that
an investigation suggestion is a verified fix.

A fresh candidate must be evaluated independently
after any proposed correction.

If browser acceptance fails, omit the report from
the demonstration and use the authoritative CLI.

Do not publish actual reports or screenshots without
written publication clearance.

## 13. Explain evidence integrity

BootLens independently validates the retained
execution evidence.

The local evidence chain includes:

- Selected startup contract and configuration.
- Execution manifest and bound plan.
- Build and artifact identities.
- Captured runtime observations.
- Runner completion and cleanup evidence.
- Baseline and candidate compatibility checks.
- Authoritative gate diagnostics.

Gate decisions are computed from revalidated original
evidence, not from a saved comparison verdict.

A saved gate file may remain stale after interruption
or publication failure.

Automation must consume the current gate command's
actual process exit status.

| Exit code | Gate meaning |
| --- | --- |
| 0 | Scoped release PASS |
| 1 | Verified contract FAIL |
| 2 | Invalid evidence or operational ERROR |

Hashes support integrity checking under the trusted
local workspace assumption.

They do not establish independent attestation or
protection from a malicious host.

## 14. Suggested presentation sequence

The following is an editorial structure for a concise
demonstration. Adapt it to the official competition
requirements before recording.

| Segment | Content |
| --- | --- |
| Opening | OS startup does not prove service readiness. |
| Architecture | Contract, controlled QNX execution, evidence and gate. |
| Baseline | Establish expected functional readiness and ordering. |
| Faulty | Show the incorrect IPC response and blocked worker. |
| Corrected | Show an independent candidate passing the gate. |
| Early launch | Show both services ready but the ordering contract failing. |
| Closing | Explain scoped release decisions and evidence integrity. |

Optional reports may supplement the CLI sequence
after manual verification and publication clearance.

Do not claim that retained results were executed live.

Do not fabricate, alter or selectively relabel
runtime evidence.

## 15. Demonstration acceptance checklist

Before accepting the local demonstration, verify:

- The selected source revision is recorded.
- The actual release checkpoint passed.
- Source and checkpoint checksum verification passed.
- Read-only revalidation passed.
- Baseline qualification returns 0.
- Faulty gate returns 1.
- Corrected gate returns 0.
- Early-launch gate returns 1.
- The expected blocking reasons are present.
- The corrected candidate is independently rebuilt.
- Actual and synthetic evidence are distinguished.
- Optional reports have passed manual browser review.
- Owned QEMU cleanup is confirmed.
- No unsupported application claims are made.

Omit optional reporting if manual report verification
is incomplete.

Preserve the private evidence and failed attempts.

Do not change repository visibility or publish
demonstration assets as part of this checklist.

## 16. Scope and publication boundaries

BootLens evaluates a limited startup grammar and
controlled QNX fixtures.

The demonstration does not establish safety
certification, general system correctness, physical
hardware performance or production readiness.

Actual QNX evaluation material remains private
until applicable licence and competition publication
requirements are resolved.

The local demonstration guide is not authorisation
to distribute SDK files, generated images, binaries,
runtime logs, reports or screenshots.

See [README.md](README.md), [JUDGING.md](JUDGING.md)
and [TESTING.md](TESTING.md) for the complete scope
and reproduction workflow.

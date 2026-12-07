# Testing BootLens

This guide distinguishes host-only regression tests,
actual native QNX tests, controlled startup execution,
release acceptance and offline report verification.

Run all commands from the repository root unless
otherwise stated.

See [README.md](README.md) for installation and
[JUDGING.md](JUDGING.md) for independent reproduction.

Historical milestone sections retain their original
technical scope. Later sections document capabilities
implemented in subsequent milestones.

## Bootstrap package security

Follow the installation procedure in README.md before running tests.

Install the audited bootstrap pip version using requirements-bootstrap.txt before installing the development dependencies.

The bootstrap requirement pins the pip version and the official wheel SHA-256 checksum. Installation requires a wheel and hash verification.

Verify the installed pip version and run pip check. Do not modify historical acceptance environments or their retained evidence.

Version and hash pinning do not replace periodic dependency vulnerability assessment.

## Host regression tests (M5.5)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and all collected tests passing. The implemented `report` command requires a retained candidate with a revalidated saved gate. Report generation returns 0 on success or 2 on error. Qualification, comparison and gate CLI tests exercise simulated local execution records and real subprocess exit status, not actual QNX boots. The gate persists candidate-scoped verdicts only; its current command exit code is authoritative. Static analysis tests exercise selected inputs and diagnostics only. Execution CLI tests exercise real host orchestration with simulated SDK and guest transport boundaries; their fixtures are synthetic, not actual QNX evidence. An actual CLI run is separately opt-in; see schemas/execution-cli-v1.md.

## Host CI and aggregate tests (M5.5)

Use Linux, Python 3.12 and a system C compiler (`cc`). Install pinned `requirements-dev.txt` and the editable package as in README.md. Run from the repository root:

```bash
python scripts/test_all.py
```

This runs the full host pytest suite in an isolated environment (no inherited QNX settings, guest credentials, work root or pytest selection flags), checks the JUnit counts and rejects failed, skipped or empty suites. It then compiles and validates the portable Linux protocol and supervisor tests (229 checks and 29 scenarios). The aggregate exits 0 only if all expected host checks pass, with `NATIVE_TESTS: NOT_RUN` when no native opt-in is supplied. The temporary host workspace is removed. GitHub Actions runs the same host-only command on Ubuntu 24.04 using Python 3.12 and pinned development dependencies; the action revisions are pinned to commit SHAs, repository permissions are read-only, no actual SDK/guest access or artifact upload is configured. Hosted success is host evidence only.

For actual native tests, source the licensed local SDK and use a dedicated, already-running QNX 8 x86-64 guest with the verified SSH host key. Explicitly opt in (substitute your private work root, guest IP and private key path):

```bash
python scripts/test_all.py --confirm-local-qnx \
  --work-root "$BOOTLENS_WORK_ROOT" \
  --guest-ip "$BOOTLENS_QNX_IP" \
  --ssh-key "$BOOTLENS_SSH_KEY"
```

The native stage runs only after host success and delegates to the existing M3 checkpoint. It verifies expected statuses, reasons, responses, cleanup and source/evidence ledgers. A missing completion marker or nonzero child exit makes the aggregate fail; a failing expected readiness case is successful only when its exact expected observations match. Native logs remain private outside Git. Do not run concurrently or use a production guest. Do not pipe through unguarded `tee`. For CI release acceptance, consume the current `bootlens gate` exit code (0/1/2), not the aggregate test runner status. Actual startup/release acceptance is covered by the M5.6 checkpoint below. No QNX evaluation evidence may be uploaded or published without clearance.

## Native readiness checkpoint (M3.9)

For the dedicated licensed local QNX 8 x86-64 guest only, source the installed SDP environment and activate the host virtual environment. Set `BOOTLENS_QNX_IP` to the existing guest IPv4 address and `BOOTLENS_SSH_KEY` to its existing private key path. Run `make -C native checkpoint` (or `python scripts/native_checkpoint.py`). Optional `BOOTLENS_WORK_ROOT` defaults to `~/bootlens-local`. No network reconfiguration or VM launch is performed. Run only one harness at a time with no pre-existing BootLens endpoints. Host-key verification remains enabled.

The checkpoint rebuilds the original six QNX executables and six additional supervisor/plan/event executables from source, runs portable codec and supervisor checks, then runs native protocol, service, probe, supervisor, plan and event suites. Production supervisor is compiled, not run in an IFS. Guest tests use the separate local executable. The expected test outcomes distinguish PASS/FAIL/ERROR of readiness from test success. `M3_CHECKPOINT: PASS` and exit 0 require all suites and endpoint checks, unchanged source inputs and a completed recursive evidence manifest. Check `source-checksums.sha256` from the repository and `evidence-checksums.sha256` from the printed private run directory. Logs and generated files are private; a timeout does not establish guest cleanup. No M0 tests count toward this checkpoint. Actual startup boot, general evidence validation and release authorization remain separate later milestones. Publication clearance was outstanding at this historical checkpoint. Current publication remains subject to applicable licence terms, scoped written clarification and individual asset review.

## Actual A/B/C CLI checkpoint (M4.11)

From the repository root, activate the Python 3.12 virtual environment and source the separately installed licensed QNX SDP 8.0 environment. Set `BOOTLENS_WORK_ROOT` to an absolute, private root outside Git. Run one checkpoint at a time:

```bash
python scripts/abc_checkpoint.py --work-root "$BOOTLENS_WORK_ROOT" --confirm-local-qnx
```

The harness invokes the installed `bootlens run` three times with the registered baseline, faulty and corrected fixtures. It creates independent private run directories, retains JSON stdout, diagnostic stderr and real exit status, and revalidates the complete evidence chain. Expected own-contract outcomes are PASS/0, FAIL/1, PASS/0; all three must have independent OS completion after their terminal event. The faulty run must discover config, observe expected 42 / actual 41 and correctly block worker without launching it. The healthy runs must observe both 42 responses with config readiness before worker launch. The harness verifies distinct run, manifest, bound-plan, IFS and writable-disk identities; the recorded contract, native inputs and runtime environment must match across A/B/C. Baseline and corrected use the same unbound plan/configuration; faulty differs. Unknown SDK metadata is not compatibility qualification. Each CLI attempt uses its own preflight and existing bounded runner; there is no separate wall-clock limit covering all stages. A mismatch or interruption fails the checkpoint. Preserve the printed private directory and failed attempts; never reuse a run.

`M4.11_ACCEPTANCE: PASS` and harness exit 0 require the expected outcomes, owned cleanup, deterministic revalidation and unchanged selected source hashes. `summary.json` is a local acceptance record, not gate evidence or release permission. From the printed checkpoint directory, run `sha256sum -c checkpoint-checksums.sha256`; from the repo root, run `sha256sum -c "$CHECKPOINT_DIR/source-checksums.sha256"` (set `CHECKPOINT_DIR` to the printed path). The source commit identifies the starting HEAD; the separately hashed acceptance harness can be uncommitted until verification passes. Never publish actual SDK images/logs/results without clearance. Host unit tests for this harness use mocked SDK and guest boundaries, not actual QNX boots. Additional edge variants are covered by the full M5.6 release checkpoint below.

For read-only full checkpoint revalidation, use `python scripts/abc_checkpoint.py --work-root "$BOOTLENS_WORK_ROOT" --verify-checkpoint "$CHECKPOINT_DIR"`. It rechecks the source ledger, all three CLI records, original run chains, summary and checkpoint checksums without launching any guest. Run it before changing the checked source files.

## Offline report (M6.1)

Run `python -m pytest -q tests/unit/test_report.py` for synthetic host-only report tests. The full aggregate also runs them. On an accepted local M5 checkpoint, use `bootlens report --gate <candidate-uuid> --work-root <private-root> --json` after the gate has persisted its decision. Compare embedded gate JSON with the retained `gate.json`, verify SHA-256 and mode 0600, repeat to confirm deterministic output, and open the HTML locally with no network. No new QNX boots are required. Report exit 0 is generation success, not release approval. Preserve actual evidence privately.

## Rule-based investigations (M6.2)

Run `python -m pytest -q tests/unit/test_recommendations.py tests/unit/test_report.py`. Host fixtures verify the five supported rules, unverified labels, exact diagnostic links, unknown/error suppression, successful-candidate behaviour, escaping and unchanged gate JSON. Regenerate reports for the accepted M5.6 candidates without new QNX boots. Compare the retained gate and old report bytes, verify the new report hash and repeat generation. Suggestions are not verified fixes; a separate candidate run is required to assess any proposed change. All actual reports remain private.

## Full release acceptance checkpoint (M5.6)

This checkpoint exercises six independent controlled
actual QNX builds and boots. It does not require guest SSH.

### Prerequisites

- Linux x86-64 and Python 3.12.
- Installed pinned development dependencies.
- Editable BootLens package installation.
- Separately installed and appropriately licensed QNX SDP 8.0.
- Sourced SDK environment with x86-64 target support.
- Trusted installed QNX Software Center CLI.
- QEMU and accessible KVM acceleration.
- Private local storage outside Git.

Set BOOTLENS_QSC to the absolute path of the evaluator's
trusted installed qnxsoftwarecenter_clt executable.

The selected QNX_HOST and QNX_TARGET must belong to the
same SDK installation.

Do not update SDK packages during a checkpoint.

### Preliminary host preflight

Create a separate private root for preliminary preflight:

```bash
umask 077

mkdir -p "$HOME/bootlens-local"

export PREFLIGHT_ROOT="$(mktemp -d \
  "$HOME/bootlens-local/preflight.XXXXXXXX")"

bootlens preflight \
  --work-root "$PREFLIGHT_ROOT" \
  --json

echo "PREFLIGHT_EXIT_CODE: $?"
```

Expected exit code: 0.

With BOOTLENS_QSC configured, all 19 preflight checks
must pass, including SDK identity.

Preflight verifies host prerequisites only.
It does not establish actual guest execution,
runtime readiness or release approval.

Stop if preflight fails.

### Fresh actual release checkpoint

Create another empty private root:

```bash
export RELEASE_ROOT="$(mktemp -d \
  "$HOME/bootlens-local/release.XXXXXXXX")"

export BOOTLENS_WORK_ROOT="$RELEASE_ROOT"

python scripts/release_checkpoint.py \
  --work-root "$RELEASE_ROOT" \
  --confirm-local-qnx

echo "RELEASE_CHECKPOINT_EXIT_CODE: $?"
```

Do not run separate preflight against RELEASE_ROOT
before invoking the checkpoint.

The checkpoint requires a fresh work root.
Existing runs or preflight directories are rejected.

Run only one checkpoint at a time.

### Expected outcomes

These are controlled fixture expectations, not published
actual evaluation results.

| Scenario | Runtime | Decision | Decision exit |
| --- | --- | --- | --- |
| A: baseline | PASS | QUALIFIED | 0 |
| B: faulty | FAIL | FAIL | 1 |
| C: corrected | PASS | PASS | 0 |
| D: delayed | FAIL | FAIL | 1 |
| E: missing | FAIL | FAIL | 1 |
| F: early-launch | FAIL | FAIL | 1 |
| G: mixed evidence | Not an actual execution | ERROR | 2 |

Expected blocking conditions:

- B: INVALID_RESPONSE and PREREQUISITE_FAILED.
- D: IPC_TIMEOUT and PREREQUISITE_FAILED.
- E: MISSING_SERVICE and PREREQUISITE_FAILED.
- F: DEPENDENCY_ORDER_VIOLATION.

F must fail the dependency-order contract despite both
services becoming functionally ready.

The corrected candidate must have zero regressions.

The baseline must qualify independently.

The checkpoint also verifies four negative evidence cases:

- Mixed evidence.
- Missing baseline.
- Invalid baseline.
- Self-comparison.

Each must return ERROR/2.

G is a synthetic negative fixture, not a seventh actual
QNX execution.

Expected checkpoint completion:

```text
SIX_ACTUAL_RUNS: PASS
INVALID_FIXTURE_G: PASS
M5.6_ACCEPTANCE: PASS
RELEASE_CHECKPOINT_EXIT_CODE: 0
```

A failing candidate is an expected successful test
when its exact failure semantics match the fixture.

### Verify retained checkpoint evidence

Set CHECKPOINT_DIR to the absolute directory printed
as CHECKPOINT_DIR by the successful checkpoint.

Verify the checkpoint ledger:

```bash
(
  cd "$CHECKPOINT_DIR" &&
  sha256sum -c checkpoint-checksums.sha256
)
```

Verify source integrity from the repository root:

```bash
sha256sum -c \
  "$CHECKPOINT_DIR/source-checksums.sha256"

cat "$CHECKPOINT_DIR/source-commit.txt"

git rev-parse HEAD
```

The M5.6 checkpoint retains 26 CLI invocation records
and an 82-entry checkpoint checksum ledger.

Both checksum verification commands must return 0.

### Read-only checkpoint revalidation

```bash
python scripts/release_checkpoint.py \
  --work-root "$RELEASE_ROOT" \
  --verify-checkpoint "$CHECKPOINT_DIR"

echo "REVALIDATION_EXIT_CODE: $?"
```

Expected:

```text
M5.6_CHECKPOINT_REVALIDATION: PASS
REVALIDATION_EXIT_CODE: 0
```

Revalidation does not launch another QNX guest.

The source bytes must match the retained source ledger.
Use the appropriate historical commit or milestone tag
in a separate checkout when checked source files have
subsequently changed.

Do not rewrite historical evidence or checksum ledgers
to force successful verification.

Inspect the retained summary locally:

```bash
python -m json.tool "$CHECKPOINT_DIR/summary.json"
```

The summary is private engineering material.

Do not commit or publish it.

### Cleanup

Check for remaining QEMU processes:

```bash
pgrep -af qemu-system-x86_64 || true

git status -sb
```

Review the retained owned_cleanup records.

Do not terminate unrelated QEMU processes.

A timeout or interrupted checkpoint does not by itself
prove successful cleanup.

See [M5.6 checkpoint policy](schemas/m5-checkpoint.md).

## Offline reporting checkpoint (M6.3)

The M6.3 checkpoint verifies retained historical M5.6
execution and gate evidence together with existing
M6.1 and M6.2 report checkpoints.

It is not a standalone fresh-clone execution harness.

Set the following variables to the corresponding
existing private historical checkpoint paths:

- M5_ROOT
- M5_CHECKPOINT
- M61_CHECKPOINT
- M62_CHECKPOINT

Execute:

```bash
python scripts/report_checkpoint.py \
  --work-root "$M5_ROOT" \
  --m5-checkpoint "$M5_CHECKPOINT" \
  --m61 "$M61_CHECKPOINT" \
  --m62 "$M62_CHECKPOINT"
```

For an existing M6.3 checkpoint, use its printed
absolute directory as M63_CHECKPOINT:

```bash
python scripts/report_checkpoint.py \
  --work-root "$M5_ROOT" \
  --m5-checkpoint "$M5_CHECKPOINT" \
  --m61 "$M61_CHECKPOINT" \
  --m62 "$M62_CHECKPOINT" \
  --verify-checkpoint "$M63_CHECKPOINT"
```

The harness verifies existing report identities,
historical evidence, checksums, embedded gate JSON,
diagnostic references and deterministic rendering.

It performs no additional QNX boots and does not
rewrite retained gate or report records.

Historical M5 source ledgers must be checked against
their corresponding historical source checkout.

See [M6.3 checkpoint policy](schemas/m6-checkpoint.md).

### Fresh evaluator reporting workflow

A fresh evaluator does not require the developer's
private historical M6 checkpoint records.

After executing a fresh release checkpoint, select
an actual candidate UUID from that checkpoint.

Generate a report using the same private release root:

```bash
bootlens report \
  --work-root "$RELEASE_ROOT" \
  --gate "$CANDIDATE_ID" \
  --json

echo "REPORT_EXIT_CODE: $?"
```

CANDIDATE_ID must identify a retained candidate with
a valid saved gate.

Report exit 0 means generation succeeded.
It does not mean the candidate passed the release gate.

Report exit 2 means report generation failed.

A report can represent a revalidated FAIL decision.

### Manual browser acceptance

Automated report verification does not replace
manual browser review.

Inspect the report locally:

- Confirm the displayed gate verdict.
- Confirm service readiness states.
- Confirm dependency ordering.
- Inspect diagnostic and source-reference anchors.
- Confirm investigation suggestions are marked unverified.
- Inspect the embedded authoritative gate JSON.
- Confirm readability and offline operation.
- Confirm no automatic correction or editing interface.

Reports remain historical snapshots.

Keep actual reports and screenshots private until
written publication clearance is established.

## Fresh checkout reproduction (M7.2)

Use a separate checkout of the selected source revision.

Create a fresh Python virtual environment.

Install both the pinned dependencies and the editable
BootLens package as documented in README.md.

Do not copy an existing virtual environment.

Verify:

```bash
which python
which bootlens

python -m pip check

bootlens --version

git rev-parse HEAD
```

Run the host aggregate and the full M5.6 checkpoint
using independent private work roots.

Verify source checksums, checkpoint checksums,
read-only revalidation and owned cleanup.

Record the exact host platform, Python version,
QNX SDK identity, compiler version and QEMU version
in private local acceptance records.

Explicitly record skipped or unverified test scopes.

The separate native SSH suite requires its own
explicit execution and acceptance evidence.

A fresh M5.6 checkpoint does not establish that
the separate native SSH suite was rerun.

Hosted CI remains host-only.

No application hosting, API keys or paid cloud
services are required.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| No module named bootlens | Activate the correct virtual environment and install the editable package. |
| BOOTLENS_QSC missing | Select the trusted installed Software Center CLI. |
| SDK identity unavailable | Verify the selected SDK environment and Software Center inventory access. |
| KVM unavailable | Verify host virtualisation support and read/write access to /dev/kvm. |
| Use a fresh private work root | Preserve the previous attempt and create a new empty private root outside Git. |
| Gate ERROR/2 | Inspect the current diagnostics and validate evidence identities and compatibility. |
| Report ERROR/2 | Check the retained candidate, saved gate and authoritative evidence. |
| Source checksum mismatch | Use the corresponding historical source checkout. |
| Interrupted execution | Preserve the attempt and verify owned process cleanup before retrying. |

Never disable evidence validation, rewrite historical
checksums or bypass licence requirements to obtain PASS.

## Evidence and publication boundaries

Host tests use synthetic fixtures and portable native
components. They are not actual QNX measurements.

Actual QNX execution requires separately licensed
local SDK access.

Keep generated images, native binaries, raw runtime
logs, derived evaluation material, reports, screenshots
and credentials outside Git.

Do not distribute restricted material without
applicable licence permission and written clearance.

Checkpoint acceptance establishes the expected
controlled fixture behaviour only.

It does not establish safety certification,
production readiness or general system correctness.

Checksums establish integrity checks under the
trusted local workspace assumption, not independent
attestation.

Only the current authoritative gate decision can
authorise release within the selected startup
contract scope.

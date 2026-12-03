# BootLens — Judge Evaluation Guide

## 1. What to evaluate

BootLens verifies functional service readiness and startup
dependency ordering against an explicit startup contract.

A successful operating system boot does not establish that
required application services are ready.

The controlled fixtures demonstrate three distinctions:

- A launched service is not necessarily functionally ready.
- Individually ready services do not necessarily satisfy
  dependency ordering.
- Invalid or incompatible evidence must not authorise release.

BootLens combines static analysis, controlled QNX execution,
evidence validation, baseline qualification, comparison and
a scoped release gate.

An optional offline HTML report explains the retained
gate decision.

## 2. Choose an evaluation path

| Path | Requirements | Evaluation scope |
| --- | --- | --- |
| A: Host-only | Linux, Python 3.12, system C compiler | Static analysis and host regression |
| B: Actual QNX | Path A plus licensed QNX SDP 8.0 and QEMU/KVM | Actual startup execution and release gating |

Path A does not require QNX SDK access.

Path A does not establish actual QNX runtime behaviour.

Path B requires the evaluator's own separately installed
and appropriately licensed QNX SDK.

No developer credentials, historical run IDs, hosted
application, API keys or paid cloud services are required.

## 3. Obtain the source

Obtain the BootLens repository through the authorised
submission or source-access mechanism.

Clone the supplied repository URL into a fresh local
directory and select the submitted source revision.

The repository must be accessed only through the
permitted distribution mechanism.

Run all following commands from the repository root
unless otherwise stated.

Record the selected source revision:

```bash
git rev-parse HEAD
git status -sb
```

Use a fresh checkout for independent reproduction.

## 4. Common installation

### Host prerequisites

- Linux x86-64.
- Python 3.12.
- Python virtual environment support.
- Git.
- A system C compiler available as cc.
- Sufficient local storage.

The intended QNX reproduction platform is Linux x86-64
with QEMU/KVM. Ubuntu 24.04 LTS under WSL2 is the
development platform.

Native Windows execution, macOS, physical QNX hardware
and other target architectures are not established
supported reproduction environments.

Check the host tools:

```bash
uname -m
python3 --version
cc --version
git --version
```

### Install BootLens

Create a fresh Python virtual environment:

```bash
python3 -m venv .venv

source .venv/bin/activate

python -m pip --isolated install \
  --index-url https://pypi.org/simple \
  --only-binary=:all: \
  --no-deps --require-hashes --upgrade \
  -r requirements-bootstrap.txt

python -m pip install -r requirements-dev.txt

python -m pip install \
  --no-build-isolation \
  --no-deps \
  -e .

python -m pip check
```

The editable package installation is required.

Installing only requirements-dev.txt is insufficient.

Do not copy a virtual environment from another checkout.

Verify the selected environment:

```bash
which python
which bootlens

bootlens --version
bootlens --help
```

The package version is 0.1.0.

Verify package isolation:

```bash
python - <<'PY'
from pathlib import Path
import sys
import bootlens

root = Path.cwd().resolve()
module = Path(bootlens.__file__).resolve()

assert module.is_relative_to(root / "src")
assert Path(sys.prefix).resolve() == root / ".venv"

print("PACKAGE_ISOLATION: PASS")
PY
```

## 5. Path A — Host-only evaluation

### A1. Static startup analysis

```bash
bootlens analyse \
  --contract examples/contracts/startup.json \
  --startup examples/startup/healthy.sh \
  --json

echo "STATIC_EXIT_CODE: $?"
```

Expected exit code: 0.

Inspect the JSON for:

- static_status: OK.
- evidence_kind: static_only.
- Required config and worker services.
- Declared config-to-worker dependency.
- Topological order: config, worker.
- runtime_verified: false.
- release_authorised: false.

Static analysis identifies the declared startup structure.
It does not establish observed runtime readiness.

### A2. Host regression aggregate

```bash
python scripts/test_all.py

echo "HOST_AGGREGATE_EXIT_CODE: $?"
```

Expected completion:

```text
HOST_TESTS: PASS
HOST_PROTOCOL: PASS
HOST_SUPERVISOR: PASS
NATIVE_TESTS: NOT_RUN
AGGREGATE_TESTS: PASS
HOST_AGGREGATE_EXIT_CODE: 0
```

The runner reports actual test counts alongside its status
markers. The collected host suite must pass with no skips.

The host aggregate exercises synthetic fixtures and
portable native components.

Do not interpret host test success as actual QNX evidence.

See [TESTING.md](TESTING.md) for detailed test scope.

Path A is complete after these checks.

Continue to Path B only if appropriately licensed SDK
access and the required virtualisation environment
are available.

## 6. Path B — Actual QNX prerequisites

Complete the common installation first.

Use a separately installed and appropriately licensed
QNX SDP 8.0 installation with x86-64 target support.

Source the qnxsdp-env.sh script belonging to that
installation.

For example, if your SDK is installed in ~/qnx800:

```bash
source "$HOME/qnx800/qnxsdp-env.sh"
```

Adjust the path to match your actual installation.

Verify the selected SDK:

```bash
printf 'QNX_HOST=%s\n' "$QNX_HOST"
printf 'QNX_TARGET=%s\n' "$QNX_TARGET"

command -v qcc
command -v mkifs
command -v mkqnximage
command -v dumpifs

qcc -V
```

QNX_HOST and QNX_TARGET must belong to the same
SDK installation.

### Configure SDK identity verification

Set BOOTLENS_QSC to the absolute path of your own
trusted installed qnxsoftwarecenter_clt executable.

If necessary, locate the executable within your
installed Software Center directory.

For installations under your home directory:

```bash
find "$HOME" \
  -type f \
  -name qnxsoftwarecenter_clt \
  -print 2>/dev/null
```

Select the trusted installed executable from the results.

Set the variable to its actual absolute path.

Replace the placeholder with your actual path:

```bash
export BOOTLENS_QSC="/absolute/path/to/qnxsoftwarecenter_clt"
```

Verify the configuration:

```bash
test -n "${BOOTLENS_QSC:-}" &&
test -f "$BOOTLENS_QSC" &&
test -x "$BOOTLENS_QSC" &&
echo "QSC_EXECUTABLE: PASS"
```

Do not substitute an arbitrary executable.

Do not install, update or repair SDK packages during
an evaluation.

Without known SDK identity, an otherwise valid
own-contract execution cannot establish a qualified
baseline.

### Verify QEMU and KVM

```bash
qemu-system-x86_64 --version
qemu-img --version

ls -l /dev/kvm

test -r /dev/kvm &&
test -w /dev/kvm &&
echo "KVM_ACCESS: PASS"
```

Do not continue if the required KVM acceleration
is unavailable.

BootLens performs its own additional KVM initialisation
checks during preflight.

The full release checkpoint creates and manages its
own controlled guests.

No existing running guest, guest SSH key or network
configuration is required.

## 7. Path B — Preliminary preflight

Use private local storage outside the repository.

Create a separate root for preliminary preflight:

```bash
umask 077

mkdir -p "$HOME/bootlens-local"

export PREFLIGHT_ROOT="$(mktemp -d \
  "$HOME/bootlens-local/judge-preflight.XXXXXXXX")"

stat -c '%a %U %n' "$PREFLIGHT_ROOT"
```

The root must have mode 0700 and belong to the
current user.

Execute:

```bash
bootlens preflight \
  --work-root "$PREFLIGHT_ROOT" \
  --json

echo "PREFLIGHT_EXIT_CODE: $?"
```

Expected:

- status: PASS.
- exit_code: 0.
- All 19 checks pass with BOOTLENS_QSC configured.
- SDK identity is available.
- KVM initialisation succeeds.
- runtime_verified: false.
- release_authorised: false.

Stop if any prerequisite fails.

Preserve the attempted workspace for diagnosis.

## 8. Path B — Full controlled release checkpoint

Create a new empty work root.

Do not reuse PREFLIGHT_ROOT.

```bash
export RELEASE_ROOT="$(mktemp -d \
  "$HOME/bootlens-local/judge-release.XXXXXXXX")"

export BOOTLENS_WORK_ROOT="$RELEASE_ROOT"

stat -c '%a %U %n' "$RELEASE_ROOT"

ls -la "$RELEASE_ROOT"
```

Do not execute a separate preflight command against
this new root.

The release checkpoint performs its own preflight.

Execute one checkpoint at a time:

```bash
python -u scripts/release_checkpoint.py \
  --work-root "$RELEASE_ROOT" \
  --confirm-local-qnx

echo "RELEASE_CHECKPOINT_EXIT_CODE: $?"
```

The checkpoint builds and boots six independent
controlled QNX fixtures.

It verifies:

- Distinct run identities and bound execution plans.
- Independent images and writable disks.
- Compatible recorded execution environments.
- Native service readiness and dependency evidence.
- OS completion after the terminal event.
- Owned process cleanup.
- Baseline qualification.
- Candidate comparisons and release gates.
- Negative evidence rejection.

The harness retains its execution records privately.

### Expected acceptance matrix

The following are expected fixture outcomes.
They are not previously published actual results.

| Case | Scenario | Own-contract outcome | Qualification or gate |
| --- | --- | --- | --- |
| A | Healthy baseline | PASS / 0 | QUALIFIED / 0 |
| B | Incorrect functional response | FAIL / 1 | FAIL / 1 |
| C | Corrected independent rebuild | PASS / 0 | PASS / 0 |
| D | IPC response timeout | FAIL / 1 | FAIL / 1 |
| E | Missing service registration | FAIL / 1 | FAIL / 1 |
| F | Premature dependent launch | FAIL / 1 | FAIL / 1 |
| G | Synthetic mixed evidence | Not an actual run | ERROR / 2 |

G is not a seventh actual QNX execution.

### Key observations

Case B:

- Expected functional response: 42.
- Incorrect fixture response: 41.
- Config fails functional readiness.
- Worker is blocked by the failed prerequisite.
- The gate must reject release.

Case C:

- Both required services return the expected response.
- Required dependency ordering is satisfied.
- The independently rebuilt candidate has no regressions.
- The scoped gate must pass.

Case F:

- Both required services become functionally ready.
- The consumer launches before prerequisite readiness.
- The dependency-order contract is violated.
- The gate must reject release.

These conditions define the controlled fixture contract.

A failing fixture is an expected successful test only
when its exact expected failure semantics are verified.

### Negative evidence checks

The checkpoint additionally tests:

- Mixed evidence.
- Missing baseline.
- Invalid baseline.
- Self-comparison.

Each must return ERROR/2.

No malformed or invalid evidence should authorise release.

### Expected checkpoint completion

```text
SIX_ACTUAL_RUNS: PASS
INVALID_FIXTURE_G: PASS
M5.6_ACCEPTANCE: PASS
RELEASE_CHECKPOINT_EXIT_CODE: 0
```

A nonzero checkpoint exit or missing completion marker
means the checkpoint has not passed.

Do not infer acceptance from partial output.

## 9. Verify checkpoint integrity

Set CHECKPOINT_DIR to the absolute directory printed
by the successful checkpoint as CHECKPOINT_DIR.

Use the actual path from your own execution.

Replace the placeholder with your actual path:

```bash
export CHECKPOINT_DIR="/absolute/path/to/checkpoint"
```

Verify the retained checksum ledger:

```bash
(
  cd "$CHECKPOINT_DIR" &&
  sha256sum -c checkpoint-checksums.sha256
)

echo "CHECKPOINT_CHECKSUM_EXIT_CODE: $?"
```

Verify source checksums from the repository root:

```bash
sha256sum -c \
  "$CHECKPOINT_DIR/source-checksums.sha256"

echo "SOURCE_CHECKSUM_EXIT_CODE: $?"

cat "$CHECKPOINT_DIR/source-commit.txt"

git rev-parse HEAD
```

Both checksum exit codes must be 0.

The checkpoint ledger contains 82 checksum entries.

Revalidate the retained checkpoint:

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

Revalidation does not launch a new QNX guest.

The source bytes must match the retained source ledger.

If the source has subsequently changed, use the
appropriate historical commit or milestone tag
in a separate checkout.

Do not rewrite the checksum ledger.

## 10. Inspect your actual results locally

Inspect the generated checkpoint summary:

```bash
python -m json.tool "$CHECKPOINT_DIR/summary.json"
```

The summary records actual observations from your
local evaluation.

Check that the six actual runs have:

- source_kind: actual_qnx.
- runtime_verified: true.
- owned_cleanup: COMPLETE.
- The expected controlled runtime outcomes.

Inspect baseline qualification and the five
candidate gate decisions.

Only the corrected candidate should pass its gate.

The baseline qualification establishes eligibility,
not release permission.

An own-contract run never independently authorises release.

Keep the summary and all retained evidence private.

## 11. Optional offline report

Use only the candidate UUIDs produced by your own
fresh release checkpoint.

The following example extracts your faulty and
corrected candidate identities:

```bash
export FAULTY_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["faulty"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"

export CORRECTED_ID="$(python -c \
'import json,sys; print(json.load(open(sys.argv[1]))["runs"]["corrected"]["run_id"])' \
"$CHECKPOINT_DIR/summary.json")"
```

Generate private reports:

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
```

Both report commands are expected to return 0.

The displayed gate verdicts differ.

Report generation success is not release approval.

Open the returned report_path locally in a browser.

Inspect:

- Authoritative gate verdict.
- Service readiness states.
- Expected and observed dependency ordering.
- Regression diagnostics.
- Internal diagnostic and source-reference anchors.
- Unverified investigation suggestions.
- Embedded authoritative gate JSON.

The report contains no JavaScript, remote assets,
automatic corrections or editing interface.

Reports remain historical snapshots.

The authoritative release decision comes from the
current gate command.

Fresh report generation does not require the
developer's historical M6 checkpoint records.

Keep generated reports and screenshots private.

## 12. Cleanup and evaluation scope

```bash
pgrep -af qemu-system-x86_64 || true

git status -sb
```

Review the checkpoint's owned cleanup records.

Do not terminate unrelated QEMU processes.

Preserve failed attempts if additional investigation
is required.

Do not run multiple checkpoints concurrently.

The separate native SSH test suite is documented
in TESTING.md.

It is not executed by the M5.6 release checkpoint.

## 13. Troubleshooting

| Symptom | Recommended action |
| --- | --- |
| No module named bootlens | Activate the fresh virtual environment and install the editable package. |
| bootlens command not found | Verify the active environment and package installation. |
| BOOTLENS_QSC missing | Select the absolute path of the trusted installed Software Center CLI. |
| SDK identity error | Verify the selected SDK and Software Center inventory access. |
| KVM unavailable | Verify virtualisation support, device permissions and KVM initialisation. |
| Fresh private work root required | Preserve the failed attempt and create another empty root outside Git. |
| Checkpoint exits nonzero | Inspect the private diagnostics; do not assume partial success. |
| Gate ERROR/2 | Inspect missing, invalid or incompatible evidence diagnostics. |
| Report ERROR/2 | Verify the candidate identity, saved gate and retained evidence. |
| Historical checksum mismatch | Restore the corresponding source revision in a separate checkout. |

Never disable evidence verification, alter historical
checksums or bypass licence requirements to obtain PASS.

## 14. Licence and evaluation boundaries

The evaluator must obtain and use QNX SDP under
applicable licence terms.

Do not assume that repository access grants rights
to QNX SDK files or evaluation artifacts.

Do not publish or distribute SDK files, generated
images, native binaries, actual runtime evidence,
reports or screenshots without applicable permission.

No SDK files or developer evaluation artifacts
are required from the submission repository.

BootLens evaluates controlled startup fixtures using
a supported limited startup grammar.

It does not establish safety certification, general
system correctness, production readiness, physical
hardware timing or malicious-host attestation.

Checksums are integrity checks, not signatures.

The release gate authorises only the selected
startup contract scope.

## 15. Further documentation

- [README.md](README.md)
- [TESTING.md](TESTING.md)
- [DEMO.md](DEMO.md)
- [Execution CLI](schemas/execution-cli-v1.md)
- [Qualification policy](schemas/qualification-v1.md)
- [Release CLI](schemas/release-cli-v1.md)
- [Release checkpoint](schemas/m5-checkpoint.md)
- [Offline report policy](schemas/report-v1.md)

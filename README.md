# BootLens — QNX Startup Verification

> Verify before release.

BootLens is a local development tool for verifying startup
dependencies and functional service readiness on QNX.

It combines static startup analysis, controlled QNX execution,
evidence validation and baseline-based release gating.

## The problem

Successful operating system startup does not necessarily mean
that application services are functionally ready.

A service may:

- Start but return an incorrect functional response.
- Register its endpoint but fail to respond within its deadline.
- Fail to register its required endpoint.
- Become ready after a dependent service has already launched.

Individual service readiness checks alone cannot establish
correct startup dependency ordering.

BootLens evaluates these conditions against an explicit startup
contract before making a scoped local release decision.

## How BootLens works

```mermaid
flowchart TD
    A[Startup configuration] --> C[Static analysis]
    B[Startup contract] --> C
    C --> D[Execution plan]
    D --> E[Fresh QNX image and controlled boot]
    E --> F[Native readiness and dependency events]
    F --> G[Host evidence validation]
    G --> H[Baseline qualification]
    G --> I[Candidate comparison]
    H --> I
    I --> J{Release gate}
    J --> K[PASS / 0]
    J --> L[FAIL / 1]
    J --> M[ERROR / 2]
    J --> N[Optional offline report]
```

The host independently evaluates retained evidence rather than
trusting a guest summary or fixture label.

## Implemented capabilities

| Capability | Description |
| --- | --- |
| Static analysis | Analyse supported startup syntax, service mappings and dependencies. |
| Host preflight | Verify local SDK, compiler, workspace and virtualisation prerequisites. |
| Controlled execution | Build and boot a fresh QNX fixture using QEMU/KVM. |
| Functional readiness | Evaluate native service discovery and IPC responses. |
| Dependency verification | Check required service startup ordering. |
| Evidence validation | Bind runtime observations to the selected contract and execution artifacts. |
| Baseline qualification | Establish eligibility using verified actual evidence and known SDK identity. |
| Candidate comparison | Identify readiness and dependency regressions against a qualified baseline. |
| Release gate | Return a scoped PASS, FAIL or ERROR decision. |
| Offline reporting | Generate a private, read-only HTML representation of a revalidated saved gate. |

Offline reports include evidence-linked investigation suggestions
for supported blocking diagnostics.

Suggestions are explicitly unverified. BootLens does not
automatically modify startup configuration or execute repairs.

## Evaluation guides

- [JUDGING.md](JUDGING.md): independent evaluation and reproduction.
- [TESTING.md](TESTING.md): host tests, actual execution checkpoints and evidence verification.
- [DEMO.md](DEMO.md): controlled demonstration workflow.
- [requirements.md](requirements.md): project requirements.
- [design.md](design.md): technical design.
- [tasks.md](tasks.md): development progress.

Application package version: 0.1.0.

Specification version: 0.2.0.

## Supported environment

The controlled development environment uses:

- Linux x86-64.
- Python 3.12.
- A system C compiler for portable host tests.
- QNX SDP 8.0 with x86-64 target support.
- QNX Software Center CLI for known SDK identity.
- QEMU with accessible KVM acceleration.

The local reproduction platform is Ubuntu 24.04 LTS under
WSL2 on Windows 11.

Native Windows execution, macOS, physical QNX hardware and
other target architectures are not established supported
reproduction environments.

Host-only evaluation does not require QNX SDP.

Actual QNX execution requires the evaluator's own separately
installed and appropriately licensed SDK.

## Quick start — host-only evaluation

Run from the repository root in Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate

python -m pip --isolated install \
  --index-url https://pypi.org/simple \
  --only-binary=:all: \
  --no-deps --require-hashes --upgrade \
  -r requirements-bootstrap.txt

python -m pip install -r requirements-dev.txt
python -m pip install --no-build-isolation --no-deps -e .
python -m pip check

bootlens --version
bootlens --help
```

Installing the development dependencies alone is not sufficient.
The editable package installation is required.

Run a static analysis example:

```bash
bootlens analyse \
  --contract examples/contracts/startup.json \
  --startup examples/startup/healthy.sh \
  --json
```

Static analysis success is not proof of runtime readiness
or release approval.

Run the complete host regression aggregate:

```bash
python scripts/test_all.py
```

The host aggregate exercises synthetic fixtures and portable
native components. It does not establish actual QNX execution.

Expected final marker:

```text
AGGREGATE_TESTS: PASS
```

Without native opt-in, the runner reports:

```text
NATIVE_TESTS: NOT_RUN
```

## Actual QNX evaluation

See [JUDGING.md](JUDGING.md) for the complete setup procedure.

The actual execution workflow requires:

1. An active Python virtual environment with BootLens installed.
2. A separately installed and appropriately licensed QNX SDP 8.0.
3. The selected QNX SDK environment sourced.
4. BOOTLENS_QSC set to the trusted installed Software Center CLI.
5. Available QEMU/KVM acceleration.
6. An absolute private work root outside Git.

The work root must be owned by the current user, have mode 0700
and have an existing parent directory.

Do not reuse a preflight workspace as the fresh release
checkpoint root.

### Full controlled release checkpoint

After completing the SDK and host prerequisites, create a new
empty private work root:

```bash
umask 077

mkdir -p "$HOME/bootlens-local"

export BOOTLENS_WORK_ROOT="$(mktemp -d \
  "$HOME/bootlens-local/judge-release.XXXXXXXX")"

python scripts/release_checkpoint.py \
  --work-root "$BOOTLENS_WORK_ROOT" \
  --confirm-local-qnx
```

The checkpoint handles its own preflight.

It builds and executes six independent controlled QNX fixtures,
qualifies the baseline, evaluates candidate release decisions,
checks negative evidence cases and verifies owned cleanup.

No guest SSH connection is required for this workflow.

The expected checkpoint completion marker is:

```text
M5.6_ACCEPTANCE: PASS
```

The checkpoint itself must return exit code 0.

See [TESTING.md](TESTING.md) and
[release checkpoint policy](schemas/m5-checkpoint.md)
for verification and revalidation instructions.

## Controlled evaluation scenarios

The following table defines expected fixture behaviour.
It is not a published evaluation result.

| Scenario | Condition | Expected decision |
| --- | --- | --- |
| A — Baseline | Required services respond correctly and start in order | QUALIFIED |
| B — Faulty | Incorrect functional response | FAIL |
| C — Corrected | Independently rebuilt healthy candidate | PASS |
| D — Delayed | Required IPC response times out | FAIL |
| E — Missing | Required endpoint registration is absent | FAIL |
| F — Early launch | Both services become ready but dependency order is violated | FAIL |
| G — Invalid evidence | Intentionally incomplete mixed-record fixture | ERROR |

Scenario G is synthetic. It is not an additional QNX execution.

## CLI decision semantics

| Command | Exit 0 | Exit 1 | Exit 2 |
| --- | --- | --- | --- |
| preflight | Host prerequisites pass | — | Error |
| run | Own-contract PASS | Own-contract FAIL | Error |
| qualify | QUALIFIED | NOT_QUALIFIED | Error |
| compare | Comparable evidence | — | Error |
| gate | Scoped release PASS | Verified contract FAIL | Error |
| report | Report generated | — | Error |

Only the current successful gate decision authorises release
within the selected startup contract scope.

A successful run, qualified baseline, successful comparison or
generated report does not independently authorise release.

An expected failing fixture can be part of a successful
acceptance checkpoint.

CI must consume the current gate command's actual process exit
status, not the existence of a saved gate file.

## Individual run and gate workflow

After completing the SDK prerequisites, create a separate private work root for individual runs.

```bash
umask 077
mkdir -p "$HOME/bootlens-local"
export BOOTLENS_WORK_ROOT="$(mktemp -d "$HOME/bootlens-local/individual.XXXXXXXX")"
```

Use the same work root for the baseline, candidate, qualification, comparison, gate and report commands.

Do not reuse this root for a fresh release checkpoint.

Run a baseline:

```bash
bootlens run \
  --contract examples/contracts/startup.json \
  --startup examples/startup/healthy.sh \
  --variant baseline \
  --json
```

Use the returned baseline UUID for qualification:

```bash
bootlens qualify --baseline "$BASELINE_ID" --json
```

Run a separate candidate using its registered variant and
startup path.

Use the actual returned baseline and candidate UUIDs:

```bash
bootlens compare \
  --baseline "$BASELINE_ID" \
  --candidate "$CANDIDATE_ID" \
  --json

bootlens gate \
  --baseline "$BASELINE_ID" \
  --candidate "$CANDIDATE_ID" \
  --json
```

The UUID variables must be populated from the corresponding
actual run results before executing these commands.

See [execution CLI](schemas/execution-cli-v1.md),
[qualification policy](schemas/qualification-v1.md) and
[release CLI](schemas/release-cli-v1.md).

Historical milestone specifications describe their original
development scope. Later specifications define the subsequently
implemented commands.

## Optional offline reporting

Generate a report from a retained candidate with a valid saved
gate decision:

```bash
bootlens report --gate "$CANDIDATE_ID" --json
```

Open the returned report_path locally.

The report is:

- A historical, read-only HTML snapshot.
- Generated from a revalidated saved gate.
- Content-addressed.
- Stored privately in the candidate workspace.
- Free of JavaScript and remote assets.
- Not a current release decision.

Investigation suggestions link to their supporting diagnostics.
Source references are internal report anchors.

Report generation does not execute QNX, publish a new gate
decision or apply any correction.

See [report policy](schemas/report-v1.md).

## Licence and evidence boundaries

BootLens requires no hosted application, API keys or paid
cloud services.

QNX SDK access is a separate licence prerequisite.

Keep the following outside Git in private local storage:

- SDK installation files.
- Generated QNX images and binaries.
- Credentials and private keys.
- Actual runtime logs and evaluation evidence.
- Generated reports and screenshots.
- Private checkpoint records.

Publication and distribution remain subject to applicable
licence terms and written clearance.

The repository does not provide QNX SDK files or actual
QNX evaluation artifacts.

## Limitations

BootLens evaluates controlled startup fixtures and a limited
startup grammar.

It does not establish:

- Safety certification.
- Complete system correctness.
- Production deployment approval.
- Physical hardware readiness.
- Hard real-time performance guarantees.
- Malicious-host attestation.
- Automatic root-cause diagnosis or repair.

Checksums support evidence integrity verification. They are
not digital signatures or independent attestation.

The compatibility policy is deliberately conservative and
requires matching recorded execution environments.

All release decisions remain scoped to the selected startup
contract and verified local evidence.

# BootLens — Requirements Specification

- Version: 0.2.0 (revised for approval)
- Date: 2026-12-01
- Milestone: M1.6
- Target: QNX Global Hackathon
- Development target: QNX SDP 8.0, x86-64, QEMU/KVM
- Status: Requirements proposed; production implementation not yet started

## 1. Purpose

BootLens is a local developer tool that verifies startup dependency correctness and functional service readiness on QNX before a candidate build is accepted by a development release gate.

A process can exist, expose an IPC channel, or appear in a startup log without correctly serving requests. BootLens combines conservative static analysis with observed native QNX execution to identify such failures and explain why a candidate should be blocked.

The gate is a development quality check for the declared contracts, not a functional safety certification, proof of complete system correctness, or a real-time guarantee.

## 2. Users and scope

Primary users: embedded developers, QNX system integrators, release engineers and CI maintainers. Secondary users: hackathon judges reproducing the controlled demonstration.

### 2.1 In scope

- Local analysis of a documented subset of QNX image buildfiles and startup scripts.
- Explicit service and dependency contracts supplied by the developer.
- Native QNX IPC request/response verification against controlled independent services.
- Repeated, isolated QNX guest execution with bounded host-side orchestration.
- Baseline and candidate comparison, structured evidence and deterministic release gates.
- A command-line workflow as the primary interface; a read-only visual report as a secondary interface.

### 2.2 Out of scope

- Universal parsing or execution of arbitrary shell scripts; automatic inference of all runtime dependencies.
- Automatically changing production startup configurations, drivers or security policies.
- Production deployment, hardware-in-the-loop, automotive compliance, safety certification and real-time guarantees.
- AI/LLM services, paid cloud infrastructure and external telemetry.
- Publishing or distributing QNX software, generated VM images, or QNX evaluation evidence without applicable permission.

## 3. Feasibility boundary

Prior feasibility records are maintained locally outside Git, along with raw logs, generated images and checksum manifests. They are not production acceptance tests or public evaluation evidence. The planned independent discovery, unattended VM lifecycle, startup-time readiness, cleanup and run-bound evidence must be validated separately. No production capability is marked implemented by this specification.

## 4. Priority definitions

- P0: mandatory for the end-to-end hackathon MVP.
- P1: useful demonstration feature, implemented only after P0 is stable.
- P2: future enhancement; not required for this submission.

Every P0 requirement must have repeatable acceptance evidence. Test verdicts and service readiness verdicts are separate concepts: a test may pass by correctly observing a service failure.

## 5. Functional requirements

### R-01 — Input and contract validation [P0]

BootLens shall load a user-selected local startup configuration and versioned readiness contract without executing the input as code on the host.

Acceptance criteria:
- AC-01.1: A valid example contract containing unique service IDs, dependency references, probe type, expected response and finite deadlines loads successfully.
- AC-01.2: Duplicate IDs, invalid values, unknown dependencies and unsupported required probe types produce actionable diagnostics and prevent release acceptance.
- AC-01.3: Invalid YAML/JSON, missing files and unsupported contract schema versions are rejected; no silent fallback to defaults for required fields.
- AC-01.4: The contract and configuration content are identified by digests. Secrets and arbitrary executable host commands are not accepted as contract fields.

### R-02 — Conservative startup analysis [P0]

BootLens shall parse a documented subset of QNX buildfile startup sections and supported script statements (initially simple service launches, background markers and wait-for directives) with file/line provenance. The exact grammar and limitations shall be documented in the design.

Acceptance criteria:
- AC-02.1: A supported fixture yields the expected service launch records and source locations.
- AC-02.2: Unsupported constructs are identified as unknown or unsupported; they are never silently interpreted as proof of readiness or safe ordering.
- AC-02.3: Declared dependencies remain distinguishable from observed launch statements and inferred relationships. Sequential text order is not assumed to prove functional dependency or readiness.
- AC-02.4: Unknown analysis affecting a required dependency blocks acceptance until resolved or covered by an explicit supported contract and verification rule.

### R-03 — Dependency graph and diagnostics [P0]

BootLens shall construct a directed graph from supported analysis and explicit contracts and identify dependency issues.

Acceptance criteria:
- AC-03.1: A known acyclic fixture produces the expected nodes and directed edges with deterministic ordering.
- AC-03.2: A cyclic required dependency or unresolved required dependency yields a diagnostic referencing the affected service IDs and available source locations.
- AC-03.3: A candidate whose consumer launches before a declared prerequisite is ready is reported when supported runtime evidence demonstrates that ordering violation.
- AC-03.4: Graph output distinguishes static declarations, observed events and unknowns; an unavailable observation is not fabricated.

### R-04 — Native functional readiness [P0]

BootLens shall execute a native QNX probe against an independently launched controlled service using a documented QNX IPC discovery and request/response protocol. A successful connection alone shall not satisfy a functional contract.

Acceptance criteria:
- AC-04.1: Healthy service returns the expected functional response and receives readiness PASS.
- AC-04.2: A service exposing an IPC endpoint but returning the wrong response receives readiness FAIL with INVALID_RESPONSE.
- AC-04.3: A service that does not reply within the configured IPC deadline receives readiness FAIL with IPC_TIMEOUT.
- AC-04.4: A required service that cannot be discovered within its configured discovery deadline receives readiness FAIL with MISSING_SERVICE (or an explicitly documented equivalent).
- AC-04.5: Infrastructure errors (probe crash, invalid protocol, unexpected IPC error) are distinguished from an observed contract failure and block the release gate.
- AC-04.6: Discovery, IPC and overall scenario execution have bounded deadlines; no indefinitely waiting probe is accepted.
- AC-04.7: A successful test records the exact expected and actual result or a documented reason code. Test success does not imply that the observed service passed readiness.

### R-05 — Startup lifecycle verification [P0]

BootLens shall run controlled service and probe fixtures during a customised QNX guest startup and collect evidence showing whether declared readiness requirements were satisfied.

Acceptance criteria:
- AC-05.1: A healthy custom image executes native readiness verification without SSH/manual guest interaction during the test run.
- AC-05.2: At least one genuine faulty startup candidate exposes a service channel but fails its functional readiness contract.
- AC-05.3: Observed startup and readiness records identify the relevant service and run, preserving event order and available evidence provenance. Each executed fixture operation maps to a supported source record; no silent reordering, injected barrier or dropped required operation is allowed.
- AC-05.4: A missing required readiness record or missing completion marker cannot produce PASS.
- AC-05.5: A candidate configuration corrected by the developer is built and booted independently; the correction is verified by fresh runtime evidence, not by editing a prior report.

### R-06 — Local QNX execution orchestration [P0]

BootLens shall provide a bounded host-side workflow for building or selecting, launching, capturing and stopping a QNX test VM using an installed licensed SDK and local QEMU.

Acceptance criteria:
- AC-06.1: Preflight checks report missing tools, incompatible target settings and required local prerequisites before running.
- AC-06.2: Each run uses an isolated working directory, unique run identity and disposable writable disk state; a baseline is not overwritten by a candidate run.
- AC-06.3: The orchestrator captures serial output to a run-specific file, records launch and termination status and handles a finite boot/run deadline.
- AC-06.4: Normal completion, timeout, launch error and interruption trigger bounded cleanup of only the VM process and resources owned by that run.
- AC-06.5: A controlled run requires no guest network or SSH access; any optional SSH diagnostics must not depend on an assumed link-local address.
- AC-06.6: The supported acceleration mode and relevant environment metadata are recorded; unsupported or unavailable acceleration is surfaced, not silently represented as KVM.

### R-07 — Structured evidence and validation [P0]

BootLens shall create versioned machine-readable evidence for each run and validate it before making a release decision.

Acceptance criteria:
- AC-07.1: Evidence identifies run ID, scenario, contract/configuration digest, image identity, environment, expected checks, observed events, verdicts and reason codes.
- AC-07.2: The report identifies raw log location and digest, parser version and evidence source (actual QNX, synthetic fixture or unavailable). Synthetic evidence is never accepted by a real-execution gate.
- AC-07.3: Required missing, malformed, duplicated/conflicting or out-of-order event records fail closed according to documented protocol rules.
- AC-07.4: Stale or mixed-run records and mismatched artifact digests do not satisfy current-run requirements.
- AC-07.5: Evidence validation is deterministic for fixed inputs. Hashes support integrity checking but are not claimed to provide cryptographic attestation of guest origin or protection against a malicious host/guest.

### R-08 — Baseline and candidate comparison [P0]

BootLens shall compare compatible baseline and candidate runs and explain regressions in declared startup or readiness contracts.

Acceptance criteria:
- AC-08.1: A healthy baseline and a faulty candidate yield a regression identifying the failed service, requirement and reason.
- AC-08.2: A corrected candidate with fresh successful evidence is distinguishable from the faulty candidate.
- AC-08.3: Changes in contract, target architecture or scenario that prevent a meaningful comparison produce an incompatible-comparison diagnostic; a baseline pass does not excuse a candidate failure.
- AC-08.4: The tool preserves baseline/candidate identities and links each comparison to its own evidence.
- AC-08.5: The MVP requires a distinct, compatible, qualified baseline for candidate release acceptance. A missing, invalid or unqualified baseline produces ERROR / 2; `require_baseline: false` is unsupported and rejected.

### R-09 — Deterministic release gate and CLI [P0]

BootLens shall provide a scriptable local command-line workflow for analysing configuration, verifying a candidate and evaluating a release gate. The design defines separate `run`, `qualify`, `compare` and `gate` operations. Only `gate` authorises candidate release.

Acceptance criteria:
- AC-09.1: A candidate with all mandatory contracts satisfied and complete valid evidence yields PASS and exit code 0.
- AC-09.2: A valid observed required contract failure yields FAIL and exit code 1.
- AC-09.3: Missing evidence, invalid input, infrastructure error or incompatible required comparison yields ERROR and exit code 2.
- AC-09.4: Both FAIL and ERROR block release; neither can become PASS because a report is incomplete or a command terminates early.
- AC-09.5: JSON output and exit codes allow CI to consume the verdict without scraping human-readable text; a runner must propagate failure rather than masking it through a pipeline.
- AC-09.6: Repeated evaluation of identical valid evidence and policy yields the same verdict and reason ordering.

### R-10 — Read-only visual report [P1]

BootLens should display a local visual report with a dependency graph, baseline/candidate readiness outcomes, diagnostics and gate result.

Acceptance criteria:
- AC-10.1: The visual report identifies the scenario, failed service, required response and actual result/reason where available.
- AC-10.2: The displayed verdict matches the machine-readable gate verdict, with no separate client-side decision logic.
- AC-10.3: Actual and synthetic evidence are visibly distinguished. Missing data is labelled unknown, not displayed as healthy.
- AC-10.4: The report cannot modify startup files or execute arbitrary commands; no internet connection is required at runtime.

### R-11 — Recommendations [P1]

BootLens should provide conservative, rule-based suggestions for supported dependency and readiness failures.

Acceptance criteria:
- AC-11.1: A missing prerequisite, wrong response or timeout produces a relevant explanation and suggested investigation, linked to the observed evidence.
- AC-11.2: Suggestions are labelled as suggestions, not verified fixes. No automatic changes to QNX startup or driver configuration occur.
- AC-11.3: A suggested fix can only be represented as verified after a separate candidate run satisfies the applicable contracts.

### R-12 — Timing diagnostics [P2]

Optional local timing diagnostics may describe observed events and explicitly configured budgets when a trustworthy measurement method is available and permitted.

Acceptance criteria:
- AC-12.1: Any reported timing identifies the clock, scope, run conditions and measurement limitations.
- AC-12.2: QEMU observations are not represented as hardware boot-time guarantees or worst-case real-time bounds.
- AC-12.3: Timing publication is subject to the applicable licence and written permission where required. Timing diagnostics are not required for MVP acceptance.

## 6. Non-functional requirements

| ID | Priority | Requirement and acceptance criterion |
|---|---|---|
| NFR-01 | P0 | Reproducibility: document SDK/tool prerequisites, pinned application dependencies, build commands and scenario commands. A fresh supported workspace can run the documented host tests and native demo using its own licensed SDK. |
| NFR-02 | P0 | Reliability: finite deadlines and cleanup paths for VM launch, serial collection, discovery and IPC. Timeout and cancellation tests demonstrate no owned VM remains running. |
| NFR-03 | P0 | Security: input treated as data, validated paths and bounded inputs, no arbitrary host shell execution derived from contracts, no network listener exposed beyond loopback by default, no embedded credentials. |
| NFR-04 | P0 | Privacy and licensing: keep SDK files, generated QNX images, keys, credentials, raw evaluation logs and restricted derived evidence outside tracked files. Review every public artifact against applicable terms before release. |
| NFR-05 | P0 | Maintainability: separate parsing, native probes, orchestration, evidence validation and gate policy; document schema versions and test boundaries. |
| NFR-06 | P0 | Testability: host unit/fixture tests without QNX; separately labelled actual QNX integration tests requiring a licensed environment; never substitute synthetic data and claim native execution. |
| NFR-07 | P0 | Cost: core workflow runs locally on the existing WSL2/QEMU setup without paid external services. |
| NFR-08 | P0 | Determinism: identical inputs and evidence produce identical substantive diagnostics and gate decisions; volatile run metadata is distinguished from those decisions. |
| NFR-09 | P1 | Usability: clear CLI help, actionable errors, readable visual report, and a documented judge walkthrough. |
| NFR-10 | P0 | Scope honesty: reports explicitly identify tested services and supported analysis coverage. Passing declared contracts is not proof of whole-system readiness or safety. |

## 7. MVP demonstration and release acceptance

The demonstration shall show three actual QNX startup runs using the same declared functional contract and comparable settings:

| Run | Scenario | Expected decision |
|---|---|---|
| A | Healthy baseline: correct native response during startup | QUALIFIED / 0 (baseline only, not release approval) |
| B | Faulty candidate: IPC channel exists but functional response is incorrect or times out | FAIL / 1 |
| C | Developer-corrected candidate, rebuilt and independently booted | PASS / 0 |

The other two controlled native scenarios (timeout and missing service, if not used in B) shall also be covered by actual QNX integration tests. Test fixtures must distinguish intentionally failing service checks from a failing test harness.

Baseline qualification evaluates the baseline against its own declared contracts and valid actual evidence; it never compares a baseline against itself or authorises a release. Candidate release requires revalidation of a distinct qualified baseline.

MVP acceptance requires:

- All P0 requirements and applicable acceptance criteria verified with recorded test evidence.
- Actual serial evidence collected independently for A, B and C, and linked to the corresponding artifacts and contracts.
- Host tests for unsupported syntax, malformed evidence, missing events, stale evidence, conflicting records, comparison incompatibility, timeout and failure exit-code propagation.
- No mandatory cloud dependency, no SDK/VM/credential artifacts in Git history, and a clean documented workflow.
- A reproducible judge path using the judge's own permitted SDK installation; any public evidence or demonstration material is reviewed for licence and hackathon eligibility.
- If publication permissions remain unresolved, do not publish restricted results or assume a synthetic demonstration alone meets the competition requirements; treat permission/eligibility as a submission gate.

P1 features can improve presentation but shall not delay completion of P0 native verification and release gating.

## 8. Open decisions and risks

| Item | Decision / risk | Resolution |
|---|---|---|
| D-01 | Exact independent native service discovery API and IPC wire protocol | Validate in M1 design; test on QNX before broadening scope. |
| D-02 | Supported buildfile/script grammar and unknown classification | Define a small explicit grammar and fixtures in design. |
| D-03 | VM launch and clean shutdown mechanism | Prototype serial-only bounded execution and owned-process cleanup. |
| D-04 | Temporary bridge addressing and SSH host keys | Avoid networking for core startup verification; retain SSH only for optional local debugging. |
| D-05 | Full dashboard framework and dependency graph library | Choose after P0 CLI/evidence contracts stabilise; simple local report is acceptable. |
| D-06 | QNX licence terms and hackathon publication eligibility | Obtain applicable written clarification before publishing evaluation results, images, video or derived evidence where required. |
| D-07 | Schedule pressure and scope | Prioritise the actual A/B/C runs and deterministic gate; defer advanced timing, broad grammar and dashboard enhancements. |

## 9. Traceability to milestones

| Milestone | Requirements |
|---|---|
| M1 — Foundation | Specifications, schema and test strategy; NFR-01, NFR-04, NFR-05 |
| M2 — Static analysis | R-01–R-03 |
| M3 — Native functional readiness | R-04, native portion of R-05 |
| M4 — QNX execution and comparison | R-05–R-08 |
| M5 — Release gate | R-09; integration with R-07 and R-08 |
| M6 — Visual reporting | R-10–R-11 (P1) |
| M7 — End-to-end testing and submission | All P0 requirements, NFRs and MVP release acceptance |
| Future | R-12 (P2) |

## 10. Approval

This revised specification is proposed for joint approval with design and tasks v0.2.0. No requirement is marked implemented solely because an M0 spike succeeded. Changes to the approved MVP scope should be documented with their impact on acceptance tests and the submission plan.

# BootLens — Technical Design Specification

- Version: 0.2.0 (revised for approval)
- Date: 2026-12-01
- Milestone: M1.7
- Requirements: `requirements.md` v0.2.0
- Requirements SHA-256: `9229ca374cc57047889517b4789593cc93b234e4752fa9d602fce199f3862b6a`
- Target: QNX SDP 8.0, x86-64, local QEMU/KVM on Ubuntu 24.04 WSL2
- Status: proposed architecture; production implementation not yet started

## 1. Design goals and boundaries

BootLens evaluates explicit startup dependency and functional readiness contracts before a development candidate is accepted. A successful boot or the existence of a service endpoint is insufficient. The design deliberately limits its claim to the services, configuration subset and evidence in the selected verification scenario.

The central demo is an actual healthy baseline, actual faulty candidate and independently built and booted corrected candidate. The faulty candidate exposes a native IPC endpoint but returns the wrong answer. The corrected candidate is not an edited report. No safety certification, complete system correctness, hardware boot latency guarantee or automatic production configuration modification is claimed.

Prior feasibility details are maintained locally outside Git. Independent named IPC discovery, unattended runs, startup-time readiness gating, reliable VM cleanup and evidence binding remain new work.

## 2. System architecture

```mermaid
flowchart TD
    C[Developer contract + selected startup files] --> V[Validate and snapshot inputs]
    V --> A[Conservative static analyser]
    A --> G[Dependency graph + diagnostics]
    V --> B[Build adapter and run manifest]
    B --> Q[Isolated QNX VM on QEMU/KVM]
    Q --> S[Serial capture + owned-process lifecycle]
    S --> E[Strict evidence validator]
    G --> P[Deterministic gate]
    E --> P
    E --> R[Baseline/candidate comparator]
    R --> P
    P --> J[JSON verdict + exit code]
    J --> H[Optional read-only local HTML report]
```

Host Python owns validation, parsing, orchestration, report generation and the authoritative gate. The guest uses compiled C fixture servers, a probe and a small startup supervisor. The supervisor executes only a generated, allowlisted fixture plan and emits structured events. The gate never infers success from a QEMU exit status, guest self-reported summary or UI state alone.

### 2.1 Modules and proposed repository layout

```text
bootlens/
  requirements.md
  design.md
  tasks.md
  README.md
  TESTING.md
  JUDGING.md
  DEMO.md
  .gitignore
  pyproject.toml
  src/bootlens/
    cli.py
    contracts.py
    models.py
    startup_parser.py
    graph.py
    diagnostics.py
    preflight.py
    image_builder.py
    vm_runner.py
    evidence.py
    compare.py
    gate.py
    report.py
  native/
    protocol.h
    service.c
    probe.c
    supervisor.c
    Makefile
  schemas/
    contract-v1.schema.json
    event-v1.schema.json
    run-v1.schema.json
    gate-v1.schema.json
  examples/
    startup/
    contracts/
    scenarios/
  tests/
    unit/
    fixtures/synthetic/
    integration/
    native/
  scripts/
  .github/workflows/
```

No SDK binaries, generated buildfiles copied from the SDK, guest disk images, private keys or actual evaluation logs belong in this tree. All generated artifacts live in a configurable private work root outside the repository (default `~/bootlens-local/`). Test fixtures in Git must be original, synthetic and explicitly labelled. Use standard-library Python where practical; PyYAML for constrained YAML and pytest for tests, with versions pinned after dependency validation. Graph algorithms are small enough for stdlib implementation; NetworkX is optional, not a P0 dependency. Defer FastAPI, React and Node-dependent tooling until P0 is complete; a self-contained HTML report is sufficient for P1.

## 3. Contract and input model (R-01)

Contracts are UTF-8 JSON or restricted YAML, with identical validated semantics. JSON is the canonical representation. Example (illustrative, not implemented):

```yaml
schema_version: 1
scenario_id: startup-readiness
services:
  - id: config
    launch: /proc/boot/bl-config
    requires: []
    required: true
    probe:
      type: qnx-ipc-v1
      endpoint: bootlens/config
      request: 21
      expected: 42
      discovery_ms: 2000
      ipc_ms: 1000
  - id: worker
    launch: /proc/boot/bl-worker
    requires: [config]
    required: true
    probe:
      type: qnx-ipc-v1
      endpoint: bootlens/worker
      request: 21
      expected: 42
      discovery_ms: 2000
      ipc_ms: 1000
policy:
  require_baseline: true
  scenario_timeout_ms: 15000
```

`launch` maps a declared service to an exact guest executable path in the selected analysed sources; it is not an executable host command. P0 native fixtures support only repository-owned service/probe executables and validated mode enum values. `variant` (baseline/faulty/corrected) belongs to the build plan, not the contract; A/B/C share the same scenario and contract. Fault injection changes the fixture's startup configuration or mode, not the expected response. Configuration digests can differ across variants.

### 3.1 Validation rules

- Strict version 1, required fields, unknown-field rejection, exact scalar types (booleans are not integers). `policy.require_baseline` must be the literal boolean true; false or omission is an input ERROR, never a weaker gate. Unique service IDs, endpoints and launch mappings; dependencies must refer to declared IDs; self-dependencies and cycles are diagnosed.
- Service IDs `[a-z][a-z0-9_-]{0,31}`; endpoints restricted to `bootlens/<id>`; launch paths restricted to supported guest paths, never shell syntax. Unique dependencies; bounded service count (32), input size (256 KiB per file), nesting (16), line length (4096 bytes) and total files (32). Reject invalid UTF-8, NUL, YAML aliases/anchors, custom tags and duplicate mapping keys; safe loader alone is insufficient. Reject JSON duplicate keys and non-finite numbers.
- Request and expected result are signed 32-bit values, with the doubling fixture limited to input magnitude <= 1000000. Deadline ranges: discovery/IPC 1–10000 ms, scenario 1–120000 ms; validate that the chosen fixture plan fits the configured scenario budget including cleanup. Required services' prerequisite closure must also be required.
- Resolve user-selected paths against the chosen workspace root; reject escaping paths, symlinks escaping root, non-regular files, oversized files and unexpected file types. Snapshot bytes before parsing/building. No host shell evaluation of input, no dynamic imports or secrets in contracts.
- Canonical JSON for digests: sorted object keys, compact separators, UTF-8, no NaN; preserve array ordering in canonical digest. Raw configuration digest derives from a sorted manifest of normalized relative paths and byte SHA-256 hashes, not concatenation without delimiters. Record schema/parser versions. Hash exact snapshot bytes; do not claim equivalent semantic content has identical raw digest.

## 4. Static startup analysis (R-02, R-03)

### 4.1 Supported grammar v1

Analyse explicitly selected developer-owned startup sources, not the entire generated QNX operating system. Support two source kinds: a buildfile containing a simple `[+script] .script = {` block (with optional whitespace and a standalone closing `}`), and a plain startup script fragment. The actual QNX syntax and fixture compatibility must be tested against installed `mkifs`. Nested blocks, include directives and conditional/dynamic constructs are unsupported. Outside a recognized buildfile script, non-script file mappings are out of startup-analysis scope; unexpected script declarations are diagnosed, never silently ignored.

```ebnf
line       = blank | barrier | comment | launch | waitfor ;
barrier    = ws, "# bootlens:ready", ws1, service_id, ws ;
comment    = ws, '#', text ;
launch     = ws, absolute_path, { ws1, literal_arg }, [ ws, '&' ], ws ;
waitfor    = ws, 'waitfor', ws1, absolute_path, [ ws1, seconds ], ws ;
seconds    = digit, { digit }, [ '.', digit, { digit } ] ;
```

`absolute_path` is a normalized literal path with components from a restricted ASCII alphabet. `literal_arg` is a restricted non-empty token (letters/digits and `_.:/=-`), with no expansion. `waitfor` is parsed before generic launch; a path existence wait is not functional readiness. A recognized shell shebang is metadata only. The exact `# bootlens:ready <service_id>` annotation is a BootLens-only barrier in controlled fixtures, not a QNX readiness directive; parse it before ordinary comments. A malformed reserved annotation is blocking unknown. Full-line comments supported; inline comments, quoting, substitutions, variables, continuations, globbing, pipes, redirects, semicolons, shell functions, `if`, loops and SLM XML are unknown in v1. An arbitrary unknown line is never executed by the host. Do not claim the grammar is a complete shell or QNX buildfile parser.

Each record includes `{kind, file, line_start, line_end, executable_or_path, argv, background}`. Unsupported records include code and source range. Match a service to a unique exact launch path; duplicate, missing and ambiguous matches produce diagnostics. `waitfor` produces an observation of a declared path check, not an inferred service dependency. Static text order records launch order only; it cannot prove scheduling or service readiness.

### 4.2 Graph and diagnostics

Nodes are declared services plus explicitly labelled unmatched launch records. Edges are prerequisite -> consumer from explicit `requires`. Store `origin=declared`, source references and separate runtime overlays. Do not create dependency edges from adjacent commands or guesses. Stable lexicographic topological sort via Kahn's algorithm; DFS with stable adjacency order for a concrete cycle witness. Cycles and missing required dependencies block acceptance; do not fabricate an order for cyclic nodes.

Diagnostic record: `{code, severity, service_id, source_refs, message, blocking}`. Sort by code, service ID, path and line. Unknown constructs inside selected verification scope are blocking by default; resolve by narrowing the declared scope transparently or adding explicitly supported grammar, never by blanket suppression. An explicit supported contract may cover a specific unknown only when the relevant runtime observation and mapping are sufficient, with the coverage rule recorded. Initial MVP can simply reject all unresolved in-scope unknowns. Out-of-scope OS files are named as unanalysed, not certified safe.

Runtime overlay compares observed successful prerequisite readiness event with consumer launch event. If the consumer is launched first, report `DEPENDENCY_ORDER_VIOLATION`, even if both later pass. A consumer explicitly blocked by a failed prerequisite is not reported as launched. Missing observation is unknown/error, not an inferred ordering violation.

## 5. Native QNX verification (R-04, R-05)

### 5.1 Independent services

Use separate executable processes: `bl-config`, `bl-worker` (built from common service code with explicit identifiers), `bl-probe`, `bl-supervisor`. Service registration uses `name_attach(NULL, endpoint, 0)` and `name_open(endpoint, 0)` for local discovery. No PID or channel ID passed from parent to probe. Run under a dedicated controlled guest configuration with the capabilities needed for public channel/name registration; no production security-policy changes. Validate required permissions on actual QNX. Named discovery is not authentication; restrict trust claims to the isolated test guest and controlled fixture.

Service receives into a union large enough for `_pulse` and request; distinguish `rcvid < 0`, `rcvid == 0` and positive message IDs. Handle disconnect pulses with `ConnectDetach` as appropriate; handle unblock and other documented pulses without interpreting them as requests. Reject unsupported system messages with `MsgError`; validate exact request size using message metadata, protocol version and type before processing. Use message types above `_IO_MAX`. Cleanly detach service registration; fixture cleanup uses the owned child PID only. Probe closes its connection with `name_close` on every path. Consult QNX 8.0 docs and test the exact installed header/API behaviour before finalising the C implementation.

### 5.2 Wire protocol v1 (same x86-64 guest, explicit layout)

Both service and probe share `protocol.h`. Proposed fixed-size messages use fixed-width integers and explicit serialization; no native pointer, padding-dependent struct, unbounded string or arbitrary command.

| Request field | Type | Rule |
|---|---|---|
| type | uint16 | application type above `_IO_MAX` (validated at compile time) |
| version | uint16 | 1 |
| nonce | uint32 | unique per probe invocation within run |
| operand | int32 | validated contract operand |
| reserved | uint32 | zero |

Reply: `version` uint16, `type` uint16, `nonce` uint32, `value` int32, `trailer` uint32 constant. Encode/decode little-endian explicitly; total 16 bytes per message. Initialize reply buffer to a sentinel pattern, require `MsgSend` status EOK, validate version/type/nonce/trailer before value. For controlled fixtures the server always replies with the exact defined size; sentinel/trailer checks are not a general proof of arbitrary reply length. Malformed reply => ERROR `INVALID_PROTOCOL`; correct protocol with wrong value => FAIL `INVALID_RESPONSE`. No security attestation claim.

### 5.3 Deadlines and outcomes

Use monotonic clock for deadline bookkeeping. Discovery retries only documented absence conditions (e.g. ENOENT when confirmed by native tests), with bounded backoff and remaining-time checks. Other name_open errors => ERROR. Do not assume a blocking library discovery call is bounded merely by a retry loop: supervisor starts the probe as an owned child and enforces a separate deadline for discovery/probe progress; if a discovery call hangs rather than reporting absence, classify ERROR `DISCOVERY_STALLED`. On successful discovery, call `TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &remaining_ns, NULL)` immediately before `MsgSend`; check its return value. ETIMEDOUT => FAIL `IPC_TIMEOUT`, other unexpected IPC error => ERROR `IPC_ERROR`. Check remaining monotonic budget after return. No claimed hard-real-time bound on QEMU.

Supervisor uses bounded wait/poll, sends TERM then KILL only to its own children if required and reaps them; no global kill by process name. Probe crash/malformed child result/expired supervisor deadline => ERROR. Overall host timeout independently bounds the scenario even if guest cleanup fails. Reserve cleanup time in the guest scenario budget. Test both SEND-blocked and REPLY-blocked timeout paths; named channel flags may affect unblock handling and must be exercised on QNX.

| Mode | Endpoint | Reply | Expected outcome |
|---|---|---|---|
| healthy | registered | operand × 2 | PASS / FUNCTIONAL_RESPONSE_OK |
| broken | registered | operand × 2 − 1 | FAIL / INVALID_RESPONSE |
| delayed | registered | delayed beyond configured IPC budget | FAIL / IPC_TIMEOUT |
| missing | not registered | none | FAIL / MISSING_SERVICE |

Exit codes 0 PASS, 1 observed contract FAIL, 2 ERROR. A successful negative test expects readiness FAIL, not test failure. No latency statistics required for P0.

### 5.4 Startup integration

Create repository-owned `local/snippets/ifs_files.bootlens` and `post_start.bootlens` per run, using the proposed controlled snippet approach. Add compiled binaries and an immutable generated run plan to IFS; `post_start` invokes `/proc/boot/bl-supervisor` in the foreground. The exact path and permissions are checked with `dumpifs` and generated script inspection. Never edit generated `output/build/` files as source. The selected user-owned startup source is materialized as the corresponding supported snippet/fixture plan; hash both the source snapshot and generated plan and record their mapping. The supervisor executes a deterministic source-ordered fixture plan, never the arbitrary original script. For executable MVP fixtures, accept only background launches of the allowlisted paths with exactly one validated mode argument (healthy/broken/delayed/missing), and explicit BootLens barrier annotations. A launch maps one-to-one to `launch(service_id, path, mode, source_ref)`; a barrier maps to `probe(service_id, source_ref)` with the contract deadline and expected value. Require exactly one launch and one barrier per required service, with each service’s own launch before its barrier. Ordinary comments/blank lines are metadata only. `waitfor` and other recognised but unmapped operations are analysis-only and block executable fixture plans. No background launch is converted to a foreground launch. The source-to-plan manifest contains source path, line range, operation index, service ID and normalized arguments, and is hashed. Preserve the original order: do not inject barriers, topologically reorder, or silently drop operations. At a launch, an already observed failed prerequisite blocks the dependent and emits a blocked record; a prerequisite not yet probed does not silently delay the launch, so the explicit wrong-order fixture records a violation. A later barrier for a blocked service is a documented no-op referring to its existing blocked terminal record. A missing barrier is an invalid plan, not permission to infer readiness. Actual generated snippet/IFS mapping must be validated in M4; the controlled fixture is not a claim of arbitrary QNX startup replay. An explicitly blocked consumer emits `service_blocked`, with prerequisite ID; do not emit a fake launch. Required blocked consumers are contract FAIL, not missing evidence, only if their blocked record is valid and justified by the observed failing prerequisite.

Guest uses a single event writer (supervisor) with monotonic sequence numbers. Children communicate bounded structured results to it; child stdout must not inject event records into the serial stream. Emit a terminal event after child cleanup. Host gate is authoritative. If the supervisor exits with a contract FAIL, the controlled QNX boot can still complete; capture and distinguish both outcomes. Confirm actual generated post-start behaviour on failure before relying on the QNX completion marker.

## 6. Build and VM orchestration (R-05, R-06)

### 6.1 Private run workspace

```text
~/bootlens-local/
  runs/<uuid>/
    input/             # immutable snapshot of selected user files
    manifest.json      # expected identities, scenario, variant, environment
    build/             # per-run mkqnximage workspace and snippets
    artifacts.json     # exact IFS and initial disk digests after build
    runtime/           # disposable writable disk copy
    serial.log         # raw captured bytes
    runner.json        # process outcome, deadlines, cleanup status
    evidence.json      # normalized validated records
    gate.json          # authoritative decision
```

Create UUID with exclusive directory creation, restrictive permissions (0700 directory, 0600 files where appropriate), no reuse. Build adapter invokes trusted SDK tools via argv, not shell, with `cwd` scoped to run directory. Source the installed SDK environment in the calling shell; preflight checks `QNX_HOST`, `QNX_TARGET`, `qcc`, `mkifs`, `mkqnximage`, `dumpifs`, QEMU and `/dev/kvm`, expected architecture, writable space and fixture support. Do not dump all environment variables. Build with finite deadline and explicit `--type=qemu --arch=x86_64 --build --ssh-ident=none` (confirm exact option semantics on installed SDK). Compile via `qcc -Vgcc_ntox86_64 -Wall -Wextra -Werror`. Record known SDK package versions if available, otherwise explicitly unknown; no guessed version string.

Embed run UUID, contract digest, configuration digest and a digest of the canonical build-input manifest in guest plan. Hash output IFS and base disk on host after construction. Never embed the final IFS hash inside the IFS itself (circular dependency). Guest event identity binds to input manifest; host evidence binds the actual artifact bytes to the manifest and invocation. Before launch validate image digests and copy disk to unique writable runtime path; do not modify source image. P0 builds fresh images per scenario, including corrected candidate; no cached image reuse by default. Hash initial writable copy before launch and verify equality with base disk. Record explicit image identity and command arguments.

### 6.2 Serial-only launch adapter

Proposed direct QEMU argv uses an IDE disk and IFS kernel, two CPUs, 1 GiB RAM, KVM and virtio RNG, without bridge networking or monitor multiplexing:

```bash
qemu-system-x86_64 -smp 2 -accel kvm -cpu host -m 1G \
  -drive file=runtime/disk-qemu.vmdk,if=ide,id=drv0,format=vmdk \
  -kernel build/output/ifs.bin \
  -display none -monitor none -serial stdio -nic none \
  -object rng-random,filename=/dev/urandom,id=rng0 \
  -device virtio-rng-pci,rng=rng0
```

This command is a proposed template, **not yet validated on the installed QNX image**. Verify disk format and generated options first. Disabling the NIC may alter generated startup networking behaviour or delay completion. Prototype with a bounded deadline and use an explicit isolated user-mode NIC without forwarding if necessary, recording the chosen fixed settings. Core workflow must not depend on network or SSH, never create or reconfigure WSL bridges automatically. KVM required for supported MVP environment; if unavailable report ERROR rather than silently falling back. Optional software acceleration later must be clearly labelled and not mixed in comparisons.

Launch direct child with `subprocess.Popen(argv, start_new_session=True, stdin=DEVNULL, stdout=PIPE, stderr=PIPE)` and no shell. Use selectors/async readers to drain both streams concurrently; serial stdout and stderr diagnostics remain separate. Bound total log bytes (e.g. 8 MiB), line length (4096), and deadline (default build 300 s, boot/run 90 s, configurable within documented limits). Preserve raw bytes; overflow is ERROR. Use monotonic host clock; wait for required terminal guest event and independent `Startup complete` line for controlled images, or ERROR on deadline/early exit. Capture remaining bytes on shutdown; reject later duplicate/conflicting events. Do not infer success from QEMU return code. Never accept an incomplete run while still streaming.

Normal completion: after guest supervisor has cleaned up and synced the disposable image, stop owned QEMU using a bounded TERM then KILL fallback, wait/reap and drain pipes. Record intentional stop separately from unexpected exit. No claim of graceful guest OS shutdown; disposable state avoids persistence assumptions. If a clean guest shutdown path is implemented, test it separately. Build subprocess cleanup follows same ownership principles; process-group signalling only for a group created by this run and verified still owned. Timeout, interruption and launch errors all use `finally` cleanup. Never use `pkill qemu`, `killall`, `sudo` or unrelated process termination. Test orphan-free cleanup, including a fake child that ignores TERM. On abrupt host death, report unresolved run as incomplete; no promise of cleanup after SIGKILL/power loss.

## 7. Evidence protocol and validation (R-07)

### 7.1 Serial record v1

One complete UTF-8/ASCII JSON object per line prefixed exactly `BOOTLENS/1 `; arbitrary QNX boot text is retained but not treated as structured evidence. Strip only line endings (CRLF accepted); enforce maximum length and strict JSON duplicate-key rejection. Reject malformed prefixed records, unknown event type, invalid field/type, nonconsecutive or duplicate sequence numbers, wrong identity or any event after terminal. Each record includes `v`, `run_id`, `seq` (starts at 1), `kind`, `manifest_sha256`; identity also checked against run metadata. Run-begin record includes contract/config digests; event-specific fields are strict.

```json
{"v":1,"run_id":"<uuid>","seq":1,"kind":"run_begin","manifest_sha256":"<sha256>","contract_sha256":"<sha256>","config_sha256":"<sha256>"}
```

| Event | Required payload and semantics |
|---|---|
| run_begin | contract/config hashes; first record exactly once |
| service_launch | service_id; actual successful child launch, not merely intended command |
| channel_found | service_id; discovery actually succeeded |
| readiness | service_id, verdict, reason, expected, actual (null if unavailable) |
| service_blocked | service_id, prerequisite_id, reason; no launch occurred |
| run_end | summary, cleanup; final record exactly once |
| run_error | reason, service_id (nullable); infrastructure fault, never qualifies |

#### 7.1.1 Frozen v1 field and reason contract (proposed)

Every event has exactly the common fields `v` (integer 1), `run_id` (canonical lowercase UUID string), `seq` (integer 1..2147483647), `kind` (enum above), `manifest_sha256` (64 lowercase hexadecimal characters) and exactly the payload fields below; no extra fields. All digest fields follow the same format. IDs match the contract grammar. Reject booleans as integers. `expected` is a signed int32 matching the contract; `actual` is signed int32 or null. JSON strings are bounded by the existing line limit. `run_begin` adds `contract_sha256`, `config_sha256`; `service_launch` and `channel_found` add only `service_id`; `readiness` adds `service_id`, `verdict`, `reason`, `expected`, `actual`; `service_blocked` adds `service_id`, `prerequisite_id`, `reason` (exactly `PREREQUISITE_FAILED`); `run_error` adds `reason` and `service_id` (known service ID or null for global fault); `run_end` adds `summary` (PASS, FAIL or ERROR) and `cleanup` (COMPLETE or FAILED).

| Readiness reason | Verdict | Actual | Channel found |
|---|---|---|---|
| FUNCTIONAL_RESPONSE_OK | PASS | equals expected | required |
| INVALID_RESPONSE | FAIL | unequal int32 | required |
| IPC_TIMEOUT | FAIL | null | required |
| MISSING_SERVICE | FAIL | null | forbidden |

Infrastructure faults use `run_error` with one of `LAUNCH_ERROR`, `DISCOVERY_ERROR`, `DISCOVERY_STALLED`, `INVALID_PROTOCOL`, `IPC_ERROR`, `PROBE_CRASH`, `PROBE_RESULT_INVALID`, `SCENARIO_TIMEOUT`, `CLEANUP_ERROR`, `INTERNAL_ERROR`. A run_error may occur after run_begin and before run_end, without full service coverage; it always forces ERROR/2. Any missing terminal, incomplete coverage without run_error, cleanup FAILED, or invalid summary also forces ERROR. ERROR is not a readiness verdict in a readiness event; infrastructure failures use run_error. The supervisor derives summary from its own observations including dependency violations and blocked services; host independently checks it against the plan and event state. PASS requires all required services PASS, no ordering violations and COMPLETE cleanup; FAIL requires valid complete coverage, observed contract failure and COMPLETE cleanup; otherwise ERROR. Do not emit child-generated arbitrary text as an event. M2.1 must freeze the JSON schema, field constants and shared positive/negative fixtures before native protocol/event implementation, and M4.7 implements the host parser against that same contract. Changes after freeze require versioned review, not unilateral producer/parser changes.

Optional native diagnostic text is separate from event stream. For a missing scenario record service launch only if it actually launched (e.g. fixture starts but does not register), and readiness `MISSING_SERVICE`; model missing launch as explicit observed absence with documented event extension if needed, never omit required data. V1 missing fixture is an independently launched process that intentionally never registers. A service that genuinely cannot launch yields infrastructure ERROR, distinct from missing discovery. This resolves ambiguous absent-channel semantics without claiming the process was absent.

Validation state per required service: initial -> launched -> channel_found (when applicable) -> readiness terminal, or initial -> blocked (only with observed failed prerequisite). Missing discovery permits no channel_found; valid wrong response and IPC timeout require channel_found. One terminal per service. A launched service before prerequisite PASS is recorded as contract ordering FAIL, not ignored. Unexpected malformed records or impossible state transitions => ERROR. Verify reason/actual/expected consistency, exact required IDs, complete terminal coverage, successful cleanup, and guest summary consistency with independently derived outcomes. Require one independent `Startup complete` line after terminal event for selected template; missing or duplicate => ERROR. Treat every captured QNX boot log as local evaluation evidence; do not publish without clearance.

### 7.2 Run evidence envelope

Host-generated versioned `evidence.json` contains run UUID, scenario and variant, source kind (`actual_qnx`, `synthetic_fixture`, `unavailable`), contract/config/manifest hashes, IFS and initial disk hashes, target architecture, tool metadata, configured acceleration/CPU/RAM, fixture plan identity, raw serial relative path + hash, runner outcome, parser version, validated events and diagnostics. Record volatile host timestamps separately from deterministic outcome. Evidence provenance comes from the controlled runner's own workspace/manifest and launch record, not a guest-provided string or arbitrary CLI `--actual` flag. User-supplied fixture/imports cannot become actual by relabeling. At gate evaluation re-hash retained raw log and artifacts, reparse the log against the manifest, compare stored normalized records and runner metadata. Missing/mismatch => ERROR. Use atomic file write + replace, never overwrite another run. This detects accidental mixing/staleness and ordinary corruption, not malicious tampering by the host, guest or user with write access. No cryptographic attestation claim.

## 8. Baseline comparison and release gate (R-08, R-09)

Comparison requires distinct run UUIDs, same scenario_id, contract digest, schema/protocol version, target architecture, fixture family and comparable VM configuration/acceleration. Record SDK/build environment identity and require compatible known settings; unknown required compatibility fields => ERROR. Variant and config/image digests may differ (that is the point of candidate testing). The MVP always requires a distinct qualified baseline with valid actual evidence and satisfied own-contract checks. False baseline policy is invalid. Qualification is re-evaluated from retained evidence at gate time; a stored qualification flag alone is insufficient. Compare each declared service's readiness and dependency ordering; report PASS->FAIL regression with service, reason, expected/actual, source reference and evidence sequence. Corrected candidate requires fresh run and independently built artifacts, not mutation of prior report; identical rebuilt image bytes can be legitimate only when identity binding and run policy permit (fresh UUID embedded changes IFS here). No baseline result overrides a candidate failure.

Gate evaluation precedence:

1. Invalid input, missing or malformed evidence, unsupported mandatory analysis, invalid/incompatible required baseline, or runner/infrastructure error => ERROR / 2.
2. Complete valid actual evidence with any mandatory observed contract failure (wrong response, timeout, missing endpoint, dependency ordering, justified blocked dependent), or blocking static contract violation such as cycle => FAIL / 1. For static-only violations, `analyse` may report FAIL without executing QNX; a real-execution gate with missing required evidence remains ERROR. Document this distinction.
3. Only complete valid actual evidence, satisfied required contracts and valid required comparison => PASS / 0.

Diagnostics are stable sorted. `ERROR` takes precedence even if partial evidence suggests failure. Report all relevant known failures without pretending incomplete data is complete. Synthetic fixture tests can exercise pure evaluator semantics in test-only code, but production gate always rejects synthetic provenance. JSON is authoritative; UI renders it unchanged. CI must treat every nonzero exit code as blocked.

### 8.1 CLI v1 (proposed)

```bash
bootlens preflight
bootlens analyse --contract examples/contracts/startup.yaml --startup examples/startup/baseline.build --json
bootlens run --contract examples/contracts/startup.yaml --startup examples/startup/baseline.build --variant baseline
bootlens run --contract examples/contracts/startup.yaml --startup examples/startup/faulty.build --variant faulty
bootlens qualify --baseline <run-id> --json
bootlens gate --candidate <run-id> --baseline <run-id> --json
bootlens compare --baseline <run-id> --candidate <run-id> --json
bootlens report --gate <run-id>
```

Run accepts only registered fixture variants; validate that variant/config mapping matches the selected source, not arbitrary executable arguments. `run` returns execution/own-contract result with `candidate_readiness` distinct from release acceptance (baseline policy evaluated only by `gate`); no `run` exit zero should be presented as release permitted. `qualify --baseline <run-id> --json` revalidates actual baseline-variant artifacts, static scope, own-contract checks and cleanup; emits `{schema_version, baseline_run_id, qualification, exit_code, reasons, evidence_refs}`. QUALIFIED/0 means eligible as baseline only; NOT_QUALIFIED/1 means valid observed contract failure; ERROR/2 means invalid/missing/incomplete evidence or infrastructure error. `compare` revalidates both runs, checks qualification and compatibility and reports regressions without authorising release. `analyse` reports static status only. `gate` writes a single JSON object with `schema_version`, `candidate_run_id`, `baseline_run_id`, `verdict`, `exit_code`, `reasons`, `regressions`, `coverage`, `evidence_refs`. Human diagnostics to stderr for `--json`; no progress text on stdout. Errors in CLI input must return 2 and valid JSON when requested. CI uses subprocess exit status directly, no unguarded `tee` pipeline. Test aggregate runner fails if any expected test outcome mismatches, including reason codes.

## 9. Reporting and recommendations (R-10, R-11, R-12)

P1 offline static HTML with embedded sanitized data, deterministic graph layout by topological levels (cycles shown explicitly), baseline/candidate table and source-linked diagnostics. Escape all untrusted text and prohibit script injection; no remote assets, network requests or write endpoints. Optional richer dashboard only after P0 passes. Display `actual_qnx` vs synthetic/unavailable, gate verdict and reasons, supported scope, per-service observed state and limitations. Do not create a separate browser gate. Rule-based explanations map reason code to suggested investigation, never apply changes; a fix is verified only by fresh run. Timing is P2 and excluded from initial demo; any diagnostic durations require explicit clock/scope/conditions and licence clearance. No latency-based marketing claim.

## 10. Verification strategy and traceability

Use host pytest with no SDK required for ordinary tests; native integration opt-in with explicit licensed environment and no false PASS from skipped cases. Unit fixtures original and synthetic. Host tests run on Linux CI; real QNX tests run locally or on an expressly authorised runner with its own SDK, not on a public hosted runner with bundled SDK. Pin tested Python dependencies and record versions. No actual evidence uploaded as CI artifacts by default.

| Requirement | Design section | Mandatory evidence/test family |
|---|---|---|
| R-01 / AC-01.1–4 | 3 | valid JSON/YAML; duplicates, schema, invalid deps, path escapes, digest changes |
| R-02 / AC-02.1–4 | 4 | supported records/provenance; unknown syntax; waitfor not readiness; coverage fail-closed |
| R-03 / AC-03.1–4 | 4, 7 | DAG, cycle, unresolved edges, actual ordering violation, missing observations |
| R-04 / AC-04.1–7 | 5 | actual QNX four scenarios; wrong protocol, SEND/REPLY timeout, discovery stall, cleanup |
| R-05 / AC-05.1–5 | 5–7 | independent actual A/B/C boot captures; no SSH; missing completion rejection |
| R-06 / AC-06.1–6 | 6 | preflight, unique directories, fresh disks, fake process cleanup, actual serial-only runs |
| R-07 / AC-07.1–5 | 7 | malformed/duplicate/out-of-order/mixed-run records, artifact/raw hashes, synthetic rejected |
| R-08 / AC-08.1–5 | 8 | regression, corrected fresh run, compatibility, missing/invalid baseline |
| R-09 / AC-09.1–6 | 8 | PASS/FAIL/ERROR, JSON, stable reasons, exit status and CI propagation |
| R-10 / AC-10.1–4 | 9 | P1 report matches gate; escaping, provenance, offline read-only |
| R-11 / AC-11.1–3 | 9 | P1 suggestions linked to evidence; no edits; fresh verification |
| R-12 / AC-12.1–3 | 9 | deferred P2; no unsupported timing claims |
| NFR-01, 05, 06 | 2, 10 | documented reproducible setup, separated modules, host/native tests |
| NFR-02 | 5, 6 | deadlines, cancellation, cleanup, no orphan owned processes |
| NFR-03, 04 | 3, 6, 7, 11 | path and input validation, no shell, permissions, artifact/publication audit |
| NFR-07, 08 | 2, 8 | no cloud dependency, deterministic verdicts for identical evidence |
| NFR-09, 10 | 8, 9, 11 | actionable CLI, scope honesty, provenance labels |

### 10.1 Acceptance run matrix

| Run | Same contract? | Actual native observation | Expected gate |
|---|---|---|---|
| A baseline | yes | config and worker return correct response; launch ordering satisfied | QUALIFIED / 0 (not release approval) |
| B faulty | yes | config endpoint exists, wrong response; worker explicitly blocked | FAIL / 1 against A |
| C corrected | yes | independent rebuild/boot, both correct, ordering satisfied | PASS / 0 against A |
| D delayed | yes | registered endpoint, IPC timeout | FAIL / 1 |
| E missing | yes | no registration by discovery deadline | FAIL / 1 |
| F early launch | yes | actual consumer launch precedes prerequisite PASS | FAIL / 1 |
| G invalid evidence | test fixture | missing, duplicate or mixed record | ERROR / 2 |

Baseline qualification uses candidate-own validation without requiring itself as baseline. Use the explicit `qualify` command defined in §8.1; ordinary candidate gate always requires a distinct qualified baseline. Actual A/B/C all use the same runtime settings. D/E/F may use separately documented controlled test variants; comparison only when compatible. Never manufacture failed boot evidence by editing A; negative parser tests may use synthetic fixtures clearly labelled. Actual readiness failures may occur even when QNX reports Startup complete.

## 11. Security, licensing and submission boundary

- Trust model: local developer, controlled non-production guest and host; accidental faults and malformed inputs in scope, malicious host/guest attestation out of scope. Named IPC does not authenticate server identity. No arbitrary user commands or production security changes.
- Private workspace and repository. Keep SDK, generated images and derived logs outside Git even when private. `.gitignore` must cover output/run/evidence directories, VM images, local SDK paths, key material, env files and caches; review staged files explicitly. Source-only repository; no hardcoded personal paths/keys. Do not include GH credential files. No automatic network exposure.
- QNX licence and hackathon permission remain unresolved for publication of evaluation results (including functional results), generated artifacts and video. Obtain applicable written clarification and review submission requirements before publishing. Local results are not public assets. Source-code licensing and third-party notices reviewed separately; avoid copying proprietary QNX source or documentation examples verbatim. Permission/eligibility is an explicit submission gate, not waived by a synthetic demo or private repository.
- Judge workflow should use judge's own permitted SDK and local execution. Clearly label verified and unverified environments. No claim of compliance or safety certification. Keep scope and limitations in README, JUDGING and demo.

## 12. Delivery sequence and open technical gates

M1: review requirements/design, agree scope, derive tasks, scaffold and host tests. M2: schemas, conservative parser and graph with fixtures. M3: independently named native service and bounded probe; actual four scenarios and ordering harness. M4: serial-only boot adapter, evidence protocol and actual A/B/C runs. M5: comparison, authoritative gate, failure tests. M6: optional offline report/recommendations. M7: fresh reproducibility, final documentation, permission check and demo. Prioritise vertical working A/B/C path over dashboard, broad parsing or timing.

| Gate | Decision still requiring test | Fallback within scope |
|---|---|---|
| T1 | `name_attach`/`name_open` permissions, pulses, deadline handling | controlled dedicated guest with documented permitted capabilities; do not claim generic discovery until verified |
| T2 | Direct QEMU serial-only launch and no NIC boot | isolated user-mode NIC without forwards; no guest connectivity required |
| T3 | Supervisor failure and post-start completion behaviour | explicit controlled hook completion plus documented validated template marker; update contract before changing acceptance |
| T4 | Strict event transport under real boot output | single writer and bounded lines; reject corruption rather than guessing |
| T5 | Startup grammar and fixture launch mapping | narrow explicit supported subset; no silent interpretation |
| T6 | Publication permission/eligibility | stop public release of restricted material until resolved |

## 13. Technical references

Consulted for design decisions on 2026-12-01; installed version behaviour still needs native tests.

- QNX SDP 8.0 `name_attach`: https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/n/name_attach.html
- QNX SDP 8.0 `name_open`: https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/n/name_open.html
- QNX SDP 8.0 `TimerTimeout`: https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/t/timertimeout.html
- QNX SDP 8.0 `mkqnximage`: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/m/mkqnximage.html
- QEMU invocation: https://www.qemu.org/docs/master/system/invocation.html (check installed QEMU 8.2.2 options locally)

This is a revised design for approval, not an implemented system or a completed acceptance review. Changes to P0 contracts require corresponding requirements and test updates.

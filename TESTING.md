# Testing BootLens

## Host regression tests (M5.5)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and all collected tests passing. Verify `report` remains unimplemented (exit 2). Qualification, comparison and gate CLI tests exercise simulated local execution records and real subprocess exit status, not actual QNX boots. The gate persists candidate-scoped verdicts only; its current command exit code is authoritative. Static analysis tests exercise selected inputs and diagnostics only. Execution CLI tests exercise real host orchestration with simulated SDK and guest transport boundaries; their fixtures are synthetic, not actual QNX evidence. An actual CLI run is separately opt-in; see schemas/execution-cli-v1.md.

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

The native stage runs only after host success and delegates to the existing M3 checkpoint. It verifies expected statuses, reasons, responses, cleanup and source/evidence ledgers. A missing completion marker or nonzero child exit makes the aggregate fail; a failing expected readiness case is successful only when its exact expected observations match. Native logs remain private outside Git. Do not run concurrently or use a production guest. Do not pipe through unguarded `tee`. For CI release acceptance, consume the current `bootlens gate` exit code (0/1/2), not the aggregate test runner status. Actual startup/release acceptance remains M5.6. No QNX evaluation evidence may be uploaded or published without clearance.

## Native readiness checkpoint (M3.9)

For the dedicated licensed local QNX 8 x86-64 guest only, source the installed SDP environment and activate the host virtual environment. Set `BOOTLENS_QNX_IP` to the existing guest IPv4 address and `BOOTLENS_SSH_KEY` to its existing private key path. Run `make -C native checkpoint` (or `python scripts/native_checkpoint.py`). Optional `BOOTLENS_WORK_ROOT` defaults to `~/bootlens-local`. No network reconfiguration or VM launch is performed. Run only one harness at a time with no pre-existing BootLens endpoints. Host-key verification remains enabled.

The checkpoint rebuilds the original six QNX executables and six additional supervisor/plan/event executables from source, runs portable codec and supervisor checks, then runs native protocol, service, probe, supervisor, plan and event suites. Production supervisor is compiled, not run in an IFS. Guest tests use the separate local executable. The expected test outcomes distinguish PASS/FAIL/ERROR of readiness from test success. `M3_CHECKPOINT: PASS` and exit 0 require all suites and endpoint checks, unchanged source inputs and a completed recursive evidence manifest. Check `source-checksums.sha256` from the repository and `evidence-checksums.sha256` from the printed private run directory. Logs and generated files are private; a timeout does not establish guest cleanup. No M0 tests count toward this checkpoint. Actual startup boot, general evidence validation and release authorization remain separate later milestones. Publication clearance remains outstanding.

## Actual A/B/C CLI checkpoint (M4.11)

From the repository root, activate the Python 3.12 virtual environment and source the separately installed licensed QNX SDP 8.0 environment. Set `BOOTLENS_WORK_ROOT` to an absolute, private root outside Git. Run one checkpoint at a time:

```bash
python scripts/abc_checkpoint.py --work-root "$BOOTLENS_WORK_ROOT" --confirm-local-qnx
```

The harness invokes the installed `bootlens run` three times with the registered baseline, faulty and corrected fixtures. It creates independent private run directories, retains JSON stdout, diagnostic stderr and real exit status, and revalidates the complete evidence chain. Expected own-contract outcomes are PASS/0, FAIL/1, PASS/0; all three must have independent OS completion after their terminal event. The faulty run must discover config, observe expected 42 / actual 41 and correctly block worker without launching it. The healthy runs must observe both 42 responses with config readiness before worker launch. The harness verifies distinct run, manifest, bound-plan, IFS and writable-disk identities; the recorded contract, native inputs and runtime environment must match across A/B/C. Baseline and corrected use the same unbound plan/configuration; faulty differs. Unknown SDK metadata is not compatibility qualification. Each CLI attempt uses its own preflight and existing bounded runner; there is no separate wall-clock limit covering all stages. A mismatch or interruption fails the checkpoint. Preserve the printed private directory and failed attempts; never reuse a run.

`M4.11_ACCEPTANCE: PASS` and harness exit 0 require the expected outcomes, owned cleanup, deterministic revalidation and unchanged selected source hashes. `summary.json` is a local acceptance record, not gate evidence or release permission. From the printed checkpoint directory, run `sha256sum -c checkpoint-checksums.sha256`; from the repo root, run `sha256sum -c "$CHECKPOINT_DIR/source-checksums.sha256"` (set `CHECKPOINT_DIR` to the printed path). The source commit identifies the starting HEAD; the separately hashed acceptance harness can be uncommitted until verification passes. Never publish actual SDK images/logs/results without clearance. Host unit tests for this harness use mocked SDK and guest boundaries, not actual QNX boots. Edge variants and the final M4 checkpoint remain M4.12.

For read-only full checkpoint revalidation, use `python scripts/abc_checkpoint.py --work-root "$BOOTLENS_WORK_ROOT" --verify-checkpoint "$CHECKPOINT_DIR"`. It rechecks the source ledger, all three CLI records, original run chains, summary and checkpoint checksums without launching any guest. Run it before changing the checked source files.

## Offline report (M6.1)

Run `python -m pytest -q tests/unit/test_report.py` for synthetic host-only report tests. The full aggregate also runs them. On an accepted local M5 checkpoint, use `bootlens report --gate <candidate-uuid> --work-root <private-root> --json` after the gate has persisted its decision. Compare embedded gate JSON with the retained `gate.json`, verify SHA-256 and mode 0600, repeat to confirm deterministic output, and open the HTML locally with no network. No new QNX boots are required. Report exit 0 is generation success, not release approval. Preserve actual evidence privately.

## Rule-based investigations (M6.2)

Run `python -m pytest -q tests/unit/test_recommendations.py tests/unit/test_report.py`. Host fixtures verify the five supported rules, unverified labels, exact diagnostic links, unknown/error suppression, successful-candidate behaviour, escaping and unchanged gate JSON. Regenerate reports for the accepted M5.6 candidates without new QNX boots. Compare the retained gate and old report bytes, verify the new report hash and repeat generation. Suggestions are not verified fixes; a separate candidate run is required to assess any proposed change. All actual reports remain private.

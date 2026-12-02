# Testing BootLens

## Host regression tests (M5.4)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and all collected tests passing. Verify `report` remains unimplemented (exit 2). Qualification, comparison and gate CLI tests exercise simulated local execution records and real subprocess exit status, not actual QNX boots. The gate persists candidate-scoped verdicts only; its current command exit code is authoritative. Static analysis tests exercise selected inputs and diagnostics only. Execution CLI tests exercise real host orchestration with simulated SDK and guest transport boundaries; their fixtures are synthetic, not actual QNX evidence. An actual CLI run is separately opt-in; see schemas/execution-cli-v1.md.

## Future test layers

Host unit tests must not require the SDK. Native and end-to-end tests will be opt-in and require a licensed local QNX environment. A skipped native test is not a native pass. Keep real execution artifacts outside Git. Record commands, actual results, source commit and limitations in the private engineering record.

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

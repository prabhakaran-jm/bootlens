# Testing BootLens

## Host regression tests (M4.10)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and all collected tests passing. Verify the four remaining unimplemented commands (`qualify`, `compare`, `gate`, `report`) return 2, with no release authorisation. Static analysis tests exercise selected inputs and diagnostics only. Execution CLI tests exercise real host orchestration with simulated SDK and guest transport boundaries; their fixtures are synthetic, not actual QNX evidence. An actual CLI run is separately opt-in; see schemas/execution-cli-v1.md.

## Future test layers

Host unit tests must not require the SDK. Native and end-to-end tests will be opt-in and require a licensed local QNX environment. A skipped native test is not a native pass. Keep real execution artifacts outside Git. Record commands, actual results, source commit and limitations in the private engineering record.

## Native readiness checkpoint (M3.9)

For the dedicated licensed local QNX 8 x86-64 guest only, source the installed SDP environment and activate the host virtual environment. Set `BOOTLENS_QNX_IP` to the existing guest IPv4 address and `BOOTLENS_SSH_KEY` to its existing private key path. Run `make -C native checkpoint` (or `python scripts/native_checkpoint.py`). Optional `BOOTLENS_WORK_ROOT` defaults to `~/bootlens-local`. No network reconfiguration or VM launch is performed. Run only one harness at a time with no pre-existing BootLens endpoints. Host-key verification remains enabled.

The checkpoint rebuilds the original six QNX executables and six additional supervisor/plan/event executables from source, runs portable codec and supervisor checks, then runs native protocol, service, probe, supervisor, plan and event suites. Production supervisor is compiled, not run in an IFS. Guest tests use the separate local executable. The expected test outcomes distinguish PASS/FAIL/ERROR of readiness from test success. `M3_CHECKPOINT: PASS` and exit 0 require all suites and endpoint checks, unchanged source inputs and a completed recursive evidence manifest. Check `source-checksums.sha256` from the repository and `evidence-checksums.sha256` from the printed private run directory. Logs and generated files are private; a timeout does not establish guest cleanup. No M0 tests count toward this checkpoint. Actual startup boot, general evidence validation and release authorization remain separate later milestones. Publication clearance remains outstanding.

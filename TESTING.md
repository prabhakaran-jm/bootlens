# Testing BootLens

## Host regression tests (M2.7)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and all collected tests passing. Verify the six remaining unimplemented commands return 2, including `gate`, with no release authorisation. Static analysis tests exercise selected inputs and diagnostics only; they do not verify native readiness, runtime evidence validation or release policy. JSON fixtures are synthetic, not actual QNX evidence.

## Future test layers

Host unit tests must not require the SDK. Native and end-to-end tests will be opt-in and require a licensed local QNX environment. A skipped native test is not a native pass. Keep real execution artifacts outside Git. Record commands, actual results, source commit and limitations in the private engineering record.

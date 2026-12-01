# Testing BootLens

## Host smoke tests (M1.9)

Activate the virtual environment and install using README.md. Run:

```bash
python -m pip check
bootlens --version
bootlens --help
python -m pytest -q
```

Expected: package version 0.1.0 and 22 passing tests. Verify all seven unimplemented commands return 2, including `gate`, with no release authorisation. JSON error tests use an original synthetic scaffold fixture, not actual QNX evidence. These tests do not verify native service readiness, startup parsing, evidence validation or release policy.

## Future test layers

Host unit tests must not require the SDK. Native and end-to-end tests will be opt-in and require a licensed local QNX environment. A skipped native test is not a native pass. Keep real execution artifacts outside Git. Record commands, actual results, source commit and limitations in the private engineering record.

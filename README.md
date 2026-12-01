# BootLens — QNX Startup Verification

BootLens is a development project for explicit startup dependency and functional service readiness verification on QNX. The planned tool analyses a limited startup grammar, executes controlled QNX fixtures locally, validates evidence and evaluates a release gate.

## Current status

Static analysis is available for the documented limited grammar. All other verification commands deliberately return exit code 2; no release approval is implemented. Help and version commands return 0. No QNX evaluation results are included.

```bash
bootlens analyse --contract examples/contracts/startup.json --startup examples/startup/healthy.sh --json
```

See [static analysis CLI](schemas/static-analysis.md) for scope and exit codes. Static success is not runtime readiness or release approval.

Specifications: [requirements](requirements.md), [design](design.md), [tasks](tasks.md), version 0.2.0.

## Host development

Use Linux and Python 3.12. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip install --no-build-isolation --no-deps -e .
python -m pip check
bootlens --help
python -m pytest -q
```

No QNX SDK is needed for the host smoke tests. Future native tests require a separately licensed QNX SDP and local QEMU environment.

## Boundaries

Keep SDK files, generated images, credentials, actual evaluation evidence and private run artifacts outside Git, in a private work root such as `~/bootlens-local`. Synthetic host fixtures are not actual QNX evidence. Publication of evaluation material requires clearance under the applicable licence. No safety certification, complete system correctness or hardware timing guarantees are claimed.

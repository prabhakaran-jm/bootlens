# BootLens — QNX Startup Verification

BootLens is a development project for explicit startup dependency and functional service readiness verification on QNX. The tool analyses a limited startup grammar, executes controlled QNX fixtures locally, validates evidence and evaluates a release gate.

## Current status

Static analysis, host preflight and controlled local QNX fixture execution are available. `qualify` can validate local baseline eligibility with known SDK metadata. `compare` revalidates both runs, and `gate` makes a scoped local release decision. `report` generates a private offline HTML view of a revalidated saved gate. Help and version commands return 0. No QNX evaluation results are included.

```bash
bootlens analyse --contract examples/contracts/startup.json --startup examples/startup/healthy.sh --json
```

See [static analysis CLI](schemas/static-analysis.md) for scope and exit codes. Static success is not runtime readiness or release approval.

Specifications: [requirements](requirements.md), [design](design.md), [tasks](tasks.md), version 0.2.0.

## Local controlled execution

From the repository root, with the Python 3.12 virtual environment active and your separately licensed QNX SDP 8 environment sourced:

```bash
export BOOTLENS_WORK_ROOT="$HOME/bootlens-local"
bootlens preflight --json
bootlens run --contract examples/contracts/startup.json --startup examples/startup/healthy.sh --variant baseline --json
```

The private absolute work root must be outside Git (mode 0700, owned by the current user). Its parent must exist. `--work-root` overrides `BOOTLENS_WORK_ROOT`, which overrides `~/bootlens-local`. Each run constructs and boots a fresh image without guest SSH, captures and stops only its owned QEMU instance, and retains evidence outside Git. `candidate_readiness` PASS/0 or FAIL/1 means a verified own-contract outcome; ERROR/2 means invalid or incomplete evidence, invalid input or infrastructure failure. `release_authorised` is always false. See [execution CLI](schemas/execution-cli-v1.md) for registered variants, output and limitations.

## Baseline qualification

Set `BOOTLENS_QSC` to the absolute path of your trusted installed `qnxsoftwarecenter_clt` executable before preflight and every fresh qualification-capable run. Preflight queries `-destination <selected SDK root> -listInstalled`, records a canonical package inventory and six executable hashes, and fails closed if the requested metadata is unavailable. Run a fresh baseline, then use its returned UUID:

```bash
bootlens qualify --baseline <run-id> --json
```

`QUALIFIED/0` means eligible as a baseline only, `NOT_QUALIFIED/1` means a valid baseline contract failure, and `ERROR/2` means invalid, incomplete or incompatible required evidence. Historical runs with unknown SDK identity remain readable but cannot qualify. See [qualification policy](schemas/qualification-v1.md). Use the milestone tag in a separate checkout to replay historical checkpoint source ledgers after development changes.

## Comparison and release gate

From the repository root with the same private work root, use the fresh UUIDs printed by `run`:

```bash
bootlens compare --baseline "$BASELINE_ID" --candidate "$CANDIDATE_ID" --json
bootlens gate --baseline "$BASELINE_ID" --candidate "$CANDIDATE_ID" --json
```

Compare exit 0 means the comparison succeeded, not that the candidate passed. Gate PASS/0 authorises release only for the selected startup contract, FAIL/1 blocks a verified contract failure, and ERROR/2 blocks missing, incompatible or invalid evidence or a persistence failure. CI must consume the current command's exit status directly. Each evaluation revalidates both runs, and the gate atomically publishes `gate.json` in the verified candidate workspace. A saved gate file may be stale after interruption, invalid input, invalid manifest or a write failure; never use it as current release authority. See [release CLI](schemas/release-cli-v1.md).

## Offline reporting

```bash
bootlens report --gate "$CANDIDATE_ID" --json
```

Open the returned private `report_path` locally. Report exit 0 means generation succeeded, even when the displayed gate verdict is FAIL or ERROR. It does not authorise release. The saved gate must match a fresh authoritative evaluation. The report is a historical read-only snapshot, with no remote assets or JavaScript. Supported blocking diagnostics include evidence-linked, explicitly unverified investigation suggestions. No changes are applied; assess a correction through a fresh run and gate evaluation. See [report policy](schemas/report-v1.md). Keep reports private until written publication clearance.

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

Run `python scripts/test_all.py` for the complete host aggregate (requires Linux and a system C compiler). GitHub Actions uses the same host-only suite; actual native tests require explicit opt-in, a separately licensed QNX SDP and a dedicated local guest. See [TESTING.md](TESTING.md) for commands and evidence boundaries.

## Boundaries

Keep SDK files, generated images, credentials, actual evaluation evidence and private run artifacts outside Git, in a private work root such as `~/bootlens-local`. Synthetic host fixtures are not actual QNX evidence. Publication of evaluation material requires clearance under the applicable licence. No safety certification, complete system correctness or hardware timing guarantees are claimed.

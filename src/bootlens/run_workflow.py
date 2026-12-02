"""M4.10: one fresh controlled execution; never a release decision."""
from __future__ import annotations

import os
from pathlib import Path

from .artifacts import ArtifactError, prepare_artifacts
from .build_manifest import (CONTRACT, VARIANTS, ManifestError,
                             environment_from_preflight, prepare_run)
from .contracts import ContractError
from .evidence import EvidenceError, create_evidence, verify_evidence
from .image_builder import BuildError, build_image
from .preflight import PreflightError, preflight
from .sdk_identity import SDKIdentityError
from .run_workspace import WorkspaceError
from .vm_runner import RunnerError, run_vm


def work_root(option: str | None) -> Path:
    """Explicit option > environment > private home default; no silent fallback."""
    value = option if option is not None else os.environ.get('BOOTLENS_WORK_ROOT')
    if value is None:
        return Path.home() / 'bootlens-local'
    if not value:
        raise WorkspaceError('Work root must not be empty')
    return Path(value).expanduser()


def _diag(code: str, message: str) -> dict:
    return {'code': code, 'message': message[:4096], 'severity': 'ERROR',
            'blocking': True, 'service_id': None, 'source_refs': []}


def _error_code(exc, stage):
    if isinstance(exc, (ContractError, EvidenceError)):
        return exc.code
    if isinstance(exc, KeyboardInterrupt):
        return 'RUNNER_ERROR'
    if isinstance(exc, WorkspaceError):
        return 'INVALID_PATH'
    if isinstance(exc, ManifestError):
        return 'INVALID_PLAN' if stage == 'prepare' else 'INVALID_EVIDENCE'
    if isinstance(exc, SDKIdentityError):
        return 'INCOMPATIBLE_COMPARISON'
    if isinstance(exc, ArtifactError):
        return 'ARTIFACT_MISMATCH'
    if isinstance(exc, (BuildError, RunnerError, PreflightError, OSError)):
        return 'RUNNER_ERROR'
    return 'INTERNAL_ERROR'


def run_error(code: str, message: str, *, stage='arguments', variant=None) -> dict:
    return {'schema_version': 1, 'scope': 'own_contract_only', 'status': 'ERROR',
            'candidate_readiness': 'ERROR', 'exit_code': 2, 'stage': stage,
            'variant': variant, 'run_id': None, 'workspace': None,
            'preflight_workspace': None, 'manifest_sha256': None,
            'source_kind': 'unavailable', 'runtime_verified': False,
            'release_authorised': False, 'evidence_refs': {}, 'services': {},
            'diagnostics': [_diag(code, message)]}


def host_preflight(repo: Path, root_option: str | None) -> dict:
    try:
        report = preflight(repo, work_root(root_option))
        if report['status'] == 'PASS':
            environment_from_preflight(report)
        elif report['status'] != 'ERROR' or report['exit_code'] != 2:
            raise PreflightError('Unexpected preflight result')
        return report
    except (Exception, KeyboardInterrupt) as exc:
        code = _error_code(exc, 'preflight')
        message = (str(exc) or type(exc).__name__) if code != 'INTERNAL_ERROR' else 'Unexpected host preflight error'
        return preflight_error(code, message)


def preflight_error(code: str, message: str) -> dict:
    return {'schema_version': 1, 'scope': 'host_preflight_only',
            'status': 'ERROR', 'exit_code': 2, 'workspace': None,
            'runtime_verified': False, 'release_authorised': False,
            'checks': [{'check': 'preflight', 'status': 'ERROR',
                        'code': code, 'message': message[:4096]}]}


def execute_run(repo: Path, root_option: str | None, contract: str,
                startup: str, variant: str) -> dict:
    """No imported logs, supplied run ID, retry/resume or arbitrary argv."""
    result = run_error('INVALID_INPUT', 'Execution has not completed', variant=variant)
    stage = 'arguments'
    try:
        if contract != CONTRACT or variant not in VARIANTS or startup != VARIANTS[variant]:
            return run_error('INVALID_INPUT', 'Select the registered contract and startup path for the chosen variant', variant=variant)
        root = work_root(root_option)
        stage = 'preflight'
        report = host_preflight(repo, str(root))
        result['preflight_workspace'] = report.get('workspace')
        if report['status'] != 'PASS':
            result.update(stage=stage, diagnostics=[_diag(c.get('code', 'RUNNER_ERROR'),
                          f"{c['check']}: {c.get('message', 'Failed host check')}")
                          for c in report['checks'] if c['status'] != 'PASS'] or
                          [_diag('RUNNER_ERROR', 'Host preflight failed')])
            return result
        stage = 'prepare'
        p = prepare_run(repo, root, variant, report, startup=startup)
        path = p.workspace.path
        result.update(run_id=p.workspace.run_id, workspace=str(path),
                      manifest_sha256=p.manifest_sha256)
        stage = 'build'
        built = build_image(repo, path, report)
        if built['status'] != 'PASS' or built['exit_code'] != 0:
            raise BuildError('Image construction did not pass')
        stage = 'artifacts'
        artifacts = prepare_artifacts(repo, path, report)
        if artifacts['status'] != 'PREPARED' or artifacts['exit_code'] != 0:
            raise ArtifactError('Execution artifacts not prepared')
        stage = 'capture'
        runner = run_vm(repo, path, report)
        # Failed transport may still have a verifiable ERROR envelope. Do not
        # promote a guest summary or omit cleanup checks on the error path.
        stage = 'evidence'
        evidence = create_evidence(path)
        if evidence != verify_evidence(path):
            raise EvidenceError('INVALID_EVIDENCE', 'Evidence revalidation differs')
        record, status = evidence['evidence'], evidence['status']
        code = {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[status]
        if (record['run_id'] != p.workspace.run_id or
                record['manifest_sha256'] != p.manifest_sha256 or
                evidence['exit_code'] != code or
                evidence['runtime_verified'] is not (code != 2) or
                evidence['release_authorised'] is not False or
                (code != 2 and (runner['status'] != 'CAPTURED' or
                                runner['exit_code'] != 0 or
                                record['source_kind'] != 'actual_qnx'))):
            raise EvidenceError('INVALID_EVIDENCE', 'Inconsistent verified run result')
        result.update(status=status, candidate_readiness=status, exit_code=code,
                      stage='complete' if code != 2 else stage,
                      source_kind=record['source_kind'], runtime_verified=evidence['runtime_verified'],
                      diagnostics=record['diagnostics'], services=evidence['runtime']['services'],
                      evidence_refs={'manifest': 'manifest.json', 'evidence': 'evidence.json',
                                     'binding': 'evidence-binding.json', 'serial': 'serial.log',
                                     'runner': 'runner.json'})
        return result
    except (Exception, KeyboardInterrupt) as exc:
        code = _error_code(exc, stage)
        message = (str(exc) or type(exc).__name__) if code != 'INTERNAL_ERROR' else 'Unexpected execution error; inspect private run workspace'
        result.update(stage=stage, diagnostics=[_diag(code, message)])
        return result

"""One controlled VM transport attempt, bound to prepared artifacts; no verdict."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path

from .artifacts import verify_artifacts, DISK, _relative_hash
from .build_manifest import verify_prepared, environment_from_preflight
from .process_runner import capture, LOG_CAP, LINE_CAP
from .run_workspace import _root_fd, write_private
from .workspace import canonical_json
from .sdk_identity import verify_live_tools


class RunnerError(RuntimeError):
    pass


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run_vm(repo_root: Path, run_path: Path, report: dict, *, env=None):
    prepared = verify_prepared(run_path)
    root = prepared.workspace.path
    with _root_fd(root.parent.parent, repo_root):
        pass
    if environment_from_preflight(report) != prepared.manifest['environment']:
        raise RunnerError('Runtime environment differs from prepared manifest')
    env = dict(os.environ if env is None else env)
    verify_live_tools(prepared.manifest['environment'],env)
    artifacts = verify_artifacts(root)
    timeout = prepared.manifest['build_policy']['boot_timeout_seconds']
    identity = {k: prepared.binding[k] for k in ('run_id','manifest_sha256')}
    start = {**prepared.binding, 'schema_version':1, 'argv':artifacts['launch_argv'],
             'artifacts_sha256':_digest(root/'artifacts.json'),
             'ifs_sha256':artifacts['ifs_sha256'], 'initial_disk_sha256':artifacts['initial_disk_sha256'],
             'boot_timeout_seconds':timeout, 'log_limit_bytes':LOG_CAP, 'line_limit_bytes':LINE_CAP}
    write_private(root/'runner-start.json', canonical_json(start))
    result = {**start, 'scope':'vm_transport_only', 'status':'ERROR', 'exit_code':2,
              'runtime_verified':False, 'release_authorised':False, 'variant':prepared.manifest['variant'],
              'workspace':str(root), 'capture':None, 'postlaunch_integrity':False}
    try:
        result['capture'] = capture(artifacts['launch_argv'], root, env,
                                    root/'serial.log', root/'qemu.stderr.log', timeout=timeout, identity=identity)
        for name, field in (('serial.log','serial_sha256'),('qemu.stderr.log','diagnostic_sha256')):
            result[field] = _digest(root/name)
        if result['capture']['cleanup'] != 'FAILED':
            if verify_artifacts(root,before_launch=False) != artifacts:
                raise RunnerError('Retained source artifacts changed during execution')
            disk = _relative_hash(root,DISK)
            if disk['size_bytes'] != artifacts['initial_disk']['size_bytes']:
                raise RunnerError('Runtime disk size changed')
            result['final_disk_sha256'] = disk['sha256']
            verify_live_tools(prepared.manifest['environment'],env)
            result['postlaunch_integrity'] = True
        if result['capture']['outcome']=='completed' and result['capture']['cleanup']=='COMPLETE' and result['postlaunch_integrity']:
            result.update(status='CAPTURED',exit_code=0)
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
        result['error'] = str(exc) or type(exc).__name__
    write_private(root/'runner.json', canonical_json(result))
    return result

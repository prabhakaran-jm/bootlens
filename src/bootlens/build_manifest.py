"""M4.3: immutable build inputs; preparation is not runtime evidence."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from types import MappingProxyType
import uuid

from .execution_plan import build_plan
from .preflight import preflight, SDK_TOOLS, HOST_TOOLS
from .run_plan import bind_run_plan
from .sdk_identity import validate_identity, SDKIdentityError
from .run_workspace import RunWorkspace, create_workspace, write_private
from .workspace import (FileSnapshot, InputSnapshot, _read_file, canonical_json,
                        sha256_bytes, snapshot_inputs)

CONTRACT = 'examples/contracts/startup.json'
VARIANTS = MappingProxyType({
    'baseline': 'examples/startup/healthy.sh',
    'faulty': 'examples/startup/broken.sh',
    'corrected': 'examples/startup/healthy.sh',
    'delayed': 'examples/startup/delayed.sh',
    'missing': 'examples/startup/missing.sh',
    'early-launch': 'examples/startup/early-worker.sh',
})
NATIVE_FILES = ('native/event_main.c', 'native/plan.c', 'native/plan.h',
                'native/probe.c', 'native/protocol.c', 'native/protocol.h',
                'native/service.c', 'native/supervisor.c', 'native/supervisor.h')
VM = MappingProxyType({'acceleration': 'kvm', 'cpu': 'host', 'vcpus': 2,
                       'ram_mib': 1024, 'network': 'none'})
CHECKS = frozenset(('host_architecture', 'private_workspace', 'writable_space',
                    'QNX_HOST', 'QNX_TARGET', 'target_x86_64', *SDK_TOOLS,
                    *HOST_TOOLS, 'native_fixture_compile_link',
                    'qemu-system-x86_64_version', 'qemu-img_version',
                    'qemu_kvm_available', 'kvm_permissions', 'kvm_initialisation'))


class ManifestError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PreparedRun:
    workspace: RunWorkspace
    manifest_bytes: bytes
    bound_plan: bytes

    @property
    def manifest(self) -> dict:
        return json.loads(self.manifest_bytes)

    @property
    def manifest_sha256(self) -> str:
        return sha256_bytes(self.manifest_bytes)

    @property
    def binding(self) -> dict:
        return {'schema_version': 1, 'run_id': self.workspace.run_id,
                'manifest_sha256': self.manifest_sha256,
                'bound_plan_sha256': sha256_bytes(self.bound_plan)}


def _fields(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise ManifestError('Unexpected metadata fields')
    return value


def _text(value, *, path=False):
    if (type(value) is not str or not 1 <= len(value) <= 4096 or
            not all(c.isprintable() for c in value)):
        raise ManifestError('Invalid environment metadata string')
    if path and (not Path(value).is_absolute() or '..' in Path(value).parts):
        raise ManifestError('Environment tool path must be absolute')
    return value


def _environment(value: dict) -> dict:
    """Only allowlisted metadata; not a proof of SDK identity or attestation."""
    _fields(value, ('host', 'sdk', 'tools', 'acceleration'))
    host = _fields(value['host'], ('system', 'machine', 'kernel', 'python'))
    sdk = value['sdk']
    _fields(sdk, ('host', 'target', 'package_version', 'identity') if type(sdk) is dict and 'identity' in sdk else ('host', 'target', 'package_version'))
    tools = _fields(value['tools'], SDK_TOOLS + HOST_TOOLS)
    for v in host.values():
        _text(v)
    if host['system'] != 'Linux' or host['machine'] != 'x86_64' or not host['python'].startswith('3.12.'):
        raise ManifestError('Unsupported host environment')
    for k in ('host', 'target', 'package_version'):
        _text(sdk[k], path=k in ('host', 'target'))
    for name, tool in tools.items():
        _fields(tool, ('path', 'version'))
        _text(tool['path'], path=True)
        _text(tool['version'])
        if name in HOST_TOOLS and tool['version'] == 'unknown':
            raise ManifestError('QEMU version unavailable')
    accel = _fields(value['acceleration'], ('required', 'initialised', 'api_version', 'method'))
    if (accel['required'] != 'kvm' or accel['initialised'] is not True or
            type(accel['api_version']) is not int or accel['api_version'] != 12 or
            accel['method'] != 'create_vm_and_vcpu_no_guest_execution'):
        raise ManifestError('KVM initialisation required')
    if 'identity' in sdk:
        try:
            validate_identity(sdk, tools)
        except SDKIdentityError as exc:
            raise ManifestError(str(exc)) from exc
    return json.loads(canonical_json(value))


def environment_from_preflight(report: dict) -> dict:
    if (type(report) is not dict or report.get('scope') != 'host_preflight_only' or
            type(report.get('schema_version')) is not int or report['schema_version'] != 1 or
            report.get('status') != 'PASS' or type(report.get('exit_code')) is not int or
            report['exit_code'] != 0 or report.get('target_arch') != 'x86_64' or
            report.get('runtime_verified') is not False or report.get('release_authorised') is not False):
        raise ManifestError('Successful host preflight required')
    checks = report.get('checks')
    sdk = report.get('sdk')
    expected_checks = CHECKS | {'sdk_identity'} if type(sdk) is dict and 'identity' in sdk else CHECKS
    if type(checks) is not list or len(checks) != len(expected_checks):
        raise ManifestError('Incomplete preflight checks')
    names = set()
    for check in checks:
        _fields(check, ('check', 'status'))
        if type(check['check']) is not str or check['status'] != 'PASS':
            raise ManifestError('Failed preflight check')
        names.add(check['check'])
    if names != expected_checks:
        raise ManifestError('Unexpected preflight checks')
    return _environment({k: report.get(k) for k in ('host', 'sdk', 'tools', 'acceleration')})


def _variant(variant: str, startup: str | None) -> str:
    if type(variant) is not str or variant not in VARIANTS:
        raise ManifestError('Unregistered fixture variant')
    expected = VARIANTS[variant]
    if startup is not None and startup != expected:
        raise ManifestError('Startup source does not match registered variant')
    return expected


def _snapshot_native(root: Path) -> tuple[FileSnapshot, ...]:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        return tuple(_read_file(fd, rel) for rel in NATIVE_FILES)
    finally:
        os.close(fd)


def _fixture_plan(snapshot: InputSnapshot, variant: str):
    if (snapshot.contract_file.path != CONTRACT or
            tuple(f.path for f in snapshot.startup_files) != (_variant(variant, None),)):
        raise ManifestError('Selected paths do not match fixture registration')
    plan = build_plan(snapshot)
    m = plan.manifest
    services = m['services']
    if ([s['id'] for s in services] != ['config', 'worker'] or
            any(not s['required'] or s['probe']['endpoint'] != 'bootlens/'+s['id'] for s in services) or
            services[0]['requires'] != [] or services[1]['requires'] != ['config']):
        raise ManifestError('Unsupported controlled fixture contract')
    config_mode = {'faulty': 'broken', 'delayed': 'delayed', 'missing': 'missing'}.get(variant, 'healthy')
    expected = [('launch', 'config', [config_mode]), ('probe', 'config', None),
                ('launch', 'worker', ['healthy']), ('probe', 'worker', None)]
    if variant == 'early-launch':
        expected[1], expected[2] = expected[2], expected[1]
    actual = [(o['kind'], o['service_id'], o.get('argv')) for o in m['operations']]
    if actual != expected:
        raise ManifestError('Plan order or mode does not match registered variant')
    return plan


def _assemble(workspace: RunWorkspace, snapshot: InputSnapshot, native, variant, environment):
    plan = _fixture_plan(snapshot, variant)
    if tuple(f.path for f in native) != NATIVE_FILES:
        raise ManifestError('Unexpected native build inputs')
    m = {'schema_version': 1, 'parser_version': 1, 'protocol_version': 1,
         'run_id': workspace.run_id, 'scenario_id': snapshot.contract['scenario_id'],
         'variant': variant, 'fixture_family': 'startup-fixture', 'target_arch': 'x86_64',
         'contract_sha256': snapshot.contract_sha256, 'config_sha256': snapshot.config_sha256,
         'input_manifest': snapshot.input_manifest,
         'input_manifest_sha256': snapshot.input_manifest_sha256,
         'plan_sha256': plan.sha256, 'plan_manifest_sha256': plan.manifest_sha256,
         'native_sources': [{'path': f.path, 'sha256': f.sha256} for f in native],
         'environment': _environment(environment), 'vm': dict(VM),
         'build_policy': {'fresh_image': True, 'compiler_flags': ['-Vgcc_ntox86_64', '-std=gnu11', '-Wall', '-Wextra', '-Werror'],
                          'build_timeout_seconds': 300, 'boot_timeout_seconds': 90}}
    # The guest header binds the input manifest. Neither final bound-plan nor IFS
    # digest is included in this manifest: that would introduce a hash cycle.
    data = canonical_json(m)
    prepared = PreparedRun(workspace, data, bind_run_plan(plan, workspace.run_id, sha256_bytes(data)))
    return prepared, plan


def prepare_run(repo_root: Path, work_root: Path, variant: str, report: dict,
                *, startup: str | None = None) -> PreparedRun:
    """Trusted caller supplies a fresh preflight; no image or evidence is created."""
    repo = Path(repo_root).resolve(strict=True)
    selected = _variant(variant, startup)
    env = environment_from_preflight(report)
    snapshot = snapshot_inputs(repo, CONTRACT, [selected])
    native = _snapshot_native(repo)
    _fixture_plan(snapshot, variant)  # reject invalid input before allocation
    ws = create_workspace(work_root, repo)
    prepared, plan = _assemble(ws, snapshot, native, variant, env)
    for directory in ('examples', 'examples/contracts', 'examples/startup', 'native'):
        (ws.path/'input'/directory).mkdir(mode=0o700)
    for f in (snapshot.contract_file, *snapshot.startup_files, *native):
        write_private(ws.path/'input'/f.path, f.data)
    for name, data in [('contract.canonical.json', snapshot.canonical_contract),
                       ('fixture-plan.json', plan.manifest_bytes), ('fixture-plan.bin', plan.wire),
                       ('bootlens.plan', prepared.bound_plan)]:
        write_private(ws.path/'input'/name, data)
    write_private(ws.path/'manifest.json', prepared.manifest_bytes)
    # Written last; partial preparation has no valid binding and fails verification.
    write_private(ws.path/'plan-binding.json', canonical_json(prepared.binding))
    return verify_prepared(ws.path)


def _private_dir(path: Path):
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700:
        raise ManifestError('Invalid private run directory')


def _private_bytes(path: Path) -> bytes:
    # Only fixed paths below an owned workspace; no concurrent hostile renames.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.geteuid() or
                stat.S_IMODE(s.st_mode) != 0o600 or s.st_size > 256*1024):
            raise ManifestError('Invalid private input file')
        data = f.read(256*1024+1)
        after = os.fstat(f.fileno())
        if len(data) != s.st_size or (s.st_mtime_ns, s.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
            raise ManifestError('Private input changed during read')
        return data


def verify_prepared(run_path: Path) -> PreparedRun:
    """Rebuild identity from retained bytes, never the original repo. No attestation."""
    path = Path(run_path)
    if (not path.is_absolute() or '..' in path.parts or path.resolve(strict=True) != path or
            path.parent.name != 'runs' or str(uuid.UUID(path.name)) != path.name):
        raise ManifestError('Invalid run path or UUID')
    for directory in (path.parent.parent, path.parent, path, path/'input', path/'build', path/'runtime',
                      path/'input/native', path/'input/examples', path/'input/examples/contracts', path/'input/examples/startup'):
        _private_dir(directory)
    raw = _private_bytes(path/'manifest.json')
    manifest = json.loads(raw)
    if type(manifest) is not dict or manifest.get('run_id') != path.name:
        raise ManifestError('Manifest identity mismatch')
    variant = manifest.get('variant')
    selected = _variant(variant, None)
    source = path/'input'
    snapshot = snapshot_inputs(source, CONTRACT, [selected])
    native = _snapshot_native(source)
    prepared, plan = _assemble(RunWorkspace(path.name, path), snapshot, native, variant, manifest.get('environment'))
    if raw != prepared.manifest_bytes:
        raise ManifestError('Manifest or input digest mismatch')
    for f in (snapshot.contract_file, *snapshot.startup_files, *native):
        if _private_bytes(source/f.path) != f.data:
            raise ManifestError('Retained input changed')
    for filename, expected in [('input/contract.canonical.json', snapshot.canonical_contract),
                               ('input/fixture-plan.json', plan.manifest_bytes), ('input/fixture-plan.bin', plan.wire),
                               ('input/bootlens.plan', prepared.bound_plan), ('plan-binding.json', canonical_json(prepared.binding))]:
        if _private_bytes(path/filename) != expected:
            raise ManifestError('Retained plan or binding mismatch: '+filename)
    return prepared


def main() -> int:
    parser = argparse.ArgumentParser(description='M4.3 prepare private inputs only; no image build or boot')
    parser.add_argument('--variant', required=True, choices=tuple(VARIANTS))
    parser.add_argument('--startup', help='Optional exact registered relative startup source')
    parser.add_argument('--work-root', type=Path, default=Path.home()/'bootlens-local')
    args = parser.parse_args()
    try:
        repo = Path.cwd()
        _variant(args.variant, args.startup)
        report = preflight(repo, args.work_root)
        prepared = prepare_run(repo, args.work_root, args.variant, report, startup=args.startup)
        output = {'status': 'PREPARED', 'exit_code': 0, 'scope': 'build_inputs_only',
                  'runtime_verified': False, 'release_authorised': False,
                  'workspace': str(prepared.workspace.path), 'variant': args.variant,
                  **prepared.binding}
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        output = {'status': 'ERROR', 'exit_code': 2, 'scope': 'build_inputs_only',
                  'runtime_verified': False, 'release_authorised': False, 'message': str(exc)}
    print(json.dumps(output, sort_keys=True, indent=2))
    return output['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())

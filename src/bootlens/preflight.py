"""M4.1 host prerequisites; no QNX boot, no release verdict."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import time
from .run_workspace import WorkspaceError, create_workspace, write_private
from .sdk_identity import QSC_ENV, SDKIdentityError, collect_identity

SDK_TOOLS = ('qcc', 'mkifs', 'mkqnximage', 'dumpifs')
HOST_TOOLS = ('qemu-system-x86_64', 'qemu-img')
MIN_FREE = 2 * 1024**3  # initial preflight floor, not a build-size guarantee
OUTPUT_CAP = 64 * 1024
KVM_PROBE = '''import fcntl, os, stat
from contextlib import ExitStack
with ExitStack() as stack:
    fd = os.open('/dev/kvm', os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    stack.callback(os.close, fd)
    if not stat.S_ISCHR(os.fstat(fd).st_mode):
        raise RuntimeError('not a KVM character device')
    if fcntl.ioctl(fd, 0xAE00, 0) != 12:
        raise RuntimeError('unsupported KVM API')
    vm = fcntl.ioctl(fd, 0xAE01, 0)
    stack.callback(os.close, vm)
    cpu = fcntl.ioctl(vm, 0xAE41, 0)
    stack.callback(os.close, cpu)
print('KVM_API_12_VM_VCPU_OK')
'''
FIXTURE_SOURCE = b'''#ifndef __QNXNTO__
#error QNX target required
#endif
#if !defined(__x86_64__)
#error x86_64 target required
#endif
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <stdint.h>
#include <time.h>
_Static_assert(sizeof(rcvid_t)==8,"QNX 8 receive ID width");
_Static_assert(sizeof(((struct _pulse *)0)->value.sival_long)==sizeof(rcvid_t),"pulse width");
int main(void) {
    uint64_t ns=1000000;
    name_attach_t *a=name_attach(0,"bootlens/preflight",0);
    int coid=name_open("bootlens/preflight",0);
    int t=TimerTimeout(CLOCK_MONOTONIC,_NTO_TIMEOUT_SEND|_NTO_TIMEOUT_REPLY,0,&ns,0);
    if(coid>=0) (void)name_close(coid);
    if(a) (void)name_detach(a,0);
    return t;
}
'''


class PreflightError(RuntimeError):
    pass


def command(argv: list[str], cwd: Path, env: dict[str, str], timeout: float = 15) -> bytes:
    """Bound output and wall-clock wait for trusted host tool invocations."""
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         start_new_session=True)
    output = bytearray()
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            assert p.stdout is not None
            selector.register(p.stdout, selectors.EVENT_READ)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PreflightError('Tool invocation timed out')
                for key, _ in selector.select(remaining):
                    data = os.read(key.fd, 8192)
                    if not data:
                        selector.unregister(key.fileobj)
                    else:
                        output.extend(data)
                        if len(output) > OUTPUT_CAP:
                            raise PreflightError('Tool output limit exceeded')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PreflightError('Tool invocation timed out')
            try:
                status = p.wait(timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise PreflightError('Tool invocation timed out') from exc
            if status != 0:
                raise PreflightError(f'Tool exited with status {status}')
            return bytes(output)
    finally:
        if p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired as exc:
                raise PreflightError('Tool cleanup could not be confirmed') from exc
        if p.stdout:
            p.stdout.close()


def _sdk_path(value: str, name: str, repo: Path) -> Path:
    p = Path(value)
    if not value or not p.is_absolute() or not p.is_dir():
        raise PreflightError(f'{name} must identify an installed SDK directory; source the SDK environment')
    p = p.resolve(strict=True)
    if p == repo or repo in p.parents:
        raise PreflightError(f'{name} must be outside the repository')
    return p


def _tool(name: str, env: dict[str, str], host: Path | None = None) -> str:
    path = shutil.which(name, path=env.get('PATH', ''))
    if not path or not Path(path).is_absolute():
        raise PreflightError(f'{name} missing from absolute PATH entries')
    resolved = Path(path).resolve(strict=True)
    allowed = () if host is None else (host,)
    # SDP 8 on Linux also installs mkqnximage in the shared host tree.
    # Only allow that specific sibling directory for this tool; do not
    # resolve the allowed directory itself through a possible escaping link.
    if (host is not None and name == 'mkqnximage' and host.name == 'x86_64'
            and host.parent.name == 'linux' and host.parent.parent.name == 'host'):
        allowed += (host.parent.parent / 'common' / 'bin',)
    if not resolved.is_file() or (host is not None and not any(root in resolved.parents for root in allowed)):
        raise PreflightError(f'{name} is not in the selected SDK host directories')
    return str(Path(path))  # preserve argv[0] for SDK wrappers/symlinks


def _version(data: bytes, pattern: str) -> str:
    # Retain only matched version tokens, not arbitrary environment/tool output.
    match = re.search(pattern, data.decode('utf-8', errors='replace'))
    return match.group(1) if match else 'unknown'


def _elf_x86_64(path: Path) -> bool:
    with path.open('rb') as f:
        header = f.read(64)
    return (len(header) == 64 and header[:7] == b'\x7fELF\x02\x01\x01'
            and int.from_bytes(header[16:18], 'little') in (2, 3)
            and int.from_bytes(header[18:20], 'little') == 62)


def preflight(repo_root: Path, work_root: Path, *, env: dict[str, str] | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    repo = Path(repo_root).resolve(strict=True)
    report = {'schema_version': 1, 'scope': 'host_preflight_only', 'status': 'ERROR', 'exit_code': 2,
              'release_authorised': False, 'runtime_verified': False, 'target_arch': 'x86_64',
              'host': {'system': platform.system(), 'machine': platform.machine(),
                       'kernel': platform.release(), 'python': platform.python_version()},
              'sdk': {'package_version': 'unknown'}, 'tools': {},
              'acceleration': {'required': 'kvm', 'initialised': False}, 'checks': [], 'workspace': None}
    scratch = None
    def check(name, action):
        try:
            value = action()
        except (OSError, ValueError, PreflightError) as exc:
            msg = str(exc) if isinstance(exc, (WorkspaceError, PreflightError, SDKIdentityError)) else f'{type(exc).__name__}: local operation failed'
            report['checks'].append({'check': name, 'status': 'ERROR', 'code': 'RUNNER_ERROR', 'message': msg})
            return None
        report['checks'].append({'check': name, 'status': 'PASS'})
        return value
    def require(condition, message):
        if not condition:
            raise PreflightError(message)
        return True
    supported = check('host_architecture', lambda: require(platform.system() == 'Linux' and platform.machine() == 'x86_64' and sys.version_info[:2] == (3, 12), 'Supported host is Linux x86_64 with Python 3.12'))
    if supported:
        scratch = check('private_workspace', lambda: create_workspace(work_root, repo, purpose='preflight'))
    if scratch is not None:
        report['workspace'] = str(scratch.path)
        def space():
            free = shutil.disk_usage(scratch.path).free
            report['free_bytes'] = free
            return require(free >= MIN_FREE, 'At least 2 GiB free space required for initial preflight')
        check('writable_space', space)
    host = check('QNX_HOST', lambda: _sdk_path(env.get('QNX_HOST', ''), 'QNX_HOST', repo))
    target = check('QNX_TARGET', lambda: _sdk_path(env.get('QNX_TARGET', ''), 'QNX_TARGET', repo))
    if host:
        report['sdk']['host'] = str(host)
    if target:
        report['sdk']['target'] = str(target)
        check('target_x86_64', lambda: require((target/'x86_64').is_dir(), 'QNX x86_64 target backend missing'))
    for name in SDK_TOOLS + HOST_TOOLS:
        if name in SDK_TOOLS and host is None:
            continue
        value = check(name, lambda name=name: _tool(name, env, host if name in SDK_TOOLS else None))
        if value:
            report['tools'][name] = {'path': value, 'version': 'unknown'}
    if scratch:
        def run(name, args, timeout=15):
            return command([report['tools'][name]['path'], *args], scratch.path, env, timeout)
        if 'qcc' in report['tools'] and target:
            def compiler():
                version = run('qcc', ['-V'])
                require(b'gcc_ntox86_64' in version, 'qcc does not list the x86_64 target')
                report['tools']['qcc']['version'] = _version(version, r'(?m)^\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)\b')
                write_private(scratch.path/'fixture-check.c', FIXTURE_SOURCE)
                run('qcc', ['-Vgcc_ntox86_64', '-std=gnu11', '-Wall', '-Wextra', '-Werror', 'fixture-check.c', '-o', 'fixture-check'], 30)
                require(_elf_x86_64(scratch.path/'fixture-check'), 'Cross compiler did not produce an x86_64 ELF executable')
                return True
            check('native_fixture_compile_link', compiler)
        for name in HOST_TOOLS:
            if name not in report['tools']:
                continue
            def host_version(name=name):
                data = run(name, ['--version'])
                version = _version(data, r'(?i)version\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)')
                require(version != 'unknown', f'{name} did not report a recognised version')
                report['tools'][name]['version'] = version
                return True
            check(name+'_version', host_version)
        if 'qemu-system-x86_64' in report['tools']:
            check('qemu_kvm_available', lambda: require(b'kvm' in run('qemu-system-x86_64', ['-accel', 'help']).split(), 'QEMU does not advertise KVM acceleration'))
        def kvm_permissions():
            device = Path('/dev/kvm')
            require(device.exists() and stat.S_ISCHR(device.lstat().st_mode), '/dev/kvm missing or not a character device')
            require(os.access(device, os.R_OK | os.W_OK), '/dev/kvm requires read/write access for the current user')
            return True
        accessible = check('kvm_permissions', kvm_permissions)
        def kvm():
            result = command([sys.executable, '-I', '-c', KVM_PROBE], scratch.path, env, 10)
            require(result == b'KVM_API_12_VM_VCPU_OK\n', 'KVM initialization result invalid')
            report['acceleration'].update(initialised=True, api_version=12, method='create_vm_and_vcpu_no_guest_execution')
            return True
        if accessible:
            check('kvm_initialisation', kvm)
    if QSC_ENV in env and scratch and all(x['status'] == 'PASS' for x in report['checks']):
        def collect():
            report['sdk'], report['tools'] = collect_identity(report['sdk'], report['tools'], scratch.path, env)
        check('sdk_identity', collect)
    if all(x['status'] == 'PASS' for x in report['checks']) and scratch:
        report.update(status='PASS', exit_code=0)
    if scratch:
        try:
            write_private(scratch.path/'preflight.json', (json.dumps(report, sort_keys=True, indent=2)+'\n').encode())
        except OSError:
            report.update(status='ERROR', exit_code=2)
            report['checks'].append({'check': 'record_report', 'status': 'ERROR', 'code': 'RUNNER_ERROR', 'message': 'Cannot persist private preflight report'})
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description='M4.1 host preflight only; no QNX boot')
    parser.add_argument('--work-root', type=Path, default=Path.home()/'bootlens-local')
    parser.add_argument('--repo-root', type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        report = preflight(args.repo_root, args.work_root)
    except (OSError, ValueError):
        report = {'status': 'ERROR', 'exit_code': 2, 'release_authorised': False,
                  'checks': [{'check': 'preflight', 'status': 'ERROR', 'code': 'RUNNER_ERROR', 'message': 'Invalid repository or host environment'}]}
    print(json.dumps(report, sort_keys=True, indent=2))
    return report['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())

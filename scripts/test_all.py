#!/usr/bin/env python3
"""Host regression aggregate; actual QNX native tests are explicitly opt-in."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class TestFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise TestFailure(message)


def host_environment(root: Path, scratch: Path) -> dict[str, str]:
    """No inherited SDK, credentials, pytest options, Python startup or guest settings."""
    home = scratch / 'home'
    home.mkdir(mode=0o700)
    return {
        'PATH': os.pathsep.join((str(Path(sys.executable).absolute().parent), '/usr/bin', '/bin')),
        'HOME': str(home), 'TMPDIR': str(scratch), 'LC_ALL': 'C.UTF-8',
        'PYTHONPATH': str(root / 'src'), 'PYTHONNOUSERSITE': '1',
        'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
    }


def check_junit(path: Path) -> int:
    """A successful process must also report a nonempty, entirely passing suite."""
    try:
        root = ET.parse(path).getroot()
        suites = [root] if root.tag == 'testsuite' else list(root)
        require(root.tag in ('testsuites', 'testsuite') and suites, 'Missing JUnit suites')
        total = 0
        for suite in suites:
            require(suite.tag == 'testsuite', 'Unexpected JUnit structure')
            tests = int(suite.attrib['tests'])
            require(tests > 0 and all(int(suite.attrib[k]) == 0 for k in
                    ('errors', 'failures', 'skipped')), 'Failed, skipped or empty host suite')
            cases = suite.findall('testcase')
            require(len(cases) == tests, 'JUnit testcase count mismatch')
            require(not any(case.find(tag) is not None for case in cases for tag in
                            ('error', 'failure', 'skipped')), 'Nonpassing testcase')
            total += tests
        return total
    except (OSError, ET.ParseError, ValueError, KeyError) as exc:
        raise TestFailure('Missing or malformed JUnit results') from exc


def checked(argv, *, cwd, env, label, capture=False, timeout=None):
    result = subprocess.run(argv, cwd=cwd, env=env, check=False,
                            capture_output=capture, text=capture, timeout=timeout)
    require(result.returncode == 0, f'{label}: exit {result.returncode}')
    return result.stdout if capture else None


def check_native_marker(text: str):
    require([line for line in text.splitlines() if line.startswith('M3_CHECKPOINT:')] ==
            ['M3_CHECKPOINT: PASS'], 'Actual native checkpoint did not confirm success')


def run_host(root: Path, scratch: Path):
    env = host_environment(root, scratch)
    report = scratch / 'host.xml'
    print('HOST_SCOPE: Linux host/synthetic fixtures only; no QNX guest execution', flush=True)
    checked([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
             'tests/unit', '--strict-markers', '--strict-config',
             '--basetemp', str(scratch / 'pytest'), '--junitxml', str(report)],
            cwd=root, env=env, label='host pytest')
    count = check_junit(report)
    print(f'HOST_TESTS: PASS ({count} tests, 0 skipped)', flush=True)
    # Portable C checks are not QNX execution. Reuse the existing strict native-suite
    # validators, but compile only the portable sources, with the Linux compiler.
    from native_harness import validate_protocol
    from native_checkpoint import validate_supervisor
    flags = ['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wpedantic',
             '-Wconversion', '-Wsign-conversion', '-I', str(root / 'native')]
    for name, sources in (
        ('test_protocol', ['native/protocol.c', 'tests/native/test_protocol.c']),
        ('test_supervisor', ['native/supervisor.c', 'tests/native/test_supervisor.c']),
        ('test_supervisor_peer', ['tests/native/test_supervisor_peer.c']),
    ):
        checked([*flags, *sources, '-o', str(scratch / name)], cwd=root,
                env=env, label='compile '+name, timeout=60)
    text = checked([str(scratch / 'test_protocol')], cwd=scratch, env=env,
                   label='portable protocol', capture=True, timeout=30)
    validate_protocol(text)
    print('HOST_PROTOCOL: PASS (229 checks)', flush=True)
    text = checked([str(scratch / 'test_supervisor'), 'portable'], cwd=scratch, env=env,
                   label='portable supervisor', capture=True, timeout=120)
    validate_supervisor(text, False)
    print('HOST_SUPERVISOR: PASS (29 scenarios)', flush=True)
    return count


def run_native(root: Path, work_root: Path, guest_ip: str, ssh_key: Path):
    from bootlens.run_workspace import _root_fd
    import ipaddress
    ip = str(ipaddress.IPv4Address(guest_ip))
    key = ssh_key.expanduser().resolve(strict=True)
    require(key.is_file(), 'SSH key must be a file')
    require(os.environ.get('QNX_HOST') and os.environ.get('QNX_TARGET'), 'Source licensed QNX SDP first')
    with _root_fd(work_root, root) as (path, _):
        # The existing checkpoint writes private logs outside Git, verifies exact
        # status/reason/response expectations and rejects missing/extra records.
        print('NATIVE_SCOPE: actual licensed local QNX guest; private evidence', flush=True)
        result = subprocess.run([sys.executable, str(root/'scripts/native_checkpoint.py'),
                                 '--work-root', str(path), '--guest-ip', ip, '--ssh-key', str(key)],
                                cwd=root, env=dict(os.environ), check=False, capture_output=True, text=True)
        print(result.stdout, end='', flush=True)
        if result.stderr:
            print(result.stderr, end='', file=sys.stderr, flush=True)
        require(result.returncode == 0, f'Actual native checkpoint: exit {result.returncode}')
        check_native_marker(result.stdout)
    print('NATIVE_TESTS: PASS (actual local QNX)', flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--confirm-local-qnx', action='store_true',
                        help='also run actual native tests in your dedicated licensed guest')
    parser.add_argument('--work-root', type=Path)
    parser.add_argument('--guest-ip')
    parser.add_argument('--ssh-key', type=Path)
    args = parser.parse_args(argv)
    if not args.confirm_local_qnx and any(x is not None for x in
                                         (args.work_root, args.guest_ip, args.ssh_key)):
        parser.error('native arguments require --confirm-local-qnx')
    if args.confirm_local_qnx and not all((args.work_root, args.guest_ip, args.ssh_key)):
        parser.error('native mode requires --work-root, --guest-ip and --ssh-key')
    old_mask = os.umask(0o077)
    try:
        # Use a trusted Linux temporary location, not an inherited SDK work root.
        with tempfile.TemporaryDirectory(prefix='bootlens-host-', dir='/tmp') as directory:
            run_host(ROOT, Path(directory))
        if args.confirm_local_qnx:
            run_native(ROOT, args.work_root, args.guest_ip, args.ssh_key)
        else:
            print('NATIVE_TESTS: NOT_RUN (explicit local opt-in required)', flush=True)
        print('AGGREGATE_TESTS: PASS', flush=True)
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f'AGGREGATE_TESTS: ERROR: {exc}', file=sys.stderr, flush=True)
        return 2
    finally:
        os.umask(old_mask)


if __name__ == '__main__':
    raise SystemExit(main())

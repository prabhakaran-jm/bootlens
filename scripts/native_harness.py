#!/usr/bin/env python3
"""Opt-in controlled guest tests; not release evidence or production supervision."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ('config', 'worker')
MODES = ('healthy', 'broken', 'delayed', 'missing', 'invalid-mode')
SERVICE_LABELS = {f'{s} {m}' for s in SERVICES for m in MODES}
PROBE_LABELS = {f'{s}-{m}' for s in SERVICES for m in
                ('healthy', 'signed', 'expect-mismatch', 'broken', 'reply-stall', 'missing')}
PROBE_LABELS |= {f'peer-{m}' for m in ('short', 'nonce', 'status', 'terminate', 'send-stall')}
PROBE_LABELS |= {f'invalid-{m}' for m in ('endpoint', 'operand', 'nonce', 'deadline')}
BINARIES = ('bl-config', 'bl-worker', 'bl-probe', 'test_protocol',
            'test_service_client', 'test_probe_peer')
INPUTS = ('native/Makefile', 'native/protocol.h', 'native/protocol.c',
          'native/service.c', 'native/probe.c', 'tests/native/test_protocol.c',
          'tests/native/test_service_client.c', 'tests/native/test_probe_peer.c',
          'tests/native/run-services.sh', 'tests/native/run-probes.sh',
          'scripts/native_harness.py')


class HarnessError(RuntimeError):
    pass


def new_run(work_root: Path, repo: Path = ROOT) -> Path:
    root = work_root.expanduser().resolve()
    repo = repo.resolve()
    if root == repo or repo in root.parents:
        raise HarnessError('work root must be outside repository')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir():
        raise HarnessError('work root is not a directory')
    return Path(tempfile.mkdtemp(prefix='m3.5-run.', dir=root))


def command(argv: list[str], run: Path, label: str, timeout: int) -> str:
    log = run / (label + '.log')
    print(f'RUN {label}', flush=True)
    with log.open('xb') as stream:
        try:
            result = subprocess.run(argv, cwd=ROOT, stdout=stream,
                                    stderr=subprocess.STDOUT, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HarnessError(f'{label}: host timeout; inspect {log}; guest cleanup not established') from exc
    text = log.read_text(encoding='utf-8', errors='strict')
    if result.returncode:
        print(text, end='')
        raise HarnessError(f'{label}: exit {result.returncode}; inspect {log}')
    return text


def validate_protocol(text: str) -> None:
    if [x for x in text.splitlines() if x.startswith('PROTOCOL_TESTS:')] != [
        'PROTOCOL_TESTS: PASS (229 checks)']:
        raise HarnessError('protocol test summary missing or unexpected')


def validate_markers(text: str, prefix: str, expected: set[str]) -> None:
    seen = set()
    for line in text.splitlines():
        if line.startswith(prefix + ' '):
            label, sep, verdict = line[len(prefix)+1:].rpartition(' ')
            if not sep or verdict != 'PASS' or label not in expected or label in seen:
                raise HarnessError(f'invalid {prefix} marker: {line}')
            seen.add(label)
    if seen != expected:
        raise HarnessError(f'{prefix}: missing {sorted(expected - seen)}')


def validate_services(text: str) -> None:
    validate_markers(text, 'SERVICE_TEST', SERVICE_LABELS)
    for marker, count in [('IPC_TIMEOUT_OK', 4), ('PULSE UNBLOCK_ACK', 4),
                          ('POST_REJECTION_OK', 2), ('DETACHED', 6), ('SERVICE_STOPPED', 8)]:
        if text.splitlines().count(marker) != count:
            raise HarnessError(f'service evidence missing/duplicate: {marker}')
    # Both service clients independently check all four operands for both modes.
    expected = []
    for broken in (False, True):
        for operand in (21, -21, -1000000, 1000000):
            reason = 'INVALID_RESPONSE' if broken else 'FUNCTIONAL_RESPONSE_OK'
            expected.append(f'RESPONSE_OK reason={reason} operand={operand} expected={2*operand} actual={2*operand-int(broken)}')
    responses = [x for x in text.splitlines() if x.startswith('RESPONSE_OK ')]
    if sorted(responses) != sorted(expected * 2):
        raise HarnessError('unexpected service response records')


def expected_probe(label: str) -> dict:
    prefix, _, suffix = label.partition('-')
    endpoint = 'bootlens/' + (prefix if prefix in SERVICES else 'probe_test')
    if prefix in SERVICES:
        nonce, expected, actual, found, reason, code, err = {
            'healthy': (1,42,42,True,'FUNCTIONAL_RESPONSE_OK',0,0),
            'signed': (2,-42,-42,True,'FUNCTIONAL_RESPONSE_OK',0,0),
            'expect-mismatch': (3,43,42,True,'INVALID_RESPONSE',1,0),
            'broken': (4,42,41,True,'INVALID_RESPONSE',1,0),
            'reply-stall': (5,42,None,True,'IPC_TIMEOUT',1,260),
            'missing': (6,42,None,False,'MISSING_SERVICE',1,2),
        }[suffix]
    else:
        nonce, expected, actual, found, reason, code, err = {
            'short': (9,42,None,True,'INVALID_PROTOCOL',2,0),
            'nonce': (9,42,None,True,'INVALID_PROTOCOL',2,0),
            'status': (9,42,None,True,'INVALID_PROTOCOL',2,0),
            'terminate': (7,42,None,True,'IPC_ERROR',2,3),
            'send-stall': (8,42,None,True,'IPC_TIMEOUT',1,260),
        }[suffix]
    return dict(v=1, endpoint=endpoint, nonce=nonce, expected=expected, actual=actual,
                discovered=found, reason=reason, exit_code=code, errno=err)


def unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise HarnessError('duplicate probe result key')
        result[k] = v
    return result


def validate_probes(text: str) -> None:
    validate_markers(text, 'PROBE_TEST', PROBE_LABELS)
    records = []
    progress = 0
    for line in text.splitlines():
        if line == 'PROBE_DISCOVERED':
            progress += 1
        elif line.startswith('PROBE_RESULT '):
            records.append(json.loads(line.removeprefix('PROBE_RESULT '), object_pairs_hook=unique_pairs))
        elif line.startswith('PROBE_TEST '):
            label = line.split()[1]
            if label.startswith('invalid-'):
                if records or progress:
                    raise HarnessError(f'{label}: unexpected result')
            else:
                want = expected_probe(label)
                if (len(records) != 1 or type(records[0]) is not dict or records[0] != want
                    or any(type(records[0][k]) is not type(v) for k,v in want.items())
                    or progress != int(want['discovered'])):
                    raise HarnessError(f'{label}: inconsistent probe result')
            records.clear()
            progress = 0
    if records or progress:
        raise HarnessError('trailing probe output')
    for marker, count in [('PULSE UNBLOCK_ACK', 2), ('PEER_NO_RECEIVE', 1),
                          ('SERVICE_STOPPED', 8)]:
        if text.splitlines().count(marker) != count:
            raise HarnessError(f'probe evidence missing/duplicate: {marker}')


def build(run: Path, host_only: bool = False) -> None:
    flags = ['-Wall','-Wextra','-Werror','-I','native']
    command(['cc','-std=c11','-Wpedantic','-Wconversion','-Wsign-conversion',*flags,
             'native/protocol.c','tests/native/test_protocol.c','-o',str(run/'test_protocol-linux')], run,'build-linux',60)
    validate_protocol(command([str(run/'test_protocol-linux')],run,'protocol-linux',30))
    print('HOST_PROTOCOL: PASS (229 checks)', flush=True)
    if host_only:
        return
    if not os.environ.get('QNX_HOST') or not os.environ.get('QNX_TARGET'):
        raise HarnessError('source the licensed QNX SDP environment first')
    qcc = ['qcc','-Vgcc_ntox86_64','-std=gnu11',*flags]
    for name, sources, extra in [
        ('bl-config',['native/service.c'],['-DBL_SERVICE_ID="config"']),
        ('bl-worker',['native/service.c'],['-DBL_SERVICE_ID="worker"']),
        ('bl-probe',['native/probe.c'],[]),
        ('test_protocol',['tests/native/test_protocol.c'],[]),
        ('test_service_client',['tests/native/test_service_client.c'],[]),
        ('test_probe_peer',['tests/native/test_probe_peer.c'],[]),
    ]:
        command([*qcc,*extra,'native/protocol.c',*sources,'-o',str(run/name)],run,'build-'+name,60)
    print('QNX_BUILD: PASS (6 executables)', flush=True)


def integrate(run: Path, ip: str, key: Path) -> None:
    # Only an explicitly supplied IPv4 guest address; no automatic network changes.
    ip = str(ipaddress.IPv4Address(ip))
    key = key.expanduser().resolve(strict=True)
    if not key.is_file():
        raise HarnessError('SSH key must be a file')
    host = 'root@'+ip
    opts = ['-i',str(key),'-o','BatchMode=yes','-o','ConnectTimeout=5',
            '-o','StrictHostKeyChecking=yes','-o','IdentitiesOnly=yes']
    ssh = ['ssh',*opts,host]
    guest = '/tmp/bootlens-native-'+uuid.uuid4().hex
    print('GUEST_DIR:',guest,flush=True)
    command([*ssh,f'umask 077; mkdir {guest} && mkdir {guest}/services {guest}/probes'],run,'guest-create',20)
    command(['scp','-O',*opts,*[str(run/n) for n in BINARIES],
             str(ROOT/'tests/native/run-services.sh'),str(ROOT/'tests/native/run-probes.sh'),
             host+':'+guest+'/'],run,'guest-transfer',60)
    command([*ssh,f'cd {guest} && chmod 700 '+ ' '.join(BINARIES) +
             ' && cp bl-config bl-worker test_service_client run-services.sh services/' +
             ' && cp bl-config bl-worker bl-probe test_service_client test_probe_peer run-probes.sh probes/'],run,'guest-prepare',30)
    validate_protocol(command([*ssh,f'cd {guest} && ./test_protocol'],run,'protocol-qnx',30))
    print('QNX_PROTOCOL: PASS (229 checks)',flush=True)
    validate_services(command([*ssh,f'cd {guest}/services && sh run-services.sh'],run,'services-qnx',120))
    print('QNX_SERVICES: PASS (10 scenarios)',flush=True)
    validate_probes(command([*ssh,f'cd {guest}/probes && sh run-probes.sh'],run,'probes-qnx',180))
    print('QNX_PROBES: PASS (21 scenarios)',flush=True)
    command([*ssh,f'cd {guest} && ./test_service_client bootlens/config absent && ./test_service_client bootlens/worker absent && ./test_service_client bootlens/probe_test absent'],run,'guest-absence',40)
    if (run/'guest-absence.log').read_text().splitlines().count('ABSENCE_OK') != 3:
        raise HarnessError('final endpoint absence not established')
    print('QNX_ENDPOINT_CLEANUP: PASS (3 endpoints absent)',flush=True)


def source_hashes() -> str:
    return "".join(f"{hashlib.sha256((ROOT / name).read_bytes()).hexdigest()}  {name}\n"
                   for name in sorted(INPUTS))


def manifest(run: Path) -> None:
    with (run/'evidence-checksums.sha256').open('x') as out:
        for path in sorted(run.iterdir()):
            if path.is_file() and path.name != 'evidence-checksums.sha256':
                out.write(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n')


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('build','integration','host-protocol'))
    p.add_argument('--work-root', type=Path, default=Path(os.environ.get('BOOTLENS_WORK_ROOT', '~/bootlens-local')))
    p.add_argument('--guest-ip', default=os.environ.get('BOOTLENS_QNX_IP'))
    p.add_argument('--ssh-key', type=Path, default=os.environ.get('BOOTLENS_SSH_KEY'))
    args = p.parse_args()
    try:
        if args.mode == 'integration' and (not args.guest_ip or not args.ssh_key):
            raise HarnessError('integration requires --guest-ip and --ssh-key')
        run = new_run(args.work_root)
        print('RUN_DIR:',run,flush=True)
        (run/'base-commit.txt').write_text(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True,timeout=10))
        inputs = source_hashes()
        (run/'source-checksums.sha256').write_text(inputs)
        build(run,args.mode == 'host-protocol')
        if args.mode == 'integration':
            integrate(run,args.guest_ip,args.ssh_key)
        if source_hashes() != inputs:
            raise HarnessError('build or harness inputs changed during execution')
        manifest(run)
        print('NATIVE_HARNESS: PASS '+args.mode,flush=True)
        return 0
    except (HarnessError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print('NATIVE_HARNESS: ERROR:',exc,file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

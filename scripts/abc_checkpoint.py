"""Opt-in M4.11 acceptance: three actual CLI boots, not a release gate."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from bootlens.artifacts import BASE, DISK, verify_artifacts
from bootlens.build_manifest import CONTRACT, NATIVE_FILES, VARIANTS, environment_from_preflight, verify_prepared
from bootlens.evidence import _read, verify_evidence
from bootlens.event_parser import EventIdentity, LOG_CAP, parse_serial
from bootlens.run_workspace import _root_fd, write_private
from bootlens.workspace import canonical_json

ROOT = Path(__file__).resolve().parents[1]
CASES = ('baseline', 'faulty', 'corrected')
REFS = {'manifest': 'manifest.json', 'evidence': 'evidence.json',
        'binding': 'evidence-binding.json', 'serial': 'serial.log', 'runner': 'runner.json'}
COMMON = ('scenario_id', 'contract_sha256', 'fixture_family', 'target_arch', 'schema_version',
          'parser_version', 'protocol_version', 'environment', 'vm', 'native_sources', 'build_policy')


class CheckpointError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckpointError(message)


def same(a, b):
    return canonical_json(a) == canonical_json(b)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_hashes(repo):
    names = {CONTRACT, *VARIANTS.values(), *NATIVE_FILES, 'pyproject.toml', 'requirements.md',
             'design.md', 'README.md', 'TESTING.md', 'scripts/abc_checkpoint.py',
             'tests/unit/test_abc_checkpoint.py'}
    for pattern in ('src/bootlens/*.py', 'schemas/*.json'):
        names.update(p.relative_to(repo).as_posix() for p in repo.glob(pattern))
    return ''.join(f'{digest((repo/n).read_bytes())}  {n}\n' for n in sorted(names)).encode()


def verify_case(root, variant, rc, cli):
    """Check actual CLI output against independently revalidated retained data."""
    require(variant in CASES, 'Unexpected A/B/C variant')
    status = 'FAIL' if variant == 'faulty' else 'PASS'
    code = 1 if status == 'FAIL' else 0
    require(type(rc) is int and rc == code, f'{variant}: unexpected CLI exit {rc}')
    require(type(cli) is dict and type(cli.get('workspace')) is str, 'Missing CLI workspace')
    path = Path(cli['workspace'])
    require(path.parent == root/'runs', 'Run outside selected private root')
    prepared = verify_prepared(path)
    m = prepared.manifest
    verified = verify_evidence(path)
    e, r, b = (verified[k] for k in ('evidence', 'runtime', 'binding'))
    require(m['variant'] == variant and e['variant'] == variant, 'Wrong variant identity')
    require(verified['status'] == status and verified['exit_code'] == code and
            verified['runtime_verified'] is True and verified['release_authorised'] is False,
            'Unexpected independent evidence verdict')
    preflight = Path(cli['preflight_workspace'])
    require(preflight.parent == root/'preflight' and preflight.resolve(strict=True) == preflight,
            'Preflight outside private root')
    report = json.loads(_read(preflight/'preflight.json'))
    require(report['workspace'] == str(preflight) and same(environment_from_preflight(report), m['environment']),
            'Preflight metadata differs from run manifest')
    expected = {'schema_version': 1, 'scope': 'own_contract_only', 'status': status,
                'candidate_readiness': status, 'exit_code': code, 'stage': 'complete',
                'variant': variant, 'run_id': prepared.workspace.run_id, 'workspace': str(path),
                'preflight_workspace': str(preflight), 'manifest_sha256': prepared.manifest_sha256,
                'source_kind': 'actual_qnx', 'runtime_verified': True, 'release_authorised': False,
                'diagnostics': e['diagnostics'], 'services': r['services'], 'evidence_refs': REFS}
    require(same(cli, expected), 'CLI report differs from independent evidence')
    require(e['source_kind'] == 'actual_qnx' and e['runner']['outcome'] == 'completed' and
            e['runner']['cleanup'] == 'COMPLETE', 'Actual completed transport required')
    raw = _read(path/'serial.log', LOG_CAP)
    identity = EventIdentity(prepared.workspace.run_id, prepared.manifest_sha256, m['contract_sha256'], m['config_sha256'])
    parsed = parse_serial(raw, identity)
    require(list(parsed.events) == e['events'] and parsed.serial_sha256 == e['raw_serial']['sha256'],
            'Original serial does not match envelope')
    require(len(parsed.startup_complete_lines) == 1 and parsed.startup_complete_lines[0] > parsed.terminal_line,
            'Independent OS completion required after terminal event')
    trace = [(event['kind'], event.get('service_id')) for event in e['events']]
    expected_trace = [('run_begin', None), ('service_launch', 'config'), ('channel_found', 'config'), ('readiness', 'config')]
    expected_trace += [('service_blocked', 'worker')] if variant == 'faulty' else [('service_launch', 'worker'), ('channel_found', 'worker'), ('readiness', 'worker')]
    require(trace == expected_trace + [('run_end', None)], 'Unexpected actual event sequence')
    require(e['events'][-1]['summary'] == status and e['events'][-1]['cleanup'] == 'COMPLETE', 'Invalid guest terminal')
    require(set(r['services']) == {'config', 'worker'} and r['order_violations'] == [], 'Unexpected coverage or dependency order')
    config, worker = (r['services'][s] for s in ('config', 'worker'))
    require(config['expected'] == worker['expected'] == 42 and config['channel_seq'] == 3 and config['terminal_seq'] == 4,
            'Incorrect config evidence')
    if variant == 'faulty':
        require((config['state'], config['reason'], config['actual']) == ('FAIL', 'INVALID_RESPONSE', 41), 'Wrong-response fault not observed')
        require((worker['state'], worker['reason'], worker['actual'], worker['launch_seq'], worker['channel_seq'], worker['prerequisite_id'], worker['terminal_seq']) ==
                ('BLOCKED', 'PREREQUISITE_FAILED', None, None, None, 'config', 5), 'Worker not justifiably blocked')
        require({d['code'] for d in e['diagnostics'] if d['blocking']} == {'INVALID_RESPONSE', 'PREREQUISITE_FAILED'}, 'Unexpected faulty diagnostics')
    else:
        require(all((s['state'], s['reason'], s['actual']) == ('PASS', 'FUNCTIONAL_RESPONSE_OK', 42) for s in (config, worker)), 'Healthy responses not observed')
        require(worker['launch_seq'] == 5 and worker['channel_seq'] == 6 and worker['terminal_seq'] == 7 and
                len(r['observed_edges']) == 1 and r['observed_edges'][0]['status'] == 'SATISFIED', 'Missing satisfied dependency evidence')
        require(not any(d['blocking'] for d in e['diagnostics']), 'Healthy run has blocking diagnostics')
    runner = json.loads(_read(path/'runner.json'))
    c = runner['capture']
    require(all(c[k] is True for k in ('intentional_stop', 'term_sent', 'reaped', 'pipes_closed', 'group_empty')) and
            c['kill_sent'] is False and runner['postlaunch_integrity'] is True, 'Owned cleanup not confirmed')
    a = verify_artifacts(path, before_launch=False)
    require(a['guest_visible_disk_equal'] is True and a['base_disk_sha256'] == e['initial_disk_sha256'], 'Initial disk identity mismatch')
    disk, base = (path/DISK).stat(), (path/BASE).stat()
    require((disk.st_dev, disk.st_ino) != (base.st_dev, base.st_ino), 'Writable disk aliases base')
    return {'run_id': e['run_id'], 'workspace': str(path), 'preflight_workspace': str(preflight),
            'status': status, 'exit_code': rc, 'source_kind': 'actual_qnx', 'runtime_verified': True,
            'release_authorised': False, 'manifest_sha256': e['manifest_sha256'], 'bound_plan_sha256': b['bound_plan_sha256'],
            'ifs_sha256': e['ifs_sha256'], 'initial_disk_sha256': e['initial_disk_sha256'],
            'final_disk_sha256': b['final_disk_sha256'], 'serial_sha256': parsed.serial_sha256,
            'evidence_sha256': b['evidence_sha256'], 'event_count': len(trace), 'terminal_line': parsed.terminal_line,
            'startup_complete_line': parsed.startup_complete_lines[0], 'config_actual': config['actual'],
            'worker_state': worker['state'], 'qemu_pid': c['pid'], 'owned_cleanup': c['cleanup'],
            'disk_identity': [disk.st_dev, disk.st_ino], 'manifest_comparable': {k: m[k] for k in COMMON},
            'config_sha256': m['config_sha256'], 'plan_sha256': m['plan_sha256']}


def compare_cases(results):
    require(set(results) == set(CASES), 'Incomplete A/B/C checkpoint')
    a, b, c = (results[k] for k in CASES)
    for field in ('run_id', 'workspace', 'preflight_workspace', 'manifest_sha256', 'bound_plan_sha256', 'ifs_sha256', 'disk_identity'):
        require(len({canonical_json(x[field]) for x in (a, b, c)}) == 3, 'Reused A/B/C identity: '+field)
    require(same(a['manifest_comparable'], b['manifest_comparable']) and same(b['manifest_comparable'], c['manifest_comparable']), 'A/B/C input environments or contract differ')
    for field in ('config_sha256', 'plan_sha256'):
        require(a[field] == c[field] != b[field], 'Incorrect A/B/C mapping: '+field)
    require([(x['status'], x['exit_code']) for x in (a, b, c)] == [('PASS', 0), ('FAIL', 1), ('PASS', 0)], 'Incorrect A/B/C verdicts')


def read_cases(checkpoint, root):
    results = {}
    for variant in CASES:
        rc = int(_read(checkpoint/f'{variant}.exit', 32).decode('ascii'))
        cli = json.loads(_read(checkpoint/f'{variant}.json'))
        results[variant] = verify_case(root, variant, rc, cli)
    compare_cases(results)
    return results


def checkpoint_hashes(checkpoint):
    names = ['source-checksums.sha256', 'source-commit.txt', 'summary.json']
    names += [f'{v}.{ext}' for v in CASES for ext in ('json', 'stderr', 'exit')]
    return ''.join(f'{digest(_read(checkpoint/n))}  {n}\n' for n in sorted(names)).encode()


def verify_checkpoint(repo, root, checkpoint):
    """Read-only reconstruction; never launch or rewrite existing evidence."""
    require(checkpoint.parent == root and checkpoint.name.startswith('m4.11-abc.') and
            checkpoint.resolve(strict=True) == checkpoint, 'Invalid checkpoint path')
    sources = _read(checkpoint/'source-checksums.sha256')
    require(source_hashes(repo) == sources, 'Source files differ from checkpoint')
    commit = _read(checkpoint/'source-commit.txt', 128).decode('ascii').strip()
    results = read_cases(checkpoint, root)
    expected = {'schema_version':1, 'scope':'actual_abc_checkpoint_only', 'status':'PASS', 'exit_code':0,
                'release_authorised':False, 'source_commit':commit, 'runs':results}
    require(same(json.loads(_read(checkpoint/'summary.json')), expected), 'Checkpoint summary differs')
    require(_read(checkpoint/'checkpoint-checksums.sha256') == checkpoint_hashes(checkpoint), 'Checkpoint checksum list differs')
    require(source_hashes(repo) == sources, 'Source changed during revalidation')
    return expected


def _new_stream(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), 'wb')


def execute(repo, root):
    cli = shutil.which('bootlens')
    require(cli is not None, 'Activate the installed BootLens virtual environment')
    with _root_fd(root, repo):
        checkpoint = Path(tempfile.mkdtemp(prefix='m4.11-abc.', dir=root))
    print('CHECKPOINT_DIR:', checkpoint, flush=True)
    sources = source_hashes(repo)
    write_private(checkpoint/'source-checksums.sha256', sources)
    commit = subprocess.check_output(['git','rev-parse','HEAD'], cwd=repo, timeout=10)
    write_private(checkpoint/'source-commit.txt', commit)
    results = {}
    for variant in CASES:
        print('START_VARIANT:', variant, flush=True)
        previous = {p.name for p in (root/'runs').iterdir()} if (root/'runs').exists() else set()
        args = [cli, 'run', '--contract', CONTRACT, '--startup', VARIANTS[variant], '--variant', variant, '--work-root', str(root), '--json']
        # Do not impose a subprocess timeout that could kill the CLI while its
        # independently owned QEMU session is alive. The CLI bounds each tool/VM.
        with _new_stream(checkpoint/f'{variant}.json') as out, _new_stream(checkpoint/f'{variant}.stderr') as err:
            proc = subprocess.run(args, cwd=repo, stdin=subprocess.DEVNULL, stdout=out, stderr=err, check=False, umask=0o077)
        write_private(checkpoint/f'{variant}.exit', f'{proc.returncode}\n'.encode())
        result = verify_case(root, variant, proc.returncode, json.loads(_read(checkpoint/f'{variant}.json')))
        require(result['run_id'] not in previous, 'CLI reused an existing run')
        results[variant] = result
        print(f"CASE {variant}: PASS (readiness={result['status']} exit={result['exit_code']} config={result['config_actual']} worker={result['worker_state']})", flush=True)
        print('RUN_ID:', result['run_id'], flush=True)
    compare_cases(results)
    require(same(read_cases(checkpoint, root), results), 'Evidence changed during checkpoint')
    require(source_hashes(repo) == sources, 'Source files changed during checkpoint')
    require(subprocess.check_output(['git','rev-parse','HEAD'], cwd=repo, timeout=10) == commit, 'Source commit changed during checkpoint')
    summary = {'schema_version':1, 'scope':'actual_abc_checkpoint_only', 'status':'PASS', 'exit_code':0,
               'release_authorised':False, 'source_commit':commit.decode().strip(), 'runs':results}
    write_private(checkpoint/'summary.json', canonical_json(summary))
    write_private(checkpoint/'checkpoint-checksums.sha256', checkpoint_hashes(checkpoint))
    print('T3_POST_START_FAILURE_COMPLETION: PASS\nT4_STRICT_EVENT_TRANSPORT_ABC: PASS\nDISTINCT_IMAGES_AND_DISKS: PASS\nABC_COMPARABLE_INPUTS: PASS\nM4.11_ACCEPTANCE: PASS', flush=True)
    return checkpoint


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-root', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-local-qnx', action='store_true', help='Opt in to three fresh licensed local QNX boots')
    mode.add_argument('--verify-checkpoint', type=Path, help='Read-only revalidation of a completed checkpoint')
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.verify_checkpoint is not None:
            verify_checkpoint(ROOT, args.work_root, args.verify_checkpoint)
            print('M4.11_CHECKPOINT_REVALIDATION: PASS', flush=True)
        else:
            execute(ROOT, args.work_root)
    except (Exception, KeyboardInterrupt) as exc:
        print(f'M4.11_ACCEPTANCE: ERROR: {exc or type(exc).__name__}', file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

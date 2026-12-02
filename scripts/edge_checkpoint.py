"""M4.12: opt-in edge-case checkpoint; no release gate or publication permission."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import abc_checkpoint as abc
from abc_checkpoint import (CONTRACT, VARIANTS, REFS, COMMON, require, same, digest,
                            _read, _new_stream, verify_prepared, verify_evidence,
                            verify_artifacts, environment_from_preflight, EventIdentity,
                            parse_serial, LOG_CAP, BASE, DISK, _root_fd, write_private,
                            canonical_json)

ROOT = Path(__file__).resolve().parents[1]
CASES = ('delayed', 'missing', 'early-launch')
REASONS = {'delayed': 'IPC_TIMEOUT', 'missing': 'MISSING_SERVICE',
           'early-launch': 'FUNCTIONAL_RESPONSE_OK'}


def source_hashes(repo):
    # Preserve the M4.11 source ledger unchanged; add the new checkpoint and
    # all host test sources so changes to the exercised test layer are visible.
    ledger = abc.source_hashes(repo)
    names = {line.split('  ', 1)[1] for line in ledger.decode().splitlines()}
    names.update(('scripts/edge_checkpoint.py', 'schemas/m4-checkpoint.md'))
    names.update(p.relative_to(repo).as_posix() for p in repo.glob('tests/unit/*.py'))
    return ''.join(f'{digest((repo/n).read_bytes())}  {n}\n' for n in sorted(names)).encode()


def verify_case(root, variant, rc, cli):
    require(variant in CASES, 'Unexpected edge variant')
    status, code = 'FAIL', 1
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
    expected_trace = [('run_begin', None), ('service_launch', 'config')]
    if variant == 'early-launch':
        expected_trace.append(('service_launch', 'worker'))
    if variant != 'missing':
        expected_trace.append(('channel_found', 'config'))
    expected_trace.append(('readiness', 'config'))
    if variant == 'early-launch':
        expected_trace.extend([('channel_found', 'worker'), ('readiness', 'worker')])
    else:
        expected_trace.append(('service_blocked', 'worker'))
    require(trace == expected_trace + [('run_end', None)], 'Unexpected actual edge event sequence')
    require(e['events'][-1]['summary'] == 'FAIL' and e['events'][-1]['cleanup'] == 'COMPLETE', 'Invalid guest terminal')
    require(set(r['services']) == {'config', 'worker'}, 'Unexpected service coverage')
    config, worker = (r['services'][sid] for sid in ('config', 'worker'))
    require(config['expected'] == worker['expected'] == 42 and config['launch_seq'] == 2,
            'Incorrect expected response or config launch')
    blocking = {d['code'] for d in e['diagnostics'] if d['blocking']}
    if variant == 'early-launch':
        require(all((s['state'], s['reason'], s['actual']) == ('PASS', 'FUNCTIONAL_RESPONSE_OK', 42)
                    for s in (config, worker)), 'Early-launch responses must both pass')
        require((config['channel_seq'], config['terminal_seq'], worker['launch_seq'], worker['channel_seq'], worker['terminal_seq']) == (4, 5, 3, 6, 7), 'Incorrect early-launch sequence')
        edge = {'prerequisite_id': 'config', 'service_id': 'worker', 'launch_seq': 3,
                'prerequisite_state_at_launch': 'LAUNCHED', 'prerequisite_terminal_seq': None,
                'source_ref': worker['launch_source'], 'status': 'VIOLATED'}
        require(r['order_violations'] == [edge] and r['observed_edges'] == [edge], 'Missing observed dependency violation')
        require(blocking == {'DEPENDENCY_ORDER_VIOLATION'}, 'Unexpected early-launch diagnostics')
    else:
        channel, terminal = (None, 3) if variant == 'missing' else (3, 4)
        require((config['state'], config['reason'], config['actual'], config['channel_seq'], config['terminal_seq']) ==
                ('FAIL', REASONS[variant], None, channel, terminal), 'Wrong edge fault evidence')
        require((worker['state'], worker['reason'], worker['actual'], worker['launch_seq'], worker['channel_seq'], worker['prerequisite_id'], worker['terminal_seq']) ==
                ('BLOCKED', 'PREREQUISITE_FAILED', None, None, None, 'config', terminal+1), 'Worker not justifiably blocked')
        require(r['order_violations'] == [] and r['observed_edges'] == [], 'Unexpected observed launch')
        require(blocking == {REASONS[variant], 'PREREQUISITE_FAILED'}, 'Unexpected edge diagnostics')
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
            'worker_state': worker['state'], 'config_reason': config['reason'],
            'order_violations': r['order_violations'], 'qemu_pid': c['pid'], 'owned_cleanup': c['cleanup'],
            'disk_identity': [disk.st_dev, disk.st_ino], 'manifest_comparable': {k: m[k] for k in COMMON},
            'config_sha256': m['config_sha256'], 'plan_sha256': m['plan_sha256']}



def compare_cases(abc_runs, edges):
    abc.compare_cases(abc_runs)
    require(set(edges) == set(CASES), 'Incomplete edge checkpoint')
    combined = {**abc_runs, **edges}
    rows = list(combined.values())
    for field in ('run_id', 'workspace', 'preflight_workspace', 'manifest_sha256', 'bound_plan_sha256', 'ifs_sha256', 'disk_identity'):
        require(len({canonical_json(x[field]) for x in rows}) == 6, 'Reused six-run identity: '+field)
    require(all(same(x['manifest_comparable'], rows[0]['manifest_comparable']) for x in rows),
            'Six-run environments or contract differ')
    for field in ('config_sha256', 'plan_sha256'):
        require(len({x[field] for x in rows}) == 5, 'Unexpected six-run mapping: '+field)
    require(all(x['status'] == 'FAIL' and x['exit_code'] == 1 for x in edges.values()), 'Incorrect edge verdicts')


def read_cases(checkpoint, root):
    return {v: verify_case(root, v, int(_read(checkpoint/f'{v}.exit', 32).decode('ascii')),
                           json.loads(_read(checkpoint/f'{v}.json'))) for v in CASES}


def checkpoint_hashes(checkpoint):
    names = ['source-checksums.sha256', 'source-commit.txt', 'summary.json']
    names += [f'{v}.{ext}' for v in CASES for ext in ('json', 'stderr', 'exit')]
    return ''.join(f'{digest(_read(checkpoint/n))}  {n}\n' for n in sorted(names)).encode()


def summary(commit, prior_path, prior, results):
    return {'schema_version': 1, 'scope': 'actual_m4_checkpoint_only', 'status': 'PASS', 'exit_code': 0,
            'release_authorised': False, 'source_commit': commit.strip(),
            'abc_checkpoint': str(prior_path), 'abc_summary_sha256': digest(canonical_json(prior)),
            'abc_runs': prior['runs'], 'edge_runs': results}


def verify_checkpoint(repo, root, prior_path, checkpoint):
    require(checkpoint.parent == root and checkpoint.name.startswith('m4.12-edge.') and
            checkpoint.resolve(strict=True) == checkpoint, 'Invalid edge checkpoint path')
    sources = _read(checkpoint/'source-checksums.sha256')
    require(source_hashes(repo) == sources, 'Source files differ from edge checkpoint')
    prior = abc.verify_checkpoint(repo, root, prior_path)
    results = read_cases(checkpoint, root)
    compare_cases(prior['runs'], results)
    expected = summary(_read(checkpoint/'source-commit.txt', 128).decode('ascii'), prior_path, prior, results)
    require(same(json.loads(_read(checkpoint/'summary.json')), expected), 'Edge summary differs')
    require(_read(checkpoint/'checkpoint-checksums.sha256') == checkpoint_hashes(checkpoint), 'Edge checksum list differs')
    require(source_hashes(repo) == sources, 'Source changed during revalidation')
    return expected


def execute(repo, root, prior_path):
    cli = shutil.which('bootlens')
    require(cli is not None, 'Activate the installed BootLens virtual environment')
    with _root_fd(root, repo):
        prior = abc.verify_checkpoint(repo, root, prior_path)
        checkpoint = Path(tempfile.mkdtemp(prefix='m4.12-edge.', dir=root))
    print('CHECKPOINT_DIR:', checkpoint, flush=True)
    sources = source_hashes(repo)
    write_private(checkpoint/'source-checksums.sha256', sources)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, timeout=10)
    write_private(checkpoint/'source-commit.txt', commit)
    results = {}
    for variant in CASES:
        print('START_VARIANT:', variant, flush=True)
        previous = {p.name for p in (root/'runs').iterdir()} if (root/'runs').exists() else set()
        args = [cli, 'run', '--contract', CONTRACT, '--startup', VARIANTS[variant], '--variant', variant, '--work-root', str(root), '--json']
        # The CLI owns process deadlines. Do not kill it while a QEMU session is alive.
        with _new_stream(checkpoint/f'{variant}.json') as out, _new_stream(checkpoint/f'{variant}.stderr') as err:
            proc = subprocess.run(args, cwd=repo, stdin=subprocess.DEVNULL, stdout=out, stderr=err, check=False, umask=0o077)
        write_private(checkpoint/f'{variant}.exit', f'{proc.returncode}\n'.encode())
        result = verify_case(root, variant, proc.returncode, json.loads(_read(checkpoint/f'{variant}.json')))
        require(result['run_id'] not in previous, 'CLI reused an existing run')
        results[variant] = result
        print(f"CASE {variant}: PASS (readiness=FAIL exit=1 reason={result['config_reason']} worker={result['worker_state']} order_violations={len(result['order_violations'])})", flush=True)
        print('RUN_ID:', result['run_id'], flush=True)
    compare_cases(prior['runs'], results)
    require(same(read_cases(checkpoint, root), results), 'Edge evidence changed during checkpoint')
    require(same(abc.verify_checkpoint(repo, root, prior_path), prior), 'Prior A/B/C evidence changed')
    require(source_hashes(repo) == sources, 'Source files changed during checkpoint')
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, timeout=10) == commit, 'Source commit changed during checkpoint')
    write_private(checkpoint/'summary.json', canonical_json(summary(commit.decode(), prior_path, prior, results)))
    write_private(checkpoint/'checkpoint-checksums.sha256', checkpoint_hashes(checkpoint))
    print('SIX_RUN_COMPARABLE_INPUTS: PASS\nSIX_DISTINCT_IDENTITIES: PASS\nABC_EVIDENCE_UNCHANGED: PASS\nEDGE_CASES_ACCEPTANCE: PASS (3)\nM4.12_ACCEPTANCE: PASS', flush=True)
    return checkpoint


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-root', type=Path, required=True)
    parser.add_argument('--abc-checkpoint', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-local-qnx', action='store_true')
    mode.add_argument('--verify-checkpoint', type=Path)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.verify_checkpoint is not None:
            verify_checkpoint(ROOT, args.work_root, args.abc_checkpoint, args.verify_checkpoint)
            print('M4.12_CHECKPOINT_REVALIDATION: PASS', flush=True)
        else:
            execute(ROOT, args.work_root, args.abc_checkpoint)
    except (Exception, KeyboardInterrupt) as exc:
        print(f'M4.12_ACCEPTANCE: ERROR: {exc or type(exc).__name__}', file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

import json
import subprocess
import sys
from pathlib import Path

import pytest

from bootlens.analysis import analyse
from bootlens.cli import main

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / 'examples/contracts/startup.json'
HEALTHY = (ROOT / 'examples/startup/healthy.sh').read_text()


def setup(root, text=HEALTHY, edit=None):
    contract = json.loads(CONTRACT.read_text())
    if edit:
        edit(contract)
    (root / 'contract.json').write_text(json.dumps(contract))
    (root / 'startup.sh').write_text(text)
    return ['analyse', '--workspace', str(root), '--contract', 'contract.json', '--startup', 'startup.sh']


def invoke(args, capsys):
    rc = main([*args, '--json'])
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert result['exit_code'] == rc
    assert result['evidence_kind'] == 'static_only'
    assert result['release_authorised'] is False
    assert result['runtime_verified'] is False
    assert 'verdict' not in result
    return result, err, out


@pytest.mark.parametrize('name', ['healthy.sh', 'healthy.build'])
def test_healthy_examples(name, capsys):
    report, err, _ = invoke(['analyse', '--workspace', str(ROOT), '--contract', 'examples/contracts/startup.json', '--startup', f'examples/startup/{name}'], capsys)
    assert report['static_status'] == 'OK' and report['exit_code'] == 0
    assert report['graph']['topological_order'] == ['config', 'worker']
    assert all(n['observed_state'] == 'unknown' for n in report['graph']['nodes'])
    assert report['graph']['edges'][0]['observed_order'] == 'unknown'
    assert report['coverage']['unselected_sources'] == 'unanalysed'
    assert len(report['input_manifest_sha256']) == 64
    assert not err


@pytest.mark.parametrize('text,code', [
    (HEALTHY + '\n/proc/boot/bl-config healthy &\n', 'AMBIGUOUS_LAUNCH'),
    (HEALTHY + '\n/bin/unknown &\n', 'UNMATCHED_LAUNCH'),
    ('/proc/boot/bl-worker healthy &\n# bootlens:ready worker\n', 'MISSING_LAUNCH'),
    (HEALTHY + '\n/bin/other $VAR\n', 'UNSUPPORTED_STARTUP'),
    (HEALTHY + '\n# bootlens:ready absent\n', 'UNMAPPED_OPERATION'),
    (HEALTHY + '\n# bootlens:ready config\n', 'AMBIGUOUS_BARRIER'),
])
def test_static_fail(tmp_path, capsys, text, code):
    result, err, _ = invoke(setup(tmp_path, text), capsys)
    assert result['static_status'] == 'FAIL' and result['exit_code'] == 1
    assert any(d['code'] == code and d['blocking'] for d in result['diagnostics'])
    assert code in err


@pytest.mark.parametrize('text,code', [
    (HEALTHY + '\nwaitfor /dev/name 1\n', 'UNMAPPED_OPERATION'),
    (HEALTHY.replace('# bootlens:ready config', '# no barrier'), 'MISSING_BARRIER'),
    ('# bootlens:ready config\n/proc/boot/bl-config healthy &\n/proc/boot/bl-worker healthy &\n# bootlens:ready worker\n', 'INVALID_PLAN'),
])
def test_warnings(tmp_path, capsys, text, code):
    result, err, _ = invoke(setup(tmp_path, text), capsys)
    assert result['static_status'] == 'WARN' and result['exit_code'] == 0
    assert any(d['code'] == code and not d['blocking'] for d in result['diagnostics'])
    assert code in err


def test_late_barrier(tmp_path, capsys):
    text = '/proc/boot/bl-config healthy &\n/proc/boot/bl-worker healthy &\n# bootlens:ready config\n# bootlens:ready worker\n'
    result, err, _ = invoke(setup(tmp_path, text), capsys)
    assert result['static_status'] == 'WARN'
    assert result['graph']['edges'][0]['declared_order'] == 'barrier_after_consumer'
    assert result['graph']['edges'][0]['observed_order'] == 'unknown'
    assert 'observed order unknown' in err
    assert not any(d['code'] == 'DEPENDENCY_ORDER_VIOLATION' for d in result['diagnostics'])


@pytest.mark.parametrize('edit,code,rc', [
    (lambda c: c['services'][0].update(requires=['worker']), 'DEPENDENCY_CYCLE', 1),
    (lambda c: c['services'][1].update(requires=['absent']), 'INVALID_DEPENDENCY', 2),
    (lambda c: c['policy'].update(require_baseline=False), 'INVALID_SCHEMA', 2),
    (lambda c: c.update(schema_version=2), 'UNSUPPORTED_SCHEMA_VERSION', 2),
])
def test_contract_errors(tmp_path, capsys, edit, code, rc):
    result, err, _ = invoke(setup(tmp_path, edit=edit), capsys)
    assert result['exit_code'] == rc
    assert result['graph'] is None and result['coverage'] is None
    assert result['input_manifest'] is None
    assert result['diagnostics'][0]['code'] == code and code in err


@pytest.mark.parametrize('bad', ['missing', 'traversal', 'symlink', 'bad_json', 'duplicate', 'invalid_utf8'])
def test_input_errors(tmp_path, capsys, bad):
    args = setup(tmp_path)
    if bad == 'missing':
        (tmp_path / 'startup.sh').unlink()
    elif bad == 'traversal':
        args[-1] = '../startup.sh'
    elif bad == 'symlink':
        (tmp_path / 'link.sh').symlink_to('startup.sh')
        args[-1] = 'link.sh'
    elif bad == 'bad_json':
        (tmp_path / 'contract.json').write_text('{')
    elif bad == 'duplicate':
        args += ['--startup', 'startup.sh']
    elif bad == 'invalid_utf8':
        (tmp_path / 'startup.sh').write_bytes(b'\xff')
    result, err, _ = invoke(args, capsys)
    assert result['static_status'] == 'ERROR' and result['exit_code'] == 2
    assert result['graph'] is None and err


@pytest.mark.parametrize('args', [['analyse'], ['analyse', '--contract', 'x.json'], ['analyse', '--startup', 'x.sh']])
def test_argument_errors(capsys, args):
    result, err, _ = invoke(args, capsys)
    assert result['exit_code'] == 2
    assert result['diagnostics'][0]['code'] == 'INVALID_ARGUMENTS'
    assert err


def test_repeatable_output(tmp_path, capsys):
    args = setup(tmp_path)
    first, _, raw = invoke(args, capsys)
    second, _, raw2 = invoke(args, capsys)
    assert first == second and raw == raw2
    (tmp_path / 'startup.sh').write_text(HEALTHY + '\n# changed\n')
    third, _, _ = invoke(args, capsys)
    assert third['input_manifest']['contract_sha256'] == first['input_manifest']['contract_sha256']
    assert third['input_manifest']['config_sha256'] != first['input_manifest']['config_sha256']


def test_multiple_selected_files(tmp_path, capsys):
    args = setup(tmp_path, '/proc/boot/bl-worker healthy &\n# bootlens:ready worker\n')
    (tmp_path / 'a.sh').write_text('/proc/boot/bl-config healthy &\n# bootlens:ready config\n')
    first, _, _ = invoke(args + ['--startup', 'a.sh'], capsys)
    second, _, _ = invoke(args[:-1] + ['a.sh', '--startup', 'startup.sh'], capsys)
    assert first == second and first['static_status'] == 'OK'


def test_no_execution(tmp_path, capsys):
    args = setup(tmp_path, HEALTHY + f'\n/bin/touch {tmp_path / "sentinel"}\n')
    result, _, _ = invoke(args, capsys)
    assert result['exit_code'] == 1 and not (tmp_path / 'sentinel').exists()


def test_human_output(tmp_path, capsys):
    args = setup(tmp_path)
    assert main(args) == 0
    out, err = capsys.readouterr()
    assert 'STATIC_STATUS: OK' in out and 'release not authorised' in out
    assert 'config -> worker' in out and not err


def test_provenance(tmp_path, capsys):
    report, _, _ = invoke(setup(tmp_path), capsys)
    records = report['coverage']['records']
    launches = [r for r in records if r['classification'] == 'matched_launch']
    assert [r['mapped_service_id'] for r in launches] == ['config', 'worker']
    assert [r['record']['line_start'] for r in launches] == [3, 5]
    assert all(r['record']['file'] == 'startup.sh' for r in launches)


def test_internal_error(tmp_path, capsys, monkeypatch):
    def fail(*args):
        raise RuntimeError('secret exception detail')
    monkeypatch.setattr('bootlens.cli.analyse', fail)
    report, err, raw = invoke(setup(tmp_path), capsys)
    assert report['exit_code'] == 2 and 'INTERNAL_ERROR' in err
    assert 'secret exception detail' not in raw + err


def test_subprocess_exit(tmp_path):
    args = setup(tmp_path, HEALTHY + '\n/bin/unknown &\n')
    result = subprocess.run([sys.executable, '-m', 'bootlens', *args, '--json'], capture_output=True, text=True, timeout=10)
    assert result.returncode == 1 and json.loads(result.stdout)['exit_code'] == 1


def test_pure_report_json(tmp_path):
    setup(tmp_path)
    result = analyse(tmp_path, 'contract.json', ['startup.sh'])
    assert json.loads(json.dumps(result)) == result

"""Host aggregate tests: simulated subprocesses, never an actual QNX guest."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import test_all as runner


def junit(tests='1', errors='0', failures='0', skipped='0', body='<testcase name="ok"/>'):
    return (f'<testsuites><testsuite tests="{tests}" errors="{errors}" '
            f'failures="{failures}" skipped="{skipped}">{body}</testsuite></testsuites>')


def test_junit_valid(tmp_path):
    file = tmp_path/'results.xml'; file.write_text(junit())
    assert runner.check_junit(file) == 1


@pytest.mark.parametrize('raw', [
    '<testsuites/>', '<x/>', '<testsuites><other/></testsuites>', '<bad',
    junit(tests='0',body=''), junit(tests='2'), junit(tests='no'),
    junit(errors='1'), junit(failures='1'), junit(skipped='1'),
    junit(body='<testcase><failure/></testcase>'),
    junit(body='<testcase><error/></testcase>'),
    junit(body='<testcase><skipped/></testcase>'),
    '<testsuite tests="1"><testcase/></testsuite>',
])
def test_junit_invalid(tmp_path, raw):
    file = tmp_path/'results.xml'; file.write_text(raw)
    with pytest.raises(runner.TestFailure): runner.check_junit(file)


def test_missing_junit(tmp_path):
    with pytest.raises(runner.TestFailure): runner.check_junit(tmp_path/'missing')


def test_isolated_environment(tmp_path, monkeypatch):
    for name in ('QNX_HOST', 'QNX_TARGET', 'BOOTLENS_QSC', 'BOOTLENS_WORK_ROOT',
                 'BOOTLENS_QNX_IP', 'BOOTLENS_SSH_KEY', 'SSH_AUTH_SOCK', 'GH_TOKEN',
                 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS', 'LD_PRELOAD', 'PYTHONSTARTUP'):
        monkeypatch.setenv(name, 'not-inherited')
    monkeypatch.setenv('PATH', '/untrusted/qnx/bin')
    env = runner.host_environment(ROOT, tmp_path)
    assert not set(env) & {'QNX_HOST','QNX_TARGET','BOOTLENS_QSC','BOOTLENS_WORK_ROOT',
                           'BOOTLENS_QNX_IP','BOOTLENS_SSH_KEY','SSH_AUTH_SOCK','GH_TOKEN',
                           'PYTEST_ADDOPTS','PYTEST_PLUGINS','LD_PRELOAD','PYTHONSTARTUP'}
    assert '/untrusted' not in env['PATH']
    assert env['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] == '1'
    assert Path(env['HOME']).stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize('rc', [1, 2, 5, -15])
def test_subprocess_failure(monkeypatch, tmp_path, rc):
    monkeypatch.setattr(runner.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a,rc))
    with pytest.raises(runner.TestFailure, match='exit'):
        runner.checked(['not-run'], cwd=tmp_path, env={}, label='test')


def test_subprocess_success(monkeypatch, tmp_path):
    def fake(argv, **kwargs):
        assert argv == ['test', 'arg']
        assert kwargs['check'] is False and kwargs['capture_output'] is True
        return subprocess.CompletedProcess(argv, 0, stdout='ok\n')
    monkeypatch.setattr(runner.subprocess, 'run', fake)
    assert runner.checked(['test','arg'],cwd=tmp_path,env={},label='test',capture=True)=='ok\n'


@pytest.mark.parametrize('text', ['', 'M3_CHECKPOINT: ERROR\n', 'M3_CHECKPOINT: PASS\nM3_CHECKPOINT: PASS\n',
                                 'M3_CHECKPOINT: PASS (simulated)\n'])
def test_native_marker_rejection(text):
    with pytest.raises(runner.TestFailure): runner.check_native_marker(text)


def test_native_marker_success():
    runner.check_native_marker('progress\nM3_CHECKPOINT: PASS\n')


def test_default_host_only(monkeypatch,capsys):
    called=[]
    def host(root,scratch):
        assert scratch.is_dir();called.append('host')
    monkeypatch.setattr(runner,'run_host',host)
    monkeypatch.setattr(runner,'run_native',lambda *a: pytest.fail('native executed without consent'))
    monkeypatch.setenv('QNX_HOST','present')
    assert runner.main([])==0
    assert called==['host']
    assert 'NATIVE_TESTS: NOT_RUN' in capsys.readouterr().out


@pytest.mark.parametrize('args',[['--guest-ip','192.0.2.1'],['--confirm-local-qnx'],['--work-root','/tmp'],['--ssh-key','/tmp/key']])
def test_require_explicit_native_args(monkeypatch,args):
    monkeypatch.setattr(runner,'run_host',lambda *a: pytest.fail('host executed on invalid arguments'))
    with pytest.raises(SystemExit) as exc: runner.main(args)
    assert exc.value.code==2


def test_native_opt_in(monkeypatch, tmp_path, capsys):
    called=[]
    monkeypatch.setattr(runner,'run_host',lambda *a: called.append('host'))
    def native(root,work,ip,key):
        assert (root,work,ip,key)==(ROOT,tmp_path,'192.0.2.1',tmp_path/'key')
        called.append('native')
    monkeypatch.setattr(runner,'run_native',native)
    assert runner.main(['--confirm-local-qnx','--work-root',str(tmp_path),'--guest-ip','192.0.2.1','--ssh-key',str(tmp_path/'key')])==0
    assert called==['host','native']
    assert 'AGGREGATE_TESTS: PASS' in capsys.readouterr().out


@pytest.mark.parametrize('stage',['host','native'])
def test_aggregate_failure(monkeypatch,tmp_path,capsys,stage):
    def fail(*a): raise runner.TestFailure('unexpected reason or response')
    monkeypatch.setattr(runner,'run_host',fail if stage=='host' else lambda *a: None)
    monkeypatch.setattr(runner,'run_native',fail if stage=='native' else lambda *a: pytest.fail('native should not run'))
    assert runner.main(['--confirm-local-qnx','--work-root',str(tmp_path),'--guest-ip','192.0.2.1','--ssh-key',str(tmp_path/'key')])==2
    out=capsys.readouterr()
    assert 'AGGREGATE_TESTS: PASS' not in out.out
    assert 'AGGREGATE_TESTS: ERROR' in out.err


def test_workflow_is_host_only():
    import yaml
    workflow=yaml.load((ROOT/'.github/workflows/host-ci.yml').read_text(),Loader=yaml.BaseLoader)
    assert set(workflow['on'])=={'push','pull_request'}
    assert workflow['permissions']=={'contents':'read'}
    assert set(workflow['jobs'])=={'host-tests'}
    job=workflow['jobs']['host-tests'];assert job['runs-on']=='ubuntu-24.04'
    steps=job['steps']
    for step in steps:
        if 'uses' in step:
            action,sha=step['uses'].split('@');assert action in {'actions/checkout','actions/setup-python'} and len(sha)==40
        if 'run' in step:
            assert '--confirm-local-qnx' not in step['run'] and 'tee' not in step['run']
    assert steps[0]['with']['persist-credentials']=='false'
    assert steps[-1]['run']=='.venv/bin/python scripts/test_all.py'

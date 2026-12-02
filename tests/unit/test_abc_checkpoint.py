"""Synthetic host-only checkpoint tests; no actual QNX execution or imported evidence."""
import copy
import json
from pathlib import Path
import sys

import pytest

from bootlens.evidence import create_evidence
from bootlens.run_workspace import create_workspace, write_private
from test_evidence import completed
from test_image_builder import context

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import abc_checkpoint as cp


def synthetic_case(context, monkeypatch, variant):
    root = completed(context, monkeypatch, variant)
    v = create_evidence(root)
    e, r = v['evidence'], v['runtime']
    pre = create_workspace(context[1], context[0], purpose='preflight').path
    report = {**context[2], 'workspace': str(pre)}
    write_private(pre/'preflight.json', json.dumps(report).encode())
    cli = {'schema_version':1, 'scope':'own_contract_only', 'status':v['status'],
           'candidate_readiness':v['status'], 'exit_code':v['exit_code'], 'stage':'complete',
           'variant':variant, 'run_id':e['run_id'], 'workspace':str(root),
           'preflight_workspace':str(pre), 'manifest_sha256':e['manifest_sha256'],
           'source_kind':'actual_qnx', 'runtime_verified':True, 'release_authorised':False,
           'diagnostics':e['diagnostics'], 'services':r['services'], 'evidence_refs':cp.REFS.copy()}
    return cli, v['exit_code']


@pytest.mark.parametrize('variant,status,actual,worker,count',[
    ('baseline','PASS',42,'PASS',8), ('faulty','FAIL',41,'BLOCKED',6), ('corrected','PASS',42,'PASS',8)])
def test_case(context,monkeypatch,variant,status,actual,worker,count):
    cli, rc = synthetic_case(context,monkeypatch,variant)
    result = cp.verify_case(context[1],variant,rc,cli)
    assert (result['status'],result['config_actual'],result['worker_state'],result['event_count']) == (status,actual,worker,count)
    assert result['startup_complete_line'] > result['terminal_line']


@pytest.mark.parametrize('field,value',[
    ('status','FAIL'),('candidate_readiness','FAIL'),('exit_code',False),('runtime_verified',False),
    ('release_authorised',True),('source_kind','synthetic_fixture'),('run_id','another'),
    ('evidence_refs',{}),('services',{}),('diagnostics',[]),('stage','capture'),('variant','corrected')])
def test_cli_mismatch(context,monkeypatch,field,value):
    cli,rc=synthetic_case(context,monkeypatch,'baseline')
    cli[field]=value
    with pytest.raises(cp.CheckpointError): cp.verify_case(context[1],'baseline',rc,cli)


@pytest.mark.parametrize('rc',[0,2,True,-15])
def test_faulty_exit_mismatch(context,monkeypatch,rc):
    cli, _=synthetic_case(context,monkeypatch,'faulty')
    with pytest.raises(cp.CheckpointError, match='unexpected CLI exit'): cp.verify_case(context[1],'faulty',rc,cli)


def test_wrong_root(context,monkeypatch):
    cli,rc=synthetic_case(context,monkeypatch,'baseline')
    with pytest.raises(cp.CheckpointError,match='outside'):cp.verify_case(context[1]/'other','baseline',rc,cli)


def test_changed_raw_serial(context,monkeypatch):
    cli,rc=synthetic_case(context,monkeypatch,'baseline')
    with (Path(cli['workspace'])/'serial.log').open('ab') as f:f.write(b'changed\n')
    with pytest.raises(ValueError):cp.verify_case(context[1],'baseline',rc,cli)


def abc():
    return {v: {**{f:f'{f}-{i}' for f in ('run_id','workspace','preflight_workspace','manifest_sha256','bound_plan_sha256','ifs_sha256')},
                'disk_identity':[1,i], 'manifest_comparable':{'contract_sha256':'same','environment':{'sdk':'unknown'}},
                'config_sha256':'faulty' if i==1 else 'healthy', 'plan_sha256':'faulty' if i==1 else 'healthy',
                'status':'FAIL' if i==1 else 'PASS','exit_code':1 if i==1 else 0, 'config_actual':41 if i==1 else 42, 'worker_state':'BLOCKED' if i==1 else 'PASS'} for i,v in enumerate(cp.CASES)}


def test_compare():cp.compare_cases(abc())


@pytest.mark.parametrize('field',['run_id','workspace','preflight_workspace','manifest_sha256','bound_plan_sha256','ifs_sha256','disk_identity'])
def test_duplicate_identity(field):
    rows=abc();rows['corrected'][field]=copy.deepcopy(rows['baseline'][field])
    with pytest.raises(cp.CheckpointError,match='Reused'):cp.compare_cases(rows)


@pytest.mark.parametrize('field',['config_sha256','plan_sha256'])
def test_unrelated_correction(field):
    rows=abc();rows['corrected'][field]='unrelated'
    with pytest.raises(cp.CheckpointError,match='mapping'):cp.compare_cases(rows)


def test_different_metadata():
    rows=abc();rows['faulty']['manifest_comparable']['environment']['sdk']='changed'
    with pytest.raises(cp.CheckpointError,match='environments'):cp.compare_cases(rows)


def test_incomplete():
    rows=abc();del rows['corrected']
    with pytest.raises(cp.CheckpointError,match='Incomplete'):cp.compare_cases(rows)


def test_no_opt_in(tmp_path):
    with pytest.raises(SystemExit) as exc:cp.main(['--work-root',str(tmp_path)])
    assert exc.value.code==2
    assert not list(tmp_path.iterdir())


def mock_execution(tmp_path, monkeypatch, *, fail=None):
    """Simulate only the subprocess boundary and already-tested case verifier."""
    from types import SimpleNamespace
    repo=tmp_path/'repo';repo.mkdir()
    root=tmp_path/'private';root.mkdir(mode=0o700)
    rows=abc();calls=[]
    monkeypatch.setattr(cp.shutil,'which',lambda name:'/test/bootlens')
    monkeypatch.setattr(cp,'source_hashes',lambda repo:b'fixed source ledger\n')
    monkeypatch.setattr(cp.subprocess,'check_output',lambda *a,**kw:b'a'*40+b'\n')
    def run(argv, **kw):
        variant=argv[argv.index('--variant')+1]
        calls.append(variant)
        assert argv==['/test/bootlens','run','--contract',cp.CONTRACT,'--startup',cp.VARIANTS[variant],
                      '--variant',variant,'--work-root',str(root),'--json']
        kw['stdout'].write(json.dumps({'variant':variant}).encode())
        kw['stderr'].write(b'synthetic diagnostic\n')
        return SimpleNamespace(returncode=2 if fail==variant else rows[variant]['exit_code'])
    def verify(root_arg, variant, rc, cli):
        assert root_arg==root and cli=={'variant':variant}
        cp.require(rc==rows[variant]['exit_code'],'simulated unexpected exit')
        return copy.deepcopy(rows[variant])
    monkeypatch.setattr(cp.subprocess,'run',run)
    monkeypatch.setattr(cp,'verify_case',verify)
    return repo,root,calls


def test_execution_loop(tmp_path,monkeypatch):
    repo,root,calls=mock_execution(tmp_path,monkeypatch)
    checkpoint=cp.execute(repo,root)
    assert calls==list(cp.CASES)
    assert cp.verify_checkpoint(repo,root,checkpoint)['runs']==abc()
    assert calls==list(cp.CASES)  # read-only verify did not launch anything
    assert len((checkpoint/'checkpoint-checksums.sha256').read_text().splitlines())==12


@pytest.mark.parametrize('variant',cp.CASES)
def test_failed_execution_retained(tmp_path,monkeypatch,variant):
    repo,root,calls=mock_execution(tmp_path,monkeypatch,fail=variant)
    with pytest.raises(cp.CheckpointError,match='unexpected exit'):cp.execute(repo,root)
    assert calls==list(cp.CASES[:cp.CASES.index(variant)+1])
    checkpoint=next(root.glob('m4.11-abc.*'))
    assert (checkpoint/f'{variant}.exit').read_text()=='2\n'
    assert not (checkpoint/'summary.json').exists()


@pytest.mark.parametrize('file',['summary.json','baseline.stderr','source-checksums.sha256','checkpoint-checksums.sha256'])
def test_checkpoint_mutation(tmp_path,monkeypatch,file):
    repo,root,calls=mock_execution(tmp_path,monkeypatch)
    checkpoint=cp.execute(repo,root)
    with (checkpoint/file).open('ab') as f:f.write(b'changed')
    with pytest.raises((cp.CheckpointError,ValueError)):cp.verify_checkpoint(repo,root,checkpoint)
    assert calls==list(cp.CASES)

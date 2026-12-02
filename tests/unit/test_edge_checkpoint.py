"""Host-only edge acceptance tests; mocked SDK/guest boundaries."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from test_abc_checkpoint import synthetic_case, abc as abc_rows
from test_image_builder import context
from bootlens.evidence import EvidenceError
import edge_checkpoint as edge

@pytest.mark.parametrize('variant,reason,count,worker,violations', [
    ('delayed','IPC_TIMEOUT',6,'BLOCKED',0), ('missing','MISSING_SERVICE',5,'BLOCKED',0),
    ('early-launch','FUNCTIONAL_RESPONSE_OK',8,'PASS',1)])
def test_edge_case(context,monkeypatch,variant,reason,count,worker,violations):
    cli,rc=synthetic_case(context,monkeypatch,variant)
    r=edge.verify_case(context[1],variant,rc,cli)
    assert (r['config_reason'],r['event_count'],r['worker_state'],len(r['order_violations'])) == (reason,count,worker,violations)
    assert r['startup_complete_line'] > r['terminal_line']

@pytest.mark.parametrize('rc',[0,2,-15,True])
def test_unexpected_exit(context,monkeypatch,rc):
    cli,_=synthetic_case(context,monkeypatch,'delayed')
    with pytest.raises(edge.abc.CheckpointError,match='unexpected CLI exit'):
        edge.verify_case(context[1],'delayed',rc,cli)

@pytest.mark.parametrize('field,value',[('status','PASS'),('release_authorised',True),('runtime_verified',False),('services',{}),('diagnostics',[]),('source_kind','synthetic_fixture')])
def test_cli_mismatch(context,monkeypatch,field,value):
    cli,rc=synthetic_case(context,monkeypatch,'early-launch');cli[field]=value
    with pytest.raises(edge.abc.CheckpointError,match='CLI report'):
        edge.verify_case(context[1],'early-launch',rc,cli)

def test_wrong_variant(context,monkeypatch):
    cli,rc=synthetic_case(context,monkeypatch,'delayed')
    with pytest.raises(edge.abc.CheckpointError,match='variant identity'):
        edge.verify_case(context[1],'missing',rc,cli)

@pytest.mark.parametrize('file',['serial.log','evidence.json','runtime/disk.raw'])
def test_corruption(context,monkeypatch,file):
    cli,rc=synthetic_case(context,monkeypatch,'missing')
    with (Path(cli['workspace'])/file).open('ab') as f:f.write(b'changed')
    with pytest.raises(EvidenceError):edge.verify_case(context[1],'missing',rc,cli)

def rows():
    a=abc_rows();b={}
    for i,v in enumerate(edge.CASES,3):
        b[v]={**{f:f'{f}-{i}' for f in ('run_id','workspace','preflight_workspace','manifest_sha256','bound_plan_sha256','ifs_sha256')},
              'disk_identity':[1,i], 'manifest_comparable':copy.deepcopy(a['baseline']['manifest_comparable']),
              'config_sha256':v,'plan_sha256':v,'status':'FAIL','exit_code':1,
              'config_reason':edge.REASONS[v],'worker_state':'PASS' if v=='early-launch' else 'BLOCKED',
              'order_violations':[{}] if v=='early-launch' else []}
    return a,b

def test_compare():edge.compare_cases(*rows())

@pytest.mark.parametrize('field',['run_id','workspace','preflight_workspace','manifest_sha256','bound_plan_sha256','ifs_sha256','disk_identity','config_sha256','plan_sha256'])
def test_cross_checkpoint_reuse(field):
    a,b=rows();b['missing'][field]=copy.deepcopy(a['baseline'][field])
    with pytest.raises(edge.abc.CheckpointError):edge.compare_cases(a,b)

def test_different_environment():
    a,b=rows();b['missing']['manifest_comparable']['environment']['sdk']='other'
    with pytest.raises(edge.abc.CheckpointError,match='environments'):edge.compare_cases(a,b)

def test_missing_case():
    a,b=rows();del b['missing']
    with pytest.raises(edge.abc.CheckpointError,match='Incomplete'):edge.compare_cases(a,b)

def mock_execution(tmp_path,monkeypatch,fail=None):
    repo=tmp_path/'repo';repo.mkdir();root=tmp_path/'private';root.mkdir(mode=0o700)
    prior=root/'m4.11-abc.test';prior.mkdir(mode=0o700)
    a,b=rows();calls=[]
    monkeypatch.setattr(edge.abc,'verify_checkpoint',lambda *args:{'runs':copy.deepcopy(a)})
    monkeypatch.setattr(edge,'source_hashes',lambda repo:b'source ledger\n')
    monkeypatch.setattr(edge.shutil,'which',lambda name:'/test/bootlens')
    monkeypatch.setattr(edge.subprocess,'check_output',lambda *args,**kw:b'a'*40+b'\n')
    def run(argv,**kw):
        v=argv[argv.index('--variant')+1];calls.append(v)
        assert argv==['/test/bootlens','run','--contract',edge.CONTRACT,'--startup',edge.VARIANTS[v],'--variant',v,'--work-root',str(root),'--json']
        kw['stdout'].write(json.dumps({'variant':v}).encode());kw['stderr'].write(b'synthetic\n')
        return SimpleNamespace(returncode=2 if v==fail else 1)
    def verify(root_arg,v,rc,cli):
        assert root_arg==root and cli=={'variant':v}
        edge.require(rc==1,'unexpected exit')
        return copy.deepcopy(b[v])
    monkeypatch.setattr(edge.subprocess,'run',run);monkeypatch.setattr(edge,'verify_case',verify)
    return repo,root,prior,calls

def test_execute_and_read_only(tmp_path,monkeypatch):
    repo,root,prior,calls=mock_execution(tmp_path,monkeypatch)
    checkpoint=edge.execute(repo,root,prior)
    assert calls==list(edge.CASES)
    assert edge.verify_checkpoint(repo,root,prior,checkpoint)['edge_runs']==rows()[1]
    assert calls==list(edge.CASES)
    assert len((checkpoint/'checkpoint-checksums.sha256').read_text().splitlines())==12

@pytest.mark.parametrize('variant',edge.CASES)
def test_failure_retained(tmp_path,monkeypatch,variant):
    repo,root,prior,calls=mock_execution(tmp_path,monkeypatch,variant)
    with pytest.raises(edge.abc.CheckpointError,match='unexpected exit'):edge.execute(repo,root,prior)
    assert calls==list(edge.CASES[:edge.CASES.index(variant)+1])
    checkpoint=next(root.glob('m4.12-edge.*'))
    assert (checkpoint/f'{variant}.exit').read_text()=='2\n'
    assert not (checkpoint/'summary.json').exists()

@pytest.mark.parametrize('file',['summary.json','delayed.stderr','source-checksums.sha256','checkpoint-checksums.sha256'])
def test_changed_checkpoint(tmp_path,monkeypatch,file):
    repo,root,prior,calls=mock_execution(tmp_path,monkeypatch)
    checkpoint=edge.execute(repo,root,prior)
    with (checkpoint/file).open('ab') as f:f.write(b'changed')
    with pytest.raises((edge.abc.CheckpointError,ValueError)):edge.verify_checkpoint(repo,root,prior,checkpoint)
    assert calls==list(edge.CASES)

def test_no_consent(tmp_path):
    with pytest.raises(SystemExit) as exc:edge.main(['--work-root',str(tmp_path),'--abc-checkpoint',str(tmp_path/'prior')])
    assert exc.value.code==2
    assert not list(tmp_path.iterdir())

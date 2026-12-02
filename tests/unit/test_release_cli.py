"""M5.4: host-only simulated evidence and real subprocess exit propagation."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator

from bootlens.cli import main
from bootlens import release_cli as rc
from bootlens.gate import gate
from bootlens.compare import compare
from bootlens.workspace import canonical_json
from test_compare import make
from test_sdk_qualification import known, context

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT/'schemas/gate-v1.schema.json').read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)
MISSING = '00000000-0000-0000-0000-000000000001'


def args(command, a, b):
    return [command, '--baseline', a.name, '--candidate', b.name,
            '--work-root', str(a.parent.parent), '--json']


def result(capsys, code):
    out, err = capsys.readouterr()
    obj = json.loads(out)
    assert obj['exit_code'] == code and err.startswith('bootlens:')
    return obj


@pytest.mark.parametrize('variant,verdict,code',[('corrected','PASS',0),('faulty','FAIL',1),('delayed','FAIL',1),('missing','FAIL',1),('early-launch','FAIL',1)])
def test_gate_cli(make,capsys,variant,verdict,code):
    a,b=make('baseline'),make(variant)
    before={p:p.read_bytes() for p in b.rglob('*') if p.is_file()}
    assert main(args('gate',a,b))==code
    r=result(capsys,code);VALIDATOR.validate(r)
    assert r==gate(a,b) and r['verdict']==verdict
    assert r['release_authorised'] is (code==0)
    f=b/rc.GATE
    assert f.read_bytes()==canonical_json(r)
    assert f.stat().st_mode & 0o777==0o600 and f.stat().st_nlink==1
    assert all(p.read_bytes()==data for p,data in before.items())
    assert not (a/rc.GATE).exists()
    inode=f.stat().st_ino
    assert main(args('gate',a,b))==code
    assert result(capsys,code)==r and f.stat().st_ino==inode
    assert not list(b.glob('.gate-*.tmp'))


@pytest.mark.parametrize('variant',['faulty','corrected'])
def test_compare_cli(make,capsys,variant):
    a,b=make('baseline'),make(variant)
    assert main(args('compare',a,b))==0
    r=result(capsys,0)
    assert r==compare(a,b) and not r['release_authorised']
    assert not (a/rc.GATE).exists() and not (b/rc.GATE).exists()


def test_qualify_cli(make,capsys):
    a=make('baseline')
    assert main(['qualify','--baseline',a.name,'--work-root',str(a.parent.parent),'--json'])==0
    assert result(capsys,0)['qualification']=='QUALIFIED'
    assert not (a/rc.GATE).exists()


@pytest.mark.parametrize('command',['gate','compare'])
@pytest.mark.parametrize('bad',['../x','/tmp/'+MISSING,MISSING.upper()+'A','', 'not-a-uuid'])
def test_bad_id(tmp_path,capsys,command,bad):
    root=tmp_path/'private';root.mkdir(mode=0o700)
    assert main([command,'--baseline',bad,'--candidate',MISSING,'--work-root',str(root),'--json'])==2
    r=result(capsys,2)
    assert not r['release_authorised'] and r['baseline_run_id'] is None
    if command=='gate':VALIDATOR.validate(r)
    assert list(root.iterdir())==[]


@pytest.mark.parametrize('extra',[['--unknown'],['--candidate',MISSING],['--baseline',MISSING],['--work-root','/tmp'],['--cand',MISSING]])
def test_argument_error(tmp_path,capsys,extra):
    a=tmp_path/MISSING;b=tmp_path/'00000000-0000-0000-0000-000000000002'
    assert main([*args('gate',a,b),*extra])==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert r['reasons'][0]['code']=='INVALID_INPUT'


def test_missing_baseline_replaces_then_recovers(make,capsys):
    a,b=make('baseline'),make('faulty')
    assert main(args('gate',a,b))==1;result(capsys,1)
    assert main(['gate','--candidate',b.name,'--work-root',str(b.parent.parent),'--json'])==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert {'BASELINE_REQUIRED','INVALID_RESPONSE'} <= {d['code'] for d in r['reasons']}
    assert (b/rc.GATE).read_bytes()==canonical_json(r)
    assert main(args('gate',a,b))==1;result(capsys,1)
    assert json.loads((b/rc.GATE).read_bytes())['verdict']=='FAIL'


def test_changed_evidence_replaces_pass(make,capsys):
    a,b=make('baseline'),make('corrected')
    assert main(args('gate',a,b))==0;result(capsys,0)
    with (b/'serial.log').open('ab') as f:f.write(b'changed')
    assert main(args('gate',a,b))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert (b/rc.GATE).read_bytes()==canonical_json(r)
    assert not r['release_authorised']


@pytest.mark.parametrize('kind',['symlink','hardlink','other_candidate','noncanonical','permissions','directory'])
def test_existing_record_rejection(make,capsys,tmp_path,kind):
    a,b=make('baseline'),make('corrected');f=b/rc.GATE
    data=canonical_json(gate(a,b))
    other=tmp_path/'external';other.write_bytes(data);other.chmod(0o600)
    if kind=='symlink':f.symlink_to(other)
    elif kind=='hardlink':os.link(other,f)
    elif kind=='directory':f.mkdir()
    elif kind=='other_candidate':
        r=json.loads(data);r['candidate_run_id']=a.name;f.write_bytes(canonical_json(r));f.chmod(0o600)
    else:
        f.write_bytes(data+(b'\n' if kind=='noncanonical' else b''));f.chmod(0o644 if kind=='permissions' else 0o600)
    before=f.read_bytes() if f.is_file() else None
    assert main(args('gate',a,b))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not r['release_authorised'] and other.read_bytes()==data
    if before is not None:assert f.read_bytes()==before
    assert not list(b.glob('.gate-*.tmp'))


def test_publication_failure(make,capsys,monkeypatch):
    a,b=make('baseline'),make('corrected')
    def fail(*args,**kwargs):raise OSError('injected replace failure')
    monkeypatch.setattr(rc.os,'replace',fail)
    assert main(args('gate',a,b))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not r['release_authorised'] and not (b/rc.GATE).exists()
    assert not list(b.glob('.gate-*.tmp'))


def test_self_no_write(make,capsys):
    a=make('baseline');assert main(args('gate',a,a))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not (a/rc.GATE).exists()


def test_missing_candidate_no_write(make,capsys):
    a=make('baseline');b=a.parent/MISSING
    assert main(args('gate',a,b))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not b.exists() and not (a/rc.GATE).exists()


def test_root_symlink(make,capsys,tmp_path):
    a,b=make('baseline'),make('corrected');link=tmp_path/'alias';link.symlink_to(a.parent.parent)
    argv=args('gate',a,b);argv[argv.index('--work-root')+1]=str(link)
    assert main(argv)==2;VALIDATOR.validate(result(capsys,2));assert not (b/rc.GATE).exists()


@pytest.mark.parametrize('variant,code',[('faulty',1),('corrected',0)])
def test_real_subprocess(make,variant,code):
    a,b=make('baseline'),make(variant)
    env=dict(os.environ,PYTHONPATH=str(ROOT/'src'),BOOTLENS_WORK_ROOT=str(a.parent.parent))
    p=subprocess.run([sys.executable,'-m','bootlens','gate','--baseline',a.name,'--candidate',b.name,'--json'],cwd=ROOT,env=env,capture_output=True,timeout=20)
    r=json.loads(p.stdout);VALIDATOR.validate(r)
    assert p.returncode==r['exit_code']==code and p.stderr.startswith(b'bootlens:')
    assert (b/rc.GATE).read_bytes()==canonical_json(r)


def test_human_output(make,capsys):
    a,b=make('baseline'),make('corrected')
    assert main(args('gate',a,b)[:-1])==0
    out,err=capsys.readouterr();assert 'GATE_VERDICT: PASS' in out and 'RELEASE_AUTHORISED: true' in out and 'FUNCTIONAL_RESPONSE_OK' in err


def test_real_subprocess_error(make):
    a,b=make('baseline'),make('faulty')
    env=dict(os.environ,PYTHONPATH=str(ROOT/'src'),BOOTLENS_WORK_ROOT=str(a.parent.parent))
    p=subprocess.run([sys.executable,'-m','bootlens','gate','--candidate',b.name,'--json'],cwd=ROOT,env=env,capture_output=True,timeout=20)
    r=json.loads(p.stdout);VALIDATOR.validate(r)
    assert p.returncode==r['exit_code']==2
    assert {'BASELINE_REQUIRED','INVALID_RESPONSE'} <= {d['code'] for d in r['reasons']}
    assert (b/rc.GATE).read_bytes()==canonical_json(r)


def test_compare_argument_error(capsys):
    assert main(['compare','--json'])==2
    r=result(capsys,2);assert r['status']=='ERROR' and not r['release_authorised']


def test_existing_pass_publication_failure(make,capsys,monkeypatch):
    a,b=make('baseline'),make('corrected')
    assert main(args('gate',a,b))==0;result(capsys,0)
    f=b/rc.GATE;before=f.read_bytes()
    def fail(*args,**kwargs):raise OSError('injected failure')
    monkeypatch.setattr(rc.os,'replace',fail)
    assert main(['gate','--candidate',b.name,'--work-root',str(b.parent.parent),'--json'])==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not r['release_authorised'] and f.read_bytes()==before
    assert not list(b.glob('.gate-*.tmp'))


def test_concurrent_writer_refusal(make,capsys):
    import fcntl
    a,b=make('baseline'),make('corrected')
    fd=os.open(b,os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert main(args('gate',a,b))==2
        r=result(capsys,2);VALIDATOR.validate(r)
        assert not (b/rc.GATE).exists()
    finally:os.close(fd)


def test_invalid_manifest_preserves_record(make,capsys):
    a,b=make('baseline'),make('corrected')
    assert main(args('gate',a,b))==0;result(capsys,0)
    f=b/rc.GATE;before=f.read_bytes()
    with (b/'manifest.json').open('ab') as stream:stream.write(b'changed')
    assert main(args('gate',a,b))==2
    r=result(capsys,2);VALIDATOR.validate(r)
    assert not r['release_authorised'] and f.read_bytes()==before

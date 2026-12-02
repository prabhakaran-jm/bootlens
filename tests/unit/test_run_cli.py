"""CLI tests with simulated SDK and guest transport, never actual QNX evidence."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from bootlens import run_workflow as w, image_builder as ib, vm_runner as vr
from bootlens.cli import main
from bootlens.build_manifest import verify_prepared, VARIANTS, CONTRACT
from bootlens.evidence import verify_evidence, EvidenceError
from bootlens.run_workspace import write_private
from test_image_builder import context, fake_sdk
from test_artifacts import descriptor, qemu
from test_runtime_validation import raw, records


def args(variant='baseline'):
    return ['run','--contract',CONTRACT,'--startup',VARIANTS[variant],'--variant',variant,'--json']


def output(capsys, argv, code):
    assert main(argv)==code
    out, err=capsys.readouterr()
    assert len(out.splitlines())==1
    result=json.loads(out)
    assert result['exit_code']==code and result['release_authorised'] is False
    return result,err


@pytest.fixture
def local(context,monkeypatch):
    repo,root,report,env=context
    monkeypatch.chdir(repo)
    monkeypatch.setenv('BOOTLENS_WORK_ROOT',str(root))
    for key,value in env.items(): monkeypatch.setenv(key,value)
    report['workspace']=str(root/'preflight'/'test')
    monkeypatch.setattr(w,'preflight',lambda r,p: report)
    return context


def simulate(monkeypatch, *, outcome='completed', malformed=False):
    calls=fake_sdk(monkeypatch)
    original=ib._command
    def tool(argv,cwd,env,log,timeout):
        original(argv,cwd,env,log,timeout)
        if Path(argv[0]).name=='mkqnximage':
            (cwd/'output/disk-qemu.vmdk').write_bytes(descriptor(cwd.parent))
            (cwd/'output/disk-qemu').write_bytes(b'A'*512+b'\0'*512)
    monkeypatch.setattr(ib,'_command',tool)
    disk_calls=qemu(monkeypatch)
    def capture(argv,cwd,env,out,err,**kw):
        p=verify_prepared(cwd)
        assert argv[argv.index('-nic')+1]=='none'
        assert kw['identity']['run_id']==p.workspace.run_id
        launched=outcome!='launch_error'
        serial=raw(p,records(p,p.manifest['variant'])) if launched else b''
        if malformed: serial=serial.replace(b'"seq":2',b'"seq":9',1)
        diagnostic=b'synthetic diagnostics\n' if launched else b''
        write_private(out,serial);write_private(err,diagnostic)
        return dict(outcome=outcome,cleanup='COMPLETE' if launched else 'NOT_STARTED',
                    returncode=0 if launched else None,pid=100 if launched else None,
                    launched=launched,intentional_stop=outcome=='completed',term_sent=launched,
                    kill_sent=False,reaped=launched,pipes_closed=launched,group_empty=launched,
                    serial_bytes=len(serial),diagnostic_bytes=len(diagnostic),terminal_count=int(launched),
                    completion_count=int(launched),error=None if outcome=='completed' else 'synthetic error',
                    cleanup_error=None,elapsed_seconds=0.1)
    monkeypatch.setattr(vr,'capture',capture)
    return calls,disk_calls


@pytest.mark.parametrize('variant,code',[(v,0 if v in ('baseline','corrected') else 1) for v in VARIANTS])
def test_full_workflow(local,monkeypatch,capsys,variant,code):
    calls,disks=simulate(monkeypatch)
    result,_=output(capsys,args(variant),code)
    assert result['candidate_readiness']==('PASS' if code==0 else 'FAIL')
    assert result['runtime_verified'] is True and result['stage']=='complete'
    path=Path(result['workspace'])
    assert path.parent==local[1]/'runs' and path.name==result['run_id']
    actual=verify_evidence(path)
    assert actual['status']==result['status']
    assert len(calls)==7 and len(disks)==2
    assert all((path/ref).is_file() for ref in result['evidence_refs'].values())
    assert result['source_kind']=='actual_qnx'  # simulated trusted boundary only
    assert not (path/'gate.json').exists()


def test_fresh_repeated_runs(local,monkeypatch,capsys):
    simulate(monkeypatch)
    a,_=output(capsys,args(),0)
    b,_=output(capsys,args(),0)
    assert a['run_id']!=b['run_id'] and a['manifest_sha256']!=b['manifest_sha256']
    assert verify_evidence(Path(a['workspace']))['status']=='PASS'


@pytest.mark.parametrize('outcome',['timeout','interrupted','overflow','launch_error'])
def test_capture_failure(local,monkeypatch,capsys,outcome):
    simulate(monkeypatch,outcome=outcome)
    result,_=output(capsys,args(),2)
    assert result['candidate_readiness']=='ERROR' and not result['runtime_verified']
    assert result['evidence_refs'] and result['stage']=='evidence'
    assert verify_evidence(Path(result['workspace']))['status']=='ERROR'


def test_malformed_guest(local,monkeypatch,capsys):
    simulate(monkeypatch,malformed=True)
    result,_=output(capsys,args(),2)
    assert not result['runtime_verified']


@pytest.mark.parametrize('index,value',[(2,'/tmp/contract.json'),(2,'examples/contracts/other.json'),(4,VARIANTS['faulty']),(4,'../healthy.sh'),(6,'unregistered')])
def test_invalid_selection_before_preflight(local,monkeypatch,capsys,index,value):
    def forbidden(*a,**k): pytest.fail('Preflight must not run')
    monkeypatch.setattr(w,'preflight',forbidden)
    argv=args();argv[index]=value
    result,_=output(capsys,argv,2)
    assert result['run_id'] is None and result['stage']=='arguments'


def test_preflight_json(local,capsys):
    result,_=output(capsys,['preflight','--json'],0)
    assert result['scope']=='host_preflight_only' and not result['runtime_verified']
    assert result['checks']==local[2]['checks']


def test_preflight_human(local,capsys):
    assert main(['preflight'])==0
    out,_=capsys.readouterr()
    assert 'PREFLIGHT_STATUS: PASS' in out and 'RELEASE_AUTHORISED: false' in out


def test_run_human(local,monkeypatch,capsys):
    simulate(monkeypatch)
    assert main(args('faulty')[:-1])==1
    out,err=capsys.readouterr()
    assert 'CANDIDATE_READINESS: FAIL' in out and 'RELEASE_AUTHORISED: false' in out
    assert 'INVALID_RESPONSE' in err


def test_failed_preflight_stops(local,monkeypatch,capsys):
    report={'status':'ERROR','exit_code':2,'scope':'host_preflight_only','workspace':None,
            'release_authorised':False,'runtime_verified':False,'checks':[{'check':'QNX_HOST','status':'ERROR','code':'RUNNER_ERROR','message':'Missing SDK'}]}
    monkeypatch.setattr(w,'preflight',lambda *a:report)
    monkeypatch.setattr(w,'prepare_run',lambda *a,**k:pytest.fail('must stop'))
    pre,_=output(capsys,['preflight','--json'],2)
    run,err=output(capsys,args(),2)
    assert pre==report and run['stage']=='preflight' and run['workspace'] is None
    assert 'Missing SDK' in err


@pytest.mark.parametrize('field,value',[('status','PASS'),('release_authorised',True),('checks',[])])
def test_invalid_preflight_result(local,monkeypatch,capsys,field,value):
    report=dict(local[2]);report[field]=value
    if field=='status':report['exit_code']=2
    monkeypatch.setattr(w,'preflight',lambda *a:report)
    result,_=output(capsys,['preflight','--json'],2)
    assert not result['runtime_verified']


@pytest.mark.parametrize('stage,attribute,exception',[
    ('prepare','prepare_run',w.ManifestError('invalid fixture')),
    ('build','build_image',w.BuildError('compile failed')),
    ('artifacts','prepare_artifacts',w.ArtifactError('disk mismatch')),
    ('capture','run_vm',w.RunnerError('launch failed')),
    ('capture','run_vm',KeyboardInterrupt()),
    ('evidence','create_evidence',EvidenceError('INCOMPLETE_EVIDENCE','missing serial')),
    ('evidence','verify_evidence',RuntimeError('unexpected fault')),
])
def test_stage_error(local,monkeypatch,capsys,stage,attribute,exception):
    simulate(monkeypatch)
    def fail(*a,**k):raise exception
    monkeypatch.setattr(w,attribute,fail)
    result,_=output(capsys,args(),2)
    assert result['stage']==stage and not result['runtime_verified']
    assert result['evidence_refs']=={}
    if stage=='prepare':assert result['workspace'] is None
    else:assert Path(result['workspace']).is_dir()


def test_work_root_precedence(local,monkeypatch,capsys):
    seen=[]
    def pre(repo,root):seen.append(root);return local[2]
    monkeypatch.setattr(w,'preflight',pre)
    output(capsys,['preflight','--json'],0)
    explicit=local[1].parent/'other'
    output(capsys,['preflight','--work-root',str(explicit),'--json'],0)
    monkeypatch.delenv('BOOTLENS_WORK_ROOT')
    output(capsys,['preflight','--json'],0)
    assert seen==[local[1],explicit,Path.home()/'bootlens-local']


def test_empty_root(local,monkeypatch,capsys):
    monkeypatch.setenv('BOOTLENS_WORK_ROOT','')
    result,_=output(capsys,['preflight','--json'],2)
    assert result['checks'][0]['code']=='INVALID_PATH'


@pytest.mark.parametrize('argv',[['preflight','--json','--unsupported'],['run','--json'],args()+['--actual'],args()+['--run-id','old'],args()+['--command','/bin/true']])
def test_invalid_json_args(capsys,argv):
    result,_=output(capsys,argv,2)
    assert not result['runtime_verified']


def test_module_invalid_json():
    result=subprocess.run([sys.executable,'-m','bootlens','run','--json'],capture_output=True,text=True,timeout=10)
    assert result.returncode==2 and json.loads(result.stdout)['exit_code']==2

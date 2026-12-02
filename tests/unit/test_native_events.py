import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import jsonschema
import pytest
from bootlens.execution_plan import build_plan, ExecutionPlan
from bootlens.run_plan import bind_run_plan
from bootlens.workspace import snapshot_inputs

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('native_events', ROOT/'scripts/native_events.py')
assert spec and spec.loader
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

@pytest.fixture(scope='module')
def built(tmp_path_factory):
    p=tmp_path_factory.mktemp('producer')
    cc=shutil.which('cc')
    assert cc, 'C compiler required for controlled producer tests'
    flags=[cc,'-std=c11','-Wall','-Wextra','-Werror','-Wpedantic','-Wconversion','-Wsign-conversion','-I','native']
    for name,backend in [('mock','tests/native/test_plan_mock.c'),('local','native/supervisor.c')]:
        subprocess.run(flags+['-DBL_LOCAL_TEST','native/event_main.c','native/plan.c',backend,'-o',str(p/name)],cwd=ROOT,check=True)
    subprocess.run(flags+['native/event_main.c','native/plan.c','native/supervisor.c','-o',str(p/'production')],cwd=ROOT,check=True)
    subprocess.run(flags+['tests/native/test_event_peer.c','-o',str(p/'peer')],cwd=ROOT,check=True)
    h.generate(p/'inputs')
    return p


def ident(built,name): return json.loads((built/'inputs'/f'{name}.identity.json').read_bytes())
def wire(built,name): return (built/'inputs'/f'{name}.run').read_bytes()

def execute(built,tmp_path,name,backend='mock',data=None):
    (tmp_path/'input.run').write_bytes(wire(built,name) if data is None else data)
    if backend=='local':
        for n in ('bl-config','bl-worker','bl-probe'): shutil.copy2(built/'peer',tmp_path/n)
        if name in ('inject','force'): (tmp_path/name).touch()
    return subprocess.run([str(built/backend),'input.run'],cwd=tmp_path,capture_output=True,timeout=20)

@pytest.mark.parametrize('name',h.CASES)
def test_controlled_producer(built,tmp_path,name):
    r=execute(built,tmp_path,name,'local' if name in ('inject','force') else 'mock')
    h.check_case(name,ident(built,name),r.stdout,r.returncode)
    assert not r.stderr

@pytest.mark.parametrize('change',[lambda b:b.replace(b'BLRUN/1',b'BLRUN/2',1),lambda b:b.replace(b'BLRUN/1 ',b'BLRUN/1  ',1),lambda b:b[:10],lambda b:b[:8]+b'X'+b[9:],lambda b:b[:45]+b'G'+b[46:],lambda b:b[:239]+b'\r\n'+b[240:],lambda b:b[:239]+b'\x00'+b[240:]])
def test_invalid_identity_no_records(built,tmp_path,change):
    r=execute(built,tmp_path,'healthy',data=change(wire(built,'healthy')))
    assert r.returncode==2 and r.stdout==b''

@pytest.mark.parametrize('suffix',[b'',b'BLPLAN/2 15000 2 4\n',b'x'*2000,b'\x00\n'])
def test_invalid_body_bound_error(built,tmp_path,suffix):
    base=wire(built,'healthy').split(b'\n',1)[0]+b'\n'
    r=execute(built,tmp_path,'healthy',data=base+suffix)
    h.check_case('invalid-plan',ident(built,'healthy'),r.stdout,r.returncode)

def test_spawn_failure(built,tmp_path):
    (tmp_path/'input.run').write_bytes(wire(built,'healthy'))
    r=subprocess.run([str(built/'local'),'input.run'],cwd=tmp_path,capture_output=True,timeout=10)
    assert r.returncode==2
    rows=[json.loads(x[11:]) for x in r.stdout.splitlines()]
    assert [x['kind'] for x in rows]==['run_begin','run_error','run_end']
    assert rows[1]['reason']=='LAUNCH_ERROR' and rows[1]['service_id']=='config'
    assert rows[-1]['summary']=='ERROR' and rows[-1]['cleanup']=='COMPLETE'

def test_production_refuses_test_arguments(built):
    r=subprocess.run([str(built/'production'),'input.run'],capture_output=True,timeout=5)
    assert r.returncode==2 and not r.stdout

@pytest.mark.parametrize('bad',['uppercase','short','newline','extra','notstr'])
def test_binding_invalid_identity(bad):
    p=build_plan(snapshot_inputs(ROOT,'examples/contracts/startup.json',['examples/startup/healthy.sh']))
    u='00000000-0000-4000-8000-000000000001'; d='a'*64
    if bad=='uppercase': d=d.upper()
    if bad=='short': u=u[:-1]
    if bad=='newline': d+='\n'
    if bad=='extra': u+='x'
    if bad=='notstr': d=None
    with pytest.raises(ValueError): bind_run_plan(p,u,d)

def test_binding_tamper():
    p=build_plan(snapshot_inputs(ROOT,'examples/contracts/startup.json',['examples/startup/healthy.sh']))
    with pytest.raises(ValueError): bind_run_plan(ExecutionPlan(p.wire+b'x',p.manifest_bytes),'00000000-0000-4000-8000-000000000001','a'*64)

def test_shared_frozen_positive_fixtures(built):
    fixtures=json.loads((ROOT/'tests/fixtures/synthetic/protocol-v1/events.json').read_bytes())
    emitted=[]
    for name in h.CASES:
        rows,_=h.expected(name,ident(built,name));emitted.extend(rows)
    # Match all payload variants except LAUNCH_ERROR, separately exercised above.
    def payload(x): return {k:v for k,v in x.items() if k not in ('v','run_id','seq','manifest_sha256','contract_sha256','config_sha256')}
    for event in fixtures['valid_events']:
        if event.get('reason')=='LAUNCH_ERROR': continue
        assert payload(event) in [payload(x) for x in emitted]

@pytest.mark.parametrize('mutation',['duplicate','extra','late','identity','seq','falsepass','bool','float','missing','nonprefix'])
def test_oracle_rejects_bad_records(built,mutation):
    i=ident(built,'healthy');rows,rc=h.expected('healthy',i)
    if mutation=='extra': rows[1]['extra']=0
    if mutation=='late': rows.append(rows[1])
    if mutation=='identity': rows[1]['run_id']='00000000-0000-4000-8000-000000000001'
    if mutation=='seq': rows[1]['seq']=3
    if mutation=='falsepass': rows[3]['actual']=41
    if mutation=='bool': rows[0]['v']=True
    if mutation=='float': rows[0]['v']=1.0
    if mutation=='missing': rows.pop()
    raw=b''.join(b'BOOTLENS/1 '+json.dumps(x).encode()+b'\n' for x in rows)
    if mutation=='duplicate': raw=raw.replace(b'"v": 1',b'"v": 1, "v": 1',1)
    if mutation=='nonprefix': raw=b'child stdout\n'+raw
    with pytest.raises((ValueError,jsonschema.ValidationError)): h.check_case('healthy',i,raw,rc)

def test_collection(built,tmp_path):
    lines=[]
    for name in h.CASES:
        native=name not in ('inject','force')
        if native: lines.extend([b'ABSENCE_OK\n']*2)
        lines.append(f'EVENT_BEGIN {name}\n'.encode());rows,rc=h.expected(name,ident(built,name))
        lines.extend(b'BOOTLENS/1 '+json.dumps(x).encode()+b'\n' for x in rows)
        lines.append(f'EVENT_END {name} {rc}\n'.encode())
        if native: lines.extend([b'ABSENCE_OK\n']*2)
    lines.append(b'EVENT_COLLECTION: COMPLETE\n'); log=tmp_path/'collection.log';log.write_bytes(b''.join(lines))
    h.check_collection(built/'inputs',log)
    log.write_bytes(log.read_bytes()+b'extra\n')
    with pytest.raises(ValueError): h.check_collection(built/'inputs',log)

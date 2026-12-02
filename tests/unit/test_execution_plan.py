import json
from pathlib import Path
import shutil
import subprocess

import pytest
from bootlens.contracts import ContractError
from bootlens.execution_plan import build_plan
from bootlens.workspace import snapshot_inputs, sha256_bytes

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / 'examples/contracts/startup.json'
HEALTHY = (ROOT / 'examples/startup/healthy.sh').read_text()

@pytest.fixture
def workspace(tmp_path):
    (tmp_path/'contract.json').write_bytes(CONTRACT.read_bytes())
    (tmp_path/'a.sh').write_text(HEALTHY)
    return tmp_path

def plan(root, files=('a.sh',)):
    return build_plan(snapshot_inputs(root, 'contract.json', files))

def edit(root, fn):
    p = root/'contract.json'; data=json.loads(p.read_bytes()); fn(data); p.write_text(json.dumps(data))

def test_exact_wire_manifest(workspace):
    p=plan(workspace)
    assert p.wire == b'BLPLAN/1 15000 2 4\nS 0 1 0 21 42 2000 1000\nS 1 1 1 21 42 2000 1000\nL 0 0 0 3 3\nP 0 0 0 4 4\nL 1 0 0 5 5\nP 1 0 0 6 6\n'
    m=p.manifest
    assert m['minimum_budget_ms']==8500
    assert m['plan_sha256']==p.sha256==sha256_bytes(p.wire)
    assert m['operations'][0]['source_ref']=={'path':'a.sh','line_start':3,'line_end':3}
    assert m['operations'][0]['argv']==['healthy']
    assert m['operations'][1]['nonce']==2 and m['operations'][3]['nonce']==4
    assert m['operations'][1]['expected']==42
    m['operations'].clear(); assert len(p.manifest['operations'])==4
    assert p==plan(workspace)

@pytest.mark.parametrize('filename', ['healthy.sh','healthy.build','broken.sh','early-worker.sh'])
def test_examples(filename):
    p=build_plan(snapshot_inputs(ROOT,'examples/contracts/startup.json',[f'examples/startup/{filename}']))
    ops=p.manifest['operations']
    assert [o['index'] for o in ops]==list(range(4))
    if filename=='early-worker.sh': assert [(o['kind'],o['service_id']) for o in ops]==[('launch','config'),('launch','worker'),('probe','config'),('probe','worker')]
    else: assert [o['kind'] for o in ops]==['launch','probe','launch','probe']

@pytest.mark.parametrize('source', [HEALTHY.replace('healthy &','healthy',1), HEALTHY.replace('healthy &','other &',1), HEALTHY.replace('healthy &','healthy extra &',1), HEALTHY.replace('healthy &','&',1), HEALTHY.replace('# bootlens:ready config\n',''), '# bootlens:ready config\n'+HEALTHY.replace('# bootlens:ready config\n',''), HEALTHY+'waitfor /dev/name/local/bootlens/config 1\n', HEALTHY+'echo hello\n', HEALTHY+'/proc/boot/unknown healthy &\n', HEALTHY+'# bootlens:ready config\n', HEALTHY+'# bootlens:ready ghost\n', HEALTHY+'/proc/boot/bl-config healthy &\n'])
def test_reject_invalid_source(workspace,source):
    (workspace/'a.sh').write_text(source)
    with pytest.raises(ContractError, match='.') as e: plan(workspace)
    assert e.value.code=='INVALID_PLAN'

def test_out_of_scope_mapping_rejected(workspace):
    (workspace/'a.build').write_text('[+script] .script = {\n'+ '\n'.join(HEALTHY.splitlines()[2:])+'\n}\na=b\n')
    with pytest.raises(ContractError) as e: plan(workspace,('a.build',))
    assert e.value.code=='INVALID_PLAN'

@pytest.mark.parametrize('timeout,valid', [(8499,False),(8500,True),(120000,True)])
def test_budget(workspace,timeout,valid):
    edit(workspace,lambda c:c['policy'].update(scenario_timeout_ms=timeout))
    if valid: assert plan(workspace).manifest['scenario_timeout_ms']==timeout
    else:
        with pytest.raises(ContractError) as e: plan(workspace)
        assert e.value.code=='INVALID_PLAN'

def test_multifile_order_and_provenance(workspace):
    lines=HEALTHY.splitlines(keepends=True); (workspace/'a.sh').write_text(''.join(lines[:4])); (workspace/'b.sh').write_text(''.join(lines[4:]))
    p=plan(workspace,('b.sh','a.sh')); assert p==plan(workspace,('a.sh','b.sh'))
    assert [o['source_ref']['path'] for o in p.manifest['operations']]==['a.sh','a.sh','b.sh','b.sh']
    assert b'L 1 0 1 1 1\n' in p.wire

def test_wrong_fixture_path(workspace):
    edit(workspace,lambda c:c['services'][0].update(launch='/proc/boot/not-config'))
    (workspace/'a.sh').write_text(HEALTHY.replace('/proc/boot/bl-config','/proc/boot/not-config'))
    with pytest.raises(ContractError) as e: plan(workspace)
    assert e.value.code=='INVALID_PLAN'

def test_snapshot_not_reopened(workspace):
    s=snapshot_inputs(workspace,'contract.json',['a.sh']); p=build_plan(s)
    (workspace/'a.sh').write_text('bad')
    assert build_plan(s)==p

@pytest.fixture(scope='module')
def driver(tmp_path_factory):
    if not shutil.which('cc'): pytest.skip('portable C compiler unavailable')
    out=tmp_path_factory.mktemp('plan-driver')/'test_plan'
    subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-Wpedantic','-Wconversion','-Wsign-conversion','-I',str(ROOT/'native'),str(ROOT/'native/plan.c'),str(ROOT/'tests/native/test_plan_driver.c'),str(ROOT/'tests/native/test_plan_mock.c'),'-o',str(out)],check=True,timeout=30)
    return out

@pytest.mark.parametrize('scenario,source', [('healthy',HEALTHY),('broken',HEALTHY.replace('healthy','broken',1)),('delayed',HEALTHY.replace('healthy','delayed',1)),('missing',HEALTHY.replace('healthy','missing',1)),('early',(ROOT/'examples/startup/early-worker.sh').read_text())])
def test_synthetic_executor(driver,workspace,scenario,source):
    (workspace/'a.sh').write_text(source); p=workspace/'test.plan';p.write_bytes(plan(workspace).wire)
    proc=subprocess.run([str(driver),scenario,str(p)],capture_output=True,text=True,timeout=5)
    assert proc.returncode==0, proc.stdout+proc.stderr
    assert f'PLAN_TEST {scenario} PASS' in proc.stdout

@pytest.mark.parametrize('old,new', [(b'BLPLAN/1',b'BLPLAN/2'),(b'15000',b'8499'),(b'S 0 1 0',b'S 0 1 1'),(b'S 1 1 1',b'S 1 1 2'),(b'L 0 0',b'L 0 4'),(b'L 0 0',b'L 2 0'),(b'P 0 0',b'P 0 1'),(b'P 0 0 0 4 4',b'P 0 0 0 2 2'),(b'L 1 0',b'L 0 0'),(b'P 1 0',b'P 0 0'),(b' 21 ',b' 99999999999999999999999999 '),(b' 21 ',b' +21 '),(b' 21 ',b' 021 '),(b' 21 ',b'  21 '),(b' 21 ',b' \x0021 '),(b'P 1 0 0 6 6\n',b''),(b'P 1 0 0 6 6\n',b'P 1 0 0 6 6\nX\n'),(b'P 1 0 0 6 6\n',b'P 1 0 0 6 6')])
def test_guest_rejects_invalid_wire(driver,workspace,old,new):
    p=workspace/'test.plan';p.write_bytes(plan(workspace).wire.replace(old,new,1))
    proc=subprocess.run([str(driver),'validate',str(p)],capture_output=True,text=True,timeout=5)
    assert proc.returncode==2 and proc.stdout=='PLAN_REJECTED\n'

@pytest.mark.parametrize('filename,mode',[('delayed.sh','delayed'),('missing.sh','missing')])
def test_additional_fixture(filename,mode):
    p=build_plan(snapshot_inputs(ROOT,'examples/contracts/startup.json',[f'examples/startup/{filename}']))
    assert p.manifest['operations'][0]['argv']==[mode]

@pytest.mark.parametrize('idx', [0,1])
def test_single_service_plan(workspace,idx):
    def change(c):
        s=c['services'][idx]; s['requires']=[]; c['services']=[s]
    edit(workspace,change)
    sid=('config','worker')[idx]
    (workspace/'a.sh').write_text(f'/proc/boot/bl-{sid} healthy &\n# bootlens:ready {sid}\n')
    p=plan(workspace)
    assert len(p.manifest['operations'])==2 and p.manifest['minimum_budget_ms']==5000


def test_identical_wire_different_source_identity(workspace):
    (workspace/'b.sh').write_text(HEALTHY)
    a,b=plan(workspace),plan(workspace,('b.sh',))
    assert a.wire==b.wire and a.manifest_sha256!=b.manifest_sha256

"""Host-only mocks; no actual QNX runs or imported actual provenance."""
from pathlib import Path
import json
import pytest
from bootlens.compare import compare
from bootlens import compare as module, evidence as ev, image_builder as ib
from bootlens import sdk_identity as si
from bootlens.workspace import canonical_json
from test_sdk_qualification import known, context
from test_evidence import completed
import test_artifacts


@pytest.fixture
def make(known, monkeypatch):
    original = test_artifacts.fake_sdk
    def unique_sdk(mp):
        calls = original(mp)
        old = ib._command
        def wrap(argv,cwd,env,log,timeout):
            old(argv,cwd,env,log,timeout)
            if Path(argv[0]).name == 'mkqnximage':
                (cwd/'output/ifs.bin').write_bytes((cwd.parent/'input/bootlens.plan').read_bytes())
        mp.setattr(ib,'_command',wrap)
        return calls
    monkeypatch.setattr(test_artifacts,'fake_sdk',unique_sdk)
    def run(variant, **kw):
        p=completed(known,monkeypatch,variant,**kw)
        ev.create_evidence(p)
        return p
    return run


@pytest.mark.parametrize('variant,readiness,count,edge',[
    ('baseline','PASS',0,'SATISFIED'),('corrected','PASS',0,'SATISFIED'),
    ('faulty','FAIL',2,'BLOCKED'),('delayed','FAIL',2,'BLOCKED'),
    ('missing','FAIL',2,'BLOCKED'),('early-launch','FAIL',1,'VIOLATED')])
def test_variants(make,variant,readiness,count,edge):
    a,b=make('baseline'),make(variant)
    r=compare(a,b)
    assert r['status']=='COMPARED',r
    assert r['candidate_readiness']==readiness and r['exit_code']==0
    assert r['runtime_verified'] and not r['release_authorised']
    assert len(r['regressions'])==count
    assert r['baseline_run_id']==a.name and r['candidate_run_id']==b.name
    assert r['evidence_refs']['baseline']['ifs_sha256']!=r['evidence_refs']['candidate']['ifs_sha256']
    observed=r['runtime_overlay']['candidate']['edges'][0]['observed']
    assert observed['status']==edge
    if edge=='BLOCKED':
        assert observed['launch_seq'] is None and observed['blocked_by']=='config'
        assert observed['blocked_seq']==r['regressions'][1]['candidate_seq']
    if edge=='VIOLATED':
        assert observed['launch_seq']==3 and observed['prerequisite_state_at_launch']=='LAUNCHED'
        assert r['regressions'][0]['candidate_seq']==3
        assert all(s['candidate']['state']=='PASS' for s in r['services'])
    if variant=='faulty':
        config,worker=r['regressions']
        assert (config['expected'],config['actual'],config['reason'],config['candidate_seq'])==(42,41,'INVALID_RESPONSE',4)
        assert config['source_ref']=={'path':'examples/startup/broken.sh','line_start':4,'line_end':4}
        assert worker['candidate_state']=='BLOCKED' and worker['candidate_seq']==5
    assert canonical_json(r)==canonical_json(compare(a,b))
    assert not (b/'gate.json').exists()


@pytest.mark.parametrize('target',['serial.log','evidence.json','evidence-binding.json','manifest.json','build/output/ifs.bin','runtime/disk.raw','runner.json'])
@pytest.mark.parametrize('side',['baseline','candidate'])
def test_changed(make,target,side):
    a,b=make('baseline'),make('faulty')
    with ((a if side=='baseline' else b)/target).open('ab') as f:f.write(b'changed')
    r=compare(a,b)
    assert r['status']=='ERROR' and r['exit_code']==2 and not r['runtime_verified'] and not r['release_authorised']
    assert not r['regressions'] and not r['evidence_refs']


def test_missing_candidate(make):
    a=make('baseline');r=compare(a,a.parent/'00000000-0000-0000-0000-000000000001')
    assert r['exit_code']==2


def test_self(make):
    a=make('baseline');r=compare(a,a)
    assert r['exit_code']==2 and r['reasons'][0]['code']=='IDENTITY_MISMATCH'


def test_wrong_baseline(make):
    a,b=make('corrected'),make('faulty');r=compare(a,b)
    assert r['exit_code']==2 and r['reasons'][0]['code']=='BASELINE_NOT_QUALIFIED'


def test_incompatible(make,known):
    a=make('baseline');identity=known[2]['sdk']['identity'];rows=identity['packages'];rows.append(['other.package','1.0']);rows.sort();identity['inventory_sha256']=si._hash(rows)
    b=make('corrected');r=compare(a,b)
    assert r['exit_code']==2 and r['reasons'][0]['code']=='INCOMPATIBLE_COMPARISON'


def test_incomplete_failure(make):
    a,b=make('baseline'),make('faulty',outcome='timeout')
    assert compare(a,b)['exit_code']==2


def test_synthetic_label(make):
    a,b=make('baseline'),make('faulty')
    f=b/'evidence.json';e=json.loads(f.read_bytes());e['source_kind']='synthetic_fixture';f.write_bytes(canonical_json(e))
    r=compare(a,b);assert r['exit_code']==2 and r['reasons'][0]['code']=='SYNTHETIC_EVIDENCE'


def test_read_only(make):
    a,b=make('baseline'),make('corrected')
    before={p:p.read_bytes() for root in (a,b) for p in root.rglob('*') if p.is_file()}
    assert compare(a,b)['status']=='COMPARED'
    assert before=={p:p.read_bytes() for root in (a,b) for p in root.rglob('*') if p.is_file()}


def test_unknown_sdk(context,make,monkeypatch):
    # Use the known fixture's baseline then a legacy run with metadata removed.
    a=make('baseline')
    report=context[2]
    report['sdk'].pop('identity')
    report['sdk']['package_version']='unknown'
    for tool in ('mkifs','mkqnximage','dumpifs'):
        report['tools'][tool]['version']='unknown'
    report['checks']=[c for c in report['checks'] if c['check']!='sdk_identity']
    context[3].pop(si.QSC_ENV)
    b=make('corrected')
    r=compare(a,b)
    assert r['exit_code']==2 and r['reasons'][0]['code']=='INCOMPATIBLE_COMPARISON'


@pytest.mark.parametrize('mutation,code',[('missing','INCOMPLETE_EVIDENCE'),('duplicate','INVALID_EVIDENCE'),('undeclared','INVALID_EVIDENCE')])
def test_defensive_overlay(make,monkeypatch,mutation,code):
    a,b=make('baseline'),make('corrected')
    loaded=module.require_compatible(a,b)
    edges=loaded[3]['runtime']['observed_edges']
    if mutation=='missing': edges.clear()
    elif mutation=='duplicate': edges.append(dict(edges[0]))
    else: edges.append(dict(edges[0],prerequisite_id='other'))
    monkeypatch.setattr(module,'require_compatible',lambda *_:loaded)
    r=compare(a,b)
    assert r['exit_code']==2 and r['reasons'][0]['code']==code

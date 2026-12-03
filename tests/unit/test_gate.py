"""M5.3 host-only simulated execution; no actual QNX evidence in tests."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from bootlens import gate as g
from bootlens import sdk_identity as si
from bootlens.compare import compare
from bootlens.workspace import canonical_json
from bootlens.evidence import EvidenceError
from test_compare import make
from test_sdk_qualification import known, context

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT/'schemas/gate-v1.schema.json').read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)


def validate(result, verdict):
    VALIDATOR.validate(result)
    assert result['verdict'] == verdict
    assert result['exit_code'] == {'PASS':0,'FAIL':1,'ERROR':2}[verdict]
    assert result['release_authorised'] is (verdict == 'PASS')
    assert result['coverage']['runtime_verified'] is (verdict != 'ERROR')
    if verdict == 'ERROR':
        assert result['coverage']['comparison'] == 'UNVERIFIED'
        assert result['evidence_refs'] == {} and result['regressions'] == []
        assert result['coverage']['required_services'] == []
    else:
        assert result['coverage']['comparison'] == 'VERIFIED'
        assert result['coverage']['source_kind'] == 'actual_qnx'
    return result


def test_schema():
    Draft202012Validator.check_schema(SCHEMA)


@pytest.mark.parametrize('variant,verdict,count,ready,edges',[('baseline','PASS',0,2,1),('corrected','PASS',0,2,1),('faulty','FAIL',2,0,0),('delayed','FAIL',2,0,0),('missing','FAIL',2,0,0),('early-launch','FAIL',1,2,0)])
def test_variants(make,variant,verdict,count,ready,edges):
    a,b=make('baseline'),make(variant)
    r=validate(g.gate(a,b),verdict)
    assert r['baseline_run_id']==a.name and r['candidate_run_id']==b.name
    assert len(r['regressions'])==count
    assert r['coverage']['required_services']==['config','worker']
    assert len(r['coverage']['ready_required_services'])==ready
    assert r['coverage']['declared_edges']==1 and r['coverage']['satisfied_edges']==edges
    assert r['evidence_refs']['baseline']['run_id']==a.name
    assert r['evidence_refs']['candidate']['run_id']==b.name
    assert canonical_json(r)==canonical_json(g.gate(a,b))
    assert not (b/'gate.json').exists()
    if variant=='early-launch':
        assert r['regressions'][0]['code']=='DEPENDENCY_ORDER_VIOLATION'
        assert r['regressions'][0]['candidate_seq']==3


@pytest.mark.parametrize('outcome',['timeout','interrupted','overflow','internal_error','launch_error'])
def test_error_precedence(make,outcome):
    a,b=make('baseline'),make('faulty',outcome=outcome)
    r=validate(g.gate(a,b),'ERROR')
    assert any(d['blocking'] for d in r['reasons'])
    if outcome!='launch_error':
        codes={d['code'] for d in r['reasons']}
        assert {'INVALID_RESPONSE','PREREQUISITE_FAILED','RUNNER_ERROR'} <= codes
        assert any('comparison unavailable' in d['message'] for d in r['reasons'])


@pytest.mark.parametrize('target',['serial.log','evidence.json','evidence-binding.json','manifest.json','runtime/disk.raw','build/output/ifs.bin','runner.json'])
@pytest.mark.parametrize('side',['baseline','candidate'])
def test_changed(make,target,side):
    a,b=make('baseline'),make('faulty')
    with ((a if side=='baseline' else b)/target).open('ab') as f:f.write(b'changed')
    r=validate(g.gate(a,b),'ERROR')
    if side=='baseline':
        assert any(d['code']=='INVALID_RESPONSE' for d in r['reasons'])
    else:
        assert not any(d['code']=='INVALID_RESPONSE' for d in r['reasons'])


def test_missing_baseline_argument(make):
    b=make('faulty');r=validate(g.gate(None,b),'ERROR')
    assert {'BASELINE_REQUIRED','INVALID_RESPONSE'} <= {d['code'] for d in r['reasons']}


def test_missing_candidate_argument(make):
    a=make('baseline');r=validate(g.gate(a,None),'ERROR')
    assert 'INVALID_INPUT' in {d['code'] for d in r['reasons']}


@pytest.mark.parametrize('side',['baseline','candidate'])
def test_missing_run(make,side):
    a,b=make('baseline'),make('faulty');missing=a.parent/'00000000-0000-0000-0000-000000000001'
    validate(g.gate(missing if side=='baseline' else a,missing if side=='candidate' else b),'ERROR')


def test_self(make):
    a=make('baseline');r=validate(g.gate(a,a),'ERROR')
    assert 'IDENTITY_MISMATCH' in {d['code'] for d in r['reasons']}


def test_wrong_baseline(make):
    a,b=make('corrected'),make('faulty');r=validate(g.gate(a,b),'ERROR')
    assert 'BASELINE_NOT_QUALIFIED' in {d['code'] for d in r['reasons']}


def test_incompatible(make,known):
    a=make('baseline');identity=known[2]['sdk']['identity'];rows=identity['packages'];rows.append(['other.package','1.0']);rows.sort();identity['inventory_sha256']=si._hash(rows)
    b=make('faulty');r=validate(g.gate(a,b),'ERROR')
    assert {'INCOMPATIBLE_COMPARISON','INVALID_RESPONSE'} <= {d['code'] for d in r['reasons']}


def test_synthetic_label(make):
    a,b=make('baseline'),make('corrected');f=b/'evidence.json';e=json.loads(f.read_bytes());e['source_kind']='synthetic_fixture';f.write_bytes(canonical_json(e))
    r=validate(g.gate(a,b),'ERROR');assert 'SYNTHETIC_EVIDENCE' in {d['code'] for d in r['reasons']}


def test_unknown_sdk(context,make):
    a=make('baseline');report=context[2];report['sdk'].pop('identity');report['sdk']['package_version']='unknown'
    for tool in ('mkifs','mkqnximage','dumpifs'):report['tools'][tool]['version']='unknown'
    report['checks']=[c for c in report['checks'] if c['check']!='sdk_identity'];context[3].pop(si.QSC_ENV)
    b=make('corrected');r=validate(g.gate(a,b),'ERROR');assert 'INCOMPATIBLE_COMPARISON' in {d['code'] for d in r['reasons']}


def test_malformed_serial(make):
    a,b=make('baseline'),make('faulty',malformed=True);validate(g.gate(a,b),'ERROR')


def test_read_only(make):
    a,b=make('baseline'),make('corrected');before={p:p.read_bytes() for root in (a,b) for p in root.rglob('*') if p.is_file()}
    validate(g.gate(a,b),'PASS')
    assert before=={p:p.read_bytes() for root in (a,b) for p in root.rglob('*') if p.is_file()}


def test_saved_comparison_is_not_input(make):
    a,b=make('baseline'),make('corrected');c=compare(a,b)
    validate(g.gate(c,c),'ERROR')


@pytest.mark.parametrize('mutation',['readiness','required','missing_service','scope','missing_edge','unknown_source','runtime_unverified','blocking_diagnostic','missing_baseline'])
def test_contradictory_internal_inputs(make,mutation):
    a,b=make('baseline'),make('corrected');c=compare(a,b)
    if mutation=='readiness':c['candidate_readiness']='FAIL'
    elif mutation=='required':c['services'][0]['required']=False
    elif mutation=='missing_service':c['services'].pop()
    elif mutation=='scope':c['runtime_overlay']['candidate']['static_scope']='unknown'
    elif mutation=='missing_edge':c['runtime_overlay']['candidate']['edges'].clear()
    elif mutation=='unknown_source':c['evidence_refs']['candidate']['source_kind']='synthetic_fixture'
    elif mutation=='runtime_unverified':c['runtime_verified']=False
    elif mutation=='blocking_diagnostic':c['reasons'].append(g._reason('RUNNER_ERROR','test'))
    else:c['baseline_run_id']=None
    with pytest.raises(EvidenceError):g._decide(c)


@pytest.mark.parametrize('field,value',[('exit_code',0),('release_authorised',True),('verdict','PASS'),('extra',True),('evidence_refs',{'candidate':{}}),('schema_version',2)])
def test_schema_rejects_error_promotion(field,value):
    r=g.gate_error(None,None,'BASELINE_REQUIRED','missing');r[field]=value
    assert not VALIDATOR.is_valid(r)


def test_stable_reason_order():
    a=g._reason('INVALID_EVIDENCE','A');b=g._reason('INVALID_EVIDENCE','B')
    a['source_refs']=[{'path':'z','line_start':2,'line_end':2},{'path':'a','line_start':1,'line_end':1}]
    assert g._sorted_reasons([a,b,a])==g._sorted_reasons([b,a])
    assert g._sorted_reasons([a,b])[0]==b
    assert a['source_refs'][0]['path']=='z'

"""Synthetic host-only semantic tests; no real QNX evidence is committed."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from bootlens.runtime_validation import evaluate_runtime
from bootlens.event_parser import PREFIX
from test_build_manifest import inputs, prepare

ROOT = Path(__file__).resolve().parents[2]


def records(p, variant):
    m = p.manifest
    rows = [{'kind': 'run_begin', 'contract_sha256': m['contract_sha256'], 'config_sha256': m['config_sha256']}]
    def event(kind, sid, **kw):
        rows.append(dict(kind=kind, service_id=sid, **kw))
    event('service_launch', 'config')
    if variant == 'early-launch':
        event('service_launch', 'worker')
    reason, actual = {'faulty': ('INVALID_RESPONSE', 41), 'delayed': ('IPC_TIMEOUT', None),
                      'missing': ('MISSING_SERVICE', None)}.get(variant, ('FUNCTIONAL_RESPONSE_OK', 42))
    if variant != 'missing':
        event('channel_found', 'config')
    event('readiness', 'config', verdict='PASS' if reason == 'FUNCTIONAL_RESPONSE_OK' else 'FAIL',
          reason=reason, expected=42, actual=actual)
    if variant in ('faulty', 'delayed', 'missing'):
        event('service_blocked', 'worker', prerequisite_id='config', reason='PREREQUISITE_FAILED')
    else:
        if variant != 'early-launch':
            event('service_launch', 'worker')
        event('channel_found', 'worker')
        event('readiness', 'worker', verdict='PASS', reason='FUNCTIONAL_RESPONSE_OK', expected=42, actual=42)
    rows.append({'kind': 'run_end', 'summary': 'PASS' if variant in ('baseline', 'corrected') else 'FAIL', 'cleanup': 'COMPLETE'})
    return rows


def raw(p, rows, marker=b'Startup complete\n'):
    return b'boot\n' + b''.join(PREFIX+json.dumps(dict(row, v=1, run_id=p.workspace.run_id,
           manifest_sha256=p.manifest_sha256, seq=i), separators=(',', ':')).encode()+b'\n'
           for i, row in enumerate(rows, 1))+marker


def check(p, rows, marker=b'Startup complete\n'):
    stream = raw(p, rows, marker)
    r = evaluate_runtime(stream, p.workspace.path)
    assert r == evaluate_runtime(stream, p.workspace.path)
    assert r['runtime_verified'] is False and r['release_authorised'] is False
    schema = json.loads((ROOT/'schemas/run-v1.schema.json').read_bytes())
    Draft202012Validator(schema['properties']['diagnostics']).validate(r['diagnostics'])
    return r


@pytest.mark.parametrize('variant,status,reason', [
    ('baseline','PASS','FUNCTIONAL_RESPONSE_OK'), ('corrected','PASS','FUNCTIONAL_RESPONSE_OK'),
    ('faulty','FAIL','INVALID_RESPONSE'), ('delayed','FAIL','IPC_TIMEOUT'),
    ('missing','FAIL','MISSING_SERVICE'), ('early-launch','FAIL','FUNCTIONAL_RESPONSE_OK')])
def test_variants(inputs, variant, status, reason):
    p = prepare(inputs, variant)
    r = check(p, records(p, variant))
    assert r['status'] == status
    assert r['exit_code'] == (status == 'FAIL')
    assert r['services']['config']['reason'] == reason
    if variant in ('faulty','delayed','missing'):
        assert r['services']['worker']['state'] == 'BLOCKED'
        assert r['services']['worker']['launch_seq'] is None
    else:
        assert r['services']['worker']['state'] == 'PASS'
    if variant == 'early-launch':
        assert len(r['order_violations']) == 1
        edge = r['order_violations'][0]
        assert edge['prerequisite_state_at_launch'] == 'LAUNCHED'
        assert edge['launch_seq'] == 3
        assert edge['source_ref']['path'].endswith('early-worker.sh')
    elif status == 'PASS':
        assert r['observed_edges'][0]['status'] == 'SATISFIED'
        assert not r['order_violations']


@pytest.mark.parametrize('case', ['unknown_service','duplicate_launch','duplicate_channel','duplicate_readiness',
    'channel_without_launch','readiness_without_channel','wrong_expected','pass_wrong_actual','fail_equal_actual',
    'missing_with_channel','timeout_without_channel','blocked_without_failure','blocked_unknown_prerequisite',
    'blocked_after_launch','missing_worker','missing_config','reordered_plan','false_fail','false_error','cleanup_failed',
    'normal_after_fault','unknown_fault_service','cleanup_reason_complete'])
def test_invalid_transitions(inputs, case):
    p = prepare(inputs)
    rows = records(p,'baseline')
    if case == 'unknown_service': rows[1]['service_id'] = 'unknown'
    elif case == 'duplicate_launch': rows.insert(2,copy.deepcopy(rows[1]))
    elif case == 'duplicate_channel': rows.insert(3,copy.deepcopy(rows[2]))
    elif case == 'duplicate_readiness': rows.insert(4,copy.deepcopy(rows[3]))
    elif case == 'channel_without_launch': del rows[1]
    elif case == 'readiness_without_channel': del rows[2]
    elif case == 'wrong_expected': rows[3].update(expected=43,actual=43)
    elif case == 'pass_wrong_actual': rows[3]['actual'] = 41
    elif case == 'fail_equal_actual': rows[3].update(verdict='FAIL',reason='INVALID_RESPONSE',actual=42)
    elif case == 'missing_with_channel': rows[3].update(verdict='FAIL',reason='MISSING_SERVICE',actual=None)
    elif case == 'timeout_without_channel':
        rows[3].update(verdict='FAIL',reason='IPC_TIMEOUT',actual=None); del rows[2]
    elif case in ('blocked_without_failure','blocked_unknown_prerequisite'):
        rows[4] = dict(kind='service_blocked',service_id='worker',prerequisite_id='config' if case=='blocked_without_failure' else 'alien',reason='PREREQUISITE_FAILED'); del rows[5:7]
    elif case == 'blocked_after_launch': rows[5] = dict(kind='service_blocked',service_id='worker',prerequisite_id='config',reason='PREREQUISITE_FAILED'); del rows[6]
    elif case == 'missing_worker': del rows[4:7]
    elif case == 'missing_config': del rows[1:4]
    elif case == 'reordered_plan': rows[2],rows[4] = rows[4],rows[2]
    elif case == 'false_fail': rows[-1]['summary']='FAIL'
    elif case == 'false_error': rows[-1]['summary']='ERROR'
    elif case == 'cleanup_failed': rows[-1].update(cleanup='FAILED',summary='ERROR')
    elif case == 'normal_after_fault': rows.insert(2,dict(kind='run_error',service_id='config',reason='DISCOVERY_ERROR'))
    elif case == 'unknown_fault_service': rows.insert(-1,dict(kind='run_error',service_id='alien',reason='INTERNAL_ERROR'))
    elif case == 'cleanup_reason_complete': rows.insert(-1,dict(kind='run_error',service_id=None,reason='CLEANUP_ERROR')); rows[-1]['summary']='ERROR'
    r = check(p,rows)
    assert r['status']=='ERROR' and r['exit_code']==2
    assert r['diagnostics']


@pytest.mark.parametrize('reason', ['LAUNCH_ERROR','DISCOVERY_ERROR','DISCOVERY_STALLED','INVALID_PROTOCOL','IPC_ERROR',
    'PROBE_CRASH','PROBE_RESULT_INVALID','SCENARIO_TIMEOUT','CLEANUP_ERROR','INTERNAL_ERROR'])
def test_infrastructure_fault(inputs, reason):
    p = prepare(inputs)
    rows = records(p,'baseline')
    rows = [rows[0],dict(kind='run_error',service_id=None,reason=reason),
            dict(kind='run_end',summary='ERROR',cleanup='FAILED' if reason=='CLEANUP_ERROR' else 'COMPLETE')]
    r=check(p,rows)
    assert r['status']=='ERROR' and reason in [d['code'] for d in r['diagnostics']]
    assert not any(d['code']=='INCOMPLETE_EVIDENCE' for d in r['diagnostics'])


@pytest.mark.parametrize('marker',[b'',b'Startup complete',b'Startup complete\nStartup complete\n',b' Startup complete\n'])
def test_marker_errors(inputs,marker):
    p=prepare(inputs)
    assert check(p,records(p,'baseline'),marker)['status']=='ERROR'


def test_early_marker(inputs):
    p=prepare(inputs)
    stream=b'Startup complete\n'+raw(p,records(p,'baseline'),b'')
    assert evaluate_runtime(stream,p.workspace.path)['status']=='ERROR'


def test_marker_crlf(inputs):
    p=prepare(inputs)
    assert check(p,records(p,'baseline'),b'Startup complete\r\n')['status']=='PASS'


def test_error_precedence_over_failure(inputs):
    p=prepare(inputs,'faulty')
    r=check(p,records(p,'faulty'),b'')
    assert r['status']=='ERROR'
    assert r['services']['config']['reason']=='INVALID_RESPONSE'


def test_guest_summary_cannot_override_failure(inputs):
    p=prepare(inputs,'faulty'); rows=records(p,'faulty'); rows[-1]['summary']='PASS'
    r=check(p,rows)
    assert r['status']=='ERROR' and r['services']['config']['state']=='FAIL'


def test_early_both_pass_but_guest_pass_rejected(inputs):
    p=prepare(inputs,'early-launch'); rows=records(p,'early-launch'); rows[-1]['summary']='PASS'
    r=check(p,rows)
    assert r['status']=='ERROR' and len(r['order_violations'])==1


def test_mixed_run_and_malformed(inputs):
    p=prepare(inputs); q=prepare(inputs)
    for stream,code in [(raw(q,records(q,'baseline')),'IDENTITY_MISMATCH'),(b'BOOTLENS/1 {\n','INVALID_EVIDENCE')]:
        r=evaluate_runtime(stream,p.workspace.path)
        assert r['status']=='ERROR' and r['diagnostics'][0]['code']==code


def test_plan_mutation_rejected(inputs):
    p=prepare(inputs); path=p.workspace.path/'input/fixture-plan.json'
    path.write_bytes(path.read_bytes()+b' ')
    with pytest.raises(ValueError): evaluate_runtime(raw(p,records(p,'baseline')),p.workspace.path)


def test_no_variant_oracle(inputs):
    p=prepare(inputs,'baseline'); rows=records(p,'baseline')
    rows[3].update(verdict='FAIL',reason='INVALID_RESPONSE',actual=41)
    rows[4]=dict(kind='service_blocked',service_id='worker',prerequisite_id='config',reason='PREREQUISITE_FAILED')
    del rows[5:7]; rows[-1]['summary']='FAIL'
    assert check(p,rows)['status']=='FAIL'

"""Host-only advisory tests. No QNX execution or actual evaluation artifacts."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from bootlens import report
from bootlens.recommendations import RULES, suggestions
from bootlens.workspace import canonical_json
from test_report import Page, saved, ROOT
from test_compare import make
from test_sdk_qualification import known, context


def record(code='INVALID_RESPONSE', *, verdict='FAIL', comparison='VERIFIED', blocking=True, source='actual_qnx'):
    return {'verdict': verdict, 'coverage': {'comparison': comparison, 'source_kind': source},
            'reasons': [{'code': code, 'service_id': 'config', 'blocking': blocking}]}


@pytest.mark.parametrize('code,term', [
    ('INVALID_RESPONSE', 'expected and actual'),
    ('IPC_TIMEOUT', 'receive/reply'),
    ('MISSING_SERVICE', 'endpoint registration'),
    ('PREREQUISITE_FAILED', 'earlier diagnostic'),
    ('DEPENDENCY_ORDER_VIOLATION', 'launch order'),
])
def test_rules(code,term):
    g=record(code);old=deepcopy(g)
    result=suggestions(g,provenance='actual_qnx')
    assert len(result)==1
    s=result[0]
    assert s.code==code and s.service_id=='config' and s.diagnostic_index==1
    assert s.verification=='UNVERIFIED' and term in s.investigation
    assert s.explanation and g==old and result==suggestions(g,provenance='actual_qnx')
    assert set(RULES)=={'INVALID_RESPONSE','IPC_TIMEOUT','MISSING_SERVICE','PREREQUISITE_FAILED','DEPENDENCY_ORDER_VIOLATION'}


@pytest.mark.parametrize('g,provenance',[
    (record(verdict='PASS'),'actual_qnx'),
    (record(verdict='ERROR'),'actual_qnx'),
    (record(comparison='UNVERIFIED'),'actual_qnx'),
    (record(blocking=False),'actual_qnx'),
    (record('FUNCTIONAL_RESPONSE_OK'),'actual_qnx'),
    (record('UNRECOGNISED'),'actual_qnx'),
    (record(),'unavailable'),
    (record(source='synthetic'),'actual_qnx'),
])
def test_no_unsupported_advice(g,provenance):
    assert suggestions(g,provenance=provenance)==()


def test_diagnostic_order_and_duplicate_identity():
    g=record();g['reasons'].extend([
        {'code':'FUNCTIONAL_RESPONSE_OK','service_id':'worker','blocking':False},
        {'code':'PREREQUISITE_FAILED','service_id':'worker','blocking':True},
        {'code':'INVALID_RESPONSE','service_id':'config','blocking':True},
    ])
    assert [(s.diagnostic_index,s.code) for s in suggestions(g,provenance='actual_qnx')]==[(1,'INVALID_RESPONSE'),(3,'PREREQUISITE_FAILED'),(4,'INVALID_RESPONSE')]


@pytest.mark.parametrize('variant,codes',[
    ('faulty',{'INVALID_RESPONSE','PREREQUISITE_FAILED'}),
    ('delayed',{'IPC_TIMEOUT','PREREQUISITE_FAILED'}),
    ('missing',{'MISSING_SERVICE','PREREQUISITE_FAILED'}),
    ('early-launch',{'DEPENDENCY_ORDER_VIOLATION'}),
    ('corrected',set()),
])
def test_report_advice(make,variant,codes):
    a,b,g=saved(make,variant);root=b.parent.parent
    raw=(b/'gate.json').read_bytes();evidence=(b/'evidence.json').read_bytes()
    result=report.report_id(ROOT,root,b.name)
    assert result['status']=='GENERATED',result
    data=Path(result['report_path']).read_bytes();page=Page(data)
    assert json.loads(page.raw)==g
    assert b'Suggested investigations' in data and b'UNVERIFIED, not verified fixes' in data
    assert b'separate fresh candidate run' in data
    advice=suggestions(g,provenance='actual_qnx')
    assert {x.code for x in advice}==codes
    assert data.count(b'data-suggestion=')==len(codes)
    assert data.count(b'UNVERIFIED SUGGESTION')==len(codes)
    for s in advice:
        anchor=f'diagnostic-{s.diagnostic_index}'
        assert anchor in page.ids and '#'+anchor in page.links
        assert s.investigation.encode() in data
        assert g['reasons'][s.diagnostic_index-1]['code']==s.code
    assert all(x.startswith('#') and x[1:] in page.ids for x in page.links)
    assert report.report_id(ROOT,root,b.name)==result
    assert raw==(b/'gate.json').read_bytes() and evidence==(b/'evidence.json').read_bytes()
    if variant=='corrected':
        assert b'does not verify any previous suggestion' in data


def test_error_no_service_advice(make):
    a,b,g=saved(make,'faulty',baseline=False)
    result=report.report_id(ROOT,b.parent.parent,b.name)
    data=Path(result['report_path']).read_bytes()
    assert result['gate_verdict']=='ERROR' and b'no service correction is suggested' in data
    assert b'data-suggestion=' not in data
    assert json.loads(Page(data).raw)==g


def test_synthetic_advice_escaping(make):
    from bootlens.compare import compare
    a,b,g=saved(make,'faulty');c=compare(a,b)
    bad='</p><script>alert(1)</script>'
    g=deepcopy(g);g['reasons'][0]['service_id']=bad
    data=report.render_html(g,c,provenance='synthetic')
    page=Page(data)
    assert b'SYNTHETIC' in data and b'ACTUAL QNX' not in data
    assert 'script' not in page.tags and b'&lt;script&gt;' in data
    assert json.loads(page.raw)==g and b'UNVERIFIED SUGGESTION' in data
    assert all(x.startswith('#') and x[1:] in page.ids for x in page.links)

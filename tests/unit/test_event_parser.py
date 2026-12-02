"""Original synthetic fixtures and generated negative records; no QNX provenance."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from bootlens.event_parser import (
    EventIdentity, EventParseError, parse_serial, validate_event,
    PREFIX, LOG_CAP, LINE_CAP, EVENT_CAP,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests/fixtures/synthetic/protocol-v1'
FIX = json.loads((FIXTURES/'events.json').read_bytes())
HEALTHY = FIX['sequences'][0]['events']
BEGIN = HEALTHY[0]
IDENTITY = EventIdentity(*(BEGIN[k] for k in ('run_id','manifest_sha256','contract_sha256','config_sha256')))
SCHEMA = json.loads((ROOT/'schemas/event-v1.schema.json').read_bytes())
RUN = json.loads((ROOT/'schemas/run-v1.schema.json').read_bytes())


def frame(event):
    return PREFIX + json.dumps(event, separators=(',', ':')).encode() + b'\n'


def stream(events=HEALTHY):
    return b''.join(frame(e) for e in events)


@pytest.mark.parametrize('event', FIX['valid_events'])
def test_frozen_valid_events(event):
    validate_event(event)
    Draft202012Validator(SCHEMA).validate(event)


@pytest.mark.parametrize('case', FIX['invalid_events'], ids=lambda c:c['label'])
def test_frozen_invalid_events(case):
    with pytest.raises(EventParseError, match='INVALID_EVIDENCE'):
        validate_event(case['event'])


@pytest.mark.parametrize('case', FIX['sequences'], ids=lambda c:c['name'])
def test_original_sequences_structure_only(case):
    assert FIX['source_kind'] == 'synthetic_fixture'
    if case['name'] in ('mixed-run','incomplete'):
        with pytest.raises(EventParseError) as err:
            parse_serial(stream(case['events']), IDENTITY)
        assert err.value.code == ('IDENTITY_MISMATCH' if case['name']=='mixed-run' else 'INCOMPLETE_EVIDENCE')
    else:
        parsed = parse_serial(stream(case['events']), IDENTITY)
        assert list(parsed.events) == case['events']
        assert parsed.startup_complete_lines == ()  # semantic check deferred
        assert parsed.events[-1]['kind'] == 'run_end'


def test_frozen_run_envelope_schema():
    raw = stream()
    parsed = parse_serial(raw, IDENTITY)
    envelope = json.loads((FIXTURES/'run.json').read_bytes())
    assert envelope['source_kind'] == 'synthetic_fixture'
    envelope['events'] = list(parsed.events)
    registry = Registry().with_resource(SCHEMA['$id'], Resource.from_contents(SCHEMA))
    Draft202012Validator(RUN, registry=registry).validate(envelope)


def test_framing_hash_and_immutable_records():
    raw = b'boot\xff\n' + stream().replace(b'\n', b'\r\n') + b'Startup complete\r\nlast partial'
    result = parse_serial(raw, IDENTITY)
    assert result.serial_sha256 == hashlib.sha256(raw).hexdigest()
    assert result.parser_version == 1
    assert result.event_lines == tuple(range(2, 10))
    assert result.terminal_line == 9
    assert result.startup_complete_lines == (10,)
    result.events[0]['seq'] = 99
    assert result.events[0]['seq'] == 1
    assert result == parse_serial(raw, IDENTITY)


@pytest.mark.parametrize('data', [b'',b'boot only\n',frame(BEGIN),stream()[:-1]])
def test_incomplete(data):
    with pytest.raises(EventParseError, match='INCOMPLETE_EVIDENCE'):
        parse_serial(data, IDENTITY)


@pytest.mark.parametrize('payload', [b'', b'[]', b'null', b'true', b'{', b'{}{}', b'\xff', b'\xef\xbb\xbf{}', b'{"x":1,"x":2}', b'{"x":{"a":1,"a":2}}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1.0}', b'{"x":1e0}', b'{"x":99999999999999999}', b'{"x":"\x00"}', b'['*1500+b']'*1500])
def test_bad_json(payload):
    with pytest.raises(EventParseError, match='INVALID_EVIDENCE') as err:
        parse_serial(PREFIX+payload+b'\n'+stream(), IDENTITY)
    assert err.value.line == 1


@pytest.mark.parametrize('field,value', [('v',True),('v',1.0),('v',2),('seq',True),('seq',1.0),('seq',0),('seq',2147483648),('kind',[]),('kind','unknown'),('run_id',BEGIN['run_id']+'\n'),('manifest_sha256','A'*64),('contract_sha256','b'*64+'\n'),('config_sha256',None)])
def test_bad_begin_fields(field,value):
    event = {**BEGIN,field:value}
    with pytest.raises(EventParseError):
        parse_serial(frame(event)+stream(HEALTHY[1:]),IDENTITY)


@pytest.mark.parametrize('field,value', [('service_id','config\n'),('service_id','é'),('service_id','a'*33),('service_id','Config'),('expected',True),('expected',42.0),('expected',2147483648),('actual',False),('actual',-2147483649),('actual',None),('reason',[]),('verdict','ERROR')])
def test_bad_readiness_fields(field,value):
    events = copy.deepcopy(HEALTHY)
    events[3][field]=value
    with pytest.raises(EventParseError):
        parse_serial(stream(events), IDENTITY)


@pytest.mark.parametrize('field,value', [('run_id','00000000-0000-4000-8000-000000000002'),('manifest_sha256','d'*64),('contract_sha256','d'*64),('config_sha256','d'*64)])
def test_wrong_identity(field,value):
    events = copy.deepcopy(HEALTHY)
    events[0 if field in ('contract_sha256','config_sha256') else 2][field]=value
    with pytest.raises(EventParseError, match='IDENTITY_MISMATCH'):
        parse_serial(stream(events), IDENTITY)


@pytest.mark.parametrize('case', ['gap','duplicate-seq','duplicate-begin','no-begin','duplicate-terminal','after-terminal','malformed-after-terminal','partial-after-terminal'])
def test_stream_order(case):
    events = copy.deepcopy(HEALTHY)
    if case=='gap': events[2]['seq']=4
    elif case=='duplicate-seq': events[2]['seq']=2
    elif case=='duplicate-begin': events[1]={**BEGIN,'seq':2}
    elif case=='no-begin': events[0]={**events[1],'seq':1}
    elif case=='duplicate-terminal': events.append({**events[-1],'seq':9})
    elif case=='after-terminal': events.append({**events[1],'seq':9})
    raw=stream(events)
    if case=='malformed-after-terminal': raw+=PREFIX+b'garbage\n'
    if case=='partial-after-terminal': raw+=PREFIX+b'{'
    with pytest.raises(EventParseError): parse_serial(raw,IDENTITY)


def test_only_exact_prefix_is_structured():
    raw=b' '+frame(BEGIN)+b'BOOTLENS/2 {}\nBOOTLENS/1\t{}\n'+stream()+b'ordinary BOOTLENS/1 {}\n'
    assert len(parse_serial(raw, IDENTITY).events)==8
    with pytest.raises(EventParseError,match='INCOMPLETE_EVIDENCE'):
        parse_serial(b' '+frame(BEGIN),IDENTITY)


def test_no_split_on_other_separators():
    with pytest.raises(EventParseError):
        parse_serial(stream().replace(b'\n',b'\r'), IDENTITY)
    raw=b'ordinary\x0b'+frame(BEGIN)+stream()
    assert len(parse_serial(raw,IDENTITY).events)==8


def test_duplicate_real_field():
    raw=frame(BEGIN).replace(b'"v":1',b'"v":1,"v":1')+stream(HEALTHY[1:])
    with pytest.raises(EventParseError, match='INVALID_EVIDENCE'): parse_serial(raw,IDENTITY)


def test_log_limit():
    with pytest.raises(EventParseError,match='log limit'):
        parse_serial(b'x'*(LOG_CAP+1),IDENTITY)


def test_line_limits_and_crlf():
    assert parse_serial(b'x'*LINE_CAP+b'\r\n'+stream(),IDENTITY).event_lines[0]==2
    for raw in (b'x'*(LINE_CAP+1)+b'\n'+stream(),stream()+b'x'*(LINE_CAP+1),PREFIX+b' '*LINE_CAP+b'{}\n'):
        with pytest.raises(EventParseError,match='line limit'): parse_serial(raw,IDENTITY)


def test_event_cap_from_run_schema():
    assert RUN['properties']['events']['maxItems']==EVENT_CAP
    events=[BEGIN]+[{**HEALTHY[1],'seq':i} for i in range(2,EVENT_CAP)]+[{**HEALTHY[-1],'seq':EVENT_CAP}]
    assert len(parse_serial(stream(events),IDENTITY).events)==EVENT_CAP
    events.insert(-1,{**HEALTHY[1],'seq':EVENT_CAP})
    events[-1]['seq']=EVENT_CAP+1
    with pytest.raises(EventParseError,match='Event count limit'): parse_serial(stream(events),IDENTITY)


def test_marker_positions_not_semantic_verdict():
    raw=b'Startup complete\n'+stream()+b'Startup complete\nStartup complete'
    result=parse_serial(raw,IDENTITY)
    assert result.startup_complete_lines==(1,10)
    assert result.terminal_line==9


def test_value_equality_and_order_are_deferred():
    events=copy.deepcopy(HEALTHY)
    events[3]['actual']=41
    events[3]['service_id']='other'
    assert parse_serial(stream(events),IDENTITY).events[3]['actual']==41


@pytest.mark.parametrize('value', [None,{}, {'run_id':BEGIN['run_id']}])
def test_identity_must_be_explicit(value):
    with pytest.raises(EventParseError, match='IDENTITY_MISMATCH'):
        parse_serial(stream(),value)


def test_identity_format():
    with pytest.raises(EventParseError,match='IDENTITY_MISMATCH'):
        EventIdentity('bad', 'a'*64, 'b'*64, 'c'*64)


def test_nonbytes():
    with pytest.raises(EventParseError): parse_serial(bytearray(stream()),IDENTITY)

"""M2.2 strict loader and contract semantics; original synthetic inputs only."""
import copy
import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from bootlens.contracts import ContractError, parse_contract, validate_contract

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = json.loads((ROOT / 'examples/contracts/startup.json').read_text())
SCHEMA = json.loads((ROOT / 'schemas/contract-v1.schema.json').read_text())


def encode(obj, fmt):
    return (json.dumps(obj) if fmt == 'json' else yaml.safe_dump(obj, sort_keys=False)).encode()


@pytest.mark.parametrize('fmt', ['json', 'yaml', 'yml'])
def test_example(fmt):
    obj = parse_contract(encode(EXAMPLE, fmt), fmt)
    assert obj == EXAMPLE
    Draft202012Validator(SCHEMA).validate(obj)


def test_no_mutation():
    obj = copy.deepcopy(EXAMPLE)
    assert validate_contract(obj) == EXAMPLE
    assert obj == EXAMPLE


@pytest.mark.parametrize('fmt', ['json', 'yaml'])
@pytest.mark.parametrize('path,value,code', [
    (('schema_version',), 2, 'UNSUPPORTED_SCHEMA_VERSION'),
    (('schema_version',), True, 'INVALID_SCHEMA'),
    (('scenario_id',), 'test\n', 'INVALID_SCHEMA'),
    (('scenario_id',), 'é', 'INVALID_SCHEMA'),
    (('policy','require_baseline'), False, 'INVALID_SCHEMA'),
    (('policy','require_baseline'), 1, 'INVALID_SCHEMA'),
    (('policy','scenario_timeout_ms'), 0, 'INVALID_SCHEMA'),
    (('policy','scenario_timeout_ms'), 120001, 'INVALID_SCHEMA'),
    (('services',0,'id'), 'worker', 'INVALID_SCHEMA'),
    (('services',1,'id'), 'config', 'DUPLICATE_SERVICE_ID'),
    (('services',1,'launch'), '/proc/boot/bl-config', 'DUPLICATE_LAUNCH'),
    (('services',0,'launch'), '/proc/boot/../bad', 'INVALID_SCHEMA'),
    (('services',0,'launch'), '/proc/boot/bl-config;echo', 'INVALID_SCHEMA'),
    (('services',1,'probe','endpoint'), 'bootlens/config', 'DUPLICATE_ENDPOINT'),
    (('services',0,'probe','endpoint'), 'bootlens/other', 'INVALID_SCHEMA'),
    (('services',0,'probe','endpoint'), 'bootlens/config\n', 'INVALID_SCHEMA'),
    (('services',0,'probe','type'), 'tcp', 'INVALID_SCHEMA'),
    (('services',0,'probe','request'), True, 'INVALID_SCHEMA'),
    (('services',0,'probe','request'), 1000001, 'INVALID_SCHEMA'),
    (('services',0,'probe','request'), -1000001, 'INVALID_SCHEMA'),
    (('services',0,'probe','expected'), 2147483648, 'INVALID_SCHEMA'),
    (('services',0,'probe','expected'), -2147483649, 'INVALID_SCHEMA'),
    (('services',0,'probe','discovery_ms'), 0, 'INVALID_SCHEMA'),
    (('services',0,'probe','ipc_ms'), 10001, 'INVALID_SCHEMA'),
    (('services',0,'required'), 1, 'INVALID_SCHEMA'),
    (('services',0,'required'), False, 'REQUIRED_PREREQUISITE_OPTIONAL'),
    (('services',1,'requires'), ['unknown'], 'INVALID_DEPENDENCY'),
    (('services',1,'requires'), ['worker'], 'INVALID_DEPENDENCY'),
    (('services',1,'requires'), ['config','config'], 'INVALID_DEPENDENCY'),
    (('services',0,'requires'), ['worker'], 'DEPENDENCY_CYCLE'),
    (('services',), [], 'INVALID_SCHEMA'),
    (('extra',), 'not allowed', 'INVALID_SCHEMA'),
])
def test_invalid_fields(fmt, path, value, code):
    obj = copy.deepcopy(EXAMPLE)
    parent = obj
    for part in path[:-1]:
        parent = parent[part]
    parent[path[-1]] = value
    with pytest.raises(ContractError) as exc:
        parse_contract(encode(obj, fmt), fmt)
    assert exc.value.code == code


@pytest.mark.parametrize('fmt', ['json', 'yaml'])
@pytest.mark.parametrize('path', [('policy','require_baseline'), ('services',0,'probe','request'), ('scenario_id',)])
def test_missing(fmt,path):
    obj = copy.deepcopy(EXAMPLE)
    parent = obj
    for part in path[:-1]:
        parent = parent[part]
    del parent[path[-1]]
    with pytest.raises(ContractError, match='missing or unknown'):
        parse_contract(encode(obj, fmt), fmt)


@pytest.mark.parametrize('fmt,data,code', [
    ('json', b'{"a":1,"a":2}', 'INVALID_INPUT'),
    ('json', b'{"a":{"x":1,"x":2}}', 'INVALID_INPUT'),
    ('json', b'{"a":1.0}', 'INVALID_INPUT'),
    ('json', b'{"a":1e2}', 'INVALID_INPUT'),
    ('json', b'{"a":NaN}', 'INVALID_INPUT'),
    ('json', b'{"a":Infinity}', 'INVALID_INPUT'),
    ('json', b'{"a":-Infinity}', 'INVALID_INPUT'),
    ('json', b'{"a":"\\u0000"}', 'INVALID_INPUT'),
    ('json', b'{"a":"\\ud800"}', 'INVALID_INPUT'),
    ('json', b'\xff', 'INVALID_INPUT'),
    ('json', b'\x00', 'INVALID_INPUT'),
    ('json', b'{', 'INVALID_INPUT'),
    ('json', b'['*17+b']'*17, 'INPUT_LIMIT_EXCEEDED'),
    ('json', b' '*4097, 'INPUT_LIMIT_EXCEEDED'),
    ('json', b' \n'*131073, 'INPUT_LIMIT_EXCEEDED'),
    ('yaml', b'a: 1\na: 2', 'INVALID_INPUT'),
    ('yaml', b'a: {x: 1, x: 2}', 'INVALID_INPUT'),
    ('yaml', b'a: &foo 1\nb: *foo', 'INVALID_INPUT'),
    ('yaml', b'a: &foo 1', 'INVALID_INPUT'),
    ('yaml', b'a: *foo', 'INVALID_INPUT'),
    ('yaml', b'a: !!str 1', 'INVALID_INPUT'),
    ('yaml', b'a: !example 1', 'INVALID_INPUT'),
    ('yaml', b'a: !!python/object/apply:os.system [echo no]', 'INVALID_INPUT'),
    ('yaml', b'a: .nan', 'INVALID_INPUT'),
    ('yaml', b'a: .inf', 'INVALID_INPUT'),
    ('yaml', b'a: 1.0', 'INVALID_INPUT'),
    ('yaml', b'a: 2026-12-01', 'INVALID_INPUT'),
    ('yaml', b'1: abc', 'INVALID_INPUT'),
    ('yaml', b'a: 1\n---\nb: 2', 'INVALID_INPUT'),
    ('yaml', b'a: [', 'INVALID_INPUT'),
    ('yaml', b'['*17+b']'*17, 'INPUT_LIMIT_EXCEEDED'),
    ('yaml', b'\xff', 'INVALID_INPUT'),
    ('yaml', b'\x00', 'INVALID_INPUT'),
    ('yaml', b'a: "\\0"', 'INVALID_INPUT'),
    ('yaml', b'<<: {a: 1}', 'INVALID_INPUT'),
])
def test_strict_encoding(fmt,data,code):
    with pytest.raises(ContractError) as exc:
        parse_contract(data, fmt)
    assert exc.value.code == code


@pytest.mark.parametrize('token', ['yes', 'on', 'True', 'TRUE', '1', '"true"'])
def test_yaml_policy_literal_true(token):
    text = yaml.safe_dump(EXAMPLE).replace('require_baseline: true', f'require_baseline: {token}')
    with pytest.raises(ContractError):
        parse_contract(text.encode(), 'yaml')


@pytest.mark.parametrize('token', ['021', '0x15', '+21', '21.0', '2.1e1', 'true', '"21"'])
def test_yaml_integer_lexical_form(token):
    text = yaml.safe_dump(EXAMPLE).replace('request: 21', f'request: {token}')
    with pytest.raises(ContractError):
        parse_contract(text.encode(), 'yaml')


def test_no_required_services():
    obj = copy.deepcopy(EXAMPLE)
    for s in obj['services']:
        s['required'] = False
    with pytest.raises(ContractError, match='At least one'):
        validate_contract(obj)


def test_optional_dependent_allowed():
    obj = copy.deepcopy(EXAMPLE)
    obj['services'][1]['required'] = False
    assert validate_contract(obj) == obj


def test_transitive_required_closure():
    obj = copy.deepcopy(EXAMPLE)
    obj['services'][0]['required'] = False
    obj['services'][1]['required'] = False
    third = copy.deepcopy(obj['services'][1])
    third.update(id='third', launch='/proc/boot/bl-third', requires=['worker'], required=True)
    third['probe']['endpoint'] = 'bootlens/third'
    obj['services'].append(third)
    with pytest.raises(ContractError) as exc:
        validate_contract(obj)
    assert exc.value.code == 'REQUIRED_PREREQUISITE_OPTIONAL'


def test_bounds_valid():
    obj = copy.deepcopy(EXAMPLE)
    obj['services'][0]['probe'].update(request=-1000000, expected=-2147483648, discovery_ms=1, ipc_ms=10000)
    obj['policy']['scenario_timeout_ms'] = 120000
    validated = parse_contract(encode(obj, 'json'), 'json')
    Draft202012Validator(SCHEMA).validate(validated)


def test_unknown_format():
    with pytest.raises(ContractError):
        parse_contract(b'{}', 'toml')


def test_yaml_tag_directive():
    with pytest.raises(ContractError) as exc:
        parse_contract(b'%TAG !e! tag:example.org,2026:\n---\na: 1\n', 'yaml')
    assert exc.value.code == 'INVALID_INPUT'


@pytest.mark.parametrize('count', [32, 33])
def test_service_count_bound(count):
    obj = copy.deepcopy(EXAMPLE)
    obj['services'] = []
    for i in range(count):
        service = copy.deepcopy(EXAMPLE['services'][0])
        service.update(id=f's{i}', launch=f'/proc/boot/bl-s{i}', requires=[])
        service['probe']['endpoint'] = f'bootlens/s{i}'
        obj['services'].append(service)
    data = json.dumps(obj, indent=2).encode()
    if count == 32:
        Draft202012Validator(SCHEMA).validate(parse_contract(data, 'json'))
    else:
        with pytest.raises(ContractError, match='1 to 32'):
            parse_contract(data, 'json')


def test_json_brackets_in_string_not_nesting():
    data = b'{"scenario_id":"' + b'[' * 25 + b'"}'
    with pytest.raises(ContractError) as exc:
        parse_contract(data, 'json')
    assert exc.value.code == 'INVALID_SCHEMA'


def test_cycle_path():
    obj = copy.deepcopy(EXAMPLE)
    obj['services'][0]['requires'] = ['worker']
    with pytest.raises(ContractError, match='config -> worker -> config'):
        validate_contract(obj)

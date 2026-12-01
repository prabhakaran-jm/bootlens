import json
from pathlib import Path

import pytest

from bootlens.contracts import ContractError
from bootlens.service_mapping import map_services, SourceRef
from bootlens.workspace import snapshot_inputs

ROOT = Path(__file__).resolve().parents[2]
CONFIG = '/proc/boot/bl-config healthy &'
WORKER = '/proc/boot/bl-worker healthy &'
CB = '# bootlens:ready config'
WB = '# bootlens:ready worker'
HEALTHY = '\n'.join((CONFIG, CB, WORKER, WB)) + '\n'


def fixture(tmp_path, sources, edit=None):
    contract = json.loads((ROOT / 'examples/contracts/startup.json').read_text())
    if edit:
        edit(contract)
    (tmp_path / 'contract.json').write_text(json.dumps(contract))
    for name, text in sources.items():
        (tmp_path / name).write_text(text)
    return snapshot_inputs(tmp_path, 'contract.json', list(sources))


def mapping(tmp_path, text, edit=None):
    return map_services(fixture(tmp_path, {'startup.sh': text}, edit))


def codes(result):
    return [d.code for d in result.diagnostics]


def test_healthy(tmp_path):
    result = mapping(tmp_path, HEALTHY)
    assert not result.blocking and not result.diagnostics
    assert [s.service_id for s in result.services] == ['config', 'worker']
    assert [r.classification for r in result.records] == ['matched_launch', 'declared_barrier'] * 2
    assert [r.service_id for r in result.records] == ['config', 'config', 'worker', 'worker']
    assert all(s.launch_status == s.barrier_status == 'unique' for s in result.services)
    assert result.records[0].record.argv == ('healthy',)
    assert result.records[0].record.background
    assert result.records[0].record.line_start == 1
    assert result.selected_sources == ('startup.sh',)
    assert result.scope == 'selected-startup-sources-only'


@pytest.mark.parametrize('text,code,sid', [
    (WORKER+'\n'+WB, 'MISSING_LAUNCH', 'config'),
    (CONFIG+'\n'+CB, 'MISSING_LAUNCH', 'worker'),
    (HEALTHY+CONFIG, 'AMBIGUOUS_LAUNCH', 'config'),
    (HEALTHY+WORKER, 'AMBIGUOUS_LAUNCH', 'worker'),
    (HEALTHY+'/proc/boot/bl-config-extra &', 'UNMATCHED_LAUNCH', None),
    (HEALTHY+'/usr/bin/bl-config &', 'UNMATCHED_LAUNCH', None),
    (HEALTHY+'/proc/boot/BL-config &', 'UNMATCHED_LAUNCH', None),
    (HEALTHY+'# bootlens:ready unknown', 'UNMAPPED_OPERATION', 'unknown'),
    (HEALTHY+CB, 'AMBIGUOUS_BARRIER', 'config'),
    (HEALTHY+WB, 'AMBIGUOUS_BARRIER', 'worker'),
    (HEALTHY+'if true; then', 'UNSUPPORTED_STARTUP', None),
    (HEALTHY+'/proc/boot/bl-config $MODE &', 'UNSUPPORTED_STARTUP', None),
    (HEALTHY+'# bootlens:ready config extra', 'UNSUPPORTED_STARTUP', None),
])
def test_blocking_cases(tmp_path, text, code, sid):
    result = mapping(tmp_path, text)
    assert result.blocking
    diagnostic = next(d for d in result.diagnostics if d.code == code and d.service_id == sid)
    assert diagnostic.blocking and diagnostic.severity == 'error'
    assert diagnostic.source_refs or code == 'MISSING_LAUNCH'


@pytest.mark.parametrize('text,code,classification', [
    (HEALTHY+'waitfor /dev/name 2', 'UNMAPPED_OPERATION', 'path_check'),
    (HEALTHY+'waitfor /proc/boot/bl-config', 'UNMAPPED_OPERATION', 'path_check'),
    (HEALTHY.replace(CB+'\n',''), 'MISSING_BARRIER', 'matched_launch'),
    (CB+'\n'+HEALTHY.replace(CB+'\n',''), 'INVALID_PLAN', 'declared_barrier'),
])
def test_static_warnings(tmp_path, text, code, classification):
    result = mapping(tmp_path, text)
    assert not result.blocking
    assert code in codes(result)
    assert all(not d.blocking and d.severity == 'warning' for d in result.diagnostics)
    assert classification in [r.classification for r in result.records]


def test_waitfor_does_not_bind(tmp_path):
    result = mapping(tmp_path, HEALTHY.replace(CONFIG, 'waitfor /proc/boot/bl-config 2'))
    assert result.blocking and 'MISSING_LAUNCH' in codes(result)
    assert result.records[0].service_id is None
    assert result.services[0].launch_status == 'missing'


def test_unmatched_preserved(tmp_path):
    result = mapping(tmp_path, HEALTHY+'/bin/other arg &\n/bin/other arg &\n')
    assert len(result.unmatched_launches) == 2
    assert [r.line_start for r in result.unmatched_launches] == [5, 6]
    assert all(r.argv == ('arg',) for r in result.unmatched_launches)


def test_duplicate_across_files(tmp_path):
    result = map_services(fixture(tmp_path, {'b.sh': CONFIG+'\n', 'a.sh': HEALTHY}))
    d = next(d for d in result.diagnostics if d.code == 'AMBIGUOUS_LAUNCH')
    assert d.source_refs == (SourceRef('a.sh', 1, 1), SourceRef('b.sh', 1, 1))
    assert result.services[0].launch_status == 'ambiguous'
    assert len(result.services[0].launch_records) == 2
    assert result.selected_sources == ('a.sh', 'b.sh')


def test_out_of_scope(tmp_path):
    text = '[perms=0755] libfoo=/local/libfoo\n[+script] .script = {\n'+HEALTHY+'}\n'
    result = map_services(fixture(tmp_path, {'startup.build': text}))
    assert not result.blocking and not result.diagnostics
    assert result.records[0].classification == 'out_of_scope'
    assert result.records[1].classification == 'metadata'
    assert result.records[0].service_id is None


def test_unselected_source_not_read(tmp_path):
    (tmp_path/'unknown.sh').write_text('if true; then')
    result = mapping(tmp_path, HEALTHY)
    assert not result.blocking and result.selected_sources == ('startup.sh',)


def test_snapshot_no_reopen(tmp_path):
    snapshot = fixture(tmp_path, {'startup.sh': HEALTHY})
    (tmp_path/'startup.sh').unlink()
    (tmp_path/'contract.json').unlink()
    assert not map_services(snapshot).blocking


def test_order_not_readiness(tmp_path):
    result = mapping(tmp_path, WORKER+'\n'+WB+'\n'+CONFIG+'\n'+CB+'\n')
    assert not result.blocking and not result.diagnostics
    assert [r.service_id for r in result.records] == ['worker','worker','config','config']
    assert not hasattr(result, 'edges') and not hasattr(result, 'verdict')


def test_required_optional_missing_launch(tmp_path):
    def edit(c):
        c['services'][1]['required'] = False
    result = mapping(tmp_path, CONFIG+'\n'+CB+'\n', edit)
    assert result.blocking
    assert not result.services[1].required
    assert result.services[1].launch_status == 'missing'


def test_contract_order_independence(tmp_path):
    first = mapping(tmp_path, HEALTHY)
    second = mapping(tmp_path, HEALTHY, lambda c: c['services'].reverse())
    assert first == second


def test_missing_source_not_fabricated(tmp_path):
    result = mapping(tmp_path, '')
    missing = [d for d in result.diagnostics if d.code == 'MISSING_LAUNCH']
    assert [d.service_id for d in missing] == ['config', 'worker']
    assert all(not d.source_refs for d in missing)


def test_diagnostic_catalog_and_serialization(tmp_path):
    result = mapping(tmp_path, HEALTHY+CONFIG+'\n'+CB+'\nwaitfor /dev/a\n/unknown &\nif true; then')
    catalog = json.loads((ROOT/'schemas/codes-v1.json').read_text())['diagnostics']
    assert all(d.code in catalog for d in result.diagnostics)
    data = [d.to_dict() for d in result.diagnostics]
    assert json.loads(json.dumps(data)) == data
    assert all(set(d) == {'code','severity','service_id','source_refs','message','blocking'} for d in data)
    assert codes(result) == sorted(codes(result))


def test_unknown_contract_rejected(tmp_path):
    with pytest.raises(ContractError):
        fixture(tmp_path, {'startup.sh': HEALTHY}, lambda c: c['services'][1].update(requires=['nope']))

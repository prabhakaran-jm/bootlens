"""Synthetic host checks only; never open SSH or invoke the QNX SDK."""
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('native_harness', Path(__file__).resolve().parents[2] / 'scripts/native_harness.py')
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


def test_private_work_root(tmp_path):
    repo = tmp_path / 'repo'; repo.mkdir()
    a = h.new_run(tmp_path / 'work', repo)
    b = h.new_run(tmp_path / 'work', repo)
    assert a != b and a.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize('kind', ['repo','child','symlink'])
def test_reject_in_repo(tmp_path, kind):
    repo = tmp_path / 'repo'; repo.mkdir()
    link = tmp_path / 'link'; link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(h.HarnessError):
        h.new_run({'repo':repo,'child':repo/'build','symlink':link}[kind], repo)


@pytest.mark.parametrize('bad', ['', 'PROTOCOL_TESTS: PASS (228 checks)', 'PROTOCOL_TESTS: PASS (229 checks)\nPROTOCOL_TESTS: PASS (229 checks)'])
def test_bad_protocol_summary(bad):
    with pytest.raises(h.HarnessError): h.validate_protocol(bad)


def test_good_protocol_summary():
    h.validate_protocol('PROTOCOL_TESTS: PASS (229 checks)\n')


@pytest.mark.parametrize('bad', ['T a FAIL\nT b PASS','T a PASS','T a PASS\nT a PASS\nT b PASS','T a PASS\nT b PASS\nT c PASS'])
def test_invalid_markers(bad):
    with pytest.raises(h.HarnessError): h.validate_markers(bad,'T',{'a','b'})


def synthetic_probes():
    lines = []
    for label in sorted(h.PROBE_LABELS):
        if not label.startswith('invalid-'):
            value = h.expected_probe(label)
            if value['discovered']: lines.append('PROBE_DISCOVERED')
            lines.append('PROBE_RESULT '+json.dumps(value,separators=(',',':')))
        lines.append('PROBE_TEST '+label+' PASS')
    lines += ['PULSE UNBLOCK_ACK']*2 + ['PEER_NO_RECEIVE'] + ['SERVICE_STOPPED']*8
    return '\n'.join(lines)


def test_probe_results_accepted():
    h.validate_probes(synthetic_probes())


@pytest.mark.parametrize('old,new', [
    ('"actual":42','"actual":41'),
    ('"v":1','"v":true'),
    ('"nonce":1','"nonce":1,"nonce":1'),
    ('"errno":260','"errno":0'),
    ('PROBE_DISCOVERED\n',''),
    ('PULSE UNBLOCK_ACK','PULSE UNBLOCK_STALE'),
    ('SERVICE_STOPPED','SERVICE_ERROR'),
])
def test_probe_evidence_rejected(old,new):
    with pytest.raises(h.HarnessError): h.validate_probes(synthetic_probes().replace(old,new,1))


def test_manifest(tmp_path):
    (tmp_path/'a').write_bytes(b'abc')
    h.manifest(tmp_path)
    assert (tmp_path/'evidence-checksums.sha256').read_text() == 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  a\n'

"""Synthetic local runner fixtures exercise evidence checks, never actual QNX boots."""
import json
import os
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from bootlens import evidence as ev, vm_runner as vr
from bootlens.build_manifest import verify_prepared
from bootlens.workspace import canonical_json
from test_image_builder import context
from test_artifacts import built, qemu, prep
from test_runtime_validation import raw, records

ROOT = Path(__file__).resolve().parents[2]


def completed(context, monkeypatch, variant='baseline', outcome='completed', malformed=False):
    root, _ = built(context, monkeypatch, variant)
    qemu(monkeypatch)
    prep(context, root)
    p = verify_prepared(root)
    def fake(argv, cwd, env, out, err, **kw):
        # Deliberately mocked trusted-runner boundary, no product import path.
        serial = raw(p, records(p, variant))
        if malformed:
            serial = serial.replace(b'"seq":2', b'"seq":9', 1)
        launched = outcome != 'launch_error'
        if not launched:
            serial = b''
        stderr = b'fake diagnostic\n' if launched else b''
        ev.write_private(out, serial)
        ev.write_private(err, stderr)
        return dict(outcome=outcome, cleanup='COMPLETE' if launched else 'NOT_STARTED',
                    returncode=0 if launched else None, pid=100 if launched else None,
                    launched=launched, intentional_stop=outcome=='completed', term_sent=launched,
                    kill_sent=False, reaped=launched, pipes_closed=launched, group_empty=launched,
                    serial_bytes=len(serial), diagnostic_bytes=len(stderr), terminal_count=int(launched),
                    completion_count=int(launched), error=None if outcome=='completed' else 'synthetic failure',
                    cleanup_error=None, elapsed_seconds=0.1)
    monkeypatch.setattr(vr, 'capture', fake)
    r = vr.run_vm(context[0], root, context[2], env=context[3])
    assert r['postlaunch_integrity']
    return root


def validate_schema(value):
    schema = json.loads((ROOT/'schemas/run-v1.schema.json').read_bytes())
    event = json.loads((ROOT/'schemas/event-v1.schema.json').read_bytes())
    reg = Registry().with_resource(event['$id'], Resource.from_contents(event))
    Draft202012Validator(schema, registry=reg).validate(value)


@pytest.mark.parametrize('variant,status',[('baseline','PASS'),('faulty','FAIL'),('corrected','PASS'),('delayed','FAIL'),('missing','FAIL'),('early-launch','FAIL')])
def test_envelope(context, monkeypatch, variant, status):
    root = completed(context, monkeypatch, variant)
    result = ev.create_evidence(root)
    assert result['status']==status and result['runtime_verified'] and not result['release_authorised']
    assert result['exit_code']==(status=='FAIL')
    validate_schema(result['evidence'])
    assert result == ev.verify_evidence(root)
    for name in (ev.EVIDENCE,ev.BINDING):
        assert (root/name).stat().st_mode&0o777==0o600
    assert not list(root.glob('.evidence-*.tmp'))


@pytest.mark.parametrize('outcome',['timeout','interrupted','overflow','internal_error','launch_error'])
def test_runner_error_precedence(context,monkeypatch,outcome):
    root=completed(context,monkeypatch,'faulty',outcome=outcome)
    result=ev.create_evidence(root)
    assert result['status']=='ERROR' and result['exit_code']==2 and not result['runtime_verified']
    assert result['evidence']['source_kind']==('unavailable' if outcome=='launch_error' else 'actual_qnx')
    validate_schema(result['evidence'])
    assert result==ev.verify_evidence(root)


def test_invalid_serial(context,monkeypatch):
    root=completed(context,monkeypatch,malformed=True)
    result=ev.create_evidence(root)
    assert result['status']=='ERROR' and not result['evidence']['events']
    validate_schema(result['evidence'])


@pytest.mark.parametrize('name',['manifest.json','input/bootlens.plan','build/output/ifs.bin','build/output/disk-qemu','build/output/disk-qemu.vmdk','runtime/disk.raw','runner-start.json','runner.json','serial.log','qemu.stderr.log','artifacts.json','evidence.json','evidence-binding.json'])
def test_changed_evidence(context,monkeypatch,name):
    root=completed(context,monkeypatch)
    ev.create_evidence(root)
    with (root/name).open('ab') as f:f.write(b'changed')
    with pytest.raises(ev.EvidenceError) as exc:ev.verify_evidence(root)
    assert exc.value.exit_code==2


@pytest.mark.parametrize('name',['runner-start.json','runner.json','serial.log','qemu.stderr.log','evidence.json','evidence-binding.json'])
def test_missing_evidence(context,monkeypatch,name):
    root=completed(context,monkeypatch)
    ev.create_evidence(root)
    (root/name).unlink()
    with pytest.raises(ev.EvidenceError):ev.verify_evidence(root)


@pytest.mark.parametrize('field,value',[('status','PASS'),('exit_code',False),('postlaunch_integrity',False),('runtime_verified',True),('argv',['/bin/true']),('manifest_sha256','a'*64),('source_kind','actual_qnx')])
def test_runner_claims(context,monkeypatch,field,value):
    root=completed(context,monkeypatch)
    path=root/'runner.json'; obj=json.loads(path.read_bytes()); obj[field]=value
    path.write_bytes(canonical_json(obj))
    with pytest.raises(ev.EvidenceError):ev.create_evidence(root)
    assert not (root/ev.EVIDENCE).exists()


@pytest.mark.parametrize('field,value',[('reaped',False),('kill_sent',True),('terminal_count',2),('serial_bytes',True),('pid',0),('cleanup','FAILED'),('elapsed_seconds',-1)])
def test_capture_claims(context,monkeypatch,field,value):
    root=completed(context,monkeypatch)
    path=root/'runner.json'; obj=json.loads(path.read_bytes()); obj['capture'][field]=value
    path.write_bytes(canonical_json(obj))
    with pytest.raises(ev.EvidenceError):ev.create_evidence(root)


def test_synthetic_fixture_not_promoted(context,monkeypatch):
    root,_=built(context,monkeypatch)
    fixture=json.loads((ROOT/'tests/fixtures/synthetic/protocol-v1/run.json').read_bytes())
    fixture['source_kind']='actual_qnx'
    ev.write_private(root/ev.EVIDENCE,canonical_json(fixture))
    with pytest.raises(ev.EvidenceError):ev.verify_evidence(root)
    with pytest.raises(ev.EvidenceError):ev.create_evidence(root)


def test_mixed_run(context,monkeypatch):
    a=completed(context,monkeypatch)
    b=completed(context,monkeypatch,'faulty')
    ev.create_evidence(a);ev.create_evidence(b)
    (a/ev.EVIDENCE).write_bytes((b/ev.EVIDENCE).read_bytes())
    with pytest.raises(ev.EvidenceError):ev.verify_evidence(a)


def test_metadata_change_after_publication(context,monkeypatch):
    root=completed(context,monkeypatch);ev.create_evidence(root)
    path=root/'runner.json'; obj=json.loads(path.read_bytes()); obj['capture']['elapsed_seconds']=0.2
    path.write_bytes(canonical_json(obj))
    with pytest.raises(ev.EvidenceError):ev.verify_evidence(root)


@pytest.mark.parametrize('name',[ev.EVIDENCE,ev.BINDING])
def test_no_overwrite(context,monkeypatch,name):
    root=completed(context,monkeypatch)
    ev.write_private(root/name,b'original')
    with pytest.raises(ev.EvidenceError):ev.create_evidence(root)
    assert (root/name).read_bytes()==b'original'


@pytest.mark.parametrize('link',['symbolic','hard'])
def test_link_rejection(context,monkeypatch,link):
    root=completed(context,monkeypatch)
    ev.create_evidence(root)
    p=root/'serial.log'; q=root/'copy.log'; p.rename(q)
    if link=='symbolic':p.symlink_to(q)
    else:os.link(q,p)
    with pytest.raises(ev.EvidenceError):ev.verify_evidence(root)


def test_atomic_no_overwrite(tmp_path):
    path=tmp_path/'evidence.json'
    ev._atomic_new(path,b'first')
    with pytest.raises(FileExistsError):ev._atomic_new(path,b'second')
    assert path.read_bytes()==b'first' and not list(tmp_path.glob('.evidence-*.tmp'))

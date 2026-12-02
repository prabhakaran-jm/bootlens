"""Synthetic validator tests: no SDK, VM, SSH or actual evaluation logs."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import native_checkpoint as c


def plans():
    lines=[]
    for name, summary in c.PLAN_SUMMARIES.items():
        lines.extend([f'===== PLAN {name} =====','ABSENCE_OK','ABSENCE_OK',f'PLAN_SUMMARY {summary}',f'PLAN_TEST {name} PASS','ABSENCE_OK','ABSENCE_OK'])
    return '\n'.join(lines+['PLAN_HARNESS: PASS (5 scenarios)'])+'\n'


def supervisor(native):
    labels=c.PORTABLE | (c.NATIVE if native else set())
    records={
        'ok':(0,'FUNCTIONAL_RESPONSE_OK',1,0,0,1),
        'absent':(1,'MISSING_SERVICE',0,0,0,1),
        'stall':(2,'DISCOVERY_STALLED',0,1,1,1),
        'ipcstall':(2,'SCENARIO_TIMEOUT',1,1,1,1),
        'crash':(2,'PROBE_CRASH',0,0,0,1),
        'result_hang':(2,'SCENARIO_TIMEOUT',1,1,1,1),
    }
    for k in 'empty flood inject duplicate_marker nul invalid overflow wrong_nonce wrong_value extra_key partial trailing exit_mismatch'.split():
        records[k]=(2,'PROBE_RESULT_INVALID',int(k not in ('empty','flood','inject')),0,0,1)
    if native:
        for s in ('config','worker'):
            for mode, values in {'healthy':(0,'FUNCTIONAL_RESPONSE_OK',1),'broken':(1,'INVALID_RESPONSE',1),'delayed':(1,'IPC_TIMEOUT',1),'missing':(1,'MISSING_SERVICE',0)}.items():
                records[f'native-{s}-{mode}']=(*values,1,0,2)
    lines=['ABSENCE_OK']*2 if native else []
    for k in sorted(labels):
        if k in records:
            code,reason,found,term,kill,reap=records[k]
            lines.append(f'SUPERVISOR_RESULT {k} code={code} reason={reason} found={found} term={term} kill={kill} reap={reap} cleanup=0')
        lines.append(f'SUPERVISOR_TEST {k} PASS')
    lines.append(f'SUPERVISOR_TESTS: PASS ({len(labels)} scenarios, 0 failed)')
    if native: lines.extend(['ABSENCE_OK']*2)
    return '\n'.join(lines)+'\n'


@pytest.mark.parametrize('native',[False,True])
def test_valid_supervisor(native): c.validate_supervisor(supervisor(native),native)


@pytest.mark.parametrize('old,new',[
    ('reason=DISCOVERY_STALLED','reason=MISSING_SERVICE'),
    ('kill=1','kill=0'),
    ('reap=2','reap=1'),
    ('cleanup=0','cleanup=1'),
    ('SUPERVISOR_TEST service_forced PASS','SUPERVISOR_TEST service_forced FAIL'),
    ('SUPERVISOR_TEST fault_latched PASS\n',''),
    ('SUPERVISOR_TEST ok PASS','SUPERVISOR_TEST ok PASS\nSUPERVISOR_TEST ok PASS'),
    ('ABSENCE_OK\n',''),
    ('37 scenarios','36 scenarios'),
    ('SUPERVISOR_RESULT ok code=0','SUPERVISOR_RESULT ok code=00'),
])
def test_bad_supervisor(old,new):
    with pytest.raises(c.h.HarnessError): c.validate_supervisor(supervisor(True).replace(old,new,1),True)


def test_valid_plans(): c.validate_plans(plans())


@pytest.mark.parametrize('old,new',[
    ('trace=L0L1O1C0R0C1R1','trace=L0C0R0L1C1R1'),
    ('code=1 cleanup=0','code=0 cleanup=0'),
    ('blocked=1','blocked=0'),
    ('ABSENCE_OK\n',''),
    ('PLAN_TEST missing PASS','PLAN_TEST missing FAIL'),
    ('PLAN_TEST early PASS\n',''),
    ('===== PLAN delayed =====','===== PLAN broken ====='),
    ('PLAN_HARNESS: PASS (5 scenarios)','PLAN_HARNESS: PASS (4 scenarios)'),
])
def test_bad_plan(old,new):
    with pytest.raises(c.h.HarnessError): c.validate_plans(plans().replace(old,new,1))


def test_recursive_manifest(tmp_path):
    (tmp_path/'inputs').mkdir();(tmp_path/'inputs'/'a').write_bytes(b'abc')
    c.write_manifest(tmp_path)
    assert (tmp_path/'evidence-checksums.sha256').read_text()=='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  inputs/a\n'


def test_manifest_rejects_symlink(tmp_path):
    (tmp_path/'a').write_bytes(b'abc');(tmp_path/'b').symlink_to(tmp_path/'a')
    with pytest.raises(c.h.HarnessError): c.write_manifest(tmp_path)

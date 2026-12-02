#!/usr/bin/env python3
"""M3 checkpoint: fresh local tests in an explicitly licensed dedicated guest."""
from __future__ import annotations
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

import native_harness as h
import native_events as e
from bootlens.execution_plan import build_plan
from bootlens.workspace import snapshot_inputs

ROOT = h.ROOT
PORTABLE = set('ok absent stall ipcstall crash empty flood inject duplicate_marker nul invalid overflow wrong_nonce wrong_value extra_key partial trailing exit_mismatch result_hang service_term service_forced service_early_exit cleanup_reserve cancel_cleanup spawn_failure two_services_two_probes sealed_after_cleanup unrelated_process fault_latched'.split())
NATIVE = {f'native-{s}-{m}' for s in h.SERVICES for m in ('healthy','broken','delayed','missing')}
EXTRA = ('test_supervisor','test_supervisor_peer','test_plan_driver','bl-supervisor','bl-supervisor-local','test_event_peer')
PLAN_SUMMARIES = {
    'healthy':'code=0 cleanup=0 launches=2 blocked=0 probed=2 order=0 trace=L0C0R0L1C1R1',
    'broken':'code=1 cleanup=0 launches=1 blocked=1 probed=1 order=0 trace=L0C0R0B1',
    'early':'code=1 cleanup=0 launches=2 blocked=0 probed=2 order=1 trace=L0L1O1C0R0C1R1',
    'delayed':'code=1 cleanup=0 launches=1 blocked=1 probed=1 order=0 trace=L0C0R0B1',
    'missing':'code=1 cleanup=0 launches=1 blocked=1 probed=1 order=0 trace=L0R0B1',
}


def validate_supervisor(text: str, native: bool) -> None:
    labels = PORTABLE | (NATIVE if native else set())
    h.validate_markers(text,'SUPERVISOR_TEST',labels)
    lines = text.splitlines()
    if [x for x in lines if x.startswith('SUPERVISOR_TESTS:')] != [f'SUPERVISOR_TESTS: PASS ({len(labels)} scenarios, 0 failed)']:
        raise h.HarnessError('unexpected supervisor summary')
    if lines.count('ABSENCE_OK') != (4 if native else 0):
        raise h.HarnessError('unexpected supervisor absence markers')
    results = {}
    for line in lines:
        if line.startswith('SUPERVISOR_RESULT '):
            m = re.fullmatch(r'SUPERVISOR_RESULT (\S+) code=([012]) reason=([A-Z_]+) found=([01]) term=([01]) kill=([01]) reap=([12]) cleanup=([01])',line)
            if not m or m[1] in results: raise h.HarnessError('invalid supervisor record')
            results[m[1]] = m.groups()[1:]
    expected = {
        'ok':('0','FUNCTIONAL_RESPONSE_OK','1'), 'absent':('1','MISSING_SERVICE','0'),
        'stall':('2','DISCOVERY_STALLED','0'), 'ipcstall':('2','SCENARIO_TIMEOUT','1'),
        'crash':('2','PROBE_CRASH','0'), 'result_hang':('2','SCENARIO_TIMEOUT','1'),
    }
    expected.update({k:('2','PROBE_RESULT_INVALID','0' if k in ('empty','flood','inject') else '1') for k in ('empty','flood','inject','duplicate_marker','nul','invalid','overflow','wrong_nonce','wrong_value','extra_key','partial','trailing','exit_mismatch')})
    if native:
        for s in h.SERVICES:
            for mode, val in {'healthy':('0','FUNCTIONAL_RESPONSE_OK','1'),'broken':('1','INVALID_RESPONSE','1'),'delayed':('1','IPC_TIMEOUT','1'),'missing':('1','MISSING_SERVICE','0')}.items():
                expected[f'native-{s}-{mode}'] = val
    if set(results)!=set(expected): raise h.HarnessError('missing or extra supervisor records')
    for name, wanted in expected.items():
        got = results[name]
        if got[:3]!=wanted or got[5:] != (('2','0') if name in NATIVE else ('1','0')):
            raise h.HarnessError(f'{name}: inconsistent supervisor outcome')
        if name in ('stall','ipcstall','result_hang') and got[3:5]!=('1','1'):
            raise h.HarnessError(f'{name}: forced termination not observed')
        if name in NATIVE and got[3:5]!=('1','0'):
            raise h.HarnessError(f'{name}: orderly termination not observed')


def validate_plans(text: str) -> None:
    h.validate_markers(text,'PLAN_TEST',set(PLAN_SUMMARIES))
    lines = text.splitlines()
    if lines.count('ABSENCE_OK') != 20 or [x for x in lines if x.startswith('PLAN_HARNESS:')] != ['PLAN_HARNESS: PASS (5 scenarios)']:
        raise h.HarnessError('plan completion or cleanup missing')
    active = None
    seen = set()
    summary = None
    for line in lines:
        if line.startswith('===== PLAN '):
            m = re.fullmatch(r'===== PLAN (\w+) =====',line)
            if not m or active is not None or m[1] in seen or m[1] not in PLAN_SUMMARIES: raise h.HarnessError('invalid plan section')
            active = m[1]; summary = None
        elif line.startswith('PLAN_SUMMARY '):
            if active is None or summary is not None: raise h.HarnessError('unexpected plan summary')
            summary = line.removeprefix('PLAN_SUMMARY ')
        elif line.startswith('PLAN_TEST '):
            if active is None or line != f'PLAN_TEST {active} PASS' or summary != PLAN_SUMMARIES[active]: raise h.HarnessError('inconsistent plan summary')
            seen.add(active); active = None
    if seen != set(PLAN_SUMMARIES) or active is not None: raise h.HarnessError('incomplete plan sections')


def source_hashes() -> str:
    paths = set(h.INPUTS) | {'scripts/native_checkpoint.py','scripts/native_events.py','requirements.md','design.md','pyproject.toml','TESTING.md'}
    for pattern in ('native/*.c','native/*.h','tests/native/*','src/bootlens/*.py','schemas/*.json','examples/contracts/*','examples/startup/*','tests/unit/*.py','tests/fixtures/synthetic/**/*','requirements/*.txt'):
        paths.update(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern) if p.is_file())
    return ''.join(f'{hashlib.sha256((ROOT/p).read_bytes()).hexdigest()}  {p}\n' for p in sorted(paths))


def build_extra(run: Path) -> None:
    flags=['-Wall','-Wextra','-Werror','-I','native']
    host=['cc','-std=c11','-Wpedantic','-Wconversion','-Wsign-conversion',*flags]
    linux=run/'linux';linux.mkdir(mode=0o700)
    sup=['native/supervisor.c','tests/native/test_supervisor.c']
    peer=['tests/native/test_supervisor_peer.c']
    for name, sources in [('test_supervisor',sup),('test_supervisor_peer',peer)]:
        h.command([*host,*sources,'-o',str(linux/name)],run,'build-linux-'+name,60)
    print('RUN supervisor-linux',flush=True)
    with (run/'supervisor-linux.log').open('xb') as log:
        proc=subprocess.run(['./test_supervisor','portable'],cwd=linux,stdout=log,stderr=subprocess.STDOUT,timeout=120)
    if proc.returncode: raise h.HarnessError('portable supervisor test failed')
    validate_supervisor((run/'supervisor-linux.log').read_text(),False)
    print('HOST_SUPERVISOR: PASS (29 scenarios)',flush=True)
    qcc=['qcc','-Vgcc_ntox86_64','-std=gnu11',*flags]
    plan=['native/plan.c','native/supervisor.c']
    main=['native/event_main.c',*plan]
    for name,sources,extra in [('test_supervisor',sup,[]),('test_supervisor_peer',peer,[]),('test_plan_driver',[*plan,'tests/native/test_plan_driver.c'],[]),('bl-supervisor',main,[]),('bl-supervisor-local',main,['-DBL_LOCAL_TEST']),('test_event_peer',['tests/native/test_event_peer.c'],[])]:
        h.command([*qcc,*extra,*sources,'-o',str(run/name)],run,'build-'+name,60)
    print('QNX_EXTENDED_BUILD: PASS (6 additional executables)',flush=True)


def integrate_extra(run: Path, ip: str, key: Path) -> None:
    ip=str(ipaddress.IPv4Address(ip));key=key.expanduser().resolve(strict=True)
    opts=['-i',str(key),'-o','BatchMode=yes','-o','ConnectTimeout=5','-o','StrictHostKeyChecking=yes','-o','IdentitiesOnly=yes']
    host='root@'+ip; ssh=['ssh',*opts,host]
    guest='/tmp/bootlens-checkpoint-'+uuid.uuid4().hex
    print('EXTENDED_GUEST_DIR:',guest,flush=True)
    inputs=run/'inputs';e.generate(inputs)
    for name, filename in e.FILES.items():
        plan=build_plan(snapshot_inputs(ROOT,'examples/contracts/startup.json',[f'examples/startup/{filename}']))
        (inputs/f'{name}.plan').write_bytes(plan.wire)
    binaries=('bl-config','bl-worker','bl-probe','test_service_client','test_supervisor','test_supervisor_peer','test_plan_driver','bl-supervisor-local','test_event_peer')
    h.command([*ssh,f'umask 077; mkdir {guest} && mkdir {guest}/supervisor {guest}/plans {guest}/events'],run,'extended-create',20)
    h.command(['scp','-O',*opts,*[str(run/n) for n in binaries],*[str(p) for p in sorted(inputs.glob('*.plan'))],*[str(p) for p in sorted(inputs.glob('*.run'))],str(ROOT/'tests/native/run-plans.sh'),str(ROOT/'tests/native/run-events.sh'),host+':'+guest+'/'],run,'extended-transfer',60)
    common='bl-config bl-worker bl-probe test_service_client'
    h.command([*ssh,f'cd {guest} && chmod 700 '+ ' '.join(binaries)+f' && cp {common} test_supervisor test_supervisor_peer supervisor/ && cp {common} test_plan_driver *.plan run-plans.sh plans/ && cp {common} bl-supervisor-local test_event_peer *.run run-events.sh events/'],run,'extended-prepare',30)
    guest_info=h.command([*ssh,'uname -a'],run,'checkpoint-guest-uname',20)
    if not guest_info.startswith('QNX ') or '8.0.0' not in guest_info.split() or 'x86_64' not in guest_info.split():
        raise h.HarnessError('unexpected guest OS or architecture')
    absent='./test_service_client bootlens/config absent && ./test_service_client bootlens/worker absent'
    validate_supervisor(h.command([*ssh,f'cd {guest}/supervisor && {absent} && ./test_supervisor native && {absent}'],run,'supervisor-qnx',120),True)
    print('QNX_SUPERVISOR: PASS (37 scenarios)',flush=True)
    validate_plans(h.command([*ssh,f'cd {guest}/plans && sh run-plans.sh'],run,'plans-qnx',120))
    print('QNX_PLANS: PASS (5 scenarios)',flush=True)
    h.command([*ssh,f'cd {guest}/events && sh run-events.sh'],run,'events-qnx',180)
    e.check_collection(inputs,run/'events-qnx.log')
    text=h.command([*ssh,f'cd {guest} && {absent} && ./test_service_client bootlens/probe_test absent'],run,'extended-absence',40)
    if text.splitlines()!=['ABSENCE_OK']*3: raise h.HarnessError('final endpoint absence not established')
    print('QNX_FINAL_CLEANUP: PASS (3 endpoints absent)',flush=True)


def write_manifest(run: Path) -> None:
    paths=sorted(p for p in run.rglob('*') if p.is_file() and p.name!='evidence-checksums.sha256')
    with (run/'evidence-checksums.sha256').open('x') as out:
        for p in paths:
            if p.is_symlink(): raise h.HarnessError('unexpected evidence symlink')
            out.write(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(run)}\n')


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--work-root',type=Path,default=Path(os.environ.get('BOOTLENS_WORK_ROOT','~/bootlens-local')))
    p.add_argument('--guest-ip',default=os.environ.get('BOOTLENS_QNX_IP'))
    p.add_argument('--ssh-key',type=Path,default=os.environ.get('BOOTLENS_SSH_KEY'))
    a=p.parse_args()
    try:
        if not a.guest_ip or not a.ssh_key: raise h.HarnessError('explicit guest IP and SSH key required')
        ip=str(ipaddress.IPv4Address(a.guest_ip));key=a.ssh_key.expanduser().resolve(strict=True)
        if not key.is_file(): raise h.HarnessError('SSH key must be a file')
        if not os.environ.get('QNX_HOST') or not os.environ.get('QNX_TARGET'): raise h.HarnessError('source QNX SDP first')
        root=a.work_root.expanduser().resolve()
        if root==ROOT or ROOT in root.parents: raise h.HarnessError('work root must be outside repository')
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        run=Path(tempfile.mkdtemp(prefix='m3.9-run.',dir=root)); print('RUN_DIR:',run,flush=True)
        (run/'base-commit.txt').write_text(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True,timeout=10))
        inputs=source_hashes();(run/'source-checksums.sha256').write_text(inputs)
        h.build(run);build_extra(run);h.integrate(run,ip,key);integrate_extra(run,ip,key)
        if source_hashes()!=inputs: raise h.HarnessError('source inputs changed')
        (run/'checkpoint-status.txt').write_text('M3_CHECKPOINT: PASS\n',encoding='ascii')
        write_manifest(run)
        print('M3_CHECKPOINT: PASS',flush=True);return 0
    except Exception as exc:
        print('M3_CHECKPOINT: ERROR:',exc,file=sys.stderr);return 2


if __name__=='__main__': raise SystemExit(main())

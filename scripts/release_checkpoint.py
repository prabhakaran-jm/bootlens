"""M5.6 local end-to-end acceptance; never upload actual QNX evidence."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import abc_checkpoint as abc
import edge_checkpoint as edge
from bootlens.compare import compare
from bootlens.gate import gate
from bootlens.qualification import qualify
from bootlens.sdk_identity import validate_identity
from bootlens.run_workspace import create_workspace, write_private, _root_fd
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CASES = abc.CASES + edge.CASES
EXPECTED = {
    'faulty': ('FAIL', 1, 2, 0, 0, {'INVALID_RESPONSE', 'PREREQUISITE_FAILED'}),
    'corrected': ('PASS', 0, 0, 2, 1, set()),
    'delayed': ('FAIL', 1, 2, 0, 0, {'IPC_TIMEOUT', 'PREREQUISITE_FAILED'}),
    'missing': ('FAIL', 1, 2, 0, 0, {'MISSING_SERVICE', 'PREREQUISITE_FAILED'}),
    'early-launch': ('FAIL', 1, 1, 2, 0, {'DEPENDENCY_ORDER_VIOLATION'}),
}
require, same, digest, _read = abc.require, abc.same, abc.digest, abc._read


def sources(repo):
    # Keep the frozen design and all exercised source/tests, excluding progress tracker.
    names = {line.split('  ',1)[1] for line in edge.source_hashes(repo).decode().splitlines()}
    for pattern in ('scripts/*.py', 'tests/native/*', 'schemas/*.md', '.github/workflows/*.yml'):
        names.update(p.relative_to(repo).as_posix() for p in repo.glob(pattern) if p.is_file())
    names.add('requirements-dev.txt')
    return ''.join(f'{digest((repo/n).read_bytes())}  {n}\n' for n in sorted(names)).encode()


def load_call(checkpoint, name):
    raw = _read(checkpoint/f'{name}.json')
    rc = int(_read(checkpoint/f'{name}.exit',32).decode('ascii'))
    value = json.loads(raw)
    require(type(value) is dict and type(value.get('exit_code')) is int and value['exit_code']==rc,
            f'{name}: CLI exit mismatch')
    _read(checkpoint/f'{name}.stderr')
    return rc,value


def invoke(cli, repo, root, checkpoint, name, args):
    # The owned runner has its own deadlines; no outer timeout which could orphan QEMU.
    with abc._new_stream(checkpoint/f'{name}.json') as out, abc._new_stream(checkpoint/f'{name}.stderr') as err:
        proc = subprocess.run([cli,*args,'--work-root',str(root),'--json'],cwd=repo,
                              stdin=subprocess.DEVNULL,stdout=out,stderr=err,check=False,umask=0o077)
    write_private(checkpoint/f'{name}.exit',f'{proc.returncode}\n'.encode())
    return load_call(checkpoint,name)


def verify_runs(root, checkpoint):
    rows = {}
    for variant in CASES:
        rc, value = load_call(checkpoint,variant)
        verifier = abc.verify_case if variant in abc.CASES else edge.verify_case
        rows[variant] = verifier(root,variant,rc,value)
    edge.compare_cases({v:rows[v] for v in abc.CASES},{v:rows[v] for v in edge.CASES})
    env = rows['baseline']['manifest_comparable']['environment']
    validate_identity(env['sdk'],env['tools'])
    return rows


def check_gate(record, rc, variant, a, b, validator):
    validator.validate(record)
    verdict, code, count, ready, satisfied, blockers = EXPECTED[variant]
    require(rc==code and record['verdict']==verdict and record['release_authorised'] is (code==0), 'Unexpected gate verdict: '+variant)
    require(record['baseline_run_id']==a.name and record['candidate_run_id']==b.name, 'Gate identity mismatch')
    coverage = record['coverage']
    require(coverage['runtime_verified'] is True and coverage['source_kind']=='actual_qnx' and coverage['comparison']=='VERIFIED', 'Unverified coverage')
    require(coverage['required_services']==['config','worker'] and len(coverage['ready_required_services'])==ready and coverage['declared_edges']==1 and coverage['satisfied_edges']==satisfied, 'Wrong gate coverage')
    require(len(record['regressions'])==count and {d['code'] for d in record['reasons'] if d['blocking']}==blockers, 'Wrong gate regressions or diagnostics')
    require(same(record,gate(a,b)), 'Gate differs from fresh evidence evaluation')
    require(_read(b/'gate.json')==abc.canonical_json(record), 'Persisted gate differs')
    return {'verdict':verdict,'exit_code':code,'release_authorised':code==0,'regressions':count,'ready':ready,'satisfied_edges':satisfied,'blocking_codes':sorted(blockers)}


def invalid_cases(a,b,c,g):
    return {'mixed-evidence': (a,g), 'missing-baseline':(None,b),
            'invalid-baseline':(b,c), 'self-comparison':(a,a)}


def pair(command,a,b):
    return [command,*(['--baseline',a.name] if a is not None else []), '--candidate',b.name]


def check_error(record,rc,validator):
    validator.validate(record)
    require(rc==2 and record['verdict']=='ERROR' and record['release_authorised'] is False and
            record['coverage']['runtime_verified'] is False and record['coverage']['comparison']=='UNVERIFIED' and
            not record['regressions'] and not record['evidence_refs'], 'Invalid evidence authorised or verified')


def inspect(repo, root, checkpoint):
    validator = Draft202012Validator(json.loads((repo/'schemas/gate-v1.schema.json').read_bytes()))
    rows = verify_runs(root,checkpoint)
    paths = {v:Path(r['workspace']) for v,r in rows.items()}
    a,b,c = (paths[v] for v in abc.CASES)
    rc,q = load_call(checkpoint,'qualify')
    require(rc==0 and q['qualification']=='QUALIFIED' and same(q,qualify(a)), 'Actual baseline not qualified')
    result = {}
    for v in EXPECTED:
        candidate = paths[v]
        rc,comparison = load_call(checkpoint,v+'-compare')
        require(rc==0 and comparison['status']=='COMPARED' and comparison['release_authorised'] is False and same(comparison,compare(a,candidate)), 'Comparison mismatch: '+v)
        rc,record = load_call(checkpoint,v+'-gate')
        result[v] = check_gate(record,rc,v,a,candidate,validator)
        repeat_rc,repeat = load_call(checkpoint,v+'-repeat')
        require(rc==repeat_rc and same(record,repeat), 'Non-deterministic gate: '+v)
    gid = _read(checkpoint/'invalid-id.txt',128).decode('ascii').strip()
    g = root/'runs'/gid
    require(g.parent==root/'runs' and g.resolve(strict=True)==g and gid not in {r['run_id'] for r in rows.values()}, 'Invalid fixture identity')
    require(_read(g/'manifest.json')==_read(c/'manifest.json') and _read(g/'serial.log')==_read(b/'serial.log'), 'Mixed fixture changed')
    require(not (g/'gate.json').exists() and not (a/'gate.json').exists(), 'Invalid or baseline workspace received verdict')
    errors = {}
    for name,(aa,bb) in invalid_cases(a,b,c,g).items():
        rc,record = load_call(checkpoint,name)
        check_error(record,rc,validator)
        require(record['baseline_run_id']==(aa.name if aa else None) and record['candidate_run_id']==bb.name, 'Error identity mismatch')
        require(same(record,gate(aa,bb)), 'Error differs from fresh evidence evaluation')
        errors[name] = sorted({d['code'] for d in record['reasons']})
    return {'schema_version':1,'scope':'actual_local_m5_checkpoint_only','status':'PASS','exit_code':0,
            'source_commit':_read(checkpoint/'source-commit.txt',128).decode('ascii').strip(),
            'runs':rows,'baseline_qualification':q,'gates':result,'invalid_fixture_id':gid,'errors':errors,
            'publication_authorised':False}


def ledger(checkpoint):
    names=['source-commit.txt','source-checksums.sha256','invalid-id.txt','summary.json']
    calls=[*CASES,'qualify',*invalid_cases(None,None,None,None)]
    calls += [v+'-'+kind for v in EXPECTED for kind in ('compare','gate','repeat')]
    names += [f'{name}.{ext}' for name in calls for ext in ('json','stderr','exit')]
    return ''.join(f'{digest(_read(checkpoint/n))}  {n}\n' for n in sorted(names)).encode()


def execute(repo, root):
    require(bool(os.environ.get('BOOTLENS_QSC')), 'Set BOOTLENS_QSC for known SDK metadata')
    cli=shutil.which('bootlens'); require(cli is not None,'Activate the BootLens venv')
    with _root_fd(root,repo):
        require(not (root/'runs').exists() and not (root/'preflight').exists(), 'Use a fresh private work root')
        cp=Path(tempfile.mkdtemp(prefix='m5.6-release.',dir=root))
    print('CHECKPOINT_DIR:',cp,flush=True)
    src=sources(repo); commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,timeout=10)
    write_private(cp/'source-checksums.sha256',src);write_private(cp/'source-commit.txt',commit)
    for v in CASES:
        print('START_VARIANT:',v,flush=True)
        rc,record=invoke(cli,repo,root,cp,v,['run','--contract',abc.CONTRACT,'--startup',abc.VARIANTS[v],'--variant',v])
        verifier=abc.verify_case if v in abc.CASES else edge.verify_case
        row=verifier(root,v,rc,record)
        env=row['manifest_comparable']['environment'];validate_identity(env['sdk'],env['tools'])
        print('RUN:',v,row['run_id'],row['status'],flush=True)
    rows=verify_runs(root,cp); paths={v:Path(r['workspace']) for v,r in rows.items()}
    a,b,c=(paths[v] for v in abc.CASES)
    rc,q=invoke(cli,repo,root,cp,'qualify',['qualify','--baseline',a.name])
    require(rc==0 and q['qualification']=='QUALIFIED' and same(q,qualify(a)), 'Baseline qualification failed')
    print('BASELINE_QUALIFICATION: PASS',flush=True)
    # G is an intentionally invalid, incomplete test fixture. Never alter A-F.
    g=create_workspace(root,repo).path
    write_private(g/'manifest.json',_read(c/'manifest.json'))
    write_private(g/'serial.log',_read(b/'serial.log'))
    write_private(cp/'invalid-id.txt',(g.name+'\n').encode())
    validator=Draft202012Validator(json.loads((repo/'schemas/gate-v1.schema.json').read_bytes()))
    for name,(aa,bb) in invalid_cases(a,b,c,g).items():
        rc,record=invoke(cli,repo,root,cp,name,pair('gate',aa,bb));check_error(record,rc,validator)
        print('NEGATIVE:',name,'ERROR / 2',flush=True)
    # Evaluate valid candidates after negatives so their latest records are correct.
    for v in EXPECTED:
        candidate=paths[v]
        rc,r=invoke(cli,repo,root,cp,v+'-compare',pair('compare',a,candidate))
        require(rc==0 and r['status']=='COMPARED','Comparison failed: '+v)
        rc,r=invoke(cli,repo,root,cp,v+'-gate',pair('gate',a,candidate))
        checked=check_gate(r,rc,v,a,candidate,validator)
        inode=(candidate/'gate.json').stat().st_ino
        repeat_rc,repeat=invoke(cli,repo,root,cp,v+'-repeat',pair('gate',a,candidate))
        require(rc==repeat_rc and same(r,repeat) and (candidate/'gate.json').stat().st_ino==inode,'Repeated gate changed')
        print('GATE:',v,checked['verdict'],checked['exit_code'],'REGRESSIONS:',checked['regressions'],flush=True)
    summary=inspect(repo,root,cp)
    require(same(summary['runs'],rows),'Original run evidence changed')
    require(sources(repo)==src and subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,timeout=10)==commit,'Source changed during checkpoint')
    write_private(cp/'summary.json',abc.canonical_json(summary))
    write_private(cp/'checkpoint-checksums.sha256',ledger(cp))
    print('SIX_ACTUAL_RUNS: PASS\nINVALID_FIXTURE_G: PASS\nM5.6_ACCEPTANCE: PASS',flush=True)
    return cp


def verify_checkpoint(repo,root,cp):
    require(cp.parent==root and cp.name.startswith('m5.6-release.') and cp.resolve(strict=True)==cp,'Invalid checkpoint path')
    with _root_fd(root,repo):
        src=_read(cp/'source-checksums.sha256')
        require(src==sources(repo),'Historical source differs')
        require(_read(cp/'checkpoint-checksums.sha256')==ledger(cp),'Checkpoint checksum mismatch')
        result=inspect(repo,root,cp)
        require(_read(cp/'summary.json')==abc.canonical_json(result),'Summary mismatch')
        require(src==sources(repo),'Source changed during revalidation')
        return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument('--work-root',type=Path,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-local-qnx',action='store_true')
    mode.add_argument('--verify-checkpoint',type=Path)
    args=p.parse_args(argv);os.umask(0o077)
    try:
        if args.verify_checkpoint:
            verify_checkpoint(ROOT,args.work_root,args.verify_checkpoint)
            print('M5.6_CHECKPOINT_REVALIDATION: PASS')
        else:execute(ROOT,args.work_root)
    except (Exception,KeyboardInterrupt) as exc:
        print('M5.6_ACCEPTANCE: ERROR:',exc or type(exc).__name__,file=sys.stderr,flush=True);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())

#!/usr/bin/env python3
"""M3.8 controlled producer test oracle, NOT the M4 serial parser/gate."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import uuid
import jsonschema
from bootlens.execution_plan import build_plan
from bootlens.run_plan import bind_run_plan
from bootlens.workspace import snapshot_inputs, sha256_bytes, canonical_json

ROOT = Path(__file__).resolve().parents[1]
CASES = ('healthy', 'broken', 'early', 'delayed', 'missing', 'invalid-plan', 'inject', 'force')
FILES = {'healthy':'healthy.sh','broken':'broken.sh','early':'early-worker.sh','delayed':'delayed.sh','missing':'missing.sh'}


def generate(out: Path) -> None:
    out.mkdir(mode=0o700, exist_ok=False)
    for name in CASES:
        plan = build_plan(snapshot_inputs(ROOT, 'examples/contracts/startup.json',
            [f'examples/startup/{FILES.get(name, "healthy.sh")}']))
        run_id = str(uuid.uuid4())
        # Test identity only, not an M4 build manifest or actual boot provenance.
        wire = bind_run_plan(plan, run_id, plan.manifest_sha256)
        if name == 'invalid-plan':
            wire = wire.split(b'\n', 1)[0] + b'\nINVALID\n'
        (out / f'{name}.run').write_bytes(wire)
        meta = {'run_id':run_id,'manifest_sha256':plan.manifest_sha256,
                'contract_sha256':plan.manifest['contract_sha256'],'config_sha256':plan.manifest['config_sha256'],
                'run_plan_sha256':sha256_bytes(wire)}
        (out / f'{name}.identity.json').write_bytes(canonical_json(meta))
        (out / f'{name}.manifest.json').write_bytes(plan.manifest_bytes)


def expected(name: str, identity: dict) -> tuple[list[dict], int]:
    events = []
    def add(kind, **kw):
        events.append({'v':1,'run_id':identity['run_id'],'seq':len(events)+1,'kind':kind,
                       'manifest_sha256':identity['manifest_sha256'],**kw})
    def launch(s): add('service_launch', service_id=s)
    def channel(s): add('channel_found', service_id=s)
    def readiness(s, reason='FUNCTIONAL_RESPONSE_OK', actual=42):
        add('readiness', service_id=s, verdict='PASS' if reason=='FUNCTIONAL_RESPONSE_OK' else 'FAIL', reason=reason, expected=42, actual=actual)
    add('run_begin', contract_sha256=identity['contract_sha256'],config_sha256=identity['config_sha256'])
    code=0; cleanup='COMPLETE'
    if name=='invalid-plan':
        add('run_error',reason='INTERNAL_ERROR',service_id=None);code=2
    elif name=='inject':
        launch('config');add('run_error',reason='PROBE_RESULT_INVALID',service_id='config');code=2
    else:
        launch('config')
        if name=='early': launch('worker')
        if name!='missing': channel('config')
        reason, actual = {'broken':('INVALID_RESPONSE',41),'delayed':('IPC_TIMEOUT',None),'missing':('MISSING_SERVICE',None)}.get(name,('FUNCTIONAL_RESPONSE_OK',42))
        readiness('config',reason,actual)
        if name in ('broken','delayed','missing'):
            add('service_blocked',service_id='worker',prerequisite_id='config',reason='PREREQUISITE_FAILED');code=1
        else:
            if name!='early': launch('worker')
            channel('worker');readiness('worker')
            if name=='early': code=1
            if name=='force':
                add('run_error',reason='CLEANUP_ERROR',service_id=None);code=2;cleanup='FAILED'
    add('run_end',summary=('PASS','FAIL','ERROR')[code],cleanup=cleanup)
    return events,code


def _pairs(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise ValueError('duplicate field')
        d[k]=v
    return d


def check_case(name: str, identity: dict, raw: bytes, rc: int) -> None:
    wanted, code=expected(name,identity)
    if rc!=code or len(raw)>16384 or not raw.endswith(b'\n'):
        raise ValueError(f'{name}: invalid exit status or framing')
    validator=jsonschema.Draft202012Validator(json.loads((ROOT/'schemas/event-v1.schema.json').read_bytes()))
    rows=[]
    for line in raw.split(b'\n')[:-1]:
        if len(line)>4096 or not line.startswith(b'BOOTLENS/1 '): raise ValueError(f'{name}: unexpected line')
        obj=json.loads(line[11:].decode('ascii'), object_pairs_hook=_pairs)
        validator.validate(obj)
        # Exact canonical data equality including integer vs bool/float types.
        rows.append(obj)
    if canonical_json(rows)!=canonical_json(wanted): raise ValueError(f'{name}: unexpected observations or identity')


def check_collection(folder: Path, log: Path) -> None:
    raw=log.read_bytes()
    if len(raw)>131072 or not raw.endswith(b'\n'): raise ValueError('invalid collection framing')
    lines=iter(raw.splitlines(keepends=True));ids=set()
    def need(expected_line):
        if next(lines,None)!=expected_line: raise ValueError(f'expected {expected_line!r}')
    for name in CASES:
        native=name not in ('inject','force')
        if native: need(b'ABSENCE_OK\n');need(b'ABSENCE_OK\n')
        need(f'EVENT_BEGIN {name}\n'.encode())
        rows=[];end=f'EVENT_END {name} '.encode()
        for line in lines:
            if line.startswith(end):
                rc=int(line[len(end):].strip());break
            rows.append(line)
        else: raise ValueError('missing case end')
        ident=json.loads((folder/f'{name}.identity.json').read_bytes())
        if ident['run_id'] in ids or sha256_bytes((folder/f'{name}.run').read_bytes())!=ident['run_plan_sha256'] or sha256_bytes((folder/f'{name}.manifest.json').read_bytes())!=ident['manifest_sha256']:
            raise ValueError('identity or source mismatch')
        ids.add(ident['run_id']);check_case(name,ident,b''.join(rows),rc)
        if native: need(b'ABSENCE_OK\n');need(b'ABSENCE_OK\n')
        print(f'EVENT_TEST {name} PASS')
    need(b'EVENT_COLLECTION: COMPLETE\n')
    if next(lines,None) is not None: raise ValueError('trailing collection output')
    print('EVENT_HARNESS: PASS (8 scenarios)')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('generate','check'));p.add_argument('directory',type=Path);p.add_argument('log',type=Path,nargs='?');a=p.parse_args()
    if a.action=='generate' and a.log is None: generate(a.directory);print('EVENT_INPUTS: PASS (8 scenarios)')
    elif a.action=='check' and a.log is not None: check_collection(a.directory,a.log)
    else: p.error('generate DIRECTORY | check DIRECTORY LOG')

if __name__=='__main__': main()

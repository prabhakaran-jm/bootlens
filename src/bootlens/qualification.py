"""M5.1: revalidate baseline eligibility and conservative local compatibility."""
from __future__ import annotations

import os
from pathlib import Path
import uuid

from .analysis import analyse
from .build_manifest import CONTRACT, VARIANTS, verify_prepared
from .evidence import EvidenceError, verify_evidence
from .sdk_identity import validate_identity, SDKIdentityError
from .workspace import canonical_json

COMPARABLE = ('schema_version','parser_version','protocol_version','scenario_id',
              'contract_sha256','target_arch','fixture_family','vm','environment',
              'build_policy','native_sources')


def _require(ok, code, message):
    if not ok:
        raise EvidenceError(code,message)


def _reason(code,message):
    return {'code':code,'message':message,'severity':'ERROR','blocking':True,'service_id':None,'source_refs':[]}


def _uuid(value):
    return type(value) is str and str(uuid.UUID(value))==value


def resolve_run(repo, root, run_id):
    """Read-only UUID lookup under explicit local work root; no arbitrary paths."""
    try:
        _require(_uuid(run_id),'INVALID_INPUT','Canonical run UUID required')
        root = Path(root)
        repo = Path(repo).resolve(strict=True)
        _require(root.is_absolute() and '..' not in root.parts and not str(root).startswith('//') and root.resolve(strict=True)==root,
                 'INVALID_PATH','Existing canonical absolute private work root required')
        _require(root!=repo and repo not in root.parents and root not in repo.parents and not any(os.path.lexists(p/'.git') for p in (root,*root.parents)),
                 'INVALID_PATH','Work root must be outside Git and separate from repository')
        return root/'runs'/run_id
    except (ValueError,OSError,TypeError) as exc:
        if isinstance(exc,EvidenceError): raise
        raise EvidenceError('INVALID_INPUT','Invalid run UUID or missing private root') from exc


def _load(path):
    p=verify_prepared(Path(path))
    result=verify_evidence(p.workspace.path)
    record=result['evidence']; m=p.manifest
    _require(record['run_id']==p.workspace.run_id and record['manifest_sha256']==p.manifest_sha256 and record['variant']==m['variant'], 'IDENTITY_MISMATCH','Evidence identity differs from retained manifest')
    _require(record['source_kind']=='actual_qnx','SYNTHETIC_EVIDENCE','Actual local QNX evidence required')
    _require(result['runtime_verified'] is True and result['status'] in ('PASS','FAIL') and result['exit_code']=={'PASS':0,'FAIL':1}[result['status']] and record['runner']['cleanup']=='COMPLETE' and record['runner']['outcome']=='completed' and result['release_authorised'] is False,
             'INVALID_EVIDENCE','Complete verified runtime evidence required')
    try:
        validate_identity(m['environment']['sdk'],m['environment']['tools'])
    except SDKIdentityError as exc:
        raise EvidenceError('INCOMPATIBLE_COMPARISON',str(exc)) from exc
    static=analyse(p.workspace.path/'input',CONTRACT,[VARIANTS[m['variant']]])
    _require(static['exit_code']==0 and static['static_status'] in ('OK','WARN') and static['input_manifest_sha256']==m['input_manifest_sha256'], 'INVALID_EVIDENCE','Mandatory retained static scope is not verified')
    return p,result


def qualification_error(run_id,code,message):
    return {'schema_version':1,'baseline_run_id':run_id,'qualification':'ERROR','exit_code':2,
            'reasons':[_reason(code,message[:4096])],'evidence_refs':{}}


def _qualification(p,result):
    _require(p.manifest['variant']=='baseline','BASELINE_NOT_QUALIFIED','Registered baseline variant required')
    status=result['status']
    return {'schema_version':1,'baseline_run_id':p.workspace.run_id,
            'qualification':'QUALIFIED' if status=='PASS' else 'NOT_QUALIFIED',
            'exit_code':0 if status=='PASS' else 1,'reasons':result['evidence']['diagnostics'],
            'evidence_refs':{'manifest':'manifest.json','evidence':'evidence.json','binding':'evidence-binding.json','serial':'serial.log','runner':'runner.json'}}


def qualify(path):
    """Never trusts a stored flag; read-only own-contract baseline eligibility."""
    run_id=None
    try:
        path=Path(path)
        if _uuid(path.name): run_id=path.name
        return _qualification(*_load(path))
    except EvidenceError as exc:
        return qualification_error(run_id,exc.code,str(exc))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,OverflowError,RecursionError) as exc:
        return qualification_error(run_id,'INVALID_EVIDENCE',str(exc) or type(exc).__name__)


def qualify_id(repo,root,run_id):
    try:
        return qualify(resolve_run(repo,root,run_id))
    except EvidenceError as exc:
        return qualification_error(None,exc.code,str(exc))


def require_compatible(baseline_path,candidate_path):
    """Revalidate both runs; return loaded evidence only if comparison is valid.

    Not a release verdict. Candidate FAIL does not prevent valid comparison.
    """
    bp,br=_load(baseline_path)
    _require(_qualification(bp,br)['qualification']=='QUALIFIED','BASELINE_NOT_QUALIFIED','Baseline own-contract readiness did not pass')
    cp,cr=_load(candidate_path)
    a,b=bp.manifest,cp.manifest
    _require(a['run_id']!=b['run_id'],'IDENTITY_MISMATCH','Baseline and candidate must be distinct runs')
    for key in COMPARABLE:
        _require(canonical_json(a[key])==canonical_json(b[key]),'INCOMPATIBLE_COMPARISON','Different required comparison field: '+key)
    _require(br['evidence']['ifs_sha256']!=cr['evidence']['ifs_sha256'] and bp.binding['bound_plan_sha256']!=cp.binding['bound_plan_sha256'], 'IDENTITY_MISMATCH','Fresh run-bound IFS and plan required')
    sa=(bp.workspace.path/'runtime/disk.raw').stat(); sb=(cp.workspace.path/'runtime/disk.raw').stat()
    _require((sa.st_dev,sa.st_ino)!=(sb.st_dev,sb.st_ino),'IDENTITY_MISMATCH','Independent writable disks required')
    return bp,br,cp,cr


def compatibility(baseline_path,candidate_path):
    """Diagnostic read-only compatibility API, for the M5.2 comparator."""
    try:
        bp,br,cp,cr=require_compatible(baseline_path,candidate_path)
        return {'schema_version':1,'status':'COMPATIBLE','exit_code':0,
                'baseline_run_id':bp.workspace.run_id,'candidate_run_id':cp.workspace.run_id,
                'candidate_readiness':cr['status'],'reasons':[],'release_authorised':False}
    except EvidenceError as exc:
        reason=_reason(exc.code,str(exc))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,OverflowError,RecursionError) as exc:
        reason=_reason('INVALID_EVIDENCE',(str(exc) or type(exc).__name__)[:4096])
    return {'schema_version':1,'status':'ERROR','exit_code':2,'baseline_run_id':None,'candidate_run_id':None,
            'candidate_readiness':'ERROR','reasons':[reason],'release_authorised':False}

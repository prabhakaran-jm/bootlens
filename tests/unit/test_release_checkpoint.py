"""M5.6 harness tests; all guest/build boundaries simulated, never real QNX."""
import copy
import json
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator
from bootlens import evidence as ev, release_cli as rc
from bootlens.qualification import qualify_id
from bootlens.run_workspace import create_workspace, write_private
from bootlens.workspace import canonical_json
from test_compare import make
from test_sdk_qualification import known, context

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import release_checkpoint as cp

ROOT=Path(__file__).resolve().parents[2]


def test_checkpoint_roundtrip(make,known,monkeypatch):
    repo,root,report,env=known
    monkeypatch.setenv('BOOTLENS_QSC',env['BOOTLENS_QSC'])
    orig=cp.shutil.which
    monkeypatch.setattr(cp.shutil,'which',lambda name,*a,**k:'/mock/bootlens' if name=='bootlens' else orig(name,*a,**k))
    monkeypatch.setattr(cp.subprocess,'check_output',lambda *a,**k:b'a'*40+b'\n')
    calls=[]
    def invoke(cli,repo_arg,root_arg,checkpoint,name,args):
        assert repo_arg==ROOT and root_arg==root
        calls.append(name)
        command=args[0]
        if command=='run':
            v=args[args.index('--variant')+1]; path=make(v)
            verified=ev.verify_evidence(path); e,r=verified['evidence'],verified['runtime']
            pre=create_workspace(root,repo,purpose='preflight').path
            write_private(pre/'preflight.json',canonical_json({**report,'workspace':str(pre)}))
            value={'schema_version':1,'scope':'own_contract_only','status':verified['status'],
                   'candidate_readiness':verified['status'],'exit_code':verified['exit_code'],'stage':'complete',
                   'variant':v,'run_id':path.name,'workspace':str(path),'preflight_workspace':str(pre),
                   'manifest_sha256':e['manifest_sha256'],'source_kind':'actual_qnx','runtime_verified':True,
                   'release_authorised':False,'diagnostics':e['diagnostics'],'services':r['services'],'evidence_refs':cp.abc.REFS}
        else:
            a=args[args.index('--baseline')+1] if '--baseline' in args else None
            b=args[args.index('--candidate')+1] if '--candidate' in args else None
            value=qualify_id(ROOT,root,a) if command=='qualify' else rc.compare_id(ROOT,root,a,b) if command=='compare' else rc.gate_id(ROOT,root,a,b)
        code=value['exit_code']
        write_private(checkpoint/f'{name}.json',canonical_json(value));write_private(checkpoint/f'{name}.stderr',b'');write_private(checkpoint/f'{name}.exit',f'{code}\n'.encode())
        return cp.load_call(checkpoint,name)
    monkeypatch.setattr(cp,'invoke',invoke)
    checkpoint=cp.execute(ROOT,root)
    assert len(calls)==26
    result=cp.verify_checkpoint(ROOT,root,checkpoint)
    assert len(calls)==26
    assert len(result['runs'])==6 and len(result['gates'])==5 and len(result['errors'])==4
    assert result['gates']['corrected']['release_authorised'] is True
    assert result['gates']['early-launch']['ready']==2 and result['gates']['early-launch']['verdict']=='FAIL'
    assert len((checkpoint/'checkpoint-checksums.sha256').read_text().splitlines())==82
    # Checkpoint edits must be rejected without evaluating any new runs.
    with (checkpoint/'faulty-repeat.json').open('ab') as stream:stream.write(b'changed')
    with pytest.raises(cp.abc.CheckpointError,match='checksum'):cp.verify_checkpoint(ROOT,root,checkpoint)


@pytest.mark.parametrize('raw,exit_text',[(b'{}',b'0\n'),(b'{"exit_code":false}',b'0\n'),(b'{"exit_code":1}',b'0\n'),(b'[]',b'0\n'),(b'not json',b'0\n')])
def test_bad_cli(tmp_path,raw,exit_text):
    write_private(tmp_path/'test.json',raw);write_private(tmp_path/'test.exit',exit_text);write_private(tmp_path/'test.stderr',b'')
    with pytest.raises((cp.abc.CheckpointError,ValueError)):cp.load_call(tmp_path,'test')


def test_requires_sdk(tmp_path,monkeypatch):
    monkeypatch.delenv('BOOTLENS_QSC',raising=False)
    with pytest.raises(cp.abc.CheckpointError,match='BOOTLENS_QSC'):cp.execute(ROOT,tmp_path/'private')
    assert not (tmp_path/'private').exists()


def test_requires_fresh_root(tmp_path,monkeypatch):
    root=tmp_path/'private';root.mkdir(mode=0o700);(root/'runs').mkdir()
    monkeypatch.setenv('BOOTLENS_QSC','/mock/qsc');monkeypatch.setattr(cp.shutil,'which',lambda name:'/mock/bootlens')
    with pytest.raises(cp.abc.CheckpointError,match='fresh'):cp.execute(ROOT,root)


def test_invalid_checkpoint_path(tmp_path):
    with pytest.raises(cp.abc.CheckpointError,match='Invalid checkpoint'):cp.verify_checkpoint(ROOT,tmp_path,tmp_path/'other')


@pytest.mark.parametrize('case',cp.EXPECTED)
def test_gate_policy_table(case):
    verdict,code,count,ready,edges,blockers=cp.EXPECTED[case]
    assert (verdict,code)==(('PASS',0) if case=='corrected' else ('FAIL',1))
    assert count==(0 if case=='corrected' else 1 if case=='early-launch' else 2)
    assert edges==int(case=='corrected')
    assert ready==(2 if case in ('corrected','early-launch') else 0)

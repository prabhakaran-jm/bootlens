"""Host-only reporting checkpoint tests; no QNX SDK or guest required."""
from pathlib import Path
import json
import re
import sys
import pytest
from bootlens.compare import compare
from bootlens.report import render_html
from bootlens.run_workspace import write_private
from bootlens.workspace import canonical_json
from test_report import saved
from test_compare import make
from test_sdk_qualification import known, context

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import report_checkpoint as cp


def record(directory,candidate,variant,g,data):
    directory.mkdir(mode=0o700,exist_ok=True)
    sha=cp.digest(data);path=candidate/f'report-{sha}.html'
    if not path.exists():write_private(path,data)
    r={'status':'GENERATED','exit_code':0,'gate_verdict':g['verdict'],'gate_exit_code':g['exit_code'],
       'gate_release_authorised':g['release_authorised'],'report_sha256':sha,'report_path':str(path)}
    write_private(directory/f'{variant}-report.json',canonical_json(r));write_private(directory/f'{variant}-report.stderr',b'')
    return path

@pytest.mark.parametrize('variant',cp.CASES)
def test_report_pair(make,tmp_path,variant):
    a,b,g=saved(make,variant);c=compare(a,b)
    data=render_html(g,c,scenario='startup-readiness',provenance='actual_qnx')
    # Earlier renderer did not include suggestions; use equivalent host-only fixture.
    old=re.sub(rb'<section id="suggested-investigations">.*?</section>',b'',data,flags=re.S)
    one,two=tmp_path/'old',tmp_path/'new'
    p1=record(one,b,variant,g,old);p2=record(two,b,variant,g,data)
    before=(b/'gate.json').read_bytes()
    first=cp.check_report(one,b,variant,g)
    second=cp.check_report(two,b,variant,g,current=True,comparison=c,scenario='startup-readiness')
    assert first['suggestions']==0 and second['suggestions']==len(cp.release.EXPECTED[variant][-1])
    assert p1.read_bytes()==old and p2.read_bytes()==data and (b/'gate.json').read_bytes()==before
    if variant=='faulty':assert cp.escaping_check(g,c)

@pytest.mark.parametrize('change',[b'<script>alert(1)</script>',b'<img src="https://bad.example">',b'<p onclick="evil()">x</p>',b'<a href="https://bad.example">x</a>',b'<a href="#missing">x</a>',b'<meta http-equiv="refresh" content="0">',b'<p id="gate-verdict">PASS</p>'])
def test_unsafe_html(make,change):
    a,b,g=saved(make,'faulty');data=render_html(g,compare(a,b),scenario='startup-readiness',provenance='actual_qnx')
    with pytest.raises(cp.release.abc.CheckpointError):cp.Page(data.replace(b'</body>',change+b'</body>'))


def test_wrong_gate(make):
    a,b,g=saved(make,'faulty');data=render_html(g,compare(a,b),scenario='startup-readiness',provenance='actual_qnx')
    page=cp.Page(data.replace(b'id="gate-verdict" class="metric bad">FAIL',b'id="gate-verdict" class="metric bad">PASS'))
    with pytest.raises(cp.release.abc.CheckpointError,match='Displayed'):page.check_gate(g)


def test_ledger_shell_order(tmp_path):
    for v in cp.CASES:
        for ext in ('json','stderr'):write_private(tmp_path/f'{v}-report.{ext}',b'fixture')
    names=[line.split('  ')[1] for line in cp.report_ledger(tmp_path).decode().splitlines()]
    assert names==[p.name for ext in ('json','stderr') for p in sorted(tmp_path.glob('*.'+ext))]


def test_checkpoint_roundtrip(tmp_path,monkeypatch):
    root=tmp_path/'private';root.mkdir(mode=0o700)
    repo=tmp_path/'repo';repo.mkdir(); summary={'status':'PASS','publication_authorised':False}
    monkeypatch.setattr(cp,'inspect',lambda *args:summary)
    monkeypatch.setattr(cp.release,'sources',lambda repo:b'source\n')
    monkeypatch.setattr(cp.subprocess,'check_output',lambda *a,**k:b'a'*40+b'\n')
    p=cp.execute(repo,root,None,None,None)
    assert cp.execute(repo,root,None,None,None,verify=p)==p
    assert len((p/'checkpoint-checksums.sha256').read_text().splitlines())==3
    (p/'summary.json').write_bytes(b'changed')
    with pytest.raises(cp.release.abc.CheckpointError,match='changed'):cp.execute(repo,root,None,None,None,verify=p)


def test_full_simulated_checkpoint(make,known,tmp_path,monkeypatch):
    from bootlens import evidence as ev, release_cli as rc
    from bootlens.qualification import qualify_id
    from bootlens.run_workspace import create_workspace
    from bootlens.report import report_id
    repo,root,report,env=known
    release=cp.release; actual_repo=cp.ROOT
    monkeypatch.setenv('BOOTLENS_QSC',env['BOOTLENS_QSC'])
    orig=release.shutil.which
    monkeypatch.setattr(release.shutil,'which',lambda name,*a,**k:'/mock/bootlens' if name=='bootlens' else orig(name,*a,**k))
    monkeypatch.setattr(release.subprocess,'check_output',lambda *a,**k:b'a'*40+b'\n')
    def invoke(cli,repo_arg,root_arg,checkpoint,name,args):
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
                   'release_authorised':False,'diagnostics':e['diagnostics'],'services':r['services'],'evidence_refs':release.abc.REFS}
        else:
            a=args[args.index('--baseline')+1] if '--baseline' in args else None
            b=args[args.index('--candidate')+1] if '--candidate' in args else None
            value=qualify_id(actual_repo,root,a) if command=='qualify' else rc.compare_id(actual_repo,root,a,b) if command=='compare' else rc.gate_id(actual_repo,root,a,b)
        code=value['exit_code']
        write_private(checkpoint/f'{name}.json',canonical_json(value));write_private(checkpoint/f'{name}.stderr',b'');write_private(checkpoint/f'{name}.exit',f'{code}\n'.encode())
        return release.load_call(checkpoint,name)
    monkeypatch.setattr(release,'invoke',invoke)
    m5=release.execute(actual_repo,root)
    summary=json.loads((m5/'summary.json').read_bytes())
    one,two=tmp_path/'m61',tmp_path/'m62'
    for v in cp.CASES:
        candidate=root/'runs'/summary['runs'][v]['run_id']; g=json.loads((candidate/'gate.json').read_bytes())
        r=report_id(actual_repo,root,candidate.name);assert r['status']=='GENERATED'
        data=Path(r['report_path']).read_bytes()
        old=re.sub(rb'<section id="suggested-investigations">.*?</section>',b'',data,flags=re.S)
        record(one,candidate,v,g,old);record(two,candidate,v,g,data)
    for p in (one,two):write_private(p/'checkpoint-checksums.sha256',cp.report_ledger(p))
    checked=cp.execute(actual_repo,root,m5,one,two)
    assert cp.execute(actual_repo,root,m5,one,two,verify=checked)==checked
    result=json.loads((checked/'summary.json').read_bytes())
    assert sum(x['m6_2']['suggestions'] for x in result['reports'].values())==7
    assert result['browser_review']=='manual_required' and result['publication_authorised'] is False
    path=Path(json.loads((two/'faulty-report.json').read_bytes())['report_path'])
    path.write_bytes(path.read_bytes()+b'changed')
    with pytest.raises(cp.release.abc.CheckpointError,match='hash mismatch'):cp.execute(actual_repo,root,m5,one,two,verify=checked)

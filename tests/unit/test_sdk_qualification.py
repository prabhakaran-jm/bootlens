"""Simulated SDK/process fixtures only; no actual QNX execution."""
import json
from pathlib import Path
import pytest
from bootlens import sdk_identity as si, build_manifest as bm, qualification as q
from bootlens import evidence as ev, image_builder as ib
from bootlens.cli import main
from test_image_builder import context
from test_evidence import completed, validate_schema
import test_artifacts
from test_preflight import fake_host, roots, fake_command
from bootlens import preflight as pf

VERSIONS = {si.ROOT_PACKAGE:'8.0.0.00141T202311271501L',si.HOST_PREFIX+'qcc':'8.0.0.00121T202510081309L',si.HOST_PREFIX+'gcc':'12.2.0.01008T202610011452L',si.HOST_PREFIX+'mkifs':'1.3.0.00032T202610012114L',si.HOST_PREFIX+'dumpifs':'1.2.0.00014T202605190942L',si.ROOT_PACKAGE+'.host.mkqnximage':'0.6.0.06031T202610011839L',si.ROOT_PACKAGE+'.target.microkernel.core':'2.8.0.00047T202610300907L'}
RAW = ''.join(f'{p}/{v}\n' for p,v in VERSIONS.items()).encode()


def test_observed_inventory():
    rows=si.parse_inventory(RAW)
    assert rows==sorted([list(x) for x in VERSIONS.items()])
    assert si.parse_inventory(b'\n'.join(reversed(RAW.splitlines()))+b'\n')==rows
    assert si.parse_inventory(RAW.replace(b'\n',b'\r\n'))==rows


@pytest.mark.parametrize('raw',[b'', RAW[:-1], RAW+b'\n', RAW+b'warning\n', RAW+b'\xff\n',RAW+RAW.splitlines()[0]+b'\n', RAW.replace(b'8.0.0.00141T202311271501L',b'unknown'), RAW.split(b'\n',1)[1], b'['+RAW, RAW+b'a/b/c\n', RAW+b'x'*si.INVENTORY_CAP,RAW+b' test/1.0\n'])
def test_bad_inventory(raw):
    with pytest.raises(si.SDKIdentityError): si.parse_inventory(raw)


@pytest.fixture
def known(context,tmp_path):
    repo,work,report,env=context
    sdk=tmp_path/'sdk'; host=sdk/'host/linux/x86_64'; target=sdk/'target/qnx'; common=sdk/'host/common/bin'; local=tmp_path/'host-tools'
    for d in (host/'usr/bin',target,common,local):d.mkdir(parents=True)
    report['sdk'].update(host=str(host),target=str(target))
    for name in si.TOOLS:
        folder=common if name=='mkqnximage' else host/'usr/bin' if name in bm.SDK_TOOLS else local
        file=folder/name; file.write_bytes(name.encode()); file.chmod(0o755)
        report['tools'][name]['path']=str(file)
        report['tools'][name]['version']='12.2.0' if name=='qcc' else '8.2.2' if name in bm.HOST_TOOLS else 'unknown'
    qsc=tmp_path/'qnxsoftwarecenter_clt'; qsc.write_text('#!/bin/sh\n[ "$1" = -destination ] && [ "$2" = '+str(sdk)+' ] && [ "$3" = -listInstalled ] || exit 8\nprintf \'%s\\n\' '+ ' '.join(RAW.decode().splitlines())+'\nprintf "diagnostic\\n" >&2\n');qsc.chmod(0o755)
    env.update(QNX_HOST=str(host),QNX_TARGET=str(target),PATH=':'.join(map(str,(host/'usr/bin',common,local))),BOOTLENS_QSC=str(qsc))
    scratch=tmp_path/'capture';scratch.mkdir(mode=0o700)
    report['sdk'],report['tools']=si.collect_identity(report['sdk'],report['tools'],scratch,env)
    report['checks'].append({'check':'sdk_identity','status':'PASS'})
    assert (scratch/'sdk-packages.txt').read_bytes()==RAW
    assert (scratch/'sdk-packages.stderr').read_bytes()==b'diagnostic\n'
    return context


def test_identity_bound(known):
    repo,work,report,env=known
    p=bm.prepare_run(repo,work,'baseline',report)
    assert bm.verify_prepared(p.workspace.path)==p
    assert p.manifest['environment']['sdk']['identity']['packages']==si.parse_inventory(RAW)
    si.verify_live_tools(p.manifest['environment'],env)
    Path(report['tools']['mkifs']['path']).write_bytes(b'changed')
    assert bm.verify_prepared(p.workspace.path)==p
    with pytest.raises(si.SDKIdentityError,match='changed'):si.verify_live_tools(p.manifest['environment'],env)


@pytest.mark.parametrize('mutation',['empty','missing','duplicate','digest','version','tool_version','unknown_qcc','unknown_qemu','bad_hash','bad_size','escape','extra','boolean','missing_check'])
def test_invalid_metadata(known,mutation):
    repo,work,report,env=known; sdk=report['sdk']; i=sdk['identity']; files=i['executables']
    if mutation=='empty':i['packages']=[]
    elif mutation=='missing':i['packages'].pop(0)
    elif mutation=='duplicate':i['packages'].append(i['packages'][0])
    elif mutation=='digest':i['inventory_sha256']='a'*64
    elif mutation=='version':sdk['package_version']='unknown'
    elif mutation=='tool_version':report['tools']['mkifs']['version']='unknown'
    elif mutation=='unknown_qcc':report['tools']['qcc']['version']='unknown'
    elif mutation=='unknown_qemu':report['tools']['qemu-img']['version']='unknown'
    elif mutation=='bad_hash':files['mkifs']['sha256']='bad'
    elif mutation=='bad_size':files['mkifs']['size_bytes']=True
    elif mutation=='escape':files['mkifs']['resolved_path']='/outside/mkifs'
    elif mutation=='extra':i['extra']=0
    elif mutation=='boolean':i['schema_version']=True
    elif mutation=='missing_check':report['checks'].pop()
    with pytest.raises((ValueError,RuntimeError)):bm.prepare_run(repo,work,'baseline',report)


def test_no_legacy_qualification(context,monkeypatch):
    path=completed(context,monkeypatch);ev.create_evidence(path)
    assert ev.verify_evidence(path)['status']=='PASS'
    r=q.qualify(path);assert r['exit_code']==2 and r['reasons'][0]['code']=='INCOMPATIBLE_COMPARISON'


def test_qualify_and_cli(known,monkeypatch,capsys):
    path=completed(known,monkeypatch);result=ev.create_evidence(path)
    validate_schema(result['evidence'])
    a=q.qualify(path);assert a['qualification']=='QUALIFIED' and a['exit_code']==0,a
    assert a==q.qualify(path)
    assert main(['qualify','--baseline',path.name,'--work-root',str(known[1]),'--json'])==0
    out,err=capsys.readouterr();assert json.loads(out)==a
    assert not (path/'gate.json').exists()
    (path/'serial.log').write_bytes(b'changed')
    assert q.qualify(path)['exit_code']==2


@pytest.mark.parametrize('variant',['faulty','corrected','delayed','missing','early-launch'])
def test_nonbaseline(known,monkeypatch,variant):
    path=completed(known,monkeypatch,variant);ev.create_evidence(path)
    assert q.qualify(path)['qualification']=='ERROR'


@pytest.mark.parametrize('raw_id',['../x','/tmp/x','a','00000000-0000-0000-0000-00000000000A'])
def test_bad_cli_id(known,capsys,raw_id):
    assert main(['qualify','--baseline',raw_id,'--work-root',str(known[1]),'--json'])==2
    assert json.loads(capsys.readouterr().out)['qualification']=='ERROR'


def test_qualification_invalid_args(capsys):
    assert main(['qualify','--json'])==2
    assert json.loads(capsys.readouterr().out)['qualification']=='ERROR'


def test_observed_baseline_failure(known,monkeypatch):
    import test_evidence
    from test_runtime_validation import records
    monkeypatch.setattr(test_evidence,'records',lambda p,v:records(p,'faulty'))
    path=completed(known,monkeypatch);result=ev.create_evidence(path)
    assert result['status']=='FAIL'
    assert q.qualify(path)['qualification']=='NOT_QUALIFIED'
    assert q.qualify(path)['exit_code']==1


def test_compatibility(known,monkeypatch):
    original=test_artifacts.fake_sdk
    def unique_sdk(mp):
        calls=original(mp);old=ib._command
        def wrap(argv,cwd,env,log,timeout):
            old(argv,cwd,env,log,timeout)
            if Path(argv[0]).name=='mkqnximage':
                (cwd/'output/ifs.bin').write_bytes((cwd.parent/'input/bootlens.plan').read_bytes())
        mp.setattr(ib,'_command',wrap);return calls
    monkeypatch.setattr(test_artifacts,'fake_sdk',unique_sdk)
    a=completed(known,monkeypatch);ev.create_evidence(a)
    b=completed(known,monkeypatch,'faulty');ev.create_evidence(b)
    r=q.compatibility(a,b);assert r['status']=='COMPATIBLE' and r['candidate_readiness']=='FAIL' and not r['release_authorised'],r
    assert q.compatibility(a,a)['exit_code']==2
    assert q.compatibility(b,a)['exit_code']==2
    report=known[2]; identity=report['sdk']['identity']; rows=identity['packages']; rows.append(['other.package','1.0']); rows.sort();identity['inventory_sha256']=si._hash(rows)
    c=completed(known,monkeypatch,'corrected');ev.create_evidence(c)
    assert q.compatibility(a,c)['reasons'][0]['code']=='INCOMPATIBLE_COMPARISON'


def test_missing_baseline(known,capsys):
    known[1].mkdir(mode=0o700)
    assert main(['qualify','--baseline','00000000-0000-0000-0000-000000000001','--work-root',str(known[1]),'--json'])==2
    assert json.loads(capsys.readouterr().out)['qualification']=='ERROR'


@pytest.mark.parametrize('mode',['invalid','query_failure'])
def test_opt_in_preflight_failure(fake_host,monkeypatch,mode):
    repo,root,env=fake_host
    monkeypatch.setattr(pf,'command',fake_command)
    env[si.QSC_ENV]='relative'
    if mode=='query_failure':
        def failed(*args): raise si.SDKIdentityError('SDK inventory query failed')
        monkeypatch.setattr(pf,'collect_identity',failed)
    report=pf.preflight(repo,root,env=env)
    assert report['status']=='ERROR' and report['exit_code']==2
    assert report['checks'][-1]['check']=='sdk_identity'
    assert report['checks'][-1]['status']=='ERROR'
    assert 'identity' not in report['sdk']
    assert not (root/'runs').exists()

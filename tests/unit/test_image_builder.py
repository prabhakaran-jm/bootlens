"""Simulated SDK orchestration; no test claims a real image or guest boot."""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest
from bootlens import build_manifest as bm
from bootlens import image_builder as ib
from bootlens.workspace import canonical_json

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture
def context(tmp_path):
    repo = tmp_path/'repo'
    for name in ('examples', 'native'):
        shutil.copytree(ROOT/name, repo/name)
    report = {'schema_version': 1, 'scope': 'host_preflight_only', 'status': 'PASS',
              'exit_code': 0, 'target_arch': 'x86_64', 'runtime_verified': False,
              'release_authorised': False, 'checks': [{'check': c, 'status': 'PASS'} for c in sorted(bm.CHECKS)],
              'host': {'system': 'Linux', 'machine': 'x86_64', 'kernel': 'test', 'python': '3.12.3'},
              'sdk': {'host': '/sdk/host/linux/x86_64', 'target': '/sdk/target/qnx', 'package_version': 'unknown'},
              'tools': {n: {'path': '/tools/'+n, 'version': 'test'} for n in bm.SDK_TOOLS+bm.HOST_TOOLS},
              'acceleration': {'required': 'kvm', 'initialised': True, 'api_version': 12,
                               'method': 'create_vm_and_vcpu_no_guest_execution'}}
    env = {'QNX_HOST': report['sdk']['host'], 'QNX_TARGET': report['sdk']['target']}
    return repo, tmp_path/'private', report, env


def listing():
    rows = []
    for i, name in enumerate(ib.FILES):
        rows.extend([f' 1e65000     4970     ---- proc/boot/{name}',
                     f'                           gid=0 uid=0 mode={"0444" if name=="bootlens.plan" else "0755"} ino={62+i} mtime=6b0ff4fe'])
        if name in ib.BINARIES:
            rows.append(f'                       ----- {name} - ELF64LE ET_DYN EM_X86_64 -----')
    return '\n'.join(rows)+'\n'


def elf():
    b = bytearray(64)
    b[:7] = b'\x7fELF\x02\x01\x01'
    b[16:18] = (3).to_bytes(2,'little')
    b[18:20] = (62).to_bytes(2,'little')
    return bytes(b)


def prepare(context, variant='baseline'):
    repo, work, report, env = context
    return bm.prepare_run(repo, work, variant, report)


def fake_sdk(monkeypatch, *, fault=None):
    calls = []
    def run(argv, cwd, env, log, timeout):
        calls.append((argv, cwd, timeout))
        name = Path(argv[0]).name
        root = cwd.parent
        payload = b'synthetic tool output\n'
        if name=='qcc':
            assert '-DBL_LOCAL_TEST' not in argv
            assert all(str(root/'input/native') in v for v in argv if v.endswith('.c'))
            (cwd/argv[-1]).write_bytes(b'bad' if fault=='elf' else elf()+argv[-1].encode())
        elif name=='mkqnximage':
            assert tuple(argv[1:])==ib.IMAGE_OPTIONS
            out = cwd/'output'; (out/'build').mkdir(parents=True)
            (out/'ifs.bin').write_bytes(b'fake ifs')
            (out/'disk-qemu.vmdk').write_bytes(b'fake descriptor')
            if fault!='missing_disk': (out/'disk-qemu').write_bytes(b'fake disk')
            gen = out/'build'
            (gen/'startup.sh').write_text(' '+ib.LINKAGE+'\n')
            (gen/'post_startup.sh').write_text(ib.INVOCATION+(' &\n' if fault=='background' else '\n'))
            (gen/'ifs.build').write_bytes((cwd/'local/snippets/ifs_files.bootlens').read_bytes())
            if fault=='input': (root/'input/bootlens.plan').write_bytes(b'changed')
            if fault=='compile_changed': (cwd/'native-bin/bl-config').write_bytes(elf()+b'changed')
        elif name=='dumpifs' and '-vv' in argv:
            payload = listing().encode()
            if fault=='mode': payload = payload.replace(b'mode=0444',b'mode=0755')
        elif name=='dumpifs':
            dest = Path(argv[argv.index('-d')+1])/'proc/boot'
            for n in ib.FILES:
                src = root/'input/bootlens.plan' if n=='bootlens.plan' else cwd/'native-bin'/n
                (dest/n).write_bytes(src.read_bytes())
            if fault=='bytes': (dest/'bootlens.plan').write_bytes(b'wrong')
            if fault=='ifs_changed': (cwd/'output/ifs.bin').write_bytes(b'changed')
        else: raise AssertionError(argv)
        ib.write_private(log, payload)
    monkeypatch.setattr(ib,'_command',run)
    return calls


def build(context, p):
    repo, _, report, env = context
    return ib.build_image(repo, p.workspace.path, report, env=env)


@pytest.mark.parametrize('variant', list(bm.VARIANTS))
def test_fresh_build_all_variants(context, monkeypatch, variant):
    p=prepare(context,variant); calls=fake_sdk(monkeypatch)
    result=build(context,p); path=p.workspace.path
    assert result['status']=='PASS' and result['runtime_verified'] is False and result['release_authorised'] is False
    assert result['manifest_sha256']==p.manifest_sha256 and result['variant']==variant
    assert result['source_plan_sha256']==p.manifest['plan_manifest_sha256']
    assert set(result['embedded_files'])==set(ib.FILES)
    assert ib.inspect_build(p)==result['embedded_files']
    assert len(calls)==7 and all(c[1]==path/'build' for c in calls)
    assert [c[2] for c in calls]==[60,60,60,60,300,60,60]
    assert '-DBL_SERVICE_ID="config"' in calls[0][0] and '-DBL_SERVICE_ID="worker"' in calls[1][0]
    assert all('--run' not in c[0] for c in calls)
    assert not list((path/'runtime').iterdir())
    assert bm.verify_prepared(path)==p
    assert json.loads((path/'build-result.json').read_bytes())==result
    assert (path/'build-result.json').stat().st_mode & 0o777==0o600


@pytest.mark.parametrize('fault', ['elf','missing_disk','background','mode','bytes','ifs_changed','input','compile_changed'])
def test_failures_no_success_record(context,monkeypatch,fault):
    p=prepare(context); fake_sdk(monkeypatch,fault=fault)
    with pytest.raises((ValueError,RuntimeError,OSError)): build(context,p)
    assert not (p.workspace.path/'build-result.json').exists()
    assert list((p.workspace.path/'build').iterdir())
    with pytest.raises((ValueError,RuntimeError,OSError)): build(context,p)


@pytest.mark.parametrize('where', ['build','runtime'])
def test_nonempty_workspace_rejected(context,monkeypatch,where):
    p=prepare(context); calls=fake_sdk(monkeypatch)
    (p.workspace.path/where/'existing').write_text('keep')
    with pytest.raises(ib.BuildError,match='unused'): build(context,p)
    assert not calls


def test_environment_mismatch(context,monkeypatch):
    p=prepare(context); calls=fake_sdk(monkeypatch)
    context[2]['tools']['qcc']['version']='changed'
    with pytest.raises(ib.BuildError,match='environment differs'): build(context,p)
    assert not calls


def test_sdk_environment_mismatch(context,monkeypatch):
    p=prepare(context); calls=fake_sdk(monkeypatch)
    context[3]['QNX_HOST']='/other'
    with pytest.raises(ib.BuildError,match='SDK environment changed'): build(context,p)
    assert not calls


def test_rebuild_rejected(context,monkeypatch):
    p=prepare(context); calls=fake_sdk(monkeypatch)
    build(context,p)
    with pytest.raises(ib.BuildError,match='unused'): build(context,p)
    assert len(calls)==7


def test_distinct_runs(context,monkeypatch):
    a=prepare(context); c=prepare(context,'corrected'); fake_sdk(monkeypatch)
    x=build(context,a); y=build(context,c)
    assert x['manifest_sha256']!=y['manifest_sha256'] and x['bound_plan_sha256']!=y['bound_plan_sha256']
    assert x['embedded_files']['bootlens.plan']!=y['embedded_files']['bootlens.plan']


@pytest.mark.parametrize('mutation', ['missing','duplicate','symlink','uid','gid','mode','missing_metadata','bad_row'])
def test_listing_rejects(mutation):
    text=listing(); lines=text.splitlines()
    if mutation=='missing': text=text.replace('proc/boot/bl-config','proc/boot/not-config')
    elif mutation=='duplicate': text+=lines[0]+'\n'+lines[1]+'\n'
    elif mutation=='symlink': text=text.replace('proc/boot/bl-config\n','proc/boot/bl-config -> other\n')
    elif mutation=='uid': text=text.replace('uid=0','uid=1',1)
    elif mutation=='gid': text=text.replace('gid=0','gid=1',1)
    elif mutation=='mode': text=text.replace('mode=0755','mode=0777',1)
    elif mutation=='missing_metadata': text=text.replace(lines[1]+'\n','')
    else: text=text.replace('---- proc/boot/bl-config','XXXX proc/boot/bl-config')
    with pytest.raises(ib.BuildError): ib.verify_listing(text)


def test_observed_listing():
    rows=ib.verify_listing(listing())
    assert rows['bl-config']=={'uid':0,'gid':0,'mode':'0755'} and rows['bootlens.plan']['mode']=='0444'


@pytest.mark.parametrize('kind', ['mapping','duplicate_mapping','linkage','duplicate_invocation','commented_invocation','extraction'])
def test_inspection_rejects_changed_outputs(context,monkeypatch,kind):
    p=prepare(context); fake_sdk(monkeypatch); build(context,p)
    base=p.workspace.path/'build'; gen=base/'output/build'
    if kind=='mapping':
        f=gen/'ifs.build'; f.write_text(f.read_text().replace('perms=0755','perms=0777',1))
    elif kind=='duplicate_mapping':
        f=gen/'ifs.build'; f.write_text(f.read_text()+f.read_text().splitlines()[0]+'\n')
    elif kind=='linkage': (gen/'startup.sh').write_text(ib.LINKAGE+' &\n')
    elif kind=='duplicate_invocation': (gen/'post_startup.sh').write_text((ib.INVOCATION+'\n')*2)
    elif kind=='commented_invocation': (gen/'post_startup.sh').write_text('# '+ib.INVOCATION+'\n')
    else: (base/'inspection/extracted/proc/boot/bl-config').write_bytes(b'wrong')
    with pytest.raises(ib.BuildError): ib.inspect_build(p)


def test_command_log_success(tmp_path):
    p=tmp_path/'log'; ib._command([sys.executable,'-c','print("hello")'],tmp_path,dict(os.environ),p,3)
    assert p.read_bytes()==b'hello\n' and p.stat().st_mode&0o777==0o600


def test_command_nonzero_log(tmp_path):
    p=tmp_path/'log'
    with pytest.raises(ib.BuildError,match='exited 3'):
        ib._command([sys.executable,'-c','print("fail");raise SystemExit(3)'],tmp_path,dict(os.environ),p,3)
    assert p.read_bytes()==b'fail\n'


def test_command_timeout(tmp_path):
    p=tmp_path/'log'
    with pytest.raises(ib.BuildError,match='timed out'):
        ib._command(['/bin/sh','-c','printf "started\\n"; exec sleep 10'],tmp_path,dict(os.environ),p,1.5)
    assert p.read_bytes()==b'started\n'


def test_command_output_cap(tmp_path,monkeypatch):
    monkeypatch.setattr(ib,'OUTPUT_CAP',128)
    p=tmp_path/'log'
    with pytest.raises(ib.BuildError,match='output limit'):
        ib._command([sys.executable,'-c','print("x"*4096)'],tmp_path,dict(os.environ),p,3)
    assert len(p.read_bytes())==128

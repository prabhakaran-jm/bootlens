from pathlib import Path
import json
import os
import stat
import sys
import uuid

import pytest
from bootlens import preflight as pf
from bootlens import run_workspace as ws

@pytest.fixture
def roots(tmp_path):
    repo = tmp_path/'repo'; repo.mkdir()
    return repo, tmp_path/'private'


def test_create_unique(roots):
    repo, root = roots
    a, b = [ws.create_workspace(root, repo) for _ in range(2)]
    assert a.run_id != b.run_id
    assert str(uuid.UUID(a.run_id)) == a.run_id
    assert a.path == root/'runs'/a.run_id
    assert {p.name for p in a.path.iterdir()} == {'input','build','runtime'}
    for path in [root, root/'runs', a.path, b.path, *a.path.iterdir()]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o700


def test_scratch_separate(roots):
    repo, root = roots
    a = ws.create_workspace(root, repo, purpose='preflight')
    assert a.path.parent == root/'preflight' and not list(a.path.iterdir())
    assert not (root/'runs').exists()


@pytest.mark.parametrize('where', ['inside','same','ancestor','relative','traversal'])
def test_reject_overlap(roots, where):
    repo, root = roots
    path = {'inside':repo/'runs','same':repo,'ancestor':repo.parent,'relative':Path('local'),'traversal':root/'..'/'private'}[where]
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(path, repo)


def test_git_ancestor(roots):
    repo, root = roots
    other = root.parent/'other'; other.mkdir(); (other/'.git').write_text('gitdir: elsewhere')
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(other/'private',repo)
    assert not (other/'private').exists()


@pytest.mark.parametrize('mode',[0o755,0o770,0o777])
def test_reject_nonprivate(roots, mode):
    repo, root = roots; root.mkdir(); root.chmod(mode)
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(root,repo)
    assert stat.S_IMODE(root.stat().st_mode) == mode


def test_symlink_root(roots):
    repo, root = roots; other = repo.parent/'actual'; other.mkdir(mode=0o700); root.symlink_to(other)
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(root,repo)
    assert not list(other.iterdir())


def test_symlink_ancestor(roots):
    repo, root = roots; other = repo.parent/'actual'; other.mkdir(mode=0o700); root.symlink_to(other)
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(root/'child',repo)
    assert not list(other.iterdir())


def test_symlink_runs(roots):
    repo, root = roots; root.mkdir(mode=0o700); (root/'runs').symlink_to(repo)
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(root,repo)
    assert not list(repo.iterdir())


def test_existing_run_never_reused(roots, monkeypatch):
    repo, root = roots; a = ws.create_workspace(root,repo)
    ws.write_private(a.path/'keep',b'original')
    monkeypatch.setattr(ws.uuid,'uuid4',lambda:uuid.UUID(a.run_id))
    with pytest.raises(ws.WorkspaceError): ws.create_workspace(root,repo)
    assert (a.path/'keep').read_bytes() == b'original'


def test_write_private(roots):
    repo, root = roots; a = ws.create_workspace(root,repo); p=a.path/'value'
    ws.write_private(p,b'hello')
    assert stat.S_IMODE(p.stat().st_mode)==0o600
    with pytest.raises(FileExistsError): ws.write_private(p,b'new')
    assert p.read_bytes()==b'hello'
    link=a.path/'link'; link.symlink_to(p)
    with pytest.raises(FileExistsError): ws.write_private(link,b'new')
    assert p.read_bytes()==b'hello'


@pytest.mark.parametrize('code,message', [('print("ok")',None),('raise SystemExit(7)','status 7'),('print("x"*70000)','output limit'),('import time; time.sleep(10)','timed out')])
def test_command_bounds(tmp_path,code,message):
    argv=[sys.executable,'-I','-c',code]
    if message is None: assert pf.command(argv,tmp_path,dict(os.environ),2)==b'ok\n'
    else:
        with pytest.raises(pf.PreflightError,match=message): pf.command(argv,tmp_path,dict(os.environ),0.4 if 'sleep' in code else 2)


def test_sdk_path_validation(roots):
    repo, root = roots
    for v in ('','relative',str(repo),str(root)):
        with pytest.raises(pf.PreflightError): pf._sdk_path(v,'QNX_HOST',repo)


def test_tool_binding(tmp_path):
    host=tmp_path/'host'; host.mkdir(); other=tmp_path/'other'; other.mkdir()
    for p in (host/'qcc',other/'qcc'):
        p.write_text('#!/bin/sh\nexit 0\n'); p.chmod(0o700)
    assert pf._tool('qcc',{'PATH':str(host)},host)==str(host/'qcc')
    with pytest.raises(pf.PreflightError): pf._tool('qcc',{'PATH':str(other)},host)
    with pytest.raises(pf.PreflightError): pf._tool('mkifs',{'PATH':str(host)},host)


def test_elf_check(tmp_path):
    p=tmp_path/'elf'; h=bytearray(64); h[:7]=b'\x7fELF\x02\x01\x01'; h[16]=3; h[18]=62
    p.write_bytes(h); assert pf._elf_x86_64(p)
    h[18]=183; p.write_bytes(h); assert not pf._elf_x86_64(p)
    p.write_bytes(b'ELF'); assert not pf._elf_x86_64(p)


@pytest.fixture
def fake_host(monkeypatch, roots):
    repo, root = roots
    monkeypatch.setattr(pf.sys,'version_info',(3,12,3))
    monkeypatch.setattr(pf.platform,'system',lambda:'Linux')
    monkeypatch.setattr(pf.platform,'machine',lambda:'x86_64')
    monkeypatch.setattr(pf.platform,'python_version',lambda:'3.12.3')
    monkeypatch.setattr(pf.shutil,'disk_usage',lambda p: type('Space',(),{'free':pf.MIN_FREE})())
    host=repo.parent/'host'; host.mkdir(); target=repo.parent/'target'; target.mkdir(); (target/'x86_64').mkdir()
    for name in pf.SDK_TOOLS+pf.HOST_TOOLS:
        p=host/name; p.write_text('fake tool'); p.chmod(0o700)
    env={'PATH':str(host),'QNX_HOST':str(host),'QNX_TARGET':str(target),'UNRELATED_SECRET':'not-to-be-recorded'}
    # Fake /dev/kvm checks only, not a claim of native verification.
    original_exists=Path.exists; original_lstat=Path.lstat
    monkeypatch.setattr(Path,'exists',lambda p:True if str(p)=='/dev/kvm' else original_exists(p))
    monkeypatch.setattr(Path,'lstat',lambda p:type('Stat',(),{'st_mode':stat.S_IFCHR|0o660})() if str(p)=='/dev/kvm' else original_lstat(p))
    access=os.access
    monkeypatch.setattr(pf.os,'access',lambda p,*a,**k:True if str(p)=='/dev/kvm' else access(p,*a,**k))
    return repo,root,env


def fake_command(argv,cwd,env,timeout):
    name=Path(argv[0]).name
    if argv[-1]==pf.KVM_PROBE: return b'KVM_API_12_VM_VCPU_OK\n'
    if name=='qcc' and argv[1:]==['-V']: return b'12.2.0, gcc_ntox86_64\n'
    if name=='qcc':
        h=bytearray(64); h[:7]=b'\x7fELF\x02\x01\x01'; h[16]=3; h[18]=62
        (cwd/'fixture-check').write_bytes(h); return b''
    if argv[1:]==['--version']: return b'QEMU version 8.2.2\n'
    if argv[1:]==['-accel','help']: return b'tcg\nkvm\n'
    raise AssertionError(argv)


def test_preflight_pass_is_host_only(fake_host, monkeypatch):
    repo,root,env=fake_host; monkeypatch.setattr(pf,'command',fake_command)
    report=pf.preflight(repo,root,env=env)
    assert report['status']=='PASS' and report['exit_code']==0
    assert report['acceleration']['initialised'] is True
    assert report['runtime_verified'] is False and report['release_authorised'] is False
    assert report['sdk']['package_version']=='unknown'
    assert 'not-to-be-recorded' not in json.dumps(report)
    p=Path(report['workspace'])/'preflight.json'
    assert json.loads(p.read_text())==report
    assert stat.S_IMODE(p.stat().st_mode)==0o600


@pytest.mark.parametrize('fault',['missing_sdk','missing_tool','wrong_target','low_space','kvm_permission','kvm_init','qemu_no_kvm','bad_elf','qcc_failed'])
def test_preflight_fail_closed(fake_host,monkeypatch,fault):
    repo,root,env=fake_host
    if fault=='missing_sdk': env.pop('QNX_HOST')
    if fault=='missing_tool': (Path(env['QNX_HOST'])/'mkifs').unlink()
    if fault=='wrong_target': (Path(env['QNX_TARGET'])/'x86_64').rmdir()
    if fault=='low_space': monkeypatch.setattr(pf.shutil,'disk_usage',lambda p:type('Space',(),{'free':0})())
    if fault=='kvm_permission':
        access=pf.os.access
        monkeypatch.setattr(pf.os,'access',lambda p,*a,**k:False if str(p)=='/dev/kvm' else access(p,*a,**k))
    def cmd(argv,cwd,env,timeout):
        if fault=='kvm_init' and argv[-1]==pf.KVM_PROBE: raise pf.PreflightError('KVM create failed')
        if fault=='qemu_no_kvm' and argv[1:]==['-accel','help']: return b'tcg\n'
        if fault=='bad_elf' and '-Vgcc_ntox86_64' in argv: (cwd/'fixture-check').write_bytes(b'bad'); return b''
        if fault=='qcc_failed' and '-Vgcc_ntox86_64' in argv: raise pf.PreflightError('compile failed')
        return fake_command(argv,cwd,env,timeout)
    monkeypatch.setattr(pf,'command',cmd)
    report=pf.preflight(repo,root,env=env)
    assert report['status']=='ERROR' and report['exit_code']==2
    assert any(c['status']=='ERROR' for c in report['checks'])
    assert not report['release_authorised']


@pytest.mark.parametrize('case', ['architecture', 'shared', 'other-sdk', 'shared-qcc', 'escaped-file', 'escaped-directory', 'wrong-layout'])
def test_shared_sdk_tool_binding(tmp_path, case):
    host = tmp_path/'sdk'/'host'/'linux'/'x86_64'
    host.mkdir(parents=True)
    shared = host.parent.parent/'common'/'bin'
    shared.mkdir(parents=True)
    outside = tmp_path/'outside'; outside.mkdir()
    name = 'qcc' if case == 'shared-qcc' else 'mkqnximage'
    if case == 'architecture':
        directory = host/'usr'/'bin'; directory.mkdir(parents=True)
    elif case == 'other-sdk':
        directory = tmp_path/'other-sdk'/'host'/'common'/'bin'; directory.mkdir(parents=True)
    elif case == 'escaped-directory':
        shared.rmdir(); shared.symlink_to(outside, target_is_directory=True); directory = shared
    else:
        directory = shared
    tool = directory/name
    if case == 'escaped-file':
        target = outside/name; target.write_text('fake tool'); target.chmod(0o700); tool.symlink_to(target)
    else:
        tool.write_text('fake tool'); tool.chmod(0o700)
    if case == 'wrong-layout':
        host = tmp_path/'sdk'/'host'/'other'/'x86_64'; host.mkdir(parents=True)
    if case in ('architecture', 'shared'):
        assert pf._tool(name, {'PATH': str(directory)}, host) == str(tool)
    else:
        with pytest.raises(pf.PreflightError, match='selected SDK host directories'):
            pf._tool(name, {'PATH': str(directory)}, host)


def test_preflight_shared_mkqnximage_layout(fake_host, monkeypatch):
    repo, root, env = fake_host
    old = Path(env['QNX_HOST'])
    host = repo.parent/'sdk'/'host'/'linux'/'x86_64'
    host.parent.mkdir(parents=True)
    old.rename(host)
    shared = host.parent.parent/'common'/'bin'; shared.mkdir(parents=True)
    (host/'mkqnximage').rename(shared/'mkqnximage')
    env.update(QNX_HOST=str(host), PATH=os.pathsep.join((str(host), str(shared))))
    monkeypatch.setattr(pf, 'command', fake_command)
    report = pf.preflight(repo, root, env=env)
    assert report['status'] == 'PASS' and report['exit_code'] == 0
    assert report['tools']['mkqnximage']['path'] == str(shared/'mkqnximage')
    assert not report['runtime_verified'] and not report['release_authorised']

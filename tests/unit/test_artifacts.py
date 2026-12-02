"""Synthetic SDK/QEMU metadata; real private file copies; no guest boot."""
import json
from pathlib import Path
import os

import pytest
from bootlens import artifacts as ar
from bootlens import image_builder as ib
from bootlens.workspace import canonical_json
from test_image_builder import context, prepare, fake_sdk, build


def descriptor(root, size=1024):
    return (f'# Disk DescriptorFile\nversion=1\nCID=12345678\nparentCID=ffffffff\n'
            f'createType="monolithicFlat"\nRW {size//512} FLAT "disk-qemu" 0\n'
            'ddb.adapterType = "ide"\n').encode()


def info(root,size=1024):
    return {'filename':str(root/ar.DESCRIPTOR),'format':'vmdk','virtual-size':size,'dirty-flag':False,
            'format-specific':{'type':'vmdk','data':{'create-type':'monolithicFlat','extents':[
                {'filename':str(root/ar.BASE),'virtual-size':size,'format':'FLAT'}]}},
            'children':[{'name':n,'info':{'filename':str(root/p),'format':'file','children':[], 'dirty-flag':False, 'virtual-size': (root/p).stat().st_size if (root/p).exists() else size}}
                        for n,p in [('file',ar.DESCRIPTOR),('extents.0',ar.BASE)]]}


def built(context,monkeypatch,variant='baseline'):
    p=prepare(context,variant); fake_sdk(monkeypatch)
    old=ib._command
    def fake(argv,cwd,env,log,timeout):
        old(argv,cwd,env,log,timeout)
        if Path(argv[0]).name=='mkqnximage':
            root=cwd.parent
            (root/ar.DESCRIPTOR).write_bytes(descriptor(root))
            (root/ar.BASE).write_bytes(b'A'*512+b'\0'*512)
    monkeypatch.setattr(ib,'_command',fake)
    result=build(context,p)
    return p.workspace.path,result


def qemu(monkeypatch, fault=None):
    calls=[]
    def fake(argv,cwd,env,log,timeout):
        calls.append(argv)
        if argv[1]=='info':
            value=info(cwd)
            if fault=='metadata': value['format']='raw'
            if fault=='duplicate':
                ar.write_private(log,b'{"format":"vmdk","format":"raw"}'); return
            ar.write_private(log,canonical_json(value))
        elif argv[1]=='compare':
            assert argv[2:6]==['-f','vmdk','-F','raw']
            assert (cwd/ar.BASE).read_bytes()==(cwd/ar.DISK).read_bytes()
            if fault=='compare': raise ib.BuildError('comparison failed')
            if fault=='mutate': (cwd/ar.BASE).write_bytes(b'B'*1024)
            if fault=='copy_mutate': (cwd/ar.DISK).write_bytes(b'B'*1024)
            ar.write_private(log,b'Images are identical.\n')
        else: raise AssertionError(argv)
    monkeypatch.setattr(ar,'_command',fake)
    return calls


def prep(context,root):
    return ar.prepare_artifacts(context[0],root,context[2],env=context[3])


@pytest.mark.parametrize('variant',['baseline','faulty','corrected','delayed','missing','early-launch'])
def test_prepare(context,monkeypatch,variant):
    root,b=built(context,monkeypatch,variant); calls=qemu(monkeypatch)
    r=prep(context,root)
    assert r==ar.verify_artifacts(root)
    assert r['status']=='PREPARED' and r['runtime_verified'] is False and r['release_authorised'] is False
    assert r['base_disk_sha256']==r['initial_disk_sha256']==b['disk_sources']['disk-qemu']
    assert r['ifs_sha256']==b['ifs_sha256']
    assert r['launch_argv'][r['launch_argv'].index('-kernel')+1]==ar.IFS
    assert 'file=runtime/disk.raw,if=ide,id=drv0,format=raw' in r['launch_argv']
    assert r['launch_argv'][r['launch_argv'].index('-nic')+1]=='none'
    assert (root/ar.DISK).stat().st_ino!=(root/ar.BASE).stat().st_ino
    assert (root/ar.DISK).stat().st_mode&0o777==0o600
    assert len(calls)==2
    with pytest.raises(ar.ArtifactError,match='unused'): prep(context,root)
    assert len(calls)==2


@pytest.mark.parametrize('fault',['metadata','duplicate','compare','mutate','copy_mutate'])
def test_tool_failure(context,monkeypatch,fault):
    root,_=built(context,monkeypatch); qemu(monkeypatch,fault)
    with pytest.raises((ValueError,RuntimeError,OSError)): prep(context,root)
    assert not (root/'artifacts.json').exists()
    assert (root/'artifact-start.json').exists()
    with pytest.raises(ar.ArtifactError,match='unused'): prep(context,root)


@pytest.mark.parametrize('name',[ar.IFS,ar.DESCRIPTOR,ar.BASE,'build/output/build/startup.sh','build/inspection/extracted/proc/boot/bootlens.plan'])
def test_preparation_rejects_changed_build(context,monkeypatch,name):
    root,_=built(context,monkeypatch); calls=qemu(monkeypatch)
    (root/name).write_bytes(b'changed')
    with pytest.raises((ValueError,RuntimeError,OSError)): prep(context,root)
    assert not calls and not (root/ar.DISK).exists()


@pytest.mark.parametrize('name',[ar.IFS,ar.DESCRIPTOR,ar.BASE,ar.DISK,*ar.LOGS,'build-result.json','artifacts.json','artifact-start.json'])
def test_verify_rejects_changed_record(context,monkeypatch,name):
    root,_=built(context,monkeypatch); qemu(monkeypatch); prep(context,root)
    (root/name).write_bytes(b'changed')
    with pytest.raises((ValueError,RuntimeError,OSError)): ar.verify_artifacts(root)


@pytest.mark.parametrize('mutation',['external','offset','extra','size','backing','format','duplicate'])
def test_descriptor_rejects(tmp_path,mutation):
    (tmp_path/ar.BASE).parent.mkdir(parents=True)
    (tmp_path/ar.BASE).write_bytes(b'x'*1024)
    data=descriptor(tmp_path)
    if mutation=='external': data=data.replace(b'"disk-qemu"',b'"../disk-qemu"')
    elif mutation=='offset': data=data.replace(b'"disk-qemu" 0',b'"disk-qemu" 1')
    elif mutation=='extra': data+=b'RW 1 FLAT "other" 0\n'
    elif mutation=='size': data=data.replace(b'RW 2',b'RW 3')
    elif mutation=='backing': data+=b'parentFileNameHint="other"\n'
    elif mutation=='duplicate': data+=b'CID=abcdef12\n'
    else: data=data.replace(b'monolithicFlat',b'monolithicSparse')
    (tmp_path/ar.DESCRIPTOR).write_bytes(data)
    with pytest.raises(ar.ArtifactError): ar.descriptor_size(tmp_path)


@pytest.mark.parametrize('mutation',['external','backing','extra','size','child','dirty','format'])
def test_info_rejects(tmp_path,mutation):
    value=info(tmp_path)
    if mutation=='external': value['format-specific']['data']['extents'][0]['filename']='/other'
    elif mutation=='backing': value['backing-filename']='other'
    elif mutation=='extra': value['format-specific']['data']['extents']*=2
    elif mutation=='size': value['virtual-size']=512
    elif mutation=='child': value['children'][0]['info']['filename']='/other'
    elif mutation=='dirty': value['dirty-flag']=True
    else: value['format']='raw'
    with pytest.raises(ar.ArtifactError): ar.validate_info(value,tmp_path,1024)


def test_distinct_writable_disks(context,monkeypatch):
    a,_=built(context,monkeypatch); b,_=built(context,monkeypatch,'faulty')
    qemu(monkeypatch); x=prep(context,a); y=prep(context,b)
    assert x['run_id']!=y['run_id'] and x['manifest_sha256']!=y['manifest_sha256']
    (b/ar.DISK).write_bytes(b'B'*1024)
    assert ar.verify_artifacts(a)==x
    assert ar.verify_artifacts(b,before_launch=False)==y
    with pytest.raises(ar.ArtifactError): ar.verify_artifacts(b)


def test_mixed_records(context,monkeypatch):
    a,_=built(context,monkeypatch); b,_=built(context,monkeypatch,'faulty')
    qemu(monkeypatch); prep(context,a); prep(context,b)
    (b/'artifacts.json').write_bytes((a/'artifacts.json').read_bytes())
    with pytest.raises(ar.ArtifactError): ar.verify_artifacts(b)


def test_old_build_rejected(context,monkeypatch):
    root,r=built(context,monkeypatch); calls=qemu(monkeypatch)
    del r['disk_sources']; (root/'build-result.json').write_bytes(canonical_json(r))
    with pytest.raises(ar.ArtifactError,match='fresh M4.5'): prep(context,root)
    assert not calls


def test_environment_mismatch(context,monkeypatch):
    root,_=built(context,monkeypatch); calls=qemu(monkeypatch)
    context[2]['tools']['qemu-img']['version']='different'
    with pytest.raises(ar.ArtifactError,match='environment'): prep(context,root)
    assert not calls


def test_used_runtime(context,monkeypatch):
    root,_=built(context,monkeypatch); qemu(monkeypatch); prep(context,root)
    (root/'runner-start.json').write_bytes(b'used')
    with pytest.raises(ar.ArtifactError,match='used'): ar.verify_artifacts(root)


@pytest.mark.parametrize('kind',['link','hardlink','mode'])
def test_disk_private(context,monkeypatch,kind):
    root,_=built(context,monkeypatch); qemu(monkeypatch); prep(context,root)
    disk=root/ar.DISK
    if kind=='mode': disk.chmod(0o644)
    else:
        disk.unlink()
        if kind=='link': disk.symlink_to(root/ar.BASE)
        else: os.link(root/ar.BASE,disk)
    with pytest.raises((ValueError,RuntimeError,OSError)): ar.verify_artifacts(root)


@pytest.mark.parametrize('name',[ar.DESCRIPTOR,ar.BASE])
def test_builder_checks_disk_mutation(context,monkeypatch,name):
    p=prepare(context); fake_sdk(monkeypatch)
    old=ib._command
    def fake(argv,cwd,env,log,timeout):
        old(argv,cwd,env,log,timeout)
        if Path(argv[0]).name=='dumpifs' and '-vv' in argv:
            (cwd.parent/name).write_bytes(b'changed')
    monkeypatch.setattr(ib,'_command',fake)
    with pytest.raises(ib.BuildError,match='Disk source changed'):
        build(context,p)
    assert not (p.workspace.path/'build-result.json').exists()


def test_boolean_attempt_identity(context,monkeypatch):
    root,_=built(context,monkeypatch); qemu(monkeypatch); prep(context,root)
    path=root/'artifact-start.json'; value=json.loads(path.read_bytes()); value['schema_version']=True
    path.write_bytes(canonical_json(value))
    with pytest.raises(ar.ArtifactError,match='attempt identity'):
        ar.verify_artifacts(root)


# Observed installed SDP layout: no CID field and an explicit non-snapshot flag.
def qnx_descriptor(size=157229568):
    return (f'# Disk DescriptorFile\nversion=1\nencoding="UTF-8"\n'
            f'parentCID=ffffffff\nisNativeSnapshot="no"\n'
            f'createType="monolithicFlat"\n\n# Extent description\n'
            f'RW {size//512} FLAT "disk-qemu" 0\n').encode()


def test_observed_qnx_descriptor_and_metadata(tmp_path):
    size = 157229568
    (tmp_path/ar.BASE).parent.mkdir(parents=True)
    with (tmp_path/ar.BASE).open('wb') as f:
        f.truncate(size)
    (tmp_path/ar.DESCRIPTOR).write_bytes(qnx_descriptor())
    value = info(tmp_path, size)
    value['format-specific']['data'].update(cid=4294967295, **{'parent-cid':4294967295})
    value['actual-size'] = 157237248
    for child in value['children']:
        obj = child['info']
        obj['virtual-size'] = 512 if child['name']=='file' else size
        obj['actual-size'] = 4096 if child['name']=='file' else 157233152
        obj['format-specific'] = {'type':'file','data':{}}
    assert ar.descriptor_size(tmp_path) == size
    assert ar.validate_info(value,tmp_path,size) == {
        'format':'vmdk','create_type':'monolithicFlat','extent_format':'FLAT',
        'virtual_size':size}


@pytest.mark.parametrize('flag', [b'isNativeSnapshot="yes"',
                                b'isNativeSnapshot=no',
                                b'isNativeSnapshot="NO"',
                                b'isNativeSnapshot="no"\nisNativeSnapshot="no"',
                                b'unknownSnapshot="no"'])
def test_snapshot_flag_rejects_other_values_and_duplicates(tmp_path,flag):
    (tmp_path/ar.BASE).parent.mkdir(parents=True)
    (tmp_path/ar.BASE).write_bytes(b'x'*1024)
    (tmp_path/ar.DESCRIPTOR).write_bytes(qnx_descriptor(1024).replace(b'isNativeSnapshot="no"',flag))
    with pytest.raises(ar.ArtifactError):
        ar.descriptor_size(tmp_path)


def test_prepare_with_qnx_descriptor(context,monkeypatch):
    monkeypatch.setitem(globals(),'descriptor',lambda root,size=1024: qnx_descriptor(size))
    root,_=built(context,monkeypatch); calls=qemu(monkeypatch)
    result=prep(context,root)
    assert result==ar.verify_artifacts(root)
    assert result['guest_visible_disk_equal'] is True
    assert result['base_disk_sha256']==result['initial_disk_sha256']
    assert len(calls)==2

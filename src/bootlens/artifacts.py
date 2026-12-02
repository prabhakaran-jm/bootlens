"""M4.5: bind fresh build artifacts and allocate one disposable raw disk; no boot."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .build_manifest import (verify_prepared, environment_from_preflight, _private_bytes)
from .image_builder import _command, _digest, _file, inspect_build
from .run_workspace import _root_fd, write_private
from .serial_spike import assert_offline, copy_image, MAX_IMAGE
from .workspace import canonical_json
from .sdk_identity import verify_live_tools

DESCRIPTOR = 'build/output/disk-qemu.vmdk'
BASE = 'build/output/disk-qemu'
IFS = 'build/output/ifs.bin'
DISK = 'runtime/disk.raw'
LOGS = ('artifact-disk-info.json', 'artifact-compare.log')


class ArtifactError(ValueError):
    pass


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ArtifactError('Duplicate JSON field: ' + k)
        result[k] = v
    return result


def _json(data):
    def invalid(value):
        raise ArtifactError('Invalid JSON constant: ' + value)
    obj = json.loads(data, object_pairs_hook=_unique, parse_constant=invalid)
    if type(obj) is not dict:
        raise ArtifactError('Expected JSON object')
    return obj


def _record(path):
    raw = _private_bytes(path)
    obj = _json(raw)
    if raw != canonical_json(obj):
        raise ArtifactError('Noncanonical record: ' + path.name)
    return obj


def _hash(path):
    # Fixed trusted workspace paths; reject links, special files and ordinary mutation.
    _file(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    def signature(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    with os.fdopen(fd, 'rb') as f:
        before = os.fstat(f.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
                or before.st_nlink != 1 or not 0 < before.st_size <= MAX_IMAGE):
            raise ArtifactError('Invalid artifact file: ' + path.name)
        h = hashlib.sha256()
        size = 0
        while chunk := f.read(1024*1024):
            size += len(chunk)
            if size > before.st_size:
                raise ArtifactError('Artifact grew during hashing')
            h.update(chunk)
        if size != before.st_size or signature(before) != signature(os.fstat(f.fileno())) or signature(before) != signature(path.lstat()):
            raise ArtifactError('Artifact changed during hashing: ' + path.name)
    return {'path': str(path), 'size_bytes': size, 'sha256': h.hexdigest()}


def _relative_hash(root, relative):
    result = _hash(root/relative)
    result['path'] = relative
    return result


def _build(prepared):
    root = prepared.workspace.path
    result = _record(root/'build-result.json')
    expected = {**prepared.binding, 'scope': 'image_build_only', 'status': 'PASS',
                'exit_code': 0, 'runtime_verified': False, 'release_authorised': False,
                'workspace': str(root), 'variant': prepared.manifest['variant'],
                'source_plan_sha256': prepared.manifest['plan_manifest_sha256']}
    if any(k not in result or canonical_json(result[k]) != canonical_json(v) for k,v in expected.items()):
        raise ArtifactError('Build record identity or status mismatch')
    files = {p: _relative_hash(root, p) for p in (IFS, DESCRIPTOR, BASE)}
    if result.get('ifs_sha256') != files[IFS]['sha256']:
        raise ArtifactError('IFS digest mismatch')
    if result.get('disk_sources') != {Path(p).name: files[p]['sha256'] for p in (DESCRIPTOR, BASE)}:
        raise ArtifactError('Build-time disk digest missing or mismatched; fresh M4.5 build required')
    if canonical_json(result.get('embedded_files')) != canonical_json(inspect_build(prepared)):
        raise ArtifactError('Embedded file inspection mismatch')
    if result.get('generated_scripts') != {n: _digest(root/'build/output/build'/n) for n in ('ifs.build','startup.sh','post_startup.sh')}:
        raise ArtifactError('Generated script digest mismatch')
    return files, _relative_hash(root, 'build-result.json')['sha256']


def descriptor_size(root):
    """Reject unexpected extent paths before handing the trusted descriptor to QEMU."""
    text = _file(root/DESCRIPTOR, 16384).read_bytes().decode('ascii').rstrip('\x00')
    if '\x00' in text or any(ord(c)<32 and c not in '\r\n\t' for c in text):
        raise ArtifactError('Invalid descriptor text')
    lines = [s.strip() for s in text.splitlines() if s.strip() and not s.lstrip().startswith('#')]
    extents = [s for s in lines if re.match(r'^(RW|RDONLY|NOACCESS)\b',s)]
    if len(extents)!=1 or sum(s == 'createType="monolithicFlat"' for s in (re.sub(r'\s*=\s*','=',l) for l in lines))!=1:
        raise ArtifactError('Expected one monolithicFlat extent')
    m = re.fullmatch(r'RW\s+([0-9]{1,12})\s+FLAT\s+"([^"]+)"(?:\s+0)?', extents[0])
    if not m or m[2] not in ('disk-qemu', str(root/BASE)):
        raise ArtifactError('Unexpected extent path, type or offset')
    keys = set()
    for line in lines:
        if line in extents:
            continue
        # The installed QNX SDP emits this explicit non-snapshot flag.
        # Do not allow other values or arbitrary new descriptor keys.
        if re.fullmatch(r'isNativeSnapshot\s*=\s*"no"', line):
            key = 'isNativeSnapshot'
        elif re.fullmatch(r'(?:version|CID|parentCID|createType|encoding|ddb\.[A-Za-z0-9_.-]+)\s*=\s*(?:"[^"\r\n]*"|[A-Za-z0-9]+)', line):
            key = line.split('=', 1)[0].strip()
        else:
            raise ArtifactError('Unexpected VMDK descriptor field')
        if key in keys:
            raise ArtifactError('Duplicate VMDK descriptor field')
        keys.add(key)
    size = int(m[1])*512
    if not 0 < size <= MAX_IMAGE or (root/BASE).stat().st_size != size:
        raise ArtifactError('Extent size mismatch')
    return size


def validate_info(info, root, size):
    """Accept the observed single full-size FLAT extent only, no backing chain."""
    if (type(info) is not dict or info.get('format')!='vmdk' or
            type(info.get('virtual-size')) is not int or info['virtual-size']!=size or
            info.get('filename') != str(root/DESCRIPTOR) or
            any(info.get(k) for k in ('backing-filename','full-backing-filename','backing-filename-format','encrypted','dirty-flag'))):
        raise ArtifactError('Unexpected VMDK metadata')
    specific = info.get('format-specific')
    if type(specific) is not dict or specific.get('type')!='vmdk':
        raise ArtifactError('Missing VMDK metadata')
    data = specific.get('data')
    if type(data) is not dict or data.get('create-type')!='monolithicFlat':
        raise ArtifactError('Unsupported VMDK layout')
    extents = data.get('extents')
    if type(extents) is not list or len(extents)!=1 or type(extents[0]) is not dict:
        raise ArtifactError('Expected one VMDK extent')
    extent = extents[0]
    if (extent.get('filename')!=str(root/BASE) or extent.get('format')!='FLAT'
            or type(extent.get('virtual-size')) is not int or extent['virtual-size']!=size):
        raise ArtifactError('VMDK extent does not match retained base disk')
    # QEMU 8.2 exposes both file children. No unexpected third file or backing child.
    children = info.get('children')
    if type(children) is not list or len(children)!=2:
        raise ArtifactError('Unexpected VMDK child layout')
    seen = set()
    for child in children:
        if type(child) is not dict or child.get('name') not in ('file','extents.0') or child['name'] in seen:
            raise ArtifactError('Unexpected VMDK child')
        seen.add(child['name']); obj = child.get('info')
        name = BASE if child['name']=='extents.0' else DESCRIPTOR
        if (type(obj) is not dict or obj.get('filename')!=str(root/name) or obj.get('format')!='file'
                or obj.get('children') != [] or any(obj.get(k) for k in ('backing-filename','full-backing-filename','encrypted','dirty-flag'))):
            raise ArtifactError('Unexpected VMDK file child')
        if name == BASE and (type(obj.get('virtual-size')) is not int or obj['virtual-size'] != size):
            raise ArtifactError('VMDK base child size mismatch')
    return {'format':'vmdk','create_type':'monolithicFlat','extent_format':'FLAT', 'virtual_size':size}


def launch_argv(prepared):
    vm = prepared.manifest['vm']
    if vm != {'acceleration':'kvm','cpu':'host','vcpus':2,'ram_mib':1024,'network':'none'}:
        raise ArtifactError('Unsupported VM settings')
    qemu = prepared.manifest['environment']['tools']['qemu-system-x86_64']['path']
    return [qemu, '-smp','2','-accel','kvm','-cpu','host','-m','1G',
            '-drive', 'file='+DISK+',if=ide,id=drv0,format=raw','-kernel',IFS,
            '-display','none','-monitor','none','-serial','stdio','-nic','none',
            '-object','rng-random,filename=/dev/urandom,id=rng0','-device','virtio-rng-pci,rng=rng0']


def _commands(prepared):
    root = prepared.workspace.path
    tool = prepared.manifest['environment']['tools']['qemu-img']['path']
    return [([tool,'info','--output=json','-f','vmdk',str(root/DESCRIPTOR)],LOGS[0],60),
            ([tool,'compare','-f','vmdk','-F','raw',str(root/DESCRIPTOR),str(root/DISK)],LOGS[1],120)]


def _expected(prepared, files, build_sha, layout, logs):
    base = files[BASE]
    return {**prepared.binding, 'scope':'execution_artifacts_only','status':'PREPARED','exit_code':0,
            'runtime_verified':False,'release_authorised':False, 'variant':prepared.manifest['variant'],
            'build_result_sha256':build_sha,'source_files':files,'disk_layout':layout,
            'ifs_sha256':files[IFS]['sha256'],'base_disk_sha256':base['sha256'],
            'initial_disk_sha256':base['sha256'], 'initial_disk':{**base,'path':DISK,'format':'raw'},
            'guest_visible_disk_equal':True,'inspection_logs':logs,
            'commands':[{'argv':a,'log':l,'timeout_seconds':t} for a,l,t in _commands(prepared)],
            'launch_argv':launch_argv(prepared)}


def _logs(root):
    # Compare logs may be empty on successful tool exit; hash raw retained bytes.
    result={}
    for name in LOGS:
        path=root/name
        s=path.lstat()
        if path.resolve(strict=True)!=path or not stat.S_ISREG(s.st_mode) or s.st_uid!=os.geteuid() or s.st_nlink!=1 or stat.S_IMODE(s.st_mode)!=0o600 or s.st_size>4*1024*1024:
            raise ArtifactError('Invalid artifact inspection log')
        data=path.read_bytes()
        if len(data)!=s.st_size:
            raise ArtifactError('Inspection log changed')
        result[name]=hashlib.sha256(data).hexdigest()
    return result


def verify_artifacts(run_path: Path, *, before_launch: bool = True):
    """Rehash retained source artifacts. Before launch, require pristine writable disk.

    After execution, initial digest remains bound to the immutable base; it is not
    a claim that the changed runtime disk still has its initial bytes.
    """
    if type(before_launch) is not bool:
        raise ArtifactError('Invalid verification mode')
    prepared=verify_prepared(Path(run_path)); root=prepared.workspace.path
    files, build_sha=_build(prepared)
    if canonical_json(_record(root/'artifact-start.json')) != canonical_json(prepared.binding):
        raise ArtifactError('Artifact attempt identity mismatch')
    size=descriptor_size(root)
    logs=_logs(root)
    layout=validate_info(_json((root/LOGS[0]).read_bytes()),root,size)
    expected=_expected(prepared,files,build_sha,layout,logs)
    if canonical_json(_record(root/'artifacts.json'))!=canonical_json(expected):
        raise ArtifactError('Artifact record mismatch')
    if before_launch:
        if set(p.name for p in (root/'runtime').iterdir())!={'disk.raw'} or any(os.path.lexists(root/n) for n in ('runner.json','runner-start.json','serial.log','qemu.stderr.log','evidence.json','gate.json')):
            raise ArtifactError('Runtime already used or unexpected runtime files')
        for name in (IFS,DESCRIPTOR,BASE,DISK):
            assert_offline(root/name)
        disk=_relative_hash(root,DISK)
        if stat.S_IMODE((root/DISK).stat().st_mode)!=0o600 or disk!={**files[BASE],'path':DISK}:
            raise ArtifactError('Initial writable disk mismatch')
    return expected


def prepare_artifacts(repo_root: Path, run_path: Path, report: dict, *, env=None):
    """One attempt per workspace, no launch; retain failed attempts without success record."""
    prepared=verify_prepared(Path(run_path)); root=prepared.workspace.path
    if environment_from_preflight(report)!=prepared.manifest['environment']:
        raise ArtifactError('Artifact environment differs from prepared manifest')
    with _root_fd(root.parent.parent,repo_root):
        pass
    if any((root/'runtime').iterdir()) or any(os.path.lexists(root/n) for n in ('artifact-start.json','artifacts.json',*LOGS,'runner.json','runner-start.json','serial.log','qemu.stderr.log','evidence.json','gate.json')):
        raise ArtifactError('Artifact preparation requires an unused runtime')
    files, build_sha=_build(prepared)
    for name in (IFS,DESCRIPTOR,BASE): assert_offline(root/name)
    size=descriptor_size(root)
    write_private(root/'artifact-start.json',canonical_json(prepared.binding))
    env=dict(os.environ if env is None else env)
    verify_live_tools(prepared.manifest['environment'],env)
    info, compare=_commands(prepared)
    _command(info[0],root,env,root/info[1],info[2])
    _file(root/LOGS[0],4*1024*1024)
    layout=validate_info(_json((root/LOGS[0]).read_bytes()),root,size)
    value=copy_image(root/BASE,root/DISK)
    if value!=files[BASE]['sha256'] or _relative_hash(root,DISK)!={**files[BASE],'path':DISK}:
        raise ArtifactError('Initial writable disk mismatch')
    _command(compare[0],root,env,root/compare[1],compare[2])
    if verify_prepared(root)!=prepared or _build(prepared)!=(files,build_sha) or _relative_hash(root,DISK)!={**files[BASE],'path':DISK}:
        raise ArtifactError('Artifact or input changed during preparation')
    for name in (IFS,DESCRIPTOR,BASE,DISK): assert_offline(root/name)
    if stat.S_IMODE((root/DISK).stat().st_mode)!=0o600:
        raise ArtifactError('Initial disk is not private')
    result=_expected(prepared,files,build_sha,layout,_logs(root))
    verify_live_tools(prepared.manifest['environment'],env)
    write_private(root/'artifacts.json',canonical_json(result))
    return verify_artifacts(root)

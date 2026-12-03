"""Optional known local SDK identity. Package inventory is not SDK attestation."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import stat

from .process_runner import capture
from .workspace import canonical_json

QSC_ENV = 'BOOTLENS_QSC'
INVENTORY_CAP = 128 * 1024
MAX_PACKAGES = 512
FILE_CAP = 256 * 1024 * 1024
ROOT_PACKAGE = 'com.qnx.qnx800'
HOST_PREFIX = ROOT_PACKAGE + '.host.linux.x86_64.'
PACKAGE_FOR_TOOL = {'mkifs': HOST_PREFIX+'mkifs', 'dumpifs': HOST_PREFIX+'dumpifs',
                    'mkqnximage': ROOT_PACKAGE+'.host.mkqnximage'}
REQUIRED = frozenset((ROOT_PACKAGE, HOST_PREFIX+'qcc', HOST_PREFIX+'gcc',
                      ROOT_PACKAGE+'.target.microkernel.core', *PACKAGE_FOR_TOOL.values()))
TOOLS = ('qcc', 'mkifs', 'mkqnximage', 'dumpifs', 'qemu-system-x86_64', 'qemu-img')
TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z', re.ASCII)
VERSION = re.compile(r'[0-9]+(?:\.[0-9]+){1,5}(?:[A-Za-z0-9_.-]*)\Z', re.ASCII)
HEX = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


class SDKIdentityError(ValueError):
    pass


def _require(ok, msg):
    if not ok:
        raise SDKIdentityError(msg)


def _hash(value):
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _packages(rows):
    _require(type(rows) is list and 1 <= len(rows) <= MAX_PACKAGES, 'Invalid SDK package count')
    result = {}
    for row in rows:
        _require(type(row) is list and len(row) == 2 and all(type(x) is str for x in row), 'Invalid SDK package record')
        name, version = row
        _require(TOKEN.fullmatch(name) and TOKEN.fullmatch(version) and VERSION.fullmatch(version), 'Invalid SDK package identity')
        _require(name not in result, 'Duplicate SDK package ID')
        result[name] = version
    _require(REQUIRED <= result.keys(), 'Required SDK package identities missing')
    return result


def parse_inventory(raw: bytes):
    _require(type(raw) is bytes and 0 < len(raw) <= INVENTORY_CAP and raw.endswith(b'\n'), 'Empty, oversized or truncated SDK inventory')
    try:
        text = raw.decode('ascii')
    except UnicodeDecodeError as exc:
        raise SDKIdentityError('Non-ASCII SDK inventory') from exc
    rows = [line.removesuffix('\r').split('/') for line in text[:-1].split('\n')]
    _packages(rows)
    return sorted(rows)


def _fingerprint(path):
    p = Path(path).resolve(strict=True)
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as f:
        before = os.fstat(f.fileno())
        _require(stat.S_ISREG(before.st_mode) and before.st_mode & 0o111 and 0 < before.st_size <= FILE_CAP, 'Invalid executable file')
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            chunk = f.read(min(remaining, 1024*1024))
            _require(bool(chunk), 'Truncated executable file')
            remaining -= len(chunk)
            digest.update(chunk)
        def sig(s):
            return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        _require(not f.read(1) and sig(before)==sig(os.fstat(f.fileno()))==sig(p.stat()) and Path(path).resolve(strict=True)==p, 'Executable changed during fingerprinting')
    return {'resolved_path':str(p), 'size_bytes':before.st_size, 'sha256':digest.hexdigest()}


def _absolute(value):
    return type(value) is str and 0 < len(value) <= 4096 and all(c.isprintable() for c in value) and Path(value).is_absolute() and '..' not in Path(value).parts and not value.startswith('//')


def sdk_root(sdk):
    host, target = Path(sdk['host']), Path(sdk['target'])
    _require(tuple(host.parts[-3:]) == ('host','linux','x86_64') and tuple(target.parts[-2:]) == ('target','qnx') and host.parents[2] == target.parents[1], 'SDK host and target must share one SDP 8 installation')
    return host.parents[2]


def validate_identity(sdk, tools):
    """Validate retained data, not current host files; historical reads stay offline."""
    identity = sdk.get('identity')
    _require(type(identity) is dict and set(identity)=={'schema_version','packages','inventory_sha256','executables'}, 'Known SDK identity required')
    _require(type(identity['schema_version']) is int and identity['schema_version']==1, 'Unsupported SDK identity schema')
    rows = identity['packages']; packages = _packages(rows)
    _require(rows == sorted(rows) and identity['inventory_sha256']==_hash(rows), 'SDK inventory digest mismatch')
    _require(sdk['package_version']==packages[ROOT_PACKAGE], 'SDK root package version mismatch')
    sdk_root(sdk)
    _require(type(tools) is dict and set(tools)==set(TOOLS), 'Incomplete tool metadata')
    for name, package in PACKAGE_FOR_TOOL.items():
        _require(tools[name]['version']==packages[package], 'Tool package version mismatch: '+name)
    compiler = tools['qcc']['version']
    _require(type(compiler) is str and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', compiler) and packages[HOST_PREFIX+'gcc'].startswith(compiler+'.'), 'Compiler and GCC package version mismatch')
    for name in TOOLS[-2:]:
        v = tools[name]['version']
        _require(type(v) is str and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',v), 'Unknown QEMU version')
    files = identity['executables']
    _require(type(files) is dict and set(files)==set(TOOLS), 'Incomplete executable fingerprints')
    for name, row in files.items():
        _require(type(row) is dict and set(row)=={'resolved_path','size_bytes','sha256'}, 'Invalid executable identity')
        _require(_absolute(row['resolved_path']) and type(row['size_bytes']) is int and 0 < row['size_bytes'] <= FILE_CAP and type(row['sha256']) is str and HEX.fullmatch(row['sha256']), 'Invalid executable fingerprint')
        if name in TOOLS[:4]:
            path = Path(row['resolved_path']); allowed = (Path(sdk['host']),)
            if name=='mkqnximage': allowed += (sdk_root(sdk)/'host/common/bin',)
            _require(any(a in path.parents for a in allowed), 'SDK executable outside selected installation')
    return identity


def collect_identity(sdk, tools, scratch, env):
    """Explicitly selected trusted local QSC executable, read-only inventory query."""
    selected = env.get(QSC_ENV)
    _require(_absolute(selected), QSC_ENV+' must identify an absolute Software Center executable')
    qsc = Path(selected).resolve(strict=True)
    _require(qsc.name == 'qnxsoftwarecenter_clt' and qsc.is_file() and os.access(qsc,os.X_OK), 'Invalid Software Center executable')
    destination = sdk_root(sdk)
    _require(destination.resolve(strict=True)==destination, 'SDK installation path changed')
    out, err = scratch/'sdk-packages.txt', scratch/'sdk-packages.stderr'
    result = capture([str(qsc),'-destination',str(destination),'-listInstalled'], scratch, env, out, err, timeout=120, cap=INVENTORY_CAP)
    _require(result['outcome']=='completed' and result['cleanup']=='COMPLETE' and result['returncode']==0, 'SDK inventory query failed; inspect private preflight logs')
    rows = parse_inventory(out.read_bytes())
    packages = dict(rows)
    new_sdk = {**sdk, 'package_version':packages[ROOT_PACKAGE], 'identity':{
        'schema_version':1,'packages':rows,'inventory_sha256':_hash(rows),
        'executables':{name:_fingerprint(tools[name]['path']) for name in TOOLS}}}
    new_tools = {name:dict(row) for name,row in tools.items()}
    for name, package in PACKAGE_FOR_TOOL.items():
        new_tools[name]['version']=packages[package]
    validate_identity(new_sdk,new_tools)
    return new_sdk,new_tools


def verify_live_tools(environment, env):
    """Opt-in runs: rehash selected executables at stage boundaries, not on evidence replay."""
    sdk,tools = environment['sdk'],environment['tools']
    if 'identity' not in sdk:
        return
    identity = validate_identity(sdk,tools)
    for key, field in (('QNX_HOST','host'),('QNX_TARGET','target')):
        _require(env.get(key) and str(Path(env[key]).resolve(strict=True))==sdk[field], 'SDK environment changed: '+key)
    for name in TOOLS:
        path = tools[name]['path']
        _require(shutil.which(name,path=env.get('PATH',''))==path and _fingerprint(path)==identity['executables'][name], 'Selected executable changed: '+name)

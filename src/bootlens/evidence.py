"""M4.9: local controlled-run evidence, not attestation or release permission."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import stat
import uuid

from .artifacts import verify_artifacts, _relative_hash, DISK
from .build_manifest import verify_prepared
from .event_parser import EventIdentity, EventParseError, parse_serial, PARSER_VERSION
from .process_runner import LOG_CAP, LINE_CAP
from .runtime_validation import evaluate_runtime
from .run_workspace import write_private
from .workspace import canonical_json

EVIDENCE = 'evidence.json'
BINDING = 'evidence-binding.json'
RECORD_CAP = 16 * 1024 * 1024


class EvidenceError(ValueError):
    exit_code = 2
    status = 'ERROR'
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _require(condition, message, code='INVALID_EVIDENCE'):
    if not condition:
        raise EvidenceError(code, message)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path, limit=RECORD_CAP):
    _require(path.resolve(strict=True) == path, 'Unexpected evidence path')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        def sig(x):
            return (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
        _require(stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid() and
                 s.st_nlink == 1 and stat.S_IMODE(s.st_mode) == 0o600 and s.st_size <= limit,
                 'Invalid private evidence file: ' + path.name)
        data = f.read(limit + 1)
        _require(len(data) == s.st_size and sig(s) == sig(os.fstat(f.fileno())) == sig(path.lstat()),
                 'Evidence changed during read: ' + path.name)
    return data


def _record(path):
    raw = _read(path)
    obj = json.loads(raw)
    _require(type(obj) is dict and canonical_json(obj) == raw, 'Noncanonical evidence record: ' + path.name)
    return obj, raw


def _equal(a, b):
    return canonical_json(a) == canonical_json(b)


def _atomic_new(path, data):
    """Publish a fully fsynced file atomically, with no destination replacement."""
    tmp = path.parent / ('.evidence-' + uuid.uuid4().hex + '.tmp')
    write_private(tmp, data)
    try:
        os.link(tmp, path, follow_symlinks=False)
    finally:
        tmp.unlink()
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _capture(c, serial, diagnostic):
    flags = ('launched', 'intentional_stop', 'term_sent', 'kill_sent', 'reaped', 'pipes_closed', 'group_empty')
    counts = ('serial_bytes', 'diagnostic_bytes', 'terminal_count', 'completion_count')
    keys = {*flags, *counts, 'outcome', 'cleanup', 'returncode', 'pid', 'error', 'cleanup_error', 'elapsed_seconds'}
    _require(type(c) is dict and set(c) == keys, 'Invalid runner capture fields', 'RUNNER_ERROR')
    _require(all(type(c[k]) is bool for k in flags) and all(type(c[k]) is int and 0 <= c[k] <= LOG_CAP for k in counts), 'Invalid runner capture types', 'RUNNER_ERROR')
    _require(c['serial_bytes'] == len(serial) and c['diagnostic_bytes'] == len(diagnostic) and len(serial)+len(diagnostic) <= LOG_CAP, 'Runner stream lengths differ', 'RUNNER_ERROR')
    _require(type(c['elapsed_seconds']) in (int, float) and math.isfinite(c['elapsed_seconds']) and c['elapsed_seconds'] >= 0, 'Invalid elapsed time', 'RUNNER_ERROR')
    _require(c['returncode'] is None or (type(c['returncode']) is int and -(2**31) <= c['returncode'] < 2**31), 'Invalid process return code', 'RUNNER_ERROR')
    _require(all(c[k] is None or (type(c[k]) is str and 0 < len(c[k]) <= 4096) for k in ('error','cleanup_error')), 'Invalid runner errors', 'RUNNER_ERROR')
    _require(c['outcome'] in ('completed','timeout','launch_error','interrupted','overflow','internal_error'), 'Unknown runner outcome', 'RUNNER_ERROR')
    if c['launched']:
        _require(type(c['pid']) is int and c['pid'] > 0 and c['cleanup']=='COMPLETE' and c['reaped'] and c['pipes_closed'] and c['group_empty'] and c['returncode'] is not None and c['cleanup_error'] is None, 'Owned process cleanup unconfirmed', 'RUNNER_ERROR')
    else:
        _require(c['pid'] is None and c['cleanup']=='NOT_STARTED' and c['returncode'] is None and not any(c[k] for k in flags) and not serial and not diagnostic, 'Invalid unlaunched capture', 'RUNNER_ERROR')
    complete = c['outcome']=='completed'
    if complete:
        _require(c['launched'] and c['intentional_stop'] and c['term_sent'] and not c['kill_sent'] and c['error'] is None and c['returncode'] in (0,-15) and c['terminal_count']==c['completion_count']==1, 'Invalid completed transport', 'RUNNER_ERROR')
    else:
        _require(c['error'] is not None, 'Failed runner missing error', 'RUNNER_ERROR')
    return complete


def _derive(path):
    p = verify_prepared(path)
    root, m = p.workspace.path, p.manifest
    artifacts = verify_artifacts(root, before_launch=False)
    a, a_raw = _record(root/'artifacts.json')
    _require(_equal(a, artifacts), 'Artifact record changed', 'ARTIFACT_MISMATCH')
    start, start_raw = _record(root/'runner-start.json')
    expected = {**p.binding, 'schema_version':1, 'argv':a['launch_argv'],
                'artifacts_sha256':_digest(a_raw), 'ifs_sha256':a['ifs_sha256'],
                'initial_disk_sha256':a['initial_disk_sha256'],
                'boot_timeout_seconds':m['build_policy']['boot_timeout_seconds'],
                'log_limit_bytes':LOG_CAP, 'line_limit_bytes':LINE_CAP}
    _require(_equal(start, expected), 'Runner launch identity mismatch', 'IDENTITY_MISMATCH')
    r, r_raw = _record(root/'runner.json')
    raw = _read(root/'serial.log', LOG_CAP)
    stderr = _read(root/'qemu.stderr.log', LOG_CAP)
    complete = _capture(r.get('capture'), raw, stderr)
    c = r['capture']
    disk = _relative_hash(root, DISK)
    _require(disk['size_bytes']==a['initial_disk']['size_bytes'] and stat.S_IMODE((root/DISK).stat().st_mode)==0o600, 'Final disk size or permissions differ', 'ARTIFACT_MISMATCH')
    required = {**expected, 'scope':'vm_transport_only', 'status':'CAPTURED' if complete else 'ERROR',
                'exit_code':0 if complete else 2, 'runtime_verified':False, 'release_authorised':False,
                'variant':m['variant'], 'workspace':str(root), 'capture':c, 'postlaunch_integrity':True,
                'serial_sha256':_digest(raw), 'diagnostic_sha256':_digest(stderr), 'final_disk_sha256':disk['sha256']}
    _require(_equal(r, required), 'Runner metadata or retained log/disk digest mismatch', 'RUNNER_ERROR')
    identity = EventIdentity(p.workspace.run_id, p.manifest_sha256, m['contract_sha256'], m['config_sha256'])
    semantic = evaluate_runtime(raw, root)
    try:
        parsed = parse_serial(raw, identity)
        events = list(parsed.events)
        if complete:
            _require(len(parsed.startup_complete_lines)==c['completion_count'], 'Runner completion count mismatch', 'RUNNER_ERROR')
    except EventParseError:
        events = []
    diagnostics = list(semantic['diagnostics'])
    if not complete:
        diagnostics.append({'code':'RUNNER_ERROR','severity':'ERROR','service_id':None,'source_refs':[],
                            'message':'Runner outcome: '+c['outcome'],'blocking':True})
    diagnostics.sort(key=lambda d: (d['code'], d['service_id'] or '', d['message']))
    env = m['environment']
    tools = {'sdk':env['sdk']['package_version'], **{k:env['tools'][k]['version'] for k in ('qcc','mkifs','mkqnximage','dumpifs')}, 'qemu':env['tools']['qemu-system-x86_64']['version']}
    record = {k:m[k] for k in ('run_id','scenario_id','variant','contract_sha256','config_sha256','target_arch','vm','fixture_family','plan_sha256')}
    record.update(schema_version=1, source_kind='actual_qnx' if c['launched'] else 'unavailable',
                  manifest_sha256=p.manifest_sha256, ifs_sha256=a['ifs_sha256'], initial_disk_sha256=a['initial_disk_sha256'],
                  tools=tools, raw_serial={'path':'serial.log','sha256':_digest(raw)},
                  runner={k:c[k] for k in ('outcome','cleanup','returncode')}, parser_version=PARSER_VERSION,
                  events=events, diagnostics=diagnostics, host_timestamps={'started_utc':None,'ended_utc':None})
    status = semantic['status'] if complete else 'ERROR'
    binding = {**p.binding, 'evidence_sha256':_digest(canonical_json(record)),
               'runner_sha256':_digest(r_raw),'runner_start_sha256':_digest(start_raw),
               'artifacts_sha256':_digest(a_raw),'diagnostic_sha256':_digest(stderr),
               'final_disk_sha256':disk['sha256'],'runtime_semantics_sha256':_digest(canonical_json(semantic))}
    return {'evidence':record,'binding':binding,'runtime':semantic,'status':status,
            'exit_code':{'PASS':0,'FAIL':1,'ERROR':2}[status], 'runtime_verified':status!='ERROR', 'release_authorised':False}


def _checked(path):
    try:
        return _derive(Path(path))
    except EvidenceError:
        raise
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise EvidenceError('INCOMPLETE_EVIDENCE' if isinstance(exc, FileNotFoundError) else 'INVALID_EVIDENCE', str(exc)[:4096] or type(exc).__name__) from exc


def create_evidence(run_path: Path) -> dict:
    """Only controlled local run records; no fixture imports or provenance argument."""
    root = Path(run_path)
    result = _checked(root)
    _require(not any(os.path.lexists(root/n) for n in (EVIDENCE, BINDING)), 'Evidence already exists or partial publication; use a fresh run')
    # Sidecar first, evidence.json is the final publication marker. A partial
    # attempt is deliberately not reusable. Both records must revalidate.
    try:
        _atomic_new(root/BINDING, canonical_json(result['binding']))
        _atomic_new(root/EVIDENCE, canonical_json(result['evidence']))
    except OSError as exc:
        raise EvidenceError('INVALID_EVIDENCE', 'Atomic evidence publication failed') from exc
    return verify_evidence(root)


def verify_evidence(run_path: Path) -> dict:
    """Recompute all substantive fields and compare both retained records."""
    root = Path(run_path)
    result = _checked(root)
    try:
        stored, _ = _record(root/EVIDENCE)
        _require(stored.get('source_kind') != 'synthetic_fixture', 'Synthetic fixture cannot qualify', 'SYNTHETIC_EVIDENCE')
        binding, _ = _record(root/BINDING)
        _require(_equal(stored, result['evidence']) and _equal(binding, result['binding']), 'Retained evidence or provenance binding differs')
    except EvidenceError:
        raise
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, RecursionError) as exc:
        raise EvidenceError('INCOMPLETE_EVIDENCE' if isinstance(exc, FileNotFoundError) else 'INVALID_EVIDENCE', str(exc)[:4096] or type(exc).__name__) from exc
    return result

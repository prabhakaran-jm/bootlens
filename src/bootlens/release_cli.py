"""M5.4: local UUID resolution and atomic candidate-scoped gate publication."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import stat
import uuid

from .build_manifest import verify_prepared
from .compare import compare, comparison_error
from .evidence import EvidenceError, _read, RECORD_CAP
from .gate import gate, gate_error, _known_diagnostics
from .qualification import resolve_run
from .workspace import canonical_json

GATE = 'gate.json'


def _uuid(value):
    try:
        return value if type(value) is str and str(uuid.UUID(value)) == value else None
    except (ValueError, TypeError):
        return None


def _paths(repo, root, baseline_id, candidate_id):
    paths = []
    errors = []
    for role, value in (('baseline', baseline_id), ('candidate', candidate_id)):
        try:
            paths.append(None if value is None else resolve_run(repo, root, value))
        except EvidenceError as exc:
            paths.append(None)
            errors.append((exc.code, f'{role}: {exc}'))
    return *paths, errors


def compare_id(repo, root, baseline_id, candidate_id):
    try:
        a, b, errors = _paths(repo, root, baseline_id, candidate_id)
        if errors:
            return comparison_error(_uuid(baseline_id), _uuid(candidate_id), *errors[0])
        if a is None or b is None:
            return comparison_error(_uuid(baseline_id), _uuid(candidate_id), 'INVALID_INPUT', 'Both run UUIDs are required')
        return compare(a, b)
    except (Exception, KeyboardInterrupt):
        return comparison_error(_uuid(baseline_id), _uuid(candidate_id), 'INTERNAL_ERROR', 'Comparison interrupted or unexpected local error')


def _publish(path, result):
    """Publish only within a verified candidate workspace; serialize local writers.

    A stored verdict is a historical decision, never evidence for a new one.
    Do not follow links or replace a record belonging to another candidate.
    """
    prepared = verify_prepared(path)
    if result['candidate_run_id'] != prepared.workspace.run_id:
        raise EvidenceError('IDENTITY_MISMATCH', 'Gate candidate identity differs from workspace')
    data = canonical_json(result)
    if len(data) > RECORD_CAP:
        raise EvidenceError('INVALID_EVIDENCE', 'Gate record exceeds size limit')
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    tmp = '.gate-' + uuid.uuid4().hex + '.tmp'
    created = False
    try:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise EvidenceError('INVALID_PATH', 'Candidate directory must be private')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.path.lexists(path/GATE):
            old = _read(path/GATE)
            record = json.loads(old)
            if (type(record) is not dict or canonical_json(record) != old or
                    record.get('schema_version') != 1 or record.get('candidate_run_id') != path.name or
                    set(record) != set(result)):
                raise EvidenceError('INVALID_EVIDENCE', 'Existing gate record is invalid or belongs to another candidate')
            if old == data:
                os.fsync(fd)
                return
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                      0o600, dir_fd=fd)
        created = True
        with os.fdopen(out, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, GATE, src_dir_fd=fd, dst_dir_fd=fd)
        created = False
        os.fsync(fd)
        if _read(path/GATE) != data:
            raise EvidenceError('INVALID_EVIDENCE', 'Published gate record differs')
    finally:
        try:
            if created:
                os.unlink(tmp, dir_fd=fd)
        finally:
            os.close(fd)


def gate_id(repo, root, baseline_id, candidate_id):
    """Recompute, then publish; never return PASS if publication fails."""
    a = b = None
    result = None
    try:
        a, b, errors = _paths(repo, root, baseline_id, candidate_id)
        if errors:
            result = gate_error(_uuid(baseline_id), _uuid(candidate_id), *errors[0],
                                reasons=_known_diagnostics(a, b))
        else:
            result = gate(a, b)
        # A missing/unresolvable candidate, self-comparison or invalid manifest
        # must not write into an arbitrary or baseline workspace.
        if b is None or a == b:
            return result
        try:
            verify_prepared(b)
        except (Exception, KeyboardInterrupt):
            if result['verdict'] == 'ERROR':
                return result
            raise
        _publish(b, result)
        return result
    except (Exception, KeyboardInterrupt):
        reasons = [r for r in (result or {}).get('reasons', []) if r['blocking']]
        return gate_error(_uuid(baseline_id), _uuid(candidate_id), 'INVALID_EVIDENCE',
                          'Gate evaluation or atomic publication failed; do not use a saved verdict', reasons=reasons)

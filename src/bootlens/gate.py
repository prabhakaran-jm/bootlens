"""M5.3: deterministic release policy over independently revalidated local runs."""
from __future__ import annotations

from pathlib import Path
import uuid

from .compare import compare
from .evidence import EvidenceError, verify_evidence
from .workspace import canonical_json

SCOPE = 'selected-startup-sources-only'
FAILURE_CODES = frozenset({'INVALID_RESPONSE', 'IPC_TIMEOUT', 'MISSING_SERVICE',
                           'PREREQUISITE_FAILED', 'DEPENDENCY_ORDER_VIOLATION'})
EXPECTED_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError,
                   OverflowError, RecursionError, AttributeError)


def _id(path):
    try:
        name = Path(path).name
        return name if str(uuid.UUID(name)) == name else None
    except (ValueError, TypeError, OSError):
        return None


def _reason(code, message):
    return {'code': code, 'severity': 'ERROR', 'service_id': None,
            'source_refs': [], 'message': (message or code)[:4096], 'blocking': True}


def _sorted_reasons(reasons):
    def source(r):
        return r['path'], r['line_start'], r['line_end']
    unique = {}
    for d in reasons:
        item = dict(d, source_refs=sorted(d['source_refs'], key=source))
        unique[canonical_json(item)] = item
    def key(d):
        refs = tuple(map(source, d['source_refs']))
        return (d['code'], d['service_id'] or '', refs[0] if refs else ('',0,0),
                d['severity'], d['message'], d['blocking'], refs)
    return sorted(unique.values(), key=key)


def _record(baseline_id, candidate_id, verdict, reasons, regressions, coverage, refs):
    return {'schema_version': 1, 'baseline_run_id': baseline_id,
            'candidate_run_id': candidate_id, 'verdict': verdict,
            'exit_code': {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[verdict],
            'release_authorised': verdict == 'PASS', 'reasons': _sorted_reasons(reasons),
            'regressions': regressions, 'coverage': coverage, 'evidence_refs': refs}


def gate_error(baseline_id, candidate_id, code, message, *, reasons=()):
    """Error-only constructor for future CLI validation/persistence failures."""
    return _record(_id(baseline_id), _id(candidate_id), 'ERROR',
                   [_reason(code, message), *reasons], [],
                   {'scope': SCOPE, 'unselected_sources': 'unanalysed',
                    'baseline_required': True, 'comparison': 'UNVERIFIED',
                    'runtime_verified': False, 'source_kind': 'unavailable',
                    'baseline_static_status': 'UNKNOWN', 'candidate_static_status': 'UNKNOWN',
                    'baseline_readiness': 'UNKNOWN', 'candidate_readiness': 'UNKNOWN',
                    'baseline_sources': [], 'candidate_sources': [],
                    'required_services': [], 'ready_required_services': [],
                    'declared_edges': None, 'satisfied_edges': None}, {})


def _require(condition, message):
    if not condition:
        raise EvidenceError('INVALID_EVIDENCE', message)


def _decide(c):
    """Pure internal policy; only gate() supplies a freshly validated comparison.

    A saved JSON comparison is never a production input to this function.
    """
    _require(c['status'] == 'COMPARED' and type(c['exit_code']) is int and c['exit_code'] == 0
             and c['qualification'] == 'QUALIFIED' and c['compatibility'] == 'COMPATIBLE'
             and c['runtime_verified'] is True and c['release_authorised'] is False
             and c['baseline_readiness'] == 'PASS', 'Complete qualified comparison required')
    a, b = c['baseline_run_id'], c['candidate_run_id']
    _require(_id(a) == a and _id(b) == b and a is not None and b is not None and a != b,
             'Distinct canonical run identities required')
    refs = c['evidence_refs']
    _require(set(refs) == {'baseline','candidate'} and all(
        refs[role]['run_id'] == rid and refs[role]['source_kind'] == 'actual_qnx'
        for role,rid in (('baseline',a),('candidate',b))), 'Actual bound evidence required')
    ao, bo = (c['runtime_overlay'][r] for r in ('baseline','candidate'))
    _require(all(o['static_scope'] == SCOPE and o['static_status'] in ('OK','WARN')
                 and o['selected_sources'] for o in (ao,bo)), 'Mandatory static coverage unavailable')
    services = c['services']
    ids = [s['service_id'] for s in services]
    _require(len(ids) == len(set(ids)) and set(ids) == {n['service_id'] for n in ao['nodes']} ==
             {n['service_id'] for n in bo['nodes']}, 'Incomplete service coverage')
    required = []
    ready = []
    for s in services:
        before, after = s['baseline'], s['candidate']
        _require(type(s['required']) is bool and s['required'] is before['required'] is after['required']
                 and before['state'] in ('PASS','FAIL','BLOCKED') and after['state'] in ('PASS','FAIL','BLOCKED'),
                 'Incomplete terminal service coverage')
        if s['required']:
            required.append(s['service_id'])
            _require(before['state'] == 'PASS', 'Baseline required service not ready')
            if after['state'] == 'PASS':
                ready.append(s['service_id'])
    _require(bool(required), 'Missing required services')
    def edges(o):
        pairs = [(e['prerequisite_id'], e['service_id']) for e in o['edges']]
        _require(len(pairs) == len(set(pairs)) and all(x in ids and y in ids for x,y in pairs),
                 'Invalid declared edge coverage')
        return set(pairs)
    _require(edges(ao) == edges(bo), 'Dependency coverage differs')
    _require(all(e['observed']['status'] in ('SATISFIED','BLOCKED') for e in ao['edges'])
             and not ao['order_violations'], 'Baseline ordering not satisfied')
    states = [e['observed']['status'] for e in bo['edges']]
    _require(all(s in ('SATISFIED','BLOCKED','VIOLATED') for s in states), 'Missing runtime edge observation')
    _require(states.count('VIOLATED') == len(bo['order_violations']), 'Ordering observations disagree')
    reasons = c['reasons']
    _require(all(d['code'] in FAILURE_CODES or d['code'] == 'FUNCTIONAL_RESPONSE_OK' for d in reasons),
             'Unexpected infrastructure or evidence diagnostic in complete comparison')
    failed = len(required) != len(ready) or 'VIOLATED' in states
    _require(failed == any(d['blocking'] for d in reasons), 'Contract diagnostics disagree with observations')
    verdict = 'FAIL' if failed else 'PASS'
    _require(c['candidate_readiness'] == verdict, 'Candidate readiness contradicts gate policy')
    coverage = {'scope': SCOPE, 'unselected_sources': 'unanalysed', 'baseline_required': True,
                'comparison': 'VERIFIED', 'runtime_verified': True, 'source_kind': 'actual_qnx',
                'baseline_static_status': ao['static_status'], 'candidate_static_status': bo['static_status'],
                'baseline_readiness': 'PASS', 'candidate_readiness': verdict,
                'baseline_sources': sorted(ao['selected_sources']), 'candidate_sources': sorted(bo['selected_sources']),
                'required_services': sorted(required), 'ready_required_services': sorted(ready),
                'declared_edges': len(states), 'satisfied_edges': states.count('SATISFIED')}
    return _record(a,b,verdict,reasons,c['regressions'],coverage,refs)


def _known_diagnostics(baseline_path, candidate_path):
    """Retain only diagnostics from individually revalidated evidence on ERROR.

    These are not verified comparisons or release evidence. Corrupt records
    cannot contribute claims, and no unverified raw text is used.
    """
    reasons = []
    for role,path in (('Baseline',baseline_path),('Candidate',candidate_path)):
        if path is None:
            continue
        try:
            result = verify_evidence(Path(path))
            if result['evidence']['source_kind'] != 'actual_qnx':
                continue
            for d in result['evidence']['diagnostics']:
                if d['blocking']:
                    reasons.append(dict(d, message=(f'{role} observation (comparison unavailable): '+d['message'])[:4096]))
        except EXPECTED_ERRORS:
            pass
    return reasons


def gate(baseline_path, candidate_path):
    """Read-only authoritative gate for the controlled local QNX fixture scope.

    Accept paths to retained runs, never a saved comparison or verdict. Only
    complete actual evidence and a distinct qualified compatible baseline can
    authorize release. No writes or QNX execution occur here (M5.4 persists).
    """
    try:
        if baseline_path is None:
            raise EvidenceError('BASELINE_REQUIRED', 'A distinct qualified baseline is required')
        if candidate_path is None:
            raise EvidenceError('INVALID_INPUT', 'Candidate run is required')
        c = compare(baseline_path, candidate_path)
        if c['status'] != 'COMPARED':
            d = c['reasons'][0]
            raise EvidenceError(d['code'], d['message'])
        return _decide(c)
    except EvidenceError as exc:
        code, message = exc.code, str(exc)
    except EXPECTED_ERRORS as exc:
        code, message = 'INVALID_EVIDENCE', str(exc) or type(exc).__name__
    return gate_error(_id(baseline_path), _id(candidate_path), code, message,
                      reasons=_known_diagnostics(baseline_path,candidate_path))

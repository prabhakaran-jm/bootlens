"""M5.2: compare revalidated runs; never make a release decision."""
from __future__ import annotations

from pathlib import Path
import uuid

from .analysis import analyse
from .build_manifest import CONTRACT, VARIANTS
from .evidence import EvidenceError
from .qualification import require_compatible


def _require(ok, message):
    if not ok:
        raise EvidenceError('INVALID_EVIDENCE', message)


def _ref(prepared, result):
    e = result['evidence']
    return {**{k: e[k] for k in ('run_id', 'variant', 'source_kind', 'contract_sha256',
                                 'config_sha256', 'manifest_sha256', 'plan_sha256',
                                 'ifs_sha256', 'initial_disk_sha256')},
            'bound_plan_sha256': prepared.binding['bound_plan_sha256'],
            'evidence_sha256': result['binding']['evidence_sha256'],
            'serial_sha256': e['raw_serial']['sha256'],
            'final_disk_sha256': result['binding']['final_disk_sha256'],
            'files': {'manifest': 'manifest.json', 'evidence': 'evidence.json',
                      'binding': 'evidence-binding.json', 'serial': 'serial.log',
                      'runner': 'runner.json'}}


def _overlay(prepared, result):
    """Keep declared graph and observed states separate; never infer launch."""
    m = prepared.manifest
    static = analyse(prepared.workspace.path/'input', CONTRACT, [VARIANTS[m['variant']]])
    _require(static['exit_code'] == 0 and static['input_manifest_sha256'] == m['input_manifest_sha256'],
             'Retained static graph changed or is unsupported')
    graph = static['graph']
    runtime = result['runtime']
    services = runtime['services']
    _require({n['service_id'] for n in graph['nodes']} == set(services), 'Service graph coverage mismatch')
    observed = {}
    for edge in runtime['observed_edges']:
        key = (edge['prerequisite_id'], edge['service_id'])
        _require(key not in observed, 'Duplicate observed edge')
        observed[key] = edge
    edges = []
    for edge in graph['edges']:
        dep, sid = edge['prerequisite'], edge['consumer']
        service = services[sid]
        obs = observed.pop((dep, sid), None)
        if obs is not None:
            _require(service['launch_seq'] == obs['launch_seq'] and obs['status'] in ('SATISFIED','VIOLATED'),
                     'Inconsistent observed launch edge')
            overlay = dict(obs, blocked_seq=None, blocked_by=None)
        elif service['state'] == 'BLOCKED' and service['launch_seq'] is None:
            overlay = {'status': 'BLOCKED', 'prerequisite_id': dep, 'service_id': sid,
                       'launch_seq': None, 'prerequisite_state_at_launch': None,
                       'prerequisite_terminal_seq': None, 'source_ref': service['launch_source'],
                       'blocked_seq': service['terminal_seq'], 'blocked_by': service['prerequisite_id']}
        else:
            # Missing observation is not an inferred violation or success.
            raise EvidenceError('INCOMPLETE_EVIDENCE', f'Missing runtime edge {dep} -> {sid}')
        edges.append({'prerequisite_id': dep, 'service_id': sid,
                      'origin': edge['origin'], 'declared_order': edge['declared_order'],
                      'source_refs': edge['source_refs'], 'observed': overlay})
    _require(not observed, 'Undeclared observed edge')
    return {'static_status': static['static_status'], 'static_scope': graph['scope'],
            'selected_sources': graph['selected_sources'],
            'nodes': [dict(n, observed_state=services[n['service_id']]['state'],
                           observation=services[n['service_id']]) for n in graph['nodes']],
            'edges': sorted(edges, key=lambda e: (e['prerequisite_id'], e['service_id'])),
            'order_violations': runtime['order_violations']}


def _compare_loaded(bp, br, cp, cr):
    """Internal derivation from require_compatible's validated run records."""
    a, b = br['runtime']['services'], cr['runtime']['services']
    _require(set(a) == set(b), 'Declared service coverage differs')
    ao, bo = _overlay(bp, br), _overlay(cp, cr)
    regressions, services = [], []
    for sid in sorted(a):
        before, after = a[sid], b[sid]
        _require(before['required'] == after['required'] and before['expected'] == after['expected'],
                 'Service contract differs')
        changed = before['state'] == 'PASS' and after['state'] in ('FAIL', 'BLOCKED')
        services.append({'service_id': sid, 'required': after['required'],
                         'baseline': before, 'candidate': after,
                         'change': 'REGRESSED' if changed else 'UNCHANGED' if before['state'] == after['state'] else 'CHANGED'})
        if changed:
            regressions.append({'code': 'CANDIDATE_REGRESSION', 'kind': 'service_readiness',
                                'service_id': sid, 'required': after['required'],
                                'baseline_state': before['state'], 'candidate_state': after['state'],
                                'reason': after['reason'], 'expected': after['expected'], 'actual': after['actual'],
                                'prerequisite_id': after['prerequisite_id'],
                                'source_ref': after['launch_source'] if after['state'] == 'BLOCKED' else after['probe_source'],
                                'baseline_seq': before['terminal_seq'], 'candidate_seq': after['terminal_seq']})
    baseline_edges = {(e['prerequisite_id'],e['service_id']): e['observed'] for e in ao['edges']}
    for edge in bo['edges']:
        obs = edge['observed']
        if obs['status'] == 'VIOLATED':
            prev = baseline_edges[(edge['prerequisite_id'],edge['service_id'])]
            sid = edge['service_id']
            regressions.append({'code': 'DEPENDENCY_ORDER_VIOLATION', 'kind': 'dependency_order',
                                'service_id': sid, 'required': b[sid]['required'],
                                'baseline_state': prev['status'], 'candidate_state': obs['status'],
                                'reason': 'DEPENDENCY_ORDER_VIOLATION', 'expected': b[sid]['expected'],
                                'actual': b[sid]['actual'], 'prerequisite_id': edge['prerequisite_id'],
                                'source_ref': obs['source_ref'], 'baseline_seq': prev['launch_seq'],
                                'candidate_seq': obs['launch_seq']})
    regressions.sort(key=lambda r: (r['service_id'], r['kind'], r['prerequisite_id'] or ''))
    return {'schema_version': 1, 'scope': 'comparison_only', 'status': 'COMPARED', 'exit_code': 0,
            'baseline_run_id': bp.workspace.run_id, 'candidate_run_id': cp.workspace.run_id,
            'qualification': 'QUALIFIED', 'compatibility': 'COMPATIBLE',
            'baseline_readiness': br['status'], 'candidate_readiness': cr['status'],
            'runtime_verified': True, 'release_authorised': False,
            'services': services, 'runtime_overlay': {'baseline': ao, 'candidate': bo},
            'regressions': regressions, 'reasons': cr['evidence']['diagnostics'],
            'evidence_refs': {'baseline': _ref(bp,br), 'candidate': _ref(cp,cr)}}


def _requested_id(path):
    try:
        name = Path(path).name
        return name if str(uuid.UUID(name)) == name else None
    except (TypeError, ValueError, OSError):
        return None


def compare(baseline_path, candidate_path):
    """Read-only comparison; exit 0 means comparable, not readiness or release PASS."""
    try:
        return _compare_loaded(*require_compatible(baseline_path, candidate_path))
    except EvidenceError as exc:
        code, message = exc.code, str(exc)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError, RecursionError) as exc:
        code, message = 'INVALID_EVIDENCE', str(exc) or type(exc).__name__
    return comparison_error(_requested_id(baseline_path), _requested_id(candidate_path), code, message)


def comparison_error(baseline_id, candidate_id, code, message):
    """Error-only comparison envelope for CLI input failures."""
    return {'schema_version': 1, 'scope': 'comparison_only', 'status': 'ERROR', 'exit_code': 2,
            'baseline_run_id': baseline_id, 'candidate_run_id': candidate_id,
            'qualification': 'UNKNOWN', 'compatibility': 'UNKNOWN',
            'baseline_readiness': 'ERROR', 'candidate_readiness': 'ERROR',
            'runtime_verified': False, 'release_authorised': False, 'services': [],
            'runtime_overlay': None, 'regressions': [], 'evidence_refs': {},
            'reasons': [{'code': code, 'message': message[:4096], 'severity': 'ERROR',
                         'blocking': True, 'service_id': None, 'source_refs': []}]}

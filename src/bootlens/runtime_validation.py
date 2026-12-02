"""M4.8: independent runtime semantics, not provenance or release authorization."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .build_manifest import verify_prepared, _private_bytes
from .event_parser import EventIdentity, EventParseError, parse_serial


def evaluate_runtime(raw: bytes, run_path: Path) -> dict:
    """Revalidate retained inputs, parse raw bytes and derive a host verdict.

    Invalid workspace/plan inputs raise the underlying verification error. Serial
    framing or semantic errors yield ERROR/2. M4.9 owns runner/provenance checks.
    """
    prepared = verify_prepared(run_path)
    manifest = prepared.manifest
    plan_bytes = _private_bytes(prepared.workspace.path/'input/fixture-plan.json')
    if hashlib.sha256(plan_bytes).hexdigest() != manifest['plan_manifest_sha256']:
        raise ValueError('Retained fixture plan digest mismatch')
    plan = json.loads(plan_bytes)
    identity = EventIdentity(prepared.workspace.run_id, prepared.manifest_sha256,
                             manifest['contract_sha256'], manifest['config_sha256'])
    return _evaluate(raw, identity, plan)


def _evaluate(raw: bytes, identity: EventIdentity, plan: dict) -> dict:
    """Internal pure evaluator: plan is regenerated/verified by the caller."""
    specs = {s['id']: s for s in plan['services']}
    ops = plan['operations']
    refs = {(op['service_id'], op['kind']): op['source_ref'] for op in ops}
    states = {sid: {'required': spec['required'], 'state': 'INITIAL',
                    'expected': spec['probe']['expected'], 'actual': None,
                    'reason': None, 'launch_seq': None, 'channel_seq': None,
                    'terminal_seq': None, 'prerequisite_id': None,
                    'launch_source': refs[sid, 'launch'], 'probe_source': refs[sid, 'probe']}
              for sid, spec in sorted(specs.items())}
    diagnostics = []
    violations = []
    edges = []
    guest_summary = None
    guest_cleanup = None
    error = False
    terminal_states = {'PASS', 'FAIL', 'BLOCKED'}

    def diag(code, message, sid=None, seq=None, kind=None, *, fatal=False, blocking=True):
        nonlocal error
        error |= fatal
        source_refs = [refs[sid, kind]] if (sid, kind) in refs else []
        diagnostics.append({'code': code, 'severity': 'ERROR' if blocking else 'INFO',
                            'service_id': sid, 'source_refs': source_refs,
                            'message': (f'Event {seq}: ' if seq is not None else '') + message,
                            'blocking': blocking})

    def result():
        status = 'ERROR' if error else 'FAIL' if violations or any(
            s['required'] and s['state'] != 'PASS' for s in states.values()) else 'PASS'
        return {'schema_version': 1, 'scope': 'runtime_semantics_only',
                'run_id': identity.run_id, 'manifest_sha256': identity.manifest_sha256,
                'contract_sha256': identity.contract_sha256, 'config_sha256': identity.config_sha256,
                'serial_sha256': hashlib.sha256(raw).hexdigest() if type(raw) is bytes else None,
                'status': status, 'exit_code': {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[status],
                'guest_summary': guest_summary, 'guest_cleanup': guest_cleanup,
                'services': states, 'order_violations': violations, 'observed_edges': edges,
                'diagnostics': sorted(diagnostics, key=lambda d: (d['code'], d['service_id'] or '', d['message'])),
                'runtime_verified': False, 'release_authorised': False}

    try:
        parsed = parse_serial(raw, identity)
    except EventParseError as exc:
        diag(exc.code, str(exc), fatal=True)
        return result()
    events = parsed.events
    guest_summary, guest_cleanup = events[-1]['summary'], events[-1]['cleanup']
    if len(parsed.startup_complete_lines) != 1 or parsed.startup_complete_lines[0] <= parsed.terminal_line:
        diag('INCOMPLETE_EVIDENCE' if not parsed.startup_complete_lines else 'INVALID_EVIDENCE',
             'Require exactly one complete Startup complete line after run_end', fatal=True)
    cursor = 0
    faults = []
    invalid = False

    def skip_blocked():
        nonlocal cursor
        while cursor < len(ops) and ops[cursor]['kind'] == 'probe' and states[ops[cursor]['service_id']]['state'] == 'BLOCKED':
            cursor += 1

    for e in events[1:-1]:
        kind, seq, sid = e['kind'], e['seq'], e['service_id']
        if sid is not None and sid not in specs:
            diag('INVALID_EVIDENCE', 'Unknown service ID', sid, seq, fatal=True)
            invalid = True
            break
        if kind == 'run_error':
            faults.append(e['reason'])
            diag(e['reason'], 'Guest infrastructure fault', sid, seq, fatal=True)
            continue
        if faults:
            diag('INVALID_EVIDENCE', 'Normal service event after infrastructure fault', sid, seq, fatal=True)
            invalid = True
            break
        skip_blocked()
        state = states[sid]
        op_kind = 'launch' if kind in ('service_launch', 'service_blocked') else 'probe'
        if cursor >= len(ops) or (ops[cursor]['kind'], ops[cursor]['service_id']) != (op_kind, sid):
            diag('INVALID_EVIDENCE', 'Event does not match next retained plan operation', sid, seq, op_kind, fatal=True)
            invalid = True
            break
        def impossible(message):
            diag('INVALID_EVIDENCE', message, sid, seq, op_kind, fatal=True)
        deps = specs[sid]['requires']
        if kind == 'service_launch':
            if state['state'] != 'INITIAL':
                impossible('Duplicate or impossible launch'); invalid = True; break
            state.update(state='LAUNCHED', launch_seq=seq)
            for dep in sorted(deps):
                before = states[dep]['state']
                edge = {'prerequisite_id': dep, 'service_id': sid, 'launch_seq': seq,
                        'prerequisite_state_at_launch': before,
                        'prerequisite_terminal_seq': states[dep]['terminal_seq'],
                        'source_ref': refs[sid, 'launch'],
                        'status': 'SATISFIED' if before == 'PASS' else 'VIOLATED'}
                edges.append(edge)
                if before != 'PASS':
                    violations.append(edge.copy())
                    diag('DEPENDENCY_ORDER_VIOLATION', f'{sid} launched before {dep} PASS', sid, seq, 'launch')
            cursor += 1
        elif kind == 'service_blocked':
            dep = e['prerequisite_id']
            if state['state'] != 'INITIAL' or dep not in deps or states[dep]['state'] not in ('FAIL', 'BLOCKED'):
                impossible('Blocked service lacks an observed failed prerequisite'); invalid = True; break
            state.update(state='BLOCKED', reason=e['reason'], terminal_seq=seq, prerequisite_id=dep)
            diag(e['reason'], f'Launch blocked by {dep}', sid, seq, 'launch', blocking=state['required'])
            cursor += 1
        elif kind == 'channel_found':
            if state['state'] != 'LAUNCHED':
                impossible('Discovery requires one prior launch and no prior discovery'); invalid = True; break
            state.update(state='CHANNEL_FOUND', channel_seq=seq)
        elif kind == 'readiness':
            reason, actual, expected = e['reason'], e['actual'], e['expected']
            needed = 'LAUNCHED' if reason == 'MISSING_SERVICE' else 'CHANNEL_FOUND'
            if (state['state'] != needed or expected != state['expected'] or
                (reason == 'FUNCTIONAL_RESPONSE_OK' and actual != expected) or
                (reason == 'INVALID_RESPONSE' and actual == expected)):
                impossible('Readiness conflicts with discovery state or contract response'); invalid = True; break
            state.update(state=e['verdict'], reason=reason, actual=actual, terminal_seq=seq)
            diag(reason, f'Expected {expected}, actual {actual}', sid, seq, 'probe',
                 blocking=state['required'] and e['verdict'] != 'PASS')
            cursor += 1
    skip_blocked()
    if not faults and not invalid and (cursor != len(ops) or any(s['state'] not in terminal_states for s in states.values())):
        diag('INCOMPLETE_EVIDENCE', 'Missing terminal service coverage or retained plan operations', fatal=True)
    if guest_cleanup != 'COMPLETE':
        diag('CLEANUP_ERROR', 'Guest cleanup failed', fatal=True)
    if ('CLEANUP_ERROR' in faults) != (guest_cleanup == 'FAILED'):
        diag('INVALID_EVIDENCE', 'Cleanup reason and terminal cleanup disagree', fatal=True)
    # Guest summary is independently derived from service/plan state; the OS
    # marker is separate and must not alter the expected guest summary.
    if faults or invalid or guest_cleanup != 'COMPLETE' or cursor != len(ops) or any(s['state'] not in terminal_states for s in states.values()):
        expected_summary = 'ERROR'
    elif violations or any(s['required'] and s['state'] != 'PASS' for s in states.values()):
        expected_summary = 'FAIL'
    else:
        expected_summary = 'PASS'
    if guest_summary != expected_summary:
        diag('INVALID_EVIDENCE', f'Guest summary {guest_summary} disagrees with host-derived {expected_summary}', fatal=True)
    return result()

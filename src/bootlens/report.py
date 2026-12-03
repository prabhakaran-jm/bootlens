"""M6.1: private, deterministic, read-only visualisation of a revalidated gate."""
from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path

from .build_manifest import verify_prepared
from .compare import compare
from .evidence import EvidenceError, _atomic_new, _record, _read, RECORD_CAP
from .gate import gate
from .qualification import resolve_run
from .recommendations import suggestions
from .workspace import canonical_json


STYLE = '''
:root{color-scheme:dark;font:16px/1.5 system-ui,sans-serif;background:#0b1423;color:#e5edf7}
*{box-sizing:border-box}body{max-width:1180px;margin:auto;padding:28px 20px 48px}h1{font-size:2rem;margin:0}h2{font-size:1.35rem;margin:0 0 14px}h3{font-size:1rem;margin:0 0 8px}p{margin:7px 0}small,.muted{color:#a5b7cc}a{color:#7dd3fc}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}section{background:#111f32;border:1px solid #31445e;border-radius:12px;margin:18px 0;padding:20px}.eyebrow{letter-spacing:.13em;color:#67e8f9;font-size:.75rem;font-weight:700}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:16px}.tile{border:1px solid #31445e;border-radius:8px;padding:14px;background:#17283d}.metric{font-size:1.5rem;font-weight:700}.good{color:#86efac}.bad{color:#fca5a5}.warn{color:#fcd34d}.neutral{color:#cbd5e1}table{width:100%;border-collapse:collapse;font-size:.9rem}th,td{text-align:left;padding:10px;border-bottom:1px solid #31445e;vertical-align:top}th{color:#a5b7cc}.scroll{overflow-x:auto}.level{display:flex;justify-content:center;flex-wrap:wrap;gap:10px;margin:10px 0}.node{border:1px solid currentColor;border-radius:7px;padding:10px;min-width:120px;text-align:center;background:#14243a}.arrow{text-align:center;color:#a5b7cc}.edge{padding:8px;border-left:3px solid currentColor;margin:8px 0}.diag{border-top:1px solid #31445e;padding:12px 0}.refs{font-size:.85rem}details{margin-top:10px}summary{cursor:pointer}footer{color:#a5b7cc;font-size:.85rem} @media print{:root{color-scheme:light;background:white;color:black}section,.tile,.node{background:white;color:black;border-color:#777}.good,.bad,.warn,.neutral,.muted,small,a,footer{color:black}}
'''


def _escape(value):
    # Keep unknown values visibly distinct from a successful response.
    return html.escape('UNKNOWN' if value is None else str(value), quote=True)


def _tone(state):
    return {'PASS': 'good', 'QUALIFIED': 'good', 'SATISFIED': 'good',
            'FAIL': 'bad', 'BLOCKED': 'bad', 'VIOLATED': 'bad',
            'ERROR': 'warn'}.get(state, 'neutral')


def _status(state):
    return f'<strong class="{_tone(state)}">{_escape(state)}</strong>'


def graph_levels(nodes, edges):
    """Stable topological layers; unresolved remainder is explicitly labelled."""
    remaining = set(nodes)
    pairs = set(edges)
    if any(a not in remaining or b not in remaining for a, b in pairs):
        raise ValueError('Graph edge endpoint missing')
    levels = []
    while remaining:
        level = sorted(n for n in remaining if not any(b == n and a in remaining for a, b in pairs))
        if not level:
            break
        levels.append(level)
        remaining.difference_update(level)
    return levels, sorted(remaining)


def _graph(overlay):
    nodes = {n['service_id']: n for n in overlay['nodes']}
    edges = sorted(overlay['edges'], key=lambda e: (e['prerequisite_id'], e['service_id']))
    levels, unresolved = graph_levels(nodes, [(e['prerequisite_id'], e['service_id']) for e in edges])
    out = ['<p class="muted">Declared dependency levels / observed service states</p>']
    for i, level in enumerate(levels):
        if i:
            out.append('<div class="arrow" aria-hidden="true">↓</div>')
        out.append('<div class="level">')
        for sid in level:
            obs = nodes[sid]['observation']
            out.append(f'<div class="node {_tone(obs["state"])}"><strong>{_escape(sid)}</strong><br>{_status(obs["state"])}<br><small>Expected {_escape(obs["expected"])} / actual {_escape(obs["actual"])}</small></div>')
        out.append('</div>')
    if unresolved:
        out.append('<p class="warn">Cycle or downstream of cycle: '+_escape(', '.join(unresolved))+' — ordering unresolved.</p>')
    out.append('<h3>Observed dependency edges</h3>')
    for edge in edges:
        o = edge['observed']
        out.append(f'<div class="edge {_tone(o["status"])}">{_escape(edge["prerequisite_id"])} → {_escape(edge["service_id"])} · {_status(o["status"])}<br><small>Launch event {_escape(o["launch_seq"])} · prerequisite terminal event {_escape(o["prerequisite_terminal_seq"])} · blocked by {_escape(o["blocked_by"])}</small></div>')
    if not edges:
        out.append('<p>No declared edges.</p>')
    return ''.join(out)


def render_html(record, comparison=None, *, scenario=None, provenance='unavailable'):
    """Pure presentation; caller supplies validated records. Never a gate evaluator.

    Synthetic rendering is an explicit test/demo provenance, not a production
    input route. Unknown provenance never appears as actual execution.
    """
    if provenance not in ('actual_qnx', 'synthetic', 'unavailable'):
        raise ValueError('Invalid report provenance')
    if provenance == 'actual_qnx' and (record['coverage']['source_kind'] != 'actual_qnx' or comparison is None):
        raise ValueError('Actual report requires verified comparison')
    refs = {}
    def link(ref):
        if ref is None:
            return 'UNKNOWN'
        key = hashlib.sha256(canonical_json(ref)).hexdigest()
        refs[key] = ref
        label = f"{ref['path']}:{ref['line_start']}–{ref['line_end']}"
        return f'<a href="#source-{key}">{_escape(label)}</a>'
    coverage = record['coverage']
    verdict = record['verdict']
    label = {'actual_qnx': 'ACTUAL QNX — revalidated local evidence',
             'synthetic': 'SYNTHETIC — test fixture, not actual QNX evidence',
             'unavailable': 'UNKNOWN / UNAVAILABLE — comparison not verified'}[provenance]
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">',
           '<title>BootLens | Startup verification</title><style>', STYLE, '</style></head><body>',
           '<header><div class="eyebrow">BOOTLENS / LOCAL EVIDENCE REPORT</div><h1>Startup release verification</h1>',
           f'<p>{_escape(label)}</p><p class="muted">Scenario: {_escape(scenario)} · Selected startup sources only</p></header>',
           '<section><h2>Authoritative gate decision</h2><div class="grid">',
           f'<div class="tile"><small>Gate verdict</small><div id="gate-verdict" class="metric {_tone(verdict)}">{_escape(verdict)}</div><p>Gate exit code: {_escape(record["exit_code"])}</p></div>',
           f'<div class="tile"><small>Baseline readiness</small><div class="metric">{_status(coverage["baseline_readiness"])}</div><p>{"QUALIFIED" if coverage["comparison"] == "VERIFIED" else "Qualification unknown"}</p></div>',
           f'<div class="tile"><small>Candidate readiness</small><div class="metric">{_status(coverage["candidate_readiness"])}</div><p>Release authorised in gate JSON: {_escape(str(record["release_authorised"]).lower())}</p></div></div>',
           '<p class="muted">Historical scoped decision, not current release authority. Run the gate again for release acceptance. Report generation has its own exit code.</p>',
           f'<p>Baseline UUID: <code>{_escape(record["baseline_run_id"])}</code><br>Candidate UUID: <code>{_escape(record["candidate_run_id"])}</code></p></section>']
    if comparison is not None:
        out.append('<section><h2>Declared graph and runtime overlay</h2><div class="grid">')
        for role in ('baseline', 'candidate'):
            out.append(f'<div><h3>{role.title()}</h3>'+_graph(comparison['runtime_overlay'][role])+'</div>')
        out.append('</div></section><section><h2>Service comparison</h2><div class="scroll"><table><thead><tr><th>Service</th><th>Baseline</th><th>Candidate</th><th>Expected / actual</th><th>Reason and source</th></tr></thead><tbody>')
        for s in sorted(comparison['services'], key=lambda s:s['service_id']):
            b, c = s['baseline'], s['candidate']
            ref = c['launch_source'] if c['state']=='BLOCKED' else c['probe_source']
            out.append(f'<tr><td>{_escape(s["service_id"])}<br><small>{"Required" if s["required"] else "Optional"}</small></td><td>{_status(b["state"])}<br><small>{_escape(b["expected"])} / {_escape(b["actual"])}</small></td><td>{_status(c["state"])}</td><td>{_escape(c["expected"])} / {_escape(c["actual"])}</td><td>{_escape(c["reason"])}<br>Event {_escape(c["terminal_seq"])} · {link(ref)}</td></tr>')
        out.append('</tbody></table></div></section>')
    else:
        out.append('<section><h2>Runtime comparison</h2><p>UNKNOWN — no verified comparison or dependency coverage. No healthy state is inferred.</p></section>')
    out.append('<section><h2>Gate diagnostics</h2>')
    for index, d in enumerate(record['reasons'], 1):
        out.append(f'<div id="diagnostic-{index}" class="diag"><strong>{_escape(d["code"])}</strong> · {_escape(d["service_id"])}<p>{_escape(d["message"])}</p><div class="refs">'+ ' · '.join(link(r) for r in d['source_refs'])+'</div></div>')
    out.append('</section><section id="suggested-investigations"><h2>Suggested investigations</h2>')
    out.append('<p class="muted">Rule-based suggestions only — UNVERIFIED, not verified fixes. No changes are applied. A correction requires a separate fresh candidate run and authoritative gate evaluation.</p>')
    advice = suggestions(record, provenance=provenance)
    if advice:
        for item in advice:
            out.append(f'<div class="diag" data-suggestion="{item.diagnostic_index}"><p class="warn"><strong>UNVERIFIED SUGGESTION</strong> · {_escape(item.code)} · {_escape(item.service_id)}</p><p>{_escape(item.explanation)}</p><p>{_escape(item.investigation)}</p><p><a href="#diagnostic-{item.diagnostic_index}">Observed diagnostic {item.diagnostic_index}</a></p></div>')
    elif provenance == 'unavailable' or verdict == 'ERROR':
        out.append('<p>Comparison unverified; no service correction is suggested. Resolve the evidence or baseline error and rerun the gate.</p>')
    elif verdict == 'PASS':
        out.append('<p>No blocking observations to investigate in this candidate. This does not verify any previous suggestion or its causal effect.</p>')
    else:
        out.append('<p>No supported investigation rule for the retained blocking diagnostics. Review the authoritative diagnostics.</p>')
    out.append('</section><section><h2>Verified regressions</h2>')
    if provenance=='unavailable':
        out.append('<p>UNKNOWN — regressions cannot be verified.</p>')
    else:
        out.append(f'<p>{len(record["regressions"])} regression(s)</p>')
    for r in record['regressions']:
        out.append(f'<div class="diag">{_escape(r["service_id"])} · {_escape(r["reason"])} · {_status(r["baseline_state"])} → {_status(r["candidate_state"])}<br>Baseline event {_escape(r["baseline_seq"])} / candidate event {_escape(r["candidate_seq"])} · {link(r["source_ref"])}</div>')
    out.append('</section><section><h2>Source references</h2>')
    for key, ref in sorted(refs.items(), key=lambda item:(item[1]['path'],item[1]['line_start'],item[1]['line_end'])):
        out.append(f'<p id="source-{key}"><code>{_escape(ref["path"])}</code> · lines {_escape(ref["line_start"])}–{_escape(ref["line_end"])}</p>')
    if not refs:
        out.append('<p>No verified source references available.</p>')
    out.append('</section><section><h2>Evidence and scope</h2><p>Unselected sources are unanalysed. No safety certification, full-system correctness or timing guarantee is implied.</p>')
    out.append('<details><summary>Authoritative gate JSON (escaped, read-only)</summary><pre id="gate-json">'+_escape(json.dumps(record,sort_keys=True,ensure_ascii=True,indent=2,allow_nan=False))+'</pre></details></section>')
    out.append('<footer>Private local evaluation material. Publication requires applicable QNX clearance. No network requests, commands or editing controls.</footer></body></html>\n')
    return ''.join(out).encode('utf-8')


def report_error(code, message):
    return {'schema_version':1,'status':'ERROR','exit_code':2,'report_path':None,
            'report_sha256':None,'gate_verdict':None,'gate_exit_code':None,
            'gate_release_authorised':None,'reason':code,'message':message[:4096]}


def report_id(repo, root, candidate_id):
    """Verify stored gate against fresh authoritative evaluation, then render only.

    Existing evidence/gate files are never modified; content-addressed output is
    an atomic new private file. No QNX SDK, QEMU or guest command is invoked.
    """
    try:
        candidate = resolve_run(repo,root,candidate_id)
        prepared = verify_prepared(candidate)
        stored, raw = _record(candidate/'gate.json')
        if stored.get('candidate_run_id') != candidate_id:
            raise EvidenceError('IDENTITY_MISMATCH','Saved gate belongs to another candidate')
        baseline_id = stored.get('baseline_run_id')
        baseline = None if baseline_id is None else resolve_run(repo,root,baseline_id)
        fresh = gate(baseline,candidate)
        if canonical_json(fresh) != raw:
            raise EvidenceError('INVALID_EVIDENCE','Saved gate differs from fresh evaluation; rerun gate')
        comparison = None
        provenance = 'unavailable'
        scenario = None
        if fresh['coverage']['comparison'] == 'VERIFIED':
            comparison = compare(baseline,candidate)
            if (comparison['status'] != 'COMPARED' or comparison['evidence_refs'] != fresh['evidence_refs'] or
                    comparison['regressions'] != fresh['regressions'] or comparison['candidate_readiness'] != fresh['coverage']['candidate_readiness']):
                raise EvidenceError('INVALID_EVIDENCE','Comparison changed during reporting')
            provenance = 'actual_qnx'
            scenario = prepared.manifest['scenario_id']
        data = render_html(stored,comparison,scenario=scenario,provenance=provenance)
        if len(data)>RECORD_CAP or _read(candidate/'gate.json') != raw:
            raise EvidenceError('INVALID_EVIDENCE','Report too large or saved gate changed')
        digest = hashlib.sha256(data).hexdigest()
        dest = candidate / f'report-{digest}.html'
        try:
            _atomic_new(dest,data)
        except FileExistsError:
            if _read(dest) != data:
                raise EvidenceError('INVALID_EVIDENCE','Existing report differs or is unsafe')
        if _read(dest) != data:
            raise EvidenceError('INVALID_EVIDENCE','Report publication mismatch')
        return {'schema_version':1,'status':'GENERATED','exit_code':0,'report_path':str(dest),
                'report_sha256':digest,'gate_verdict':stored['verdict'],'gate_exit_code':stored['exit_code'],
                'gate_release_authorised':stored['release_authorised'],'reason':None,'message':'Historical report only; rerun gate for release acceptance'}
    except EvidenceError as exc:
        return report_error(exc.code,str(exc))
    except (Exception,KeyboardInterrupt):
        return report_error('INVALID_EVIDENCE','Report input, evidence or private publication invalid; rerun gate or inspect local files')

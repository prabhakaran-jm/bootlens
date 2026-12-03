"""M6.3: read-only verification of retained local reports and actual M5 evidence."""
from __future__ import annotations
import argparse
from copy import deepcopy
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import release_checkpoint as release
from bootlens.compare import compare
from bootlens.qualification import resolve_run
from bootlens.report import STYLE, render_html
from bootlens.run_workspace import _root_fd, write_private
from bootlens.workspace import canonical_json

ROOT = Path(__file__).resolve().parents[1]
require, read, digest = release.require, release._read, release.digest
CASES = tuple(release.EXPECTED)
TAGS = set('html head meta title style body header div h1 h2 h3 p section small strong code br table thead tr th tbody td a details summary pre footer'.split())
ATTRS = {'id','class','lang','charset','name','content','http-equiv','aria-hidden','href','data-suggestion'}
CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


class Page(HTMLParser):
    def __init__(self, data):
        super().__init__(convert_charrefs=True)
        self.ids, self.links, self.indices = set(), [], []
        self.buffers = {'gate-json': [], 'gate-verdict': [], 'style': []}
        self.capture = None
        self.csp = []
        self.feed(data.decode('utf-8')); self.close()
        require(self.capture is None, 'Unclosed report data')
        require(all(x.startswith('#') and x[1:] in self.ids for x in self.links), 'Unsafe or broken report link')
        require(self.csp == [CSP] and ''.join(self.buffers['style']) == STYLE, 'Unexpected CSP or stylesheet')
        require({'gate-json','gate-verdict'} <= self.ids, 'Missing gate display')

    def handle_starttag(self, tag, attrs):
        require(tag in TAGS and len(dict(attrs)) == len(attrs), 'Unexpected HTML element/attribute')
        a = dict(attrs)
        require(set(a) <= ATTRS, 'Unexpected HTML attribute')
        if 'id' in a:
            require(a['id'] not in self.ids, 'Duplicate report anchor')
            self.ids.add(a['id'])
        if 'href' in a or tag == 'a':
            require(tag == 'a' and isinstance(a.get('href'),str), 'Unexpected URL attribute')
            self.links.append(a['href'])
        if 'data-suggestion' in a:
            require(tag == 'div', 'Unexpected suggestion element')
            self.indices.append(int(a['data-suggestion']))
        if tag == 'meta' and 'http-equiv' in a:
            require(a['http-equiv'] == 'Content-Security-Policy', 'Unexpected HTTP directive')
            self.csp.append(a.get('content'))
        key = 'style' if tag == 'style' else a.get('id')
        if key in self.buffers:
            require(self.capture is None and not self.buffers[key], 'Duplicate report data')
            self.capture = (key,tag)

    def handle_endtag(self, tag):
        require(tag in TAGS, 'Unexpected closing element')
        if self.capture and self.capture[1] == tag:
            self.capture = None

    def handle_data(self, data):
        if self.capture:
            self.buffers[self.capture[0]].append(data)

    def check_gate(self, gate):
        require(json.loads(''.join(self.buffers['gate-json'])) == gate, 'Embedded gate mismatch')
        require(''.join(self.buffers['gate-verdict']) == gate['verdict'], 'Displayed verdict mismatch')


def report_ledger(cp):
    names = [f'{v}-report.{ext}' for ext in ('json','stderr') for v in sorted(CASES)]
    return ''.join(f'{digest(read(cp/n))}  {n}\n' for n in names).encode()


def check_report(cp, candidate, variant, gate, *, current=False, comparison=None, scenario=None):
    result = json.loads(read(cp/f'{variant}-report.json'))
    sha = result['report_sha256']
    path = candidate/f'report-{sha}.html'
    require(result['status']=='GENERATED' and result['exit_code']==0 and result['gate_verdict']==gate['verdict'] and
            result['gate_exit_code']==gate['exit_code'] and result['gate_release_authorised'] is gate['release_authorised'], 'Report CLI outcome mismatch')
    require(isinstance(sha,str) and len(sha)==64 and all(c in '0123456789abcdef' for c in sha) and str(path)==result['report_path'], 'Report identity mismatch')
    data = read(path)
    require(digest(data)==sha, 'Report hash mismatch')
    page = Page(data); page.check_gate(gate)
    require(b'ACTUAL QNX' in data and b'Historical scoped decision' in data, 'Missing actual provenance or scope')
    blockers = release.EXPECTED[variant][-1]
    expected = [i for i,r in enumerate(gate['reasons'],1) if r['blocking'] and r['code'] in blockers] if current else []
    require(page.indices==expected and data.count(b'UNVERIFIED SUGGESTION')==len(expected), 'Suggestion mismatch')
    for i in expected:
        require(f'#diagnostic-{i}' in page.links, 'Missing suggestion link')
    if current:
        require(data==render_html(gate,comparison,scenario=scenario,provenance='actual_qnx'), 'Current renderer differs')
    return {'sha256':sha,'bytes':len(data),'suggestions':len(expected),'verdict':gate['verdict']}


def escaping_check(gate, comparison):
    # In-memory hostile synthetic presentation only; do not write or relabel actual evidence.
    g=deepcopy(gate); c=deepcopy(comparison)
    hostile='</pre><script>alert(1)</script><img src="https://invalid.example/x" onerror="alert(1)">&\''
    g['reasons'][0]['message']=hostile
    g['reasons'][0]['source_refs'][0]['path']=hostile
    g['reasons'][0]['service_id']=hostile
    data=render_html(g,c,scenario=hostile,provenance='synthetic')
    Page(data).check_gate(g)
    require(b'SYNTHETIC' in data and b'ACTUAL QNX' not in data and b'&lt;script&gt;' in data and b'<script>' not in data and b'<img' not in data, 'Synthetic escaping/provenance mismatch')
    return True


def inspect(repo,root,m5,m61,m62):
    require(len({root,m5,m61,m62})==4 and m5.parent==root and m5.name.startswith('m5.6-release.'), 'Unexpected checkpoint identities')
    for directory in (root,m5,m61,m62):
        require(directory.is_dir() and directory.resolve(strict=True)==directory, 'Invalid checkpoint directory')
        with _root_fd(directory,repo): pass
    require(read(m5/'checkpoint-checksums.sha256')==release.ledger(m5), 'M5 checkpoint ledger mismatch')
    for cp in (m61,m62):
        require(read(cp/'checkpoint-checksums.sha256')==report_ledger(cp), 'Report checkpoint ledger mismatch')
    # Current source differs from M5 by design. Revalidate the retained facts,
    # not the historical source ledger against current source.
    m5_summary=release.inspect(repo,root,m5)
    require(read(m5/'summary.json')==canonical_json(m5_summary), 'M5 summary mismatch')
    baseline=resolve_run(repo,root,m5_summary['runs']['baseline']['run_id'])
    rows={}
    for v in CASES:
        candidate=resolve_run(repo,root,m5_summary['runs'][v]['run_id'])
        raw=read(candidate/'gate.json'); g=json.loads(raw)
        c=compare(baseline,candidate)
        require(c['status']=='COMPARED' and c['evidence_refs']==g['evidence_refs'] and c['regressions']==g['regressions'], 'Comparison mismatch')
        scenario=m5_summary['runs'][v]['manifest_comparable']['scenario_id']
        old=check_report(m61,candidate,v,g)
        new=check_report(m62,candidate,v,g,current=True,comparison=c,scenario=scenario)
        require(old['sha256']!=new['sha256'] and read(candidate/'gate.json')==raw,'Report version or gate changed')
        if v=='faulty': escaping_check(g,c)
        rows[v]={'run_id':candidate.name,'m6_1':old,'m6_2':new}
        print('REPORT:',v,new['verdict'],'SUGGESTIONS:',new['suggestions'],'PASS',flush=True)
    return {'schema_version':1,'scope':'actual_local_m6_reporting_only','status':'PASS','exit_code':0,
            'baseline_run_id':baseline.name,'reports':rows,'synthetic_escaping':'PASS','browser_review':'manual_required',
            'publication_authorised':False,'input_ledgers':{str(p):digest(read(p/'checkpoint-checksums.sha256')) for p in (m5,m61,m62)}}


def checkpoint_ledger(cp):
    return ''.join(f'{digest(read(cp/n))}  {n}\n' for n in ('source-checksums.sha256','source-commit.txt','summary.json')).encode()


def execute(repo,root,m5,m61,m62,verify=None):
    src=release.sources(repo)
    result=inspect(repo,root,m5,m61,m62)
    require(src==release.sources(repo),'Source changed during checkpoint')
    if verify is not None:
        require(verify.parent==root and verify.name.startswith('m6.3-reporting.') and verify.resolve(strict=True)==verify,'Invalid reporting checkpoint')
        with _root_fd(verify,repo): pass
        require(read(verify/'source-checksums.sha256')==src and read(verify/'checkpoint-checksums.sha256')==checkpoint_ledger(verify) and read(verify/'summary.json')==canonical_json(result),'Reporting checkpoint changed')
        print('M6.3_CHECKPOINT_REVALIDATION: PASS',flush=True)
        return verify
    with _root_fd(root,repo): cp=Path(tempfile.mkdtemp(prefix='m6.3-reporting.',dir=root))
    write_private(cp/'source-checksums.sha256',src)
    write_private(cp/'source-commit.txt',subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,timeout=10))
    write_private(cp/'summary.json',canonical_json(result))
    write_private(cp/'checkpoint-checksums.sha256',checkpoint_ledger(cp))
    print('CHECKPOINT_DIR:',cp,flush=True)
    print('M6.3_AUTOMATED_ACCEPTANCE: PASS',flush=True)
    return cp


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for arg in ('work-root','m5-checkpoint','m61','m62'):p.add_argument('--'+arg,type=Path,required=True)
    p.add_argument('--verify-checkpoint',type=Path)
    a=p.parse_args(argv); os.umask(0o077)
    try:execute(ROOT,a.work_root,a.m5_checkpoint,a.m61,a.m62,a.verify_checkpoint)
    except (Exception,KeyboardInterrupt) as e:
        print('M6.3_ACCEPTANCE: ERROR:',e or type(e).__name__,file=sys.stderr);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())

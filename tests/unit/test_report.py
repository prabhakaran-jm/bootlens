"""Host-only mock-boundary tests; no actual QNX execution or reports in Git."""
from pathlib import Path
from html.parser import HTMLParser
import copy
import hashlib
import json
import os

import pytest

from bootlens import report as r
from bootlens.cli import main
from bootlens.gate import gate
from bootlens.compare import compare
from bootlens.release_cli import gate_id
from bootlens.workspace import canonical_json
from test_compare import make
from test_sdk_qualification import known, context

ROOT = Path(__file__).resolve().parents[2]


class Page(HTMLParser):
    def __init__(self, data):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.ids = set()
        self.links = []
        self.in_json = False
        self.raw = ''
        self.feed(data.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append(tag)
        if 'id' in attrs:
            self.ids.add(attrs['id'])
        if tag == 'a':
            self.links.append(attrs['href'])
        if tag == 'pre' and attrs.get('id') == 'gate-json':
            self.in_json = True

    def handle_endtag(self, tag):
        if tag == 'pre':
            self.in_json = False

    def handle_data(self, data):
        if self.in_json:
            self.raw += data


def saved(make, variant='corrected', *, baseline=True):
    a, b = make('baseline'), make(variant)
    root = b.parent.parent
    result = gate_id(ROOT,root,a.name if baseline else None,b.name)
    assert (b/'gate.json').read_bytes() == canonical_json(result)
    return a,b,result


@pytest.mark.parametrize('variant,verdict,edge',[('corrected','PASS','SATISFIED'),('faulty','FAIL','BLOCKED'),('delayed','FAIL','BLOCKED'),('missing','FAIL','BLOCKED'),('early-launch','FAIL','VIOLATED')])
def test_report_variants(make,variant,verdict,edge):
    a,b,g = saved(make,variant)
    assert g['verdict']==verdict
    root=b.parent.parent
    before={p:p.read_bytes() for p in (b/'gate.json',b/'evidence.json',a/'manifest.json',b/'serial.log')}
    result=r.report_id(ROOT,root,b.name)
    assert result['status']=='GENERATED',result
    assert result['exit_code']==0 and result['gate_verdict']==verdict
    assert result['gate_exit_code']==g['exit_code']
    assert result['gate_release_authorised']==g['release_authorised']
    path=Path(result['report_path']);data=path.read_bytes();page=Page(data)
    assert path.parent==b and path.stat().st_mode & 0o777==0o600
    assert path.name=='report-'+hashlib.sha256(data).hexdigest()+'.html'
    assert json.loads(page.raw)==g
    assert b'ACTUAL QNX' in data and edge.encode() in data and b'startup-readiness' in data
    assert b'Historical scoped decision' in data and b'Content-Security-Policy' in data
    assert not {'script','form','iframe','img','object','link'} & set(page.tags)
    assert page.links and all(x.startswith('#') and x[1:] in page.ids for x in page.links)
    inode=path.stat().st_ino
    assert r.report_id(ROOT,root,b.name)==result and path.stat().st_ino==inode
    assert all(p.read_bytes()==v for p,v in before.items())


def test_unknown_error(make):
    a,b,g=saved(make,'faulty',baseline=False)
    result=r.report_id(ROOT,b.parent.parent,b.name)
    assert result['status']=='GENERATED' and result['gate_verdict']=='ERROR'
    data=Path(result['report_path']).read_bytes()
    assert b'UNKNOWN / UNAVAILABLE' in data and b'UNKNOWN \xe2\x80\x94 regressions' in data
    assert b'ACTUAL QNX' not in data and json.loads(Page(data).raw)==g


@pytest.mark.parametrize('file',['serial.log','evidence.json','manifest.json','runtime/disk.raw','build/output/ifs.bin'])
def test_stale_gate(make,file):
    a,b,g=saved(make)
    with (b/file).open('ab') as f:f.write(b'changed')
    result=r.report_id(ROOT,b.parent.parent,b.name)
    assert result['exit_code']==2 and result['report_path'] is None
    assert not list(b.glob('report-*.html'))
    assert (b/'gate.json').read_bytes()==canonical_json(g)


@pytest.mark.parametrize('kind',['symlink','hardlink','noncanonical','other_candidate','fake_pass','missing','permissions'])
def test_invalid_gate(make,tmp_path,kind):
    a,b,g=saved(make,'faulty');p=b/'gate.json';data=p.read_bytes()
    if kind=='missing':p.unlink()
    elif kind in ('symlink','hardlink'):
        p.unlink();other=tmp_path/'other';other.write_bytes(data);other.chmod(0o600)
        if kind=='symlink':p.symlink_to(other)
        else:os.link(other,p)
    elif kind=='noncanonical':p.write_bytes(data+b'\n')
    elif kind=='other_candidate':p.write_bytes(canonical_json(dict(g,candidate_run_id=a.name)))
    elif kind=='fake_pass':p.write_bytes(canonical_json(dict(g,verdict='PASS',exit_code=0,release_authorised=True)))
    else:p.chmod(0o644)
    assert r.report_id(ROOT,b.parent.parent,b.name)['exit_code']==2
    assert not list(b.glob('report-*.html'))


def test_synthetic_and_escaping(make):
    a,b,g=saved(make,'faulty');c=compare(a,b)
    malicious='</pre><script>alert(1)</script><img src="https://example.com">&\''
    g=copy.deepcopy(g);g['reasons'][0]['message']=malicious
    g['reasons'][0]['source_refs'][0]['path']=malicious
    data=r.render_html(g,c,scenario=malicious,provenance='synthetic')
    page=Page(data)
    assert b'SYNTHETIC' in data and b'ACTUAL QNX' not in data
    assert 'script' not in page.tags and 'img' not in page.tags
    assert b'&lt;script&gt;' in data and json.loads(page.raw)==g
    assert all(x.startswith('#') and x[1:] in page.ids for x in page.links)


def test_layout():
    assert r.graph_levels(['c','b','a','d'],[('a','c'),('b','c'),('c','d')])==([['a','b'],['c'],['d']],[])
    assert r.graph_levels(['a','b','c'],[('a','b'),('b','a')])==([['c']],['a','b'])
    with pytest.raises(ValueError):r.graph_levels(['a'],[('a','b')])


@pytest.mark.parametrize('args',[['report','--json'],['report','--gate','../x','--json'],['report','--gate','x','--gate','y','--json'],['report','--gate','x','--unknown','--json']])
def test_bad_cli(args,capsys):
    assert main(args)==2
    out,err=capsys.readouterr();result=json.loads(out)
    assert result['status']=='ERROR' and result['exit_code']==2 and result['report_path'] is None
    assert 'bootlens:' in err


def test_cli(make,capsys):
    a,b,g=saved(make,'faulty')
    assert main(['report','--gate',b.name,'--work-root',str(b.parent.parent),'--json'])==0
    out,err=capsys.readouterr();result=json.loads(out)
    assert not err and result['gate_exit_code']==1 and result['exit_code']==0


def test_existing_unsafe_report(make):
    a,b,g=saved(make)
    result=r.report_id(ROOT,b.parent.parent,b.name);p=Path(result['report_path'])
    p.write_bytes(b'not the report')
    assert r.report_id(ROOT,b.parent.parent,b.name)['exit_code']==2
    assert p.read_bytes()==b'not the report'


def test_publication_error(make,monkeypatch):
    a,b,g=saved(make)
    def fail(*args):raise OSError('injected')
    monkeypatch.setattr(r,'_atomic_new',fail)
    assert r.report_id(ROOT,b.parent.parent,b.name)['exit_code']==2
    assert not list(b.glob('report-*.html'))

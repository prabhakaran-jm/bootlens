import json
from pathlib import Path

import pytest

from bootlens.contracts import ContractError
from bootlens.dependency_graph import build_graph, topology
from bootlens.service_mapping import SourceRef
from bootlens.workspace import snapshot_inputs

ROOT = Path(__file__).resolve().parents[2]
C = '/proc/boot/bl-config healthy &\n'
W = '/proc/boot/bl-worker healthy &\n'
CB = '# bootlens:ready config\n'
WB = '# bootlens:ready worker\n'
HEALTHY = C + CB + W + WB


def make(tmp_path, text=HEALTHY, edit=None, sources=None):
    contract = json.loads((ROOT / 'examples/contracts/startup.json').read_text())
    if edit:
        edit(contract)
    (tmp_path / 'contract.json').write_text(json.dumps(contract))
    sources = sources if sources is not None else {'startup.sh': text}
    for path, content in sources.items():
        (tmp_path / path).write_text(content)
    return snapshot_inputs(tmp_path, 'contract.json', list(sources))


@pytest.mark.parametrize('deps,expected', [
    ({}, ()),
    ({'b': [], 'a': []}, ('a', 'b')),
    ({'z': [], 'b': ['z'], 'a': ['b']}, ('z','b','a')),
    ({'d':['b','c'], 'c':['a'], 'b':['a'], 'a':[]}, ('a','b','c','d')),
    ({'a':['z'], 'b':[], 'z':[]}, ('b','z','a')),
    ({'c':['a'], 'b':[], 'a':[]}, ('a','b','c')),
])
def test_topology(deps, expected):
    result = topology(deps)
    assert result.order == expected
    assert not result.unordered and not result.cycle and not result.diagnostics


@pytest.mark.parametrize('deps,order,unordered,cycle', [
    ({'a':['b'],'b':['a']}, (), ('a','b'), ('a','b','a')),
    ({'b':['a'],'a':['b'],'c':['b'],'d':[]}, ('d',), ('a','b','c'), ('a','b','a')),
    ({'a':['a']}, (), ('a',), ('a','a')),
    ({'z':['y'],'y':['x'],'x':['z']}, (), ('x','y','z'), ('x','y','z','x')),
    ({'a':['missing'],'b':['a'],'c':[]}, ('c',), ('a','b'), ()),
    ({'a':['missing'],'b':['c'],'c':['b']}, (), ('a','b','c'), ('b','c','b')),
])
def test_residual(deps, order, unordered, cycle):
    result = topology(deps)
    assert (result.order,result.unordered,result.cycle) == (order,unordered,cycle)
    assert result.diagnostics and all(d.blocking for d in result.diagnostics)
    if cycle:
        assert all(a in deps[b] for a,b in zip(cycle,cycle[1:]))
        assert any(d.code == 'DEPENDENCY_CYCLE' for d in result.diagnostics)
    else:
        assert not any(d.code == 'DEPENDENCY_CYCLE' for d in result.diagnostics)


def test_cycle_provenance():
    a,b = SourceRef('s.sh',1,1), SourceRef('s.sh',3,3)
    result = topology({'b':['a'],'a':['b']}, {'a':[a], 'b':[b]})
    assert result.diagnostics[0].source_refs == (a,b)
    assert result == topology({'a':['b'],'b':['a']}, {'a':[a], 'b':[b]})


def test_missing_reference():
    ref = SourceRef('s.sh',1,1)
    result = topology({'a':['missing']}, {'a':[ref]})
    assert result.diagnostics[0].source_refs == (ref,)
    assert 'missing' in result.diagnostics[0].message


def test_healthy(tmp_path):
    graph = build_graph(make(tmp_path))
    assert not graph.blocking and not graph.diagnostics
    assert [n.id for n in graph.nodes] == ['config','worker']
    assert graph.topology.order == ('config','worker')
    edge, = graph.edges
    assert (edge.prerequisite,edge.consumer,edge.origin) == ('config','worker','declared')
    assert edge.declared_order == 'barrier_before_consumer'
    assert edge.source_refs == tuple(SourceRef('startup.sh',i,i) for i in range(1,5))
    assert edge.observed_order == 'unknown'
    assert all(n.observed_state == 'unknown' for n in graph.nodes)
    assert graph.evidence_kind == 'static_only'


@pytest.mark.parametrize('text,expected', [
    (C+W+CB+WB,'barrier_after_consumer'),
    (W+WB+C+CB,'barrier_after_consumer'),
    (C+W+WB,'unknown'),
    (CB+C+W+WB,'unknown'),
    (C+CB+CB+W+WB,'unknown'),
    (C+C+CB+W+WB,'unknown'),
    (C+CB+W+W+WB,'unknown'),
    (C+CB+WB,'unknown'),
])
def test_static_order(tmp_path,text,expected):
    graph = build_graph(make(tmp_path,text))
    assert graph.edges[0].declared_order == expected
    assert graph.edges[0].observed_order == 'unknown'
    assert not any(d.code == 'DEPENDENCY_ORDER_VIOLATION' for d in graph.diagnostics)
    if expected == 'barrier_after_consumer':
        assert not graph.blocking


@pytest.mark.parametrize('text,code', [
    (W+WB,'MISSING_LAUNCH'),
    (C+C+CB+W+WB,'AMBIGUOUS_LAUNCH'),
])
def test_required_dependency_unresolved(tmp_path,text,code):
    graph = build_graph(make(tmp_path,text))
    assert graph.blocking
    assert code in {d.code for d in graph.diagnostics}
    diagnostic = next(d for d in graph.diagnostics if d.code == 'INVALID_DEPENDENCY')
    assert diagnostic.service_id == 'worker'
    assert 'config' in diagnostic.message
    assert diagnostic.source_refs
    assert graph.edges[0].declared_order == 'unknown'


def test_unmatched_nodes(tmp_path):
    graph = build_graph(make(tmp_path,HEALTHY+'/bin/other &\n/bin/other &\n'))
    extra = [n for n in graph.nodes if n.kind == 'unmatched_launch']
    assert len(extra)==2 and extra[0].id != extra[1].id
    assert all(n.origin=='source' and n.service_id is None for n in extra)
    assert len(graph.edges)==1 and graph.topology.order==('config','worker')
    assert graph.blocking


def test_no_inferred_edges(tmp_path):
    graph = build_graph(make(tmp_path,HEALTHY+'waitfor /dev/name 2\n',lambda c:c['services'][1].update(requires=[])))
    assert not graph.edges
    assert graph.topology.order == ('config','worker')
    assert any(d.code=='UNMAPPED_OPERATION' for d in graph.diagnostics)


def test_cross_file_order(tmp_path):
    graph = build_graph(make(tmp_path,sources={'z.sh':W+WB,'a.sh':C+CB}))
    assert graph.edges[0].declared_order == 'barrier_before_consumer'
    assert graph.mapping.selected_sources == ('a.sh','z.sh')


def test_contract_order_stability(tmp_path):
    first=build_graph(make(tmp_path)).to_dict()
    second=build_graph(make(tmp_path,edit=lambda c:c['services'].reverse())).to_dict()
    assert first==second


def test_snapshot_not_reopened(tmp_path):
    snapshot=make(tmp_path)
    before=build_graph(snapshot).to_dict()
    (tmp_path/'startup.sh').unlink()
    (tmp_path/'contract.json').unlink()
    assert build_graph(snapshot).to_dict()==before


@pytest.mark.parametrize('edit,code', [
    (lambda c:c['services'][0].update(requires=['worker']),'DEPENDENCY_CYCLE'),
    (lambda c:c['services'][1].update(requires=['missing']),'INVALID_DEPENDENCY'),
])
def test_invalid_contract_rejected_upstream(tmp_path,edit,code):
    with pytest.raises(ContractError) as exc:
        build_graph(make(tmp_path,edit=edit))
    assert exc.value.code==code


def test_serialization(tmp_path):
    result=build_graph(make(tmp_path,HEALTHY+'/bin/other &\n')).to_dict()
    assert json.loads(json.dumps(result))==result
    assert result['blocking'] and result['evidence_kind']=='static_only'
    catalog=json.loads((ROOT/'schemas/codes-v1.json').read_text())['diagnostics']
    assert all(d['code'] in catalog for d in result['diagnostics'])
    assert 'verdict' not in result

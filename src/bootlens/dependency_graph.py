"""M2.6: deterministic declared graph; no fabricated runtime observations."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from heapq import heapify, heappop, heappush
from typing import Mapping, Sequence

from .service_mapping import Diagnostic, MappingResult, SourceRef, map_services
from .workspace import InputSnapshot


@dataclass(frozen=True, slots=True)
class Topology:
    order: tuple[str, ...]
    unordered: tuple[str, ...]
    cycle: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]


def _diag(code: str, sid: str, refs: Sequence[SourceRef], message: str) -> Diagnostic:
    return Diagnostic(code, "error", sid, tuple(sorted(set(refs))), message, True)


def _diagnostic_key(d: Diagnostic) -> tuple:
    return d.code, d.service_id or "", d.source_refs, d.message, d.blocking


def topology(prerequisites: Mapping[str, Sequence[str]],
             source_refs: Mapping[str, Sequence[SourceRef]] | None = None) -> Topology:
    """Kahn order and stable DFS witness for a bounded declared service graph.

    Internal graph helper: input IDs are unique strings and dependencies are
    sequences of IDs. Unknown prerequisites block the consumer and descendants.
    The contract loader independently rejects invalid contracts before analysis.
    A partial order is diagnostic only, never an execution plan.
    """
    refs = source_refs or {}
    outgoing = {sid: set() for sid in prerequisites}
    indegree = {sid: 0 for sid in prerequisites}
    diagnostics = []
    for sid in sorted(prerequisites):
        for dep in sorted(set(prerequisites[sid])):
            indegree[sid] += 1
            if dep not in outgoing:
                diagnostics.append(_diag("INVALID_DEPENDENCY", sid, refs.get(sid, ()),
                                         f"{sid}: unknown prerequisite {dep}"))
            else:
                outgoing[dep].add(sid)
    ready = [sid for sid, count in indegree.items() if count == 0]
    heapify(ready)
    order = []
    while ready:
        sid = heappop(ready)
        order.append(sid)
        for consumer in sorted(outgoing[sid]):
            indegree[consumer] -= 1
            if indegree[consumer] == 0:
                heappush(ready, consumer)
    unordered = tuple(sorted(set(prerequisites) - set(order)))

    # DFS over residual known edges; downstream nodes and missing prerequisites
    # need not be members of a cycle. Return a concrete closed directed witness.
    remaining = set(unordered)
    active: set[str] = set()
    done: set[str] = set()
    stack: list[str] = []

    def visit(sid: str) -> tuple[str, ...]:
        if sid in active:
            return tuple(stack[stack.index(sid):] + [sid])
        if sid in done:
            return ()
        active.add(sid)
        stack.append(sid)
        for consumer in sorted(outgoing[sid] & remaining):
            witness = visit(consumer)
            if witness:
                return witness
        stack.pop()
        active.remove(sid)
        done.add(sid)
        return ()

    cycle = ()
    for sid in unordered:
        cycle = visit(sid)
        if cycle:
            diagnostics.append(_diag("DEPENDENCY_CYCLE", cycle[0],
                [r for node in set(cycle) for r in refs.get(node, ())],
                "Dependency cycle: " + " -> ".join(cycle)))
            break
    return Topology(tuple(order), unordered, cycle,
                    tuple(sorted(diagnostics, key=_diagnostic_key)))


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: str
    kind: str
    origin: str
    service_id: str | None
    executable: str
    required: bool | None
    launch_status: str
    barrier_status: str
    source_refs: tuple[SourceRef, ...]
    observed_state: str = "unknown"


@dataclass(frozen=True, slots=True)
class GraphEdge:
    prerequisite: str
    consumer: str
    source_refs: tuple[SourceRef, ...]
    declared_order: str
    origin: str = "declared"
    observed_order: str = "unknown"


@dataclass(frozen=True, slots=True)
class GraphResult:
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    topology: Topology
    diagnostics: tuple[Diagnostic, ...]
    mapping: MappingResult
    evidence_kind: str = "static_only"

    @property
    def blocking(self) -> bool:
        return any(d.blocking for d in self.diagnostics)

    def to_dict(self) -> dict:
        """JSON-compatible graph output, with explicit unknown runtime state."""
        def with_refs(item):
            value = asdict(item)
            value["source_refs"] = [asdict(r) for r in item.source_refs]
            return value
        return {
            "evidence_kind": self.evidence_kind,
            "scope": self.mapping.scope,
            "selected_sources": list(self.mapping.selected_sources),
            "nodes": [with_refs(n) for n in self.nodes],
            "edges": [with_refs(e) for e in self.edges],
            "topological_order": list(self.topology.order),
            "unordered": list(self.topology.unordered),
            "cycle": list(self.topology.cycle),
            "diagnostics": [d.to_dict() for d in self.diagnostics],
            "blocking": self.blocking,
        }


def _refs(records) -> tuple[SourceRef, ...]:
    return tuple(sorted(set(SourceRef.from_record(r) for r in records)))


def _position(record) -> tuple[str, int]:
    return record.file, record.line_start


def build_graph(snapshot: InputSnapshot) -> GraphResult:
    """Construct declared nodes/edges from the same immutable source snapshot.

    Text order of a BootLens annotation is a static fact only. Even an early
    consumer remains executable in the controlled fixture; runtime validation
    (M4.8) determines DEPENDENCY_ORDER_VIOLATION from actual events.
    """
    mapping = map_services(snapshot)
    by_id = {s["id"]: s for s in snapshot.contract["services"]}
    coverage = {s.service_id: s for s in mapping.services}
    refs = {sid: _refs(c.launch_records + c.barrier_records)
            for sid, c in coverage.items()}
    nodes = [GraphNode(sid, "service", "declared", sid, by_id[sid]["launch"],
                       c.required, c.launch_status, c.barrier_status, refs[sid])
             for sid, c in sorted(coverage.items())]
    for record in mapping.unmatched_launches:
        nodes.append(GraphNode(f"unmatched:{record.file}:{record.line_start}",
                               "unmatched_launch", "source", None,
                               record.executable_or_path or "", None,
                               "unmatched", "unknown", _refs((record,))))
    order = topology({sid: s["requires"] for sid, s in by_id.items()}, refs)
    diagnostics = list(mapping.diagnostics) + list(order.diagnostics)
    edges = []
    for sid, service in sorted(by_id.items()):
        consumer = coverage[sid]
        for dep in sorted(service["requires"]):
            prerequisite = coverage[dep]  # validated by M2.2
            edge_refs = tuple(sorted(set(refs[dep] + refs[sid])))
            declared_order = "unknown"
            if (prerequisite.launch_status == prerequisite.barrier_status == "unique"
                    and consumer.launch_status == "unique"
                    and _position(prerequisite.launch_records[0]) < _position(prerequisite.barrier_records[0])):
                declared_order = ("barrier_before_consumer"
                    if _position(prerequisite.barrier_records[0]) < _position(consumer.launch_records[0])
                    else "barrier_after_consumer")
            if service["required"] and prerequisite.launch_status != "unique":
                diagnostics.append(_diag("INVALID_DEPENDENCY", sid, edge_refs,
                    f"{sid}: required prerequisite {dep} has {prerequisite.launch_status} launch mapping"))
            edges.append(GraphEdge(dep, sid, edge_refs, declared_order))
    return GraphResult(tuple(sorted(nodes, key=lambda n: n.id)),
                       tuple(sorted(edges, key=lambda e: (e.prerequisite, e.consumer))),
                       order, tuple(sorted(diagnostics, key=_diagnostic_key)), mapping)

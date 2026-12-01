"""M2.5: exact static service binding, coverage and diagnostics.

No dependency edges, readiness verdicts or execution plans are inferred here.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from .contracts import validate_contract
from .startup_parser import StartupRecord, parse_snapshot
from .workspace import InputSnapshot


@dataclass(frozen=True, slots=True, order=True)
class SourceRef:
    path: str
    line_start: int
    line_end: int

    @classmethod
    def from_record(cls, record: StartupRecord) -> SourceRef:
        return cls(record.file, record.line_start, record.line_end)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    severity: str
    service_id: str | None
    source_refs: tuple[SourceRef, ...]
    message: str
    blocking: bool

    def to_dict(self) -> dict:
        return asdict(self) | {"source_refs": [asdict(ref) for ref in self.source_refs]}


@dataclass(frozen=True, slots=True)
class RecordCoverage:
    record: StartupRecord
    classification: str
    service_id: str | None = None


@dataclass(frozen=True, slots=True)
class ServiceCoverage:
    service_id: str
    required: bool
    launch_records: tuple[StartupRecord, ...]
    barrier_records: tuple[StartupRecord, ...]

    @property
    def launch_status(self) -> str:
        return _status(self.launch_records)

    @property
    def barrier_status(self) -> str:
        return _status(self.barrier_records)


@dataclass(frozen=True, slots=True)
class MappingResult:
    services: tuple[ServiceCoverage, ...]
    records: tuple[RecordCoverage, ...]
    diagnostics: tuple[Diagnostic, ...]
    selected_sources: tuple[str, ...]
    # The generated OS and anything not selected are never analysed here.
    scope: str = "selected-startup-sources-only"

    @property
    def blocking(self) -> bool:
        return any(d.blocking for d in self.diagnostics)

    @property
    def unmatched_launches(self) -> tuple[StartupRecord, ...]:
        return tuple(c.record for c in self.records if c.classification == "unmatched_launch")


def _status(records: tuple[StartupRecord, ...]) -> str:
    return "missing" if not records else "unique" if len(records) == 1 else "ambiguous"


def _diagnostic(code: str, sid: str | None, records: tuple[StartupRecord, ...],
                message: str, *, blocking: bool = True) -> Diagnostic:
    return Diagnostic(code, "error" if blocking else "warning", sid,
                      tuple(sorted(set(SourceRef.from_record(r) for r in records))),
                      message, blocking)


def _sort_key(d: Diagnostic) -> tuple:
    return (d.code, d.service_id or "", d.source_refs, d.message, d.blocking)


def map_services(snapshot: InputSnapshot) -> MappingResult:
    """Bind selected immutable source bytes to the validated snapshot contract.

    Missing annotations are reported but are not static launch-mapping failures;
    executable-plan construction must reject missing/invalid barriers. Every
    selected launch must have one declared service, and vice versa (even optional
    services must be mapped if declared in this MVP). No source is reopened.
    """
    contract = validate_contract(snapshot.contract)
    records = parse_snapshot(snapshot)
    by_id = {s["id"]: s for s in contract["services"]}
    by_path = {s["launch"]: s["id"] for s in contract["services"]}
    launches: dict[str, list[StartupRecord]] = {sid: [] for sid in by_id}
    barriers: dict[str, list[StartupRecord]] = {sid: [] for sid in by_id}
    for record in records:
        if record.kind == "launch" and record.executable_or_path in by_path:
            launches[by_path[record.executable_or_path]].append(record)
        elif record.kind == "barrier" and record.service_id in by_id:
            barriers[record.service_id].append(record)

    diagnostics: list[Diagnostic] = []
    coverage: list[RecordCoverage] = []
    for record in records:
        sid = None
        if record.kind == "launch":
            sid = by_path.get(record.executable_or_path)
            if sid is None:
                classification = "unmatched_launch"
                diagnostics.append(_diagnostic("UNMATCHED_LAUNCH", None, (record,),
                    f"No declared service for launch {record.executable_or_path}"))
            else:
                classification = "matched_launch" if len(launches[sid]) == 1 else "ambiguous_launch"
        elif record.kind == "barrier":
            sid = record.service_id
            if sid not in by_id:
                classification = "unknown_barrier"
                diagnostics.append(_diagnostic("UNMAPPED_OPERATION", sid, (record,),
                    f"Readiness annotation references undeclared service {sid}"))
            else:
                classification = "declared_barrier" if len(barriers[sid]) == 1 else "ambiguous_barrier"
        elif record.kind == "waitfor":
            classification = "path_check"
            diagnostics.append(_diagnostic("UNMAPPED_OPERATION", None, (record,),
                "waitfor is a path check, not functional readiness; analysis only", blocking=False))
        elif record.kind == "out_of_scope":
            classification = "out_of_scope"
        elif record.kind in {"blank", "comment", "shebang", "script_begin", "script_end"}:
            classification = "metadata"
        else:
            classification = "unsupported"
            diagnostics.append(_diagnostic("UNSUPPORTED_STARTUP", None, (record,),
                record.message or "Unsupported startup record"))
        coverage.append(RecordCoverage(record, classification, sid))

    services: list[ServiceCoverage] = []
    for sid in sorted(by_id):
        launch = tuple(launches[sid])
        barrier = tuple(barriers[sid])
        services.append(ServiceCoverage(sid, by_id[sid]["required"], launch, barrier))
        if not launch:
            diagnostics.append(_diagnostic("MISSING_LAUNCH", sid, (),
                f"No selected launch for declared service {sid} ({by_id[sid]['launch']})"))
        elif len(launch) > 1:
            diagnostics.append(_diagnostic("AMBIGUOUS_LAUNCH", sid, launch,
                f"Multiple selected launches for declared service {sid}"))
        if not barrier:
            diagnostics.append(_diagnostic("MISSING_BARRIER", sid, launch,
                f"No explicit readiness annotation for {sid}; executable plan requires one", blocking=False))
        elif len(barrier) > 1:
            diagnostics.append(_diagnostic("AMBIGUOUS_BARRIER", sid, barrier,
                f"Multiple readiness annotations for {sid}"))
        elif len(launch) == 1 and (barrier[0].file, barrier[0].line_start) < (launch[0].file, launch[0].line_start):
            diagnostics.append(_diagnostic("INVALID_PLAN", sid, launch + barrier,
                f"Annotation for {sid} precedes its own launch; executable plan invalid", blocking=False))
    return MappingResult(tuple(services), tuple(coverage),
                         tuple(sorted(diagnostics, key=_sort_key)),
                         tuple(f.path for f in snapshot.startup_files))

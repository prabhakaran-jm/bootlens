"""M2.7 static analysis orchestration; never executes selected inputs."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Iterable

from .contracts import ContractError
from .dependency_graph import build_graph
from .workspace import snapshot_inputs


def analysis_error(code: str, message: str) -> dict:
    # A cycle is a definite static contract violation, even when caught upstream.
    # Other malformed or unreadable inputs are input errors.
    status = "FAIL" if code == "DEPENDENCY_CYCLE" else "ERROR"
    return {
        "schema_version": 1, "evidence_kind": "static_only",
        "static_status": status, "exit_code": 1 if status == "FAIL" else 2,
        "release_authorised": False, "runtime_verified": False,
        "input_manifest": None, "input_manifest_sha256": None,
        "graph": None, "coverage": None,
        "diagnostics": [{"code": code, "severity": "error", "service_id": None,
                         "source_refs": [], "message": message, "blocking": True}],
    }


def analyse(workspace: str | Path, contract: str | Path,
            startup: Iterable[str | Path]) -> dict:
    """Return a static-only report; 0 means no blocking static finding only."""
    try:
        snapshot = snapshot_inputs(workspace, contract, startup)
        graph = build_graph(snapshot)
    except ContractError as exc:
        return analysis_error(exc.code, str(exc))
    diagnostics = [d.to_dict() for d in graph.diagnostics]
    # Late barriers are static warnings, not observed dependency violations.
    late = [e for e in graph.edges if e.declared_order == "barrier_after_consumer"]
    status = "FAIL" if graph.blocking else "WARN" if diagnostics or late else "OK"
    return {
        "schema_version": 1, "evidence_kind": "static_only",
        "static_status": status, "exit_code": 1 if graph.blocking else 0,
        "release_authorised": False, "runtime_verified": False,
        "input_manifest": snapshot.input_manifest,
        "input_manifest_sha256": snapshot.input_manifest_sha256,
        "graph": graph.to_dict(), "diagnostics": diagnostics,
        "coverage": {
            "scope": graph.mapping.scope,
            "unselected_sources": "unanalysed",
            "runtime": "unknown",
            "services": [{"service_id": s.service_id, "required": s.required,
                          "launch_status": s.launch_status, "barrier_status": s.barrier_status}
                         for s in graph.mapping.services],
            "records": [{"classification": c.classification, "mapped_service_id": c.service_id,
                         "record": asdict(c.record) | {"argv": list(c.record.argv)}}
                        for c in graph.mapping.records],
        },
    }

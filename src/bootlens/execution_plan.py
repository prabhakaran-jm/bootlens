"""M3.7: compile immutable controlled startup sources into a bounded fixture plan."""
from __future__ import annotations
from dataclasses import dataclass
import json
from .contracts import ContractError
from .dependency_graph import build_graph
from .workspace import InputSnapshot, canonical_json, sha256_bytes

SERVICE_IDS = ("config", "worker")
MODES = ("healthy", "broken", "delayed", "missing")
CLEANUP_MS = 1500
PROBE_GRACE_MS = 500

@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    wire: bytes
    manifest_bytes: bytes

    @property
    def manifest(self) -> dict:
        return json.loads(self.manifest_bytes)

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.wire)

    @property
    def manifest_sha256(self) -> str:
        return sha256_bytes(self.manifest_bytes)


def build_plan(snapshot: InputSnapshot) -> ExecutionPlan:
    """No file reopening, shell execution, or topological reordering."""
    graph = build_graph(snapshot)
    def invalid(message: str) -> None:
        raise ContractError("INVALID_PLAN", message)
    if graph.blocking:
        invalid("Blocking static diagnostics: " + ", ".join(d.code for d in graph.diagnostics if d.blocking))
    contract = snapshot.contract
    services = sorted(contract["services"], key=lambda s: s["id"])
    rows = []
    budget = CLEANUP_MS
    for s in services:
        sid = s["id"]
        if sid not in SERVICE_IDS or s["launch"] != f"/proc/boot/bl-{sid}":
            invalid(f"Unsupported native fixture: {sid}")
        p = s["probe"]
        mask = sum(1 << SERVICE_IDS.index(dep) for dep in s["requires"] if dep in SERVICE_IDS)
        if any(dep not in SERVICE_IDS for dep in s["requires"]):
            invalid("Unsupported native prerequisite")
        rows.append(f"S {SERVICE_IDS.index(sid)} {int(s['required'])} {mask} {p['request']} {p['expected']} {p['discovery_ms']} {p['ipc_ms']}")
        budget += p["discovery_ms"] + p["ipc_ms"] + PROBE_GRACE_MS
    timeout = contract["policy"]["scenario_timeout_ms"]
    if timeout < budget:
        invalid(f"Scenario budget {timeout} ms is below {budget} ms including cleanup")
    sources = graph.mapping.selected_sources
    operations = []
    launched, probed = set(), set()
    for coverage in graph.mapping.records:
        r, sid = coverage.record, coverage.service_id
        if coverage.classification == "metadata":
            continue
        if coverage.classification not in {"matched_launch", "declared_barrier"}:
            invalid(f"Unmapped executable operation: {r.file}:{r.line_start} ({coverage.classification})")
        if sid not in SERVICE_IDS:
            invalid("Unsupported service")
        idx = SERVICE_IDS.index(sid)
        source = sources.index(r.file)
        op = {"index": len(operations), "service_id": sid,
              "source_ref": {"path": r.file, "line_start": r.line_start, "line_end": r.line_end}}
        if r.kind == "launch":
            if not r.background or len(r.argv) != 1 or r.argv[0] not in MODES or sid in launched:
                invalid(f"Unsupported launch: {r.file}:{r.line_start}")
            mode = r.argv[0]
            launched.add(sid)
            op.update(kind="launch", path=r.executable_or_path, argv=[mode], background=True)
            rows.append(f"L {idx} {MODES.index(mode)} {source} {r.line_start} {r.line_end}")
        else:
            if sid not in launched or sid in probed:
                invalid(f"Barrier must follow its own unique launch: {sid}")
            probed.add(sid)
            p = next(s["probe"] for s in services if s["id"] == sid)
            op.update(kind="probe", endpoint=p["endpoint"], request=p["request"], expected=p["expected"],
                      discovery_ms=p["discovery_ms"], ipc_ms=p["ipc_ms"], nonce=len(operations)+1)
            rows.append(f"P {idx} 0 {source} {r.line_start} {r.line_end}")
        operations.append(op)
    if launched != probed or launched != {s["id"] for s in services}:
        invalid("Every declared fixture needs exactly one launch and one barrier")
    wire = (f"BLPLAN/1 {timeout} {len(services)} {len(operations)}\n" + "\n".join(rows) + "\n").encode("ascii")
    manifest = {"v": 1, "scenario_id": contract["scenario_id"], "contract_sha256": snapshot.contract_sha256,
                "config_sha256": snapshot.config_sha256, "input_manifest_sha256": snapshot.input_manifest_sha256,
                "plan_sha256": sha256_bytes(wire), "scenario_timeout_ms": timeout, "minimum_budget_ms": budget,
                "selected_sources": snapshot.config_manifest, "services": services, "operations": operations}
    return ExecutionPlan(wire, canonical_json(manifest))

"""Bind a validated M3.7 fixture plan to the host-assigned run identity.

The host owns manifest and artifact verification (M4). The header is an
identity transport, not a signature or evidence provenance assertion.
"""
from __future__ import annotations

import re
from .execution_plan import ExecutionPlan
from .workspace import sha256_bytes

_UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.ASCII)
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)


def bind_run_plan(plan: ExecutionPlan, run_id: str, manifest_sha256: str) -> bytes:
    """Return immutable IFS input. Manifest hash comes from the host build manifest."""
    m = plan.manifest
    digests = (manifest_sha256, m.get('contract_sha256'), m.get('config_sha256'))
    if type(run_id) is not str or not _UUID.fullmatch(run_id):
        raise ValueError('invalid run UUID')
    if any(type(d) is not str or not _DIGEST.fullmatch(d) for d in digests):
        raise ValueError('invalid run digest')
    if m.get('plan_sha256') != sha256_bytes(plan.wire) or not plan.wire.startswith(b'BLPLAN/1 ') or not 0 < len(plan.wire) < 1024:
        raise ValueError('invalid plan binding')
    return ('BLRUN/1 ' + ' '.join((run_id, *digests)) + '\n').encode('ascii') + plan.wire

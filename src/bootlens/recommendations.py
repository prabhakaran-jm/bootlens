"""M6.2: deterministic advisory explanations, never a release policy."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType


RULES = MappingProxyType({
    'INVALID_RESPONSE': (
        'The observed functional response did not match the contract.',
        'Inspect the service response logic, selected configuration and probe contract. Compare the expected and actual values in the linked observation. Do not weaken the expected response merely to obtain a pass.',
    ),
    'IPC_TIMEOUT': (
        'The independent functional IPC probe did not complete within its configured budget.',
        'Inspect the service receive/reply path, blocking work and configured IPC budget. Endpoint discovery alone does not establish functional readiness. Do not increase the budget without a justified contract change.',
    ),
    'MISSING_SERVICE': (
        'The required endpoint was not discovered within the configured discovery budget.',
        'Inspect the selected launch entry, executable availability, endpoint registration name and discovery budget. Check whether the required service was started and registered as specified.',
    ),
    'PREREQUISITE_FAILED': (
        'The dependent service was blocked because a required prerequisite did not pass readiness.',
        'Inspect the prerequisite identified by the linked observation and its earlier diagnostic. Investigate that failure before launching the dependent service. Do not bypass the readiness barrier.',
    ),
    'DEPENDENCY_ORDER_VIOLATION': (
        'A dependent service launched before its prerequisite was functionally ready.',
        'Inspect the launch order and functional readiness barrier in the selected startup source. Compare the launch event with the prerequisite terminal event in the runtime overlay. Successful responses alone do not establish correct ordering.',
    ),
})


@dataclass(frozen=True, slots=True)
class Suggestion:
    diagnostic_index: int
    code: str
    service_id: str | None
    explanation: str
    investigation: str
    verification: str = 'UNVERIFIED'


def suggestions(record: dict, *, provenance: str) -> tuple[Suggestion, ...]:
    """Present only supported blocking observations from a verified comparison.

    The caller must supply an already validated gate record. This function never
    verifies evidence, changes inputs, runs commands or grants release approval.
    Synthetic rendering is explicitly labelled by the report caller. ERROR and
    unavailable comparisons do not establish a verified cause for advice.
    Diagnostic indices refer to the exact ordered authoritative reasons array.
    """
    if (provenance not in ('actual_qnx', 'synthetic') or
            record['verdict'] != 'FAIL' or
            record['coverage']['comparison'] != 'VERIFIED'):
        return ()
    if provenance == 'actual_qnx' and record['coverage']['source_kind'] != 'actual_qnx':
        return ()
    result = []
    for index, reason in enumerate(record['reasons'], 1):
        rule = RULES.get(reason['code'])
        if reason['blocking'] is True and rule is not None:
            result.append(Suggestion(index, reason['code'], reason['service_id'], *rule))
    return tuple(result)

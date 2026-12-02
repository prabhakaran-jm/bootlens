"""M4.7: strict v1 serial framing and structure, not runtime semantics/provenance."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import re

from .workspace import canonical_json

PARSER_VERSION = 1
PREFIX = b'BOOTLENS/1 '
MARKER = b'Startup complete'
LOG_CAP = 8 * 1024 * 1024
LINE_CAP = 4096
EVENT_CAP = 1024  # frozen run-v1.events.maxItems
_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.ASCII)
_HASH = re.compile(r'[0-9a-f]{64}', re.ASCII)
_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}', re.ASCII)
_COMMON = frozenset(('v', 'run_id', 'seq', 'kind', 'manifest_sha256'))
_PAYLOAD = {
    'run_begin': ('contract_sha256', 'config_sha256'),
    'service_launch': ('service_id',),
    'channel_found': ('service_id',),
    'readiness': ('service_id', 'verdict', 'reason', 'expected', 'actual'),
    'service_blocked': ('service_id', 'prerequisite_id', 'reason'),
    'run_error': ('reason', 'service_id'),
    'run_end': ('summary', 'cleanup'),
}
_READINESS = {
    'FUNCTIONAL_RESPONSE_OK': ('PASS', True),
    'INVALID_RESPONSE': ('FAIL', True),
    'IPC_TIMEOUT': ('FAIL', False),
    'MISSING_SERVICE': ('FAIL', False),
}
_ERRORS = frozenset(('LAUNCH_ERROR', 'DISCOVERY_ERROR', 'DISCOVERY_STALLED',
                     'INVALID_PROTOCOL', 'IPC_ERROR', 'PROBE_CRASH', 'PROBE_RESULT_INVALID',
                     'SCENARIO_TIMEOUT', 'CLEANUP_ERROR', 'INTERNAL_ERROR'))


class EventParseError(ValueError):
    def __init__(self, code: str, message: str, line: int | None = None):
        self.code = code
        self.line = line
        super().__init__(f'{code}: {message}' if line is None else f'{code}: line {line}: {message}')


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


@dataclass(frozen=True, slots=True)
class EventIdentity:
    run_id: str
    manifest_sha256: str
    contract_sha256: str
    config_sha256: str

    def __post_init__(self):
        if not _matches(_UUID, self.run_id) or not all(
            _matches(_HASH, h) for h in (self.manifest_sha256, self.contract_sha256, self.config_sha256)
        ):
            raise EventParseError('IDENTITY_MISMATCH', 'Invalid expected run identity')


@dataclass(frozen=True, slots=True)
class ParsedSerial:
    identity: EventIdentity
    serial_sha256: str
    event_bytes: tuple[bytes, ...]
    event_lines: tuple[int, ...]
    startup_complete_lines: tuple[int, ...]

    @property
    def events(self) -> tuple[dict, ...]:
        # Fresh dictionaries prevent mutation of the validated representation.
        return tuple(json.loads(item) for item in self.event_bytes)

    @property
    def terminal_line(self) -> int:
        return self.event_lines[-1]

    @property
    def parser_version(self) -> int:
        return PARSER_VERSION


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _reject_number(value):
    raise ValueError('Float or nonfinite number forbidden')


def _parse_int(value):
    # Largest legal integer is int32; reject oversized integers before conversion.
    if len(value) > 11:
        raise ValueError('Integer token too long')
    return int(value)


def validate_event(event: dict, line: int | None = None) -> None:
    """Frozen event-v1 field/type/shape rules; semantic transitions are M4.8."""
    def bad(message):
        raise EventParseError('INVALID_EVIDENCE', message, line)
    if type(event) is not dict:
        bad('Record must be a JSON object')
    kind = event.get('kind')
    if type(kind) is not str or kind not in _PAYLOAD:
        bad('Unknown event kind')
    if set(event) != _COMMON.union(_PAYLOAD[kind]):
        bad('Incorrect event fields')
    if not _integer(event['v'], 1, 1) or not _integer(event['seq'], 1, 2147483647):
        bad('Invalid version or sequence type/range')
    if not _matches(_UUID, event['run_id']) or not _matches(_HASH, event['manifest_sha256']):
        bad('Invalid event identity format')
    if kind == 'run_begin':
        if not all(_matches(_HASH, event[k]) for k in ('contract_sha256', 'config_sha256')):
            bad('Invalid run_begin digest')
    if 'service_id' in event:
        if not (kind == 'run_error' and event['service_id'] is None) and not _matches(_ID, event['service_id']):
            bad('Invalid service identifier')
    if kind == 'readiness':
        reason = event['reason']
        if type(reason) is not str or reason not in _READINESS:
            bad('Unknown readiness reason')
        verdict, has_actual = _READINESS[reason]
        if event['verdict'] != verdict or not _integer(event['expected'], -2147483648, 2147483647):
            bad('Invalid readiness verdict or expected value')
        actual = event['actual']
        if (has_actual and not _integer(actual, -2147483648, 2147483647)) or (not has_actual and actual is not None):
            bad('Invalid readiness actual value')
    elif kind == 'service_blocked':
        if not _matches(_ID, event['prerequisite_id']) or event['reason'] != 'PREREQUISITE_FAILED':
            bad('Invalid blocked record')
    elif kind == 'run_error':
        if type(event['reason']) is not str or event['reason'] not in _ERRORS:
            bad('Unknown infrastructure reason')
    elif kind == 'run_end':
        if event['summary'] not in ('PASS', 'FAIL', 'ERROR') or event['cleanup'] not in ('COMPLETE', 'FAILED'):
            bad('Invalid terminal fields')


def parse_serial(data: bytes, identity: EventIdentity) -> ParsedSerial:
    """Parse complete LF/CRLF event lines in bounded raw serial bytes.

    Non-prefixed boot text is opaque. Record independent marker line numbers for
    M4.8, without treating them or guest summaries as readiness decisions.
    """
    if type(identity) is not EventIdentity:
        raise EventParseError('IDENTITY_MISMATCH', 'Expected explicit run identity')
    if type(data) is not bytes or len(data) > LOG_CAP:
        raise EventParseError('INVALID_EVIDENCE', 'Invalid serial bytes or log limit exceeded')
    events = []
    lines = []
    startup = []
    ended = False
    for number, framed in enumerate(io.BytesIO(data), 1):
        complete = framed.endswith(b'\n')
        line = framed[:-1].removesuffix(b'\r') if complete else framed
        if len(line) > LINE_CAP:
            raise EventParseError('INVALID_EVIDENCE', 'Serial line limit exceeded', number)
        if complete and line == MARKER:
            startup.append(number)
        if not line.startswith(PREFIX):
            continue
        if not complete:
            raise EventParseError('INCOMPLETE_EVIDENCE', 'Unterminated structured record', number)
        if ended:
            raise EventParseError('INVALID_EVIDENCE', 'Structured record after terminal', number)
        if len(events) >= EVENT_CAP:
            raise EventParseError('INVALID_EVIDENCE', 'Event count limit exceeded', number)
        try:
            event = json.loads(line[len(PREFIX):].decode('utf-8', errors='strict'),
                               object_pairs_hook=_unique, parse_int=_parse_int,
                               parse_float=_reject_number, parse_constant=_reject_number)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise EventParseError('INVALID_EVIDENCE', 'Invalid UTF-8 or strict JSON record', number) from exc
        validate_event(event, number)
        if event['run_id'] != identity.run_id or event['manifest_sha256'] != identity.manifest_sha256:
            raise EventParseError('IDENTITY_MISMATCH', 'Event run or manifest differs from expected', number)
        if event['seq'] != len(events) + 1:
            raise EventParseError('INVALID_EVIDENCE', 'Nonconsecutive event sequence', number)
        kind = event['kind']
        if (not events) != (kind == 'run_begin'):
            raise EventParseError('INVALID_EVIDENCE', 'Expected exactly one initial run_begin', number)
        if kind == 'run_begin' and (event['contract_sha256'] != identity.contract_sha256 or
                                    event['config_sha256'] != identity.config_sha256):
            raise EventParseError('IDENTITY_MISMATCH', 'Contract or configuration differs from expected', number)
        events.append(canonical_json(event))
        lines.append(number)
        ended = kind == 'run_end'
    if not ended:
        raise EventParseError('INCOMPLETE_EVIDENCE', 'Missing initial or terminal record')
    return ParsedSerial(identity, hashlib.sha256(data).hexdigest(), tuple(events), tuple(lines), tuple(startup))

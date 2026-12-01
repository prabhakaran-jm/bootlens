"""M2.4: conservative, non-executing startup grammar v1."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from .contracts import ContractError, MAX_BYTES, MAX_LINE_BYTES
from .workspace import FileSnapshot, InputSnapshot

PARSER_VERSION = 1
UNSUPPORTED = 'UNSUPPORTED_STARTUP'
PATH = re.compile(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*', re.ASCII)
ARG = re.compile(r'[A-Za-z0-9_.:/=\-]+', re.ASCII)
SECONDS = re.compile(r'[0-9]+(?:\.[0-9]+)?', re.ASCII)
HEADER = re.compile(r'\[\+script\][ \t]+\.script[ \t]*=[ \t]*\{', re.ASCII)
BARRIER = re.compile(r'# bootlens:ready[ \t]+([a-z][a-z0-9_-]{0,31})', re.ASCII)
# Only these unambiguous, inert file mapping forms are classified out of scope.
# Anything more complex must be explicitly reviewed, not silently ignored.
MAPPING = re.compile(r'(?:\[perms=[0-7]{3,4}\][ \t]+)?([A-Za-z0-9_./-]+)[ \t]*=[ \t]*([A-Za-z0-9_./-]+)', re.ASCII)
DIRECTIVE = re.compile(r'#[ \t]*(?:include|if|ifdef|ifndef|elif|else|endif|define|undef)\b', re.ASCII)
SHEBANGS = frozenset({'#!/bin/sh', '#!/bin/ksh', '#!/usr/bin/sh', '#!/usr/bin/ksh', '#!/usr/bin/env sh', '#!/usr/bin/env ksh'})


@dataclass(frozen=True, slots=True)
class StartupRecord:
    kind: str  # launch, waitfor, barrier, metadata, out_of_scope, unsupported
    file: str
    line_start: int
    line_end: int
    executable_or_path: str | None = None
    argv: tuple[str, ...] = ()  # excludes executable/path; waitfor contains optional seconds token
    background: bool = False
    service_id: str | None = None  # only explicit barrier annotations; no inferred mapping
    code: str | None = None
    message: str | None = None

    @property
    def blocking(self) -> bool:
        return self.kind == 'unsupported'


def _path(token: str) -> bool:
    return PATH.fullmatch(token) is not None and all(p not in {'.', '..'} for p in token.split('/')[1:])


def _record(file: str, line: int, kind: str, **fields) -> StartupRecord:
    return StartupRecord(kind, file, line, line, **fields)


def _unknown(file: str, line: int, message: str) -> StartupRecord:
    return _record(file, line, 'unsupported', code=UNSUPPORTED, message=message)


def _reserved(text: str) -> bool:
    # Catch malformed reserved directives even if spacing after '#' differs.
    return re.match(r'#[ \t]*bootlens:', text, re.ASCII) is not None


def _line(file: str, line: int, text: str, *, plain: bool) -> StartupRecord:
    if not text:
        return _record(file, line, 'blank')
    if any(ord(c) < 32 and c != '\t' or ord(c) == 127 for c in text):
        return _unknown(file, line, 'Unsupported control character')
    barrier = BARRIER.fullmatch(text)
    if barrier:
        return _record(file, line, 'barrier', service_id=barrier[1])
    if _reserved(text):
        return _unknown(file, line, 'Malformed or unknown BootLens annotation')
    if text.startswith('#!'):
        if plain and line == 1 and text in SHEBANGS:
            return _record(file, line, 'shebang')
        return _unknown(file, line, 'Unsupported shebang')
    if text.startswith('#'):
        return _record(file, line, 'comment')
    tokens = re.split(r'[ \t]+', text)
    if tokens[0] == 'waitfor':
        if len(tokens) in (2, 3) and _path(tokens[1]) and (len(tokens) == 2 or SECONDS.fullmatch(tokens[2])):
            return _record(file, line, 'waitfor', executable_or_path=tokens[1], argv=tuple(tokens[2:]))
        return _unknown(file, line, 'Unsupported waitfor syntax')
    background = text.endswith('&')
    body = text[:-1].rstrip(' \t') if background else text
    tokens = re.split(r'[ \t]+', body)
    if _path(tokens[0]) and all(ARG.fullmatch(arg) for arg in tokens[1:]):
        return _record(file, line, 'launch', executable_or_path=tokens[0], argv=tuple(tokens[1:]), background=background)
    return _unknown(file, line, 'Unsupported startup statement')


def parse_startup(file: FileSnapshot) -> tuple[StartupRecord, ...]:
    """Parse immutable selected bytes; never open a source path or execute text.

    A malformed/unsupported line remains blocking even if other lines parse.
    Buildfile parsing accepts one simple script block; non-script literal mappings
    are labelled out_of_scope. Other outer syntax is conservatively unsupported.
    """
    suffix = PurePosixPath(file.path).suffix
    if suffix not in {'.sh', '.build'}:
        raise ContractError('INVALID_PATH', 'Unsupported startup source type')
    if len(file.data) > MAX_BYTES or any(len(l) > MAX_LINE_BYTES for l in file.data.split(b'\n')):
        raise ContractError('INPUT_LIMIT_EXCEEDED', 'Startup source exceeds v1 limits')
    try:
        text = file.data.decode('utf-8', errors='strict')
    except UnicodeError as exc:
        raise ContractError('INVALID_INPUT', 'Invalid startup UTF-8') from exc
    if '\x00' in text:
        raise ContractError('INVALID_INPUT', 'NUL in startup source')
    records: list[StartupRecord] = []
    in_script = False
    seen = False
    lines = text.split('\n')
    newline_count = len(lines) - 1
    # No phantom line following final LF; preserve real empty lines.
    if lines[-1] == '':
        lines.pop()
    for n, raw in enumerate(lines, 1):
        if raw.endswith('\r') and n <= newline_count:
            raw = raw[:-1]
        s = raw.strip(' \t')
        if suffix == '.sh':
            records.append(_line(file.path, n, s, plain=True))
            continue
        if DIRECTIVE.match(s):
            records.append(_unknown(file.path, n, 'Unsupported buildfile directive'))
        elif HEADER.fullmatch(s):
            if in_script or seen:
                records.append(_unknown(file.path, n, 'Nested or repeated script block'))
            else:
                records.append(_record(file.path, n, 'script_begin'))
            in_script = True
            seen = True
        elif s == '}':
            if not in_script:
                records.append(_unknown(file.path, n, 'Unmatched script closing brace'))
            else:
                records.append(_record(file.path, n, 'script_end'))
                in_script = False
        elif in_script:
            records.append(_line(file.path, n, s, plain=False))
        elif not s:
            records.append(_record(file.path, n, 'blank'))
        elif s.startswith('#') and not _reserved(s) and not s.startswith('#!'):
            records.append(_line(file.path, n, s, plain=False))
        elif (m := MAPPING.fullmatch(s)) and not any(t in {'.script', 'script', 'include'} for t in m.groups()) and not any(p in {'.', '..'} for t in m.groups() for p in t.split('/')):
            records.append(_record(file.path, n, 'out_of_scope'))
        else:
            records.append(_unknown(file.path, n, 'Unsupported buildfile syntax outside script'))
    if suffix == '.build' and (in_script or not seen):
        records.append(_unknown(file.path, max(1, len(lines)), 'Unclosed or missing script block'))
    return tuple(records)


def parse_snapshot(snapshot: InputSnapshot) -> tuple[StartupRecord, ...]:
    """Preserve M2.3 lexical source ordering and original line order."""
    return tuple(record for file in snapshot.startup_files for record in parse_startup(file))

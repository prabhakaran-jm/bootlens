"""Bounded, non-executing v1 contract decoding and semantic validation.

Call parse_contract with snapshot bytes. Workspace resolution and snapshotting
are the responsibility of M2.3; plan-specific cleanup budgets are checked when
building the executable plan. No production jsonschema dependency.
"""
from __future__ import annotations

import json
import re
from typing import NoReturn

import yaml

MAX_BYTES = 256 * 1024
MAX_LINE_BYTES = 4096
MAX_DEPTH = 16
ID = re.compile(r"[a-z][a-z0-9_-]{0,31}", re.ASCII)
LAUNCH = re.compile(r"/proc/boot/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}", re.ASCII)


class ContractError(ValueError):
    """Stable diagnostic code and human-readable description."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def fail(code: str, message: str) -> NoReturn:
    raise ContractError(code, message)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if type(key) is not str:
            fail("INVALID_INPUT", "Mapping keys must be strings")
        if key in result:
            fail("INVALID_INPUT", f"Duplicate mapping key: {key!r}")
        result[key] = value
    return result


def _integer(token):
    if len(token.lstrip("-")) > 10:
        fail("INVALID_SCHEMA", "Integer exceeds v1 bounds")
    return int(token)


def _not_integer(token):
    fail("INVALID_INPUT", "Floating-point and non-finite numbers are forbidden")


class _RestrictedLoader(yaml.SafeLoader):
    pass


# Copy resolver lists, never mutate PyYAML's global SafeLoader.
_RestrictedLoader.yaml_implicit_resolvers = {
    ch: [(tag, regex) for tag, regex in entries if tag not in {
        "tag:yaml.org,2002:bool", "tag:yaml.org,2002:int"}]
    for ch, entries in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_RestrictedLoader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf"))
_RestrictedLoader.add_implicit_resolver("tag:yaml.org,2002:int", re.compile(r"^-?(?:0|[1-9][0-9]*)$"), list("-0123456789"))


def _mapping(loader, node):
    # Do not flatten YAML merge keys.
    return _pairs((loader.construct_object(k, deep=True), loader.construct_object(v, deep=True)) for k, v in node.value)


def _yaml_int(loader, node):
    return _integer(loader.construct_scalar(node))


_RestrictedLoader.add_constructor("tag:yaml.org,2002:map", _mapping)
_RestrictedLoader.add_constructor("tag:yaml.org,2002:int", _yaml_int)


def _yaml_load(text):
    depth = 0
    for event in yaml.parse(text, Loader=_RestrictedLoader):
        if isinstance(event, yaml.events.AliasEvent) or getattr(event, "anchor", None) is not None:
            fail("INVALID_INPUT", "YAML aliases and anchors are forbidden")
        if getattr(event, "tag", None) is not None or getattr(event, "tags", None):
            fail("INVALID_INPUT", "Explicit YAML tags are forbidden")
        if isinstance(event, (yaml.events.MappingStartEvent, yaml.events.SequenceStartEvent)):
            depth += 1
            if depth > MAX_DEPTH:
                fail("INPUT_LIMIT_EXCEEDED", "Contract nesting exceeds 16 containers")
        elif isinstance(event, (yaml.events.MappingEndEvent, yaml.events.SequenceEndEvent)):
            depth -= 1
    return yaml.load(text, Loader=_RestrictedLoader)


def _json_depth(text):
    depth = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                fail("INPUT_LIMIT_EXCEEDED", "Contract nesting exceeds 16 containers")
        elif ch in "]}":
            depth -= 1


def _tree(value, depth=0):
    if type(value) in (dict, list):
        if depth >= MAX_DEPTH:
            fail("INPUT_LIMIT_EXCEEDED", "Contract nesting exceeds 16 containers")
        if type(value) is dict:
            for key, child in value.items():
                if type(key) is not str:
                    fail("INVALID_INPUT", "Mapping keys must be strings")
                _tree(key, depth + 1)
                _tree(child, depth + 1)
        else:
            for child in value:
                _tree(child, depth + 1)
    elif type(value) is str:
        if "\x00" in value:
            fail("INVALID_INPUT", "NUL is forbidden")
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise ContractError("INVALID_INPUT", "Invalid Unicode scalar") from exc
    elif type(value) not in (int, bool, type(None)):
        fail("INVALID_INPUT", "Unsupported scalar type")


def _fields(obj, keys, where):
    if type(obj) is not dict or set(obj) != set(keys.split()):
        fail("INVALID_SCHEMA", f"{where}: missing or unknown fields, or not an object")


def _match(value, pattern, where):
    if type(value) is not str or pattern.fullmatch(value) is None:
        fail("INVALID_SCHEMA", f"{where}: invalid string")


def _range(value, low, high, where):
    if type(value) is not int or not low <= value <= high:
        fail("INVALID_SCHEMA", f"{where}: expected integer in [{low}, {high}]")


def validate_contract(obj):
    """Return the validated object; raise ContractError on the first violation.

    The object is not mutated. Callers must not mutate it after snapshotting.
    """
    _tree(obj)
    _fields(obj, "schema_version scenario_id services policy", "contract")
    if type(obj["schema_version"]) is not int:
        fail("INVALID_SCHEMA", "schema_version must be an integer")
    if obj["schema_version"] != 1:
        fail("UNSUPPORTED_SCHEMA_VERSION", "Only schema version 1 is supported")
    _match(obj["scenario_id"], ID, "scenario_id")
    policy = obj["policy"]
    _fields(policy, "require_baseline scenario_timeout_ms", "policy")
    if policy["require_baseline"] is not True:
        fail("INVALID_SCHEMA", "A qualified baseline is mandatory")
    _range(policy["scenario_timeout_ms"], 1, 120000, "scenario_timeout_ms")
    services = obj["services"]
    if type(services) is not list or not 1 <= len(services) <= 32:
        fail("INVALID_SCHEMA", "Expected 1 to 32 services")
    by_id = {}
    endpoints, launches = set(), set()
    for service in services:
        _fields(service, "id launch requires required probe", "service")
        sid = service["id"]
        _match(sid, ID, "service.id")
        if sid in by_id:
            fail("DUPLICATE_SERVICE_ID", f"Duplicate service ID: {sid}")
        by_id[sid] = service
        launch = service["launch"]
        _match(launch, LAUNCH, f"{sid}.launch")
        if launch in launches:
            fail("DUPLICATE_LAUNCH", f"Duplicate launch: {launch}")
        launches.add(launch)
        if type(service["required"]) is not bool:
            fail("INVALID_SCHEMA", f"{sid}.required must be boolean")
        deps = service["requires"]
        if type(deps) is not list or len(deps) > 31:
            fail("INVALID_SCHEMA", f"{sid}.requires must be a bounded list")
        for dep in deps:
            _match(dep, ID, f"{sid}.requires")
        if len(set(deps)) != len(deps):
            fail("INVALID_DEPENDENCY", f"{sid}: duplicate dependency")
        probe = service["probe"]
        _fields(probe, "type endpoint request expected discovery_ms ipc_ms", f"{sid}.probe")
        if probe["type"] != "qnx-ipc-v1":
            fail("INVALID_SCHEMA", f"{sid}: unsupported probe")
        endpoint = probe["endpoint"]
        if type(endpoint) is not str:
            fail("INVALID_SCHEMA", f"{sid}: invalid endpoint")
        if endpoint in endpoints:
            fail("DUPLICATE_ENDPOINT", f"Duplicate endpoint: {endpoint}")
        if endpoint != f"bootlens/{sid}":
            fail("INVALID_SCHEMA", f"{sid}: endpoint must match service ID")
        endpoints.add(endpoint)
        _range(probe["request"], -1000000, 1000000, f"{sid}.request")
        _range(probe["expected"], -2147483648, 2147483647, f"{sid}.expected")
        for key in ("discovery_ms", "ipc_ms"):
            _range(probe[key], 1, 10000, f"{sid}.{key}")
    if not any(s["required"] for s in services):
        fail("INVALID_SCHEMA", "At least one service must be required")
    for sid, service in by_id.items():
        for dep in service["requires"]:
            if dep not in by_id or dep == sid:
                fail("INVALID_DEPENDENCY", f"{sid}: unknown or self dependency {dep}")
            if service["required"] and not by_id[dep]["required"]:
                fail("REQUIRED_PREREQUISITE_OPTIONAL", f"{sid}: required prerequisite {dep} is optional")
    visiting, visited = set(), set()
    stack = []

    def visit(sid):
        if sid in visiting:
            fail("DEPENDENCY_CYCLE", "Dependency cycle: " + " -> ".join(stack[stack.index(sid):] + [sid]))
        if sid in visited:
            return
        visiting.add(sid)
        stack.append(sid)
        for dep in by_id[sid]["requires"]:
            visit(dep)
        stack.pop()
        visiting.remove(sid)
        visited.add(sid)

    for sid in by_id:
        visit(sid)
    return obj


def parse_contract(data: bytes, format: str):
    """Decode a bounded UTF-8 byte snapshot as JSON or restricted YAML."""
    if type(data) is not bytes or format not in ("json", "yaml", "yml"):
        fail("INVALID_INPUT", "Expected bytes and explicit json/yaml/yml format")
    if len(data) > MAX_BYTES or any(len(line) > MAX_LINE_BYTES for line in data.split(b"\n")):
        fail("INPUT_LIMIT_EXCEEDED", "Contract exceeds file or line byte limit")
    try:
        text = data.decode("utf-8", errors="strict")
        if "\x00" in text:
            fail("INVALID_INPUT", "NUL is forbidden")
        if format == "json":
            _json_depth(text)
            obj = json.loads(text, object_pairs_hook=_pairs, parse_int=_integer,
                             parse_float=_not_integer, parse_constant=_not_integer)
        else:
            obj = _yaml_load(text)
    except ContractError:
        raise
    except (ValueError, UnicodeError, yaml.YAMLError, RecursionError, OverflowError) as exc:
        raise ContractError("INVALID_INPUT", "Malformed or unsupported contract encoding") from exc
    return validate_contract(obj)

"""Structural schema checks only; runtime semantics are later milestones."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/synthetic/protocol-v1"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


SCHEMAS = {name: read(ROOT / "schemas" / f"{name}-v1.schema.json")
           for name in ("contract", "event", "run")}
REGISTRY = Registry().with_resources(
    (schema["$id"], Resource.from_contents(schema)) for schema in SCHEMAS.values()
)


def validator(name):
    return Draft202012Validator(SCHEMAS[name], registry=REGISTRY)


@pytest.mark.parametrize("name", list(SCHEMAS))
def test_valid_schema(name):
    Draft202012Validator.check_schema(SCHEMAS[name])


def test_example_contract():
    validator("contract").validate(read(ROOT / "examples/contracts/startup.json"))


@pytest.mark.parametrize("case", ["false_baseline", "missing_baseline", "bool_request", "over_bound", "extra", "bad_endpoint", "bad_launch", "empty_services"])
def test_invalid_contract(case):
    data = read(ROOT / "examples/contracts/startup.json")
    probe = data["services"][0]["probe"]
    if case == "false_baseline": data["policy"]["require_baseline"] = False
    elif case == "missing_baseline": del data["policy"]["require_baseline"]
    elif case == "bool_request": probe["request"] = True
    elif case == "over_bound": probe["request"] = 1000001
    elif case == "extra": data["extra"] = 1
    elif case == "bad_endpoint": probe["endpoint"] = "other/config"
    elif case == "bad_launch": data["services"][0]["launch"] = "/proc/boot/../bad"
    elif case == "empty_services": data["services"] = []
    assert not validator("contract").is_valid(data)


EVENTS = read(FIXTURES / "events.json")


@pytest.mark.parametrize("event", EVENTS["valid_events"])
def test_valid_event(event):
    validator("event").validate(event)


@pytest.mark.parametrize("case", EVENTS["invalid_events"], ids=lambda c: c["label"])
def test_invalid_event(case):
    assert not validator("event").is_valid(case["event"])


@pytest.mark.parametrize("case", EVENTS["sequences"], ids=lambda c: c["name"])
def test_stream_fixture_structure_only(case):
    # Even incomplete and mixed-run streams can have valid individual records.
    # Do not confuse these checks with the future stateful evidence validator.
    for event in case["events"]:
        validator("event").validate(event)


def test_synthetic_run_structure():
    data = read(FIXTURES / "run.json")
    assert data["source_kind"] == "synthetic_fixture"
    validator("run").validate(data)


def test_run_rejects_invalid_event():
    data = read(FIXTURES / "run.json")
    data["events"][0]["seq"] = False
    assert not validator("run").is_valid(data)


def test_reason_catalog_consistency():
    codes = read(ROOT / "schemas/codes-v1.json")
    branches = {b["properties"]["kind"]["const"]: b for b in SCHEMAS["event"]["oneOf"]}
    assert set(codes["readiness"]) == set(branches["readiness"]["properties"]["reason"]["enum"])
    assert codes["run_error"] == branches["run_error"]["properties"]["reason"]["enum"]
    assert len(set(codes["diagnostics"])) == len(codes["diagnostics"])
    assert codes["diagnostics"] == SCHEMAS["run"]["properties"]["diagnostics"]["items"]["properties"]["code"]["enum"]

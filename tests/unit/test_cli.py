import json
import subprocess
import sys
from pathlib import Path

import pytest

from bootlens.cli import main


COMMANDS = [
    ["preflight"],
    ["analyse", "--contract", "contract.yaml", "--startup", "startup.build"],
    ["run", "--contract", "contract.yaml", "--startup", "startup.build", "--variant", "baseline"],
    ["qualify", "--baseline", "baseline-id"],
    ["compare", "--baseline", "baseline-id", "--candidate", "candidate-id"],
    ["gate", "--baseline", "baseline-id", "--candidate", "candidate-id"],
    ["report", "--gate", "candidate-id"],
]


@pytest.mark.parametrize("args", COMMANDS)
def test_scaffold_command_fails_closed(args, capsys):
    assert main(args) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "NOT_IMPLEMENTED" in err


@pytest.mark.parametrize("args", COMMANDS)
def test_scaffold_json_error(args, capsys):
    fixture = Path(__file__).resolve().parents[1] / "fixtures/synthetic/scaffold-error.json"
    expected = json.loads(fixture.read_text(encoding="utf-8"))
    assert main([*args, "--json"]) == 2
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert {key: result[key] for key in expected} == expected
    assert err == ""


@pytest.mark.parametrize("args", [[], ["unknown"], ["gate"], ["run", "--variant", "baseline"]])
def test_invalid_arguments(args, capsys):
    assert main(args) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "INVALID_ARGUMENTS" in err


def test_invalid_json_arguments(capsys):
    assert main(["gate", "--json"]) == 2
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert result["reason"] == "INVALID_ARGUMENTS"
    assert result["exit_code"] == 2
    assert err == ""


def test_module_help():
    result = subprocess.run([sys.executable, "-m", "bootlens", "--help"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    for args in COMMANDS:
        assert args[0] in result.stdout


def test_module_version():
    result = subprocess.run([sys.executable, "-m", "bootlens", "--version"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    assert result.stdout.strip() == "bootlens 0.1.0"

import json
import subprocess
import sys
from pathlib import Path

import pytest

from bootlens.cli import main


@pytest.mark.parametrize("args", [[], ["unknown"], ["run", "--variant", "baseline"]])
def test_invalid_arguments(args, capsys):
    assert main(args) == 2
    out, err = capsys.readouterr()
    if args and args[0] == "run":
        assert "CANDIDATE_READINESS: ERROR" in out
    else:
        assert out == ""
    assert "INVALID_ARGUMENTS" in err


def test_invalid_json_arguments(capsys):
    assert main(["gate", "--json"]) == 2
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert result["verdict"] == "ERROR"
    assert result["exit_code"] == 2
    assert "BASELINE_REQUIRED" in err


def test_module_help():
    result = subprocess.run([sys.executable, "-m", "bootlens", "--help"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    for name in ["analyse", "preflight", "run", "qualify", "compare", "gate", "report"]:
        assert name in result.stdout


def test_module_version():
    result = subprocess.run([sys.executable, "-m", "bootlens", "--version"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    assert result.stdout.strip() == "bootlens 0.1.0"

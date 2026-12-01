"""Fail-closed CLI scaffold. No verification has been implemented."""

import argparse
import json
import sys
from collections.abc import Sequence

from . import __version__


class CliError(Exception):
    """Invalid command-line input."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(prog="bootlens", description="QNX startup verification (development scaffold)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("preflight", "Check the execution environment"),
        ("analyse", "Analyse startup configuration"),
        ("run", "Execute a controlled QNX fixture"),
        ("qualify", "Qualify a baseline"),
        ("compare", "Compare baseline and candidate"),
        ("gate", "Evaluate release acceptance"),
        ("report", "Generate a local report"),
    ):
        command = commands.add_parser(name, help=description, description=description)
        command.add_argument("--json", action="store_true", help="Emit a scaffold error as JSON")
        if name in {"analyse", "run"}:
            command.add_argument("--contract", required=True)
            command.add_argument("--startup", required=True)
        if name == "run":
            command.add_argument("--variant", required=True)
        if name in {"qualify", "compare", "gate"}:
            command.add_argument("--baseline", required=True)
        if name in {"compare", "gate"}:
            command.add_argument("--candidate", required=True)
        if name == "report":
            command.add_argument("--gate", required=True)
    return parser


def emit_error(code: str, message: str, json_output: bool) -> int:
    if json_output:
        # Temporary scaffold envelope; not the production evidence/gate schema.
        print(json.dumps({"scaffold": True, "status": "ERROR", "exit_code": 2,
                          "reason": code, "message": message}, sort_keys=True))
    else:
        print(f"bootlens: {code}: {message}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        options = build_parser().parse_args(args)
    except CliError as exc:
        return emit_error("INVALID_ARGUMENTS", str(exc), "--json" in args)
    return emit_error("NOT_IMPLEMENTED", f"{options.command} is not implemented; no verification performed", options.json)

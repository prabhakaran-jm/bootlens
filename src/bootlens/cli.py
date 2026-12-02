"""Static analysis and controlled local execution CLI; release commands fail closed."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .analysis import analyse, analysis_error
from .build_manifest import VARIANTS
from .run_workflow import execute_run, host_preflight, run_error, preflight_error, work_root
from .qualification import qualify_id, qualification_error


class CliError(Exception):
    """Invalid command-line input."""


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        raise CliError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(prog="bootlens", description="QNX startup verification (local fixture execution; release gate pending)")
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
        command.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
        if name in {"analyse", "run"}:
            command.add_argument("--contract", required=True)
            if name == "analyse":
                command.add_argument("--workspace", default=".", help="Local workspace root (default: current directory)")
                command.add_argument("--startup", required=True, action="append", help="Selected startup file; repeat for multiple files")
            else:
                command.add_argument("--startup", required=True)
        if name in {"preflight", "run", "qualify"}:
            command.add_argument("--work-root", help="Absolute private root outside repository (default: BOOTLENS_WORK_ROOT or ~/bootlens-local)")
        if name == "run":
            command.add_argument("--variant", required=True, choices=tuple(VARIANTS))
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


def emit_analysis(report: dict, json_output: bool) -> int:
    if json_output:
        print(json.dumps(report, sort_keys=True, ensure_ascii=True, allow_nan=False))
    else:
        print(f"STATIC_STATUS: {report['static_status']}")
        print("EVIDENCE: static_only; runtime readiness unknown; release not authorised")
        graph = report["graph"]
        if graph is not None:
            print("SCOPE:", graph["scope"])
            print("TOPOLOGICAL_ORDER:", " -> ".join(graph["topological_order"]))
            for edge in graph["edges"]:
                print(f"EDGE: {edge['prerequisite']} -> {edge['consumer']} ({edge['declared_order']})")
    for diagnostic in report["diagnostics"]:
        refs = ", ".join(f"{r['path']}:{r['line_start']}-{r['line_end']}" for r in diagnostic["source_refs"])
        print(f"bootlens: {diagnostic['code']}: {diagnostic['message']}" +
              (f" [{refs}]" if refs else ""), file=sys.stderr)
    if report["graph"] is not None:
        for edge in report["graph"]["edges"]:
            if edge["declared_order"] == "barrier_after_consumer":
                print(f"bootlens: static warning: {edge['prerequisite']} readiness annotation follows {edge['consumer']} launch; observed order unknown", file=sys.stderr)
    return report["exit_code"]


def emit_execution(report: dict, json_output: bool) -> int:
    if json_output:
        print(json.dumps(report, sort_keys=True, ensure_ascii=True, allow_nan=False))
    else:
        if report['scope'] == 'host_preflight_only':
            print('PREFLIGHT_STATUS:', report['status'])
            for check in report['checks']:
                print('CHECK:', check['check'], check['status'])
        else:
            print('CANDIDATE_READINESS:', report['candidate_readiness'])
            print('RUNTIME_VERIFIED:', str(report['runtime_verified']).lower())
            print('STAGE:', report['stage'])
            if report['run_id'] is not None:
                print('RUN_ID:', report['run_id'])
        if report['workspace'] is not None:
            print('WORKSPACE:', report['workspace'])
        print('RELEASE_AUTHORISED: false')
    for item in report.get('diagnostics', report.get('checks', [])):
        if item.get('code') is not None:
            print(f"bootlens: {item['code']}: {item.get('message', '')}", file=sys.stderr)
    return report['exit_code']


def emit_qualification(report: dict, json_output: bool) -> int:
    if json_output:
        print(json.dumps(report,sort_keys=True,ensure_ascii=True,allow_nan=False))
    else:
        print('BASELINE_QUALIFICATION:',report['qualification'])
        if report['baseline_run_id'] is not None:
            print('BASELINE_RUN_ID:',report['baseline_run_id'])
        print('Baseline eligibility only; release not authorised')
    for reason in report['reasons']:
        print(f"bootlens: {reason['code']}: {reason['message']}",file=sys.stderr)
    return report['exit_code']


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        options = build_parser().parse_args(args)
    except CliError as exc:
        if args and args[0] == "qualify":
            return emit_qualification(qualification_error(None,"INVALID_INPUT",str(exc)), "--json" in args)
        if args and args[0] == "analyse":
            return emit_analysis(analysis_error("INVALID_ARGUMENTS", str(exc)), "--json" in args)
        if args and args[0] in {"preflight", "run"}:
            error = run_error if args[0] == "run" else preflight_error
            return emit_execution(error("INVALID_ARGUMENTS", str(exc)), "--json" in args)
        return emit_error("INVALID_ARGUMENTS", str(exc), "--json" in args)
    if options.command == "analyse":
        try:
            report = analyse(options.workspace, options.contract, options.startup)
        except Exception:
            # CLI boundary: unexpected faults never become static success.
            report = analysis_error("INTERNAL_ERROR", "Unexpected static analysis error")
        return emit_analysis(report, options.json)
    if options.command == "preflight":
        return emit_execution(host_preflight(Path.cwd(), options.work_root), options.json)
    if options.command == "run":
        return emit_execution(execute_run(Path.cwd(), options.work_root, options.contract,
                                          options.startup, options.variant), options.json)
    if options.command == "qualify":
        try:
            report = qualify_id(Path.cwd(),work_root(options.work_root),options.baseline)
        except (Exception,KeyboardInterrupt):
            report = qualification_error(None,"INVALID_INPUT","Invalid work root or qualification input")
        return emit_qualification(report,options.json)
    return emit_error("NOT_IMPLEMENTED", f"{options.command} is not implemented; no verification performed", options.json)

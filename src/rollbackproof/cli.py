"""Command contract (SRS section 3)."""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
from typing import NoReturn

from . import __version__
from .model import Finding, Result, Stop
from .report import EXIT, render

INTERRUPT_EXIT = 130
_EPILOG = """\
exit codes: 0 PASS, 1 FAIL, 2 INVALID, 3 INCOMPLETE, 4 ERROR, 5 REVIEW, 130 interrupted
Only exit 0 for the exact operation and scope requested counts as success.
A passing plan checks prerequisites only. It never establishes compatibility.
If a summary reports SUMMARY_LIMIT, run the same command without --summary-only.
Profiles are read from <user-config>/rollbackproof/profiles/<name>.json.
"""


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("allow_abbrev", False)
        if sys.version_info >= (3, 14):
            kwargs.setdefault("color", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        raise _Usage


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None) -> None:
        if getattr(namespace, "_seen_" + self.dest, False):
            raise _Usage
        setattr(namespace, "_seen_" + self.dest, True)
        setattr(namespace, self.dest, values)


def _matching(pattern: str):
    def convert(value: str) -> str:
        if not re.fullmatch(pattern, value):
            raise argparse.ArgumentTypeError("not valid")
        return value

    return convert


def _parser() -> argparse.ArgumentParser:
    options = {"epilog": _EPILOG, "formatter_class": argparse.RawDescriptionHelpFormatter}
    parser = _Parser(prog="rollbackproof", description="Check offline whether two Django releases can share a database "
                     "during a deployment and after a rollback.", **options)
    parser.add_argument("--version", action="version", version=f"rollbackproof {__version__}")
    commands = parser.add_subparsers(dest="operation", required=True, metavar="{plan,check,clean}")
    for name, text in (("plan", "show the matrix and check prerequisites; never runs project code"),
                       ("check", "run the matrix in the isolated runner"),
                       ("clean", "remove what an interrupted run left behind")):
        command = commands.add_parser(name, help=text, description=text, **options)
        if name == "clean":
            command.add_argument("--run", required=True, action=_Once, metavar="RUN_ID", type=_matching(r"[0-9a-f]{32}"),
                                 help="run ID of the interrupted run")
        else:
            command.add_argument("--profile", required=True, action=_Once, metavar="NAME", help="trusted profile name")
        if name == "check":
            command.add_argument("--plan-id", default=None, action=_Once, metavar="ID", type=_matching(r"[0-9a-f]{64}"),
                                 help="refuse to run unless the inputs still match this reviewed plan")
            command.add_argument("--evidence", default=None, action=_Once, metavar="ID", type=_matching(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"),
                                 help="ProofRun evidence ID recorded for the same two releases")
        command.add_argument("--format", choices=("text", "json"), default="text", action=_Once)
        command.add_argument("--summary-only", action="store_true", help="restricted summary; requires --format json")
    return parser


def _requested(argv: list[str]) -> tuple[str, str, bool]:
    """Best-effort output intent for arguments that failed to parse."""
    operation = next((a for a in argv if a in ("plan", "check", "clean")), "unknown")
    as_json = "--format=json" in argv or any(a == "--format" and b == "json" for a, b in zip(argv, argv[1:]))
    return operation, "json" if as_json else "text", "--summary-only" in argv and as_json


def evaluate(args) -> Result:
    if not sys.platform.startswith("linux"):
        raise Stop("PLATFORM_UNSUPPORTED")
    from . import operations

    if args.operation == "clean":
        return operations.clean(args.run)
    if args.operation == "plan":
        return operations.plan(args.profile)
    return operations.check(args.profile, args.plan_id or "", args.evidence or "")


def _guarded(args) -> tuple[Result, int | None]:
    # An early stop still names what was requested. A name that is not valid is raw input and stays out.
    requested = getattr(args, "profile", "")
    scope = {"profile": requested} if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", requested) else {}
    if args.operation == "clean":
        scope = {"run_id": args.run}
    try:
        return evaluate(args), None
    except Stop as stop:
        return Result(args.operation, [stop.finding], scope), None
    except KeyboardInterrupt:
        return Result(args.operation, [Finding("INTERRUPTED")], scope), INTERRUPT_EXIT
    except (Exception, RecursionError):
        # The exception text may quote inputs, so it is not shown.
        return Result(args.operation, [Finding("INTERNAL_ERROR")], scope), None


def _write(data: bytes) -> bool:
    stream = sys.stdout
    if stream is None:
        return False
    try:
        raw = getattr(stream, "buffer", None)
        if raw is not None:
            stream.flush()
            raw.write(data)
            raw.flush()
        else:
            stream.write(data.decode("utf-8"))
            stream.flush()
        return True
    except (OSError, ValueError):
        # A closed or broken stream means the consumer has no complete result.
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            sys.stdout = None
        return False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    forced: int | None = None
    try:
        args = _parser().parse_args(argv)
        if args.summary_only and args.format != "json":
            raise _Usage
    except _Usage:
        operation, form, brief = _requested(argv)
        result = Result(operation, [Finding("COMMAND_INVALID")])
    else:
        form, brief = args.format, args.summary_only
        result, forced = _guarded(args)
    if any(f.code == "INTERRUPTED" for f in result.findings):
        forced = INTERRUPT_EXIT
    data, code = render(result, form, brief)
    if not _write(data):
        return EXIT["ERROR"]
    return code if forced is None else forced


def _terminate(signum, frame) -> NoReturn:
    raise KeyboardInterrupt


def entry() -> NoReturn:
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _terminate)
    try:
        code = main()
    except KeyboardInterrupt:
        code = INTERRUPT_EXIT
    sys.exit(code)

"""The command line. Thin: each command calls the same functions the web app calls."""

import argparse
import os
import re
import sys
from pathlib import Path

from mono.core import db, report, safe
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.web import app as web


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # argparse quotes what was typed, and a command line can hold task text.
        # Name the argument, never its value.
        named = re.match(r"argument ([-\w/, ]+):", message)
        what = f"argument {named[1]} was not accepted" if named else "it was not understood"
        self.print_usage(sys.stderr)
        self.exit(2, f"mono: check the command line: {what}\n")


def _init(args, home: Path) -> int:
    created = homes.create(home)
    with db.session(home) as conn:
        version = db.version(conn)
    print(f"{'Created the' if created else 'Already a'} data home. Schema version {version}.")
    return 0


def _doctor(args, home: Path) -> int:
    checks = report.doctor(homes.require(home))
    for level, message in checks:
        print(f"{level:<4} {message}")
    return 1 if any(level == "FAIL" for level, _ in checks) else 0


def _report(args, home: Path) -> int:
    print("\n".join(report.report(homes.require(home))))
    return 0


def _serve(args, home: Path) -> int:
    with db.session(homes.require(home)):
        pass  # bring the store up to date now, so a failure shows here
    print(f"mono is at http://{web.HOST}:{args.port}/ (Ctrl+C stops it)")
    try:
        web.server(home, args.port).run()
    except SystemExit as exc:
        raise SafeError("the server could not start; is that port already in use?") from exc
    return 0


def _parser() -> _Parser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--home",
        metavar="DIR",
        default=argparse.SUPPRESS,
        help="the data home; or set MONO_HOME. There is no default",
    )
    shared.add_argument(
        "--debug",
        action="store_true",
        default=argparse.SUPPRESS,
        help="on an error, also print where in the code it happened",
    )
    parser = _Parser(prog="mono", description="One private place for my tasks. Local only.")
    parser.add_argument("--home", metavar="DIR", help="the data home; or set MONO_HOME")
    parser.add_argument("--debug", action="store_true", help="say where in the code an error was")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    def command(group, name: str, run, text: str, where: str | None = None):
        sub = group.add_parser(name, help=text, description=text, parents=[shared])
        sub.set_defaults(run=run, where=where or name)
        return sub

    command(commands, "init", _init, "create the data home, or bring one up to date")
    serve = command(commands, "serve", _serve, "start the web app on 127.0.0.1")
    serve.add_argument("--port", type=int, default=web.DEFAULT_PORT)
    command(commands, "doctor", _doctor, "check the data home; safe to paste")
    command(commands, "report", _report, "counts and shapes for debugging; safe to paste")
    return parser


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # whatever mono creates is for its owner alone
    args = _parser().parse_args(argv)
    home = None
    try:
        home = homes.locate(args.home)
        return args.run(args, home)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        known = home if home and (home / homes.CONFIG_FILE).is_file() else None
        print(f"mono: {safe.record(known, f'cli {args.where}', exc)}", file=sys.stderr)
        if not isinstance(exc, SafeError) and known:
            print(
                "mono: the full detail is in detail.log in the data home. That file can hold "
                "your data: keep it to yourself, and paste `mono report` instead.",
                file=sys.stderr,
            )
        if args.debug:
            print("\n".join(f"  {frame}" for frame in safe.frames(exc)), file=sys.stderr)
        return 2 if isinstance(exc, SafeError) else 1

"""`mono dev`: this checkout, served on invented data, for working on mono.

    uv run python -m tools.dev [--port N]     serve it, and start again when the code changes
    uv run python -m tools.dev check          what a pull request is held to
    uv run python -m tools.dev real COPY      the emergency: see below

An installed mono's launcher runs these for `mono dev`, `mono dev check` and
`mono dev real`, typed anywhere inside a checkout. This is a development tool and no
part of mono: nothing under `src/mono` imports it, and the app starts no program.

Each checkout has its own invented data, in a temp folder (`mono.demo.scratch`), and
its own port, taken from its path, so two worktrees run side by side and each is at
the same address every time. When that port is taken, the next free one is used.
`--port N` fixes it. Neither is ever 8321, where a mono serves real data.

The server is started again when Python under `src/mono` or `tools` changes, after a
moment in which nothing more does: a pull rewrites many files. Templates, styles and
the script show on the next page without that. Code that cannot start is shown in
full, and the tool waits for the next change.

The terminal shows mono's own line for each request, and a failure in full, traceback
and all: the data is invented, so nothing in it is anyone's.

When MONO_DEV_HOST is set to a host name, the invented data is also served under that
name, as mono serves any tunnel: behind a sign-in. That is for a preview of `main`.

`real COPY` is for a bug that will not show on invented data. COPY is a copy of a data
home that `mono backup --to` made. The launcher's `mono dev real` makes it with the
installed mono, gives this tool the copy and nothing else, and removes it afterwards.
On a copy there is no reset and there are no comments, nothing is written into the
checkout, and the terminal keeps to the request line: no traceback, and no value.
"""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from mono import cli
from mono.core.safe import SafeError
from mono.web import app as web
from tools.dev import check, checkout

LOOK_EVERY = 0.5  # seconds between two looks at the code
SETTLED_AFTER = 0.7  # seconds with no further change before the server is started again
PATIENCE = 5  # seconds a server is given to stop before it is stopped the hard way


def snapshot(root: Path = checkout.ROOT) -> dict[str, tuple[int, int]]:
    """Every Python file that is served, with when it was written and how long it is."""
    found = {}
    for folder in checkout.WATCHED:
        for path in (root / folder).rglob("*.py"):
            try:
                info = path.stat()
            except OSError:  # gone between the listing and the look: something is rewriting
                continue
            found[str(path)] = (info.st_mtime_ns, info.st_size)
    return found


def free(port: int) -> bool:
    """Whether nothing listens on that port of this machine's own address."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((web.HOST, port))
        except OSError:
            return False
    return True


def choose(asked: int | None, own: int | None = None) -> int:
    """The port to serve on: the one asked for, or this checkout's own, or the next free one."""
    if asked is not None:
        if not free(asked):
            raise SafeError("that port is already in use")
        return asked
    ports = checkout.PORTS
    first = ports.index(checkout.port() if own is None else own)
    for step in range(len(ports)):
        port = ports[(first + step) % len(ports)]
        if free(port):
            return port
    raise SafeError("none of the ports this tool uses is free")


def start(port: int, copy: Path | None, again: bool) -> subprocess.Popen:
    """One run of the server, as a program of its own, so that new code is read from nothing."""
    asked = [sys.executable, "-m", "tools.dev.serve", "--port", str(port)]
    asked += ["--keeper", str(os.getpid())]  # it stops by itself if this program is gone
    asked += ["--copy", str(copy)] if copy else []
    asked += ["--again"] if again else []
    return subprocess.Popen(asked, cwd=checkout.ROOT, stdin=subprocess.DEVNULL)


def stop(server: subprocess.Popen | None) -> None:
    if server is None or server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=PATIENCE)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def serve(port: int, copy: Path | None, starter=start, look=snapshot, wait=time.sleep) -> int:
    """Keep a server running on the code as it is now, until Ctrl+C."""
    seen = look()
    server = starter(port, copy, False)
    try:
        while True:
            wait(LOOK_EVERY)
            if server is not None and server.poll() is not None:
                server = None
                print(
                    "The server stopped: see above. It starts again when the code changes.",
                    flush=True,
                )
            now = look()
            if now == seen:
                continue
            while now != seen:  # a burst of changes, as a pull makes: wait until it is over
                seen = now
                wait(SETTLED_AFTER)
                now = look()
            print("The code changed.", flush=True)
            stop(server)
            server = starter(port, copy, True)
    except KeyboardInterrupt:
        return 130
    finally:
        while True:
            try:
                stop(server)
                break
            except KeyboardInterrupt:  # asked again while it was being stopped: it is
                continue


def _stopped(number: int, frame) -> None:
    raise KeyboardInterrupt  # asked to stop by a signal: the server is stopped on the way out


def main(argv: list[str] | None = None) -> int:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--port",
        type=int,
        default=argparse.SUPPRESS,
        help="serve on this port and no other; default: one of this checkout's own",
    )
    parser = cli._Parser(
        prog="python -m tools.dev",
        description="serve this checkout on invented data, and start again when the code changes",
        parents=[shared],
    )
    words = parser.add_subparsers(dest="word", metavar="WORD")
    words.add_parser(
        "check", help="the lint, the format check and every test", description=check.__doc__
    )
    real = words.add_parser(
        "real",
        parents=[shared],
        help="serve a copy of a data home; `mono dev real` makes the copy and removes it",
    )
    real.add_argument("copy", metavar="COPY", help="a folder that `mono backup --to` made")
    args = parser.parse_args(argv)
    if args.word == "check":
        return check.main()
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, _stopped)
    try:
        port = choose(getattr(args, "port", None))
        return serve(port, Path(args.copy) if args.word == "real" else None)
    except SafeError as exc:
        print(f"mono dev: {exc.safe()}", file=sys.stderr)
        return 2

"""`mono dev`: this checkout, served on invented data, for working on mono.

    uv run python -m tools.dev [--port N]     serve it, and start again when the code changes
    uv run python -m tools.dev check          what a pull request is held to

An installed mono's launcher runs these for `mono dev` and `mono dev check`, typed
anywhere inside a checkout.

Each checkout has its own invented data, in a temp folder (`mono.demo.scratch`), and
its own port, taken from its path, so two worktrees run side by side and each is at
the same address every time. When that port is taken, the next free one is used.
`--port N` fixes it. Neither is ever 8321, where a mono serves real data. It never
reads `MONO_HOME`.

uvicorn serves it and starts it again when Python under `src/mono` or `tools`
changes. Templates, styles and the script show on the next page without that. Code
that cannot start is shown in full, and is tried again at the next change.

When MONO_DEV_HOST is set to a host name, the invented data is also served under that
name, as mono serves any tunnel: behind a sign-in. That is for a preview of `main`.
"""

import argparse
import os
import socket
import sys

import uvicorn

from mono import cli
from mono.core.safe import SafeError
from mono.web import app as web
from tools.dev import app, check, checkout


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


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # whatever this makes is for its owner alone, as with mono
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
    args = parser.parse_args(argv)
    if args.word == "check":
        return check.main()
    try:
        port = choose(getattr(args, "port", None))
        home, did, published = app.invented()
    except SafeError as exc:
        print(f"mono dev: {exc.safe()}", file=sys.stderr)
        return 2
    print(f"{app.BUILT[did]}: {home.parent}")
    print(f"Comments made on the pages are kept in {checkout.ROOT / checkout.SCRATCH / app.FILE}")
    if published:
        print("It also answers to the host name in MONO_DEV_HOST, behind its sign-in.")
    print(f"This checkout, with Ctrl+C to stop it: http://{web.HOST}:{port}/", flush=True)
    uvicorn.run(
        "tools.dev.app:create",
        factory=True,
        host=web.HOST,
        port=port,
        reload=True,
        reload_dirs=[str(checkout.ROOT / folder) for folder in checkout.WATCHED],
        access_log=False,
        log_level="warning",
        proxy_headers=False,
        server_header=False,
    )
    return 0

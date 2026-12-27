"""The server itself: one run of it, on the code as it is now. `run.py` starts it again.

    python -m tools.dev.serve --port N [--again] [--keeper PID]

It serves the invented data of this checkout, which it builds when it is not there and
builds again when this code cannot open it. It never reads `MONO_HOME`.
"""

import os
import re
import sys
import threading
import time
from pathlib import Path

from mono import cli, demo
from mono.core import clock
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.web import app as web
from tools.dev import app as pages
from tools.dev import checkout

HOST = "MONO_DEV_HOST"  # set to a host name, the invented data is published under it
BUILT = {
    "kept": "Invented data, as it was left",
    "built": "Invented data, built now",
    "rebuilt": "This code could not open the invented data that was there, so it was built again",
}


def publish(home: Path, name: str | None) -> bool:
    """Write the one name a tunnel may publish this invented data under, or none.

    It becomes `tunnel.host` in the invented home's settings, and mono's own boundary does
    the rest: it answers to that name, and only to a request that carries the sign-in's
    token. The name is the owner's, so it is never printed.
    """
    name = (name or "").strip().lower()
    if name and not web.TUNNEL_HOST.fullmatch(name):
        raise SafeError("MONO_DEV_HOST must be a bare host name such as preview.example.com")
    config = home / homes.CONFIG_FILE
    settings = config.read_text(encoding="utf-8")
    written, found = re.subn(r"(?m)^host = .*$", f'host = "{name}"', settings)
    if found != 1:
        raise SafeError("the invented settings do not have the one tunnel host line")
    config.write_text(written, encoding="utf-8")
    return web.tunnel_host(home) is not None


def invented(reset: bool = False) -> tuple[Path, str, bool]:
    """This checkout's invented data home, what it took to have it, and whether it is published."""
    home, did = demo.ready(demo.scratch(), demo.SEED, clock.today(), reset)
    return home, did, publish(home, os.environ.get(HOST))


def stop_with(server, keeper: int, every: float = 1.0) -> threading.Thread:
    """Stop the server once the program that keeps it is no longer the one that started it.

    A server that outlived its keeper would hold the port, and go on serving code from
    before with nothing left to start it again.
    """

    def watch() -> None:
        while os.getppid() == keeper and not server.should_exit:
            time.sleep(every)
        server.should_exit = True

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    return watcher


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # whatever this makes is for its owner alone, as with mono
    parser = cli._Parser(prog="python -m tools.dev.serve", description="one run of the server")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--again", action="store_true", help="started again: say less")
    parser.add_argument("--keeper", type=int, metavar="PID", help="stop when this one is gone")
    args = parser.parse_args(argv)
    site = f"http://{web.HOST}:{args.port}/"
    try:
        home, did, published = invented()
        kept = checkout.ROOT / checkout.SCRATCH
        said = pages.Terminal(home)

        def rebuild() -> None:
            invented(reset=True)
            said.seen = 0  # the failures that were kept went with the data
            print("Reset: the invented data was built again.", flush=True)

        app = pages.create_app(home, kept, rebuild, said)
        if not args.again or did != "kept":
            print(f"{BUILT[did]}: {home.parent}")
        if not args.again:
            print(f"Comments made on the pages are kept in {kept / pages.FILE}")
            if published:
                print("It also answers to the host name in MONO_DEV_HOST, behind its sign-in.")
        started = "Started again" if args.again else "This checkout, with Ctrl+C to stop it"
        print(f"{started}: {site}", flush=True)
        server = pages.server(app, args.port)
        if args.keeper:
            stop_with(server, args.keeper)
        try:
            server.run()
        except SystemExit as exc:
            raise SafeError("the server could not start; is that port already in use?") from exc
    except KeyboardInterrupt:
        return 130
    except SafeError as exc:
        print(f"mono dev: {exc.safe()}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""`mono dev`: a checkout of mono, served on invented data, for working on mono.

    uv run mono dev [--port N] [--logs] [--open]
    uv run mono dev check

With mono installed, `mono dev` typed anywhere inside a checkout is the same thing: the
installed mono hands over to that checkout's own.

Each checkout has its own invented data, in a temp folder (`mono.demo.scratch`), and
its own port, taken from its path, so two worktrees run side by side and each is at
the same address every time. When that port is taken, the next free one is used.
`--port N` fixes it. Neither is ever 8321, where a mono serves real data. It never
reads `MONO_HOME`.

Quiet by default (only errors and tracebacks print) so the URL stays right at the bottom
of the terminal. Pass `--logs` for per-request lines, and `--open` to open the URL once
ready (via `rex open` when `rex` is available, or the default browser otherwise).
"""

import os
import shutil
import socket
import subprocess
import threading
import time
import webbrowser

import uvicorn

from mono.core.safe import SafeError
from mono.dev import app, checkout
from mono.web import app as web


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
    raise SafeError("none of the ports `mono dev` uses is free")


def open_url(url: str) -> None:
    """Open `url` via `rex open` when `rex` is on PATH, else the default browser."""
    rex = shutil.which("rex")
    if rex:
        try:
            subprocess.run([rex, "open", url], stdin=subprocess.DEVNULL, check=False)
            return
        except OSError:
            pass
    webbrowser.open(url)


def _open_when_ready(port: int, url: str) -> None:
    """Wait briefly until the dev server accepts connections on `port`, then open `url`."""
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((web.HOST, port), timeout=0.2):
                open_url(url)
                return
        except OSError:
            time.sleep(0.1)


def serve(asked: int | None, *, logs: bool = False, open_browser: bool = False) -> int:
    """Serve this checkout until Ctrl+C."""
    port = choose(asked)
    if logs:
        os.environ[app.LOGS_ENV] = "1"
    else:
        os.environ.pop(app.LOGS_ENV, None)
    home, did = app.invented()
    url = f"http://{web.HOST}:{port}/"
    print(f"{app.BUILT[did]}: {home}")
    print(f"Comments: {checkout.ROOT / checkout.SCRATCH / app.FILE}")
    hint = "Ctrl+C to stop" if logs else "Ctrl+C to stop (--logs for request lines)"
    print(f"{hint}\n{url}", flush=True)
    if open_browser:
        threading.Thread(target=_open_when_ready, args=(port, url), daemon=True).start()
    uvicorn.run(
        "mono.dev.app:create",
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

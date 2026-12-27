"""`mono dev`: a checkout of mono, served on invented data, for working on mono.

    uv run mono dev [--port N]     serve this checkout, and start again when the code changes
    uv run mono dev check          what a pull request is held to

With mono installed, `mono dev` typed anywhere inside a checkout is the same thing: the
installed mono hands over to that checkout's own.

Each checkout has its own invented data, in a temp folder (`mono.demo.scratch`), and
its own port, taken from its path, so two worktrees run side by side and each is at
the same address every time. When that port is taken, the next free one is used.
`--port N` fixes it. Neither is ever 8321, where a mono serves real data. It never
reads `MONO_HOME`.

uvicorn serves it and starts it again when Python under `src/mono` changes. Templates,
styles and the script show on the next page without that. Code that cannot start is
shown in full, and is tried again at the next change.
"""

import socket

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


def serve(asked: int | None) -> int:
    """Serve this checkout until Ctrl+C."""
    port = choose(asked)
    home, did = app.invented()
    print(f"{app.BUILT[did]}: {home.parent}")
    print(f"Comments made on the pages are kept in {checkout.ROOT / checkout.SCRATCH / app.FILE}")
    print(f"This checkout, with Ctrl+C to stop it: http://{web.HOST}:{port}/", flush=True)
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

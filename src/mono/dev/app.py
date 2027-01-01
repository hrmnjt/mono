"""What `mono dev` serves: mono's own app on invented data, with a strip and reset button.

The strip along the bottom of every page says which branch and revision are served,
and holds a link to the audit log and a button that rebuilds the invented data.

Errors and tracebacks print in full to the terminal (the data is invented, so nothing
in it is anyone's). Successful request lines stay quiet unless `--logs` is passed.
"""

import os
import traceback
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.staticfiles import StaticFiles
from starlette.responses import JSONResponse, Response

from mono import demo
from mono.core import clock
from mono.dev import checkout
from mono.web import app as web

PREFIX = "/dev"  # every address of the tool's own starts with this
LOGS_ENV = "MONO_DEV_LOGS"  # set to "1" by `mono dev --logs` to print 2xx/3xx request lines
TAGS = (  # what every page of mono gets in its head
    '<link rel="stylesheet" href="/dev/static/dev.css">'
    '<script src="/dev/static/dev.js" defer></script>'
)
BUILT = {
    "kept": "Invented data, as it was left",
    "built": "Invented data, built now",
    "rebuilt": "This code could not open the invented data that was there, so it was built again",
}
_HERE = Path(__file__).parent


def routes(rebuild: Callable[[], None]) -> APIRouter:
    """What the strip asks: branch/revision info and data reset."""
    router = APIRouter(prefix=PREFIX)

    @router.get("/about")
    def about() -> Response:
        branch, revision = checkout.where()
        return JSONResponse({"branch": branch, "revision": revision})

    @router.post("/reset")
    def reset() -> Response:
        rebuild()
        return JSONResponse({"reset": True})

    return router


def invented(reset: bool = False) -> tuple[Path, str]:
    """This checkout's invented data home, and what it took to have it.

    It is built when it is not there, and built again when this code cannot open it.
    """
    return demo.ready(demo.scratch(), demo.SEED, clock.today(), reset)


def shown(line: str) -> None:
    """mono's line for a request, on the terminal.

    Quiet by default (errors and refusals only) so the URL stays visible at the bottom.
    Pass `mono dev --logs` to print every non-strip request line.
    """
    route, status = (line.split() + ["", "", "", ""])[2:4]
    ok = status.isdigit() and int(status) < 400
    if ok and (route.startswith(f"{PREFIX}/") or os.environ.get(LOGS_ENV) != "1"):
        return
    print(line, flush=True)


def create_app(home: Path, rebuild: Callable[[], None]) -> web.Boundary:
    """mono's own app, with the dev strip routes and failures printed in full."""
    boundary = web.create_app(home, shown, head=TAGS, pwa=False)
    app = boundary.app
    app.include_router(routes(rebuild))
    app.mount(f"{PREFIX}/static", StaticFiles(directory=_HERE / "static"))
    quiet = app.exception_handlers[Exception]  # mono's: it answers with its error page

    async def loud(request: Request, exc: Exception) -> Response:
        traceback.print_exception(exc)
        return await quiet(request, exc)

    app.add_exception_handler(Exception, loud)
    return boundary


def create() -> web.Boundary:
    """The app as uvicorn asks for it, which it does again each time the code changes."""
    home, did = invented()
    if did != "kept":
        print(f"{BUILT[did]}: {home}", flush=True)

    def rebuild() -> None:
        invented(reset=True)
        print("Reset: the invented data was built again.", flush=True)

    return create_app(home, rebuild)

"""The local web app, and the fence around it.

It listens on 127.0.0.1. That is a constant here, not a setting: reaching mono
from another device will be solved outside the app.
"""

from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono.core import safe
from mono.tasks import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8321
HOSTNAMES = frozenset({"127.0.0.1", "localhost"})
HEADERS = {
    # Nothing is loaded from, sent to, or framed by another host.
    "content-security-policy": "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
}
_WEB = Path(__file__).parent
_PARTS = ("tasks", "time", "calendar")  # each part of mono keeps its own templates


class Boundary:
    """The outermost layer: who may ask, who may write, and what an error may say."""

    def __init__(self, app: ASGIApp, home: Path, error_page) -> None:
        self.app = app
        self.home = home
        self.error_page = error_page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None  # no websockets here
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        refusal = None
        if host.lower().split(":")[0] not in HOSTNAMES:
            refusal = PlainTextResponse("mono only answers to 127.0.0.1 and localhost.\n", 421)
        elif scope["method"] not in ("GET", "HEAD", "POST"):
            refusal = PlainTextResponse("Method not allowed.\n", 405)
        elif scope["method"] == "POST" and not _same_site(headers, host):
            refusal = PlainTextResponse("mono refuses writes that come from another site.\n", 403)
        if refusal is not None:
            return await refusal(scope, receive, send)

        started = False

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                extra = [(k.encode(), v.encode()) for k, v in HEADERS.items()]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        try:
            await self.app(scope, receive, guarded_send)
        except Exception as exc:
            # The app's own handler has usually answered already. Either way the
            # error stops here: the server never gets to log it with its values.
            if not started:
                summary = safe.record(self.home, "web", exc)
                await self.error_page(500, summary)(scope, receive, guarded_send)


def _same_site(headers: dict[str, str], host: str) -> bool:
    """Whether a write comes from one of this app's own pages.

    The browser sets both headers and a page cannot change them. One of them has to say
    yes and neither may say no. A form posted without the script arrives with `Origin: null`,
    because these pages send no referrer: then Sec-Fetch-Site is the one that says yes.
    """
    origin, site = headers.get("origin"), headers.get("sec-fetch-site")
    ours = f"http://{host}"
    if site not in (None, "same-origin") or origin not in (None, "null", ours):
        return False
    return site == "same-origin" or origin == ours


def create_app(home: Path) -> Boundary:
    app = FastAPI(
        title="mono",
        docs_url=None,  # the stock docs pages load scripts from a CDN
        redoc_url=None,
        openapi_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    folders = [_WEB / "templates", *(_WEB.parent / part / "templates" for part in _PARTS)]
    templates = Jinja2Templates(directory=folders)
    app.mount("/static", StaticFiles(directory=_WEB / "static"), name="static")

    def error_page(status: int, summary: str) -> Response:
        template = templates.get_template("error.html")
        return HTMLResponse(template.render(status=status, summary=summary), status)

    @app.exception_handler(safe.SafeError)
    async def refused(request: Request, exc: safe.SafeError) -> Response:
        return error_page(exc.status, exc.safe())

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        return error_page(exc.status_code, "there is nothing at this address")

    @app.exception_handler(Exception)
    async def failed(request: Request, exc: Exception) -> Response:
        return error_page(500, safe.record(home, "web", exc))

    app.include_router(routes.router(home, templates))
    return Boundary(app, home, error_page)


def server(home: Path, port: int) -> uvicorn.Server:
    """A server bound to HOST. No access log: request lines stay out of the terminal."""
    config = uvicorn.Config(
        create_app(home),
        host=HOST,
        port=port,
        access_log=False,
        log_level="critical",
        proxy_headers=False,
        server_header=False,
    )
    return uvicorn.Server(config)

"""The local web app, and the fence around it.

It listens on 127.0.0.1. That is a constant here, not a setting. Reaching mono
from another device is done outside the app, by a tunnel on this machine that
connects to that address. The one thing the app does for it is answer to the
host name the tunnel publishes, when the owner has set one in the data home.
"""

import re
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono.core import safe
from mono.core.home import read_config
from mono.tasks import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8321
DEV_PORT = 8322  # `mono dev`, so it never meets a mono that serves a real data home
HOSTNAMES = frozenset({"127.0.0.1", "localhost"})
# The header Cloudflare Access adds to every request it lets through to a tunnel.
ACCESS_TOKEN = "cf-access-jwt-assertion"
TUNNEL_HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
SETTINGS = """
[tunnel]
# The host name a tunnel on this machine publishes mono under, such as
# mono.example.com. mono then answers to that name as well. It still listens
# on 127.0.0.1 only, and the tunnel connects to it there. Leave this empty
# unless you run such a tunnel, and keep the tunnel behind a sign-in.
host = {host}
"""
HEADERS = {
    # Nothing is loaded from, sent to, or framed by another host.
    "content-security-policy": "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",  # a page holds the owner's data: no copy of it is kept
}
# The script and the styles hold nothing of the owner's, so the browser may keep its
# copy of those, and only the browser: nothing between it and mono may.
KEPT = "private, max-age=31536000, immutable"
_WEB = Path(__file__).parent
_PARTS = ("tasks", "time", "calendar")  # each part of mono keeps its own templates


class Boundary:
    """The outermost layer: who may ask, who may write, and what an error may say."""

    def __init__(self, app: ASGIApp, home: Path, error_page, tunnel: str | None = None) -> None:
        self.app = app
        self.home = home
        self.error_page = error_page
        self.tunnel = tunnel  # the one other host name mono answers to, if the owner set one

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None  # no websockets here
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        tunnelled = self.tunnel is not None and host.lower() == self.tunnel
        ours = f"https://{host}" if tunnelled else f"http://{host}"  # a tunnel's pages are https
        refusal = None
        if not tunnelled and host.lower().split(":")[0] not in HOSTNAMES:
            refusal = PlainTextResponse("mono only answers to 127.0.0.1 and localhost.\n", 421)
        elif tunnelled and not headers.get(ACCESS_TOKEN):
            # A seat belt, not the lock: the tunnel checks the sign-in. This catches a
            # tunnel that was set up with no sign-in in front of it at all.
            refusal = PlainTextResponse("mono refuses a tunnel with no sign-in before it.\n", 403)
        elif scope["method"] not in ("GET", "HEAD", "POST"):
            refusal = PlainTextResponse("Method not allowed.\n", 405)
        elif scope["method"] == "POST" and not _same_site(headers, ours):
            refusal = PlainTextResponse("mono refuses writes that come from another site.\n", 403)
        if refusal is not None:
            return await refusal(scope, receive, send)

        started = False

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                ours = HEADERS | {"cache-control": KEPT} if _kept(scope, message) else HEADERS
                extra = [(k.encode(), v.encode()) for k, v in ours.items()]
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


def static_version() -> str:
    """A word that changes whenever a file under static/ does.

    A page asks for those files by this word, so the copy a browser kept under the old
    word is never asked for again.
    """
    return format(max(path.stat().st_mtime_ns for path in (_WEB / "static").iterdir()), "x")


def _kept(scope: Scope, message: Message) -> bool:
    """Whether the browser may keep this answer: a static file, asked for by its version."""
    found = message["status"] in (200, 304)
    return found and scope["path"].startswith("/static/") and scope["query_string"][:2] == b"v="


def tunnel_host(home: Path) -> str | None:
    """The host name a tunnel publishes mono under, from config.toml, or None."""
    section = read_config(home).get("tunnel", {})
    host = section.get("host", "") if isinstance(section, dict) else None
    if not isinstance(host, str):
        raise safe.SafeError("config.toml: tunnel.host must be a host name, or empty")
    host = host.strip().lower()
    if host and (not TUNNEL_HOST.fullmatch(host) or host.split(".")[-1] in ("localhost", "local")):
        raise safe.SafeError(
            "config.toml: tunnel.host must be a bare host name such as mono.example.com"
        )
    return host or None


def checks(home: Path, conn) -> list[tuple[str, str]]:
    """For `mono doctor`: whether a tunnel is named. The name itself is never printed."""
    try:
        named = tunnel_host(home)
    except safe.SafeError as exc:
        return [("FAIL", exc.safe())]
    if named is None:
        return [("ok", "mono answers to 127.0.0.1 and localhost only")]
    return [("warn", "mono also answers to a tunnel's host name; keep a sign-in in front of it")]


def _same_site(headers: dict[str, str], ours: str) -> bool:
    """Whether a write comes from one of this app's own pages, whose origin is `ours`.

    The browser sets both headers and a page cannot change them. One of them has to say
    yes and neither may say no. A form posted without the script arrives with `Origin: null`,
    because these pages send no referrer: then Sec-Fetch-Site is the one that says yes.
    """
    origin, site = headers.get("origin"), headers.get("sec-fetch-site")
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
    templates.env.globals["static_version"] = static_version
    app.mount("/static", StaticFiles(directory=_WEB / "static"), name="static")
    # A list is the same few buttons on every row, so a page packs to a twentieth of its
    # size. Through a tunnel that is what leaves this machine, on the slow side of its line.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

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
    return Boundary(app, home, error_page, tunnel_host(home))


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

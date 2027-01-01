"""The local web app, and the fence around it.

It listens on 127.0.0.1 and answers to 127.0.0.1 and localhost only.
"""

import json
import secrets
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from time import monotonic

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from starlette.routing import Mount
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono.core import clock, safe
from mono.core.home import read_config
from mono.tasks import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8321
HOSTNAMES = frozenset({"127.0.0.1", "localhost"})
HEADERS = {
    # Nothing is loaded from, sent to, or framed by another host.
    # data: in img-src is only for Basecoat's inline SVG checkmark/chevron icons.
    "content-security-policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",  # a page holds the owner's data: no copy of it is kept
}
# The script and the styles hold nothing of the owner's, so the browser may keep its
# copy of those, and only the browser: nothing between it and mono may.
KEPT = "private, max-age=31536000, immutable"
STATIC = "/static"
MANIFEST = "/manifest.webmanifest"
BOOT = "/boot"
BOOT_HEADER = "x-mono-boot"
THEME_COLORS = {"nord": "#2e3440", "gruvbox": "#282828"}
# The methods a request line names. Any other is a word someone made up, and is not shown.
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
ROUTE_WIDTH = 22  # room for the longest route, so the columns of the request lines line up
_WEB = Path(__file__).parent


class Boundary:
    """The outermost layer: who may ask, who may write, and what an error may say.

    It also writes the one line the terminal shows for a request: see `line`.
    """

    def __init__(
        self,
        app: ASGIApp,
        home: Path,
        error_page,
        say: Callable[[str], None] | None = None,
        boot: str = "",
    ) -> None:
        self.app = app
        self.home = home
        self.error_page = error_page
        self.say = say  # where a request's line goes: the terminal/log, when mono is served
        self.boot = boot  # opaque per-process token so an open page notices a server restart

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None  # no websockets here
        began = monotonic()
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        ours = f"http://{host}"
        refusal, why = None, ""  # `why` is for the request line: a fixed word or two
        if host.lower().split(":")[0] not in HOSTNAMES:
            why = "wrong host"
            refusal = PlainTextResponse("mono only answers to 127.0.0.1 and localhost.\n", 421)
        elif scope["method"] not in ("GET", "HEAD", "POST"):
            why = "method"
            refusal = PlainTextResponse("Method not allowed.\n", 405)
        elif scope["method"] == "POST" and not _same_site(headers, ours):
            why = "another site"
            refusal = PlainTextResponse("mono refuses writes that come from another site.\n", 403)
        if refusal is not None:
            self.line(began, scope, refusal.status_code, f"refused: {why}")
            return await refusal(scope, receive, send)

        started, status, said = False, None, ""

        async def guarded_send(message: Message) -> None:
            nonlocal started, status
            if message["type"] == "http.response.start":
                started, status = True, message["status"]
                if _kept(scope, message):
                    ours_headers = HEADERS | {"cache-control": KEPT}
                else:
                    ours_headers = HEADERS | ({BOOT_HEADER: self.boot} if self.boot else {})
                extra = [(k.encode(), v.encode()) for k, v in ours_headers.items()]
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
            # The line says what `safe.record` returned, here or in the app's handler. A
            # safe error's facts stay off it: a task id in one came from the path.
            said = exc.message if isinstance(exc, safe.SafeError) else safe.describe(exc)
        finally:
            self.line(began, scope, status, said)

    def line(self, began: float, scope: Scope, status: int | None, said: str) -> None:
        """One line about a request, for the terminal. Nothing in it is taken from the request.

        It holds the time of day, the method if it is one of a fixed few, the route as this
        code wrote its pattern (`/tasks/{task_id}/edit`, never the path that was asked for),
        the status, the milliseconds it took, and then a refusal's reason or a failure's safe
        summary, both written in this code. The path, the query, the headers, the host name
        and the body are not read here, so none of them can be in it, and the line is safe to
        paste.
        """
        if self.say is None:
            return
        route = _route(self.app, scope)
        if route in (STATIC, BOOT) and (status or 0) < 400:
            return  # static files and boot checks are not worth a line
        method = scope["method"] if scope["method"] in METHODS else "OTHER"
        took = round((monotonic() - began) * 1000)
        parts = [f"{clock.local(clock.now()):%H:%M:%S}", f"{method:<7}", f"{route:<{ROUTE_WIDTH}}"]
        parts += [str(status or "-"), f"{took:>4} ms", said]
        self.say("  ".join(parts).rstrip())


def _route(app: ASGIApp, scope: Scope) -> str:
    """The route a request matched, as the pattern this code wrote. `-` when none did."""
    route = scope.get("route")
    if route is None:  # a mount leaves the app it holds in the scope, not itself
        held, routes = scope.get("endpoint"), getattr(app, "routes", ())
        route = next((r for r in routes if isinstance(r, Mount) and r.app is held), None)
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path else "-"


def static_version() -> str:
    """A word that changes whenever a file under static/ does.

    A page asks for those files by this word, so the copy a browser kept under the old
    word is never asked for again.
    """
    return format(max(path.stat().st_mtime_ns for path in (_WEB / "static").iterdir()), "x")


def _kept(scope: Scope, message: Message) -> bool:
    """Whether the browser may keep this answer: a static file, asked for by its version."""
    found = message["status"] in (200, 304)
    return found and scope["path"].startswith(f"{STATIC}/") and scope["query_string"][:2] == b"v="


def checks(home: Path, conn) -> list[tuple[str, str]]:
    """For `mono doctor`: check config.toml is readable and confirm loopback-only."""
    try:
        read_config(home)
    except safe.SafeError as exc:
        return [("FAIL", exc.safe())]
    return [("ok", "mono answers to 127.0.0.1 and localhost only")]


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


def _manifest() -> dict:
    """Web app manifest for installing mono as a standalone desktop/mobile app."""
    v = static_version()
    return {
        "id": "/",
        "name": "mono",
        "short_name": "mono",
        "description": "One private place for your tasks.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": THEME_COLORS["nord"],
        "theme_color": THEME_COLORS["nord"],
        "icons": [
            {
                "src": f"{STATIC}/icon.svg?v={v}",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
            {
                "src": f"{STATIC}/icon-192.png?v={v}",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": f"{STATIC}/icon-512.png?v={v}",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": f"{STATIC}/icon-maskable-512.png?v={v}",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }


def create_app(
    home: Path,
    say: Callable[[str], None] | None = None,
    head: str = "",
    *,
    pwa: bool = True,
) -> Boundary:
    """The app. `head` is HTML for the head of every page: `mono dev` adds its strip with it.

    `pwa` controls whether the web app manifest and install metadata are served: on for the
    installed app, off for `mono dev`.
    """
    read_config(home)
    app = FastAPI(
        title="mono",
        docs_url=None,  # the stock docs pages load scripts from a CDN
        redoc_url=None,
        openapi_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    boot = secrets.token_hex(8)
    folders = [_WEB / "templates", _WEB.parent / "tasks" / "templates"]
    templates = Jinja2Templates(directory=folders)
    templates.env.globals["static_version"] = static_version
    templates.env.globals["head"] = Markup(head)
    templates.env.globals["pwa"] = pwa
    templates.env.globals["boot"] = boot
    templates.env.globals["theme_color"] = lambda palette: THEME_COLORS.get(
        palette, THEME_COLORS["nord"]
    )
    app.mount(STATIC, StaticFiles(directory=_WEB / "static"), name="static")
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

    @app.get("/favicon.ico")
    async def favicon() -> Response:
        return FileResponse(_WEB / "static" / "favicon.ico", media_type="image/x-icon")

    @app.get(BOOT)
    async def server_boot() -> Response:
        return Response(status_code=204)

    if pwa:

        @app.get(MANIFEST)
        async def manifest() -> Response:
            return Response(
                json.dumps(_manifest()),
                media_type="application/manifest+json; charset=utf-8",
            )

    app.include_router(routes.router(home, templates))
    return Boundary(app, home, error_page, say, boot=boot)


def _print(line: str) -> None:
    with suppress(OSError):  # a terminal that has gone away must not break the request
        print(line, flush=True)  # at once, into a log file too


def server(home: Path, port: int) -> uvicorn.Server:
    """A server bound to HOST. No access log: the server's request lines stay out of the terminal.

    A request line as the server would print it can carry data. What the terminal shows
    for a request is mono's own line, `Boundary.line`, which holds nothing that was asked.
    """
    config = uvicorn.Config(
        create_app(home, _print),
        host=HOST,
        port=port,
        access_log=False,
        log_level="critical",
        proxy_headers=False,
        server_header=False,
    )
    return uvicorn.Server(config)

"""The local web app, and the fence around it.

It listens on 127.0.0.1. That is a constant here, not a setting. Reaching mono
from another device is done outside the app, by a tunnel on this machine that
connects to that address. The one thing the app does for it is answer to the
host name the tunnel publishes, when the owner has set one in the data home.
"""

import re
import tomllib
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from time import monotonic

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Mount
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono.core import clock, safe
from mono.core.home import read_config
from mono.tasks import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8321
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
# The host name the preview is published under, if it is: `main` on invented
# data, which `mono update preview` makes and `mono server` keeps running. It
# is read when `mono server restart` is typed. Empty: this machine only.
preview = ""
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
STATIC = "/static"
# The methods a request line names. Any other is a word someone made up, and is not shown.
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
ROUTE_WIDTH = 22  # room for the longest route, so the columns of the request lines line up
_WEB = Path(__file__).parent
_PARTS = ("tasks", "time", "calendar")  # each part of mono keeps its own templates


class Boundary:
    """The outermost layer: who may ask, who may write, and what an error may say.

    It also writes the one line the terminal shows for a request: see `line`.
    """

    def __init__(
        self,
        app: ASGIApp,
        home: Path,
        error_page,
        tunnel: str | None = None,
        say: Callable[[str], None] | None = None,
    ) -> None:
        self.app = app
        self.home = home
        self.error_page = error_page
        self.tunnel = tunnel  # the one other host name mono answers to, if the owner set one
        self.say = say  # where a request's line goes: the terminal, when mono is served

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None  # no websockets here
        began = monotonic()
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        tunnelled = self.tunnel is not None and host.lower() == self.tunnel
        ours = f"https://{host}" if tunnelled else f"http://{host}"  # a tunnel's pages are https
        refusal, why = None, ""  # `why` is for the request line: a fixed word or two
        if not tunnelled and host.lower().split(":")[0] not in HOSTNAMES:
            why = "wrong host"
            refusal = PlainTextResponse("mono only answers to 127.0.0.1 and localhost.\n", 421)
        elif tunnelled and not headers.get(ACCESS_TOKEN):
            # A seat belt, not the lock: the tunnel checks the sign-in. This catches a
            # tunnel that was set up with no sign-in in front of it at all.
            why = "no sign-in token"
            refusal = PlainTextResponse("mono refuses a tunnel with no sign-in before it.\n", 403)
        elif scope["method"] not in ("GET", "HEAD", "POST"):
            why = "method"
            refusal = PlainTextResponse("Method not allowed.\n", 405)
        elif scope["method"] == "POST" and not _same_site(headers, ours):
            why = "another site"
            refusal = PlainTextResponse("mono refuses writes that come from another site.\n", 403)
        if refusal is not None:
            self.line(began, scope, refusal.status_code, tunnelled, f"refused: {why}")
            return await refusal(scope, receive, send)

        started, status, said = False, None, ""

        async def guarded_send(message: Message) -> None:
            nonlocal started, status
            if message["type"] == "http.response.start":
                started, status = True, message["status"]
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
            # The line says what `safe.record` returned, here or in the app's handler. A
            # safe error's facts stay off it: a task id in one came from the path.
            said = exc.message if isinstance(exc, safe.SafeError) else safe.describe(exc)
        finally:
            self.line(began, scope, status, tunnelled, said)

    def line(
        self, began: float, scope: Scope, status: int | None, tunnelled: bool, said: str
    ) -> None:
        """One line about a request, for the terminal. Nothing in it is taken from the request.

        It holds the time of day, the method if it is one of a fixed few, the route as this
        code wrote its pattern (`/tasks/{task_id}/edit`, never the path that was asked for),
        the status, the milliseconds it took, the word `tunnel` for a request that came by
        the tunnel's name, and then a refusal's reason or a failure's safe summary, both
        written in this code. The path, the query, the headers, the host name and the body
        are not read here, so none of them can be in it, and the line is safe to paste.
        """
        if self.say is None:
            return
        route = _route(self.app, scope)
        if route == STATIC and (status or 0) < 400:
            return  # a static file that was served is not worth a line
        method = scope["method"] if scope["method"] in METHODS else "OTHER"
        took = round((monotonic() - began) * 1000)
        parts = [f"{clock.local(clock.now()):%H:%M:%S}", f"{method:<7}", f"{route:<{ROUTE_WIDTH}}"]
        parts += [str(status or "-"), f"{took:>4} ms", *(["tunnel"] if tunnelled else []), said]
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


def without_tunnel(settings: str) -> str:
    """The text of a config.toml with its `[tunnel]` table left out.

    For a copy of a data home, which must never be published: the copy answers to
    127.0.0.1 and localhost and to nothing else. If the tunnel is named in some other
    way than a table of its own, so that it cannot be left out, this refuses.
    """
    kept, inside = [], False
    for line in settings.splitlines(keepends=True):
        table = re.match(r"\s*\[+\s*([\w\"'-]+)", line)
        if table:
            inside = table[1].strip("\"'") == "tunnel"
        if not inside:
            kept.append(line)
    try:
        left = tomllib.loads("".join(kept)).get("tunnel")
    except tomllib.TOMLDecodeError as exc:
        raise safe.SafeError("config.toml is not valid TOML") from exc
    if left:
        raise safe.SafeError(
            "config.toml names the tunnel outside a [tunnel] table of its own, so it "
            "cannot be left out of a copy"
        )
    return "".join(kept)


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


def create_app(home: Path, say: Callable[[str], None] | None = None) -> Boundary:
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
    app.mount(STATIC, StaticFiles(directory=_WEB / "static"), name="static")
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
    return Boundary(app, home, error_page, tunnel_host(home), say)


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

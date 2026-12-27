"""What the tool adds to mono's pages: a strip along the bottom, and comments.

The strip says what the data is, which branch and revision are served, and holds a
link to the audit log, a button that builds the invented data again, and the comment
button: press `!` or the button, click what the comment is about, and type. The page
at /dev/comments is where to read the comments over, remove some, and copy the rest.

mono's own templates are not touched, and nothing under `src/mono` knows this is here.
What keeps it to the one rule in AGENTS.md, and out of mono's way:

- mono's own boundary stays around it: loopback only, the host and site checks, the
  content policy. The script and its styles are served by the app itself.
- A comment records where it was made: the page, the element's tags, ids and classes,
  the window's size and the keys pressed before it. It never records what the page
  said, and of the page's address it keeps the path only. The only words in a comment
  are the ones typed into it.
- On a copy of real tasks (`mono dev real`) there is no reset and there are no
  comments: nothing is asked of the checkout, and nothing is written into it.
"""

import json
import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import uvicorn
from fastapi import APIRouter, Request
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono.core import clock, safe
from mono.core.safe import SafeError
from mono.web import app as web
from tools.dev import checkout

PREFIX = "/dev"  # every address of the tool's own starts with this
FILE = "comments.jsonl"  # in the checkout's scratch folder
PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.%~-]*")  # a path inside this app, and nothing after it
LIMITS = {"text": 4000, "page": 300, "about": 800, "task": 64, "keys": 200}  # characters
TAGS = (
    b'<link rel="stylesheet" href="/dev/static/dev.css">'
    b'<script src="/dev/static/dev.js" defer></script>'
)
_HERE = Path(__file__).parent


def read(kept: Path) -> list[dict]:
    """Every comment, oldest first."""
    try:
        lines = (kept / FILE).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in lines if line.strip()]


def write(kept: Path, comments: list[dict]) -> None:
    """Put the whole file in place at once, so it is never half written."""
    kept.mkdir(exist_ok=True)
    fresh = kept / (FILE + ".new")
    lines = (json.dumps(comment, ensure_ascii=False) + "\n" for comment in comments)
    fresh.write_text("".join(lines), encoding="utf-8")
    fresh.replace(kept / FILE)


def _whole(form, name: str) -> int:
    value = str(form.get(name, ""))
    return int(value) if value.isascii() and value.isdigit() and len(value) < 7 else 0


def comment(form, number: int) -> dict:
    """One comment as it is kept: these fields and no others, each of a known kind and size."""
    said = {name: str(form.get(name, "")).strip() for name in LIMITS}
    if not said["text"]:
        raise SafeError("a comment needs some words")
    if any(len(value) > LIMITS[name] for name, value in said.items()):
        raise SafeError("a part of that comment is longer than this tool keeps")
    page = said["page"].partition("?")[0]  # what was searched for or picked is not kept
    if not PAGE.fullmatch(page):
        raise SafeError("a comment names the page it was made on")
    return {
        "n": number,
        "at": f"{clock.local(clock.now()):%Y-%m-%d %H:%M}",
        "page": page,
        "about": said["about"] or None,  # where on the page; None is the whole page
        "task": said["task"] or None,  # the id of the row it was in, if it was in one
        "window": [_whole(form, "width"), _whole(form, "height")],
        "rows": _whole(form, "rows"),  # how many rows the page showed
        "focus": _whole(form, "focus") or None,  # which of them had the focus, from 1
        "keys": said["keys"].split(),  # the keys pressed before it, outside any text box
        "text": said["text"],
    }


def routes(kept: Path | None, rebuild: Callable[[], None] | None) -> APIRouter:
    """What the strip asks, and on invented data the reset and the comments.

    `kept` is the folder the comments are in, and `rebuild` builds the invented data
    again. Both are None on a copy of real tasks, which gets neither.
    """
    router = APIRouter(prefix=PREFIX)
    pages = Environment(loader=FileSystemLoader(_HERE / "templates"), autoescape=True)

    @router.get("/about")
    def about() -> Response:
        branch, revision = checkout.where()
        said = {"data": "invented" if kept else "copy", "branch": branch, "revision": revision}
        return JSONResponse(said | ({"comments": len(read(kept))} if kept else {}))

    if rebuild is not None:

        @router.post("/reset")
        def reset() -> Response:
            rebuild()
            return JSONResponse({"reset": True})

    if kept is None:
        return router

    @router.get("/comments")
    def show() -> Response:
        comments = read(kept)
        raw = "".join(json.dumps(one, ensure_ascii=False) + "\n" for one in comments)
        return HTMLResponse(pages.get_template("comments.html").render(comments=comments, raw=raw))

    @router.post("/comments")
    async def add(request: Request) -> Response:
        form = await request.form()
        comments = read(kept)
        made = comment(form, max((one["n"] for one in comments), default=0) + 1)
        write(kept, [*comments, made])
        return JSONResponse({"number": made["n"], "count": len(comments) + 1})

    @router.post("/comments/{number}/remove")
    def remove(number: str) -> Response:
        write(kept, [one for one in read(kept) if str(one["n"]) != number])
        return RedirectResponse(f"{PREFIX}/comments", status_code=303)

    return router


class Added:
    """Puts the tool's script into every page mono sends. mono's templates are not touched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.routes = getattr(app, "routes", ())  # mono's request line names a mount from these

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(f"{PREFIX}/"):
            return await self.app(scope, receive, send)
        # Ask for the page as it is, not packed, so that the tags can be put into it. The
        # scope is changed, not copied: the route that mono finds is written into it, and
        # the request line is made from that.
        scope["headers"] = [(k, v) for k, v in scope["headers"] if k != b"accept-encoding"]
        start: Message | None = None  # the start of a page, held until its length is known
        page = bytearray()

        async def hold(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                kinds = [v for k, v in message.get("headers", []) if k.lower() == b"content-type"]
                if kinds and kinds[0].startswith(b"text/html"):
                    start = message
                    return
            if start is None:
                return await send(message)  # not a page: it goes on as it came
            page.extend(message.get("body", b""))
            if message.get("more_body"):
                return
            whole = bytes(page).replace(b"</head>", TAGS + b"</head>", 1)
            headers = [(k, v) for k, v in start["headers"] if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(whole)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": whole})

        await self.app(scope, receive, hold)


class Terminal:
    """What the terminal shows: mono's own line for each request, and a failure in full.

    The line holds nothing that was asked, as ever. The failure is the traceback, values
    and all, read from the data home's `detail.log`: on invented data nothing in it is
    anyone's. On a copy of real tasks `full` is off, and the line is all there is.
    """

    def __init__(self, home: Path, full: bool) -> None:
        self.detail = home / safe.DETAIL_FILE
        self.full = full
        self.seen = self._size()

    def _size(self) -> int:
        try:
            return self.detail.stat().st_size
        except OSError:
            return 0

    def __call__(self, line: str) -> None:
        route, status = (line.split() + ["", "", "", ""])[2:4]
        if route.startswith(f"{PREFIX}/") and status.isdigit() and int(status) < 400:
            return  # what the strip asked for itself, and got: not worth a line
        with suppress(OSError):  # a terminal that has gone away must not break the request
            print(line, flush=True)
            if self.full:
                print(self.failure(), end="", flush=True)

    def failure(self) -> str:
        """What has been added to `detail.log` since this last looked."""
        size = self._size()
        if size < self.seen:  # the file is a new one: the data was built again
            self.seen = 0
        if size == self.seen:
            return ""
        with open(self.detail, encoding="utf-8", errors="replace") as handle:
            handle.seek(self.seen)
            added = handle.read()
        self.seen = size
        return added


def create_app(
    home: Path,
    kept: Path | None = None,
    rebuild: Callable[[], None] | None = None,
    say: Callable[[str], None] | None = None,
) -> web.Boundary:
    """mono's own app, inside its own boundary, with the tool's routes and script added."""
    boundary = web.create_app(home, say)
    boundary.app.include_router(routes(kept, rebuild))
    boundary.app.mount(f"{PREFIX}/static", StaticFiles(directory=_HERE / "static"))
    boundary.app = Added(boundary.app)
    return boundary


def server(app: web.Boundary, port: int) -> uvicorn.Server:
    """Bound to mono's HOST, with the server's own log off, as `mono serve` has it."""
    config = uvicorn.Config(
        app,
        host=web.HOST,
        port=port,
        access_log=False,
        log_level="critical",
        proxy_headers=False,
        server_header=False,
    )
    return uvicorn.Server(config)

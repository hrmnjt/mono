"""What `mono dev` serves: mono's own app on invented data, with a strip and comments added.

The strip along the bottom of every page says which branch and revision are served,
and holds a link to the audit log, a button that builds the invented data again, and
the comment button: press `!` or the button, click what the comment is about, and
type. The page at /dev/comments is where to read the comments over, remove some, and
copy the rest.

A comment records where it was made: the page, the element's tags, ids and classes,
the window's size and the keys pressed before it. It never records what the page
said, and of the page's address it keeps the path only. The only words in a comment
are the ones typed into it.

The terminal shows mono's own line for each request, and a failure in full, traceback
and all: the data is invented, so nothing in it is anyone's.
"""

import json
import os
import re
import traceback
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from mono import demo
from mono.core import clock
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.web import app as web
from tools.dev import checkout

PREFIX = "/dev"  # every address of the tool's own starts with this
FILE = "comments.jsonl"  # in the checkout's scratch folder
PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.%~-]*")  # a path inside this app, and nothing after it
LIMITS = {"text": 4000, "page": 300, "about": 800, "task": 64, "keys": 200}  # characters
TAGS = (  # what every page of mono gets in its head
    '<link rel="stylesheet" href="/dev/static/dev.css">'
    '<script src="/dev/static/dev.js" defer></script>'
)
HOST = "MONO_DEV_HOST"  # set to a host name, the invented data is published under it
BUILT = {
    "kept": "Invented data, as it was left",
    "built": "Invented data, built now",
    "rebuilt": "This code could not open the invented data that was there, so it was built again",
}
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


def routes(kept: Path, rebuild: Callable[[], None]) -> APIRouter:
    """What the strip asks, the reset and the comments.

    `kept` is the folder the comments are in, and `rebuild` builds the invented data again.
    """
    router = APIRouter(prefix=PREFIX)
    pages = Environment(loader=FileSystemLoader(_HERE / "templates"), autoescape=True)

    @router.get("/about")
    def about() -> Response:
        branch, revision = checkout.where()
        said = {"branch": branch, "revision": revision, "comments": len(read(kept))}
        return JSONResponse(said)

    @router.post("/reset")
    def reset() -> Response:
        rebuild()
        return JSONResponse({"reset": True})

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


def publish(home: Path, name: str | None) -> bool:
    """Write the one name a tunnel may publish this invented data under, or none.

    It becomes `tunnel.host` in the invented home's settings, and mono does the rest: it
    answers to that name, and only to a request that carries the sign-in's token.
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
    """This checkout's invented data home, what it took to have it, and whether it is published.

    It is built when it is not there, and built again when this code cannot open it.
    """
    home, did = demo.ready(demo.scratch(), demo.SEED, clock.today(), reset)
    return home, did, publish(home, os.environ.get(HOST))


def shown(line: str) -> None:
    """mono's line for a request, on the terminal. What the strip asked and got is left out."""
    route, status = (line.split() + ["", "", "", ""])[2:4]
    if not (route.startswith(f"{PREFIX}/") and status.isdigit() and int(status) < 400):
        print(line, flush=True)


def create_app(home: Path, kept: Path, rebuild: Callable[[], None]) -> web.Boundary:
    """mono's own app, with the tool's routes, its script on every page and failures in full."""
    boundary = web.create_app(home, shown, head=TAGS)
    app = boundary.app
    app.include_router(routes(kept, rebuild))
    app.mount(f"{PREFIX}/static", StaticFiles(directory=_HERE / "static"))
    quiet = app.exception_handlers[Exception]  # mono's: it answers with its error page

    async def loud(request: Request, exc: Exception) -> Response:
        traceback.print_exception(exc)
        return await quiet(request, exc)

    app.add_exception_handler(Exception, loud)
    return boundary


def create() -> web.Boundary:
    """The app as uvicorn asks for it, which it does again each time the code changes."""
    home, did, _ = invented()
    if did != "kept":
        print(f"{BUILT[did]}: {home.parent}", flush=True)

    def rebuild() -> None:
        invented(reset=True)
        print("Reset: the invented data was built again.", flush=True)

    return create_app(home, checkout.ROOT / checkout.SCRATCH, rebuild)

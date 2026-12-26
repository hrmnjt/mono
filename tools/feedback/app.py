"""Comments on mono's pages, for working on how it looks and feels.

A development tool, and no part of mono: nothing under `src/mono` knows it is here.

    uv run python -m tools.feedback [DIR]

DIR is a new or empty folder outside every repository. Without it the tool makes a new
folder under /tmp each time it starts, and says which. It builds mono's invented demo
there, imports its tasks, and serves mono on it with one thing added to every page:
press `!`, or the button in the corner, click what the comment is about, and type.
Comments are kept in DIR/feedback/comments.jsonl. The page at /feedback/comments is
where to read them over, remove some, and copy the rest. Name the same DIR again to
carry on with a demo and its comments.

What keeps this inside mono's rules (see AGENTS.md):

- It only ever serves a demo it built itself. It takes no data home and does not read
  MONO_HOME, so a comment is never made on anything real.
- mono's own boundary stays around it: loopback only, the host and site checks, the
  content policy. The script and its styles are served by the app itself.
- A comment records where it was made: the page, the element's tags, ids and classes,
  the window's size and the keys pressed before it. It never records what the page
  said. The only words in a comment are the ones typed into it.
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

import uvicorn
from fastapi import APIRouter, Request
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mono import cli, demo
from mono.core import clock, db, safe
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import importer
from mono.web import app as web

PORT = 8322  # beside mono's own 8321, so both can run at once
TEMP = Path("/tmp")  # where a demo goes when no folder is named: the machine clears it in time
PREFIX = "mono-feedback-"  # what such a folder's name starts with; the rest is random
FOLDER = "feedback"  # in the demo's folder: the comments, and the sign that this tool made it
ABOUT = "about.txt"
ABOUT_TEXT = (
    "This folder was made by mono's feedback tool (tools/feedback in mono's repository).\n"
    "The data home, notes and calendar beside it are invented. Nothing here is real.\n"
    "comments.jsonl holds the comments made on mono's pages, one a line.\n"
)
FILE = "comments.jsonl"
PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_?=&.%~-]*")  # an address inside this app, and no other
LIMITS = {"text": 4000, "page": 300, "about": 800, "task": 64, "keys": 200}  # characters
TAGS = (
    b'<link rel="stylesheet" href="/feedback/static/feedback.css">'
    b'<script src="/feedback/static/feedback.js" defer></script>'
)
_HERE = Path(__file__).parent


def prepare(target: Path, seed: int) -> tuple[Path, Path, bool]:
    """The demo to comment on: its data home, the folder for comments, and whether it is new.

    A new or empty folder gets mono's invented demo, with its tasks imported. A folder this
    tool made before is taken up as it was left. Anything else is refused, so this never
    runs on a data home that someone uses.
    """
    target = target.expanduser().resolve()
    if homes.in_git_work_tree(target):
        raise SafeError("the demo does not go inside a git work tree; use a temp folder")
    kept = target / FOLDER
    if (kept / ABOUT).is_file():
        return homes.require(target / "home"), kept, False
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise SafeError("this tool did not make that folder; give it a new or empty one")
    home, _ = demo.build(target, seed, clock.today())
    with db.session(home) as conn:
        importer.apply(conn, importer.plan(conn, importer.settings(home)))
    kept.mkdir(mode=0o700)
    (kept / ABOUT).write_text(ABOUT_TEXT, encoding="utf-8")
    return home, kept, True


def read(kept: Path) -> list[dict]:
    """Every comment, oldest first."""
    try:
        lines = (kept / FILE).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in lines if line.strip()]


def write(kept: Path, comments: list[dict]) -> None:
    """Put the whole file in place at once, so it is never half written."""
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
    if not PAGE.fullmatch(said["page"]):
        raise SafeError("a comment names the page it was made on")
    return {
        "n": number,
        "at": f"{clock.local(clock.now()):%Y-%m-%d %H:%M}",
        "page": said["page"],
        "about": said["about"] or None,  # where on the page; None is the whole page
        "task": said["task"] or None,  # the id of the row it was in, if it was in one
        "window": [_whole(form, "width"), _whole(form, "height")],
        "rows": _whole(form, "rows"),  # how many rows the page showed
        "focus": _whole(form, "focus") or None,  # which of them had the focus, from 1
        "keys": said["keys"].split(),  # the keys pressed before it, outside any text box
        "text": said["text"],
    }


def routes(kept: Path) -> APIRouter:
    """Taking a comment, counting them, and the page that shows them all."""
    router = APIRouter(prefix="/feedback")
    pages = Environment(loader=FileSystemLoader(_HERE / "templates"), autoescape=True)

    @router.get("/comments")
    def show() -> Response:
        comments = read(kept)
        raw = "".join(json.dumps(one, ensure_ascii=False) + "\n" for one in comments)
        return HTMLResponse(pages.get_template("comments.html").render(comments=comments, raw=raw))

    @router.get("/count")
    def count() -> Response:
        return JSONResponse({"count": len(read(kept))})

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
        return RedirectResponse("/feedback/comments", status_code=303)

    return router


class Added:
    """Puts the comment script into every page mono sends. mono's templates are not touched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/feedback/"):
            return await self.app(scope, receive, send)
        # Ask for the page as it is, not packed, so that the tags can be put into it.
        asked = [(name, value) for name, value in scope["headers"] if name != b"accept-encoding"]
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

        await self.app({**scope, "headers": asked}, receive, hold)


def create_app(home: Path, kept: Path) -> web.Boundary:
    """mono's own app, inside its own boundary, with the comment routes and script added."""
    boundary = web.create_app(home)
    boundary.app.include_router(routes(kept))
    boundary.app.mount("/feedback/static", StaticFiles(directory=_HERE / "static"))
    boundary.app = Added(boundary.app)
    return boundary


def server(home: Path, kept: Path, port: int) -> uvicorn.Server:
    """Bound to mono's HOST, and as quiet as `mono serve`: no request line is ever printed."""
    config = uvicorn.Config(
        create_app(home, kept),
        host=web.HOST,
        port=port,
        access_log=False,
        log_level="critical",
        proxy_headers=False,
        server_header=False,
    )
    return uvicorn.Server(config)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # whatever this makes is for its owner alone, as with mono
    parser = cli._Parser(
        prog="python -m tools.feedback",
        description="serve mono on an invented demo, with comments switched on",
    )
    parser.add_argument(
        "dir",
        metavar="DIR",
        nargs="?",
        help="a new or empty folder outside any repository, or one this tool made before; "
        "without it, a new folder under /tmp",
    )
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--seed", type=int, default=1, help="for a new demo: which invented data")
    args = parser.parse_args(argv)
    home = None
    try:
        # With no folder named, a new one each time, under a name no other has.
        named = Path(args.dir) if args.dir else Path(tempfile.mkdtemp(prefix=PREFIX, dir=TEMP))
        home, kept, new = prepare(named, args.seed)
        with db.session(home):  # brought up to date now: a failure shows here
            pass
        site = f"http://{web.HOST}:{args.port}"
        folder = kept.parent
        print(f"Made an invented demo to comment on, in {folder}" if new else "Took up the demo.")
        print(f"mono, with comments switched on, is at {site}/ (Ctrl+C stops it)")
        print("On any page press ! or the button in the corner, click what the comment is about,")
        print("and type. Enter saves it.")
        print(f"Read them over at {site}/feedback/comments")
        print(f"They are kept in {kept / FILE}")
        if not args.dir:
            print("To carry on with this demo and its comments after it is stopped:")
            print(f"  uv run python -m tools.feedback {folder}")
        sys.stdout.flush()
        try:
            server(home, kept, args.port).run()
        except SystemExit as exc:
            raise SafeError("the server could not start; is that port already in use?") from exc
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"feedback: {safe.record(home, 'feedback', exc)}", file=sys.stderr)
        return 2 if isinstance(exc, SafeError) else 1
    return 0

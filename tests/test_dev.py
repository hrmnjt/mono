"""The development tool: this checkout served on invented data, with a strip on every page.

It is under tools/, and no part of mono. These tests hold it to mono's rules all the
same: invented data only, mono's own boundary around it, nothing loaded from another
host, and a comment that keeps only what it is meant to keep. The one time it serves
real tasks it is given a copy, and then it writes nothing and prints no value.
"""

import ast
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from mono import demo as generator
from mono.core import db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import routes as task_routes
from mono.tasks import store
from mono.web import app as web
from tests.conftest import TODAY, Client
from tests.test_boundary import NETWORK_CLIENTS, REPO, SRC
from tests.test_lists import make
from tools.dev import app as dev
from tools.dev import check, checkout, serve
from tools.dev import run as keeper

TOOL = Path(dev.__file__).parent
ABOUT = 'main > section > ol.rows > li.row.focus > form.actions > button[value="done"]'
SENT = {
    "text": "Ten buttons on a row is a lot to read",
    "page": "/today",
    "about": ABOUT,
    "task": "0b7c2a52-5d0c-4f6e-9a57-3c1f2f9d8e11",
    "width": "1280",
    "height": "800",
    "rows": "9",
    "focus": "2",
    "keys": "j j d",
}
PAGE = b"<html><head><title>t</title></head><body></body></html>"
TOKEN = {web.ACCESS_TOKEN: "a-token"}
# What only the part that keeps the server running may import, and what for.
ALLOWED = {
    "checkout.py": {"subprocess"},  # git, for the branch and the revision
    "run.py": {"subprocess", "socket"},  # the server as a program of its own; is a port free
    "check.py": {"subprocess"},  # the lint, the tests, sh and shellcheck
}


@pytest.fixture
def scratch(tmp_path, monkeypatch) -> Path:
    """Where the tool keeps its invented data, moved into this test's folder."""
    monkeypatch.setattr(generator, "scratch", lambda: tmp_path / "invented")
    monkeypatch.delenv(serve.HOST, raising=False)
    return tmp_path / "invented"


@pytest.fixture
def made(scratch, tmp_path) -> tuple[Path, Path]:
    """Invented data as the tool has it ready, and the folder its comments are kept in."""
    home, did, published = serve.invented()
    assert (did, published) == ("built", False)
    return home, tmp_path / "scratch"


@pytest.fixture
def client(made) -> Client:
    return Client(dev.create_app(*made, rebuild=lambda: serve.invented(reset=True)))


@pytest.fixture
def copy(demo, run, tmp_path) -> Path:
    """A copy of a data home, as `mono backup --to` makes it. The home is an invented one."""
    home, _ = demo
    assert run("tasks", "import", "--apply", home=home).code == 0
    assert run("backup", "--to", tmp_path / "copy", home=home).code == 0
    return tmp_path / "copy"


def open_tasks(home: Path) -> int:
    with db.session(home) as conn:
        return sum(len(found) for found in store.lists(conn, TODAY).values())


# --- mono as it is, with one thing added ---------------------------------------------


def test_every_page_of_mono_carries_the_tools_script(client):
    tags = dev.TAGS.decode()
    for url in ("/comb", "/today", "/closed", "/time", "/log"):
        page = client.get(url)
        assert page.status == 200
        assert page.text.count(tags + "</head>") == 1
        assert int(page.headers["content-length"]) == len(page.text.encode())
    assert "dev.js" not in client.get("/dev/comments").text  # no strip over the tool's own page


def test_the_script_goes_into_pages_only_and_a_page_is_asked_for_unpacked():
    asked = []

    async def inner(scope, receive, send):
        asked.append(dict(scope["headers"]))
        kind = b"text/html; charset=utf-8" if scope["path"] == "/page" else b"text/css"
        headers = [(b"content-type", kind), (b"content-length", str(len(PAGE)).encode())]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": PAGE[:20], "more_body": True})
        await send({"type": "http.response.body", "body": PAGE[20:]})

    client = Client(dev.Added(inner))
    page = client.get("/page", headers={"Accept-Encoding": "gzip"})
    assert page.text == PAGE.decode().replace("</head>", dev.TAGS.decode() + "</head>")
    assert int(page.headers["content-length"]) == len(page.text)
    assert b"accept-encoding" not in asked[-1]  # packed, the tags could not be put in
    other = client.get("/style", headers={"Accept-Encoding": "gzip"})
    assert other.text == PAGE.decode()
    assert int(other.headers["content-length"]) == len(PAGE)


def test_mono_itself_knows_nothing_of_the_tool(home):
    page = Client(web.create_app(home)).get("/today").text
    assert "/dev/" not in page and "invented" not in page
    for path in SRC.rglob("*.py"):
        assert not re.search(r"^\s*(?:from|import)\s+tools\b", path.read_text(), re.MULTILINE)


def test_monos_boundary_is_still_around_it(client, made):
    _, kept = made
    page = client.get("/dev/comments")
    assert page.status == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    for headers in (
        {"origin": "http://evil.example"},
        {"origin": None, "sec-fetch-site": "cross-site"},
        {"origin": "null", "sec-fetch-site": "cross-site"},
    ):
        assert client.post("/dev/comments", SENT, headers=headers).status == 403
        assert client.post("/dev/comments/1/remove", headers=headers).status == 403
        assert client.post("/dev/reset", headers=headers).status == 403
    elsewhere = Client(dev.create_app(*made), host="mono.example.com")
    assert elsewhere.get("/dev/comments").status == 421
    assert dev.read(kept) == []
    assert dev.server(dev.create_app(*made), port=0).config.host == web.HOST == "127.0.0.1"


def test_the_part_that_is_served_imports_no_network_client_and_messages_are_literal():
    raises, files = 0, sorted(TOOL.rglob("*.py"))
    assert set(ALLOWED) < {path.name for path in files}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for name in names:
                parts = name.split(".")
                prefixes = {".".join(parts[: i + 1]) for i in range(len(parts))}
                found = prefixes & NETWORK_CLIENTS - ALLOWED.get(path.name, set())
                assert not found, f"{path.name} imports {name}"
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                raises += 1
                for arg in node.exc.args:
                    ok = isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    assert ok, f"{path.name}:{node.lineno} builds its message at run time"
    assert raises >= 8  # the scan really did read the tool


def test_nothing_the_tool_serves_refers_to_another_host(client):
    files = [*TOOL.rglob("*.html"), *TOOL.rglob("*.css"), *TOOL.rglob("*.js")]
    assert len(files) >= 4
    for path in files:
        assert not re.search(r"(?:https?:|wss?:)?//[\w-]", path.read_text()), path.name
    for name in ("dev.js", "dev.css", "review.js"):
        assert client.get(f"/dev/static/{name}").status == 200


# --- the strip -----------------------------------------------------------------------


def test_the_strip_is_told_what_the_data_is_and_which_branch_and_revision(client, monkeypatch):
    monkeypatch.setattr(checkout, "where", lambda: ("feat/some/branch", "abc1234"))
    assert json.loads(client.get("/dev/about").text) == {
        "data": "invented",
        "branch": "feat/some/branch",
        "revision": "abc1234",
        "comments": 0,
    }
    client.post("/dev/comments", SENT)
    assert json.loads(client.get("/dev/about").text)["comments"] == 1
    script = (TOOL / "static" / "dev.js").read_text()
    for said in ('"invented data"', 'log.href = "/log"', '"Reset"', '" comment"'):
        assert said in script


def test_the_branch_and_revision_are_what_git_says_now(tmp_path):
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "mono test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "mono test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }

    def git(*args: str) -> str:
        asked = ["git", "-C", str(tmp_path), *args]
        return subprocess.run(asked, check=True, capture_output=True, text=True, env=env).stdout

    assert checkout.where(tmp_path) == ("", "")  # no repository: nothing is said, nothing fails
    git("init", "--quiet", "--initial-branch=feat/some/branch")
    git("commit", "--quiet", "--allow-empty", "--message", "a first commit")
    revision = git("rev-parse", "--short", "HEAD").strip()
    assert checkout.where(tmp_path) == ("feat/some/branch", revision)
    git("switch", "--quiet", "--detach")
    assert checkout.where(tmp_path) == ("", revision)  # no branch is checked out


def test_reset_builds_the_invented_data_again_and_keeps_the_comments(client, made):
    home, kept = made
    before = open_tasks(home)
    with db.session(home) as conn:
        make(conn, "Sharpen the pencils")
    client.post("/dev/comments", SENT)
    assert open_tasks(home) == before + 1

    assert json.loads(client.post("/dev/reset").text) == {"reset": True}
    assert open_tasks(home) == before
    assert [one["text"] for one in dev.read(kept)] == [SENT["text"]]  # not part of the data
    assert client.get("/comb").status == 200  # and the same server goes on serving it


def test_on_a_copy_of_real_tasks_there_is_no_reset_and_there_are_no_comments(copy, tmp_path):
    client = Client(dev.create_app(serve.copied(copy)))
    assert json.loads(client.get("/dev/about").text)["data"] == "copy"
    assert "comments" not in client.get("/dev/about").text
    assert client.get("/comb").text.count("data-row") > 20  # the tasks are served
    for refused in (
        client.post("/dev/reset"),
        client.post("/dev/comments", SENT),
        client.get("/dev/comments"),
        client.post("/dev/comments/1/remove"),
    ):
        assert refused.status in (404, 405)
    script = (TOOL / "static" / "dev.js").read_text()
    assert '"a copy of your real tasks, thrown away when this stops"' in script
    assert "if (invented) comments(about.comments);" in script  # no button, no key, no reset


# --- a comment -----------------------------------------------------------------------


def test_a_comment_is_kept_with_where_it_was_made(client, made, at):
    _, kept = made
    at("09:30")
    assert not kept.exists()  # the folder is made when there is a comment to keep
    answer = client.post("/dev/comments", SENT)
    assert answer.status == 200
    assert json.loads(answer.text) == {"number": 1, "count": 1}
    assert dev.read(kept) == [
        {
            "n": 1,
            "at": "2026-12-21 09:30",
            "page": "/today",
            "about": ABOUT,
            "task": SENT["task"],
            "window": [1280, 800],
            "rows": 9,
            "focus": 2,
            "keys": ["j", "j", "d"],
            "text": SENT["text"],
        }
    ]


def test_a_comment_keeps_only_the_fields_it_is_meant_to(client, made):
    _, kept = made
    whole_page = {"about": "", "task": "", "keys": "", "focus": "0", "width": "wide"}
    client.post("/dev/comments", SENT | whole_page | {"heard": "mzqleaktext"})
    [one] = dev.read(kept)
    assert list(one) == [
        "n", "at", "page", "about", "task", "window", "rows", "focus", "keys", "text",
    ]  # fmt: skip
    assert (one["about"], one["task"], one["focus"], one["keys"]) == (None, None, None, [])
    assert one["window"] == [0, 800]  # a size that is not a whole number is not kept
    assert "mzqleak" not in (kept / dev.FILE).read_text()


def test_a_comment_keeps_the_path_of_its_page_and_not_what_was_asked_of_it(client, made):
    _, kept = made
    client.post("/dev/comments", SENT | {"page": "/log?before=41&q=mzqleakquery"})
    client.post("/dev/comments", SENT | {"page": f"/tasks/{SENT['task']}/edit?next=today"})
    assert [one["page"] for one in dev.read(kept)] == ["/log", f"/tasks/{SENT['task']}/edit"]
    assert "mzqleak" not in (kept / dev.FILE).read_text()
    assert "page: location.pathname," in (TOOL / "static" / "dev.js").read_text()


@pytest.mark.parametrize(
    "wrong",
    [
        {"text": ""},
        {"text": "   "},
        {"text": "mzqleak" * 1000},
        {"about": "mzqleak" * 200},
        {"page": ""},
        {"page": "today"},
        {"page": "//evil.example/today"},
        {"page": "/\\evil.example"},
        {"page": "https://evil.example/today"},
    ],
)
def test_a_comment_that_does_not_fit_is_refused_and_not_repeated(client, made, wrong):
    _, kept = made
    answer = client.post("/dev/comments", SENT | wrong)
    assert answer.status == 400
    assert "mzqleak" not in answer.text and "evil" not in answer.text
    assert dev.read(kept) == []


def test_the_comments_page_shows_them_and_one_can_be_removed(client, made):
    _, kept = made
    client.post("/dev/comments", SENT)
    client.post("/dev/comments", SENT | {"text": "<script>alert(1)</script>", "about": ""})
    page = client.get("/dev/comments").text
    assert SENT["text"] in page and "the whole page" in page
    assert "&lt;script&gt;alert(1)" in page and "<script>alert" not in page

    gone = client.post("/dev/comments/1/remove")
    assert (gone.status, gone.headers["location"]) == (303, "/dev/comments")
    assert [one["n"] for one in dev.read(kept)] == [2]
    assert SENT["text"] not in client.get("/dev/comments").text
    client.post("/dev/comments", SENT)  # a number is not given out twice while 2 is there
    assert [one["n"] for one in dev.read(kept)] == [2, 3]


def test_the_checkout_ignores_the_folder_the_comments_are_kept_in():
    assert checkout.SCRATCH == "scratch" and checkout.ROOT == REPO
    assert "scratch/" in (REPO / ".gitignore").read_text().splitlines()
    ignored = subprocess.run(
        ["git", "-C", str(REPO), "check-ignore", "--quiet", f"scratch/{dev.FILE}"], check=False
    )
    assert ignored.returncode == 0


# --- the terminal ----------------------------------------------------------------------


@pytest.fixture
def broken(monkeypatch):
    """A page of mono's that fails, with a value in what went wrong."""

    def fail(*args, **kwargs):
        raise ValueError("could not read mzqleakvalue")

    monkeypatch.setattr(task_routes.store, "lists", fail)


def test_the_terminal_shows_monos_line_for_each_request_and_not_the_strips_own(made, capsys):
    home, kept = made
    client = Client(dev.create_app(home, kept, say=dev.Terminal(home, full=True)))
    with db.session(home) as conn:
        task = store.lists(conn, TODAY)["comb"][0].id
    for url in ("/today", f"/tasks/{task}/edit?next=today", "/static/app.css", "/dev/about"):
        assert client.get(url).status == 200
    assert client.get("/dev/static/dev.js").status == 200
    assert client.post("/dev/comments", SENT).status == 200
    assert client.get("/nowhere/at/all").status == 404
    assert client.post("/dev/comments", SENT | {"text": ""}).status == 400
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert [(line[1], line[2], line[3]) for line in lines] == [
        ("GET", "/{page}", "200"),
        ("GET", "/tasks/{task_id}/edit", "200"),  # the route as the code wrote it, through the tool
        ("GET", "-", "404"),
        ("POST", "/dev/comments", "400"),  # what the tool refused is worth a line
    ]
    assert task not in str(lines)


def test_on_invented_data_a_failure_is_shown_in_full(made, capsys, broken):
    home, kept = made
    client = Client(dev.create_app(home, kept, say=dev.Terminal(home, full=True)))
    assert client.get("/today").status == 500
    said = capsys.readouterr().out
    assert "unexpected ValueError" in said.splitlines()[0]  # mono's own line, as ever
    assert "Traceback (most recent call last)" in said
    assert "ValueError: could not read mzqleakvalue" in said  # values and all: it is invented
    assert client.get("/today").status == 500
    again = capsys.readouterr().out
    assert again.count("Traceback (most recent call last)") == 1  # each failure once


def test_on_a_copy_of_real_tasks_the_terminal_keeps_to_the_safe_line(copy, capsys, broken):
    home = serve.copied(copy)
    client = Client(dev.create_app(home, say=dev.Terminal(home, full=False)))
    assert client.get("/today").status == 500
    said = capsys.readouterr()
    [line] = said.out.splitlines()
    assert "unexpected ValueError" in line and "/{page}" in line
    assert "mzqleak" not in said.out + said.err and "Traceback" not in said.out + said.err
    assert "mzqleakvalue" in (home / "detail.log").read_text()  # in the copy, which is thrown away


# --- one run of the server -------------------------------------------------------------


@pytest.fixture
def served(monkeypatch) -> list:
    """Every server the tool makes, none of which really serves."""
    made = []

    def server(app, port):
        made.append((app, port))
        return SimpleNamespace(run=lambda: None)  # stopped as soon as it starts

    monkeypatch.setattr(dev, "server", server)
    return made


def test_one_run_builds_the_data_says_where_it_is_and_serves_it(scratch, served, capsys):
    assert serve.main(["--port", "8456"]) == 0
    said = capsys.readouterr().out
    assert f"Invented data, built now: {scratch}" in said
    assert f"kept in {checkout.ROOT / 'scratch' / 'comments.jsonl'}" in said
    assert "http://127.0.0.1:8456/" in said
    [(app, port)] = served
    assert port == 8456 and app.home == scratch / "home" and app.tunnel is None
    with db.session(scratch / "home") as conn:
        assert all(store.lists(conn, TODAY).values())  # the notes are in: every list has a row

    with db.session(scratch / "home") as conn:
        make(conn, "Sharpen the pencils")
    before = open_tasks(scratch / "home")
    assert serve.main(["--port", "8456"]) == 0  # what was changed is still there
    assert "Invented data, as it was left" in capsys.readouterr().out
    assert open_tasks(scratch / "home") == before
    assert serve.main(["--port", "8456", "--again"]) == 0  # started again, it says less
    assert capsys.readouterr().out == "Started again: http://127.0.0.1:8456/\n"


def test_data_this_code_cannot_open_is_built_again_by_itself_with_a_line_saying_so(
    scratch, served, capsys
):
    assert serve.main(["--port", "8456"]) == 0
    with db.session(scratch / "home") as conn:
        conn.execute("PRAGMA user_version = 999")  # written by code that is newer than this
    capsys.readouterr()
    assert serve.main(["--port", "8456", "--again"]) == 0
    said = capsys.readouterr().out
    assert "could not open the invented data that was there, so it was built again" in said
    with db.session(scratch / "home") as conn:
        assert db.version(conn) == len(db.MIGRATIONS) and all(store.lists(conn, TODAY).values())
    assert len(served) == 2


def test_it_never_reads_a_data_home_that_is_named_or_the_default_one(
    scratch, served, home, monkeypatch, nobody_s_home
):
    kept = {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}
    monkeypatch.setenv("MONO_HOME", str(home))
    monkeypatch.setattr(homes, "installed", lambda: True)
    assert serve.main(["--port", "8456"]) == 0
    assert served[0][0].home == scratch / "home"
    assert kept == {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}
    assert not (nobody_s_home / ".local").exists()
    with pytest.raises(SystemExit):
        serve.main(["--port", "8456", "--home", str(home)])  # there is no such word here


def test_a_failure_after_a_reset_is_shown_in_full_as_well(scratch, served, capsys, broken):
    assert serve.main(["--port", "8456"]) == 0
    client = Client(served[0][0])
    capsys.readouterr()
    assert client.get("/today").status == 500
    assert client.post("/dev/reset").status == 200  # the file of failures went with the data
    assert client.get("/today").status == 500
    said = capsys.readouterr().out
    assert said.count("ValueError: could not read mzqleakvalue") == 2
    assert said.count("Reset: the invented data was built again.") == 1


def test_a_server_stops_by_itself_when_what_keeps_it_is_gone():
    kept, left = SimpleNamespace(should_exit=False), SimpleNamespace(should_exit=False)
    serve.stop_with(kept, os.getppid(), every=0.01)  # its keeper is there: it goes on
    watcher = serve.stop_with(left, os.getppid() + 1, every=0.01)  # started by another, now gone
    watcher.join(timeout=5)
    assert left.should_exit and not watcher.is_alive()
    time.sleep(0.05)
    assert not kept.should_exit
    kept.should_exit = True  # and when the server is stopped, nothing goes on watching


def test_a_port_that_is_taken_is_said_plainly(scratch, monkeypatch, capsys):
    def server(app, port):
        return SimpleNamespace(run=lambda: sys.exit(1))  # as the server leaves when it cannot bind

    monkeypatch.setattr(dev, "server", server)
    assert serve.main(["--port", "8456"]) == 2
    assert "is that port already in use?" in capsys.readouterr().err


# --- published for a preview -----------------------------------------------------------


def test_the_invented_data_answers_to_the_one_name_in_mono_dev_host(scratch, monkeypatch, capsys):
    monkeypatch.setenv(serve.HOST, " Preview.Example.com ")
    home, _, published = serve.invented()
    assert published and web.tunnel_host(home) == "preview.example.com"
    app = dev.create_app(home, scratch.parent / "scratch")
    there = Client(app, host="preview.example.com")
    assert there.get("/today", headers=TOKEN).status == 200
    assert there.get("/dev/about", headers=TOKEN).status == 200
    assert there.get("/today").status == 403  # as for any tunnel: not without the sign-in
    assert Client(app, host="other.example.com").get("/today", headers=TOKEN).status == 421
    assert Client(app).get("/today").status == 200

    monkeypatch.delenv(serve.HOST)  # and when it is no longer set, the name is taken out
    home, did, published = serve.invented()
    assert (did, published) == ("kept", False) and web.tunnel_host(home) is None
    assert capsys.readouterr().out == ""


def test_the_name_is_never_printed(scratch, served, monkeypatch, capsys):
    monkeypatch.setenv(serve.HOST, "preview.example.com")
    assert serve.main(["--port", "8456"]) == 0
    said = capsys.readouterr()
    assert "also answers to the host name in MONO_DEV_HOST" in said.out
    assert "example.com" not in said.out + said.err
    assert served[0][0].tunnel == "preview.example.com"

    for junk in (
        "https://mzqleak.example.com",
        "mzqleak.example.com/x",
        'x"\nhost = "mzqleak.example.com',
    ):
        monkeypatch.setenv(serve.HOST, junk)
        assert serve.main(["--port", "8456"]) == 2
        said = capsys.readouterr()
        assert "MONO_DEV_HOST must be a bare host name" in said.err
        assert "mzqleak" not in said.out + said.err
    assert web.tunnel_host(scratch / "home") == "preview.example.com"  # as it was last set well
    assert len(served) == 1


def test_a_reset_keeps_the_data_published(scratch, monkeypatch):
    monkeypatch.setenv(serve.HOST, "preview.example.com")
    home, _, _ = serve.invented()
    client = Client(dev.create_app(home, scratch.parent / "scratch", lambda: serve.invented(True)))
    assert client.post("/dev/reset").status == 200
    assert web.tunnel_host(home) == "preview.example.com"


# --- a copy of real tasks: `mono dev real` ---------------------------------------------


def test_only_a_copy_that_mono_backup_made_is_served(copy, demo, home, tmp_path, served, capsys):
    assert serve.copied(copy) == copy.resolve()
    assert serve.main(["--port", "8456", "--copy", str(copy)]) == 0
    said = capsys.readouterr()
    assert "A copy of your real tasks" in said.out and "thrown away" in said.out
    assert str(copy) not in said.out + said.err  # where it is, is not for the terminal
    assert served[0][0].home == copy.resolve() and served[0][0].tunnel is None

    # A data home that someone uses, an invented one, and a folder of nothing.
    (tmp_path / "plain").mkdir()
    for folder in (home, demo[0], tmp_path / "plain", tmp_path / "missing"):
        assert serve.main(["--port", "8456", "--copy", str(folder)]) == 2
        refused = capsys.readouterr()
        assert "only a copy that `mono backup --to` made" in refused.err
        assert str(folder) not in refused.out + refused.err
    assert len(served) == 1


def test_a_copy_inside_a_work_tree_or_one_that_names_a_tunnel_is_not_served(copy, tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    shutil.copytree(copy, tmp_path / "repo" / "copy")
    with pytest.raises(SafeError, match="outside every git work tree"):
        serve.copied(tmp_path / "repo" / "copy")
    with open(copy / "config.toml", "a", encoding="utf-8") as settings:
        settings.write('\n[tunnel]\nhost = "mono.example.com"\n')
    with pytest.raises(SafeError, match="a copy of real tasks stays here"):
        serve.copied(copy)


def test_a_copy_is_never_published_and_nothing_is_written_into_the_checkout(
    copy, served, monkeypatch, capsys, tmp_path
):
    monkeypatch.setenv(serve.HOST, "preview.example.com")  # set for a preview, and not for this
    monkeypatch.setattr(checkout, "ROOT", tmp_path / "checkout")
    assert serve.main(["--port", "8456", "--copy", str(copy)]) == 0
    app = served[0][0]
    assert app.tunnel is None and web.tunnel_host(copy) is None
    assert Client(app, host="preview.example.com").get("/today", headers=TOKEN).status == 421
    client = Client(app)
    assert client.get("/today").status == 200 and client.post("/dev/comments", SENT).status == 404
    assert not (tmp_path / "checkout").exists()  # no scratch folder, and no comment


def test_a_failure_as_a_copy_is_opened_says_no_value(copy, served, monkeypatch, capsys):
    def fail(home):
        raise ValueError("could not read mzqleakvalue")

    monkeypatch.setattr(dev, "create_app", lambda *args, **kwargs: fail(args))
    assert serve.main(["--port", "8456", "--copy", str(copy)]) == 1
    said = capsys.readouterr()
    assert "mono dev: unexpected ValueError" in said.err
    assert "mzqleak" not in said.out + said.err and not served


# --- each checkout its own port ----------------------------------------------------------


def test_a_checkouts_port_comes_from_its_path_and_is_clear_of_monos_own():
    ports = {checkout.port(Path(f"/somewhere/worktrees/mono-{n}")) for n in range(200)}
    assert len(ports) > 100  # two worktrees are very likely to get two ports
    assert ports <= set(checkout.PORTS) and not {8321, 8322} & set(checkout.PORTS)
    assert checkout.port() == checkout.port() == checkout.port(checkout.ROOT)


def taken() -> socket.socket:
    """A port of this machine's own that something listens on."""
    held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    held.bind((web.HOST, 0))
    held.listen()
    return held


def test_the_next_free_port_is_used_when_its_own_is_taken(monkeypatch):
    with taken() as held:
        port = held.getsockname()[1]
        monkeypatch.setattr(checkout, "PORTS", range(port, port + 50))
        assert not keeper.free(port)
        chosen = keeper.choose(None, own=port)
        assert chosen != port and chosen in checkout.PORTS and keeper.free(chosen)
        with pytest.raises(SafeError, match="already in use"):
            keeper.choose(port)  # a port that was asked for is that port or nothing
        monkeypatch.setattr(checkout, "PORTS", range(port, port + 1))
        with pytest.raises(SafeError, match="none of the ports"):
            keeper.choose(None, own=port)
    assert keeper.free(port) and keeper.choose(port) == port


# --- started again when the code changes -------------------------------------------------


def a_checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / "src" / "mono" / "tasks" / "templates").mkdir(parents=True)
    (root / "tools" / "dev" / "static").mkdir(parents=True)
    (root / "src" / "mono" / "tasks" / "store.py").write_text("ONE = 1\n")
    (root / "src" / "mono" / "tasks" / "templates" / "list.html").write_text("<p>one</p>\n")
    (root / "tools" / "dev" / "app.py").write_text("ONE = 1\n")
    (root / "tools" / "dev" / "static" / "dev.js").write_text("// one\n")
    (root / "README.md").write_text("one\n")
    return root


def test_python_under_src_and_tools_is_watched_and_nothing_else(tmp_path):
    root = a_checkout(tmp_path)
    before = keeper.snapshot(root)
    assert sorted(Path(name).name for name in before) == ["app.py", "store.py"]
    for other in ("src/mono/tasks/templates/list.html", "tools/dev/static/dev.js", "README.md"):
        (root / other).write_text("two, and longer\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_new.py").write_text("TWO = 2\n")
    assert keeper.snapshot(root) == before  # these show without a restart, or are not served
    (root / "src" / "mono" / "tasks" / "store.py").write_text("TWO = 22\n")
    assert keeper.snapshot(root) != before
    before = keeper.snapshot(root)
    (root / "tools" / "dev" / "new.py").write_text("NEW = 1\n")
    assert keeper.snapshot(root) != before
    before = keeper.snapshot(root)
    (root / "tools" / "dev" / "new.py").unlink()
    assert keeper.snapshot(root) != before


class Script:
    """A run of `serve` in which nothing is real: what the code looks like at each look."""

    def __init__(self, looks: list, capsys, dead: tuple[int, ...] = ()) -> None:
        self.looks, self.capsys = iter(looks), capsys
        self.started, self.stopped, self.waits = [], [], []
        self.dead = dead  # which of the servers, counted from 1, stops by itself at once

    def look(self):
        try:
            return next(self.looks)
        except StopIteration:
            raise KeyboardInterrupt from None  # the script is over: Ctrl+C

    def start(self, port, copy, again):
        self.started.append((port, copy, again))
        number = len(self.started)
        server = SimpleNamespace(poll=lambda: 1 if number in self.dead else None)
        server.terminate = lambda: self.stopped.append(number)
        server.wait = lambda timeout=None: 0
        return server

    def run(self) -> str:
        code = keeper.serve(8456, None, self.start, self.look, self.waits.append)
        assert code == 130
        return self.capsys.readouterr().out


def test_a_change_starts_the_server_again_once_a_burst_of_them_is_over(capsys):
    # One look to begin with, two quiet ones, then a pull: three looks that each differ.
    script = Script(["a", "a", "a", "b", "c", "d", "d", "d", "d"], capsys)
    said = script.run()
    assert script.started == [(8456, None, False), (8456, None, True)]  # once, not three times
    assert script.stopped == [1, 2]  # the first when the code changed, the second at Ctrl+C
    assert said.count("The code changed.") == 1
    settles = [wait for wait in script.waits if wait == keeper.SETTLED_AFTER]
    assert len(settles) == 3  # it went on waiting until two looks in a row were the same


def test_a_server_that_stopped_by_itself_is_started_again_at_the_next_change(capsys):
    # The first server cannot start: its failure is already on the terminal.
    script = Script(["a", "a", "a", "a", "b", "b", "b"], capsys, dead=(1,))
    said = script.run()
    assert said.count("The server stopped: see above.") == 1  # said once, and then it waits
    assert script.started == [(8456, None, False), (8456, None, True)]
    assert script.stopped == [2]  # the first had stopped by itself; the second at Ctrl+C


def test_a_server_is_stopped_the_hard_way_only_when_it_will_not_stop():
    calls = []

    def wait(timeout=None):
        calls.append(("wait", timeout))
        if timeout is not None:
            raise subprocess.TimeoutExpired("server", timeout)

    stuck = SimpleNamespace(poll=lambda: None, wait=wait)
    stuck.terminate = lambda: calls.append("terminate")
    stuck.kill = lambda: calls.append("kill")
    keeper.stop(stuck)
    assert calls == ["terminate", ("wait", keeper.PATIENCE), "kill", ("wait", None)]
    keeper.stop(None)
    keeper.stop(SimpleNamespace(poll=lambda: 0))  # one that is gone already is left alone


def test_asked_to_stop_twice_it_still_stops_the_server_and_says_nothing_more(capsys):
    """Ctrl+C can arrive twice: once from the terminal, and once handed on by what ran this."""
    asked = []

    def wait(timeout=None):
        asked.append("wait")
        if asked.count("wait") == 1:
            raise KeyboardInterrupt  # the second one, in the middle of stopping the server

    server = SimpleNamespace(poll=lambda: None, wait=wait)
    server.terminate = lambda: asked.append("terminate")

    def look():
        if asked:
            raise AssertionError("it went on looking after it was asked to stop")
        if look.times:
            raise KeyboardInterrupt  # the first one
        look.times += 1
        return "a"

    look.times = 0
    code = keeper.serve(8456, None, lambda port, copy, again: server, look, lambda seconds: None)
    assert code == 130
    assert asked == ["terminate", "wait", "terminate", "wait"]  # stopped, for all that
    assert capsys.readouterr().err == ""


def test_the_command_line_takes_a_port_and_never_repeats_what_was_typed(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(keeper, "serve", lambda port, copy: asked.append((port, copy)) or 0)
    monkeypatch.setattr(keeper, "choose", lambda port: port or 8456)
    monkeypatch.setattr(signal, "signal", lambda number, handler: None)
    assert keeper.main([]) == 0 and keeper.main(["--port", "8500"]) == 0
    assert keeper.main(["real", "/somewhere/a-copy"]) == 0
    assert keeper.main(["real", "/somewhere/a-copy", "--port", "8501"]) == 0
    copy = Path("/somewhere/a-copy")
    assert asked == [(8456, None), (8500, None), (8456, copy), (8501, copy)]
    for junk in (["--port", "mzqleakport"], ["mzqleakword"], ["--reset"], ["real"]):
        with pytest.raises(SystemExit):
            keeper.main(junk)
        assert "mzqleak" not in capsys.readouterr().err

    def taken(port):
        raise SafeError("that port is already in use")

    monkeypatch.setattr(keeper, "choose", taken)
    assert keeper.main(["--port", "8500"]) == 2
    assert "mono dev: that port is already in use" in capsys.readouterr().err


def lines_of(stream, into: list) -> threading.Thread:
    reader = threading.Thread(target=lambda: into.extend(iter(stream.readline, "")), daemon=True)
    reader.start()
    return reader


def wait_for(said: list, words: str, times: int = 1, patience: float = 30) -> None:
    until = time.monotonic() + patience
    while sum(words in line for line in said) < times:
        assert time.monotonic() < until, f"never said {words!r} {times} times: {said}"
        time.sleep(0.05)


def wait_until_taken(port: int, patience: float = 30) -> None:
    until = time.monotonic() + patience
    while keeper.free(port):
        assert time.monotonic() < until, "nothing came to listen on the port"
        time.sleep(0.05)


def test_the_real_thing_starts_again_on_a_change_and_outlives_code_that_cannot_start(tmp_path):
    """The tool as a program, on a copy of this code: nothing here is faked."""
    root = tmp_path / "checkout"
    shutil.copytree(REPO / "src" / "mono", root / "src" / "mono")
    shutil.copytree(REPO / "tools", root / "tools")
    (tmp_path / "tmp").mkdir()
    with taken() as held:
        port = held.getsockname()[1]
    env = {
        **os.environ,
        "PYTHONPATH": f"{root / 'src'}{os.pathsep}{root}",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp_path / "tmp"),
    }
    tool = subprocess.Popen(
        [sys.executable, "-m", "tools.dev", "--port", str(port)],
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out, err = [], []
    readers = [lines_of(tool.stdout, out), lines_of(tool.stderr, err)]
    edited = root / "src" / "mono" / "tasks" / "log.py"
    good = edited.read_text()
    try:
        wait_for(out, f"This checkout, with Ctrl+C to stop it: http://127.0.0.1:{port}/")
        assert any(f"Invented data, built now: {tmp_path / 'tmp'}" in line for line in out)
        wait_until_taken(port)  # it really is listening, on the port it was told

        edited.write_text(good + "\n# an edit\n")
        wait_for(out, "The code changed.")
        wait_for(out, f"Started again: http://127.0.0.1:{port}/")

        edited.write_text(good + "\ndef broken(:\n")  # code that cannot start
        wait_for(out, "The code changed.", times=2)
        wait_for(err, "SyntaxError")  # shown in full, by Python itself
        wait_for(out, "The server stopped: see above.")
        assert tool.poll() is None  # and the tool is still there, waiting

        edited.write_text(good)
        wait_for(out, "The code changed.", times=3)
        wait_for(out, "Started again:", times=2)
        wait_until_taken(port)

        tool.send_signal(signal.SIGTERM)  # as a service stops it
        assert tool.wait(timeout=20) == 130
        assert keeper.free(port)  # the server went with it
    finally:
        if tool.poll() is None:  # a check above failed: stop it as Ctrl+C would
            tool.send_signal(signal.SIGTERM)
            try:
                tool.wait(timeout=20)
            except subprocess.TimeoutExpired:
                tool.kill()  # the server then stops by itself, its keeper being gone
                tool.wait()
        for reader in readers:
            reader.join(timeout=5)
    assert sum("Invented data" in line for line in out) == 1  # built once, kept through it all
    assert not (root / "scratch").exists()  # no comment was made, so nothing was written


# --- templates, styles and the script show without a restart -----------------------------


def test_a_template_or_a_static_file_that_changes_shows_on_the_next_page(
    demo, monkeypatch, tmp_path
):
    shutil.copytree(SRC, tmp_path / "mono")
    monkeypatch.setattr(web, "_WEB", tmp_path / "mono" / "web")
    client = Client(web.create_app(demo[0]))  # one app, made once, as one run of a server has it
    before = client.get("/today").text
    version = re.search(r"/static/app\.css\?v=([0-9a-f]+)", before)[1]

    nav = tmp_path / "mono" / "tasks" / "templates" / "nav.html"
    nav.write_text(nav.read_text() + "<p>edited while it runs</p>\n")
    later = time.time() + 5
    os.utime(nav, (later, later))
    assert "edited while it runs" in client.get("/today").text

    css = tmp_path / "mono" / "web" / "static" / "app.css"
    css.write_text(css.read_text() + "\n.edited { color: red; }\n")
    os.utime(css, (later, later))
    after = client.get("/today").text
    again = re.search(r"/static/app\.css\?v=([0-9a-f]+)", after)[1]
    assert again != version  # asked for under a new word, so the browser's copy is not used
    assert ".edited { color: red; }" in client.get(f"/static/app.css?v={again}").text


# --- `mono dev check` --------------------------------------------------------------------


def test_check_runs_what_a_pull_request_is_held_to_and_says_what_was_skipped(monkeypatch, capsys):
    asked = []

    def ran(*words: str) -> bool:
        asked.append(" ".join(words[1:] if words[0] == sys.executable else words))
        return True

    skipped = Counter({"Taskwarrior (`task`) is not installed here": 1, "no browser": 42})
    monkeypatch.setattr(check, "ran", ran)
    monkeypatch.setattr(
        check, "tests", lambda: (True, "1100 passed, 0 failed, 43 skipped", skipped)
    )
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert check.main() == 0
    assert asked == ["-m ruff check .", "-m ruff format --check .", "sh -n install.sh"]
    said = capsys.readouterr().out
    assert "ok      tests: 1100 passed, 0 failed, 43 skipped" in said
    assert "Skipped, so not checked here" in said
    assert "42 x  no browser" in said and "1 x  Taskwarrior" in said
    assert "1 x  shellcheck is not installed" in said and "shellcheck --shell=sh install.sh" in said
    assert said.rstrip().endswith("Everything that ran passed.")

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        check, "tests", lambda: (True, "1143 passed, 0 failed, 0 skipped", Counter())
    )
    asked.clear()
    assert check.main() == 0
    assert asked[-1] == "shellcheck --shell=sh install.sh"
    assert "Skipped" not in capsys.readouterr().out


def test_check_fails_when_anything_failed_and_still_runs_the_rest(monkeypatch, capsys):
    asked = []

    def ran(*words: str) -> bool:
        asked.append(words)
        return "format" not in words

    monkeypatch.setattr(check, "ran", ran)
    monkeypatch.setattr(
        check, "tests", lambda: (False, "1098 passed, 2 failed, 0 skipped", Counter())
    )
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    assert check.main() == 1
    assert len(asked) == 4  # the lint, the format check, sh and shellcheck: none was left out
    said = capsys.readouterr().out
    assert "FAILED  format" in said and "FAILED  tests: 1098 passed, 2 failed" in said
    assert "ok      lint" in said and said.rstrip().endswith("FAILED: format, tests")


def test_check_counts_the_tests_and_reads_why_any_were_skipped(monkeypatch, tmp_path):
    def ran(*words: str) -> bool:
        [results] = [word.split("=", 1)[1] for word in words if word.startswith("--junitxml=")]
        Path(results).write_text(
            '<testsuites><testsuite tests="5" failures="1" errors="0" skipped="2">'
            '<testcase name="a"/><testcase name="b"><failure message="x"/></testcase>'
            '<testcase name="c"><skipped message="no browser"/></testcase>'
            '<testcase name="d"><skipped message="no browser"/></testcase>'
            '<testcase name="e"/></testsuite></testsuites>'
        )
        return False

    monkeypatch.setattr(check, "ran", ran)
    assert check.tests() == (False, "2 passed, 1 failed, 2 skipped", Counter({"no browser": 2}))
    monkeypatch.setattr(check, "ran", lambda *words: False)  # the tests could not even start
    assert check.tests() == (False, "the tests did not run", Counter())

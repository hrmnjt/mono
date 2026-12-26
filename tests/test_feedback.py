"""The feedback tool: comments on mono's pages, taken on an invented demo.

It is a development tool under tools/, and no part of mono. These tests hold it to
mono's rules all the same: invented data only, mono's own boundary around it, nothing
loaded from another host, and a comment that keeps only what it is meant to keep.
"""

import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from mono.core.safe import SafeError
from mono.web import app as web
from tests.conftest import Client
from tests.test_boundary import NETWORK_CLIENTS, SRC
from tools.feedback import app as feedback

TOOL = Path(feedback.__file__).parent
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


@pytest.fixture
def made(tmp_path) -> tuple[Path, Path]:
    """A demo the tool built: its data home, and the folder its comments are kept in."""
    home, kept, new = feedback.prepare(tmp_path / "try", seed=1)
    assert new
    return home, kept


@pytest.fixture
def client(made) -> Client:
    return Client(feedback.create_app(*made))


# --- only ever on a demo it made itself ----------------------------------------------


def test_a_new_folder_becomes_an_invented_demo_with_its_tasks_imported(tmp_path, made, client):
    home, kept = made
    assert home == tmp_path / "try" / "home"
    assert (kept / feedback.ABOUT).is_file()
    assert client.get("/comb").text.count("data-row") > 20  # the tasks from its notes are in


def test_a_demo_it_made_is_taken_up_as_it_was_left(tmp_path, made, client):
    assert client.post("/feedback/comments", SENT).status == 200
    home, kept, new = feedback.prepare(tmp_path / "try", seed=2)
    assert not new
    assert (home, kept) == made
    assert [one["text"] for one in feedback.read(kept)] == [SENT["text"]]


def test_a_folder_it_did_not_make_is_refused(tmp_path, home, demo):
    # A data home someone uses, the folder above it, and a demo that `mono demo` made.
    for folder in (home, tmp_path, demo[0].parent):
        with pytest.raises(SafeError) as refused:
            feedback.prepare(folder, seed=1)
        assert "did not make that folder" in refused.value.message
        assert not (folder / feedback.FOLDER).exists()


def test_a_demo_inside_a_work_tree_is_refused(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(SafeError) as refused:
        feedback.prepare(tmp_path / "repo" / "try", seed=1)
    assert "git work tree" in refused.value.message
    assert not (tmp_path / "repo" / "try").exists()


def test_the_command_refuses_without_repeating_what_was_typed(tmp_path, capsys):
    stray = tmp_path / "mzqleakfolder"
    stray.mkdir()
    (stray / "something").write_text("not made by the tool")
    assert feedback.main([str(stray)]) == 2
    said = capsys.readouterr()
    assert "did not make that folder" in said.err
    assert "mzqleak" not in said.out + said.err
    with pytest.raises(SystemExit):
        feedback.main([str(stray), "--port", "mzqleakport"])
    assert "mzqleak" not in capsys.readouterr().err


def test_without_a_folder_it_makes_a_new_one_each_time_and_says_which(
    tmp_path, monkeypatch, capsys
):
    served = []
    stopped = SimpleNamespace(run=lambda: None)  # a server that is stopped as soon as it starts
    monkeypatch.setattr(feedback, "TEMP", tmp_path)
    monkeypatch.setattr(feedback, "server", lambda home, kept, port: served.append(kept) or stopped)

    assert feedback.main([]) == 0
    first = capsys.readouterr().out
    assert feedback.main([]) == 0
    one, other = (kept.parent for kept in served)
    assert one != other and {one.parent, other.parent} == {tmp_path}
    for folder in (one, other):
        assert folder.name.startswith(feedback.PREFIX)
        assert folder.stat().st_mode & 0o077 == 0  # under a shared folder, and its owner's alone
        assert (folder / "home").is_dir() and (folder / feedback.FOLDER / feedback.ABOUT).is_file()
    assert f"uv run python -m tools.feedback {one}" in first  # how to carry on with it

    assert feedback.main([str(one)]) == 0  # named, it is taken up, and no third one is made
    assert served[-1].parent == one
    assert sorted(tmp_path.iterdir()) == sorted([one, other])


# --- mono as it is, with one thing added ---------------------------------------------


def test_every_page_of_mono_carries_the_comment_script(client):
    tags = feedback.TAGS.decode()
    for url in ("/comb", "/today", "/closed", "/time"):
        page = client.get(url)
        assert page.status == 200
        assert page.text.count(tags + "</head>") == 1
        assert int(page.headers["content-length"]) == len(page.text.encode())
    assert "feedback.js" not in client.get("/feedback/comments").text  # no box over its own page


def test_the_script_goes_into_pages_only_and_a_page_is_asked_for_unpacked():
    asked = []

    async def inner(scope, receive, send):
        asked.append(dict(scope["headers"]))
        kind = b"text/html; charset=utf-8" if scope["path"] == "/page" else b"text/css"
        headers = [(b"content-type", kind), (b"content-length", str(len(PAGE)).encode())]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": PAGE[:20], "more_body": True})
        await send({"type": "http.response.body", "body": PAGE[20:]})

    client = Client(feedback.Added(inner))
    page = client.get("/page", headers={"Accept-Encoding": "gzip"})
    assert page.text == PAGE.decode().replace("</head>", feedback.TAGS.decode() + "</head>")
    assert int(page.headers["content-length"]) == len(page.text)
    assert b"accept-encoding" not in asked[-1]  # packed, the tags could not be put in
    other = client.get("/style", headers={"Accept-Encoding": "gzip"})
    assert other.text == PAGE.decode()
    assert int(other.headers["content-length"]) == len(PAGE)


def test_mono_itself_knows_nothing_of_the_tool(home):
    assert "feedback" not in Client(web.create_app(home)).get("/today").text
    for path in SRC.rglob("*.py"):
        assert not re.search(r"^\s*(?:from|import)\s+tools\b", path.read_text(), re.MULTILINE)


def test_monos_boundary_is_still_around_it(client, made):
    _, kept = made
    page = client.get("/feedback/comments")
    assert page.status == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    for headers in (
        {"origin": "http://evil.example"},
        {"origin": None, "sec-fetch-site": "cross-site"},
        {"origin": "null", "sec-fetch-site": "cross-site"},
    ):
        assert client.post("/feedback/comments", SENT, headers=headers).status == 403
        assert client.post("/feedback/comments/1/remove", headers=headers).status == 403
    elsewhere = Client(feedback.create_app(*made), host="mono.example.com")
    assert elsewhere.get("/feedback/comments").status == 421
    assert feedback.read(kept) == []
    assert feedback.server(*made, port=0).config.host == web.HOST == "127.0.0.1"


def test_the_tool_imports_no_network_client_and_raises_only_literal_messages():
    raises = 0
    for path in sorted(TOOL.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for name in names:
                parts = name.split(".")
                prefixes = {".".join(parts[: i + 1]) for i in range(len(parts))}
                assert not prefixes & NETWORK_CLIENTS, f"{path.name} imports {name}"
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                raises += 1
                for arg in node.exc.args:
                    ok = isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    assert ok, f"{path.name}:{node.lineno} builds its message at run time"
    assert raises >= 5  # the scan really did read the tool


def test_nothing_the_tool_serves_refers_to_another_host(client):
    files = [*TOOL.rglob("*.html"), *TOOL.rglob("*.css"), *TOOL.rglob("*.js")]
    assert len(files) >= 4
    for path in files:
        assert not re.search(r"(?:https?:|wss?:)?//[\w-]", path.read_text()), path.name
    for name in ("feedback.js", "feedback.css", "review.js"):
        assert client.get(f"/feedback/static/{name}").status == 200


# --- a comment -----------------------------------------------------------------------


def test_a_comment_is_kept_with_where_it_was_made(client, made, at):
    _, kept = made
    at("09:30")
    answer = client.post("/feedback/comments", SENT)
    assert answer.status == 200
    assert json.loads(answer.text) == {"number": 1, "count": 1}
    assert feedback.read(kept) == [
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
    assert json.loads(client.get("/feedback/count").text) == {"count": 1}


def test_a_comment_keeps_only_the_fields_it_is_meant_to(client, made):
    _, kept = made
    whole_page = {"about": "", "task": "", "keys": "", "focus": "0", "width": "wide"}
    client.post("/feedback/comments", SENT | whole_page | {"heard": "mzqleaktext"})
    [one] = feedback.read(kept)
    assert list(one) == [
        "n", "at", "page", "about", "task", "window", "rows", "focus", "keys", "text",
    ]  # fmt: skip
    assert (one["about"], one["task"], one["focus"], one["keys"]) == (None, None, None, [])
    assert one["window"] == [0, 800]  # a size that is not a whole number is not kept
    assert "mzqleak" not in (kept / feedback.FILE).read_text()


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
    answer = client.post("/feedback/comments", SENT | wrong)
    assert answer.status == 400
    assert "mzqleak" not in answer.text and "evil" not in answer.text
    assert feedback.read(kept) == []


def test_the_comments_page_shows_them_and_one_can_be_removed(client, made):
    _, kept = made
    client.post("/feedback/comments", SENT)
    client.post("/feedback/comments", SENT | {"text": "<script>alert(1)</script>", "about": ""})
    page = client.get("/feedback/comments").text
    assert SENT["text"] in page and "the whole page" in page
    assert "&lt;script&gt;alert(1)" in page and "<script>alert" not in page

    gone = client.post("/feedback/comments/1/remove")
    assert (gone.status, gone.headers["location"]) == (303, "/feedback/comments")
    assert [one["n"] for one in feedback.read(kept)] == [2]
    assert SENT["text"] not in client.get("/feedback/comments").text
    client.post("/feedback/comments", SENT)  # a number is not given out twice while 2 is there
    assert [one["n"] for one in feedback.read(kept)] == [2, 3]

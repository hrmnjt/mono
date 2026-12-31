"""The development tool: this checkout served on invented data, with a strip on every page."""

import json
import os
import socket
import sys
from collections import Counter
from pathlib import Path

import pytest

from mono import cli
from mono import demo as generator
from mono.core import db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.dev import app as dev
from mono.dev import check, checkout
from mono.dev import run as keeper
from mono.tasks import routes as task_routes
from mono.tasks import store
from mono.web import app as web
from tests.conftest import TODAY, Client
from tests.test_places import make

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


@pytest.fixture
def scratch(tmp_path, monkeypatch) -> Path:
    """Where the tool keeps its invented data, moved into this test's folder."""
    monkeypatch.setattr(generator, "scratch", lambda: tmp_path / "invented")
    return tmp_path / "invented"


@pytest.fixture
def made(scratch, tmp_path) -> tuple[Path, Path]:
    """Invented data as the tool has it ready, and the folder its comments are kept in."""
    home, did = dev.invented()
    assert did == "built"
    return home, tmp_path / "scratch"


@pytest.fixture
def client(made) -> Client:
    return Client(dev.create_app(*made, lambda: dev.invented(reset=True)))


def open_tasks(home: Path) -> int:
    with db.session(home) as conn:
        found = store.places(conn, TODAY)
        return sum(len(found[name]) for name in store.PLACES)


# --- mono as it is, with one thing added ---------------------------------------------


def test_every_page_of_mono_carries_the_tools_script(client):
    for url in ("/", "/log", "/nowhere"):
        assert client.get(url).text.count(dev.TAGS) == 1
    assert "dev.js" not in client.get("/dev/comments").text  # no strip over the tool's own page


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
    elsewhere = Client(dev.create_app(*made, lambda: None), host="mono.example.com")
    assert elsewhere.get("/dev/comments").status == 421
    assert dev.read(kept) == []


# --- the strip -----------------------------------------------------------------------


def test_the_strip_is_told_what_the_data_is_and_which_branch_and_revision(client, monkeypatch):
    monkeypatch.setattr(checkout, "where", lambda: ("feat/some/branch", "abc1234"))
    assert json.loads(client.get("/dev/about").text) == {
        "branch": "feat/some/branch",
        "revision": "abc1234",
        "comments": 0,
    }
    client.post("/dev/comments", SENT)
    assert json.loads(client.get("/dev/about").text)["comments"] == 1
    script = (TOOL / "static" / "dev.js").read_text()
    for said in ('"invented data"', 'log.href = "/log"', '"Reset"', '" comment"'):
        assert said in script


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
    assert client.get("/").status == 200  # and the same server goes on serving it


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


# --- the terminal ----------------------------------------------------------------------


def test_the_terminal_is_quiet_by_default_and_shows_all_lines_with_logs(
    client, made, capsys, monkeypatch
):
    with db.session(made[0]) as conn:
        task = store.places(conn, TODAY)["today"][0].id

    # Quiet by default: 2xx/3xx lines stay silent so the URL stays visible; 4xx/5xx still print.
    monkeypatch.delenv(dev.LOGS_ENV, raising=False)
    for url in ("/", f"/tasks/{task}/edit?next=log", "/static/app.css", "/dev/about"):
        assert client.get(url).status == 200
    assert client.get("/dev/static/dev.js").status == 200
    assert client.post("/dev/comments", SENT).status == 200
    assert client.get("/nowhere/at/all").status == 404
    assert client.post("/dev/comments", SENT | {"text": ""}).status == 400
    quiet_lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert [(line[1], line[2], line[3]) for line in quiet_lines] == [
        ("GET", "-", "404"),
        ("POST", "/dev/comments", "400"),
    ]

    # With `--logs` (MONO_DEV_LOGS=1): every non-strip request line prints.
    monkeypatch.setenv(dev.LOGS_ENV, "1")
    for url in ("/", f"/tasks/{task}/edit?next=log", "/static/app.css", "/dev/about"):
        assert client.get(url).status == 200
    assert client.get("/nowhere/at/all").status == 404
    assert client.post("/dev/comments", SENT | {"text": ""}).status == 400
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert [(line[1], line[2], line[3]) for line in lines] == [
        ("GET", "/", "200"),
        ("GET", "/tasks/{task_id}/edit", "200"),
        ("GET", "-", "404"),
        ("POST", "/dev/comments", "400"),  # what the tool refused is worth a line
    ]


def test_on_invented_data_a_failure_is_shown_in_full(client, capsys, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("could not read mzqleakvalue")

    monkeypatch.setattr(task_routes.store, "places", fail)
    assert client.get("/").status == 500
    said = capsys.readouterr()
    assert "unexpected ValueError" in said.out  # mono's own line, as ever
    assert "Traceback (most recent call last)" in said.err
    assert "ValueError: could not read mzqleakvalue" in said.err  # values and all: it is invented


# --- one run of it -----------------------------------------------------------------------


@pytest.fixture
def served(monkeypatch) -> list:
    """What uvicorn is asked to serve, and how. Nothing is served."""
    asked = []
    monkeypatch.setattr(keeper.uvicorn, "run", lambda app, **how: asked.append((app, how)))
    return asked


def test_one_run_builds_the_data_says_where_it_is_and_serves_this_checkout(
    run, scratch, served, capsys
):
    done = run("dev", "--port", "8456")
    assert done.code == 0 and done.err == ""
    said = done.out
    assert f"Invented data, built now: {scratch}" in said
    assert f"Comments: {checkout.ROOT / 'scratch' / 'comments.jsonl'}" in said
    assert said.rstrip().splitlines()[-1] == "http://127.0.0.1:8456/"
    assert os.environ.get(dev.LOGS_ENV) is None
    [(app, how)] = served
    assert app == "mono.dev.app:create" and how["factory"] and how["reload"]
    assert (how["host"], how["port"]) == ("127.0.0.1", 8456)
    assert how["reload_dirs"] == [str(checkout.ROOT / "src/mono")]
    assert (checkout.ROOT / "src/mono/dev/app.py").is_file()  # the code this test is run from
    with db.session(scratch) as conn:
        found = store.places(conn, TODAY)
        assert all(found[name] for name in store.PLACES)
        make(conn, "Sharpen the pencils")
    before = open_tasks(scratch)

    # `--logs` enables per-request terminal lines via MONO_DEV_LOGS.
    assert run("dev", "--port", "8456", "--logs").code == 0
    assert os.environ.get(dev.LOGS_ENV) == "1"
    os.environ.pop(dev.LOGS_ENV, None)

    # What uvicorn then asks for, each time the code changes: the data as it was left.
    assert dev.create().home == scratch
    assert open_tasks(scratch) == before and capsys.readouterr().out == ""


def test_open_url_prefers_rex_open_and_falls_back_to_browser(monkeypatch):
    calls = []
    monkeypatch.setattr(keeper.shutil, "which", lambda name: "/opt/homebrew/bin/rex")
    monkeypatch.setattr(keeper.subprocess, "run", lambda argv, **kw: calls.append(("rex", argv)))
    monkeypatch.setattr(keeper.webbrowser, "open", lambda url: calls.append(("web", url)))
    keeper.open_url("http://127.0.0.1:8456/")
    assert calls == [("rex", ["/opt/homebrew/bin/rex", "open", "http://127.0.0.1:8456/"])]

    calls.clear()
    monkeypatch.setattr(keeper.shutil, "which", lambda name: None)
    keeper.open_url("http://127.0.0.1:8456/")
    assert calls == [("web", "http://127.0.0.1:8456/")]


def test_data_this_code_cannot_open_is_built_again_with_a_line_saying_so(made, capsys):
    home, _ = made
    with db.session(home) as conn:
        conn.execute("PRAGMA user_version = 999")  # written by code that is newer than this
    dev.create()
    said = capsys.readouterr().out
    assert "could not open the invented data that was there, so it was built again" in said
    with db.session(home) as conn:
        found = store.places(conn, TODAY)
        assert db.version(conn) == len(db.MIGRATIONS) and all(found[name] for name in store.PLACES)


def test_data_with_stale_v1_columns_is_rebuilt_instead_of_500(made, capsys):
    home, _ = made
    with db.session(home) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE tasks")
        conn.execute(
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, num INTEGER, text TEXT, status TEXT, "
            "bucket TEXT) STRICT"
        )
    app = dev.create()
    said = capsys.readouterr().out
    assert "could not open the invented data that was there, so it was built again" in said
    assert Client(app).get("/").status == 200


def test_it_never_reads_a_data_home_that_is_named_or_the_default_one(
    run, scratch, served, home, monkeypatch, nobody_s_home
):
    kept = {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}
    monkeypatch.setenv("MONO_HOME", str(home))
    assert run("dev", "--port", "8456").code == 0
    assert run("dev", "--port", "8456", home=home).code == 0  # --home is not listened to
    assert dev.create().home == scratch
    assert kept == {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}
    assert not (nobody_s_home / ".local").exists()


# --- typed with an installed mono --------------------------------------------------------


def test_an_installed_mono_hands_mono_dev_to_the_checkout_it_is_typed_in(
    run, served, home, tmp_path, monkeypatch
):
    top = tmp_path / "a-checkout"
    (top / "src" / "mono").mkdir(parents=True)
    (top / "docs").mkdir()
    (top / "pyproject.toml").write_text('[project]\nname = "mono"\n')
    other = tmp_path / "another-project"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "something-else"\n')
    handed = []

    def instead(program, words):  # in life, nothing comes after this: uv takes over
        handed.append((program, words, Path.cwd(), "MONO_HOME" in os.environ))
        raise SystemExit(0)

    monkeypatch.setattr(homes, "installed", lambda: True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/opt/homebrew/bin/{name}")
    monkeypatch.setattr(cli.os, "execv", instead)
    monkeypatch.setenv("MONO_HOME", str(home))  # where real data would be: it is not passed on
    monkeypatch.chdir(top / "docs")  # anywhere inside the checkout
    assert run("dev").code == 0 and run("dev", "check").code == 0
    monkeypatch.chdir(top)
    monkeypatch.setenv("MONO_HOME", str(home))
    assert run("dev", "--port", "8500", "--logs", "--open").code == 0
    uv = "/opt/homebrew/bin/uv"
    assert handed == [
        (uv, [uv, "run", "mono", "dev"], top, False),
        (uv, [uv, "run", "mono", "dev", "check"], top, False),
        (uv, [uv, "run", "mono", "dev", "--port", "8500", "--logs", "--open"], top, False),
    ]

    for elsewhere in (other, tmp_path):
        monkeypatch.chdir(elsewhere)
        refused = run("dev")
        assert refused.code == 2 and "this folder is not in one" in refused.err
    monkeypatch.chdir(top)
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert run("dev").code == 2
    assert len(handed) == 3 and served == []  # and the installed code itself is never served


# --- each checkout its own port ----------------------------------------------------------


def test_a_checkouts_port_comes_from_its_path_and_is_clear_of_monos_own():
    ports = {checkout.port(Path(f"/somewhere/worktrees/mono-{n}")) for n in range(200)}
    assert len(ports) > 100  # two worktrees are very likely to get two ports
    assert ports <= set(checkout.PORTS) and web.DEFAULT_PORT not in checkout.PORTS
    assert checkout.port() == checkout.port() == checkout.port(checkout.ROOT)


def test_the_next_free_port_is_used_when_its_own_is_taken(monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind((web.HOST, 0))
        held.listen()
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


def test_the_command_line_takes_a_port_and_says_when_it_is_taken(run, scratch, served, monkeypatch):
    monkeypatch.setattr(keeper, "choose", lambda port: port or 8456)
    assert run("dev").code == 0 and run("dev", "--port", "8500").code == 0
    assert [how["port"] for _, how in served] == [8456, 8500]
    for junk in (["--port", "not-a-port"], ["no-such-word"], ["--reset"]):
        assert run("dev", *junk).code == 2

    def taken(port):
        raise SafeError("that port is already in use")

    monkeypatch.setattr(keeper, "choose", taken)
    refused = run("dev", "--port", "8500")
    assert refused.code == 2 and "mono: that port is already in use" in refused.err
    assert len(served) == 2


# --- `mono dev check` --------------------------------------------------------------------


def test_check_runs_what_a_pull_request_is_held_to_and_says_what_was_skipped(
    run, monkeypatch, capsys
):
    asked = []

    def ran(*words: str) -> bool:
        asked.append(" ".join(words[1:] if words[0] == sys.executable else words))
        return True

    skipped = Counter({"a tool is not installed here": 1, "no browser": 42})
    monkeypatch.setattr(check, "ran", ran)
    monkeypatch.setattr(
        check, "tests", lambda: (True, "1100 passed, 0 failed, 43 skipped", skipped)
    )
    done = run("dev", "check")  # as it is typed
    assert done.code == 0
    assert asked == ["-m ruff check .", "-m ruff format --check ."]
    said = done.out
    assert "ok      tests: 1100 passed, 0 failed, 43 skipped" in said
    assert "Skipped, so not checked here" in said
    assert "42 x  no browser" in said and "1 x  a tool is not installed" in said
    assert said.rstrip().endswith("Everything that ran passed.")

    monkeypatch.setattr(
        check, "tests", lambda: (True, "1143 passed, 0 failed, 0 skipped", Counter())
    )
    assert check.main() == 0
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
    assert check.main() == 1
    assert len(asked) == 2  # the lint and the format check: neither was left out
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

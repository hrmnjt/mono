"""Nothing of the owner's in anything they might paste.

Each test plants a marker where real data would be, forces a failure, and looks
for the marker in everything the terminal, the error page, `mono report` and
`mono doctor` produce. The detail file is the one place it may turn up.
"""

import re
import sqlite3

import pytest

from mono.core import db, safe
from mono.core.safe import SafeError
from mono.tasks import store
from mono.web import app as web
from mono.web.app import create_app
from tests.conftest import Client

MARK = "mzqleakvalue"


def assert_clean(text: str, *marks: str) -> None:
    for mark in marks or (MARK,):
        assert mark not in text, f"{mark} leaked"


def safe_outputs(run, home) -> str:
    """Everything a person might paste after a failure."""
    return "".join(
        run(*command, home=home).text for command in (["doctor"], ["report"], ["--debug", "report"])
    )


# --- errors we raise ---------------------------------------------------------------


def test_a_safe_error_drops_anything_that_is_not_a_number_or_an_id():
    task = "0b0c7f5e-7a54-4c3c-9d57-3a5c0f2b9a11"
    error = SafeError("line cannot be read", line=12, text=MARK, task=task, flag=True)
    assert error.safe() == f"line cannot be read (line 12, task {task})"
    assert_clean(error.safe())


# --- a broken config ---------------------------------------------------------------


@pytest.mark.parametrize(
    "broken",
    [
        f'[tunnel]\nhost = "somewhere.{MARK}\n',  # unterminated string
        f"[tunnel]\n{MARK} = = 3\n",
        f'folder = "{MARK}"\nfolder = "{MARK}"\n',  # duplicate key
        f"\x00{MARK}",
    ],
)
def test_a_broken_config_names_the_place_not_the_content(home, run, broken):
    (home / "config.toml").write_text(broken)
    doctor = run("doctor", home=home)
    assert doctor.code == 1
    assert "FAIL config.toml is not valid TOML" in doctor.out
    assert_clean(safe_outputs(run, home))
    with pytest.raises(SafeError) as caught:
        from mono.core.home import read_config

        read_config(home)
    assert_clean(caught.value.safe())


def test_a_config_that_is_not_text_is_refused_safely(home, run):
    (home / "config.toml").write_bytes(b"\xff\xfe" + MARK.encode("utf-16"))
    assert "FAIL config.toml is not valid TOML" in run("doctor", home=home).out
    assert_clean(safe_outputs(run, home))


# --- a database error --------------------------------------------------------------


def test_a_damaged_store_fails_safely(home, run):
    (home / "mono.db").write_bytes(f"this is not a database {MARK} ".encode() * 200)
    doctor = run("doctor", home=home)
    assert doctor.code == 1
    assert "FAIL the store cannot be checked: unexpected DatabaseError" in doctor.out
    serve = run("serve", home=home)
    assert serve.code == 1
    assert "unexpected DatabaseError at mono/core/db.py" in serve.err
    assert "detail.log" in serve.err
    assert_clean(doctor.text + serve.text + safe_outputs(run, home))


def test_an_unexpected_error_goes_to_the_detail_file_and_nowhere_else(home, run, monkeypatch):
    def explode(*args, **kwargs):
        raise sqlite3.IntegrityError(f"UNIQUE constraint failed: {MARK}")

    monkeypatch.setattr(db, "open_db", explode)
    failed = run("--debug", "serve", home=home)
    assert failed.code == 1
    assert "mono: unexpected IntegrityError at tests/test_leaks.py" in failed.err
    assert "in explode" in failed.err  # --debug says where, in code terms
    assert_clean(failed.text)
    monkeypatch.undo()

    assert MARK in (home / "detail.log").read_text()  # the one place it may appear
    assert_clean((home / "errors.log").read_text())
    report = run("report", home=home)
    assert "cli serve: unexpected IntegrityError" in report.out
    assert_clean(report.text + safe_outputs(run, home))


def test_the_detail_file_is_private_and_never_lands_outside_a_data_home(home, tmp_path, run):
    run("doctor", home=home)
    (home / "mono.db").write_bytes(b"broken")
    run("serve", home=home)
    assert (home / "detail.log").stat().st_mode & 0o077 == 0
    stranger = tmp_path / "not-a-home"
    stranger.mkdir()
    assert run("doctor", home=stranger).code == 2
    assert list(stranger.iterdir()) == []


def test_the_command_line_never_echoes_what_was_typed(run, home):
    for argv in (["serve", "--port", MARK], ["nosuch", MARK], ["doctor", MARK, MARK]):
        result = run(*argv, home=home)
        assert result.code == 2
        assert "mono: check the command line" in result.err
        assert_clean(result.text)


# --- the web app -------------------------------------------------------------------


def test_the_error_page_says_where_and_not_what(home, run, monkeypatch):
    boundary = create_app(home)

    @boundary.app.get("/boom/now")
    async def boom():
        raise RuntimeError(f"could not store {MARK}")

    response = Client(boundary).get("/boom/now")
    assert response.status == 500
    assert "unexpected RuntimeError at tests/test_leaks.py" in response.text
    assert "mono report" in response.text
    assert_clean(response.text)
    assert MARK in (home / "detail.log").read_text()
    assert_clean(safe_outputs(run, home))


def test_an_error_outside_the_routes_is_still_caught(home, monkeypatch):
    boundary = create_app(home)

    async def broken_app(scope, receive, send):
        raise RuntimeError(MARK)

    boundary.app = broken_app
    response = Client(boundary).get("/")
    assert response.status == 500
    assert_clean(response.text)
    assert safe.journal(home)[-1]["where"] == "web"


def test_unknown_addresses_and_safe_errors_get_a_plain_page(home):
    boundary = create_app(home)

    @boundary.app.get("/refuse/now")
    async def refuse():
        raise SafeError("task text is empty", line=3)

    client = Client(boundary)
    missing = client.get(f"/{MARK}")
    assert missing.status == 404
    assert_clean(missing.text)
    refused = client.get("/refuse/now")
    assert refused.status == 400
    assert "task text is empty (line 3)" in refused.text


# --- the request line in the terminal ------------------------------------------------

TUNNEL = "mono.example.com"
SIGNED_IN = {web.ACCESS_TOKEN: f"a-token-{MARK}"}
REASONS = ("wrong host", "no sign-in token", "another site", "method")
# Everything a line can be: the time, a method from the fixed few, a route, the status, the
# milliseconds, the word for the tunnel, and a reason or a summary written in the code.
LINE = re.compile(
    r"\d\d:\d\d:\d\d  (?P<method>[A-Z]+) +(?P<route>\S+) +(?P<status>\d{3}|-) +\d+ ms"
    r"(?P<tunnel>  tunnel)?"
    r"(  (?P<said>refused: [a-z -]+|unexpected \w+( at [\w/.-]+:\d+ in [\w<>]+)?))?"
)


def served(home, tunnel: bool = False) -> tuple[web.Boundary, list[str]]:
    """The app as `mono serve` runs it, and the lines it would print in the terminal."""
    if tunnel:
        config = home / "config.toml"
        config.write_text(config.read_text().replace('host = ""', f'host = "{TUNNEL}"'))
    lines: list[str] = []
    boundary = create_app(home, lines.append)
    assert boundary.tunnel == (TUNNEL if tunnel else None)
    return boundary, lines


def patterns(boundary: web.Boundary) -> set[str]:
    """Every route as the code wrote it, and the folder of static files."""
    return set(boundary.app.openapi()["paths"]) | {web.STATIC}


def parts(boundary: web.Boundary, line: str) -> dict:
    """A request line taken apart, after checking that it is nothing but what it may be."""
    found = LINE.fullmatch(line)
    assert found, "a request line is not in the one shape it may have"
    assert found["method"] in web.METHODS | {"OTHER"}
    assert found["route"] in patterns(boundary) | {"-"}
    said = found["said"]
    assert said is None or said.startswith("unexpected ") or said[len("refused: ") :] in REASONS
    status = None if found["status"] == "-" else int(found["status"])
    return {
        "method": found["method"],
        "route": found["route"],
        "status": status,
        "tunnel": found["tunnel"] is not None,
        "said": said,
    }


def test_a_request_line_holds_nothing_that_was_asked(home):
    boundary, lines = served(home, tunnel=True)
    with db.session(home) as conn:
        task = store.add(conn, f"Call {MARK}", "user:web", tags=["work"])

    @boundary.app.get("/boom/{what}")
    async def boom(what: str):
        raise RuntimeError(f"could not store {what}")

    @boundary.app.get("/refuse/{task_id}")
    async def refuse(task_id: str):
        raise SafeError("that task is not open", task=task_id, line=41)

    carried = {"cookie": f"session={MARK}", "referer": f"http://{MARK}/", f"x-{MARK}": MARK}
    carried |= {"user-agent": MARK, "x-forwarded-for": MARK, "hx-current-url": f"/{MARK}"}
    form = {"line": f"Write to {MARK}", "q": MARK, "action": MARK, "when": MARK, MARK: MARK}
    for client, sign_in in ((Client(boundary), {}), (Client(boundary, host=TUNNEL), SIGNED_IN)):
        get = carried | sign_in
        post = get | ({"origin": f"https://{TUNNEL}"} if sign_in else {})
        client.get(f"/?back={MARK}&{MARK}={MARK}", headers=get)
        client.get(f"/{MARK}?{MARK}", headers=get)
        client.get(f"/{MARK}/{MARK}/?{MARK}={MARK}", headers=get)
        client.get(f"/tasks/{MARK}/edit?{MARK}", headers=get)
        client.get(f"/tasks/{task}/edit?task={task}", headers=get)
        client.get(f"/static/{MARK}.js?v={MARK}", headers=get)
        client.get(f"/boom/{MARK}?{MARK}", headers=get)
        client.get(f"/refuse/{task}?{MARK}", headers=get)
        client.post(f"/find?{MARK}", {"q": MARK}, headers=post)
        client.post(f"/tasks?{MARK}", form, headers=post)
        client.post(f"/tasks/{MARK}/act?{MARK}", form, headers=post)
        client.post(f"/tasks/{task}/act?{MARK}", form | {"action": "done"}, headers=post)
        client.post(f"/tasks/{task}/edit?{MARK}", form, headers=post)
        # The refusals: from another site, by a method nobody has heard of, with no sign-in.
        client.post(f"/{MARK}/{task}?{MARK}", form, headers=get | {"origin": f"http://{MARK}"})
        client.request(MARK.upper(), f"/{MARK}?{MARK}", headers=get)
        client.get(f"/tasks/{task}/edit?{MARK}", headers=carried)
    Client(boundary, host=f"{MARK}.example.com").post(
        f"/{MARK}/{task}?{MARK}", form, headers=carried
    )
    Client(boundary, host=f"{TUNNEL}:{MARK}").get(f"/{MARK}?{MARK}", headers=carried)

    assert len(lines) == 34  # one for every request above
    seen = [parts(boundary, line) for line in lines]
    assert {found["route"] for found in seen} == {
        "-", "/", "/find", "/tasks", "/tasks/{task_id}/edit", "/tasks/{task_id}/act",
        "/static", "/boom/{what}", "/refuse/{task_id}",
    }  # fmt: skip
    assert {found["said"] for found in seen if found["status"] != 500} == {
        None, "refused: wrong host", "refused: no sign-in token", "refused: another site",
        "refused: method",
    }  # fmt: skip
    assert {found["method"] for found in seen} == {"GET", "POST", "OTHER"}
    assert_clean("\n".join(lines).lower(), MARK, task, TUNNEL, "example", "session", "write to")
    assert MARK in (home / "detail.log").read_text()  # the one place the values went


def test_a_request_that_failed_shows_the_summary_that_was_kept(home):
    boundary, lines = served(home)
    client = Client(boundary)

    @boundary.app.get("/boom/now")
    async def boom():
        raise RuntimeError(f"could not store {MARK}")

    response = client.get("/boom/now")
    kept = safe.journal(home)[-1]["error"]
    assert response.status == 500 and kept in response.text
    assert kept.startswith("unexpected RuntimeError at tests/test_leaks.py:")
    found = parts(boundary, lines.pop())
    assert (found["route"], found["status"], found["said"]) == ("/boom/now", 500, kept)

    async def broken(scope, receive, send):  # outside the routes: nothing has answered yet
        raise RuntimeError(MARK)

    boundary.app = broken
    assert client.get("/").status == 500
    kept = safe.journal(home)[-1]["error"]
    assert kept.startswith("unexpected RuntimeError at tests/test_leaks.py:")
    assert re.fullmatch(rf"\S+  GET      - +500 +\d+ ms  {re.escape(kept)}", lines.pop())

    task = "0b0c7f5e-7a54-4c3c-9d57-3a5c0f2b9a11"

    async def refusing(scope, receive, send):  # a safe error that names a task by its id
        raise SafeError("that task is not open", task=task, line=41)

    boundary.app = refusing
    assert task in client.get(f"/tasks/{task}/edit").text  # the page may name it
    assert lines.pop().endswith(" ms  that task is not open")  # the line does not
    assert lines == []


def test_the_server_prints_mono_s_own_line_and_never_the_request_line(home, capsys):
    assert create_app(home).say is None  # nothing is printed unless mono is being served
    config = web.server(home, web.DEFAULT_PORT).config
    assert config.access_log is False and config.log_level == "critical"
    capsys.readouterr()
    assert Client(config.app).get(f"/?back={MARK}", headers={"cookie": MARK}).status == 200
    assert Client(config.app, host=f"{MARK}.example.com").get(f"/{MARK}").status == 421
    printed = capsys.readouterr()
    page, refused = printed.out.splitlines()
    assert parts(config.app, page)["route"] == "/"
    assert parts(config.app, refused)["said"] == "refused: wrong host"
    assert printed.err == ""
    assert_clean(printed.out)


# --- with the demo data: markers where real data would be -----------------------------

from mono import demo as generator  # noqa: E402

EVERY = generator.MARKERS


def test_the_markers_would_show_if_they_leaked(demo, run):
    # A positive control: the marker in task text and tags reaches the owner's list output.
    listed = run("tasks", "list", home=demo).out
    assert generator.MARK_TEXT in listed and generator.MARK_TAG in listed
    assert_clean(listed, generator.MARK_STEP)  # steps only show as counts in CLI list


def test_what_is_safe_to_paste_holds_none_of_the_invented_data(demo, run):
    assert_clean(safe_outputs(run, demo), *EVERY)


@pytest.mark.parametrize(
    "damage",
    [
        "ALTER TABLE tasks RENAME COLUMN text TO body",
        "CREATE TRIGGER refuse BEFORE INSERT ON tasks BEGIN SELECT RAISE(ABORT, 'refused'); END",
        "DROP INDEX tasks_by_status; DROP TRIGGER tasks_are_never_deleted; DROP TABLE changes",
    ],
)
def test_a_database_error_with_real_tasks_in_the_store(demo, run, damage):
    home = demo
    raw = sqlite3.connect(home / "mono.db")
    raw.executescript(damage)
    raw.close()

    words = ("tasks", "add", "Call", generator.MARK_TEXT, "--tag", generator.MARK_TAG)
    for result in (run(*words, home=home), run("--debug", *words, home=home)):
        assert result.code == 1
        assert "mono: unexpected " in result.err and "detail.log" in result.err
        assert_clean(result.text, *EVERY)
    for command in (["tasks", "undo"], ["tasks", "done", "0000"], ["doctor"], ["report"]):
        assert_clean(run(*command, home=home).text, *EVERY)

    assert (home / "detail.log").is_file()
    assert_clean((home / "errors.log").read_text(), *EVERY)
    report = run("report", home=home).out
    assert "cli tasks add: unexpected " in report
    assert "mono/tasks/" in report  # where in the code, which is enough to start from
    assert_clean(report, *EVERY)

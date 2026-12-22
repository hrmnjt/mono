"""Acceptance test 7: mono's own format round-trips, and a real `task import` takes the other."""

import json
import os
import random
import shutil
import sqlite3
import subprocess
import time
from datetime import date, timedelta

import pytest

from mono import demo as generator
from mono.core import clock, db
from mono.core.safe import SafeError
from mono.tasks import export, store
from tests.conftest import TODAY
from tests.test_leaks import assert_clean
from tests.test_lists import CLI, make

WEB = "user:web"


def table(conn, name: str) -> list[tuple]:
    """Every column of every row, in the order the table keeps them."""
    return [tuple(row) for row in conn.execute(f"SELECT rowid, * FROM {name} ORDER BY rowid")]


@pytest.fixture
def lived_in(demo, run, monkeypatch):
    """The demo home after an import and a few weeks of every kind of decision."""
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    rng = random.Random(7)
    with db.session(home) as conn:
        store.add(conn, "Ring Zoë about the “flat” 🚲 [[lease]] <b>&amp;", "personal", WEB)
        slip = store.add(conn, "Added by mistake", "work", WEB)
        store.undo(conn, WEB)  # a void task
        for day in range(25):
            monkeypatch.setattr(clock, "today", lambda day=day: TODAY + timedelta(days=day))
            open_now = [
                row["id"] for row in conn.execute("SELECT id FROM tasks WHERE status = 'open'")
            ]
            closed = [
                row["id"]
                for row in conn.execute("SELECT id FROM tasks WHERE closed_on IS NOT NULL")
            ]
            for task_id in rng.sample(open_now, 6):
                store.act(conn, task_id, rng.choice(("done", "drop", "park", "week", "month")), WEB)
            if closed and day % 3 == 0:
                store.act(conn, rng.choice(closed), "reopen", CLI)
            if day % 4 == 0:
                store.undo(conn, CLI)
            if day % 8 == 0:
                store.redo(conn, WEB)  # and every other undo is taken back
            if day % 5 == 0:
                task = store.get(conn, rng.choice(open_now))
                store.edit(
                    conn, task.id, WEB, text=task.text + " (again)", area=task.area,
                    deadline=TODAY + timedelta(days=day + 3), repeat="every month on the 31st",
                )  # fmt: skip
        assert store.get(conn, slip).status == "void"
        some = [row["id"] for row in conn.execute("SELECT id FROM tasks ORDER BY rowid LIMIT 3")]
        for n, task_id in enumerate(some):  # time on a few of them, and a clock left running
            conn.execute(
                "INSERT INTO spans (task_id, start, stop) VALUES (?, ?, ?)",
                (
                    task_id,
                    f"2026-12-2{n}T08:00:00+00:00",
                    f"2026-12-2{n}T09:30:00+00:00" if n else None,
                ),
            )
        kinds = {row["kind"] for row in conn.execute("SELECT kind FROM changes")}
        assert kinds >= {
            "create", "done", "drop", "park", "move", "reopen", "undo", "redo", "edit", "next",
        }  # fmt: skip
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=25))
    return home


def test_the_full_export_reads_back_into_an_empty_data_home_without_loss(lived_in, run, tmp_path):
    out = run("tasks", "export", home=lived_in)
    [file] = (lived_in / "exports").glob("mono-tasks-*.json")
    with db.session(lived_in) as conn:
        tasks, changes, time = table(conn, "tasks"), table(conn, "changes"), table(conn, "spans")
    assert len(time) == 3
    assert out.out.startswith(f"Wrote {len(tasks)} tasks and {len(changes)} changes to exports/")
    assert (
        file.stat().st_mode & 0o777 == 0o600 and (lived_in / "exports").stat().st_mode & 0o77 == 0
    )

    second = tmp_path / "second"
    assert run("init", home=second).code == 0
    restored = run("tasks", "restore", str(file), home=second)
    assert restored.out.startswith(f"Restored {len(tasks)} tasks and {len(changes)} changes.")
    with db.session(second) as conn, db.session(lived_in) as first:
        assert table(conn, "tasks") == tasks  # every field, and the order
        assert table(conn, "changes") == changes  # the whole log, as it was written
        assert table(conn, "spans") == time  # every span of time, the running clock included
        assert store.replay(conn) == store.snapshot(conn)
        today = clock.today()
        assert store.lists(conn, today) == store.lists(first, today)
        assert store.rows(conn, store.closed(conn, today), today) == store.rows(
            first, store.closed(first, today), today
        )
        # Exported again, it is the same export.
        assert export.full(conn) | {"exported": None} == export.full(first) | {"exported": None}
        # And it carries on exactly as the first would: the same undo, the same result.
        assert store.undo(conn, CLI) == store.undo(first, CLI)
        assert store.snapshot(conn) == store.snapshot(first)
    assert run("doctor", home=second).code == 0


class Meanwhile:
    """A connection on which something else happens just before a table is read."""

    def __init__(self, conn, before: str, then) -> None:
        self.conn, self.before, self.then = conn, before, then

    def execute(self, sql: str, *args):
        if self.before in sql and self.then:
            then, self.then = self.then, None
            then()
        return self.conn.execute(sql, *args)


@pytest.mark.parametrize("kind", ["full", "taskwarrior"])
def test_an_export_taken_while_the_app_is_in_use_is_of_one_moment(lived_in, run, tmp_path, kind):
    """A decision made between the export's reads must not land in half of the file."""
    elsewhere = sqlite3.connect(lived_in / "mono.db", timeout=0, isolation_level=None)
    elsewhere.row_factory = sqlite3.Row
    task = elsewhere.execute("SELECT id FROM tasks WHERE status = 'open'").fetchone()["id"]
    tried = []

    def decide() -> None:
        try:
            store.act(elsewhere, task, "done", WEB)
            tried.append("landed")
        except sqlite3.OperationalError:  # it has to wait until the export has read
            elsewhere.execute("ROLLBACK")
            tried.append("waited")

    with db.session(lived_in) as conn:
        if kind == "full":
            data = export.full(Meanwhile(conn, "FROM changes", decide))
        else:
            theirs = export.taskwarrior(Meanwhile(conn, "FROM tasks", decide))
        assert tried == ["waited"] and store.get(conn, task).status == "open"
        store.act(elsewhere, task, "done", WEB)  # the export is over: now it goes through
        assert store.get(conn, task).status == "done"
    elsewhere.close()
    if kind == "full":
        file, second = tmp_path / "moment.json", tmp_path / "second"
        file.write_text(json.dumps(data))
        run("init", home=second)
        restored = run("tasks", "restore", str(file), home=second)
        assert restored.code == 0 and "They match their change log." in restored.out
    else:
        mine = next(item for item in theirs if item["uuid"] == task)
        assert mine["status"] == "pending" and "end" not in mine


def test_the_export_is_plain_json_that_says_what_it_is(lived_in):
    with db.session(lived_in) as conn:
        data = json.loads(json.dumps(export.full(conn), ensure_ascii=False))
    assert (data["format"], data["version"]) == ("mono-tasks", 2)
    assert set(data["time"][0]) == {"task_id", "start", "stop"}
    assert set(data["tasks"][0]) == {"id", *store.FIELDS}
    assert set(data["changes"][0]) == {"seq", "at", "task_id", "kind", "before", "after", "source",
                                       "grp", "undoes"}  # fmt: skip
    assert isinstance(data["tasks"][0]["tags"], list) and isinstance(
        data["tasks"][0]["parked"], bool
    )
    assert any(isinstance(task["repeat"], dict) for task in data["tasks"])
    assert all(isinstance(change["after"], dict) for change in data["changes"])
    assert {task["status"] for task in data["tasks"]} == {"open", "done", "dropped", "void"}


def test_an_export_is_only_restored_into_an_empty_data_home(lived_in, run):
    run("tasks", "export", home=lived_in)
    [file] = (lived_in / "exports").glob("mono-tasks-*.json")
    with db.session(lived_in) as conn:
        before = table(conn, "changes")
    refused = run("tasks", "restore", str(file), home=lived_in)
    assert refused.code == 2 and "already has tasks" in refused.err
    with db.session(lived_in) as conn:
        assert table(conn, "changes") == before


def damaged(data: dict, how: str) -> object:
    data = json.loads(json.dumps(data))
    if how == "another format":
        return data | {"format": "something-else"}
    if how == "a later version":
        return data | {"version": 3}
    if how == "not an object":
        return [data]
    if how == "a task without a field":
        del data["tasks"][3]["area"]
    elif how == "a task the table refuses":
        data["tasks"][3]["area"] = generator.MARK_TEXT
    elif how == "a change to an unknown task":
        data["changes"][5]["task_id"] = store.new_id()
    elif how == "the same task twice":
        data["tasks"].append(data["tasks"][0])
    elif how == "a field of the wrong kind":
        data["tasks"][3]["text"] = {"nested": generator.MARK_TEXT}
    elif how == "a log that is not a log":
        data["changes"][5]["after"] = [generator.MARK_TEXT]
    elif how == "a task that disagrees with its log":
        data["tasks"][3]["text"] += " " + generator.MARK_TEXT
    elif how == "a missing change":
        del data["changes"][0]
    elif how == "no log at all":
        del data["changes"]
    elif how == "time on an unknown task":
        data["time"] = [
            {"task_id": store.new_id(), "start": "2026-12-20T08:00:00+00:00", "stop": None}
        ]
    elif how == "time that ends before it starts":
        data["time"] = [{"task_id": data["tasks"][0]["id"], "start": "2026-12-20T08:00:00+00:00",
                         "stop": "2026-12-20T07:00:00+00:00"}]  # fmt: skip
    elif how == "time that is not a span":
        data["time"] = [generator.MARK_TEXT]
    return data


@pytest.mark.parametrize(
    "how",
    ["another format", "a later version", "not an object", "a task without a field",
     "a task the table refuses", "a change to an unknown task", "the same task twice",
     "a field of the wrong kind", "a log that is not a log", "a task that disagrees with its log",
     "a missing change", "no log at all", "time on an unknown task",
     "time that ends before it starts", "time that is not a span"],
)  # fmt: skip
def test_a_damaged_export_restores_nothing_and_shows_no_data(demo, run, tmp_path, how):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    with db.session(home) as conn:
        file = tmp_path / "damaged.json"
        file.write_text(json.dumps(damaged(export.full(conn), how)))
    empty = tmp_path / "empty"
    run("init", home=empty)
    result = run("--debug", "tasks", "restore", str(file), home=empty)
    assert result.code == 2, how
    assert "mono: th" in result.err and "restore" not in result.out
    assert_clean(result.text, *generator.MARKERS, str(tmp_path))
    with db.session(empty) as conn:
        assert table(conn, "tasks") == [] and table(conn, "changes") == []  # all or nothing
        assert table(conn, "spans") == []


def test_a_file_that_is_not_an_export_is_refused_without_being_shown(home, run, tmp_path):
    scrap = tmp_path / "scrap.json"
    scrap.write_text(f"{{ not json {generator.MARK_TEXT}")
    for file in (scrap, tmp_path / "missing.json", tmp_path):
        result = run("tasks", "restore", str(file), home=home)
        assert result.code == 2
        assert_clean(result.text, generator.MARK_TEXT, str(tmp_path))


def test_an_export_cannot_be_written_into_a_repository_or_over_a_file(lived_in, run, tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    inside = run("tasks", "export", "--out", str(repo / "sub" / "tasks.json"), home=lived_in)
    assert inside.code == 2 and "outside every git repository" in inside.err
    assert not (repo / "sub" / "tasks.json").exists()

    elsewhere = tmp_path / "tasks.json"
    written = run("tasks", "export", "--out", str(elsewhere), home=lived_in)
    assert written.code == 0 and "to the file you named" in written.out
    assert str(tmp_path) not in written.text  # the command line is never echoed
    assert elsewhere.stat().st_mode & 0o777 == 0o600
    first = elsewhere.read_bytes()
    again = run("tasks", "export", "--out", str(elsewhere), home=lived_in)
    assert again.code == 2 and "does not overwrite" in again.err
    assert elsewhere.read_bytes() == first
    nowhere = run(
        "tasks", "export", "--out", str(tmp_path / "no" / "such" / "x.json"), home=lived_in
    )
    assert nowhere.code == 2 and "could not write" in nowhere.err


# --- Taskwarrior ----------------------------------------------------------------------


@pytest.fixture
def half_past_five(monkeypatch):
    """A local time zone five and a half hours ahead of UTC, whatever the machine has."""
    monkeypatch.setenv("TZ", "MONOTEST-5:30")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_the_taskwarrior_mapping(conn, half_past_five):
    series = store.new_id()
    plain = make(conn, "Call the bank", "personal", do_on=date(2026, 12, 24), tags=["money", "a/b"],
                 deadline=date(2026, 12, 31))  # fmt: skip
    parked = make(conn, "Learn to juggle", "personal", parked=True)
    weekly = make(conn, "Send the update", "work", do_on=TODAY, series=series,
                  repeat={"every": "week", "weekday": 4})  # fmt: skip
    undated = make(conn, "Sort the shed", "personal")
    dropped = make(conn, "Give up on this", "work", do_on=TODAY)
    store.act(conn, weekly, "done", CLI)
    store.act(conn, dropped, "drop", CLI)
    store.add(conn, "A slip", "work", CLI)
    store.undo(conn, CLI)  # void: left out
    got = {item["uuid"]: item for item in export.taskwarrior(conn)}
    [following] = set(got) - {plain, parked, weekly, undated, dropped}
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")[:9]  # today, in UTC

    assert got[plain] | {"entry": "", "modified": ""} == {
        "uuid": plain, "description": "Call the bank", "status": "pending", "project": "personal",
        "entry": "", "modified": "", "scheduled": "20261223T183000Z",  # local midnight, in UTC
        "due": "20261230T183000Z", "tags": ["money", "a/b"],
    }  # fmt: skip
    assert got[plain]["entry"].startswith(stamp) and len(got[plain]["entry"]) == 16
    assert got[parked]["wait"] == "99991230T000000Z" and "scheduled" not in got[parked]
    assert set(got[undated]) == {"uuid", "description", "status", "project", "entry", "modified"}
    assert (got[weekly]["status"], got[dropped]["status"]) == ("completed", "deleted")
    assert got[weekly]["entry"] <= got[weekly]["end"] <= got[weekly]["modified"]
    assert got[weekly]["mono_repeat"] == "every week on Friday"
    assert got[weekly]["mono_series"] == got[following]["mono_series"] == series
    assert got[following]["scheduled"] == "20261224T183000Z"  # Friday the 25th
    assert "recur" not in json.dumps(list(got.values()))  # Taskwarrior must not make instances


TASK = shutil.which("task")
NO_TASK = "Taskwarrior (`task`) is not installed here, so the real `task import` was not run"


@pytest.mark.skipif(TASK is None, reason=NO_TASK)
def test_a_real_task_import_accepts_the_taskwarrior_export(lived_in, run, tmp_path):
    # A throwaway Taskwarrior: its own empty config and data folder, nothing of anyone's.
    (tmp_path / "taskdata").mkdir()
    (tmp_path / "taskrc").write_text("")
    env = {
        "TASKRC": str(tmp_path / "taskrc"),
        "TASKDATA": str(tmp_path / "taskdata"),
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "TZ": os.environ.get("TZ", "UTC"),
    }

    def task(*args: str) -> subprocess.CompletedProcess:
        command = [TASK, "rc.confirmation=off", "rc.verbose=nothing", "rc.json.array=on", *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)

    assert run("tasks", "export", "--format", "taskwarrior", home=lived_in).code == 0
    [file] = (lived_in / "exports").glob("taskwarrior-*.json")
    ours = {item["uuid"]: item for item in json.loads(file.read_text())}
    with db.session(lived_in) as conn:
        expected = conn.execute("SELECT COUNT(*) FROM tasks WHERE status != 'void'").fetchone()[0]
    assert len(ours) == expected > 80

    for _ in range(2):  # a second import updates by uuid: nothing is doubled
        imported = task("import", str(file))
        assert imported.returncode == 0, imported.stderr
        assert "Warning" not in imported.stderr + imported.stdout
    theirs = {item["uuid"]: item for item in json.loads(task("export").stdout)}
    assert set(theirs) == set(ours)
    statuses = set()
    for uuid, item in ours.items():
        kept = theirs[uuid]
        statuses.add(item["status"])
        waiting = "wait" in item  # Taskwarrior 2 calls a waiting task "waiting", 3 "pending"
        assert kept["status"] in (("pending", "waiting") if waiting else (item["status"],))
        for name in ("description", "project", "entry", "end", "scheduled", "due", "wait",
                     "mono_repeat", "mono_series"):  # fmt: skip
            assert kept.get(name) == item.get(name), name
        assert sorted(kept.get("tags", [])) == sorted(item.get("tags", []))
    assert statuses == {"pending", "completed", "deleted"}
    assert any("mono_repeat" in item for item in ours.values())
    assert any("wait" in item for item in ours.values())
    assert any("tags" in item for item in ours.values())
    version = subprocess.run([TASK, "--version"], env=env, capture_output=True, text=True)
    print(f"Taskwarrior {version.stdout.strip()} accepted {len(ours)} tasks")


def test_restore_refuses_a_taskwarrior_export(lived_in, run, tmp_path):
    run("tasks", "export", "--format", "taskwarrior", home=lived_in)
    [file] = (lived_in / "exports").glob("taskwarrior-*.json")
    run("init", home=tmp_path / "empty")
    refused = run("tasks", "restore", str(file), home=tmp_path / "empty")
    assert refused.code == 2 and "not a mono tasks export" in refused.err


def test_errors_raised_by_restore_carry_no_values(conn):
    with pytest.raises(SafeError) as caught:
        export.restore(conn, {"format": "mono-tasks", "version": 1, "tasks": [{"id": "x"}]})
    assert caught.value.safe() == "that export is damaged or incomplete; nothing was restored"

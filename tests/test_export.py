"""The export: it reads back into an empty data home without loss."""

import json
import random
from datetime import timedelta

import pytest

from mono import demo as generator
from mono.core import clock, db
from mono.core.safe import SafeError
from mono.tasks import export, store
from tests.conftest import TODAY
from tests.test_leaks import assert_clean
from tests.test_lists import CLI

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
        tasks, changes = table(conn, "tasks"), table(conn, "changes")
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
        return data | {"version": export.VERSION + 1}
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
    return data


@pytest.mark.parametrize(
    "how",
    ["another format", "a later version", "not an object", "a task without a field",
     "a task the table refuses", "a change to an unknown task", "the same task twice",
     "a field of the wrong kind", "a log that is not a log", "a task that disagrees with its log",
     "a missing change", "no log at all"],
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


def test_an_export_from_when_mono_tracked_time_restores_without_the_time(demo, run, tmp_path):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    with db.session(home) as conn:
        data = export.full(conn) | {"version": 2, "time": [{"task_id": "x", "start": "y"}]}
    (tmp_path / "older.json").write_text(json.dumps(data))
    run("init", home=tmp_path / "empty")
    restored = run("tasks", "restore", str(tmp_path / "older.json"), home=tmp_path / "empty")
    assert restored.code == 0 and restored.out.startswith(f"Restored {len(data['tasks'])} tasks")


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


def test_errors_raised_by_restore_carry_no_values(conn):
    with pytest.raises(SafeError) as caught:
        export.restore(conn, {"format": "mono-tasks", "version": 1, "tasks": [{"id": "x"}]})
    assert caught.value.safe() == "that export is damaged or incomplete; nothing was restored"

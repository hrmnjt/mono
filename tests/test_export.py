"""The export: v4 reads back without loss, and v1-v3 exports upgrade cleanly."""

import json
import random
from datetime import timedelta

import pytest

from mono import demo as generator
from mono.core import clock, db
from mono.core.safe import SafeError
from mono.tasks import export, store
from mono.tasks import settings as cfg
from tests.conftest import TODAY
from tests.test_leaks import assert_clean
from tests.test_places import CLI

WEB = "user:web"


def table(conn, name: str) -> list[tuple]:
    return [tuple(row) for row in conn.execute(f"SELECT rowid, * FROM {name} ORDER BY rowid")]


@pytest.fixture
def lived_in(demo, monkeypatch):
    home = demo
    rng = random.Random(7)
    with db.session(home) as conn:
        cfg.set_value(conn, "life", 9)
        cfg.set_flag(conn, "dim", False)
        store.add(conn, "Ring Zoë about the “flat” 🚲 [[lease]] <b>&amp;", WEB, tags=["personal"])
        slip = store.add(conn, "Added by mistake", WEB, tags=["work"])
        store.undo(conn, WEB)
        for day in range(15):
            monkeypatch.setattr(clock, "today", lambda day=day: TODAY + timedelta(days=day))
            store.open_day(conn, TODAY + timedelta(days=day))
            open_now = [
                row["id"] for row in conn.execute("SELECT id FROM tasks WHERE status = 'open'")
            ]
            closed = [
                row["id"]
                for row in conn.execute("SELECT id FROM tasks WHERE closed_on IS NOT NULL")
            ]
            for task_id in rng.sample(open_now, min(4, len(open_now))):
                action = rng.choice(("done", "drop", "park", "today"))
                store.act(conn, task_id, action, WEB)
            if closed and day % 3 == 0:
                store.act(conn, rng.choice(closed), "reopen", CLI)
            if day % 4 == 0:
                store.undo(conn, CLI)
            if day % 8 == 0:
                store.redo(conn, WEB)
            if day % 5 == 0 and open_now:
                tid = rng.choice(open_now)
                store.add_step(conn, tid, f"Check item {day}", WEB)
        assert store.get(conn, slip).status == "void"
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=15))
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
        assert table(conn, "tasks") == tasks
        assert table(conn, "changes") == changes
        assert store.seen_days(conn) == store.seen_days(first)
        assert cfg.values(conn) == cfg.values(first)
        assert cfg.flags(conn) == cfg.flags(first)
        assert store.replay(conn) == store.snapshot(conn)
        assert export.full(conn) | {"exported": None} == export.full(first) | {"exported": None}
        assert store.undo(conn, CLI) == store.undo(first, CLI)
        assert store.snapshot(conn) == store.snapshot(first)
    assert run("doctor", home=second).code == 0


def test_an_export_from_before_the_rebuild_restores_and_upgrades_cleanly(run, tmp_path):
    """A v3 export (with area, no num/steps) restores into an empty store without loss."""
    tid1, tid2 = store.new_id(), store.new_id()
    legacy = {
        "format": "mono-tasks",
        "version": 3,
        "exported": "2026-12-20T10:00:00+00:00",
        "tasks": [
            {
                "id": tid1,
                "text": "Renew the passport",
                "area": "personal",
                "status": "open",
                "do_on": "2026-12-21",
                "parked": False,
                "deadline": "2026-12-24",
                "repeat": None,
                "repeat_phrase": None,
                "series": None,
                "tags": ["travel"],
                "source": "manual",
                "source_key": None,
                "closed_on": None,
            },
            {
                "id": tid2,
                "text": "Learn to sail",
                "area": "work",
                "status": "open",
                "do_on": None,
                "parked": True,
                "deadline": None,
                "repeat": None,
                "repeat_phrase": None,
                "series": None,
                "tags": [],
                "source": "manual",
                "source_key": None,
                "closed_on": None,
            },
        ],
        "changes": [
            {
                "seq": 1,
                "at": "2026-12-20T09:00:00+00:00",
                "task_id": tid1,
                "kind": "create",
                "before": None,
                "after": {
                    "text": "Renew the passport",
                    "area": "personal",
                    "status": "open",
                    "do_on": "2026-12-21",
                    "parked": 0,
                    "deadline": "2026-12-24",
                    "repeat": None,
                    "repeat_phrase": None,
                    "series": None,
                    "tags": '["travel"]',
                    "source": "manual",
                    "source_key": None,
                    "closed_on": None,
                },
                "source": "user:web",
                "grp": store.new_id(),
                "undoes": None,
            },
            {
                "seq": 2,
                "at": "2026-12-20T09:05:00+00:00",
                "task_id": tid2,
                "kind": "create",
                "before": None,
                "after": {
                    "text": "Learn to sail",
                    "area": "work",
                    "status": "open",
                    "do_on": None,
                    "parked": 1,
                    "deadline": None,
                    "repeat": None,
                    "repeat_phrase": None,
                    "series": None,
                    "tags": "[]",
                    "source": "manual",
                    "source_key": None,
                    "closed_on": None,
                },
                "source": "user:web",
                "grp": store.new_id(),
                "undoes": None,
            },
        ],
    }
    path = tmp_path / "legacy-v3.json"
    path.write_text(json.dumps(legacy))
    empty = tmp_path / "empty"
    assert run("init", home=empty).code == 0
    res = run("tasks", "restore", str(path), home=empty)
    assert res.code == 0 and "Restored 2 tasks" in res.out
    with db.session(empty) as conn:
        t1, t2 = store.get(conn, tid1), store.get(conn, tid2)
        assert t1.num == 1 and set(t1.tags) == {"travel", "personal"}
        assert t2.num == 2 and t2.tags == ("work",) and t2.parked and t2.parked_by == "hand"
        assert store.replay(conn) == store.snapshot(conn)
    assert run("doctor", home=empty).code == 0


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
        del data["tasks"][3]["num"]
    elif how == "a task the table refuses":
        data["tasks"][3]["status"] = generator.MARK_TEXT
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
    [
        "another format",
        "a later version",
        "not an object",
        "a task without a field",
        "a task the table refuses",
        "a change to an unknown task",
        "the same task twice",
        "a field of the wrong kind",
        "a log that is not a log",
        "a task that disagrees with its log",
        "a missing change",
        "no log at all",
    ],
)
def test_a_damaged_export_restores_nothing_and_shows_no_data(demo, run, tmp_path, how):
    home = demo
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
        assert table(conn, "tasks") == [] and table(conn, "changes") == []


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
    assert str(tmp_path) not in written.text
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

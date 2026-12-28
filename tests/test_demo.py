"""The demo generator: seeded, and with a row for every page."""

import os
import tempfile
from pathlib import Path

import pytest

from mono import demo as generator
from mono.core import db
from mono.core.home import in_git_work_tree
from mono.core.safe import SafeError
from mono.tasks import store
from tests.conftest import TODAY


def tasks(home: Path) -> list[tuple]:
    """What every task says, without the ids, which are new each time."""
    with db.session(home) as conn:
        rows = conn.execute("SELECT text, area, status, do_on, tags FROM tasks ORDER BY rowid")
        return [tuple(row) for row in rows]


def test_the_same_seed_and_day_make_the_same_tasks(tmp_path):
    first = generator.build(tmp_path / "a", seed=7, today=TODAY)
    again = generator.build(tmp_path / "b", seed=7, today=TODAY)
    other = generator.build(tmp_path / "c", seed=8, today=TODAY)
    assert tasks(first) == tasks(again)
    assert tasks(first) != tasks(other)


def test_demo_data_is_refused_inside_a_work_tree_and_in_a_used_folder(tmp_path, run):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    inside = run("demo", repo / "demo")
    assert inside.code == 2 and "git work tree" in inside.err
    assert not (repo / "demo").exists()
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "something").write_text("x")
    assert run("demo", tmp_path / "used").code == 2
    assert run("demo", tmp_path / "home").code == 0
    assert run("demo", tmp_path / "home").code == 2  # nor into a data home that is there


def test_the_command_says_what_to_do_next(tmp_path, run):
    result = run("demo", tmp_path / "demo", "--seed", "3")
    assert result.code == 0
    assert f"export MONO_HOME={tmp_path / 'demo'}" in result.out and "mono serve" in result.out
    assert run("doctor", home=tmp_path / "demo").code == 0


def test_every_marker_is_planted_where_real_data_would_be(demo):
    with db.session(demo) as conn:
        texts = " ".join(row["text"] for row in conn.execute("SELECT text FROM tasks"))
        tags = " ".join(row["tags"] for row in conn.execute("SELECT tags FROM tasks"))
    assert generator.MARK_TEXT in texts and generator.MARK_TAG in tags


def test_every_page_has_something_on_it(demo, run):
    with db.session(demo) as conn:
        found = store.lists(conn, TODAY)
        assert all(found[name] for name in store.LISTS)
        assert {task.status for task in store.closed(conn, TODAY)} == {"done", "dropped"}
        soon = [
            t
            for name in store.LISTS
            for t in found[name]
            if store.deadline_in(t, TODAY) is not None
        ]
        assert len(soon) == 2
        repeating = [t for name in store.LISTS for t in found[name] if t.repeat]
        assert len(repeating) == len(generator.REPEATS) + 1  # one open task for each series
        backlog = "SELECT count(*) FROM changes WHERE source = 'import'"
        assert conn.execute(backlog).fetchone()[0] > 40  # it came in as one decision
        groups = "SELECT count(DISTINCT grp) FROM changes WHERE source = 'import'"
        assert conn.execute(groups).fetchone()[0] == 1
    assert run("doctor", home=demo).code == 0


# --- the cases: each shape that is there whatever the seed, by name ----------------------


@pytest.mark.parametrize("case", generator.CASES, ids=lambda case: case.__name__)
def test_every_case_builds_by_itself(tmp_path, run, case):
    asked = generator.Demo(TODAY)
    case(asked)
    assert asked.backlog or asked.tasks, "a case plants a task in the backlog or in mono itself"
    assert (case.__doc__ or "").strip(), "a case says in its docstring what the shape is"
    home = generator.build(tmp_path / "demo", seed=1, today=TODAY, cases=(case,))
    assert run("doctor", home=home).code == 0
    with db.session(home) as conn:
        texts = {row["text"] for row in conn.execute("SELECT text FROM tasks")}
        assert {new["text"] for new in asked.backlog} | {text for text, *_ in asked.tasks} <= texts
        assert db.sound(conn)


# --- kept ready for the development tool: the same data, in a temp folder ---------------


def open_tasks(home: Path) -> int:
    with db.session(home) as conn:
        return sum(len(found) for found in store.lists(conn, TODAY).values())


def test_ready_builds_the_folder_as_a_data_home(tmp_path, run):
    folder = tmp_path / "scratch"
    assert generator.ready(folder, generator.SEED, TODAY) == (folder, "built")
    with db.session(folder) as conn:
        assert all(store.lists(conn, TODAY).values())  # every list has a row
    assert run("doctor", home=folder).code == 0


def test_what_was_changed_is_kept_until_it_is_reset(tmp_path, run):
    folder = tmp_path / "scratch"
    home, _ = generator.ready(folder, generator.SEED, TODAY)
    before = open_tasks(home)
    assert run("tasks", "add", "Sharpen the pencils", "--area", "work", home=home).code == 0
    assert generator.ready(folder, generator.SEED, TODAY) == (home, "kept")
    assert open_tasks(home) == before + 1
    assert generator.ready(folder, generator.SEED, TODAY, reset=True) == (home, "built")
    assert open_tasks(home) == before


def test_a_folder_that_is_not_its_owners_is_left_alone(tmp_path, monkeypatch):
    folder, elsewhere = tmp_path / "scratch", tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "kept").write_text("x")
    folder.symlink_to(elsewhere, target_is_directory=True)  # a link someone put in its place
    for reset in (False, True):
        with pytest.raises(SafeError, match="not a folder of yours"):
            generator.ready(folder, generator.SEED, TODAY, reset)
    assert folder.is_symlink() and [path.name for path in elsewhere.iterdir()] == ["kept"]
    folder.unlink()

    home, _ = generator.ready(folder, generator.SEED, TODAY)  # a real folder, and then
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)  # it is someone else's
    for reset in (False, True):
        with pytest.raises(SafeError, match="not a folder of yours"):
            generator.ready(folder, generator.SEED, TODAY, reset)
    assert (home / "config.toml").is_file()


def test_a_build_that_stops_part_way_leaves_nothing_behind(tmp_path, monkeypatch):
    def stop(*asked, **how):
        raise KeyboardInterrupt

    monkeypatch.setattr(store, "add", stop)
    with pytest.raises(KeyboardInterrupt):
        generator.ready(tmp_path / "scratch", generator.SEED, TODAY)
    assert not (tmp_path / "scratch").exists()


def test_data_this_code_cannot_open_is_built_again(tmp_path):
    folder = tmp_path / "scratch"
    home, _ = generator.ready(folder, generator.SEED, TODAY)
    before = open_tasks(home)
    with db.session(home) as conn:
        conn.execute("PRAGMA user_version = 999")  # written by a mono that is newer than this
    assert generator.ready(folder, generator.SEED, TODAY) == (home, "rebuilt")
    assert open_tasks(home) == before
    with db.session(home) as conn:
        assert db.version(conn) == len(db.MIGRATIONS)

    (home / "config.toml").unlink()  # a folder that is there and is no data home
    assert generator.ready(folder, generator.SEED, TODAY) == (home, "rebuilt")
    assert generator.ready(folder, generator.SEED, TODAY) == (home, "kept")


def test_the_folder_is_a_temp_folder_that_belongs_to_this_copy_of_the_code():
    folder = generator.scratch()
    assert folder.parent == Path(tempfile.gettempdir())
    assert folder.name.startswith(f"mono-dev-{os.getuid()}-")
    assert folder == generator.scratch()
    assert not in_git_work_tree(folder)

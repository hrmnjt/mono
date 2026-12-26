"""The demo generator: seeded, complete, and shaped like the real notes are said to be."""

import hashlib
import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest

from mono import demo as generator
from mono.core import db
from mono.core.home import in_git_work_tree
from mono.core.safe import SafeError
from mono.tasks import importer, store
from mono.web import app as web
from tests.conftest import TODAY


def contents(folder: Path) -> dict[str, str]:
    return {
        str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*.md"))
    }


def test_the_same_seed_and_day_write_the_same_notes(tmp_path):
    _, first = generator.build(tmp_path / "a", seed=7, today=TODAY)
    _, again = generator.build(tmp_path / "b", seed=7, today=TODAY)
    _, other = generator.build(tmp_path / "c", seed=8, today=TODAY)
    assert contents(first) == contents(again)
    assert contents(first) != contents(other)
    assert len(contents(first)) == generator.DAYS + 2


def test_demo_data_is_refused_inside_a_work_tree_and_in_a_used_folder(tmp_path, run):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    inside = run("demo", repo / "demo")
    assert inside.code == 2 and "git work tree" in inside.err
    assert not (repo / "demo").exists()
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "something").write_text("x")
    assert run("demo", tmp_path / "used").code == 2


def test_the_command_says_what_to_do_next(tmp_path, run):
    result = run("demo", tmp_path / "demo", "--seed", "3")
    assert result.code == 0
    assert f"export MONO_HOME={tmp_path / 'demo' / 'home'}" in result.out
    assert "mono tasks import --apply" in result.out
    assert run("doctor", home=tmp_path / "demo" / "home").code == 0


def test_the_notes_have_the_shapes_and_proportions_in_the_spec(demo):
    home, notes = demo
    daily = sorted((notes / "daily").glob("2*.md"))
    assert len(daily) == 200
    assert daily[-1].name == f"{TODAY:%Y%m%d}.md"
    text = "\n".join(path.read_text() for path in notes.rglob("*.md"))
    with db.session(home) as conn:
        planned = importer.plan(conn, importer.settings(home))
    finished = sum(counts["finished"] for counts in planned.files.values())
    unread = [reason for _, reason, _ in planned.notes if reason in importer.UNREAD]
    no_rule = [reason for _, reason, _ in planned.notes if reason in importer.NO_RULE]
    still_open = len(planned.create) + len(unread)
    tagged = finished + still_open
    shapes = planned.shapes

    assert 500 <= tagged <= 750  # about 600 tagged lines
    assert 0.06 <= still_open / tagged <= 0.18  # roughly one in ten is open
    assert 0.2 <= shapes["without a day"] / still_open <= 0.45  # a third have no day
    assert 650 <= shapes["untagged checkboxes"] <= 950  # about 800 checklist lines
    assert shapes["checkboxes inside code fences"] >= 3
    assert shapes["indented with a tab"] >= 2
    assert shapes["with a link"] >= 2
    assert shapes["ending in a space"] >= 2
    assert shapes["same content twice in one file"] >= 1
    assert shapes["dropped priority"] >= 1
    assert sorted(unread) == ["areas", "date", "field", "mark", "mark"]
    assert re.search(r"^\t- \[ \] .* #\w+", text, re.M), "a tab-indented task"
    assert re.search(r"- \[ \] Review the #work budget draft", text), "a tag mid-text"
    assert "🔁 every fortnight" in text, "an unknown repeat phrase"
    assert sorted(no_rule) == ["noday", "phrase"]  # both still come in, without a rule
    assert sum(1 for line in planned.create if line.rule) == len(generator.REPEATS)
    assert "-02-30" in text, "an impossible date"
    assert (
        "\r\n"
        in (notes / "daily" / f"{TODAY.replace(day=TODAY.day - 2):%Y%m%d}.md").read_bytes().decode()
    )
    for _, phrase, _ in generator.REPEATS:  # each a finished line and its open successor
        assert len(re.findall(rf"- \[[ x]\] .* 🔁 {phrase} 📅", text)) == 2
    assert all(line.area == "personal" for line in planned.create if line.phrase)


def test_every_marker_is_planted_where_real_data_would_be(demo):
    home, notes = demo
    text = "\n".join(path.read_text() for path in notes.rglob("*.md"))
    for marker in (generator.MARK_TEXT, generator.MARK_LINE, generator.MARK_TAG,
                   generator.MARK_PHRASE):  # fmt: skip
        assert marker in text
    assert generator.MARK_FILE in (home / "config.toml").read_text()
    assert (notes / "lists" / f"{generator.MARK_FILE}.md").is_file()


def test_every_page_has_something_on_it_after_the_import(demo, run):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    with db.session(home) as conn:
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
    assert run("doctor", home=home).code == 0


# --- the cases: each shape that is there whatever the seed, by name ----------------------


def planted(case) -> generator.Demo:
    """What one case plants."""
    demo = generator.Demo(TODAY)
    case(demo)
    return demo


@pytest.mark.parametrize("case", generator.CASES, ids=lambda case: case.__name__)
def test_every_case_builds_and_imports_by_itself(tmp_path, run, case):
    asked = planted(case)
    assert asked.notes or asked.tasks, "a case plants a line in the notes or a task in mono"
    assert (case.__doc__ or "").strip(), "a case says in its docstring what the shape is"
    home, notes = generator.build(tmp_path / "demo", seed=1, today=TODAY, cases=(case,))
    for ago, lines in asked.notes.items():  # each line is in the note for its day, as written
        note = notes / "daily" / f"{asked.day(-ago):%Y%m%d}.md"
        assert note.read_bytes().decode().splitlines()[-len(lines) :] == lines
    assert run("tasks", "import", "--apply", home=home).code == 0
    assert run("doctor", home=home).code == 0
    with db.session(home) as conn:
        texts = {row["text"] for row in conn.execute("SELECT text FROM tasks")}
        assert {text for text, *_ in asked.tasks} <= texts
        assert db.sound(conn)
    assert run("tasks", "import", home=home).code == 0  # and a second import reads it again


def test_the_cases_have_names_of_their_own_and_the_demo_holds_them_all(demo):
    _, notes = demo
    names = [case.__name__ for case in generator.CASES]
    assert len(set(names)) == len(names) >= 20
    text = "\n".join(path.read_bytes().decode() for path in (notes / "daily").glob("2*.md"))
    for case in generator.CASES:
        for lines in planted(case).notes.values():
            assert all(line in text for line in lines), case.__name__


def test_a_new_case_is_one_function_at_the_end_of_the_list(tmp_path):
    def two_days_ago_and_a_kettle(demo: generator.Demo) -> None:
        """A line in the note of two days ago, and a task put in someday."""
        demo.note(2, f"- [ ] Ring the surgery #personal 📅 {demo.today}")
        demo.task("Buy a new kettle", "personal", then="park")

    _, before = generator.build(tmp_path / "a", seed=1, today=TODAY)
    more = (*generator.CASES, two_days_ago_and_a_kettle)
    home, after = generator.build(tmp_path / "b", seed=1, today=TODAY, cases=more)
    was, now = contents(before), contents(after)
    changed = {name for name in now if was[name] != now[name]}
    assert changed == {f"daily/{TODAY - timedelta(days=2):%Y%m%d}.md"}  # and nothing else moved
    with db.session(home) as conn:
        kettle = conn.execute("SELECT * FROM tasks WHERE text = 'Buy a new kettle'").fetchone()
        assert store.Task.from_row(kettle).parked
        created = importer.plan(conn, importer.settings(home)).create
    assert [line.area for line in created if line.text == "Ring the surgery"] == ["personal"]


def test_a_case_cannot_plant_into_a_note_the_demo_does_not_write():
    demo = generator.Demo(TODAY)
    for ago in (-1, generator.DAYS):
        with pytest.raises(SafeError, match="does not write"):
            demo.note(ago, "- [ ] Too far away #work")
    demo.note(generator.DAYS - 1, "- [ ] The oldest note #work")


# --- `mono dev`: the same invented data, in a temp folder of its own, imported and served ---


@pytest.fixture
def dev(tmp_path, monkeypatch):
    """Where `mono dev` keeps its data, moved into this test's folder; nothing really serves."""
    folder, served = tmp_path / "scratch", []

    class Server:
        def __init__(self, home: Path, port: int) -> None:
            served.append((home, port))

        def run(self) -> None:
            pass

    monkeypatch.setattr(generator, "scratch", lambda: folder)
    monkeypatch.setattr(web, "server", Server)
    return folder, served


def open_tasks(home: Path) -> int:
    with db.session(home) as conn:
        return sum(len(found) for found in store.lists(conn, TODAY).values())


def test_dev_builds_imports_and_serves_in_one_step(dev, run):
    folder, served = dev
    result = run("dev")
    assert result.code == 0
    assert served == [(folder / "home", web.DEV_PORT)]
    assert web.DEV_PORT != web.DEFAULT_PORT  # it never meets a mono that serves a real data home
    assert f"export MONO_HOME={folder / 'home'}" in result.out
    assert str(folder / "home" / "detail.log") in result.out  # where to read a failure in full
    assert f"http://127.0.0.1:{web.DEV_PORT}/" in result.out
    with db.session(folder / "home") as conn:  # the notes are in: every list has a row
        assert all(store.lists(conn, TODAY).values())
        assert conn.execute("SELECT count(*) FROM changes WHERE source = 'import'").fetchone()[0]
    assert run("doctor", home=folder / "home").code == 0
    assert run("dev", "--port", "8400").code == 0
    assert served[-1] == (folder / "home", 8400)


def test_dev_keeps_what_was_changed_until_it_is_reset(dev, run):
    folder, _ = dev
    assert run("dev").code == 0
    before = open_tasks(folder / "home")
    assert (
        run("tasks", "add", "Sharpen the pencils", "--area", "work", home=folder / "home").code == 0
    )
    assert run("dev").code == 0
    assert open_tasks(folder / "home") == before + 1
    assert run("dev", "--reset").code == 0
    assert open_tasks(folder / "home") == before


def test_dev_never_reads_or_touches_a_real_data_home(dev, home, run, monkeypatch):
    folder, served = dev
    kept = {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}
    monkeypatch.setenv("MONO_HOME", str(home))
    assert run("dev").code == 0
    assert served == [(folder / "home", web.DEV_PORT)]
    refused = run("dev", home=home)  # named outright, it is refused, not ignored
    assert refused.code == 2 and "--home" in refused.err
    assert len(served) == 1
    assert kept == {path.name: path.read_bytes() for path in home.iterdir() if path.is_file()}


def test_dev_leaves_alone_a_folder_that_is_not_its_owners(dev, tmp_path, run, monkeypatch):
    folder, served = dev
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "kept").write_text("x")
    folder.symlink_to(elsewhere, target_is_directory=True)  # a link someone put in its place
    for argv in (("dev",), ("dev", "--reset")):
        refused = run(*argv)
        assert refused.code == 2 and "not a folder of yours" in refused.err
    assert folder.is_symlink() and [path.name for path in elsewhere.iterdir()] == ["kept"]
    folder.unlink()

    assert run("dev").code == 0  # a real folder, and then it is someone else's
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    for argv in (("dev",), ("dev", "--reset")):
        refused = run(*argv)
        assert refused.code == 2 and "not a folder of yours" in refused.err
    assert (folder / "home" / "config.toml").is_file()
    assert len(served) == 1


def test_a_dev_build_that_stops_part_way_leaves_nothing_behind(dev, run, monkeypatch):
    folder, served = dev

    def stop(conn, planned):
        raise KeyboardInterrupt

    monkeypatch.setattr(importer, "apply", stop)
    assert run("dev").code == 130
    assert not folder.exists() and not served


def test_dev_data_from_a_newer_mono_is_not_opened_and_a_reset_replaces_it(dev, run):
    folder, served = dev
    assert run("dev").code == 0
    with db.session(folder / "home") as conn:
        conn.execute("PRAGMA user_version = 999")
    refused = run("dev")
    assert refused.code == 2 and "mono dev --reset" in refused.err
    assert len(served) == 1
    assert run("dev", "--reset").code == 0
    assert len(served) == 2

    (folder / "home" / "config.toml").unlink()  # a folder that is there and is no data home
    refused = run("dev")
    assert refused.code == 2 and "mono dev --reset" in refused.err


def test_the_dev_folder_is_a_temp_folder_that_belongs_to_this_copy_of_the_code():
    folder = generator.scratch()
    assert folder.parent == Path(tempfile.gettempdir())
    assert folder.name.startswith(f"mono-dev-{os.getuid()}-")
    assert folder == generator.scratch()
    assert not in_git_work_tree(folder)

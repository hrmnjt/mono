"""The demo generator: seeded, complete, and shaped like the real notes are said to be."""

import hashlib
import re
from pathlib import Path

from mono import demo as generator
from mono.core import db
from mono.tasks import importer, store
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

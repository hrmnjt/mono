"""Acceptance test 3: importing from the notes."""

import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from mono.core import db
from mono.core.safe import SafeError
from mono.tasks import importer, store
from tests.conftest import TODAY

CONFIG = importer.Settings(
    folder=Path("/nowhere"),
    daily="daily",
    extra=(),
    areas={"work": "work", "job": "work", "personal": "personal"},
    repeating="recurring",
    repeating_area="personal",
)


def tree(folder: Path) -> dict[str, str]:
    """Every file under a folder with a hash of its bytes, and when it was last written."""
    return {
        str(path.relative_to(folder)): f"{hashlib.sha256(path.read_bytes()).hexdigest()} "
        f"{path.stat().st_mtime_ns}"
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def scan(text: str) -> tuple[list[importer.Line], Counter]:
    shapes = Counter()
    return importer._scan("daily/20261221.md", text, CONFIG, shapes), shapes


def one(text: str) -> importer.Line:
    [line] = scan(text)[0]
    return line


def imported(home: Path) -> list[store.Task]:
    with db.session(home) as conn:
        rows = conn.execute("SELECT * FROM tasks WHERE source_key IS NOT NULL ORDER BY rowid")
        return [store.Task.from_row(row) for row in rows]


def block(output: str, title: str) -> list[str]:
    """The indented lines under a heading of the import report."""
    lines = output.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(title))
    out = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        out.append(line)
    return out


# --- the three guarantees -----------------------------------------------------------


def test_a_dry_run_writes_nothing(demo, run):
    home, notes = demo
    before_home, before_notes = tree(home), tree(notes)
    result = run("tasks", "import", home=home)
    assert result.code == 0
    assert "This was a dry run: nothing was written." in result.out
    assert tree(home) == before_home
    assert tree(notes) == before_notes
    assert imported(home) == []


def test_apply_creates_exactly_what_the_dry_run_listed(demo, run):
    home, notes = demo
    dry = run("tasks", "import", home=home).out
    listed = block(dry, "Would create (")
    assert len(listed) > 50
    applied = run("tasks", "import", "--apply", home=home).out
    assert block(applied, "Created (") == listed

    tasks = imported(home)
    assert len(tasks) == len(listed)
    for task, line in zip(tasks, listed, strict=True):
        origin = json.loads(task.source)
        day = task.do_on.isoformat() if task.do_on else "no day"
        assert line == (
            f"  {task.area:<8}  {day:<10}  {task.text}  [{origin['file']}:{origin['line']}]"
        )
        assert task.status == "open" and not task.parked
    with db.session(home) as conn:
        log = conn.execute("SELECT DISTINCT source, grp FROM changes WHERE source = 'import'")
        assert len(log.fetchall()) == 1, "one import is one group"


def test_a_second_apply_creates_nothing(demo, run):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    before = tree(home)
    again = run("tasks", "import", "--apply", home=home)
    assert "Created 0 tasks" in again.out
    assert block(again.out, "Created (") == []
    assert tree(home) == before
    assert block(run("tasks", "import", home=home).out, "Would create (") == []


def test_the_notes_are_never_written(demo, run):
    home, notes = demo
    before = tree(notes)
    for command in (["tasks", "import"], ["tasks", "import", "--apply"], ["report"], ["doctor"]):
        assert run(*command, home=home).code == 0
    assert tree(notes) == before


def test_untagged_lines_and_lines_in_code_fences_are_ignored(demo, run):
    home, notes = demo
    text = "\n".join(path.read_text() for path in notes.rglob("*.md"))
    assert "An example inside a code block" in text
    assert "- [ ] Pack " in text and "- [ ] Buy stamps" in text
    run("tasks", "import", "--apply", home=home)
    texts = " | ".join(task.text for task in imported(home))
    for ignored in ("code block", "Pack ", "Buy ", "Get ready", "Errands", "not a daily note"):
        assert ignored not in texts


def test_the_calendar_emoji_never_becomes_a_deadline(demo, run):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    tasks = imported(home)
    assert all(task.deadline is None for task in tasks)
    by_text = {task.text: task for task in tasks}
    assert by_text["Sort out the backlog"].do_on == date(2026, 11, 2)
    assert by_text["Pay the electricity bill"].do_on == date(2027, 1, 1)
    undated = [task for task in tasks if task.do_on is None]
    assert len(undated) > 15
    with db.session(home) as conn:
        comb = {task.id for task in store.lists(conn, TODAY)["comb"]}
    assert all(task.id in comb and not task.parked for task in undated)


def test_one_undo_takes_a_whole_import_back(demo, run):
    home, _ = demo
    run("tasks", "import", "--apply", home=home)
    count = len(imported(home))
    assert run("tasks", "undo", home=home).out == f"Undid the import of {count} tasks.\n"
    assert all(task.status == "void" for task in imported(home))
    assert run("tasks", "redo", home=home).out == f"Redid the import of {count} tasks.\n"
    assert all(task.status == "open" for task in imported(home))
    run("tasks", "undo", home=home)
    assert f"Created {count} tasks" in run("tasks", "import", "--apply", home=home).out


# --- reading a line -----------------------------------------------------------------


def test_the_shapes_in_the_spec():
    lines, shapes = scan(
        "- [ ] Renew the car registration #personal 📅 2026-12-20\n"
        "- [x] Reply to the vendor about the contract #work 📅 2026-12-01 ✅ 2026-12-03\n"
        "- [ ] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-01-01\n"
        "- [ ] Read the [[onboarding guide]] and [the form](https://example.com/form) #work\n"
        "    - [ ] Book the venue #personal 📅 2026-12-22\n"
        "- [ ] Sort out the backlog #work #cleaning ⏫ 📅 2026-11-02\n"
    )
    got = [(l.mark, l.text, l.area, l.tags, l.day, l.phrase, l.problem) for l in lines]  # noqa: E741
    assert got == [
        (" ", "Renew the car registration", "personal", (), date(2026, 12, 20), None, None),
        ("x", "", "", (), None, None, None),
        (" ", "Pay the electricity bill", "personal", (), date(2027, 1, 1),
         "every month on the 1st", None),
        (" ", "Read the [[onboarding guide]] and [the form](https://example.com/form)", "work",
         (), None, None, None),
        (" ", "Book the venue", "personal", (), date(2026, 12, 22), None, None),
        (" ", "Sort out the backlog", "work", ("cleaning",), date(2026, 11, 2), None, None),
    ]  # fmt: skip
    assert shapes["dropped priority"] == 1
    assert shapes["with a link"] == 1


@pytest.mark.parametrize(
    ("line", "text", "area", "tags"),
    [
        ("- [ ] Review the #work budget 📅 2026-12-20", "Review the budget", "work", ()),
        ("- [ ] Fix the #cleaning pile #work", "Fix the #cleaning pile", "work", ("cleaning",)),
        ("- [ ] Shout #WORK", "Shout", "work", ()),
        ("- [ ] Other word for it #job #Errand #errand", "Other word for it", "work", ("Errand",)),
        ("- [ ] Trailing space #personal ", "Trailing space", "personal", ()),
        ("\t\t- [ ] Under a bullet #work", "Under a bullet", "work", ()),
        ("* [ ] Starred #work", "Starred", "work", ()),
        ("+ [ ] Plussed #work", "Plussed", "work", ()),
        ("12. [ ] Numbered #work", "Numbered", "work", ()),
        ("3) [ ] Bracketed #work", "Bracketed", "work", ()),
        ("> - [ ] Quoted #work", "Quoted", "work", ()),
        ("- [ ] Variation selector #work 📅️ 2026-12-20", "Variation selector", "work", ()),
        ("- [ ] Tag between fields #work ⏫ #later 📅 2026-12-20", "Tag between fields", "work",
         ("later",)),
        ("- [ ] With a block link #work 📅 2026-12-20 ^abc-1", "With a block link", "work", ()),
        ("- [ ] Depends #work 🆔 a1b2 ⛔ c3d4,e5f6 🏁 delete", "Depends", "work", ()),
        ("- [ ] Many dates #work ➕ 2026-11-30 🛫 2026-12-01 ⏳ 2026-12-02 📅 2026-12-20",
         "Many dates", "work", ()),
        ("- [ ] See [the page](https://example.com/a#b) #work", "See [the page](https://example.com/a#b)",
         "work", ()),
        ("- [ ] Costs #1 priority #work", "Costs #1 priority", "work", ()),
    ],
)  # fmt: skip
def test_text_area_and_tags(line, text, area, tags):
    got = one(line)
    assert (got.text, got.area, got.tags, got.problem) == (text, area, tags, None)
    assert got.day in (None, date(2026, 12, 20))


@pytest.mark.parametrize(
    "line",
    [
        "- [ ] No tag at all 📅 2026-12-20",
        "- [ ] Repeating but untagged 🔁 every week",
        "- [ ] A nested tag is not the area #work/project",
        "- [ ] A link, not a tag [x](https://example.com/a#work)",
        "- [ ]No space after the box #work",
        "- Not a checkbox #work",
        "Plain prose that mentions #work",
        "- [] Empty brackets #work",
    ],
)
def test_lines_that_are_not_tasks(line):
    assert scan(line)[0] == []


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("- [ ] Collect the parcel #personal 📅 2026-02-30", "date"),
        ("- [ ] Thirteenth month #work 📅 2026-13-01", "date"),
        ("- [ ] A word for a date #work 📅 tomorrow", "field"),
        ("- [ ] Another format #work 📅 20/12/2026", "field"),
        ("- [ ] Move the 📅 2026-12-01 meeting #work", "field"),
        ("- [/] In progress #work", "mark"),
        ("- [-] Cancelled #work", "mark"),
        ("- [X] Capital #work", "mark"),
        ("- [ ] Both #work #personal", "areas"),
        ("- [ ] #work 📅 2026-12-20", "empty"),
    ],
)
def test_lines_mono_cannot_read_say_why(line, problem):
    assert one(line).problem == problem
    assert problem in importer.UNREAD


def test_fields_that_are_dropped_are_counted():
    _, shapes = scan(
        "- [ ] A #work ⏫ ➕ 2026-11-30 🛫 2026-12-01 ⏳ 2026-12-02 📅 2026-12-20\n"
        "- [ ] B #work 🔽 🆔 abc ^block\n"
        "- [x] C #work ⏫ ✅ 2026-12-01\n"  # finished lines are not read
    )
    dropped = {key: n for key, n in shapes.items() if key.startswith("dropped")}
    assert dropped == {
        "dropped priority": 2, "dropped created": 1, "dropped start": 1, "dropped scheduled": 1,
        "dropped id or dependency": 1, "dropped block link": 1,
    }  # fmt: skip


def test_code_fences_hide_everything_inside_them():
    lines, shapes = scan(
        "- [ ] Before #work\n"
        "```markdown\n"
        "- [ ] Inside #work\n"
        "~~~\n"
        "- [ ] Still inside #work\n"
        "```\n"
        "- [ ] Between #work\n"
        "  ~~~~\n"
        "- [ ] Inside tildes #work\n"
        "~~~\n"  # too short to close
        "- [ ] Still inside tildes #work\n"
        "~~~~~\n"
        "- [ ] After #work\n"
        "````\n"
        "- [ ] In a fence that never closes #work\n"
    )
    assert [line.text for line in lines] == ["Before", "Between", "After"]
    assert shapes["checkboxes inside code fences"] == 5


def test_windows_line_endings_and_a_byte_order_mark(tmp_path, home):
    notes = tmp_path / "notes"
    (notes / "daily").mkdir(parents=True)
    (notes / "daily" / "20261221.md").write_bytes(
        "﻿- [ ] First #work 📅 2026-12-20\r\n- [ ] Second #personal \r\n".encode()
    )
    config = importer.Settings(notes, "daily", (), CONFIG.areas, "recurring", "personal")
    with db.session(home) as conn:
        planned = importer.plan(conn, config)
    assert [(l.text, l.day, l.number) for l in planned.create] == [  # noqa: E741
        ("First", date(2026, 12, 20), 1),
        ("Second", None, 2),
    ]


# --- recognising a line again ---------------------------------------------------------


@pytest.fixture
def notes(tmp_path, home):
    """A small notes folder wired to a fresh data home. Returns the daily note's path."""
    folder = tmp_path / "notes"
    (folder / "daily").mkdir(parents=True)
    (home / "config.toml").write_text(
        importer.SETTINGS.format(folder=json.dumps(str(folder)), extra="[]")
    )
    page = folder / "daily" / "20261221.md"
    page.write_text(
        "# Monday\n"
        "- [ ] Renew the car registration #personal 📅 2026-12-20\n"
        "- [ ] Chase the missing invoice #work\n"
        "- [ ] Chase the missing invoice #work\n"
        "- [ ] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-01-01\n"
    )
    return page


def dry(home) -> importer.Plan:
    with db.session(home) as conn:
        return importer.plan(conn, importer.settings(home))


def notes_of(planned: importer.Plan) -> list[tuple[int, str]]:
    return [(line.number, reason) for line, reason, _ in planned.notes]


def edit(page: Path, old: str, new: str) -> None:
    text = page.read_text()
    assert old in text
    page.write_text(text.replace(old, new, 1))


def test_the_same_text_twice_in_one_file_is_two_tasks(home, notes, run):
    assert len(dry(home).create) == 4
    run("tasks", "import", "--apply", home=home)
    assert [t.text for t in imported(home)].count("Chase the missing invoice") == 2
    assert len({task.source_key for task in imported(home)}) == 4
    assert dry(home).create == []


def test_a_line_that_moves_is_still_the_same_line(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    edit(notes, "# Monday\n", "# Monday\n\nA new paragraph.\n\n- [ ] Brand new #work\n")
    edit(notes, "- [ ] Renew the car registration #personal 📅 2026-12-20\n", "")
    notes.write_text(
        notes.read_text() + "\t- [ ] Renew the car registration #personal 📅 2026-12-20  \n"
    )
    planned = dry(home)
    assert [line.text for line in planned.create] == ["Brand new"]
    assert planned.notes == []


def test_ticking_an_imported_line_is_listed_not_acted_on(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    edit(notes, "- [ ] Renew the car registration #personal 📅 2026-12-20",
         "- [x] Renew the car registration #personal 📅 2026-12-20 ✅ 2026-12-21")  # fmt: skip
    planned = dry(home)
    assert planned.create == []
    assert notes_of(planned) == [(2, "ticked")]
    result = run("tasks", "import", "--apply", home=home)
    assert "ticked in the notes after import; still open here" in result.out
    task = next(t for t in imported(home) if t.text == "Renew the car registration")
    assert task.status == "open"
    assert planned.notes[0][2] == task.id

    run("tasks", "done", task.id[:8], home=home)  # once closed here, there is nothing to say
    assert dry(home).notes == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("📅 2026-12-20", "📅 2026-12-28"),  # postponed in the notes
        ("#personal 📅 2026-12-20", "#personal #urgent ⏫ 📅 2026-12-20"),
        ("Renew the car registration", "Renew the car registration and the insurance"),
    ],
)
def test_editing_an_imported_line_is_listed_and_not_imported_again(home, notes, run, old, new):
    run("tasks", "import", "--apply", home=home)
    edit(notes, old, new)
    planned = dry(home)
    assert planned.create == []
    assert notes_of(planned) == [(2, "changed")]
    before = [(t.text, t.do_on, t.tags) for t in imported(home)]
    assert "Created 0 tasks" in run("tasks", "import", "--apply", home=home).out
    assert [(t.text, t.do_on, t.tags) for t in imported(home)] == before


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("📅 2026-12-20", "📅 2026-12-28"),
        ("Renew the car registration", "Renew the car registration and the insurance"),
    ],
)
@pytest.mark.parametrize("close", ["done", "drop"])
def test_an_edited_line_does_not_come_back_once_its_task_is_closed(
    home, notes, run, old, new, close
):
    run("tasks", "import", "--apply", home=home)
    task = next(t for t in imported(home) if t.text == "Renew the car registration")
    run("tasks", close, task.id[:8], home=home)
    edit(notes, old, new)
    planned = dry(home)
    assert planned.create == [] and planned.notes == []  # closed here: nothing to say
    assert planned.files["daily/20261221.md"]["already imported"] == 4
    assert "Created 0 tasks" in run("tasks", "import", "--apply", home=home).out
    assert len(imported(home)) == 4


def test_a_closed_task_claims_an_edited_line_in_its_own_file_only(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    task = next(t for t in imported(home) if t.text == "Renew the car registration")
    run("tasks", "done", task.id[:8], home=home)
    edit(notes, "- [ ] Renew the car registration #personal 📅 2026-12-20\n", "")
    # The same words on another day's page are a task for that day, not the old one.
    (notes.parent / "20270621.md").write_text("- [ ] Renew the car registration #personal\n")
    planned = dry(home)
    assert [(line.file, line.text) for line in planned.create] == [
        ("daily/20270621.md", "Renew the car registration")
    ]
    assert planned.notes == []


def test_an_open_task_is_matched_before_a_closed_one(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    first, second = (t for t in imported(home) if t.text == "Chase the missing invoice")
    run("tasks", "done", first.id[:8], home=home)
    # Both lines get a date. One is left for each task, and only the open one is listed.
    notes.write_text(
        notes.read_text().replace(
            "- [ ] Chase the missing invoice #work\n",
            "- [ ] Chase the missing invoice #work 📅 2026-12-23\n",
        )
    )
    planned = dry(home)
    assert planned.create == []
    assert [(reason, task) for _, reason, task in planned.notes] == [("changed", second.id)]


@pytest.mark.parametrize("close", [None, "done"])
def test_another_task_written_where_an_imported_one_was_comes_in(home, notes, run, close):
    run("tasks", "import", "--apply", home=home)
    task = next(t for t in imported(home) if t.text == "Renew the car registration")
    if close:
        run("tasks", close, task.id[:8], home=home)
    edit(
        notes,
        "- [ ] Renew the car registration #personal 📅 2026-12-20\n",
        "- [ ] Collect the dry cleaning #personal\n",
    )
    planned = dry(home)
    assert [(line.number, line.text) for line in planned.create] == [
        (2, "Collect the dry cleaning")
    ]
    assert notes_of(planned) == ([] if close else [(2, "gone")])
    assert "Created 1 tasks" in run("tasks", "import", "--apply", home=home).out
    assert dry(home).create == []


@pytest.mark.parametrize(
    ("old", "new", "alike"),
    [
        ("Renew the car registration", "Renew the van registration", True),
        ("Renew the car registration", "Renew the car registration and the insurance", True),
        ("Call the dentist", "Phone the dentist to rebook", True),
        ("Buy mlik", "Buy milk!", False),  # too short to tell: it comes in, and both show
        ("Taxes", "taxes!", True),
        ("Buy milk", "Buy stamps", False),
        ("Water the plants", "Email the landlord", False),
        ("Ask about the parking permit", "Collect the dry cleaning", False),
        ("🙂", "🙂", False),  # no words at all
    ],
)
def test_what_counts_as_the_same_line_edited(old, new, alike):
    assert importer._alike(old, new) is alike
    assert importer._alike(new, old) is alike


def test_a_deleted_line_is_listed_as_gone(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    edit(notes, "- [ ] Renew the car registration #personal 📅 2026-12-20\n", "")
    planned = dry(home)
    assert planned.create == []
    assert notes_of(planned) == [(2, "gone")]
    assert "daily/20261221.md:2  no longer in the notes" in run("tasks", "import", home=home).out


def test_a_line_moved_to_another_file_is_not_imported_again(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    line = "- [ ] Renew the car registration #personal 📅 2026-12-20\n"
    edit(notes, line, "")
    (notes.parent / "20261222.md").write_text(line)
    planned = dry(home)
    assert planned.create == []
    assert [(l.file, reason) for l, reason, _ in planned.notes] == [  # noqa: E741
        ("daily/20261222.md", "changed")
    ]


def test_a_line_that_is_edited_and_moved_comes_in_as_new(home, notes, run):
    # The documented limit: nothing ties the new line to the old task.
    run("tasks", "import", "--apply", home=home)
    edit(notes, "- [ ] Renew the car registration #personal 📅 2026-12-20\n", "")
    notes.write_text(notes.read_text() + "- [ ] Renew the van registration #personal\n")
    planned = dry(home)
    assert [line.text for line in planned.create] == ["Renew the van registration"]
    assert notes_of(planned) == [(2, "gone")]


def test_the_notes_apps_own_next_occurrence_is_listed_not_imported(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    edit(
        notes,
        "- [ ] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-01-01\n",
        "- [ ] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-02-01\n"
        "- [x] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-01-01 "
        "✅ 2027-01-01\n",
    )
    planned = dry(home)
    assert planned.create == []
    assert sorted(notes_of(planned)) == [(5, "occurrence"), (6, "ticked")]


def test_an_import_that_was_undone_can_be_run_again(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    run("tasks", "undo", home=home)
    planned = dry(home)
    assert len(planned.create) == 4 and planned.notes == []
    run("tasks", "import", "--apply", home=home)
    assert [task.status for task in imported(home)].count("open") == 4


# --- settings and files that cannot be read -----------------------------------------


def test_import_needs_the_notes_folder_to_be_set(home, run):
    result = run("tasks", "import", home=home)
    assert result.code == 2
    assert "config.toml: set notes.folder to the folder your notes are in" in result.err
    assert "warn import is not ready: config.toml: set notes.folder" in run("doctor", home=home).out


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ('[notes]\nfolder = "/no/such/folder/mzqleakvalue"', "notes.folder is not a folder"),
        ('[notes]\nfolder = "relative/mzqleakvalue"', "notes.folder is not a folder"),
        ("[notes]\nfolder = 3", "set notes.folder"),
        ('notes = "mzqleakvalue"', "[notes] and [import] must be tables"),
        ('[notes]\nfolder = "{notes}"\ndaily = "../mzqleakvalue"', "notes.daily must be a folder"),
        ('[notes]\nfolder = "{notes}"\nextra = ["/etc/mzqleakvalue"]', "notes.extra must list"),
        ('[notes]\nfolder = "{notes}"\nextra = "mzqleakvalue"', "notes.extra must list"),
        ('[notes]\nfolder = "{notes}"\n[import]\nwork = "mzqleakvalue"', "are tags"),
        ('[notes]\nfolder = "{notes}"\n[import]\nrepeating_area = "mzqleakvalue"',
         "repeating_area must be work or personal"),
    ],
)  # fmt: skip
def test_bad_settings_name_the_setting_and_never_its_value(home, tmp_path, run, setting, message):
    (home / "config.toml").write_text(setting.replace("{notes}", str(tmp_path)))
    with pytest.raises(SafeError) as caught:
        importer.settings(home)
    assert message in caught.value.safe()
    result = run("tasks", "import", home=home)
    assert result.code == 2 and message in result.err
    assert "mzqleakvalue" not in result.text + run("doctor", home=home).text


def test_a_daily_folder_that_is_not_there_stops_the_import(home, notes, run):
    run("tasks", "import", "--apply", home=home)
    config = home / "config.toml"
    config.write_text(config.read_text().replace('daily = "daily"', 'daily = "mzqleakvalue"'))
    result = run("tasks", "import", home=home)
    assert result.code == 2
    assert "config.toml: notes.daily is not a folder in the notes folder" in result.err
    doctor = run("doctor", home=home)
    assert "warn import is not ready: config.toml: notes.daily is not a folder" in doctor.out
    assert "mzqleakvalue" not in result.text + doctor.text + run("report", home=home).text


def test_a_daily_folder_with_no_daily_notes_is_said_out_loud(home, notes, run):
    notes.rename(notes.with_name("Monday.md"))  # not named like a daily note
    result = run("tasks", "import", home=home)
    assert result.code == 0
    assert "Daily notes found: 0. Other files: 0." in result.out
    assert "No daily notes were found. They are files named like 20261221.md" in result.out
    assert "Would create 0 tasks" in result.out
    doctor = run("doctor", home=home).out
    assert "warn the notes folder has no daily notes: files named like 20261221.md" in doctor


def test_the_dry_run_says_how_many_files_it_found(demo, run):
    home, _ = demo
    assert "Daily notes found: 200. Other files: 1." in run("tasks", "import", home=home).out
    assert "ok   the notes folder is set and can be read" in run("doctor", home=home).out


def test_a_file_that_cannot_be_read_does_not_stop_the_import(home, notes, run):
    (notes.parent / "20261222.md").write_bytes(b"\xff\xfe- [ ] not utf-8 #work\n")
    config = (home / "config.toml").read_text().replace("extra = []", 'extra = ["missing.md"]')
    (home / "config.toml").write_text(config)
    result = run("tasks", "import", "--apply", home=home)
    assert result.code == 0
    assert "daily/20261222.md: could not be read" in result.out
    assert "missing.md: could not be read" in result.out
    assert "Created 4 tasks" in result.out
    assert "Daily notes found: 2. Other files: 1." in result.out
    assert "files read: 1, daily notes: 2, unreadable: 2" in run("report", home=home).out


def test_an_extra_file_is_read_once_even_when_it_is_also_a_daily_note(home, notes, run):
    config = (home / "config.toml").read_text()
    (home / "config.toml").write_text(config.replace("extra = []", 'extra = ["daily/20261221.md"]'))
    assert len(dry(home).create) == 4

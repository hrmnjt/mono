"""Acceptance test 9, and backups: the store, its migrations and its copies."""

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from mono import cli
from mono.core import clock, db, report
from mono.core import home as homes
from mono.core.home import cloud_mark
from mono.core.safe import SafeError
from mono.tasks import store
from mono.web import app as web
from mono.web.app import create_app
from tests.conftest import Client
from tests.test_lists import CLI, make


def schema(conn) -> list[tuple]:
    rows = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")
    return [tuple(row) for row in rows] + [("version", db.version(conn))]


def test_a_fresh_data_home_and_an_upgraded_one_end_with_the_same_schema(tmp_path):
    assert len(db.MIGRATIONS) >= 2
    fresh, upgraded = tmp_path / "fresh", tmp_path / "upgraded"
    for home in (fresh, upgraded):
        homes.create(home)
    # The upgraded home was made by the version before this one, and has a task in it.
    with db.open_db(upgraded, migrations=db.MIGRATIONS[:-1]) as old:
        assert db.version(old) == len(db.MIGRATIONS) - 1
        task = make(old, "From before the upgrade")
    old.close()
    assert list((upgraded / "backups").iterdir()) == []

    with db.session(fresh) as new, db.session(upgraded) as conn:
        assert schema(conn) == schema(new)
        assert db.version(conn) == len(db.MIGRATIONS)
        assert store.get(conn, task).text == "From before the upgrade"
        assert store.replay(conn) == store.snapshot(conn)

    # A backup exists from before the upgrade, at the old version, with the task in it.
    [copy] = (upgraded / "backups").glob(f"before-migration-{len(db.MIGRATIONS)}-*.db")
    before = sqlite3.connect(copy)
    assert before.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) - 1
    assert before.execute("SELECT text FROM tasks").fetchall() == [("From before the upgrade",)]
    before.close()
    assert copy.stat().st_mode & 0o777 == 0o600
    assert list((fresh / "backups").iterdir()) == []  # nothing to save before the first one

    with db.session(upgraded):  # opening again migrates nothing and copies nothing
        pass
    assert len(list((upgraded / "backups").iterdir())) == 1


def test_a_store_from_a_newer_mono_is_refused(home, run):
    conn = sqlite3.connect(home / "mono.db")
    conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    conn.close()
    result = run("tasks", "list", home=home)
    assert result.code == 2 and "written by a newer mono" in result.err


def test_backup_makes_a_consistent_copy_for_the_owner_alone(home, run, conn):
    task = make(conn, "Kept safe")
    result = run("backup", home=home)
    assert result.code == 0 and result.out.startswith("Backed up to backups/mono-")
    assert "A copy elsewhere, encrypted, is yours to arrange." in result.out
    [copy] = (home / "backups").glob("mono-*.db")
    assert copy.stat().st_mode & 0o777 == 0o600
    assert (home / "backups").stat().st_mode & 0o777 == 0o700
    saved = sqlite3.connect(copy)
    assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert saved.execute("SELECT id, text FROM tasks").fetchall() == [(task, "Kept safe")]
    assert saved.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == 1
    saved.close()

    store.act(conn, task, "done", CLI)  # the copy is of that moment; it does not follow the store
    saved = sqlite3.connect(copy)
    assert saved.execute("SELECT status FROM tasks").fetchone()[0] == "open"
    saved.close()
    assert "1 backups; the newest is 0 days old" in run("doctor", home=home).out


def test_backup_keeps_the_last_thirty(home, monkeypatch):
    start = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    old = db.backup(home, label="before-migration-2")
    made = []
    for n in range(db.KEEP_BACKUPS + 4):
        monkeypatch.setattr(clock, "now", lambda n=n: start + timedelta(minutes=n))
        made.append(db.backup(home))
    kept = sorted((home / "backups").glob("mono-*.db"))
    assert kept == made[4:]  # the oldest four went
    assert old.exists()  # a copy from before a migration is never one of the thirty


# --- `mono backup --to DIR`: a whole copy, in a folder of its own, that is never published ---


def set_tunnel(home, written: str) -> None:
    config = home / "config.toml"
    settings = config.read_text()
    assert settings.count('host = ""') == 1
    config.write_text(settings.replace('host = ""', written))


def test_a_copy_holds_every_task_and_the_log_and_names_no_tunnel_host(home, run, conn, tmp_path):
    task = make(conn, "Kept whole mzqleaktext")
    store.act(conn, task, "done", CLI)
    set_tunnel(home, 'host = "mono.example.com"')
    assert web.tunnel_host(home) == "mono.example.com"
    before = (home / "config.toml").read_text()

    copy = tmp_path / "mzqleakfolder"
    made = run("backup", "--to", copy, home=home)
    assert made.code == 0 and "name no tunnel host" in made.out
    assert "mzqleak" not in made.text  # neither what is in it nor where it went is printed
    assert sorted(path.name for path in copy.iterdir()) == ["config.toml", "copy.txt", "mono.db"]
    assert copy.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in copy.iterdir())

    # The copy is a data home that this mono opens: whole, with the log, and not published.
    assert web.tunnel_host(copy) is None and "example.com" not in (copy / "config.toml").read_text()
    assert run("doctor", home=copy).code == 0
    with db.session(copy) as copied:
        assert db.sound(copied)
        assert [tuple(row) for row in copied.execute("SELECT id, text, status FROM tasks")] == [
            (task, "Kept whole mzqleaktext", "done")
        ]
        assert copied.execute("SELECT count(*) FROM changes").fetchone()[0] == 2
        store.act(copied, task, "reopen", CLI)  # what is done to the copy stays in the copy
    assert conn.execute("SELECT status FROM tasks").fetchone()[0] == "done"
    assert (home / "config.toml").read_text() == before  # the data home's own settings stand
    assert not (home / "copy.txt").exists()  # the note is in the copy, and in no data home


def test_a_copy_keeps_every_other_setting_as_it_was(demo, run, tmp_path):
    home, _ = demo
    set_tunnel(home, 'host = "mono.example.com"')
    assert run("backup", "--to", tmp_path / "copy", home=home).code == 0
    theirs, ours = homes.read_config(home), homes.read_config(tmp_path / "copy")
    assert theirs.pop("tunnel") == {"host": "mono.example.com", "preview": ""}
    assert "tunnel" not in ours  # neither name goes with a copy
    assert ours == theirs and set(ours) == {"notes", "import", "calendar"}


@pytest.mark.parametrize(
    "written",
    [
        'host = "mono.example.com"\n\n[more]\nkept = 1',
        'host="mono.example.com"',
        "host = 'mono.example.com' # by hand",
    ],
)
def test_the_tunnel_host_is_left_out_however_its_line_is_written(home, run, tmp_path, written):
    set_tunnel(home, written)
    assert run("backup", "--to", tmp_path / "copy", home=home).code == 0
    assert web.tunnel_host(tmp_path / "copy") is None
    assert "example.com" not in (tmp_path / "copy" / "config.toml").read_text()
    assert homes.read_config(tmp_path / "copy").get("more") == homes.read_config(home).get("more")


def test_a_tunnel_named_where_it_cannot_be_left_out_stops_the_copy(home, run, tmp_path):
    config = home / "config.toml"
    whole = config.read_text()
    table = whole[whole.index("[tunnel]") :]
    for written in (
        'tunnel.host = "mono.example.com"\n',
        'tunnel = { host = "mono.example.com" }\n',
    ):
        config.write_text(written + whole.replace(table, ""))
        assert web.tunnel_host(home) == "mono.example.com"
        refused = run("backup", "--to", tmp_path / "copy", home=home)
        assert refused.code == 2 and "cannot be left out of a copy" in refused.err
        assert "example.com" not in refused.text and not (tmp_path / "copy").exists()


def test_a_copy_goes_into_a_new_or_empty_folder_of_ones_own_outside_every_work_tree(
    home, run, conn, tmp_path, monkeypatch
):
    make(conn, "Not to be copied here")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    inside = run("backup", "--to", tmp_path / "repo" / "copy", home=home)
    assert inside.code == 2 and "git work tree" in inside.err
    assert not (tmp_path / "repo" / "copy").exists()

    used, linked = tmp_path / "used", tmp_path / "linked"
    used.mkdir()
    (used / "something").write_text("x")
    (tmp_path / "elsewhere").mkdir()
    linked.symlink_to(tmp_path / "elsewhere", target_is_directory=True)  # put there by someone
    for folder in (used, linked, home):
        refused = run("backup", "--to", folder, home=home)
        assert refused.code == 2 and "new folder, or an empty one of your own" in refused.err
    assert [path.name for path in used.iterdir()] == ["something"]
    assert not list((tmp_path / "elsewhere").iterdir()) and not (home / "copy.txt").exists()

    empty = tmp_path / "empty"
    empty.mkdir(mode=0o755)
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)  # an empty folder, and someone else's
    assert run("backup", "--to", empty, home=home).code == 2 and not list(empty.iterdir())
    monkeypatch.setattr(os, "getuid", lambda: me)
    assert run("backup", "--to", empty, home=home).code == 0  # one's own: taken, and closed
    assert empty.stat().st_mode & 0o777 == 0o700 and (empty / "mono.db").is_file()


def test_a_copy_is_whole_while_the_store_is_being_written_to(home, run, conn, tmp_path):
    make(conn, "Written before the copy")
    conn.execute("BEGIN IMMEDIATE")  # a server in the middle of a change
    conn.execute("UPDATE tasks SET text = 'Half written'")
    try:
        made = run("backup", "--to", tmp_path / "copy", home=home)
    finally:
        conn.execute("ROLLBACK")
    assert made.code == 0  # it is not held up, and takes the store as it last was whole
    with db.session(tmp_path / "copy") as copied:
        assert copied.execute("SELECT text FROM tasks").fetchone()[0] == "Written before the copy"
        assert db.sound(copied)


# --- the daily copy, made without being asked for ------------------------------------------


def copies(home) -> list[str]:
    return sorted(path.name for path in (home / "backups").glob("mono-*.db"))


def test_showing_a_page_makes_one_backup_a_day(home, conn, monkeypatch):
    start = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(clock, "now", lambda: start)
    client = Client(create_app(home))
    assert client.get("/today").status == 200
    assert copies(home) == []  # an empty store: there is nothing to keep yet

    make(conn, "Kept safe")
    assert client.get("/today").status == 200
    assert copies(home) == ["mono-20261221T090000.000000Z.db"]
    for minutes in (1, 600, 1439):  # the rest of the day: the one copy will do
        monkeypatch.setattr(clock, "now", lambda m=minutes: start + timedelta(minutes=m))
        client.get("/comb")
        client.post("/undo", {"next": "comb"})
    assert len(copies(home)) == 1
    monkeypatch.setattr(clock, "now", lambda: start + timedelta(days=1))
    client.get("/later")
    assert copies(home) == ["mono-20261221T090000.000000Z.db", "mono-20261222T090000.000000Z.db"]
    newest = home / "backups" / copies(home)[-1]
    assert newest.stat().st_mode & 0o777 == 0o600
    saved = sqlite3.connect(newest)
    assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    saved.close()
    # A copy asked for by hand counts as the day's copy too.
    monkeypatch.setattr(clock, "now", lambda: start + timedelta(days=3))
    db.backup(home)
    client.get("/today")
    assert len(copies(home)) == 3


def test_a_daily_backup_that_fails_is_said_on_the_page_and_stops_nothing(
    home, conn, monkeypatch, run
):
    make(conn, "Kept safe")

    def full_disk(home):
        raise OSError("mzqleakdisk: no space left on device")

    monkeypatch.setattr(db, "backup", full_disk)
    client = Client(create_app(home))
    page = client.get("/comb")
    assert page.status == 200 and "Kept safe" in page.text
    assert "mono could not make its daily backup. Run `mono backup` to see why." in page.text
    assert "mzqleakdisk" not in page.text
    assert "mzqleakdisk" in (home / "detail.log").read_text()  # the owner's file has the detail
    assert "mzqleakdisk" not in run("report", home=home).text


def test_serve_makes_the_days_backup_as_it_starts(home, conn, run, monkeypatch):
    # A server that does not listen: this is about what `serve` does before it starts one.
    monkeypatch.setattr(cli.web, "server", lambda home, port: SimpleNamespace(run=lambda: None))
    make(conn, "Kept safe")
    first = run("serve", home=home)
    assert first.code == 0 and "Made today's backup in backups/ in the data home." in first.out
    assert len(copies(home)) == 1
    again = run("serve", home=home)  # started again the same day: the copy is there already
    assert again.code == 0 and "Made today's backup" not in again.out
    assert len(copies(home)) == 1


@pytest.mark.parametrize(
    ("folder", "mark"),
    [
        ("Dropbox", "Dropbox"),
        ("dropbox", "Dropbox"),
        ("Dropbox (Personal)", "Dropbox"),
        ("OneDrive - Example Ltd", "OneDrive"),
        ("iCloud~com~example~notes", "iCloud"),
        ("GoogleDrive-someone@example.com", "GoogleDrive"),
        ("MEGAsync", "MEGAsync"),
        ("MEGA", "MEGA"),
        ("megan", None),  # a name that only begins like one
        ("omega-data", None),  # or only contains one
        ("notebox syncing", None),
        ("Dropboxes", None),
        ("my-dropbox", None),
        ("plain", None),
    ],
)
def test_a_cloud_folder_is_known_by_its_whole_name(tmp_path, folder, mark):
    assert cloud_mark(tmp_path / folder / "home") == mark


# --- an update to the store is tried on a copy first -----------------------------------------

MARK = "mzqleakstore"
GOOD = ("CREATE TABLE extra (n INTEGER) STRICT",)
REFUSED = "this version's change to the store failed on a copy, so the store was not touched"


def raw(home, sql: str) -> list[tuple]:
    conn = sqlite3.connect(home / "mono.db")
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


@pytest.fixture
def lived(home):
    """A data home at this version with a few tasks and some history."""
    with db.session(home) as conn:
        first = make(conn, f"Renew the passport {MARK}")
        make(conn, f"Renew the passport {MARK}", "personal")
        store.act(conn, first, "week", CLI)
    return home


def test_a_good_update_is_applied_after_it_passed_on_a_copy(lived, monkeypatch):
    now = len(db.MIGRATIONS)
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD, ("ALTER TABLE extra ADD m TEXT",)))
    with db.session(lived) as conn:
        assert db.version(conn) == now + 2 and db.sound(conn)
        assert conn.execute("SELECT n, m FROM extra").fetchall() == []
    # One copy from before the update is kept. The copy it was tried on is gone.
    left = sorted(path.name.split("-2026")[0] for path in (lived / "backups").iterdir())
    assert left == [f"before-migration-{now + 1}"]


@pytest.mark.parametrize(
    "bad",
    [
        "UPDATE tasks SET text = 'changed by the update'",  # the tasks no longer match their log
        "CREATE UNIQUE INDEX one_of_each ON tasks (text)",  # fails on data the tests never had
        "DELETE FROM settings; DROP TABLE no_such_table",  # fails part of the way through
        "UPDATE tasks SET area = 'elsewhere'",  # breaks a rule of the table
    ],
)
def test_an_update_that_fails_on_a_copy_leaves_the_store_untouched(lived, run, monkeypatch, bad):
    now = len(db.MIGRATIONS)
    before = raw(lived, "SELECT * FROM tasks") + raw(lived, "SELECT * FROM changes")
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD, tuple(bad.split("; "))))

    for command in (["tasks", "list"], ["tasks", "add", "x", "--area", "work"]):
        result = run(*command, home=lived)
        assert result.code == 2 and REFUSED in result.err, command
        assert "go back to the mono you had before, and run `mono report`" in result.err
    # A backup can still be made: it copies the store as it is and updates nothing.
    assert run("backup", home=lived).code == 0
    [copy] = (lived / "backups").glob("mono-*.db")
    saved = sqlite3.connect(copy)
    assert saved.execute("PRAGMA user_version").fetchone()[0] == now
    saved.close()
    assert raw(lived, "PRAGMA user_version") == [(now,)]  # not even the good half was applied
    assert raw(lived, "SELECT * FROM tasks") + raw(lived, "SELECT * FROM changes") == before
    assert raw(lived, "SELECT name FROM sqlite_master WHERE name = 'extra'") == []
    # However often it is tried, nothing piles up: no trial copy, no copy "from before".
    assert [path.name for path in (lived / "backups").iterdir() if "mono-" not in path.name] == []

    # What can be pasted says that it happened and where, and holds nothing of the owner's.
    doctor, report = run("doctor", home=lived), run("report", home=lived)
    assert f"FAIL the store cannot be checked: {REFUSED}" in doctor.out
    assert " migration: " in report.out or "FAIL the store cannot be checked" in report.out
    assert MARK not in doctor.text + report.text + (lived / "errors.log").read_text()

    # The mono from before still opens it, and a later, mended update goes through.
    monkeypatch.undo()
    with db.session(lived) as conn:
        assert db.version(conn) == now and db.sound(conn)
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD))
    with db.session(lived) as conn:
        assert db.version(conn) == now + 1


def test_serve_does_not_start_on_an_update_that_failed_on_a_copy(lived, run, monkeypatch):
    started = []
    monkeypatch.setattr(cli.web, "server", lambda home, port: started.append(port))
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, ("UPDATE tasks SET text = 'x'",)))
    result = run("serve", home=lived)
    assert result.code == 2 and REFUSED in result.err and started == []


@pytest.mark.parametrize("verdict", [False, "raises"])
def test_each_part_has_a_say_in_whether_an_update_went_well(lived, monkeypatch, verdict):
    def my_data_is_whole(conn) -> bool:
        if verdict == "raises":
            raise RuntimeError(f"cannot tell {MARK}")
        return verdict

    monkeypatch.setattr(db, "SOUND", [*db.SOUND, my_data_is_whole])
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD))
    with pytest.raises(SafeError, match=REFUSED):
        db.session(lived).__enter__()
    assert raw(lived, "PRAGMA user_version") == [(len(db.MIGRATIONS) - 1,)]
    assert store.sound in db.SOUND  # the tasks are one of the parts that are asked


def test_a_new_data_home_needs_no_rehearsal(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "SOUND", [lambda conn: False])  # would refuse any update
    fresh = tmp_path / "fresh"
    homes.create(fresh)
    with db.session(fresh) as conn:  # nothing is there to lose, so nothing is tried first
        assert db.version(conn) == len(db.MIGRATIONS)
    assert list((fresh / "backups").iterdir()) == []


def test_a_check_that_fails_does_not_hide_the_checks_after_it(lived):
    def broken(home, conn):
        raise RuntimeError(f"cannot check {MARK}")

    def fine(home, conn):
        return [("ok", "a part after the broken one was still checked")]

    lines = report.doctor(lived, (broken, store.checks, fine))
    assert ("ok", "every task matches its change log") in lines
    assert ("ok", "a part after the broken one was still checked") in lines
    [failed] = [message for level, message in lines if level == "FAIL"]
    assert failed.startswith("a check could not be made: unexpected RuntimeError at ")
    assert MARK not in str(lines) and MARK in (lived / "detail.log").read_text()

"""Acceptance test 9, and backups: the store, its migrations and its copies."""

import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from mono import cli
from mono.core import clock, db
from mono.core import home as homes
from mono.core.home import cloud_mark
from mono.tasks import store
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

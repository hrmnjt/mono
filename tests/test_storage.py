"""Acceptance test 9, and backups: the store, its migrations and its copies."""

import sqlite3
from datetime import UTC, datetime, timedelta

from mono.core import clock, db
from mono.core import home as homes
from mono.tasks import store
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

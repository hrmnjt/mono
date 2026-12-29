"""The store, its migrations (including upgrading from before the rebuild), backups, and copies."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from mono import cli
from mono.core import clock, db, report
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import store
from mono.web.app import create_app
from tests.conftest import TODAY, Client
from tests.test_places import CLI, make


def schema(conn) -> list[tuple]:
    rows = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")
    return [tuple(row) for row in rows] + [("version", db.version(conn))]


def _insert_v5_task(
    conn, task_id, text, area, *, status="open", do_on=None, parked=0, deadline=None, tags=()
):
    """Insert a task + change log row in a schema-v5 store, exactly as mono before rebuild did."""
    tags_json = json.dumps(list(tags), ensure_ascii=False)
    closed_on = TODAY.isoformat() if status in ("done", "dropped") else None
    conn.execute(
        "INSERT INTO tasks (id, text, area, status, do_on, parked, deadline, repeat, "
        "repeat_phrase, series, tags, source, source_key, closed_on) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, 'manual', NULL, ?)",
        (task_id, text, area, status, do_on, parked, deadline, tags_json, closed_on),
    )
    after = {
        "text": text,
        "area": area,
        "status": status,
        "do_on": do_on,
        "parked": parked,
        "deadline": deadline,
        "repeat": None,
        "repeat_phrase": None,
        "series": None,
        "tags": tags_json,
        "source": "manual",
        "source_key": None,
        "closed_on": closed_on,
    }
    conn.execute(
        "INSERT INTO changes (at, task_id, kind, before, after, source, grp, undoes) "
        "VALUES (?, ?, 'create', NULL, ?, 'user:web', ?, NULL)",
        (
            "2026-12-10T09:00:00+00:00",
            task_id,
            json.dumps(after, ensure_ascii=False),
            store.new_id(),
        ),
    )


def test_a_fresh_data_home_and_an_upgraded_one_end_with_the_same_schema(tmp_path):
    assert len(db.MIGRATIONS) >= 6
    fresh, upgraded = tmp_path / "fresh", tmp_path / "upgraded"
    for home in (fresh, upgraded):
        homes.create(home)

    # The upgraded home was written by schema version 5 (before the rebuild).
    t_recent = store.new_id()
    t_stale = store.new_id()
    t_hard = store.new_id()
    t_parked = store.new_id()
    t_done = store.new_id()
    t_void = store.new_id()
    with db.open_db(upgraded, migrations=db.MIGRATIONS[:-1]) as old:
        assert db.version(old) == len(db.MIGRATIONS) - 1
        with db.transaction(old):
            _insert_v5_task(
                old, t_recent, "Recent work task", "work", do_on="2026-12-19", tags=("urgent",)
            )
            _insert_v5_task(old, t_stale, "Stale comb task", "personal", do_on="2026-11-01")
            _insert_v5_task(
                old, t_hard, "Old with deadline", "work", do_on="2026-11-01", deadline="2026-12-23"
            )
            _insert_v5_task(old, t_parked, "Parked idea", "personal", parked=1, tags=("personal",))
            _insert_v5_task(
                old, t_done, "Finished earlier", "work", status="done", do_on="2026-12-21"
            )
            _insert_v5_task(old, t_void, "Undone task", "work", status="void")
            old.execute("INSERT INTO settings (key, value) VALUES ('area', 'work')")
    old.close()
    assert list((upgraded / "backups").iterdir()) == []

    with db.session(fresh) as new, db.session(upgraded) as conn:
        assert schema(conn) == schema(new)
        assert db.version(conn) == len(db.MIGRATIONS)
        assert store.replay(conn) == store.snapshot(conn)
        assert db.sound(conn)

        # Every task kept its text, got a running short number, and kept its area as a tag.
        recent = store.get(conn, t_recent)
        assert recent.num == 1 and set(recent.tags) == {"urgent", "work"}
        stale = store.get(conn, t_stale)
        assert stale.num == 2 and stale.tags == ("personal",)
        parked = store.get(conn, t_parked)
        assert parked.tags == ("personal",)  # no duplicate tag when area was already in tags
        assert parked.parked_by == "hand"
        assert store.get(conn, t_done).status == "done"
        assert store.get(conn, t_void).status == "void"

        # On first open, stale comb tasks settle calmly into Maybe; recent and hard stay in Today.
        settled = store.open_day(conn, TODAY)
        assert settled == [t_stale]
        assert store.get(conn, t_stale).parked is True
        assert store.get(conn, t_stale).parked_by == "itself"
        assert store.get(conn, t_recent).parked is False
        assert store.get(conn, t_hard).parked is False
        assert store.replay(conn) == store.snapshot(conn)

        # Pressing undo reverses the user's last decision, not migration-6 or settling drift.
        undone = store.undo(conn, CLI)
        assert undone is not None and undone.kind == "create"

    # A backup exists from before the upgrade, at the old version, with all tasks intact.
    [copy] = (upgraded / "backups").glob(f"before-migration-{len(db.MIGRATIONS)}-*.db")
    before = sqlite3.connect(copy)
    assert before.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) - 1
    assert before.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 6
    before.close()
    assert copy.stat().st_mode & 0o777 == 0o600
    assert list((fresh / "backups").iterdir()) == []

    with db.session(upgraded):
        pass
    assert len(list((upgraded / "backups").iterdir())) == 1


def test_a_store_from_a_newer_mono_is_refused(home, run):
    conn = sqlite3.connect(home / "mono.db")
    conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    conn.close()
    result = run("tasks", "list", home=home)
    assert result.code == 2 and "written by a newer mono" in result.err


def test_backup_makes_a_consistent_copy_for_the_owner_alone(home, run, conn):
    task = make(conn, "Kept safe", do_on=TODAY)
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

    store.act(conn, task, "done", CLI)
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
    assert kept == made[4:]
    assert old.exists()


def copies(home) -> list[str]:
    return sorted(path.name for path in (home / "backups").glob("mono-*.db"))


def test_showing_a_page_makes_one_backup_a_day(home, conn, monkeypatch):
    start = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(clock, "now", lambda: start)
    client = Client(create_app(home))
    assert client.get("/").status == 200
    assert copies(home) == []

    make(conn, "Kept safe", do_on=TODAY)
    assert client.get("/").status == 200
    assert copies(home) == ["mono-20261221T090000.000000Z.db"]
    for minutes in (1, 600, 1439):
        monkeypatch.setattr(clock, "now", lambda m=minutes: start + timedelta(minutes=m))
        client.get("/")
        client.post("/undo", {})
    assert len(copies(home)) == 1
    monkeypatch.setattr(clock, "now", lambda: start + timedelta(days=1))
    client.get("/closed")
    assert copies(home) == ["mono-20261221T090000.000000Z.db", "mono-20261222T090000.000000Z.db"]
    newest = home / "backups" / copies(home)[-1]
    assert newest.stat().st_mode & 0o777 == 0o600
    saved = sqlite3.connect(newest)
    assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    saved.close()
    monkeypatch.setattr(clock, "now", lambda: start + timedelta(days=3))
    db.backup(home)
    client.get("/")
    assert len(copies(home)) == 3


def test_a_daily_backup_that_fails_is_said_on_the_page_and_stops_nothing(
    home, conn, monkeypatch, run
):
    make(conn, "Kept safe", do_on=TODAY)

    def full_disk(home):
        raise OSError("mzqleakdisk: no space left on device")

    monkeypatch.setattr(db, "backup", full_disk)
    client = Client(create_app(home))
    page = client.get("/")
    assert page.status == 200 and "Kept safe" in page.text
    assert "mono could not make its daily backup. Run `mono backup` to see why." in page.text
    assert "mzqleakdisk" not in page.text
    assert "mzqleakdisk" in (home / "detail.log").read_text()
    assert "mzqleakdisk" not in run("report", home=home).text


def test_serve_makes_the_days_backup_as_it_starts(home, conn, run, monkeypatch):
    monkeypatch.setattr(cli.web, "server", lambda home, port: SimpleNamespace(run=lambda: None))
    make(conn, "Kept safe", do_on=TODAY)
    first = run("serve", home=home)
    assert first.code == 0 and "Made today's backup in backups/ in the data home." in first.out
    assert len(copies(home)) == 1
    again = run("serve", home=home)
    assert again.code == 0 and "Made today's backup" not in again.out
    assert len(copies(home)) == 1


# --- an update to the store is tried on a copy first ---------------------------------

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
    with db.session(home) as conn:
        first = make(conn, f"Renew the passport {MARK}", do_on=TODAY)
        make(conn, f"Renew the passport {MARK}", do_on=TODAY, tags=["personal"])
        store.act(conn, first, "due", CLI, on=TODAY + timedelta(days=7))
    return home


def test_a_good_update_is_applied_after_it_passed_on_a_copy(lived, monkeypatch):
    now = len(db.MIGRATIONS)
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD, ("ALTER TABLE extra ADD m TEXT",)))
    with db.session(lived) as conn:
        assert db.version(conn) == now + 2 and db.sound(conn)
        assert conn.execute("SELECT n, m FROM extra").fetchall() == []
    left = sorted(path.name.split("-2026")[0] for path in (lived / "backups").iterdir())
    assert left == [f"before-migration-{now + 1}"]


@pytest.mark.parametrize(
    "bad",
    [
        "UPDATE tasks SET text = 'changed by the update'",
        "CREATE UNIQUE INDEX one_of_each ON tasks (text)",
        "DELETE FROM settings; DROP TABLE no_such_table",
        "UPDATE tasks SET status = 'elsewhere'",
    ],
)
def test_an_update_that_fails_on_a_copy_leaves_the_store_untouched(lived, run, monkeypatch, bad):
    now = len(db.MIGRATIONS)
    before = raw(lived, "SELECT * FROM tasks") + raw(lived, "SELECT * FROM changes")
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD, tuple(bad.split("; "))))

    for command in (["tasks", "list"], ["tasks", "add", "x"]):
        result = run(*command, home=lived)
        assert result.code == 2 and REFUSED in result.err, command
        assert "go back to the mono you had before, and run `mono report`" in result.err
    assert run("backup", home=lived).code == 0
    [copy] = (lived / "backups").glob("mono-*.db")
    saved = sqlite3.connect(copy)
    assert saved.execute("PRAGMA user_version").fetchone()[0] == now
    saved.close()
    assert raw(lived, "PRAGMA user_version") == [(now,)]
    assert raw(lived, "SELECT * FROM tasks") + raw(lived, "SELECT * FROM changes") == before
    assert raw(lived, "SELECT name FROM sqlite_master WHERE name = 'extra'") == []
    assert [path.name for path in (lived / "backups").iterdir() if "mono-" not in path.name] == []

    doctor, rep = run("doctor", home=lived), run("report", home=lived)
    assert f"FAIL the store cannot be checked: {REFUSED}" in doctor.out
    assert MARK not in doctor.text + rep.text + (lived / "errors.log").read_text()

    monkeypatch.undo()
    with db.session(lived) as conn:
        assert db.version(conn) == now and db.sound(conn)
    monkeypatch.setattr(db, "MIGRATIONS", (*db.MIGRATIONS, GOOD))
    with db.session(lived) as conn:
        assert db.version(conn) == now + 1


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
    assert store.sound in db.SOUND


def test_a_check_that_fails_does_not_hide_the_checks_after_it(lived):
    def broken(home, conn):
        raise RuntimeError(f"cannot check {MARK}")

    def fine(home, conn):
        return [("ok", "a part after the broken one was still checked")]

    lines_out = report.doctor(lived, (broken, store.checks, fine))
    assert ("ok", "every task matches its change log") in lines_out
    assert ("ok", "a part after the broken one was still checked") in lines_out
    [failed] = [message for level, message in lines_out if level == "FAIL"]
    assert failed.startswith("a check could not be made: unexpected RuntimeError at ")
    assert MARK not in str(lines_out) and MARK in (lived / "detail.log").read_text()

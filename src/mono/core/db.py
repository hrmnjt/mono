"""The one SQLite file: connections, numbered migrations, backups.

Standard library only, plain SQL. Each part of mono keeps its queries in its own
module; this module owns the file and its history.
"""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mono.core import clock, safe
from mono.core.home import BACKUP_DIR, DB_FILE
from mono.core.safe import SafeError

KEEP_BACKUPS = 30
BACKUP_EVERY = timedelta(days=1)  # how often a copy is made without being asked for
_STAMP = "%Y%m%dT%H%M%S.%fZ"  # in a backup's name: names in this shape sort by time
# How each part tells that its data is whole. A part adds its own check here, and an
# update to the store has to pass them all on a copy before the store itself is touched.
SOUND: list[Callable[[sqlite3.Connection], bool]] = []

# Numbered, forward-only. Migration N is MIGRATIONS[N - 1]; the file records the
# highest one applied in PRAGMA user_version. Never edit an entry once it has
# shipped: add a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (  # 1: tasks and their change log
        """
        CREATE TABLE tasks (
            id            TEXT PRIMARY KEY,
            text          TEXT NOT NULL CHECK (length(text) > 0),
            area          TEXT NOT NULL CHECK (area IN ('work', 'personal')),
            status        TEXT NOT NULL CHECK (status IN ('open', 'done', 'dropped', 'void')),
            do_on         TEXT,
            parked        INTEGER NOT NULL DEFAULT 0 CHECK (parked IN (0, 1)),
            deadline      TEXT,
            repeat        TEXT,
            repeat_phrase TEXT,
            series        TEXT,
            tags          TEXT NOT NULL DEFAULT '[]',
            source        TEXT NOT NULL DEFAULT 'manual',
            source_key    TEXT,
            closed_on     TEXT,
            CHECK (parked = 0 OR do_on IS NULL),
            CHECK ((status IN ('done', 'dropped')) = (closed_on IS NOT NULL))
        ) STRICT
        """,
        "CREATE INDEX tasks_by_status ON tasks (status)",
        # From when tasks were read out of notes: a line came in once.
        """
        CREATE UNIQUE INDEX tasks_by_source_key ON tasks (source_key)
        WHERE source_key IS NOT NULL AND status != 'void'
        """,
        # Repeating tasks never pile up.
        """
        CREATE UNIQUE INDEX one_open_task_per_series ON tasks (series)
        WHERE series IS NOT NULL AND status = 'open'
        """,
        """
        CREATE TRIGGER tasks_are_never_deleted BEFORE DELETE ON tasks
        BEGIN SELECT RAISE(ABORT, 'tasks are never deleted'); END
        """,
        """
        CREATE TABLE changes (
            seq     INTEGER PRIMARY KEY AUTOINCREMENT,
            at      TEXT NOT NULL,
            task_id TEXT NOT NULL REFERENCES tasks (id),
            kind    TEXT NOT NULL,
            before  TEXT,
            after   TEXT NOT NULL,
            source  TEXT NOT NULL CHECK (source IN ('user:web', 'user:cli', 'import', 'rule')),
            grp     TEXT NOT NULL,
            undoes  TEXT
        ) STRICT
        """,
        "CREATE INDEX changes_by_task ON changes (task_id)",
        "CREATE INDEX changes_by_group ON changes (grp)",
        """
        CREATE TRIGGER changes_are_never_rewritten BEFORE UPDATE ON changes
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END
        """,
        """
        CREATE TRIGGER changes_are_never_removed BEFORE DELETE ON changes
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END
        """,
    ),
    (  # 2: what the web app remembers between visits, such as the area switch
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT",
    ),
    (  # 3: time tracking. A span is a stretch of time on one task; stop is empty while it runs
        """
        CREATE TABLE spans (
            id      INTEGER PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks (id),
            start   TEXT NOT NULL,
            stop    TEXT,
            CHECK (stop IS NULL OR stop > start)
        ) STRICT
        """,
        "CREATE INDEX spans_by_start ON spans (start)",
        "CREATE UNIQUE INDEX one_clock_runs ON spans ((stop IS NULL)) WHERE stop IS NULL",
    ),
    (  # 4: every page asks what has been undone, and the log it asks only ever grows
        "CREATE INDEX changes_by_undoes ON changes (undoes) WHERE undoes IS NOT NULL",
    ),
    (  # 5: time tracking is gone. What was tracked is in the backup made before this update
        "DROP TABLE spans",
    ),
    (  # 6: one page, three places — short numbers, tags replacing area, steps, ageing and seen days
        """
        CREATE TABLE tasks_new (
            id            TEXT PRIMARY KEY,
            num           INTEGER NOT NULL UNIQUE,
            text          TEXT NOT NULL CHECK (length(text) > 0),
            area          TEXT,
            status        TEXT NOT NULL CHECK (status IN ('open', 'done', 'dropped', 'void')),
            do_on         TEXT,
            parked        INTEGER NOT NULL DEFAULT 0 CHECK (parked IN (0, 1)),
            deadline      TEXT,
            repeat        TEXT,
            repeat_phrase TEXT,
            series        TEXT,
            tags          TEXT NOT NULL DEFAULT '[]',
            steps         TEXT NOT NULL DEFAULT '[]',
            touched_on    TEXT,
            pinned        INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
            parked_by     TEXT CHECK (parked_by IS NULL OR parked_by IN ('hand', 'itself')),
            parked_on     TEXT,
            source        TEXT NOT NULL DEFAULT 'manual',
            source_key    TEXT,
            closed_on     TEXT,
            CHECK (parked = 0 OR do_on IS NULL),
            CHECK ((status IN ('done', 'dropped')) = (closed_on IS NOT NULL))
        ) STRICT
        """,
        """
        INSERT INTO tasks_new (
            id, num, text, area, status, do_on, parked, deadline, repeat, repeat_phrase,
            series, tags, steps, touched_on, pinned, parked_by, parked_on,
            source, source_key, closed_on
        )
        SELECT
            t.id,
            ROW_NUMBER() OVER (ORDER BY t.rowid),
            t.text,
            t.area,
            t.status,
            t.do_on,
            t.parked,
            t.deadline,
            t.repeat,
            t.repeat_phrase,
            t.series,
            CASE
                WHEN t.area IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM json_each(t.tags) WHERE value = t.area
                )
                THEN json_insert(t.tags, '$[#]', t.area)
                ELSE t.tags
            END,
            '[]',
            COALESCE(
                t.do_on,
                (SELECT substr(MAX(c.at), 1, 10) FROM changes AS c WHERE c.task_id = t.id)
            ),
            0,
            CASE WHEN t.parked = 1 THEN 'hand' ELSE NULL END,
            CASE
                WHEN t.parked = 1 THEN
                    (SELECT substr(MAX(c.at), 1, 10) FROM changes AS c WHERE c.task_id = t.id)
                ELSE NULL
            END,
            t.source,
            t.source_key,
            t.closed_on
        FROM tasks AS t
        """,
        """
        CREATE TABLE changes_tmp (
            seq     INTEGER PRIMARY KEY AUTOINCREMENT,
            at      TEXT NOT NULL,
            task_id TEXT NOT NULL,
            kind    TEXT NOT NULL,
            before  TEXT,
            after   TEXT NOT NULL,
            source  TEXT NOT NULL,
            grp     TEXT NOT NULL,
            undoes  TEXT
        ) STRICT
        """,
        """
        INSERT INTO changes_tmp (seq, at, task_id, kind, before, after, source, grp, undoes)
        SELECT seq, at, task_id, kind, before, after, source, grp, undoes FROM changes
        """,
        """
        INSERT INTO changes_tmp (at, task_id, kind, before, after, source, grp, undoes)
        SELECT
            COALESCE(
                (SELECT MAX(c.at) FROM changes AS c WHERE c.task_id = n.id),
                strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
            ),
            n.id,
            'migrate',
            json_object('tags', old.tags),
            json_object(
                'num', n.num,
                'tags', n.tags,
                'steps', n.steps,
                'touched_on', n.touched_on,
                'pinned', n.pinned,
                'parked_by', n.parked_by,
                'parked_on', n.parked_on
            ),
            'auto',
            'migration-6',
            NULL
        FROM tasks_new AS n
        JOIN tasks AS old ON old.id = n.id
        ORDER BY n.num
        """,
        """
        INSERT OR IGNORE INTO settings (key, value)
        SELECT 'settle_comb', '1' WHERE EXISTS (SELECT 1 FROM tasks_new)
        """,
        "DELETE FROM settings WHERE key = 'area'",
        "DROP TABLE changes",
        "DROP TABLE tasks",
        "ALTER TABLE tasks_new RENAME TO tasks",
        "CREATE INDEX tasks_by_status ON tasks (status)",
        """
        CREATE UNIQUE INDEX tasks_by_source_key ON tasks (source_key)
        WHERE source_key IS NOT NULL AND status != 'void'
        """,
        """
        CREATE UNIQUE INDEX one_open_task_per_series ON tasks (series)
        WHERE series IS NOT NULL AND status = 'open'
        """,
        """
        CREATE UNIQUE INDEX one_pinned_task ON tasks ((pinned = 1))
        WHERE pinned = 1 AND status = 'open'
        """,
        """
        CREATE TRIGGER tasks_are_never_deleted BEFORE DELETE ON tasks
        BEGIN SELECT RAISE(ABORT, 'tasks are never deleted'); END
        """,
        """
        CREATE TABLE changes (
            seq     INTEGER PRIMARY KEY AUTOINCREMENT,
            at      TEXT NOT NULL,
            task_id TEXT NOT NULL REFERENCES tasks (id),
            kind    TEXT NOT NULL,
            before  TEXT,
            after   TEXT NOT NULL,
            source  TEXT NOT NULL CHECK (
                source IN ('user:web', 'user:cli', 'import', 'rule', 'auto')
            ),
            grp     TEXT NOT NULL,
            undoes  TEXT
        ) STRICT
        """,
        """
        INSERT INTO changes (seq, at, task_id, kind, before, after, source, grp, undoes)
        SELECT seq, at, task_id, kind, before, after, source, grp, undoes FROM changes_tmp
        """,
        "DROP TABLE changes_tmp",
        "CREATE INDEX changes_by_task ON changes (task_id)",
        "CREATE INDEX changes_by_group ON changes (grp)",
        "CREATE INDEX changes_by_undoes ON changes (undoes) WHERE undoes IS NOT NULL",
        """
        CREATE TRIGGER changes_are_never_rewritten BEFORE UPDATE ON changes
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END
        """,
        """
        CREATE TRIGGER changes_are_never_removed BEFORE DELETE ON changes
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END
        """,
        "CREATE TABLE seen_days (day TEXT PRIMARY KEY) STRICT",
    ),
)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None)  # we say BEGIN and COMMIT ourselves
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """All of it or none of it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def reading(conn: sqlite3.Connection) -> Iterator[None]:
    """One view of the store for several reads: nothing changes between them.

    A write from elsewhere waits until the reading is over.
    """
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.execute("COMMIT")


def version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def open_db(
    home: Path, migrations: tuple[tuple[str, ...], ...] | None = None
) -> sqlite3.Connection:
    """Open the store, bringing it up to date first.

    An existing store is backed up before an update, and the update is tried on a
    copy first. If the copy does not come through whole, the store is not touched.
    """
    steps = MIGRATIONS if migrations is None else migrations
    conn = _connect(home / DB_FILE)
    try:
        current = version(conn)
        if current > len(steps):
            raise SafeError("the data home was written by a newer mono than this one")
        if current < len(steps):
            if current:
                _rehearse(home, steps)  # raises, and leaves nothing behind, if it fails
                backup(home, label=f"before-migration-{current + 1}")
            _migrate(conn, steps)
    except BaseException:
        conn.close()
        raise
    return conn


def _migrate(conn: sqlite3.Connection, steps: tuple[tuple[str, ...], ...]) -> None:
    """Apply the migrations a store has not had yet. Each one is all or nothing."""
    for number in range(version(conn) + 1, len(steps) + 1):
        with transaction(conn):
            for statement in steps[number - 1]:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {number}")


def sound(conn: sqlite3.Connection) -> bool:
    """Whether a store is whole: SQLite's own checks, then what each part knows of its data."""
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        return False
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        return False
    return all(check(conn) for check in SOUND)


def _rehearse(home: Path, steps: tuple[tuple[str, ...], ...]) -> None:
    """Try an update on a copy of the store, and refuse it if the copy does not come through.

    A migration is only ever tested on invented data. This is where it first meets the
    owner's, so it meets a copy. The store itself is still as it was when this raises.
    """
    trial = backup(home, label="trial")
    passed = False
    try:
        copy = _connect(trial)
        try:
            _migrate(copy, steps)
            passed = sound(copy)
        finally:
            copy.close()
    except Exception as exc:
        safe.record(home, "migration", exc)  # the detail is for the owner's file only
    finally:
        for left in trial.parent.glob(f"{trial.name}*"):  # the copy, and a journal beside it
            left.unlink()
    if not passed:
        raise SafeError(
            "this version's change to the store failed on a copy, so the store was not touched; "
            "go back to the mono you had before, and run `mono report`"
        )


@contextmanager
def session(home: Path) -> Iterator[sqlite3.Connection]:
    """A connection for one command or one request."""
    conn = open_db(home)
    try:
        yield conn
    finally:
        conn.close()


def copy(home: Path, target: Path) -> None:
    """A consistent copy of the store in a file, through SQLite's backup API.

    It is whole even while a server is writing to the store.
    """
    target.touch(mode=0o600)  # for the owner alone, whatever the process allows by default
    source = _connect(home / DB_FILE)
    made = sqlite3.connect(target)
    try:
        source.backup(made)
    finally:
        made.close()
        source.close()


def backup(home: Path, label: str = "mono") -> Path:
    """A consistent copy in backups/, through SQLite's backup API. Keeps the last 30."""
    folder = home / BACKUP_DIR
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{label}-{clock.now().strftime(_STAMP)}.db"
    copy(home, target)
    if label == "mono":
        for old in sorted(folder.glob("mono-*.db"))[:-KEEP_BACKUPS]:
            old.unlink()
    return target


def backup_if_due(home: Path, conn: sqlite3.Connection) -> Path | None:
    """The daily copy: a backup, unless one was made in the last day or there is nothing to keep.

    `mono serve` calls this when it starts and the pages call it as they are shown, so
    copies exist without anyone having to remember `mono backup`.
    """
    newest = max((path.name for path in (home / BACKUP_DIR).glob("mono-*.db")), default="")
    try:
        made = datetime.strptime(newest, f"mono-{_STAMP}.db").replace(tzinfo=UTC)
    except ValueError:
        made = None
    if made and clock.now() - made < BACKUP_EVERY:
        return None
    if conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() is None:
        return None
    return backup(home)

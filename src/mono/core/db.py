"""The one SQLite file: connections, numbered migrations, backups.

Standard library only, plain SQL. Each part of mono keeps its queries in its own
module; this module owns the file and its history.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mono.core import clock
from mono.core.home import BACKUP_DIR, DB_FILE
from mono.core.safe import SafeError

KEEP_BACKUPS = 30
BACKUP_EVERY = timedelta(days=1)  # how often a copy is made without being asked for
_STAMP = "%Y%m%dT%H%M%S.%fZ"  # in a backup's name: names in this shape sort by time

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
        # A line in the notes is imported once.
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
    """Open the store, bringing it up to date first. An existing store is backed up before."""
    steps = MIGRATIONS if migrations is None else migrations
    conn = _connect(home / DB_FILE)
    try:
        current = version(conn)
        if current > len(steps):
            raise SafeError("the data home was written by a newer mono than this one")
        if current < len(steps):
            if current:
                backup(home, label=f"before-migration-{current + 1}")
            for number in range(current + 1, len(steps) + 1):
                with transaction(conn):
                    for statement in steps[number - 1]:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {number}")
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def session(home: Path) -> Iterator[sqlite3.Connection]:
    """A connection for one command or one request."""
    conn = open_db(home)
    try:
        yield conn
    finally:
        conn.close()


def backup(home: Path, label: str = "mono") -> Path:
    """A consistent copy in backups/, through SQLite's backup API. Keeps the last 30."""
    folder = home / BACKUP_DIR
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{label}-{clock.now().strftime(_STAMP)}.db"
    target.touch(mode=0o600)  # for the owner alone, whatever the process allows by default
    source = _connect(home / DB_FILE)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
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

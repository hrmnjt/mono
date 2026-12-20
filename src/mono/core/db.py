"""The one SQLite file: connections, numbered migrations, backups.

Standard library only, plain SQL. Each part of mono keeps its queries in its own
module; this module owns the file and its history.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from mono.core import clock
from mono.core.home import BACKUP_DIR, DB_FILE
from mono.core.safe import SafeError

KEEP_BACKUPS = 30

# Numbered, forward-only. Migration N is MIGRATIONS[N - 1]; the file records the
# highest one applied in PRAGMA user_version. Never edit an entry once it has
# shipped: add a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = ()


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
    target = folder / f"{label}-{clock.now().strftime('%Y%m%dT%H%M%S.%fZ')}.db"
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

"""The export: every task and its change log in one file, which reads back without loss."""

import json
import os
import sqlite3
from pathlib import Path

from mono.core import clock, db
from mono.core.home import EXPORT_DIR, in_git_work_tree
from mono.core.safe import SafeError
from mono.tasks import store

FORMAT, VERSION = "mono-tasks", 3  # 2 carried tracked time, which a restore now leaves out
_CHANGE = ("seq", "at", "task_id", "kind", "before", "after", "source", "grp", "undoes")


def full(conn) -> dict:
    """Every task and the whole change log, void tasks included.

    The two are read as the store was at one moment. Read one after another while
    the app is in use, a decision could land between them, and the file would hold
    tasks that disagree with their own log: `restore` would refuse it.
    """
    tasks, changes = [], []
    with db.reading(conn):
        for row in conn.execute("SELECT * FROM tasks ORDER BY rowid"):
            task = {"id": row["id"]} | {name: row[name] for name in store.FIELDS}
            task["parked"] = bool(task["parked"])
            task["tags"] = json.loads(task["tags"])
            task["repeat"] = json.loads(task["repeat"]) if task["repeat"] else None
            tasks.append(task)
        for row in conn.execute("SELECT * FROM changes ORDER BY seq"):
            change = {name: row[name] for name in _CHANGE}
            change["before"] = json.loads(row["before"]) if row["before"] else None
            change["after"] = json.loads(row["after"])
            changes.append(change)
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported": clock.now().isoformat(),
        "tasks": tasks,
        "changes": changes,
    }


def restore(conn, data) -> tuple[int, int]:
    """Load a full export into an empty store: the same tasks and the same log.

    This is the one place that writes tasks without `store.write`, because it
    has to put the log back as it was. It checks the result against that log,
    and keeps nothing if they disagree.
    """
    if (
        not isinstance(data, dict)
        or data.get("format") != FORMAT
        or data.get("version") not in range(1, VERSION + 1)
    ):
        raise SafeError("that file is not a mono tasks export this version can read")
    if conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():
        raise SafeError("this data home already has tasks; restore into a new, empty one")
    task_columns = ("id", *store.FIELDS)
    try:
        with db.transaction(conn):
            for task in data["tasks"]:
                values = [store.stored(task[name]) for name in task_columns]
                conn.execute(_insert("tasks", task_columns), values)
            for change in data["changes"]:
                row = change | {"before": _text(change["before"]), "after": _text(change["after"])}
                conn.execute(_insert("changes", _CHANGE), [row[name] for name in _CHANGE])
            if store.replay(conn) != store.snapshot(conn):
                raise SafeError("the export disagrees with its own change log")
    except (KeyError, TypeError, ValueError, AttributeError, sqlite3.Error) as exc:
        raise SafeError("that export is damaged or incomplete; nothing was restored") from exc
    return len(data["tasks"]), len(data["changes"])


def _insert(table: str, columns: tuple[str, ...]) -> str:
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"


def _text(value) -> str | None:
    """A value from the log as the table keeps it: JSON text."""
    return None if value is None else json.dumps(value, ensure_ascii=False)


def save(home: Path, data: dict, out: Path | None = None) -> Path:
    """Write an export for its owner alone. It holds every task, so no repository may have it."""
    if out is None:
        folder = home / EXPORT_DIR
        folder.mkdir(mode=0o700, exist_ok=True)
        out = folder / f"{FORMAT}-{clock.now():%Y%m%dT%H%M%S.%fZ}.json"
    elif in_git_work_tree(out.parent):
        raise SafeError("an export holds your tasks: write it outside every git repository")
    try:
        handle = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise SafeError("there is already a file there, and mono does not overwrite it") from None
    except OSError:
        raise SafeError("mono could not write the export there") from None
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=1)
    return out


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise SafeError("mono could not read that file") from None
    except ValueError:
        raise SafeError("that file is not a mono tasks export this version can read") from None

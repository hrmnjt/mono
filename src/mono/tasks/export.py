"""Exports: mono's own full format, which reads back without loss, and Taskwarrior's JSON."""

import json
import os
import sqlite3
from datetime import UTC, date, datetime, time
from pathlib import Path

from mono.core import clock, db
from mono.core.home import EXPORT_DIR, in_git_work_tree
from mono.core.safe import SafeError
from mono.tasks import store
from mono.time import spans

FORMAT, VERSION = "mono-tasks", 2  # 2 added "time"; a version 1 file still restores
STATUS = {"open": "pending", "done": "completed", "dropped": "deleted"}  # theirs for ours
SOMEDAY = "99991230T000000Z"  # what Taskwarrior's own `wait:someday` means
_CHANGE = ("seq", "at", "task_id", "kind", "before", "after", "source", "grp", "undoes")


def full(conn) -> dict:
    """Every task, the whole change log and every span of time, void tasks included.

    The three are read as the store was at one moment. Read one after another while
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
        timed = spans.exported(conn)
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported": clock.now().isoformat(),
        "tasks": tasks,
        "changes": changes,
        "time": timed,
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
        or data.get("version")
        not in (
            1,
            VERSION,
        )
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
            spans.restore(conn, data.get("time", []))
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


def taskwarrior(conn) -> list[dict]:
    """The tasks as `task import` reads them. docs/tasks-design.md has the mapping."""
    logged = "SELECT task_id, MIN(at), MAX(at) FROM changes GROUP BY task_id"
    closing = "SELECT task_id, MAX(at) FROM changes WHERE kind IN ('done', 'drop') GROUP BY task_id"
    with db.reading(conn):  # the tasks and their log as they were at one moment
        times = {task_id: (first, last) for task_id, first, last in conn.execute(logged)}
        closed_at = dict(conn.execute(closing).fetchall())
        rows = conn.execute("SELECT * FROM tasks WHERE status != 'void' ORDER BY rowid").fetchall()
    out = []
    for row in rows:
        task = store.Task.from_row(row)
        entry, modified = times[task.id]
        item = {
            "uuid": task.id,
            "description": task.text,
            "status": STATUS[task.status],
            "project": task.area,
            "entry": _moment(entry),
            "modified": _moment(modified),
            "end": _moment(closed_at.get(task.id, entry)) if task.closed_on else None,
            "scheduled": _midnight(task.do_on),
            "wait": SOMEDAY if task.parked and task.status == "open" else None,
            "due": _midnight(task.deadline),
            "tags": list(task.tags),
            "mono_repeat": store.repeat_phrase(task),
            "mono_series": task.series,
        }
        out.append({name: value for name, value in item.items() if value})
    return out


def _moment(at: str) -> str:
    return datetime.fromisoformat(at).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _midnight(day: date | None) -> str | None:
    """A calendar day as Taskwarrior keeps it: the start of that day here, in UTC."""
    return _moment(clock.local(datetime.combine(day, time.min)).isoformat()) if day else None


def save(home: Path, data, name: str, out: Path | None = None) -> Path:
    """Write an export for its owner alone. It holds every task, so no repository may have it."""
    if out is None:
        folder = home / EXPORT_DIR
        folder.mkdir(mode=0o700, exist_ok=True)
        out = folder / f"{name}-{clock.now():%Y%m%dT%H%M%S.%fZ}.json"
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

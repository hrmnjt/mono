"""The export: every task, its change log, seen days and settings in one JSON file."""

import json
import os
import sqlite3
from pathlib import Path

from mono.core import clock, db
from mono.core.home import EXPORT_DIR, in_git_work_tree
from mono.core.safe import SafeError
from mono.tasks import store

FORMAT, VERSION = "mono-tasks", 1
_CHANGE = ("seq", "at", "task_id", "kind", "before", "after", "source", "grp", "undoes")


def full(conn: sqlite3.Connection) -> dict:
    """Every task, the whole change log, seen days, and settings as one snapshot."""
    tasks, changes, seen, saved_settings = [], [], [], {}
    with db.reading(conn):
        for row in conn.execute("SELECT * FROM tasks ORDER BY rowid"):
            task = {"id": row["id"]} | {name: row[name] for name in store.FIELDS}
            task["in_today"] = bool(task["in_today"])
            task["golden"] = bool(task["golden"])
            task["tags"] = json.loads(task["tags"])
            task["steps"] = json.loads(task["steps"])
            task["repeat"] = json.loads(task["repeat"]) if task["repeat"] else None
            tasks.append(task)
        for row in conn.execute("SELECT * FROM changes ORDER BY seq"):
            change = {name: row[name] for name in _CHANGE}
            change["before"] = json.loads(row["before"]) if row["before"] else None
            change["after"] = json.loads(row["after"])
            changes.append(change)
        seen = [row["day"] for row in conn.execute("SELECT day FROM seen_days ORDER BY day")]
        for row in conn.execute("SELECT key, value FROM settings ORDER BY key"):
            if row["key"].startswith("set."):
                saved_settings[row["key"]] = row["value"]
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported": clock.now().isoformat(),
        "tasks": tasks,
        "changes": changes,
        "seen_days": seen,
        "settings": saved_settings,
    }


def restore(conn: sqlite3.Connection, data) -> tuple[int, int]:
    """Load a full export into an empty store: the same tasks and the same log."""
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != VERSION:
        raise SafeError("that file is not a mono tasks export this version can read")
    if conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():
        raise SafeError("this data home already has tasks; restore into a new, empty one")
    try:
        if not isinstance(data.get("tasks"), list) or not isinstance(data.get("changes"), list):
            raise SafeError("that export is damaged or incomplete; nothing was restored")
        for task in data["tasks"]:
            if not isinstance(task, dict) or not isinstance(task.get("text"), str):
                raise SafeError("that export is damaged or incomplete; nothing was restored")
        for change in data["changes"]:
            if (
                not isinstance(change, dict)
                or not isinstance(change.get("after"), dict)
                or (change.get("before") is not None and not isinstance(change.get("before"), dict))
            ):
                raise SafeError("that export is damaged or incomplete; nothing was restored")
        task_columns = ("id", *store.FIELDS)
        with db.transaction(conn):
            for task in data["tasks"]:
                values = [store.stored(task[name]) for name in task_columns]
                conn.execute(_insert("tasks", task_columns), values)
            for change in data["changes"]:
                row = change | {"before": _text(change["before"]), "after": _text(change["after"])}
                conn.execute(_insert("changes", _CHANGE), [row[name] for name in _CHANGE])
            for day in data.get("seen_days", []):
                conn.execute("INSERT OR IGNORE INTO seen_days (day) VALUES (?)", (str(day),))
            for key, value in (data.get("settings") or {}).items():
                if isinstance(key, str) and key.startswith("set."):
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                        (key, str(value)),
                    )
            if store.replay(conn) != store.snapshot(conn):
                raise SafeError("the export disagrees with its own change log")
    except SafeError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, sqlite3.Error) as exc:
        raise SafeError("that export is damaged or incomplete; nothing was restored") from exc
    return len(data["tasks"]), len(data["changes"])


def _insert(table: str, columns: tuple[str, ...]) -> str:
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"


def _text(value) -> str | None:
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

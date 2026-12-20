"""Tasks: the model, the one function that changes them, undo, and the four lists."""

import calendar
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from mono.core import clock, db
from mono.core.safe import SafeError

AREAS = ("work", "personal")
LISTS = ("comb", "today", "later", "someday")
DEADLINE_SOON = 7  # a deadline this many days away, or past, is shown everywhere
CLOSED_FOR = 14  # days a closed task stays on the Recently closed page
FIELDS = (
    "text", "area", "status", "do_on", "parked", "deadline", "repeat", "repeat_phrase",
    "series", "tags", "source", "source_key", "closed_on",
)  # fmt: skip
_NOT_UNDONE = "grp NOT IN (SELECT undoes FROM changes WHERE undoes IS NOT NULL)"


class NoSuchTask(SafeError):
    status = 404


@dataclass(frozen=True)
class Task:
    id: str
    text: str
    area: str
    status: str
    do_on: date | None
    parked: bool
    deadline: date | None
    repeat: dict | None
    repeat_phrase: str | None
    series: str | None
    tags: tuple[str, ...]
    source: str
    source_key: str | None
    closed_on: date | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Task":
        day = lambda value: date.fromisoformat(value) if value else None  # noqa: E731
        return cls(
            id=row["id"], text=row["text"], area=row["area"], status=row["status"],
            do_on=day(row["do_on"]), parked=bool(row["parked"]), deadline=day(row["deadline"]),
            repeat=json.loads(row["repeat"]) if row["repeat"] else None,
            repeat_phrase=row["repeat_phrase"], series=row["series"],
            tags=tuple(json.loads(row["tags"])), source=row["source"],
            source_key=row["source_key"], closed_on=day(row["closed_on"]),
        )  # fmt: skip


@dataclass(frozen=True)
class Row:
    """A task as a list shows it."""

    task: Task
    days: int | None  # days since do_on; negative when it is ahead; None without a day
    moved: int  # how many times its day was moved, from the change log
    deadline_in: int | None  # days to the deadline, when that is past or soon


def new_id() -> str:
    return str(uuid.uuid4())


def _stored(value):
    """A Python value as the table and the log keep it."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    return value


# --- the one write function, and undo ----------------------------------------------


def write(conn, changes: list[tuple[str, str, dict]], source: str, undoes: str | None = None):
    """The only way a task changes: apply it and log it, in one transaction.

    Each change is (task id, kind, {field: new value}); an id not seen before is
    a creation. Everything in one call is one group, and a group is one undo
    step. Returns the group id, or None when nothing actually changed.
    """
    group, at, logged = new_id(), clock.now().isoformat(), 0
    with db.transaction(conn):
        for task_id, kind, values in changes:
            if not set(values) <= set(FIELDS):
                raise SafeError("that is not a field of a task")
            new = {field: _stored(value) for field, value in values.items()}
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                before = None
                marks = ", ".join("?" * (len(new) + 1))
                conn.execute(
                    f"INSERT INTO tasks (id, {', '.join(new)}) VALUES ({marks})",
                    (task_id, *new.values()),
                )
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                new = {field: row[field] for field in FIELDS}  # log the defaults too
            else:
                new = {field: value for field, value in new.items() if row[field] != value}
                if not new:
                    continue
                before = json.dumps({field: row[field] for field in new}, ensure_ascii=False)
                assignments = ", ".join(f"{field} = ?" for field in new)
                conn.execute(
                    f"UPDATE tasks SET {assignments} WHERE id = ?", (*new.values(), task_id)
                )
            conn.execute(
                "INSERT INTO changes (at, task_id, kind, before, after, source, grp, undoes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (at, task_id, kind, before, json.dumps(new, ensure_ascii=False), source, group,
                 undoes),
            )  # fmt: skip
            logged += 1
    return group if logged else None


def undo(conn, source: str) -> tuple[str, int] | None:
    """Reverse the latest group not yet undone, as a new group. The log is never rewritten.

    Returns what was undone as (kind, number of tasks), or None when there is nothing left.
    """
    latest = conn.execute(
        f"SELECT grp FROM changes WHERE undoes IS NULL AND {_NOT_UNDONE} ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        return None
    steps = conn.execute(
        "SELECT task_id, kind, before FROM changes WHERE grp = ? ORDER BY seq DESC",
        (latest["grp"],),
    ).fetchall()
    reversal = []
    for step in steps:
        # Put back what was there. A creation has nothing before it, and nothing
        # is ever deleted, so the task becomes void.
        back = json.loads(step["before"]) if step["before"] else {"status": "void"}
        reversal.append((step["task_id"], "undo", back))
    write(conn, reversal, source, undoes=latest["grp"])
    return steps[-1]["kind"], len({step["task_id"] for step in steps})


def replay(conn, upto: int | None = None) -> dict[str, dict]:
    """Every task as the log alone says it was after change number `upto` (default: now)."""
    state: dict[str, dict] = {}
    last = upto if upto is not None else 2**62
    for row in conn.execute(
        "SELECT task_id, after FROM changes WHERE seq <= ? ORDER BY seq", (last,)
    ):
        state.setdefault(row["task_id"], {}).update(json.loads(row["after"]))
    return state


def snapshot(conn) -> dict[str, dict]:
    """Every task as the table has it now, in the same terms as `replay`."""
    return {
        row["id"]: {field: row[field] for field in FIELDS}
        for row in conn.execute("SELECT * FROM tasks")
    }


# --- actions: the web app and the command line both call these ------------------------


def fields(text: str, area: str, **given) -> dict:
    """The checked fields of a new open task."""
    text = " ".join(text.split())  # one line
    if not text:
        raise SafeError("a task needs some text")
    if area not in AREAS:
        raise SafeError("the area must be work or personal")
    new = {
        "text": text, "area": area, "status": "open", "do_on": None, "parked": False,
        "deadline": None, "repeat": None, "repeat_phrase": None, "series": None, "tags": [],
        "source": "manual", "source_key": None, "closed_on": None,
    }  # fmt: skip
    return new | given


def add(conn, text: str, area: str, source: str, do_on: date | None = None, deadline=None) -> str:
    """A new task. It is for today unless a day is given."""
    task_id = new_id()
    new = fields(text, area, do_on=do_on or clock.today(), deadline=deadline)
    write(conn, [(task_id, "create", new)], source)
    return task_id


def act(conn, task_id: str, action: str, source: str, on: date | None = None) -> None:
    """One decision about one task: the actions behind the keys."""
    today, task = clock.today(), get(conn, task_id)
    if action == "reopen":
        if task.status not in ("done", "dropped"):
            raise SafeError("that task is not closed", task=task.id)
        write(conn, [(task.id, "reopen", {"status": "open", "closed_on": None})], source)
        return
    if task.status != "open":
        raise SafeError("that task is not open", task=task.id)
    if action in ("done", "drop"):
        closed = {"status": "done" if action == "done" else "dropped", "closed_on": today}
        write(conn, [(task.id, action, closed)], source)
    elif action == "park":
        write(conn, [(task.id, "park", {"do_on": None, "parked": True})], source)
    else:
        if action in ("today", "tomorrow", "week"):
            on = today + timedelta(days={"today": 0, "tomorrow": 1, "week": 7}[action])
        elif action == "month":
            on = month_later(today)
        elif action != "pick":
            raise SafeError("that is not an action mono knows")
        if on is None or on < today:
            raise SafeError("pick a day that is today or later")
        write(conn, [(task.id, "move", {"do_on": on, "parked": False})], source)


def edit(conn, task_id: str, source: str, *, text: str, area: str, deadline: date | None) -> None:
    task = get(conn, task_id)
    if task.status == "void":
        raise NoSuchTask("there is no such task")
    new = fields(text, area)
    changed = {"text": new["text"], "area": new["area"], "deadline": deadline}
    write(conn, [(task.id, "edit", changed)], source)


def month_later(day: date) -> date:
    """The same day next month, or that month's last day when it is shorter."""
    year, month = (day.year, day.month + 1) if day.month < 12 else (day.year + 1, 1)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


# --- reading ------------------------------------------------------------------------


def get(conn, task_id: str) -> Task:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NoSuchTask("there is no such task")
    return Task.from_row(row)


def find(conn, prefix: str) -> Task:
    """A task by its id or any unique start of it. Short ids are for typing, not identity."""
    if not re.fullmatch(r"[0-9a-f-]{4,36}", prefix):
        raise SafeError("a task id is at least 4 characters of 0-9, a-f and dashes")
    rows = conn.execute(
        "SELECT * FROM tasks WHERE id LIKE ? AND status != 'void' LIMIT 2", (prefix + "%",)
    ).fetchall()
    if not rows:
        raise NoSuchTask("there is no such task")
    if len(rows) > 1:
        raise SafeError("more than one task id starts like that; type more of it")
    return Task.from_row(rows[0])


def which_list(task: Task, today: date) -> str:
    """The one list an open task is in."""
    if task.parked:
        return "someday"
    if task.do_on is None or task.do_on < today:
        return "comb"
    return "today" if task.do_on == today else "later"


def lists(conn, today: date, area: str | None = None) -> dict[str, list[Task]]:
    """Every open task, in its list, in the order the list shows it."""
    out: dict[str, list[Task]] = {name: [] for name in LISTS}
    rows = conn.execute("SELECT * FROM tasks WHERE status = 'open' ORDER BY rowid").fetchall()
    for task in map(Task.from_row, rows):
        if area in (None, task.area):
            out[which_list(task, today)].append(task)
    far = date.max
    # Soonest deadline first, then the oldest day, with undated tasks last.
    out["comb"].sort(key=lambda t: (t.deadline or far, t.do_on or far))
    out["today"].sort(key=lambda t: (AREAS.index(t.area), t.deadline or far))
    out["later"].sort(key=lambda t: (t.do_on, t.deadline or far))
    return out


def closed(conn, today: date, area: str | None = None) -> list[Task]:
    """Done and dropped in the last 14 days, newest first."""
    since = (today - timedelta(days=CLOSED_FOR)).isoformat()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('done', 'dropped') AND closed_on >= ? "
        "ORDER BY closed_on DESC, rowid DESC",
        (since,),
    ).fetchall()
    return [task for task in map(Task.from_row, rows) if area in (None, task.area)]


def area_switch(conn) -> str | None:
    """The remembered area filter: work, personal, or None for all."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'area'").fetchone()
    return row["value"] if row and row["value"] in AREAS else None


def set_area_switch(conn, area: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('area', ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (area if area in AREAS else "all",),
    )


def deadline_in(task: Task, today: date) -> int | None:
    """Days to the deadline when it is past or within a week; otherwise None."""
    if task.deadline is None or (task.deadline - today).days > DEADLINE_SOON:
        return None
    return (task.deadline - today).days


def rows(conn, tasks: list[Task], today: date) -> list[Row]:
    """Tasks with what a row shows beside the text."""
    moved = dict(
        conn.execute(
            "SELECT task_id, COUNT(*) FROM changes "
            f"WHERE kind IN ('move', 'park') AND {_NOT_UNDONE} GROUP BY task_id"
        ).fetchall()
    )
    return [
        Row(
            task=task,
            days=(today - task.do_on).days if task.do_on else None,
            moved=moved.get(task.id, 0),
            deadline_in=deadline_in(task, today),
        )
        for task in tasks
    ]


# --- for `mono doctor` and `mono report`: counts and shapes, never values ---------------


def checks(home, conn) -> list[tuple[str, str]]:
    if replay(conn) == snapshot(conn):
        return [("ok", "every task matches its change log")]
    return [("FAIL", "the task table and the change log disagree; restore a backup")]


def section(home, conn) -> list[str]:
    def grouped(table: str, column: str, where: str = "") -> str:
        sql = f"SELECT {column}, COUNT(*) FROM {table} {where} GROUP BY 1 ORDER BY 1"
        return ", ".join(f"{name} {n}" for name, n in conn.execute(sql)) or "none"

    def count(what: str, table: str = "tasks", where: str = "") -> int:
        return conn.execute(f"SELECT COUNT({what}) FROM {table} {where}").fetchone()[0]

    in_lists = lists(conn, clock.today())
    lengths = sorted(row[0] for row in conn.execute("SELECT length(text) FROM tasks"))
    shape = f"{lengths[0]}/{lengths[len(lengths) // 2]}/{lengths[-1]}" if lengths else "none"
    still_open = "WHERE status = 'open'"
    return [
        f"by status: {grouped('tasks', 'status')}",
        f"open by area: {grouped('tasks', 'area', still_open)}",
        "open by list: " + ", ".join(f"{name} {len(in_lists[name])}" for name in LISTS),
        f"open with a deadline: {count('deadline', where=still_open)}, "
        f"with a repeat rule: {count('repeat', where=still_open)}, "
        f"with a repeat phrase kept: {count('repeat_phrase', where=still_open)}",
        f"text length min/median/max: {shape}",
        f"changes by kind: {grouped('changes', 'kind')}",
        f"changes by source: {grouped('changes', 'source')}",
        f"groups: {count('DISTINCT grp', 'changes')}, "
        f"undone: {count('DISTINCT undoes', 'changes')}",
    ]

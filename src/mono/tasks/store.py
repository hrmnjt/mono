"""Tasks: the model, the one function that changes them, undo and redo, and the four lists."""

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import NamedTuple

from mono.core import clock, db
from mono.core.safe import SafeError, mask
from mono.tasks import repeat as repeats

AREAS = ("work", "personal")
LISTS = ("comb", "today", "later", "someday")
DEADLINE_SOON = 7  # a deadline this many days away, or past, is shown everywhere
CLOSED_FOR = 14  # days a closed task stays on the Recently closed page
FIELDS = (
    "text", "area", "status", "do_on", "parked", "deadline", "repeat", "repeat_phrase",
    "series", "tags", "source", "source_key", "closed_on",
)  # fmt: skip
# A group is undone while an undo of it stands. A redo is logged as the undo of that
# undo, and from then on the undo no longer stands. Both conditions are about one row of
# `changes` and look up what undoes its group by the log's index on `undoes`, so they
# cost the same however long the log has grown.
_TAKEN_BACK = "EXISTS (SELECT 1 FROM changes AS later WHERE later.undoes = {of}.grp)"
_UNDONE = (
    "EXISTS (SELECT 1 FROM changes AS undo WHERE undo.undoes = changes.grp "
    f"AND NOT {_TAKEN_BACK.format(of='undo')})"
)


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


class Undone(NamedTuple):
    """The decision an undo took back, or a redo put back."""

    kind: str  # of its first change; "import" for an import
    tasks: int  # how many tasks it touched
    task: str  # the task it was about: the first of them


@dataclass(frozen=True)
class Row:
    """A task as a list shows it."""

    task: Task
    days: int | None  # days since do_on; negative when it is ahead; None without a day
    moved: int  # how many times its day was moved, from the change log
    deadline_in: int | None  # days to the deadline, when that is past or soon


def new_id() -> str:
    return str(uuid.uuid4())


def stored(value):
    """A Python value as the table and the log keep it."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    return value


# --- the one write function, undo and redo -----------------------------------------


def write(conn, changes: list[tuple[str, str, dict]], source: str, undoes: str | None = None):
    """The only way a task changes: apply it and log it, in one transaction.

    Each change is (task id, kind, {field: new value}); an id not seen before is
    a creation. Everything in one call is one group, and a group is one undo
    step. Returns the group id, or None when nothing actually changed.

    The next occurrence of a repeating task (kind `next`) is logged as made by
    its rule, in the group of the decision that caused it.
    """
    group, at, logged = new_id(), clock.now().isoformat(), 0
    with db.transaction(conn):
        for task_id, kind, values in changes:
            if not set(values) <= set(FIELDS):
                raise SafeError("that is not a field of a task")
            new = {field: stored(value) for field, value in values.items()}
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
                (at, task_id, kind, before, json.dumps(new, ensure_ascii=False),
                 "rule" if kind == "next" else source, group, undoes),
            )  # fmt: skip
            logged += 1
    return group if logged else None


def _reverse(conn, group: str, kind: str, source: str) -> None:
    """Put back what was there before a group, as a new group that says which one it undoes."""
    steps = conn.execute(
        "SELECT task_id, before FROM changes WHERE grp = ? ORDER BY seq DESC", (group,)
    ).fetchall()
    reversal = []
    for step in steps:
        # A creation has nothing before it, and nothing is ever deleted, so the
        # task becomes void.
        back = json.loads(step["before"]) if step["before"] else {"status": "void"}
        reversal.append((step["task_id"], kind, back))
    write(conn, reversal, source, undoes=group)


def _decision(conn, group: str) -> Undone:
    steps = conn.execute(
        "SELECT task_id, kind, source FROM changes WHERE grp = ? ORDER BY seq", (group,)
    ).fetchall()
    kind = "import" if steps[0]["source"] == "import" else steps[0]["kind"]
    return Undone(kind, len({step["task_id"] for step in steps}), steps[0]["task_id"])


def undo(conn, source: str) -> Undone | None:
    """Reverse the latest decision not yet undone, as a new group. The log is never rewritten.

    Returns the decision that was undone, or None when there is nothing left.
    """
    latest = conn.execute(
        f"SELECT grp FROM changes WHERE undoes IS NULL AND NOT {_UNDONE} ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        return None
    _reverse(conn, latest["grp"], "undo", source)
    return _decision(conn, latest["grp"])


def redoable(conn) -> str | None:
    """The undo that a redo would take back, if there is one.

    It is the latest undo that still stands, and only while no decision has been
    made after it: a new decision is the end of what can be put back.
    """
    # So it can only be among what was logged after the latest decision. Every page asks
    # this, and that end of the log is short however long the log is.
    decided = conn.execute(
        "SELECT seq FROM changes WHERE undoes IS NULL ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    latest = conn.execute(
        "SELECT grp FROM changes WHERE seq > ? "
        # It undid a decision, and has not been taken back itself.
        "AND EXISTS (SELECT 1 FROM changes AS was WHERE was.grp = changes.undoes "
        f"AND was.undoes IS NULL) AND NOT {_TAKEN_BACK.format(of='changes')} "
        "ORDER BY seq DESC LIMIT 1",
        (decided["seq"] if decided else 0,),
    ).fetchone()
    return latest["grp"] if latest else None


def redo(conn, source: str) -> Undone | None:
    """Take the latest undo back: one `u` too many is not the end of a task.

    Logged as the undo of that undo, in a new group. Returns the decision that is
    back in force, or None when there is nothing to put back.
    """
    group = redoable(conn)
    if group is None:
        return None
    decision = conn.execute("SELECT undoes FROM changes WHERE grp = ?", (group,)).fetchone()[0]
    _reverse(conn, group, "redo", source)
    return _decision(conn, decision)


def told(conn, verb: str, what: Undone | None, by_text: bool) -> str:
    """One sentence about an undo or a redo.

    A screen names the task by its text. The command line names it by its id.
    """
    if what is None:
        return f"Nothing to {verb}."
    did = {"undo": "Undid", "redo": "Redid"}[verb]
    if what.kind == "import":
        return f"{did} the import of {what.tasks} tasks."
    name = f"“{get(conn, what.task).text}”" if by_text else f"task {what.task[:8]}"
    return f"{did} {what.kind}: {name}."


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


def act(conn, task_id: str, action: str, source: str, on: date | None = None) -> date | None:
    """One decision about one task: the actions behind the keys.

    Closing a repeating task also makes its next occurrence, and returns that day.
    """
    today, task = clock.today(), get(conn, task_id)
    if action == "reopen":
        if task.status not in ("done", "dropped"):
            raise SafeError("that task is not closed", task=task.id)
        back = {"status": "open", "closed_on": None}
        others = "SELECT 1 FROM tasks WHERE series = ? AND status = 'open'"
        if task.series and conn.execute(others, (task.series,)).fetchone():
            back |= {"repeat": None, "series": None}  # the series has gone on without it
        write(conn, [(task.id, "reopen", back)], source)
        return None
    if task.status != "open":
        raise SafeError("that task is not open", task=task.id)
    if action in ("done", "drop"):
        closed = {"status": "done" if action == "done" else "dropped", "closed_on": today}
        changes = [(task.id, action, closed)]
        if task.repeat:
            # After today and after the day it was for, so closing one early does
            # not bring the same occurrence back, and missed ones are skipped.
            after = max(today, task.do_on or today)
            following = fields(
                task.text, task.area, do_on=repeats.next_after(task.repeat, after),
                repeat=task.repeat, series=task.series, tags=list(task.tags), source=task.source,
            )  # fmt: skip
            changes.append((new_id(), "next", following))
        write(conn, changes, source)  # closed first: a series has one open task at any moment
        return following["do_on"] if task.repeat else None
    if action == "park":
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
    return None


def edit(
    conn, task_id: str, source: str, *, text: str, area: str, deadline: date | None,
    repeat: str | None = None,
) -> None:  # fmt: skip
    """Change the text, area, deadline and repeat. `repeat` is a phrase; None leaves it alone."""
    task = get(conn, task_id)
    if task.status == "void":
        raise NoSuchTask("there is no such task")
    new = fields(text, area)
    changed = {"text": new["text"], "area": new["area"], "deadline": deadline}
    typed = " ".join((repeat or "").split())
    if repeat is not None and typed.lower() != repeat_phrase(task).lower():
        if typed:  # a new rule; a phrase that leaves the day open takes it from do_on
            rule = repeats.parse(typed, task.do_on)
            changed |= {"repeat": rule, "repeat_phrase": None, "series": task.series or new_id()}
        else:  # the way to end a series: remove the rule, then drop the task
            changed |= {"repeat": None}
    write(conn, [(task.id, "edit", changed)], source)


def repeat_phrase(task: Task) -> str:
    """The task's rule in words, or nothing."""
    return repeats.phrase(task.repeat) if task.repeat else ""


def month_later(day: date) -> date:
    """The same day next month, or that month's last day when it is shorter."""
    year, month = (day.year, day.month + 1) if day.month < 12 else (day.year + 1, 1)
    return repeats.day_in(year, month, day.day)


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
    # Only these tasks' own changes are read, by the log's index on the task.
    moved = dict(
        conn.execute(
            "SELECT task_id, COUNT(*) FROM changes "
            "WHERE task_id IN (SELECT value FROM json_each(?)) "
            f"AND kind IN ('move', 'park') AND NOT {_UNDONE} GROUP BY task_id",
            (json.dumps([task.id for task in tasks]),),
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


# What the audit log page shows of a change: the change itself, whether an undo of its
# group stands, and the task as it is now.
_HISTORY = (
    "SELECT changes.seq, changes.at, changes.task_id, changes.kind, changes.before, "
    f"changes.after, changes.source, changes.grp, {_UNDONE} AS undone, "
    "tasks.text, tasks.status FROM changes JOIN tasks ON tasks.id = changes.task_id "
    "WHERE (:area IS NULL OR tasks.area = :area) AND "
)
_LATEST = _HISTORY + "changes.seq < :before ORDER BY changes.seq DESC LIMIT :about"
_REST_OF_GROUP = _HISTORY + "changes.grp = :grp AND changes.seq < :before ORDER BY changes.seq DESC"


def history(conn, area: str | None = None, before: int | None = None, about: int = 200) -> list:
    """The latest changes before change number `before` (default: the end), newest first.

    About `about` of them: a group is never cut in two, so the last group is read to its
    start. The log only grows, and this reads it from one end by its numbers, so a page
    of it costs the same however long the log is.
    """
    asked = {"area": area, "before": before if before is not None else 2**62, "about": about}
    found = conn.execute(_LATEST, asked).fetchall()
    if found:
        asked |= {"grp": found[-1]["grp"], "before": found[-1]["seq"]}
        found += conn.execute(_REST_OF_GROUP, asked).fetchall()
    return found


def earlier(conn, seq: int, area: str | None = None) -> bool:
    """Whether the log holds a change before change number `seq`, for this area."""
    found = conn.execute(
        "SELECT 1 FROM changes JOIN tasks ON tasks.id = changes.task_id "
        "WHERE (:area IS NULL OR tasks.area = :area) AND changes.seq < :before LIMIT 1",
        {"area": area, "before": seq},
    ).fetchone()
    return found is not None


# --- for `mono doctor` and `mono report`: counts and shapes, never values ---------------


def sound(conn) -> bool:
    """Whether every task is what its change log says it is."""
    return replay(conn) == snapshot(conn)


db.SOUND.append(sound)  # an update to the store is refused if it would break this


def checks(home, conn) -> list[tuple[str, str]]:
    if sound(conn):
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
    kept = conn.execute(
        f"SELECT id, repeat_phrase FROM tasks {still_open} AND repeat_phrase IS NOT NULL"
    )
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
        f"undone: {count('DISTINCT undoes', 'changes', "WHERE kind = 'undo'")}, "
        f"put back by redo: {count('DISTINCT undoes', 'changes', "WHERE kind = 'redo'")}",
        "repeat phrases kept without a rule, masked:",
        *(f"  task {row['id'][:8]}: {mask(row['repeat_phrase'])}" for row in kept),
    ]

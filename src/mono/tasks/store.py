"""Tasks: the model, the one write function, undo/redo, ageing, drift, and the three places."""

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import NamedTuple

from mono.core import clock, db
from mono.core.safe import SafeError
from mono.tasks import line as lines
from mono.tasks import repeat as repeats
from mono.tasks import settings as cfg

PLACES = ("today", "week", "maybe")
RECENT_DRIFT_DAYS = 7  # a task that drifted to Maybe is named on the left for this many days
CLOSED_FOR = 14  # days a closed task stays on the Recently closed page
# `area`, `repeat_phrase` and `source_key` stay because earlier stores and logs name them.
FIELDS = (
    "num",
    "text",
    "area",
    "status",
    "do_on",
    "parked",
    "deadline",
    "repeat",
    "repeat_phrase",
    "series",
    "tags",
    "steps",
    "touched_on",
    "pinned",
    "parked_by",
    "parked_on",
    "source",
    "source_key",
    "closed_on",
)
# A group is undone while an undo of it stands. A redo is logged as the undo of that undo.
_TAKEN_BACK = "EXISTS (SELECT 1 FROM changes AS later WHERE later.undoes = {of}.grp)"
_UNDONE = (
    "EXISTS (SELECT 1 FROM changes AS undo WHERE undo.undoes = changes.grp "
    f"AND NOT {_TAKEN_BACK.format(of='undo')})"
)


class NoSuchTask(SafeError):
    status = 404


@dataclass(frozen=True)
class Step:
    id: str
    text: str
    done: bool

    def as_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "done": self.done}


@dataclass(frozen=True)
class Task:
    id: str
    num: int
    text: str
    area: str | None
    status: str
    do_on: date | None
    parked: bool
    deadline: date | None
    repeat: dict | None
    repeat_phrase: str | None
    series: str | None
    tags: tuple[str, ...]
    steps: tuple[Step, ...]
    touched_on: date | None
    pinned: bool
    parked_by: str | None
    parked_on: date | None
    source: str
    source_key: str | None
    closed_on: date | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Task":
        day = lambda value: date.fromisoformat(value) if value else None  # noqa: E731
        raw_steps = json.loads(row["steps"]) if row["steps"] else []
        steps = tuple(
            Step(id=str(s["id"]), text=str(s["text"]), done=bool(s.get("done", False)))
            for s in raw_steps
        )
        return cls(
            id=row["id"],
            num=int(row["num"]),
            text=row["text"],
            area=row["area"],
            status=row["status"],
            do_on=day(row["do_on"]),
            parked=bool(row["parked"]),
            deadline=day(row["deadline"]),
            repeat=json.loads(row["repeat"]) if row["repeat"] else None,
            repeat_phrase=row["repeat_phrase"],
            series=row["series"],
            tags=tuple(json.loads(row["tags"])),
            steps=steps,
            touched_on=day(row["touched_on"]),
            pinned=bool(row["pinned"]),
            parked_by=row["parked_by"],
            parked_on=day(row["parked_on"]),
            source=row["source"],
            source_key=row["source_key"],
            closed_on=day(row["closed_on"]),
        )


class Undone(NamedTuple):
    """The decision an undo took back, or a redo put back."""

    kind: str  # of its first change; "import" for an import
    tasks: int  # how many tasks it touched
    task: str  # the first task id it touched


@dataclass(frozen=True)
class Row:
    """A task with computed display metadata for the page."""

    task: Task
    place: str
    age: int
    moved: int
    deadline_in: int | None
    line_text: str


def new_id() -> str:
    return str(uuid.uuid4())


def new_step_id() -> str:
    return uuid.uuid4().hex[:10]


def stored(value):
    """A Python value as the table and the log keep it."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    return value


def _next_num(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COALESCE(MAX(num), 0) + 1 FROM tasks").fetchone()[0])


# --- the one write function, undo and redo -----------------------------------------


def write(
    conn: sqlite3.Connection,
    changes: list[tuple[str, str, dict]],
    source: str,
    undoes: str | None = None,
) -> str | None:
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
            new = {field: stored(value) for field, value in values.items()}
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                if "num" not in new or new["num"] is None:
                    new["num"] = _next_num(conn)
                before = None
                marks = ", ".join("?" * (len(new) + 1))
                conn.execute(
                    f"INSERT INTO tasks (id, {', '.join(new)}) VALUES ({marks})",
                    (task_id, *new.values()),
                )
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                new = {field: row[field] for field in FIELDS}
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
                (
                    at,
                    task_id,
                    kind,
                    before,
                    json.dumps(new, ensure_ascii=False),
                    "rule" if kind == "next" else source,
                    group,
                    undoes,
                ),
            )
            logged += 1
    return group if logged else None


def _reverse(conn: sqlite3.Connection, group: str, kind: str, source: str) -> None:
    """Put back what was there before a group, as a new group that says which one it undoes."""
    steps = conn.execute(
        "SELECT task_id, before FROM changes WHERE grp = ? ORDER BY seq DESC", (group,)
    ).fetchall()
    reversal = []
    for step in steps:
        # A creation has nothing before it, and nothing is ever deleted, so the task becomes void.
        back = json.loads(step["before"]) if step["before"] else {"status": "void", "pinned": 0}
        reversal.append((step["task_id"], kind, back))
    write(conn, reversal, source, undoes=group)


def _decision(conn: sqlite3.Connection, group: str) -> Undone:
    steps = conn.execute(
        "SELECT task_id, kind, source FROM changes WHERE grp = ? ORDER BY seq", (group,)
    ).fetchall()
    kind = "import" if steps[0]["source"] == "import" else steps[0]["kind"]
    # For a pin group that unpinned the old task first, name the newly pinned task.
    chosen = next((s["task_id"] for s in steps if s["kind"] == "pin"), steps[0]["task_id"])
    if any(s["kind"] == "pin" for s in steps):
        kind = "pin"
    return Undone(kind, len({step["task_id"] for step in steps}), chosen)


def undo(conn: sqlite3.Connection, source: str) -> Undone | None:
    """Reverse the latest user decision not yet undone. Never undoes automatic drift/migration."""
    latest = conn.execute(
        "SELECT grp FROM changes "
        f"WHERE undoes IS NULL AND source != 'auto' AND NOT {_UNDONE} "
        "ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        return None
    _reverse(conn, latest["grp"], "undo", source)
    return _decision(conn, latest["grp"])


def redoable(conn: sqlite3.Connection) -> str | None:
    """The undo that a redo would take back, if no user decision has been made after it."""
    decided = conn.execute(
        "SELECT seq FROM changes WHERE undoes IS NULL AND source != 'auto' "
        "ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    latest = conn.execute(
        "SELECT grp FROM changes WHERE seq > ? "
        "AND EXISTS (SELECT 1 FROM changes AS was WHERE was.grp = changes.undoes "
        f"AND was.undoes IS NULL) AND NOT {_TAKEN_BACK.format(of='changes')} "
        "ORDER BY seq DESC LIMIT 1",
        (decided["seq"] if decided else 0,),
    ).fetchone()
    return latest["grp"] if latest else None


def redo(conn: sqlite3.Connection, source: str) -> Undone | None:
    """Take the latest undo back, logged as the undo of that undo."""
    group = redoable(conn)
    if group is None:
        return None
    decision = conn.execute("SELECT undoes FROM changes WHERE grp = ?", (group,)).fetchone()[0]
    _reverse(conn, group, "redo", source)
    return _decision(conn, decision)


def told(conn: sqlite3.Connection, verb: str, what: Undone | None, by_text: bool) -> str:
    """One sentence about an undo or a redo. Web names by text, CLI names by id."""
    if what is None:
        return f"Nothing to {verb}."
    did = {"undo": "Undid", "redo": "Redid"}[verb]
    if what.kind == "import":
        return f"{did} the import of {what.tasks} tasks."
    task = get(conn, what.task)
    name = f"“{task.text}”" if by_text else f"task #{task.num} ({what.task[:8]})"
    return f"{did} {what.kind}: {name}."


def replay(conn: sqlite3.Connection, upto: int | None = None) -> dict[str, dict]:
    """Every task as the log alone says it was after change number `upto` (default: now)."""
    state: dict[str, dict] = {}
    last = upto if upto is not None else 2**62
    for row in conn.execute(
        "SELECT task_id, after FROM changes WHERE seq <= ? ORDER BY seq", (last,)
    ):
        state.setdefault(row["task_id"], {}).update(json.loads(row["after"]))
    return state


def snapshot(conn: sqlite3.Connection) -> dict[str, dict]:
    """Every task as the table has it now, in the same terms as `replay`."""
    return {
        row["id"]: {field: row[field] for field in FIELDS}
        for row in conn.execute("SELECT * FROM tasks")
    }


# --- ageing, seen days, drift, and the three places ---------------------------------


def seen_days(conn: sqlite3.Connection) -> tuple[date, ...]:
    """Calendar days on which mono was opened, oldest first."""
    rows = conn.execute("SELECT day FROM seen_days ORDER BY day").fetchall()
    return tuple(date.fromisoformat(row["day"]) for row in rows)


def record_seen(conn: sqlite3.Connection, day: date) -> bool:
    """Record that mono was opened on `day`. Idempotent; returns True if newly inserted."""
    iso = day.isoformat()
    if conn.execute("SELECT 1 FROM seen_days WHERE day = ?", (iso,)).fetchone():
        return False
    with db.transaction(conn):
        conn.execute("INSERT OR IGNORE INTO seen_days (day) VALUES (?)", (iso,))
    return True


def week_end(today: date, week_starts: int = 6) -> date:
    """The last day of this week before the week starts over on `week_starts` (Sun=0..Sat=6)."""
    return today + timedelta(days=(week_starts + 6 - lines.sunday0(today)) % 7)


def is_up(task: Task, today: date) -> bool:
    """Whether an open task is up today (due today or earlier, and not parked)."""
    return (
        task.status == "open" and not task.parked and task.do_on is not None and task.do_on <= today
    )


def place_of(task: Task, today: date, week_starts: int = 6) -> str:
    """Where a task sits: today, week, maybe, or its closed status."""
    if task.status != "open":
        return task.status
    if task.parked or task.do_on is None or task.do_on > week_end(today, week_starts):
        return "maybe"
    return "today" if task.do_on <= today else "week"


def age(task: Task, today: date, seen: tuple[date, ...]) -> int:
    """Days mono was opened since this task came up or was last touched."""
    if not is_up(task, today) or task.do_on is None:
        return 0
    since = max(task.touched_on, task.do_on) if task.touched_on else task.do_on
    return sum(1 for d in seen if since < d <= today)


def pressure(task: Task, today: date, seen: tuple[date, ...], near: int) -> int:
    """How strongly a task rises up Today: near hard dates first, then days passed over."""
    if task.deadline is not None and (task.deadline - today).days <= near:
        return 100 - (task.deadline - today).days
    return age(task, today, seen)


def drift(conn: sqlite3.Connection, today: date) -> list[str]:
    """Move open tasks passed over for `life` seen days (with no hard date) to Maybe."""
    life = cfg.values(conn)["life"]
    seen = seen_days(conn)
    rows = conn.execute("SELECT * FROM tasks WHERE status = 'open' AND parked = 0").fetchall()
    changes: list[tuple[str, str, dict]] = []
    for row in rows:
        task = Task.from_row(row)
        if not is_up(task, today) or task.deadline is not None:
            continue
        if age(task, today, seen) < life:
            continue
        changes.append(
            (
                task.id,
                "drift",
                {
                    "do_on": None,
                    "parked": True,
                    "pinned": False,
                    "parked_by": "itself",
                    "parked_on": today,
                },
            )
        )
    if changes:
        write(conn, changes, "auto")
    return [task_id for task_id, _, _ in changes]


def _settle_comb_once(conn: sqlite3.Connection, today: date) -> list[str]:
    """On the first open after upgrading from a pre-rebuild store, settle stale comb tasks calmly.

    Tasks overdue by at least `life` days without a hard date move to Maybe (recorded as
    automatic drift so nothing is lost and they appear under 'Went to maybe by itself').
    Recent overdue tasks and tasks with hard dates stay in Today.
    """
    flag = conn.execute("SELECT value FROM settings WHERE key = 'settle_comb'").fetchone()
    if not flag or flag["value"] != "1":
        return []
    life = cfg.values(conn)["life"]
    cutoff = today - timedelta(days=life)
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status = 'open' AND parked = 0 "
        "AND do_on IS NOT NULL AND do_on <= ? AND deadline IS NULL",
        (cutoff.isoformat(),),
    ).fetchall()
    changes = [
        (
            row["id"],
            "drift",
            {
                "do_on": None,
                "parked": True,
                "pinned": False,
                "parked_by": "itself",
                "parked_on": today,
            },
        )
        for row in rows
    ]
    if changes:
        write(conn, changes, "auto")
    with db.transaction(conn):
        conn.execute("DELETE FROM settings WHERE key = 'settle_comb'")
    return [task_id for task_id, _, _ in changes]


def open_day(conn: sqlite3.Connection, today: date | None = None) -> list[str]:
    """Start or revisit `today`: idempotently record the day and drift overdue tasks to Maybe."""
    day = today or clock.today()
    record_seen(conn, day)
    settled = _settle_comb_once(conn, day)
    drifted = drift(conn, day)
    return settled + drifted


# --- actions: the web app and the command line both call these ----------------------


def _clean_tags(tags: tuple[str, ...] | list[str]) -> list[str]:
    out: list[str] = []
    for raw in tags:
        t = str(raw).strip().lstrip("#").lower()
        if t and t not in out:
            out.append(t)
    return out


def fields(text: str, **given) -> dict:
    """The checked fields of a new task."""
    text = " ".join(text.split())
    if not text:
        raise SafeError("a task needs some text")
    today = clock.today()
    new = {
        "text": text,
        "area": None,
        "status": "open",
        "do_on": None,
        "parked": False,
        "deadline": None,
        "repeat": None,
        "repeat_phrase": None,
        "series": None,
        "tags": [],
        "steps": [],
        "touched_on": today,
        "pinned": False,
        "parked_by": None,
        "parked_on": None,
        "source": "manual",
        "source_key": None,
        "closed_on": None,
    }
    merged = new | given
    if "tags" in merged:
        merged["tags"] = _clean_tags(merged["tags"])
    if merged["parked"]:
        merged["do_on"] = None
        if not merged.get("parked_by"):
            merged["parked_by"] = "hand"
        if not merged.get("parked_on"):
            merged["parked_on"] = today
    return merged


def add(
    conn: sqlite3.Connection,
    text: str,
    source: str,
    do_on: date | None = None,
    deadline: date | None = None,
    tags: tuple[str, ...] | list[str] = (),
    parked: bool = False,
    repeat_rule: dict | None = None,
    steps: list[dict] | None = None,
    touched_on: date | None = None,
    pinned: bool = False,
    done: bool = False,
) -> str:
    """Add a new task. It is for today unless `do_on`, `deadline`, or `parked` says otherwise."""
    today = clock.today()
    task_id = new_id()
    day = None if parked else (do_on or deadline or today)
    series = new_id() if repeat_rule else None
    extra: dict = {
        "do_on": today if done else day,
        "parked": False if done else parked,
        "deadline": None if done else deadline,
        "repeat": None if (done or parked) else repeat_rule,
        "series": None if (done or parked) else series,
        "tags": list(tags),
        "steps": steps or [],
        "touched_on": touched_on or today,
        "pinned": False if done else pinned,
        "status": "done" if done else "open",
        "closed_on": today if done else None,
    }
    if parked and not done:
        extra["parked_by"] = "hand"
        extra["parked_on"] = today
    new = fields(text, **extra)
    changes: list[tuple[str, str, dict]] = []
    if new["pinned"]:
        for row in conn.execute("SELECT id FROM tasks WHERE pinned = 1 AND status = 'open'"):
            changes.append((row["id"], "unpin", {"pinned": False}))
    changes.append((task_id, "create", new))
    write(conn, changes, source)
    return task_id


def add_line(
    conn: sqlite3.Connection,
    raw: str,
    source: str,
    default_tags: tuple[str, ...] = (),
    context_task_id: str | None = None,
) -> tuple[str, str, str]:
    """Handle one line typed in the top bar: a task, `- a step`, or `x already done`.

    Returns (kind, task_id, description_text) where kind is 'step', 'done', or 'task'.
    """
    v = raw.strip()
    if not v:
        raise SafeError("a task needs some text")

    if re.match(r"^-\s+\S", v):
        if not context_task_id:
            raise SafeError("there is no task to give a step to")
        step_text = re.sub(r"^-\s+", "", v).strip()
        add_step(conn, context_task_id, step_text, source)
        return "step", context_task_id, step_text

    logged = bool(re.match(r"^x\s+\S", v, re.IGNORECASE))
    body = re.sub(r"^x\s+", "", v, flags=re.IGNORECASE) if logged else v
    parsed = lines.read_line(body, clock.today())
    if not parsed.text:
        raise SafeError("a task needs some text")
    tags = parsed.tags if parsed.tags else default_tags
    task_id = add(
        conn,
        parsed.text,
        source,
        do_on=None if parsed.maybe else parsed.day,
        deadline=parsed.deadline,
        tags=tags,
        parked=parsed.maybe and not logged,
        repeat_rule=parsed.repeat,
        done=logged,
    )
    return ("done" if logged else "task"), task_id, parsed.text


def act(
    conn: sqlite3.Connection,
    task_id: str,
    action: str,
    source: str,
    on: date | None = None,
    hard: bool = False,
    repeat_rule: dict | None = None,
) -> date | None:
    """One decision about one task. Closing a repeating task creates its next occurrence."""
    today, task = clock.today(), get(conn, task_id)
    if action == "reopen":
        if task.status not in ("done", "dropped"):
            raise SafeError("that task is not closed", task=task.id)
        back: dict = {
            "status": "open",
            "closed_on": None,
            "do_on": today,
            "parked": False,
            "parked_by": None,
            "parked_on": None,
            "touched_on": today,
        }
        others = "SELECT 1 FROM tasks WHERE series = ? AND status = 'open'"
        if task.series and conn.execute(others, (task.series,)).fetchone():
            back |= {"repeat": None, "series": None}
        write(conn, [(task.id, "reopen", back)], source)
        return None

    if task.status != "open":
        raise SafeError("that task is not open", task=task.id)

    if action in ("done", "drop"):
        closed = {
            "status": "done" if action == "done" else "dropped",
            "closed_on": today,
            "pinned": False,
        }
        changes: list[tuple[str, str, dict]] = [(task.id, action, closed)]
        following_day: date | None = None
        if task.repeat:
            after = max(today, task.do_on or today)
            following_day = repeats.next_after(task.repeat, after)
            unticked = [{"id": new_step_id(), "text": s.text, "done": False} for s in task.steps]
            following = fields(
                task.text,
                do_on=following_day,
                repeat=task.repeat,
                series=task.series,
                tags=list(task.tags),
                steps=unticked,
                touched_on=today,
                source=task.source,
            )
            changes.append((new_id(), "next", following))
        write(conn, changes, source)
        return following_day

    if action == "park":
        write(
            conn,
            [
                (
                    task.id,
                    "park",
                    {
                        "do_on": None,
                        "parked": True,
                        "pinned": False,
                        "parked_by": "hand",
                        "parked_on": today,
                        "touched_on": today,
                    },
                )
            ],
            source,
        )
        return None

    if action == "today":
        kind = "stay" if is_up(task, today) else "move"
        write(
            conn,
            [
                (
                    task.id,
                    kind,
                    {
                        "do_on": today,
                        "parked": False,
                        "parked_by": None,
                        "parked_on": None,
                        "touched_on": today,
                    },
                )
            ],
            source,
        )
        return None

    if action == "now":
        changes = []
        for row in conn.execute(
            "SELECT id FROM tasks WHERE pinned = 1 AND status = 'open' AND id != ?",
            (task.id,),
        ):
            changes.append((row["id"], "unpin", {"pinned": False}))
        changes.append(
            (
                task.id,
                "pin",
                {
                    "do_on": today,
                    "parked": False,
                    "parked_by": None,
                    "parked_on": None,
                    "touched_on": today,
                    "pinned": True,
                },
            )
        )
        write(conn, changes, source)
        return None

    if action in ("due", "pick"):
        if on is None or on < today:
            raise SafeError("pick a day that is today or later")
        update: dict = {
            "do_on": on,
            "parked": False,
            "parked_by": None,
            "parked_on": None,
            "touched_on": today,
        }
        if on > today:
            update["pinned"] = False
        if hard:
            update["deadline"] = on
        if repeat_rule is not None:
            update["repeat"] = repeat_rule
            update["series"] = task.series or new_id()
        write(conn, [(task.id, "move", update)], source)
        return None

    raise SafeError("that is not an action mono knows")


def due_text(conn: sqlite3.Connection, task_id: str, raw: str, source: str) -> str:
    """Apply a natural due string (`fri`, `+3`, `12 mar!`, `maybe`, `sat every week`)."""
    today = clock.today()
    when, hard = lines.read_due(raw, today)
    if when is None:
        raise SafeError("that is not a day mono can read")
    if when.maybe:
        act(conn, task_id, "park", source)
        return "maybe"
    act(conn, task_id, "due", source, on=when.day, hard=hard, repeat_rule=when.repeat)
    assert when.day is not None
    return when.day.isoformat()


def edit_line(conn: sqlite3.Connection, task_id: str, raw: str, source: str) -> str:
    """Edit a task from its one-line representation. An empty line drops the task."""
    today, task = clock.today(), get(conn, task_id)
    if task.status == "void":
        raise NoSuchTask("there is no such task")
    parsed = lines.read_line(raw, today)
    if not parsed.text:
        if task.status == "open":
            act(conn, task.id, "drop", source)
        return "dropped"

    update: dict = {
        "text": " ".join(parsed.text.split()),
        "deadline": parsed.deadline,
        "tags": _clean_tags(parsed.tags),
        "touched_on": today,
    }
    if not parsed.maybe and parsed.repeat != task.repeat:
        update["repeat"] = parsed.repeat
        if parsed.repeat is not None and not task.series:
            update["series"] = new_id()
    if task.status == "open":
        if parsed.maybe:
            update |= {
                "do_on": None,
                "parked": True,
                "pinned": False,
                "parked_by": "hand",
                "parked_on": today,
            }
        else:
            day = parsed.day or parsed.deadline or today
            if day == today and is_up(task, today):
                # Keep original overdue day or refresh to today? Touching refreshes age to 0.
                update |= {"do_on": today, "parked": False, "parked_by": None, "parked_on": None}
            else:
                update |= {
                    "do_on": day,
                    "parked": False,
                    "parked_by": None,
                    "parked_on": None,
                }
                if day > today:
                    update["pinned"] = False
    write(conn, [(task.id, "edit", update)], source)
    return "saved"


def add_step(conn: sqlite3.Connection, task_id: str, text: str, source: str) -> str:
    """Append a step to a task, keeping the task fresh."""
    cleaned = " ".join(text.split())
    if not cleaned:
        raise SafeError("a step needs some text")
    task = get(conn, task_id)
    if task.status != "open":
        raise SafeError("that task is not open", task=task.id)
    step_id = new_step_id()
    steps = [s.as_dict() for s in task.steps] + [{"id": step_id, "text": cleaned, "done": False}]
    write(conn, [(task.id, "step", {"steps": steps, "touched_on": clock.today()})], source)
    return step_id


def toggle_step(conn: sqlite3.Connection, task_id: str, step_id: str, source: str) -> bool:
    """Tick or untick one step of a task, keeping the task fresh."""
    task = get(conn, task_id)
    if task.status == "void":
        raise NoSuchTask("there is no such task")
    found = None
    steps = []
    for s in task.steps:
        if s.id == step_id:
            found = not s.done
            steps.append({"id": s.id, "text": s.text, "done": found})
        else:
            steps.append(s.as_dict())
    if found is None:
        raise NoSuchTask("there is no such step")
    write(conn, [(task.id, "step", {"steps": steps, "touched_on": clock.today()})], source)
    return found


def edit_step(conn: sqlite3.Connection, task_id: str, step_id: str, text: str, source: str) -> str:
    """Rename a step, or remove it if `text` is empty."""
    task = get(conn, task_id)
    if task.status == "void":
        raise NoSuchTask("there is no such task")
    cleaned = " ".join(text.split())
    exists = any(s.id == step_id for s in task.steps)
    if not exists:
        raise NoSuchTask("there is no such step")
    if not cleaned:
        steps = [s.as_dict() for s in task.steps if s.id != step_id]
        result = "removed"
    else:
        steps = [
            {"id": s.id, "text": cleaned, "done": s.done} if s.id == step_id else s.as_dict()
            for s in task.steps
        ]
        result = "saved"
    write(conn, [(task.id, "step", {"steps": steps, "touched_on": clock.today()})], source)
    return result


def repeat_phrase(task: Task) -> str:
    return repeats.phrase(task.repeat) if task.repeat else ""


# --- reading ------------------------------------------------------------------------


def get(conn: sqlite3.Connection, task_id: str) -> Task:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NoSuchTask("there is no such task")
    return Task.from_row(row)


def find(conn: sqlite3.Connection, ref: str) -> Task:
    """Find a task by short number (`42` or `#42`) or unique UUID prefix (>= 4 hex chars)."""
    s = ref.strip().lstrip("#")
    if s.isascii() and s.isdigit():
        row = conn.execute(
            "SELECT * FROM tasks WHERE num = ? AND status != 'void'", (int(s),)
        ).fetchone()
        if row is None:
            raise NoSuchTask("there is no such task")
        return Task.from_row(row)
    if not re.fullmatch(r"[0-9a-f-]{4,36}", s):
        raise SafeError("a task id is a number or at least 4 characters of 0-9, a-f and dashes")
    rows = conn.execute(
        "SELECT * FROM tasks WHERE id LIKE ? AND status != 'void' LIMIT 2", (s + "%",)
    ).fetchall()
    if not rows:
        raise NoSuchTask("there is no such task")
    if len(rows) > 1:
        raise SafeError("more than one task id starts like that; type more of it")
    return Task.from_row(rows[0])


def all_tasks(conn: sqlite3.Connection) -> list[Task]:
    """Every non-void task, ordered by creation (rowid)."""
    rows = conn.execute("SELECT * FROM tasks WHERE status != 'void' ORDER BY rowid").fetchall()
    return [Task.from_row(row) for row in rows]


def all_tags(conn: sqlite3.Connection) -> list[str]:
    """Every tag currently in use on non-void tasks, sorted."""
    found: set[str] = set()
    for row in conn.execute("SELECT tags FROM tasks WHERE status != 'void'"):
        found.update(json.loads(row["tags"]))
    return sorted(found)


def moved_counts(conn: sqlite3.Connection, task_ids: list[str]) -> dict[str, int]:
    """How many times each task was moved (not undone), from the change log."""
    if not task_ids:
        return {}
    return dict(
        conn.execute(
            "SELECT task_id, COUNT(*) FROM changes "
            "WHERE task_id IN (SELECT value FROM json_each(?)) "
            f"AND kind IN ('move', 'park') AND NOT {_UNDONE} GROUP BY task_id",
            (json.dumps(task_ids),),
        ).fetchall()
    )


def done_order(conn: sqlite3.Connection, task_ids: list[str]) -> dict[str, int]:
    """The latest `done` change sequence number for each task, for sorting Done today."""
    if not task_ids:
        return {}
    return dict(
        conn.execute(
            "SELECT task_id, MAX(seq) FROM changes "
            "WHERE task_id IN (SELECT value FROM json_each(?)) "
            "AND kind IN ('done', 'create') GROUP BY task_id",
            (json.dumps(task_ids),),
        ).fetchall()
    )


def matches_query(task: Task, query: str) -> bool:
    """Whether `task` matches a search query of words, `#tag` prefixes, and task numbers."""
    words: list[str] = []
    tags: list[str] = []
    for token in query.strip().lower().split():
        if token.startswith("#"):
            if len(token) > 1:
                tags.append(token[1:])
        else:
            words.append(token)
    if not all(any(t.startswith(part) for t in task.tags) for part in tags):
        return False
    lower_text = task.text.lower()
    lower_steps = [s.text.lower() for s in task.steps]
    num_str = str(task.num)
    return all(w in lower_text or w == num_str or any(w in st for st in lower_steps) for w in words)


def places(
    conn: sqlite3.Connection,
    today: date,
    query: str = "",
) -> dict[str, list[Task]]:
    """Every task sorted into today, done_today, week, maybe, and (when searching) past."""
    s = cfg.values(conn)
    seen = seen_days(conn)
    week_starts = s["week_starts"]
    near = s["near"]

    out: dict[str, list[Task]] = {
        "today": [],
        "done_today": [],
        "week": [],
        "maybe": [],
        "past": [],
    }
    tasks = all_tasks(conn)
    rank = {t.id: idx for idx, t in enumerate(tasks)}
    for t in tasks:
        if query and not matches_query(t, query):
            continue
        p = place_of(t, today, week_starts)
        if p == "today":
            out["today"].append(t)
        elif p == "week":
            out["week"].append(t)
        elif p == "maybe":
            out["maybe"].append(t)
        elif p == "done":
            if t.closed_on == today:
                out["done_today"].append(t)
            elif query:
                out["past"].append(t)

    out["today"].sort(key=lambda t: (-int(t.pinned), -pressure(t, today, seen, near), rank[t.id]))
    order = done_order(conn, [t.id for t in out["done_today"] + out["past"]])
    out["done_today"].sort(key=lambda t: order.get(t.id, rank[t.id]))
    out["week"].sort(key=lambda t: (t.do_on or date.max, rank[t.id]))
    out["maybe"].sort(
        key=lambda t: (
            t.do_on is None,
            -(t.parked_on.toordinal() if t.parked_on else 0)
            if t.do_on is None
            else t.do_on.toordinal(),
            rank[t.id],
        )
    )
    out["past"].sort(
        key=lambda t: (
            -(t.closed_on.toordinal() if t.closed_on else 0),
            -order.get(t.id, rank[t.id]),
        )
    )
    out["past"] = out["past"][:30]
    return out


def day_view(
    conn: sqlite3.Connection, day: date, today: date, query: str = ""
) -> dict[str, list[Task]]:
    """What one calendar day holds: open due on it, hard dates on it, and done on it."""
    tasks = [t for t in all_tasks(conn) if not query or matches_query(t, query)]
    open_list = [t for t in tasks if t.status == "open" and t.do_on == day and day > today]
    hard_list = [
        t
        for t in tasks
        if t.status == "open" and t.deadline == day and not (t.do_on == day and day > today)
    ]
    done_list = [t for t in tasks if t.status == "done" and t.closed_on == day]
    return {"open": open_list, "hard": hard_list, "done": done_list}


def closed(conn: sqlite3.Connection, today: date) -> list[Task]:
    """Done and dropped in the last 14 days, newest first."""
    since = (today - timedelta(days=CLOSED_FOR)).isoformat()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('done', 'dropped') AND closed_on >= ? "
        "ORDER BY closed_on DESC, rowid DESC",
        (since,),
    ).fetchall()
    return [Task.from_row(row) for row in rows]


def rows_for(conn: sqlite3.Connection, tasks: list[Task], today: date) -> list[Row]:
    """Attach age, moved count, deadline distance, and editable one-line text to tasks."""
    s = cfg.values(conn)
    seen = seen_days(conn)
    moved = moved_counts(conn, [t.id for t in tasks])
    out: list[Row] = []
    for t in tasks:
        p = place_of(t, today, s["week_starts"])
        d_in = (t.deadline - today).days if t.deadline is not None else None
        editable = lines.write_line(
            t.text,
            t.do_on,
            t.parked,
            t.deadline,
            t.repeat,
            t.tags,
            today,
            is_up=is_up(t, today),
        )
        out.append(
            Row(
                task=t,
                place=p,
                age=age(t, today, seen),
                moved=moved.get(t.id, 0),
                deadline_in=d_in,
                line_text=editable,
            )
        )
    return out


# --- audit log queries --------------------------------------------------------------

_HISTORY = (
    "SELECT changes.seq, changes.at, changes.task_id, changes.kind, changes.before, "
    f"changes.after, changes.source, changes.grp, {_UNDONE} AS undone, "
    "tasks.num, tasks.text, tasks.status FROM changes JOIN tasks ON tasks.id = changes.task_id "
    "WHERE "
)
_LATEST = _HISTORY + "changes.seq < :before ORDER BY changes.seq DESC LIMIT :about"
_REST_OF_GROUP = _HISTORY + "changes.grp = :grp AND changes.seq < :before ORDER BY changes.seq DESC"


def history(conn: sqlite3.Connection, before: int | None = None, about: int = 200) -> list:
    asked = {"before": before if before is not None else 2**62, "about": about}
    found = conn.execute(_LATEST, asked).fetchall()
    if found:
        asked |= {"grp": found[-1]["grp"], "before": found[-1]["seq"]}
        found += conn.execute(_REST_OF_GROUP, asked).fetchall()
    return found


def earlier(conn: sqlite3.Connection, seq: int) -> bool:
    found = conn.execute(
        "SELECT 1 FROM changes WHERE seq < :before LIMIT 1", {"before": seq}
    ).fetchone()
    return found is not None


# --- for `mono doctor` and `mono report`: counts and shapes, never values -----------


def sound(conn: sqlite3.Connection) -> bool:
    """Whether every task is what its change log says it is."""
    return replay(conn) == snapshot(conn)


db.SOUND.append(sound)


def checks(home, conn: sqlite3.Connection) -> list[tuple[str, str]]:
    if sound(conn):
        return [("ok", "every task matches its change log")]
    return [("FAIL", "the task table and the change log disagree; restore a backup")]


def section(home, conn: sqlite3.Connection) -> list[str]:
    def grouped(table: str, column: str, where: str = "") -> str:
        sql = f"SELECT {column}, COUNT(*) FROM {table} {where} GROUP BY 1 ORDER BY 1"
        return ", ".join(f"{name} {n}" for name, n in conn.execute(sql)) or "none"

    def count(what: str, table: str = "tasks", where: str = "") -> int:
        return conn.execute(f"SELECT COUNT({what}) FROM {table} {where}").fetchone()[0]

    in_places = places(conn, clock.today())
    lengths = sorted(row[0] for row in conn.execute("SELECT length(text) FROM tasks"))
    shape = f"{lengths[0]}/{lengths[len(lengths) // 2]}/{lengths[-1]}" if lengths else "none"
    still_open = "WHERE status = 'open'"
    steps_count = sum(
        len(json.loads(r[0])) for r in conn.execute("SELECT steps FROM tasks WHERE status = 'open'")
    )
    tag_count = len(all_tags(conn))
    days_seen = count("day", "seen_days")
    return [
        f"by status: {grouped('tasks', 'status')}",
        "open by place: " + ", ".join(f"{name} {len(in_places[name])}" for name in PLACES),
        f"open with a deadline: {count('deadline', where=still_open)}, "
        f"with a repeat rule: {count('repeat', where=still_open)}, "
        f"steps on open tasks: {steps_count}, distinct tags: {tag_count}",
        f"seen days recorded: {days_seen}",
        f"text length min/median/max: {shape}",
        f"changes by kind: {grouped('changes', 'kind')}",
        f"changes by source: {grouped('changes', 'source')}",
        f"groups: {count('DISTINCT grp', 'changes')}, "
        f"undone: {count('DISTINCT undoes', 'changes', "WHERE kind = 'undo'")}, "
        f"put back by redo: {count('DISTINCT undoes', 'changes', "WHERE kind = 'redo'")}",
    ]

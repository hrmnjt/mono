"""Spans of time on tasks, and the one clock that makes them.

A span is a stretch of time spent on one task. At most one runs at a time.
Moments are kept in UTC, to the second, and shown as the time of day here.

The clock is not in the task change log and `u` does not undo it. A slip is put
right by stopping within a minute, which keeps nothing, or on the Time page.
Time worked without the clock is added on that page too.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import groupby
from typing import NamedTuple

from mono.core import clock, db, safe
from mono.core.safe import SafeError
from mono.tasks import store

LONG = 12 * 60  # minutes: a span longer than this was probably left running


@dataclass(frozen=True)
class Span:
    id: int
    task: store.Task
    start: datetime  # by the clock on the wall here
    stop: datetime | None  # None while the clock runs

    @property
    def seconds(self) -> int:
        """How long it has been, up to now while the clock runs."""
        return int(((self.stop or clock.now()) - self.start).total_seconds())

    @property
    def minutes(self) -> int:
        """Whole minutes: what is counted and shown."""
        return self.seconds // 60

    @property
    def long(self) -> bool:
        """Whether it is long enough to ask if the clock was left running."""
        return self.minutes > LONG


@dataclass(frozen=True)
class Day:
    day: date
    minutes: int
    areas: dict[str, int]  # minutes by area
    tasks: list[tuple[store.Task, int, list[Span]]]  # each task that day, its minutes and spans


@dataclass(frozen=True)
class Week:
    title: str  # "This week", "Last week", or "Week of 30 November"
    minutes: int
    areas: dict[str, int]
    days: list[Day]  # the days that have any time, newest first


def _stamp(moment: datetime) -> str:
    """A moment as the table keeps it. Text in this one shape sorts by time."""
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _spans(conn, where: str = "", args: tuple = ()) -> list[Span]:
    rows = conn.execute(
        "SELECT spans.id AS span, start, stop, tasks.* FROM spans "
        f"JOIN tasks ON tasks.id = task_id {where} ORDER BY start, span",
        args,
    ).fetchall()
    here = lambda text: clock.local(datetime.fromisoformat(text)) if text else None  # noqa: E731
    return [
        Span(row["span"], store.Task.from_row(row), here(row["start"]), here(row["stop"]))
        for row in rows
    ]


def running(conn) -> Span | None:
    """The span the clock is on now, if it is running."""
    return next(iter(_spans(conn, "WHERE stop IS NULL")), None)


def stop(conn, task_id: str | None = None) -> int | None:
    """Stop the clock. Returns the minutes kept, or None when there was nothing to stop.

    Given a task, only a clock that is on that task is stopped. A page can be out of
    date: the clock it shows may have stopped since, or moved to another task.
    Under a minute nothing is kept and 0 is returned: that is how a slip is undone.
    """
    span = running(conn)
    if span is None or task_id not in (None, span.task.id):
        return None
    minutes = max(span.minutes, 0)
    if minutes:
        conn.execute("UPDATE spans SET stop = ? WHERE id = ?", (_stamp(clock.now()), span.id))
    else:
        conn.execute("DELETE FROM spans WHERE id = ?", (span.id,))
    return minutes


def start(conn, task_id: str) -> int | None:
    """Start the clock on a task, stopping whatever else was being timed.

    Returns what `stop` returned. A task already on the clock stays on it.
    """
    with db.transaction(conn):
        was = running(conn)
        if was and was.task.id == task_id:
            return None
        kept = stop(conn)
        task = store.get(conn, task_id)
        if task.status != "open":
            raise SafeError("only an open task can be timed", task=task.id)
        conn.execute(
            "INSERT INTO spans (task_id, start) VALUES (?, ?)", (task.id, _stamp(clock.now()))
        )
    return kept


def settle(conn) -> int | None:
    """Stop the clock when its task is no longer open: done, dropped, or its creation undone."""
    span = running(conn)
    return stop(conn) if span and span.task.status != "open" else None


def _times(day: date, start: str, end: str) -> tuple[datetime, datetime | None]:
    """A day and two times of day, as typed, as the moments a span begins and ends.

    The span begins on that day. An end earlier than the start is the next day.
    """
    try:
        begins = datetime.combine(day, time.fromisoformat(start))
        ends = datetime.combine(day, time.fromisoformat(end)) if end else None
    except ValueError as exc:
        raise SafeError("a time of day looks like 09:30") from exc
    if ends == begins:
        raise SafeError("the end is the same as the start")
    if ends and ends < begins:
        ends += timedelta(days=1)
    begins, ends = clock.local(begins), ends and clock.local(ends)
    if max(begins, ends or begins) > clock.now():
        raise SafeError("that time has not come yet")
    return begins, ends


def change(conn, span_id: int, start: str, end: str, day: date | None = None) -> None:
    """Set a span's times of day, and its day if one is given, as typed on the Time page.

    Giving a running span an end stops it, which is how a forgotten clock is fixed.
    """
    span = next(iter(_spans(conn, "WHERE spans.id = ?", (span_id,))), None)
    if span is None:
        raise SafeError("there is no such span of time")
    begins, ends = _times(day or span.start.date(), start, end)
    if ends is None and span.stop is not None:
        raise SafeError("a finished span needs an end")
    conn.execute(
        "UPDATE spans SET start = ?, stop = ? WHERE id = ?",
        (_stamp(begins), ends and _stamp(ends), span_id),
    )


def add(conn, task_id: str, day: date, start: str, end: str) -> int:
    """Time worked without the clock: a finished span on a task. Returns its minutes.

    The task may be closed by now, but not void.
    """
    task = store.get(conn, task_id)
    if task.status == "void":
        raise store.NoSuchTask("there is no such task")
    begins, ends = _times(day, start, end)
    if ends is None:
        raise SafeError("say when it ended as well")
    conn.execute(
        "INSERT INTO spans (task_id, start, stop) VALUES (?, ?, ?)",
        (task.id, _stamp(begins), _stamp(ends)),
    )
    return int((ends - begins).total_seconds()) // 60


def remove(conn, span_id: int) -> None:
    conn.execute("DELETE FROM spans WHERE id = ?", (span_id,))


def totals(conn) -> dict[str, int]:
    """Minutes on each task over all time, the running clock included."""
    seconds = "strftime('%s', COALESCE(stop, ?)) - strftime('%s', start)"
    sql = f"SELECT task_id, SUM(({seconds}) / 60) FROM spans GROUP BY task_id"
    return dict(conn.execute(sql, (_stamp(clock.now()),)).fetchall())


def _monday(day: date) -> date:
    """The Monday that begins the week a day is in."""
    return day - timedelta(days=day.weekday())


def _pair(today: date, back: int) -> tuple[str, str]:
    """The two weeks that are `back` steps before this week and last: (from, before)."""
    newest = _monday(today) - timedelta(weeks=2 * back)
    edges = (newest - timedelta(weeks=1), newest + timedelta(weeks=1))
    return tuple(_stamp(clock.local(datetime.combine(edge, time.min))) for edge in edges)


def weeks(conn, today: date, area: str | None = None, back: int = 0) -> list[Week]:
    """Two weeks with their totals, newest first. A week begins on Monday.

    This week and last, or the two weeks `back` steps before them.
    """
    out = []
    for began, mine in groupby(days(conn, today, area, back), key=lambda day: _monday(day.day)):
        mine = list(mine)
        areas = {a: sum(day.areas[a] for day in mine) for a in store.AREAS}
        ago = (_monday(today) - began).days // 7
        year = "" if began.year == today.year else f" {began.year}"
        title = f"Week of {began.day} {began:%B}{year}"
        title = {0: "This week", 1: "Last week"}.get(ago, title)
        out.append(Week(title, sum(areas.values()), areas, mine))
    return out


def earlier(conn, today: date, area: str | None = None, back: int = 0) -> bool:
    """Whether there is any time before the two weeks that `weeks` gives."""
    sql = (
        "SELECT 1 FROM spans JOIN tasks ON tasks.id = task_id "
        "WHERE start < ? AND (? IS NULL OR area = ?) LIMIT 1"
    )
    return conn.execute(sql, (_pair(today, back)[0], area, area)).fetchone() is not None


def days(conn, today: date, area: str | None = None, back: int = 0) -> list[Day]:
    """Each day in two weeks that has any time, newest first.

    A span belongs to the day it began. This week and last also show the running
    clock, however long ago it began: that page is where a forgotten one is put right.
    """
    since, before = _pair(today, back)
    where, args = "WHERE start >= ? AND start < ?", (since, before)
    if not back:
        where, args = "WHERE start >= ? OR stop IS NULL", (since,)
    found: dict[date, dict[str, list[Span]]] = {}
    for span in _spans(conn, where, args):
        if area in (None, span.task.area):
            found.setdefault(span.start.date(), {}).setdefault(span.task.id, []).append(span)
    out = []
    for day in sorted(found, reverse=True):
        tasks = [(mine[0].task, sum(s.minutes for s in mine), mine) for mine in found[day].values()]
        areas = {a: sum(m for task, m, _ in tasks if task.area == a) for a in store.AREAS}
        out.append(Day(day, sum(areas.values()), areas, tasks))
    return out


def words(minutes: int) -> str:
    """Minutes as a person says them: 45m, 1h 05m."""
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def stopped(minutes: int | None) -> str:
    """What to tell the owner about what `stop` returned."""
    if minutes is None:
        return ""
    if not minutes:
        return "Under a minute on the clock, so nothing was kept."
    return f"The clock stopped after {words(minutes)}."


# --- beside the tasks: whatever goes wrong with time must not take the tasks with it ------


class Glance(NamedTuple):
    """What a page or a list of tasks shows of time tracking."""

    clock: Span | None
    timed: dict[str, int]
    failed: str  # a safe line, when time tracking could not be read


def glance(home, conn) -> Glance:
    """The running clock and each task's total, for wherever tasks are shown."""
    try:
        return Glance(running(conn), totals(conn), "")
    except Exception as exc:
        return Glance(None, {}, safe.record(home, "time", exc))


def after(home, conn) -> str:
    """What to say about the clock once a task has changed.

    A clock whose task is no longer open is stopped. The task has changed by the time
    this runs, so a failure in here is recorded and said. It must not make a change
    that happened look like one that did not.
    """
    try:
        return stopped(settle(conn))
    except Exception as exc:
        safe.record(home, "time", exc)
        return "Time tracking could not be checked, so the clock is as it was."


def exported(conn) -> list[dict]:
    """Every span as an export keeps it."""
    return [dict(row) for row in conn.execute("SELECT task_id, start, stop FROM spans ORDER BY id")]


def restore(conn, spans: list[dict]) -> None:
    """Put exported spans back. The caller holds the transaction."""
    for span in spans:
        conn.execute(
            "INSERT INTO spans (task_id, start, stop) VALUES (?, ?, ?)",
            (span["task_id"], span["start"], span["stop"]),
        )


def section(home, conn) -> list[str]:
    """Time tracking for `mono report`: counts and lengths, never what was timed."""
    spans = _spans(conn)
    lengths = sorted(span.minutes for span in spans)
    shape = f"{lengths[0]}/{lengths[len(lengths) // 2]}/{lengths[-1]}" if lengths else "none"
    return [
        f"spans: {len(spans)}, on {len({span.task.id for span in spans})} tasks, "
        f"over {len({span.start.date() for span in spans})} days",
        f"the clock is {'running' if running(conn) else 'stopped'}",
        f"minutes min/median/max: {shape}",
        f"spans over 12 hours: {sum(1 for minutes in lengths if minutes > LONG)}",
        f"spans on tasks that are not open: {sum(1 for s in spans if s.task.status != 'open')}",
    ]

"""View models for the one-page app: Bubbled up, the three-week calendar, and row remarks."""

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from mono.tasks import line as lines
from mono.tasks import repeat as repeats
from mono.tasks import settings as cfg
from mono.tasks import store

WEEKDAY_LETTERS = ("S", "M", "T", "W", "T", "F", "S")  # Sunday = 0 .. Saturday = 6


@dataclass(frozen=True)
class BubbleItem:
    task: store.Task
    says: str


@dataclass(frozen=True)
class CalDay:
    day: date
    iso: str
    number: int
    open_count: int
    done_count: int
    hard_count: int
    level: int  # 0..3 for thin weeks
    rest_grow: int  # flex-grow for empty space in tall column
    is_today: bool
    picked: bool
    label: str


@dataclass(frozen=True)
class CalWeek:
    title: str
    range_text: str
    is_current: bool
    days: tuple[CalDay, ...]


@dataclass(frozen=True)
class CalendarView:
    span: int
    weekday_letters: tuple[str, ...]
    prev_week: CalWeek
    tall_week: CalWeek
    next_week: CalWeek


def bubbled_up(
    conn: sqlite3.Connection, today: date, query: str = ""
) -> list[tuple[str, list[BubbleItem]]]:
    """What has bubbled up, for the left column: hard dates, leaving, went to maybe, came up."""
    s = cfg.values(conn)
    seen = store.seen_days(conn)
    hard: list[tuple[int, BubbleItem]] = []
    leaving: list[tuple[int, BubbleItem]] = []
    gone: list[tuple[int, BubbleItem]] = []
    came: list[tuple[int, BubbleItem]] = []

    for idx, t in enumerate(store.all_tasks(conn)):
        if t.status != "open":
            continue
        if query and not store.matches_query(t, query):
            continue
        if t.deadline is not None:
            n = (t.deadline - today).days
            if n <= s["soon"]:
                says = (
                    f"passed {lines.say_in(t.deadline, today)}"
                    if n < 0
                    else lines.say_in(t.deadline, today)
                )
                hard.append((n, BubbleItem(t, says)))
        if store.is_up(t, today):
            a = store.age(t, today, seen)
            stays = s["life"] - a
            if t.deadline is None and a >= 2 and stays <= 2:
                says = "tomorrow" if stays <= 1 else f"in {stays} days"
                leaving.append((stays, BubbleItem(t, says)))
            if a == 0 and t.do_on == today and t.touched_on is not None and t.touched_on < today:
                says = repeats.short_phrase(t.repeat) if t.repeat else "its day is here"
                came.append((idx, BubbleItem(t, says)))
        if t.parked and t.parked_by == "itself" and t.parked_on is not None:
            n = (today - t.parked_on).days
            if 0 <= n <= store.RECENT_DRIFT_DAYS:
                gone.append((n, BubbleItem(t, lines.say_in(t.parked_on, today))))

    groups = [
        ("Hard dates", [item for _, item in sorted(hard, key=lambda x: x[0])]),
        ("Leaving for maybe", [item for _, item in sorted(leaving, key=lambda x: x[0])]),
        ("Went to maybe by itself", [item for _, item in sorted(gone, key=lambda x: x[0])]),
        ("Came up today", [item for _, item in sorted(came, key=lambda x: x[0])]),
    ]
    return [(title, items) for title, items in groups if items]


def _short_day(day: date) -> str:
    return f"{day.day} {lines.MONTHS[day.month - 1][:3].capitalize()}"


def _week_label(start: date, this_week: date) -> tuple[str, str, bool]:
    n = round((start - this_week).days / 7)
    end = start + timedelta(days=6)
    start_part = (
        str(start.day) if (start.year, start.month) == (end.year, end.month) else _short_day(start)
    )
    if n == 0:
        title = "This week"
    elif n == -1:
        title = "Last week"
    elif n == 1:
        title = "Next week"
    elif n < 0:
        title = f"{-n} weeks ago"
    else:
        title = f"In {n} weeks"
    return title, f"{start_part} to {_short_day(end)}", n == 0


def calendar_data(
    conn: sqlite3.Connection,
    today: date,
    span: int = 0,
    pick: date | None = None,
    query: str = "",
) -> CalendarView:
    """Three weeks for the bottom-right calendar: last week, tall week, next week."""
    week_starts = cfg.values(conn)["week_starts"]
    this_week = store.week_end(today, week_starts) - timedelta(days=6)
    tall_start = this_week + timedelta(days=span * 7)

    marks: dict[date, list[int]] = {}  # day -> [open, done, hard]
    for t in store.all_tasks(conn):
        if query and not store.matches_query(t, query):
            continue
        if t.status == "done" and t.closed_on is not None:
            m = marks.setdefault(t.closed_on, [0, 0, 0])
            m[1] += 1
        elif t.status == "open":
            if t.do_on is not None and not t.parked:
                shown = today if t.do_on < today else t.do_on
                m = marks.setdefault(shown, [0, 0, 0])
                m[0] += 1
            if t.deadline is not None:
                m = marks.setdefault(t.deadline, [0, 0, 0])
                m[2] += 1

    def build_week(start: date, tall: bool) -> CalWeek:
        days = [start + timedelta(days=i) for i in range(7)]
        most = (
            max(6, *(marks.get(d, [0, 0, 0])[0] + marks.get(d, [0, 0, 0])[1] for d in days))
            if tall
            else 0
        )
        cells: list[CalDay] = []
        for d in days:
            op, dn, hd = marks.get(d, [0, 0, 0])
            total = op + dn
            level = 0 if total == 0 else 1 if total <= 2 else 2 if total <= 4 else 3
            holds = [
                f"{dn} done" if dn else "",
                f"{op} open" if op else "",
                (f"{hd} hard dates" if hd > 1 else "hard date") if hd else "",
            ]
            desc = ", ".join(part for part in holds if part) or "nothing"
            cells.append(
                CalDay(
                    day=d,
                    iso=d.isoformat(),
                    number=d.day,
                    open_count=op,
                    done_count=dn,
                    hard_count=hd,
                    level=level,
                    rest_grow=max(0, most - total) if tall else 0,
                    is_today=d == today,
                    picked=d == pick,
                    label=f"{lines.say_long(d)}: {desc}",
                )
            )
        title, range_text, is_current = _week_label(start, this_week)
        return CalWeek(title=title, range_text=range_text, is_current=is_current, days=tuple(cells))

    letters = tuple(WEEKDAY_LETTERS[(week_starts + i) % 7] for i in range(7))
    return CalendarView(
        span=span,
        weekday_letters=letters,
        prev_week=build_week(tall_start - timedelta(days=7), tall=False),
        tall_week=build_week(tall_start, tall=True),
        next_week=build_week(tall_start + timedelta(days=7), tall=False),
    )


def remarks_for(
    row: store.Row,
    today: date,
    s: dict[str, int],
    pick: date | None = None,
) -> list[tuple[str, str]]:
    """Human remarks beside a task row, as list of (css_class, text)."""
    t = row.task
    out: list[tuple[str, str]] = []
    if row.place == "week" and t.do_on is not None and t.do_on != pick:
        out.append(("when", lines.say_day(t.do_on, today)))
    if row.place == "maybe":
        if t.do_on is not None and t.do_on != pick:
            out.append(("when", f"comes up {lines.say_day(t.do_on, today)}"))
        elif t.do_on is None and t.parked_on is not None:
            how = "came by itself" if t.parked_by == "itself" else "put here"
            out.append(("why", f"{how} {lines.on_day(t.parked_on, today)}"))
    if (
        row.place == "done"
        and t.closed_on is not None
        and t.closed_on != today
        and t.closed_on != pick
    ):
        out.append(("when", f"done {lines.on_day(t.closed_on, today)}"))
    if row.place == "today":
        a = row.age
        stays = s["life"] - a
        if a == 0 and t.do_on == today and t.touched_on is not None and t.touched_on < today:
            out.append(("came", "came up today"))
        if a >= 2 and t.deadline is None:
            out.append(("aged", f"passed over {a} of {s['life']} days"))
            if stays <= 2:
                leave_text = (
                    "leaves for maybe tomorrow"
                    if stays <= 1
                    else f"leaves for maybe in {stays} days"
                )
                out.append(("leaving", leave_text))
    if t.repeat:
        out.append(("repeat", repeats.short_phrase(t.repeat)))
    if row.moved > 1 and t.status == "open":
        out.append(("moved", f"moved {row.moved}×"))
    if t.deadline is not None and t.status == "open":
        n = (t.deadline - today).days
        if n < 0:
            text = f"hard date passed {lines.say_in(t.deadline, today)}"
        elif n == 0:
            text = "hard date today"
        elif n <= s["soon"]:
            text = f"hard date {lines.say_in(t.deadline, today)}"
        else:
            text = f"hard date {lines.say_day(t.deadline, today)}"
        cls = "hard soon" if n <= s["soon"] else "hard"
        out.append((cls, text))
    return out


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"

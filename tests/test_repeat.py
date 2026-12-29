"""Repeating tasks.

Next dates match `dateutil.rrule`. Closing an occurrence creates exactly one
successor with unticked copies of its steps. No series ever has two open tasks.
"""

import calendar
import itertools
import random
import sqlite3
from datetime import date, datetime, timedelta

import pytest
from dateutil import rrule

from mono.core import clock
from mono.core.safe import SafeError
from mono.tasks import repeat, store
from tests.conftest import TODAY
from tests.test_places import CLI, make

EVERY_RULE = [
    {"every": "day"},
    *({"every": "week", "weekday": n} for n in range(7)),
    *({"every": "month", "day": n} for n in (1, 15, 28, 29, 30, 31)),
    *(
        {"every": "year", "month": month, "day": day}
        for month in (1, 2, 4, 12)
        for day in (1, 28, 29, 30, 31)
    ),
]


def reference(rule: dict, before: date) -> rrule.rrule:
    def month_day(n: int) -> dict:
        return {"bymonthday": n} if n <= 28 else {"bymonthday": range(28, n + 1), "bysetpos": -1}

    start = datetime(before.year - 1, 1, 1)
    if rule["every"] == "day":
        return rrule.rrule(rrule.DAILY, dtstart=start)
    if rule["every"] == "week":
        return rrule.rrule(rrule.WEEKLY, byweekday=rule["weekday"], dtstart=start)
    if rule["every"] == "month":
        return rrule.rrule(rrule.MONTHLY, dtstart=start, **month_day(rule["day"]))
    return rrule.rrule(rrule.YEARLY, bymonth=rule["month"], dtstart=start, **month_day(rule["day"]))


def awkward_days() -> list[date]:
    days = []
    for year in (2023, 2024, 2025, 2027, 2028, 2096, 2099, 2100, 2101):
        for month in range(1, 13):
            last = date(year, month, calendar.monthrange(year, month)[1])
            days += [last - timedelta(days=1), last, last + timedelta(days=1)]
        days += [date(year, 2, 27), date(year, 2, 28), date(year, 1, 1), date(year, 12, 31)]
    return days


@pytest.mark.parametrize("rule", EVERY_RULE, ids=repeat.phrase)
def test_the_next_date_is_the_one_dateutil_gives(rule):
    rng = random.Random(repeat.phrase(rule))
    wandering = [date(2020, 1, 1) + timedelta(days=rng.randrange(40_000)) for _ in range(300)]
    for day in awkward_days() + wandering:
        ours = repeat.next_after(rule, day)
        theirs = reference(rule, day).after(datetime(day.year, day.month, day.day)).date()
        assert ours == theirs, f"after {day}"
        assert ours > day


@pytest.mark.parametrize("rule", EVERY_RULE, ids=repeat.phrase)
def test_a_run_of_occurrences_is_the_run_dateutil_gives(rule):
    start = date(2023, 12, 30)
    ours, day = [], start
    for _ in range(60):
        day = repeat.next_after(rule, day)
        ours.append(day)
    theirs = reference(rule, start).xafter(datetime(start.year, start.month, start.day), count=60)
    assert ours == [moment.date() for moment in theirs]


def test_the_31st_means_the_last_day_of_a_shorter_month():
    monthly = {"every": "month", "day": 31}
    got = list(
        itertools.accumulate(
            range(5), lambda d, _: repeat.next_after(monthly, d), initial=date(2027, 12, 31)
        )
    )
    assert got[1:] == [
        date(2028, 1, 31),
        date(2028, 2, 29),
        date(2028, 3, 31),
        date(2028, 4, 30),
        date(2028, 5, 31),
    ]
    leap_day = {"every": "year", "month": 2, "day": 29}
    assert repeat.next_after(leap_day, date(2028, 2, 29)) == date(2029, 2, 28)
    assert repeat.next_after(leap_day, date(2027, 2, 28)) == date(2028, 2, 29)


FRIDAY_THE_18TH = date(2026, 12, 18)


@pytest.mark.parametrize(
    ("phrase", "rule"),
    [
        ("every day", {"every": "day"}),
        ("every 3 days", {"every": "day", "n": 3}),
        ("every week", {"every": "week", "weekday": 4}),
        ("every 2 weeks", {"every": "week", "weekday": 4, "n": 2}),
        ("every week on Monday", {"every": "week", "weekday": 0}),
        ("every week on sunday", {"every": "week", "weekday": 6}),
        ("every month", {"every": "month", "day": 18}),
        ("every month on the 1st", {"every": "month", "day": 1}),
        ("every month on the 31st", {"every": "month", "day": 31}),
        ("every year", {"every": "year", "month": 12, "day": 18}),
        ("every March", {"every": "year", "month": 3, "day": 18}),
        ("every February on the 29th", {"every": "year", "month": 2, "day": 29}),
    ],
)
def test_the_phrases_become_rules(phrase, rule):
    assert repeat.parse(phrase, FRIDAY_THE_18TH) == rule


@pytest.mark.parametrize("phrase", ["every week", "every month", "every year", "every March"])
def test_a_phrase_that_leaves_the_day_open_needs_a_day(phrase):
    with pytest.raises(repeat.NeedsDay):
        repeat.parse(phrase, None)


@pytest.mark.parametrize(
    "phrase",
    [
        "",
        "every",
        "every fortnight",
        "every week on Funday",
        "weekly",
        "every month on the 32nd",
        "every month on the 0th",
        "every other day",
        "each day",
    ],
)
def test_any_other_phrase_is_unknown(phrase):
    with pytest.raises(repeat.Unknown) as caught:
        repeat.parse(phrase, FRIDAY_THE_18TH)
    assert phrase == "" or phrase not in caught.value.safe()


@pytest.mark.parametrize("rule", EVERY_RULE, ids=repeat.phrase)
def test_a_rule_in_words_reads_back_as_the_same_rule(rule):
    assert repeat.parse(repeat.phrase(rule), None) == rule


WEEKLY = {"every": "week", "weekday": 4}  # Fridays; TODAY is Monday 21 December 2026


def repeating(conn, rule=WEEKLY, **given) -> str:
    return make(
        conn,
        "Send the weekly update",
        repeat=rule,
        series=store.new_id(),
        tags=["team", "work"],
        **given,
    )


def series_of(conn, task_id: str) -> list[store.Task]:
    series = store.get(conn, task_id).series
    rows = conn.execute("SELECT * FROM tasks WHERE series = ? ORDER BY rowid", (series,))
    return [store.Task.from_row(row) for row in rows]


@pytest.mark.parametrize(("action", "status"), [("done", "done"), ("drop", "dropped")])
def test_closing_an_occurrence_creates_exactly_one_successor_with_unticked_steps(
    conn, action, status
):
    first = repeating(
        conn,
        do_on=date(2026, 12, 18),
        deadline=date(2026, 12, 19),
        source="import",
        steps=[{"id": "s1", "text": "Pull numbers", "done": True}],
    )
    assert store.act(conn, first, action, CLI) == date(2026, 12, 25)

    closed, successor = series_of(conn, first)
    assert (closed.id, closed.status, closed.closed_on) == (first, status, TODAY)
    assert successor.status == "open" and successor.do_on == date(2026, 12, 25)
    assert (successor.text, successor.tags) == (closed.text, ("team", "work"))
    assert (successor.repeat, successor.series) == (WEEKLY, closed.series)
    assert successor.deadline is None and not successor.parked
    assert [(s.text, s.done) for s in successor.steps] == [("Pull numbers", False)]
    assert successor.steps[0].id != "s1"

    log = conn.execute("SELECT task_id, kind, source, grp FROM changes ORDER BY seq").fetchall()
    assert [(row["task_id"], row["kind"], row["source"]) for row in log[1:]] == [
        (first, action, "user:cli"),
        (successor.id, "next", "rule"),
    ]
    assert log[1]["grp"] == log[2]["grp"]


def test_closing_one_early_does_not_bring_the_same_occurrence_back(conn):
    early = repeating(conn, do_on=date(2026, 12, 25))
    assert store.act(conn, early, "done", CLI) == date(2027, 1, 1)


def test_missed_occurrences_are_skipped_never_stacked(conn):
    stale = repeating(conn, {"every": "day"}, do_on=TODAY - timedelta(days=45))
    assert store.act(conn, stale, "done", CLI) == TODAY + timedelta(days=1)
    assert [task.status for task in series_of(conn, stale)] == ["done", "open"]


def test_undo_takes_the_close_and_its_successor_back_together(conn):
    first = repeating(conn, do_on=date(2026, 12, 18))
    store.act(conn, first, "done", CLI)
    assert store.undo(conn, CLI)[:2] == ("done", 2)
    original, successor = series_of(conn, first)
    assert (original.status, original.closed_on, successor.status) == ("open", None, "void")
    assert store.replay(conn) == store.snapshot(conn)


def test_the_store_itself_refuses_a_second_open_task_in_a_series(conn):
    first = repeating(conn, do_on=TODAY)
    twin = store.fields("A twin", series=store.get(conn, first).series)
    with pytest.raises(sqlite3.IntegrityError):
        store.write(conn, [(store.new_id(), "create", twin)], CLI)


def test_reopening_a_slip_takes_it_out_of_a_series_that_has_gone_on(conn):
    first = repeating(conn, do_on=date(2026, 12, 18))
    store.act(conn, first, "done", CLI)
    series = store.get(conn, first).series
    store.act(conn, first, "reopen", CLI)
    reopened = store.get(conn, first)
    assert (reopened.status, reopened.repeat, reopened.series) == ("open", None, None)
    assert store.act(conn, first, "done", CLI) is None
    store.undo(conn, CLI)
    store.undo(conn, CLI)
    assert (store.get(conn, first).series, store.get(conn, first).status) == (series, "done")


def test_whatever_is_done_no_series_ever_has_two_open_tasks(conn, monkeypatch):
    rng = random.Random(6)
    rules = [
        {"every": "day"},
        WEEKLY,
        {"every": "month", "day": 31},
        {"every": "year", "month": 2, "day": 29},
    ]
    for rule in rules:
        repeating(conn, rule, do_on=TODAY)
    today = TODAY
    for _ in range(300):
        today += timedelta(days=rng.choice((0, 0, 1, 3, 40)))
        monkeypatch.setattr(clock, "today", lambda today=today: today)
        ids = [row["id"] for row in conn.execute("SELECT id FROM tasks WHERE status != 'void'")]
        action = rng.choice(("done", "done", "drop", "reopen", "undo", "park", "today"))
        try:
            if action == "undo":
                store.undo(conn, CLI)
            else:
                store.act(conn, rng.choice(ids), action, CLI)
        except SafeError:
            pass
        crowded = conn.execute(
            "SELECT series FROM tasks WHERE status = 'open' AND series IS NOT NULL "
            "GROUP BY series HAVING COUNT(*) > 1"
        ).fetchall()
        assert crowded == []
    assert store.replay(conn) == store.snapshot(conn)


def test_the_command_line_says_when_the_next_one_is(home, run, conn):
    task = repeating(conn, do_on=TODAY)
    num = store.get(conn, task).num
    result = run("tasks", "done", str(num), home=home)
    assert (
        result.out.strip()
        == f"#{num} ({task[:8]}): done. It repeats: the next one is for 2026-12-25."
    )

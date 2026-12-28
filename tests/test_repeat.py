"""Repeating tasks.

Next dates match `dateutil.rrule`. Closing an occurrence creates exactly one
successor. No series ever has two open tasks.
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
from tests.test_lists import CLI, make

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
    """The rule as dateutil writes it, starting the year before `before`.

    A day past the end of a month means its last day.
    """

    def month_day(n: int) -> dict:  # the last of days 28..n that the month has
        return {"bymonthday": n} if n <= 28 else {"bymonthday": range(28, n + 1), "bysetpos": -1}

    start = datetime(before.year - 1, 1, 1)  # near the question: rrule walks from its start
    if rule["every"] == "day":
        return rrule.rrule(rrule.DAILY, dtstart=start)
    if rule["every"] == "week":
        return rrule.rrule(rrule.WEEKLY, byweekday=rule["weekday"], dtstart=start)
    if rule["every"] == "month":
        return rrule.rrule(rrule.MONTHLY, dtstart=start, **month_day(rule["day"]))
    return rrule.rrule(rrule.YEARLY, bymonth=rule["month"], dtstart=start, **month_day(rule["day"]))


def awkward_days() -> list[date]:
    """Every month end and the day after it, over leap years, plain years and 2100."""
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
    got = list(itertools.accumulate(range(5), lambda d, _: repeat.next_after(monthly, d),
                                    initial=date(2027, 12, 31)))  # fmt: skip
    assert got[1:] == [date(2028, 1, 31), date(2028, 2, 29), date(2028, 3, 31), date(2028, 4, 30),
                       date(2028, 5, 31)]  # fmt: skip
    leap_day = {"every": "year", "month": 2, "day": 29}
    assert repeat.next_after(leap_day, date(2028, 2, 29)) == date(2029, 2, 28)
    assert repeat.next_after(leap_day, date(2027, 2, 28)) == date(2028, 2, 29)


# --- phrases -----------------------------------------------------------------------

FRIDAY_THE_18TH = date(2026, 12, 18)


@pytest.mark.parametrize(
    ("phrase", "rule"),
    [
        ("every day", {"every": "day"}),
        ("every week", {"every": "week", "weekday": 4}),  # the day comes from the task
        ("every week on Monday", {"every": "week", "weekday": 0}),
        ("every week on sunday", {"every": "week", "weekday": 6}),
        ("every month", {"every": "month", "day": 18}),
        ("every month on the 1st", {"every": "month", "day": 1}),
        ("every month on the 22nd", {"every": "month", "day": 22}),
        ("every month on the 3rd", {"every": "month", "day": 3}),
        ("every month on the 31st", {"every": "month", "day": 31}),
        ("every year", {"every": "year", "month": 12, "day": 18}),
        ("every March", {"every": "year", "month": 3, "day": 18}),
        ("Every  JANUARY ", {"every": "year", "month": 1, "day": 18}),
        ("every February on the 29th", {"every": "year", "month": 2, "day": 29}),
    ],
)
def test_the_shapes_the_notes_use_become_rules(phrase, rule):
    assert repeat.parse(phrase, FRIDAY_THE_18TH) == rule


@pytest.mark.parametrize("phrase", ["every week", "every month", "every year", "every March"])
def test_a_phrase_that_leaves_the_day_open_needs_a_day(phrase):
    with pytest.raises(repeat.NeedsDay):
        repeat.parse(phrase, None)


@pytest.mark.parametrize(
    "phrase",
    ["", "every", "every fortnight", "every 2 weeks", "every week on Funday", "weekly",
     "every month on the 32nd", "every month on the 0th", "every month on the 5", "every other day",
     "every week when done", "every day and then some", "each day", "every year on the 5th"],
)  # fmt: skip
def test_any_other_phrase_is_unknown(phrase):
    with pytest.raises(repeat.Unknown) as caught:
        repeat.parse(phrase, FRIDAY_THE_18TH)
    assert phrase == "" or phrase not in caught.value.safe()


@pytest.mark.parametrize("rule", EVERY_RULE, ids=repeat.phrase)
def test_a_rule_in_words_reads_back_as_the_same_rule(rule):
    assert repeat.parse(repeat.phrase(rule), None) == rule


# --- closing an occurrence ------------------------------------------------------------

WEEKLY = {"every": "week", "weekday": 4}  # Fridays; TODAY is Monday 21 December 2026


def repeating(conn, rule=WEEKLY, **given) -> str:
    return make(conn, "Send the weekly update", "work", repeat=rule, series=store.new_id(),
                tags=["team"], **given)  # fmt: skip


def series_of(conn, task_id: str) -> list[store.Task]:
    series = store.get(conn, task_id).series
    rows = conn.execute("SELECT * FROM tasks WHERE series = ? ORDER BY rowid", (series,))
    return [store.Task.from_row(row) for row in rows]


@pytest.mark.parametrize(("action", "status"), [("done", "done"), ("drop", "dropped")])
def test_closing_an_occurrence_creates_exactly_one_successor(conn, action, status):
    first = repeating(conn, do_on=date(2026, 12, 18), deadline=date(2026, 12, 19),
                      source="import")  # fmt: skip
    assert store.act(conn, first, action, CLI) == date(2026, 12, 25)

    closed, successor = series_of(conn, first)
    assert (closed.id, closed.status, closed.closed_on) == (first, status, TODAY)
    assert successor.status == "open" and successor.do_on == date(2026, 12, 25)
    assert (successor.text, successor.area, successor.tags) == (closed.text, "work", ("team",))
    assert (successor.repeat, successor.series) == (WEEKLY, closed.series)
    assert successor.source == closed.source == "import"  # where the series came from
    assert successor.deadline is None and not successor.parked

    log = conn.execute("SELECT task_id, kind, source, grp FROM changes ORDER BY seq").fetchall()
    assert [(row["task_id"], row["kind"], row["source"]) for row in log[1:]] == [
        (first, action, "user:cli"),
        (successor.id, "next", "rule"),
    ]
    assert log[1]["grp"] == log[2]["grp"]  # one decision, one undo step


def test_closing_one_early_does_not_bring_the_same_occurrence_back(conn):
    early = repeating(conn, do_on=date(2026, 12, 25))  # for this Friday, done on Monday
    assert store.act(conn, early, "done", CLI) == date(2027, 1, 1)


def test_missed_occurrences_are_skipped_never_stacked(conn):
    stale = repeating(conn, {"every": "day"}, do_on=TODAY - timedelta(days=45))
    assert store.act(conn, stale, "done", CLI) == TODAY + timedelta(days=1)
    assert [task.status for task in series_of(conn, stale)] == ["done", "open"]


@pytest.mark.parametrize("given", [{"parked": True}, {}])
def test_a_repeating_task_without_a_day_counts_from_today(conn, given):
    assert store.act(conn, repeating(conn, **given), "drop", CLI) == date(2026, 12, 25)


def test_undo_takes_the_close_and_its_successor_back_together(conn):
    first = repeating(conn, do_on=date(2026, 12, 18))
    store.act(conn, first, "done", CLI)
    assert store.undo(conn, CLI)[:2] == ("done", 2)
    original, successor = series_of(conn, first)
    assert (original.status, original.closed_on, successor.status) == ("open", None, "void")
    assert store.replay(conn) == store.snapshot(conn)
    store.act(conn, first, "done", CLI)  # and again: still one open task in the series
    assert [task.status for task in series_of(conn, first)] == ["done", "void", "open"]


def test_the_store_itself_refuses_a_second_open_task_in_a_series(conn):
    first = repeating(conn, do_on=TODAY)
    twin = store.fields("A twin", "work", series=store.get(conn, first).series)
    with pytest.raises(sqlite3.IntegrityError):
        store.write(conn, [(store.new_id(), "create", twin)], CLI)
    assert len(series_of(conn, first)) == 1


def test_reopening_a_slip_takes_it_out_of_a_series_that_has_gone_on(conn):
    first = repeating(conn, do_on=date(2026, 12, 18))
    store.act(conn, first, "done", CLI)
    series = store.get(conn, first).series
    store.act(conn, first, "reopen", CLI)
    reopened = store.get(conn, first)
    assert (reopened.status, reopened.repeat, reopened.series) == ("open", None, None)
    assert store.act(conn, first, "done", CLI) is None  # it no longer repeats
    still_open = "SELECT COUNT(*) FROM tasks WHERE series = ? AND status = 'open'"
    assert conn.execute(still_open, (series,)).fetchone()[0] == 1
    store.undo(conn, CLI)
    store.undo(conn, CLI)  # undoing the reopen puts it back in its series, closed
    assert (store.get(conn, first).series, store.get(conn, first).status) == (series, "done")


def test_to_end_a_series_remove_the_rule_then_drop_the_task(conn):
    task = repeating(conn, do_on=TODAY)
    store.edit(conn, task, CLI, text="Send the weekly update", area="work", deadline=None,
               repeat="")  # fmt: skip
    assert store.get(conn, task).repeat is None
    assert store.act(conn, task, "drop", CLI) is None
    assert [t.status for t in series_of(conn, task)] == ["dropped"]


def test_whatever_is_done_no_series_ever_has_two_open_tasks(conn, monkeypatch):
    rng = random.Random(6)
    rules = [{"every": "day"}, WEEKLY, {"every": "month", "day": 31},
             {"every": "year", "month": 2, "day": 29}]  # fmt: skip
    for rule in rules:
        repeating(conn, rule, do_on=TODAY)
    today = TODAY
    for _ in range(400):
        today += timedelta(days=rng.choice((0, 0, 1, 3, 40)))
        monkeypatch.setattr(clock, "today", lambda today=today: today)
        ids = [row["id"] for row in conn.execute("SELECT id FROM tasks WHERE status != 'void'")]
        action = rng.choice(("done", "done", "drop", "reopen", "undo", "week", "park", "today"))
        try:
            if action == "undo":
                store.undo(conn, CLI)
            else:
                store.act(conn, rng.choice(ids), action, CLI)
        except SafeError:
            pass  # not open, or not closed: nothing changes
        crowded = conn.execute(
            "SELECT series FROM tasks WHERE status = 'open' AND series IS NOT NULL "
            "GROUP BY series HAVING COUNT(*) > 1"
        ).fetchall()
        assert crowded == []
    assert store.replay(conn) == store.snapshot(conn)
    kinds = {row["kind"] for row in conn.execute("SELECT kind FROM changes")}
    assert {"next", "done", "drop", "reopen", "undo"} <= kinds  # the walk did reach them
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] > 40


# --- the edit form's repeat field -----------------------------------------------------


def edit(conn, task_id: str, phrase: str | None) -> store.Task:
    task = store.get(conn, task_id)
    store.edit(conn, task_id, CLI, text=task.text, area=task.area, deadline=task.deadline,
               repeat=phrase)  # fmt: skip
    return store.get(conn, task_id)


def test_a_phrase_typed_into_the_form_becomes_a_rule_and_starts_a_series(conn):
    plain = make(conn, "Water the plants", "personal", do_on=date(2026, 12, 23))
    task = edit(conn, plain, " Every  week ")
    assert task.repeat == {"every": "week", "weekday": 2}  # Wednesday, from its day
    assert task.series
    assert store.repeat_phrase(task) == "every week on Wednesday"
    assert store.act(conn, plain, "done", CLI) == date(2026, 12, 30)


def test_a_new_phrase_replaces_the_rule_and_keeps_the_series(conn):
    task = repeating(conn, do_on=TODAY)
    series = store.get(conn, task).series
    changed = edit(conn, task, "every month on the 15th")
    assert (changed.repeat, changed.series) == ({"every": "month", "day": 15}, series)


@pytest.mark.parametrize(
    ("phrase", "given", "message"),
    [
        ("every fortnight", {"do_on": TODAY}, "that is not a repeat mono knows"),
        ("every month", {"parked": True}, "needs a day to count from"),
        ("every year", {}, "needs a day to count from"),
    ],
)
def test_a_phrase_mono_cannot_use_is_refused_and_nothing_changes(conn, phrase, given, message):
    task = make(conn, "Plain", **given)
    before = store.get(conn, task)
    with pytest.raises(SafeError) as caught:
        edit(conn, task, phrase)
    assert message in caught.value.safe() and phrase not in caught.value.safe()
    assert store.get(conn, task) == before


def test_the_pages_show_and_change_the_repeat(client, conn):
    task = repeating(conn, do_on=TODAY)
    assert '<span class="repeat">every week on Friday</span>' in client.get("/today").text
    form = client.get(f"/tasks/{task}/edit?next=today").text
    assert 'name="repeat" value="every week on Friday"' in form

    fields = {"text": "Send the weekly update", "area": "work", "next": "today"}
    refused = client.post(f"/tasks/{task}/edit", fields | {"repeat": "every blue moon"})
    assert refused.status == 400 and "that is not a repeat mono knows" in refused.text
    assert 'name="repeat" value="every blue moon"' in refused.text  # what was typed, to correct
    assert store.get(conn, task).repeat == WEEKLY

    assert client.post(f"/tasks/{task}/edit", fields | {"repeat": "every day"}).status == 303
    assert store.get(conn, task).repeat == {"every": "day"}
    client.post(f"/tasks/{task}/act", {"action": "done", "next": "today"})
    assert "It repeats: the next one is for 2026-12-22." in client.get("/today").text
    assert [t.status for t in series_of(conn, task)] == ["done", "open"]
    log = conn.execute("SELECT source FROM changes ORDER BY seq DESC LIMIT 2").fetchall()
    assert [row["source"] for row in log] == ["rule", "user:web"]


def test_the_command_line_says_when_the_next_one_is(home, run, conn):
    task = repeating(conn, do_on=TODAY)
    result = run("tasks", "done", task[:8], home=home)
    assert result.out.strip() == f"{task[:8]}: done. It repeats: the next one is for 2026-12-25."

"""Time tracking: one clock, started and stopped from a task.

The moments here are set by the `at` fixture, on a wall 13 hours from UTC, so a
span that began on one day here began on another day in UTC.
"""

import json
import re
import sqlite3
from datetime import timedelta

import pytest

from mono.core import db, safe
from mono.core.safe import SafeError
from mono.tasks import export, store
from mono.time import spans
from tests.conftest import TODAY
from tests.test_leaks import assert_clean
from tests.test_lists import make

MARK = "mzqleaktimed"
WEB = "user:web"


@pytest.fixture
def task(conn) -> str:
    return make(conn, f"Draft the proposal {MARK}", "work", do_on=TODAY)


def spent(conn, task_id: str, start: str, stop: str, day=TODAY, at=None) -> None:
    """Time on a task between two times of day."""
    at(start, day)
    spans.start(conn, task_id)
    at(stop, day)
    spans.stop(conn)


def stored(conn) -> list[tuple]:
    return [tuple(row) for row in conn.execute("SELECT task_id, start, stop FROM spans")]


# --- the clock ------------------------------------------------------------------------


def test_the_clock_starts_on_a_task_and_stops_with_the_minutes_it_ran(conn, task, at):
    at("09:00")
    assert spans.start(conn, task) is None  # nothing was running before
    clock_ = spans.running(conn)
    assert clock_.task.id == task and f"{clock_.start:%H:%M}" == "09:00" and clock_.stop is None
    at("09:25")
    assert clock_.minutes == 25 and spans.totals(conn) == {task: 25}  # it counts while it runs
    at("10:05")
    assert spans.stop(conn, task) == 65
    assert spans.running(conn) is None and spans.totals(conn) == {task: 65}
    # Kept in UTC, to the second. 09:00 on the 21st here is the evening of the 20th there.
    assert stored(conn) == [(task, "2026-12-20T20:00:00+00:00", "2026-12-20T21:05:00+00:00")]


def test_under_a_minute_nothing_is_kept(conn, task, at):
    at("09:00:00")
    spans.start(conn, task)
    at("09:00:59")
    assert spans.stop(conn, task) == 0
    assert stored(conn) == [] and spans.running(conn) is None
    assert spans.stopped(0) == "Under a minute on the clock, so nothing was kept."


def test_starting_another_task_stops_the_first(conn, task, at):
    other = make(conn, "Review the budget sheet", "personal", do_on=TODAY)
    at("09:00")
    spans.start(conn, task)
    at("09:40")
    assert spans.start(conn, other) == 40  # the first one's minutes
    assert spans.running(conn).task.id == other
    assert [row[0] for row in stored(conn)] == [task, other]
    assert spans.start(conn, other) is None and len(stored(conn)) == 2  # already on it


def test_the_store_itself_allows_only_one_running_clock(conn, task):
    conn.execute(
        "INSERT INTO spans (task_id, start) VALUES (?, '2026-12-20T20:00:00+00:00')", (task,)
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO spans (task_id, start) VALUES (?, '2026-12-20T21:00:00+00:00')", (task,)
        )
    with pytest.raises(sqlite3.IntegrityError):  # and no span ends before it starts
        conn.execute(
            "UPDATE spans SET stop = '2026-12-20T19:00:00+00:00' WHERE task_id = ?", (task,)
        )


@pytest.mark.parametrize("status", ["done", "dropped", "void"])
def test_only_an_open_task_can_be_timed_and_a_refusal_changes_nothing(conn, task, at, status):
    closed = make(conn, "Already settled", "work", status=status)
    at("09:00")
    spans.start(conn, task)
    at("09:30")
    with pytest.raises(SafeError, match="only an open task can be timed"):
        spans.start(conn, closed)
    assert spans.running(conn).task.id == task  # the clock that was running still is
    with pytest.raises(store.NoSuchTask):
        spans.start(conn, store.new_id())


def test_stopping_the_clock_on_a_task_leaves_a_clock_on_another_alone(conn, task, at):
    other = make(conn, "Review the budget sheet", "personal", do_on=TODAY)
    at("09:00")
    spans.start(conn, other)
    at("09:30")
    assert spans.stop(conn, task) is None and spans.running(conn).task.id == other
    assert spans.stop(conn, other) == 30 and spans.stop(conn, other) is None


def test_stopping_when_nothing_runs_says_so(conn):
    assert spans.stop(conn) is None and spans.settle(conn) is None and spans.stopped(None) == ""


@pytest.mark.parametrize("action", ["done", "drop"])
def test_closing_a_task_stops_its_clock(conn, task, at, action):
    at("09:00")
    spans.start(conn, task)
    at("09:50")
    assert spans.settle(conn) is None  # still open: the clock runs on
    store.act(conn, task, action, WEB)
    assert spans.settle(conn) == 50 and spans.running(conn) is None


def test_the_clock_is_not_in_the_change_log_and_undo_leaves_it_alone(conn, task, at):
    before = conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    spent(conn, task, "09:00", "09:30", at=at)
    assert conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == before
    assert store.undo(conn, WEB)[:2] == ("create", 1)  # the latest change is still the task itself
    assert spans.totals(conn) == {task: 30}  # the time stays with the task, void as it is
    assert store.replay(conn) == store.snapshot(conn)


def test_words():
    assert [spans.words(n) for n in (0, 7, 59, 60, 65, 600, 1505)] == [
        "0m", "7m", "59m", "1h 00m", "1h 05m", "10h 00m", "25h 05m",
    ]  # fmt: skip
    assert spans.stopped(65) == "The clock stopped after 1h 05m."


# --- the days -------------------------------------------------------------------------


def test_a_span_belongs_to_the_day_it_began_here(conn, task, at):
    other = make(conn, "Fix the leaking tap", "personal", do_on=TODAY)
    yesterday = TODAY - timedelta(days=1)
    spent(conn, task, "00:10", "01:00", at=at)  # just after midnight here: still the 20th in UTC
    spent(conn, task, "14:00", "15:30", at=at)
    spent(conn, other, "16:00", "16:20", at=at)
    at("23:30", yesterday)
    spans.start(conn, other)
    at("00:05")  # ran over midnight: it is yesterday's
    spans.stop(conn)
    at("18:00")
    first, second = spans.days(conn, TODAY)
    assert (first.day, first.minutes, first.areas) == (TODAY, 160, {"work": 140, "personal": 20})
    assert [(t.id, minutes, len(mine)) for t, minutes, mine in first.tasks] == [
        (task, 140, 2),
        (other, 20, 1),
    ]
    assert (second.day, second.minutes) == (yesterday, 35)
    # The area switch applies here too.
    [only] = spans.days(conn, TODAY, "work")
    assert only.minutes == 140 and [t.id for t, _, _ in only.tasks] == [task]


def test_the_days_go_back_to_the_monday_of_last_week(conn, task, at, monkeypatch):
    other = make(conn, "Fix the leaking tap", "personal", do_on=TODAY)
    for back in (0, 1, 7, 8, 40):  # TODAY is a Monday; 8 days back is the Sunday before last week
        spent(conn, task, "10:00", "10:30", TODAY - timedelta(days=back), at=at)
    spent(conn, other, "11:00", "11:45", TODAY - timedelta(days=1), at=at)
    at("12:00")
    back = lambda days: TODAY - timedelta(days=days)  # noqa: E731
    assert [day.day for day in spans.days(conn, TODAY)] == [TODAY, back(1), back(7)]
    assert spans.totals(conn) == {task: 150, other: 45}  # a task's total is over all time
    this, last = spans.weeks(conn, TODAY)
    assert (this.title, this.minutes, this.areas) == ("This week", 30, {"work": 30, "personal": 0})
    assert (last.title, last.minutes, last.areas) == (
        "Last week",
        105,
        {"work": 60, "personal": 45},
    )
    assert [day.day for day in last.days] == [back(1), back(7)]
    # On the Sunday, the same two weeks are both still there, and both are whole.
    sunday = TODAY + timedelta(days=6)
    at("12:00", sunday)
    assert [week.title for week in spans.weeks(conn, sunday)] == ["This week", "Last week"]
    assert [day.day for day in spans.days(conn, sunday)] == [TODAY, back(1), back(7)]
    # A week on, this week has become last week and the older one has gone.
    [only] = spans.weeks(conn, TODAY + timedelta(days=7))
    assert (only.title, only.minutes) == ("Last week", 30)


def test_earlier_weeks_come_two_at_a_time_and_are_named_by_their_monday(conn, task, at):
    back = lambda days: TODAY - timedelta(days=days)  # noqa: E731
    for days in (1, 14, 16, 30, 380):
        spent(conn, task, "10:00", "10:30", back(days), at=at)
    at("12:00")
    assert [week.title for week in spans.weeks(conn, TODAY)] == ["Last week"]
    assert spans.earlier(conn, TODAY)
    first, second = spans.weeks(conn, TODAY, back=1)
    assert (first.title, [day.day for day in first.days]) == ("Week of 7 December", [back(14)])
    assert (second.title, [day.day for day in second.days]) == ("Week of 30 November", [back(16)])
    [third] = spans.weeks(conn, TODAY, back=2)
    assert third.title == "Week of 16 November"
    assert spans.earlier(conn, TODAY, back=2) and spans.weeks(conn, TODAY, back=3) == []
    [oldest] = spans.weeks(conn, TODAY, back=27)
    assert oldest.title == "Week of 1 December 2025"  # another year says which
    assert not spans.earlier(conn, TODAY, back=27)
    # The area switch counts here as well.
    assert not spans.earlier(conn, TODAY, "personal") and spans.earlier(conn, TODAY, "work")


def test_a_clock_left_running_for_weeks_is_still_on_the_first_page(conn, task, at):
    began = TODAY - timedelta(days=16)
    at("10:39", began)
    spans.start(conn, task)
    at("12:00")
    [week] = spans.weeks(conn, TODAY)
    [span] = week.days[0].tasks[0][2]
    assert (week.title, week.days[0].day) == ("Week of 30 November", began)
    assert span.stop is None and span.long
    assert spans.weeks(conn, TODAY, back=1)[0].title == "Week of 30 November"  # and in its place
    # Giving it an end stops it on the day it began, or early the next morning.
    spans.change(conn, span.id, "10:39", "01:15")
    assert spans.running(conn) is None and spans.totals(conn) == {task: 14 * 60 + 36}
    assert spans.weeks(conn, TODAY) == []  # it is with its own week now


# --- putting a span right ---------------------------------------------------------------


@pytest.fixture
def span(conn, task, at) -> int:
    spent(conn, task, "09:00", "10:00", at=at)
    at("18:00")
    return conn.execute("SELECT id FROM spans").fetchone()[0]


def test_a_span_gets_new_times_of_day(conn, task, span):
    spans.change(conn, span, "08:15", "11:45")
    [day] = spans.days(conn, TODAY)
    [mine] = day.tasks[0][2]
    assert (f"{mine.start:%H:%M}", f"{mine.stop:%H:%M}", mine.minutes) == ("08:15", "11:45", 210)


def test_an_end_earlier_than_the_start_is_the_next_day(conn, task, at):
    yesterday = TODAY - timedelta(days=1)
    spent(conn, task, "22:00", "22:30", yesterday, at=at)
    at("09:00")
    span = conn.execute("SELECT id FROM spans").fetchone()[0]
    spans.change(conn, span, "23:00", "01:30")
    [day] = spans.days(conn, TODAY)
    assert (day.day, day.minutes) == (yesterday, 150)


def test_a_running_span_given_an_end_is_stopped_there(conn, task, at):
    at("09:00")
    spans.start(conn, task)
    at("17:00")  # the clock was forgotten
    span = spans.running(conn).id
    spans.change(conn, span, "09:00", "")  # no end: it runs on
    assert spans.running(conn).id == span
    spans.change(conn, span, "09:00", "10:15")
    assert spans.running(conn) is None and spans.totals(conn) == {task: 75}


def test_a_span_can_be_moved_to_another_day(conn, task, at):
    spent(conn, task, "00:10", "00:50", at=at)
    at("09:00")
    span = conn.execute("SELECT id FROM spans").fetchone()[0]
    # It began before midnight. As a time of day on its own day that has not come yet.
    with pytest.raises(SafeError, match="that time has not come yet"):
        spans.change(conn, span, "23:40", "00:50")
    yesterday = TODAY - timedelta(days=1)
    spans.change(conn, span, "23:40", "00:50", yesterday)
    [day] = spans.days(conn, TODAY)
    assert (day.day, day.minutes) == (yesterday, 70)
    with pytest.raises(SafeError, match="that time has not come yet"):
        spans.change(conn, span, "08:00", "08:30", TODAY + timedelta(days=1))


# --- time worked without the clock ----------------------------------------------------------


def test_time_is_added_to_a_task_for_any_day_that_has_been(conn, task, at):
    at("12:00")
    yesterday = TODAY - timedelta(days=1)
    assert spans.add(conn, task, yesterday, "09:00", "10:30") == 90
    assert spans.add(conn, task, yesterday, "23:30", "00:15") == 45  # over midnight
    assert spans.add(conn, task, TODAY, "11:00", "12:00") == 60  # up to this minute
    assert spans.running(conn) is None and spans.totals(conn) == {task: 195}
    assert stored(conn)[0] == (task, "2026-12-19T20:00:00+00:00", "2026-12-19T21:30:00+00:00")
    assert [(day.day, day.minutes) for day in spans.days(conn, TODAY)] == [
        (TODAY, 60),
        (yesterday, 135),
    ]
    # A task that has been closed since can still be given the time it took.
    store.act(conn, task, "done", WEB)
    assert spans.add(conn, task, TODAY, "08:00", "08:20") == 20


@pytest.mark.parametrize(
    ("day", "start", "end", "why"),
    [
        (0, "09:00", "", "say when it ended as well"),
        (0, "09:00", "09:00", "the end is the same as the start"),
        (0, "9 o'clock", "10:00", "a time of day looks like 09:30"),
        (0, "11:00", "12:01", "that time has not come yet"),
        (0, "13:00", "14:00", "that time has not come yet"),
        (1, "09:00", "10:00", "that time has not come yet"),
        (-1, "23:30", "12:30", "that time has not come yet"),  # the end is today, after now
    ],
)
def test_added_time_that_cannot_be_is_refused(conn, task, at, day, start, end, why):
    at("12:00")
    with pytest.raises(SafeError, match=why):
        spans.add(conn, task, TODAY + timedelta(days=day), start, end)
    assert stored(conn) == []


def test_time_is_not_added_to_a_task_that_is_not_there(conn, at):
    at("12:00")
    void = make(conn, "Added by mistake", "work", status="void")
    for task_id in (void, store.new_id(), ""):
        with pytest.raises(store.NoSuchTask):
            spans.add(conn, task_id, TODAY, "09:00", "10:00")
    assert stored(conn) == []


@pytest.mark.parametrize(
    ("start", "end", "why"),
    [
        ("09:00", "", "a finished span needs an end"),
        ("09:00", "09:00", "the end is the same as the start"),
        ("nine", "10:00", "a time of day looks like 09:30"),
        ("09:00", "25:00", "a time of day looks like 09:30"),
        ("", "10:00", "a time of day looks like 09:30"),
        ("09:00", "18:30", "that time has not come yet"),
        ("19:00", "20:00", "that time has not come yet"),
    ],
)
def test_times_that_cannot_be_are_refused_and_nothing_changes(conn, span, start, end, why):
    before = stored(conn)
    with pytest.raises(SafeError, match=why):
        spans.change(conn, span, start, end)
    assert stored(conn) == before


def test_a_span_that_is_not_there(conn, span):
    with pytest.raises(SafeError, match="there is no such span of time"):
        spans.change(conn, span + 1, "09:00", "10:00")
    spans.remove(conn, span + 1)  # nothing to remove is not an error
    spans.remove(conn, span)
    assert stored(conn) == []


# --- the pages ------------------------------------------------------------------------


def clock_key(client, task_id, page="today", action="start"):
    """The `c` key on a row. The button it presses says which way it goes."""
    return client.post(f"/tasks/{task_id}/act", {"action": action, "next": page})


def test_c_starts_the_clock_from_a_row_and_c_again_stops_it(client, conn, task, at):
    page = client.get("/today").text
    # The row stays where it is when its clock starts or stops, and the script is told so.
    assert (
        '<button name="action" value="start" data-key="c" data-stays><kbd>c</kbd> start the clock'
        in page
    )
    assert 'class="clock"' not in page and 'class="timed"' not in page

    at("09:00")
    assert clock_key(client, task).headers["location"] == "/today"
    at("09:42")
    page = client.get("/today").text
    since = 'On the clock since 09:00, <span id="elapsed" data-seconds="2520">42m</span>'
    assert since in page and '<button id="stop">' in page
    assert '<span class="running">on the clock</span>' in page
    assert (
        '<button name="action" value="stop" data-key="c" data-stays><kbd>c</kbd> stop the clock'
        in page
    )
    assert '<input type="hidden" name="action" value="stop">' in page  # and so does the bar
    assert '<span class="timed">42m</span>' in page
    assert 'role="status"' not in page  # starting needs no message
    # The clock shows on every page, with the control that stops it.
    for other in ("/comb", "/later", "/closed", "/time", "/log", f"/tasks/{task}/edit"):
        assert f'action="/tasks/{task}/act" aria-label="The clock"' in client.get(other).text

    at("10:05")
    clock_key(client, task, "comb", "stop")
    page = client.get("/today").text
    assert "The clock stopped after 1h 05m." in page and 'class="clock"' not in page
    assert '<span class="timed">1h 05m</span>' in page and "on the clock" not in page


def said(client, page="/today") -> list[str]:
    return re.findall(r'<p class="flash" role="status">(.*?)</p>', client.get(page).text)


def test_a_page_that_is_out_of_date_never_starts_the_clock_by_stopping_it(client, conn, task, at):
    """The buttons say what they do. The clock may have changed since the page was drawn."""
    other = make(conn, "Review the budget sheet", "personal", do_on=TODAY)
    late = "The clock was no longer on that task, so nothing was stopped."
    at("09:00")
    clock_key(client, task)
    at("09:30")
    spans.stop(conn)  # stopped somewhere else: another tab, another device, the command line
    # `C`, and `c` on a row that still says stop: nothing starts.
    for _ in range(2):
        clock_key(client, task, action="stop")
        assert said(client) == [late] and spans.running(conn) is None
    assert len(stored(conn)) == 1
    # The clock has moved to another task since: this page's stop leaves that one running.
    at("10:00")
    spans.start(conn, other)
    at("10:20")
    clock_key(client, task, action="stop")
    assert said(client) == [late] and spans.running(conn).task.id == other
    # A row that still says start, when the clock is already on it: one span, not two.
    clock_key(client, other)
    assert said(client) == [] and len(stored(conn)) == 2
    # The old name for the key's action is gone, so an old page cannot toggle either.
    clock_key(client, other, action="clock")
    assert said(client) == ["that is not an action mono knows"]
    assert spans.running(conn).task.id == other


def test_a_slip_of_the_key_is_undone_by_pressing_it_again(client, conn, task, at):
    at("09:00:00")
    clock_key(client, task)
    at("09:00:20")
    clock_key(client, task, action="stop")
    page = client.get("/today").text
    assert "Under a minute on the clock, so nothing was kept." in page and stored(conn) == []


@pytest.mark.parametrize(("action", "undid"), [("done", "Undid done: "), ("drop", "Undid drop: ")])
def test_d_and_x_stop_the_clock_and_say_so(client, conn, task, at, action, undid):
    at("09:00")
    clock_key(client, task)
    at("09:30")
    client.post(f"/tasks/{task}/act", {"action": action, "next": "today"})
    page = client.get("/today").text
    assert "The clock stopped after 30m." in page and spans.running(conn) is None
    client.post("/undo", {"next": "today"})
    page = client.get("/today").text
    undid += f"“Draft the proposal {MARK}”."
    assert undid in page and spans.running(conn) is None  # reopened, and the clock stays stopped
    assert '<span class="timed">30m</span>' in page
    # Started again, then the close is put back by redo: that stops the clock as well.
    at("10:00")
    clock_key(client, task)
    at("10:20")
    client.post("/redo", {"next": "today"})
    assert said(client) == [f"Re{undid[2:]} The clock stopped after 20m."]
    assert spans.running(conn) is None and spans.totals(conn) == {task: 50}


def test_closing_a_repeating_task_says_both_things_at_once(client, conn, at):
    task = make(conn, "Send the weekly update", "work", do_on=TODAY, repeat={"every": "day"},
                series=store.new_id())  # fmt: skip
    at("09:00")
    clock_key(client, task)
    at("09:15")
    client.post(f"/tasks/{task}/act", {"action": "done", "next": "today"})
    said = re.search(r'<p class="flash" role="status">(.*?)</p>', client.get("/today").text)[1]
    assert said == "It repeats: the next one is for 2026-12-22. The clock stopped after 15m."
    assert 'role="status"' not in client.get("/today").text  # one message, shown once


def test_undoing_the_task_that_is_on_the_clock_stops_it(client, conn, at):
    at("09:00")
    client.post("/tasks", {"text": "Added by mistake", "area": "work"})
    task = conn.execute("SELECT id FROM tasks").fetchone()[0]
    clock_key(client, task)
    at("09:10")
    client.post("/undo", {"next": "today"})
    page = client.get("/today").text
    assert "Undid create: “Added by mistake”. The clock stopped after 10m." in page
    assert 'class="clock"' not in page


def test_the_time_page_shows_each_day_each_task_and_each_span(client, conn, task, at):
    other = make(conn, "Fix the leaking tap <b>", "personal", do_on=TODAY)
    assert "No time on the clock this week or last." in client.get("/time").text
    spent(conn, task, "09:00", "10:30", at=at)
    spent(conn, other, "11:00", "11:20", at=at)
    spent(conn, task, "13:00", "13:45", TODAY - timedelta(days=1), at=at)
    at("14:00")
    clock_key(client, task)
    at("14:10")
    page = client.get("/time").text
    assert '<a href="/time" aria-current="page">Time</a>' in page
    heads = re.findall(r"<h([23])>(.*?) <span class=\"count\">(.*?)</span></h[23]>", page)
    assert heads == [
        ("2", "This week", "2h 00m · work 1h 40m · personal 20m"),
        ("3", "Monday 21 December", "2h 00m · work 1h 40m · personal 20m"),
        ("2", "Last week", "45m · work 45m"),
        ("3", "Sunday 20 December", "45m · work 45m"),
    ]
    assert "Fix the leaking tap &lt;b&gt;" in page and "<b>" not in page
    assert re.findall(r'name="start" value="(.*?)".*?name="stop" value="(.*?)"', page, re.S) == [
        ("09:00", "10:30"), ("14:00", ""), ("11:00", "11:20"), ("13:00", "13:45"),
    ]  # fmt: skip
    assert "10m, running" in page
    assert page.count("formnovalidate") == 4  # Remove works whatever is in the boxes

    client.post("/area", {"area": "personal", "next": "time"})
    page = client.get("/time").text
    assert re.findall(r"<h[23]>.*?<span class=\"count\">(.*?)</span></h[23]>", page) == ["20m"] * 2
    # The work task is off the list, but its clock is running and still shows above it.
    assert MARK not in page[page.index("<main>") :] and MARK in page[: page.index("<main>")]


def test_a_forgotten_clock_shows_on_the_time_page_and_is_ended_there(client, conn, task, at):
    began = TODAY - timedelta(days=16)
    at("10:39", began)
    spans.start(conn, task)
    at("10:39")
    page = client.get("/time").text
    assert "On the clock since Saturday 5 December 10:39, " in page  # the bar says which day
    assert "<h2>Week of 30 November " in page and "<h3>Saturday 5 December " in page
    assert "384h 00m, running" in page
    assert '<span class="long">over 12 hours: was the clock left running?</span>' in page
    assert f'name="day" value="{began}" max="{TODAY}"' in page
    running = spans.running(conn).id
    saved = client.post(
        f"/time/{running}", {"day": str(began), "start": "10:39", "stop": "12:09", "back": "0"}
    )
    assert saved.headers["location"] == "/time"
    assert spans.running(conn) is None and spans.totals(conn) == {task: 90}
    page = client.get("/time").text
    assert "No time on the clock this week or last." in page and 'class="clock"' not in page
    assert '<a href="/time?back=1">Earlier weeks</a>' in page


def test_the_time_page_steps_back_two_weeks_at_a_time(client, conn, task, at):
    for days in (1, 16, 30):
        spent(conn, task, "10:00", "10:30", TODAY - timedelta(days=days), at=at)
    at("12:00")
    heads = lambda page: re.findall(r"<h2>(.*?) <span", client.get(page).text)  # noqa: E731
    links = lambda page: re.findall(  # noqa: E731
        r'<a href="(/time[^"]*)">(.*?)</a>', client.get(page).text.split('class="weeks"')[1]
    )
    assert heads("/time") == ["Last week"]
    assert links("/time") == [("/time?back=1", "Earlier weeks")]
    assert heads("/time?back=1") == ["Week of 30 November"]
    assert links("/time?back=1") == [
        ("/time?back=2", "Earlier weeks"),
        ("/time", "This week and last"),
    ]
    assert heads("/time?back=2") == ["Week of 16 November"]
    assert links("/time?back=2") == [
        ("/time?back=1", "Later weeks"),
        ("/time", "This week and last"),
    ]
    assert "No time in these two weeks." in client.get("/time?back=9").text
    # Anything that is not a small number is the first page.
    for odd in ("-1", "abc", "1.5", "99999", "", "1e1"):
        assert heads(f"/time?back={odd}") == ["Last week"]
    # A span changed on an earlier page comes back to that page.
    old = conn.execute("SELECT id FROM spans ORDER BY start").fetchone()[0]
    saved = client.post(f"/time/{old}", {"start": "10:00", "stop": "11:00", "back": "2"})
    assert saved.headers["location"] == "/time?back=2"


def test_time_is_added_from_the_time_page(client, conn, task, at):
    other = make(conn, "Fix the leaking tap <b>", "personal", do_on=TODAY + timedelta(days=3))
    closed = make(conn, "Sent last week", "work", status="done")
    make(conn, "Added by mistake", "work", status="void")
    at("12:00")
    page = client.get("/time").text
    form = page[page.index('<form class="add"') : page.index("</form>", page.index('class="add"'))]
    assert re.findall(r'<optgroup label="(.*?)">', form) == ["Today", "Later", "Recently closed"]
    assert re.findall(r'<option value="(.*?)">', form) == ["", task, other, closed]
    assert "Fix the leaking tap &lt;b&gt;" in form and "Added by mistake" not in form
    assert f'name="day" value="{TODAY}" max="{TODAY}"' in form

    yesterday = TODAY - timedelta(days=1)
    added = client.post(
        "/time", {"task": other, "day": str(yesterday), "start": "09:00", "stop": "10:30"}
    )
    assert (added.status, added.headers["location"]) == (303, "/time")
    page = client.get("/time").text
    assert "Added 1h 30m on Sunday 20 December." in page
    assert "<h3>Sunday 20 December " in page and spans.totals(conn) == {other: 90}
    # A day far back is not on this page, so the message is what confirms it.
    long_ago = TODAY - timedelta(days=60)
    client.post("/time", {"task": closed, "day": str(long_ago), "start": "14:00", "stop": "14:20"})
    assert said(client, "/time") == ["Added 20m on Thursday 22 October."]
    # The area switch chooses which tasks are offered.
    client.post("/area", {"area": "work", "next": "time"})
    assert re.findall(r'<option value="(.*?)">', client.get("/time").text) == ["", task, closed]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"stop": "09:00"}, "the end is the same as the start"),
        ({"stop": ""}, "say when it ended as well"),
        ({"start": "soon"}, "a time of day looks like 09:30"),
        ({"day": "tomorrow"}, "that is not a day mono can read"),
        ({"day": "2026-12-22"}, "that time has not come yet"),
        ({"task": "abcd"}, "there is no such task"),
        ({"task": ""}, "there is no such task"),
    ],
)
def test_time_that_cannot_be_added_says_why_and_adds_nothing(client, conn, task, at, change, why):
    at("12:00")
    form = {"task": task, "day": str(TODAY), "start": "09:00", "stop": "10:00"} | change
    assert client.post("/time", form).status == 303
    assert said(client, "/time") == [why] and stored(conn) == []


def test_a_span_is_changed_and_removed_from_the_time_page(client, conn, task, span):
    saved = client.post(f"/time/{span}", {"start": "08:30", "stop": "10:00"})
    assert (saved.status, saved.headers["location"]) == (303, "/time")
    assert spans.totals(conn) == {task: 90}
    refused = client.post(f"/time/{span}", {"start": "08:30", "stop": "08:30"})
    assert refused.status == 303 and "the end is the same as the start" in client.get("/time").text
    assert spans.totals(conn) == {task: 90}
    client.post(f"/time/{span}", {"start": "", "stop": "", "remove": "1"})
    assert stored(conn) == []
    for address in ("/time/abc", "/time/-1", "/time/1.5"):
        assert client.post(address, {"start": "08:30", "stop": "10:00"}).status == 404


def test_a_write_to_the_clock_from_another_site_changes_nothing(client, conn, task, span, at):
    elsewhere = {"origin": "https://example.com"}
    assert client.post(f"/time/{span}", {"remove": "1"}, headers=elsewhere).status == 403
    assert client.post(f"/tasks/{task}/act", {"action": "start"}, headers=elsewhere).status == 403
    added = {"task": task, "day": TODAY.isoformat(), "start": "07:00", "stop": "08:00"}
    assert client.post("/time", added, headers=elsewhere).status == 403
    assert len(stored(conn)) == 1 and spans.running(conn) is None


# --- the command line, the export and the report --------------------------------------------


def test_the_command_line_starts_stops_and_lists(home, run, at):
    with db.session(home) as conn:
        task = make(conn, f"Draft the proposal {MARK}", "work", do_on=TODAY)
        other = make(conn, "Fix the leaking tap", "personal", do_on=TODAY)
    assert run("time", "stop", home=home).out == "The clock was not running.\n"
    at("09:00")
    assert run("time", "start", task[:8], home=home).out == f"The clock is on {task[:8]}.\n"
    at("09:45")
    started = run("time", "start", other[:8], home=home).out
    assert started == f"The clock stopped after 45m. The clock is on {other[:8]}.\n"
    at("10:15")
    assert run("tasks", "done", other[:8], home=home).out == (
        f"{other[:8]}: done. The clock stopped after 30m.\n"
    )
    yesterday, long_ago = TODAY - timedelta(days=1), TODAY - timedelta(days=15)
    added = run("time", "add", task[:8], "22:30", "00:10", "--on", yesterday, home=home)
    assert added.out == f"Added 1h 40m on {task[:8]}.\n"
    assert run("time", "add", task[:8], "08:00", "08:30", "--on", long_ago, home=home).code == 0
    for wrong, why in (
        (["11:00", "11:30"], "that time has not come yet"),
        (["nine", "ten"], "a time of day looks like 09:30"),
    ):
        refused = run("time", "add", task[:8], *wrong, home=home)
        assert refused.code == 2 and why in refused.err and "nine" not in refused.text
    earlier = run("time", "list", "--back", "1", home=home).out.splitlines()
    assert earlier[0] == "Week of 30 November: 30m (work 30m)"
    assert earlier[1] == "  Sun 2026-12-06  30m"
    listed = run("time", "list", home=home).out.splitlines()
    assert listed[-3:-1] == ["Last week: 1h 40m (work 1h 40m)", "  Sun 2026-12-20  1h 40m"]
    assert listed[0] == "This week: 1h 15m (work 45m, personal 30m)"
    assert listed[1] == "  Mon 2026-12-21  1h 15m"
    assert listed[2] == f"    {task[:8]}  work          45m  Draft the proposal {MARK}"
    assert listed[3].startswith(f"    {other[:8]}  personal      30m  ")
    assert f"Draft the proposal {MARK}  [timed 2h 55m]" in run("tasks", "list", home=home).out
    # What was typed is never echoed, and a task that is not there is named by nothing.
    missing = run("time", "start", "abcd1234", home=home)
    assert missing.code == 2 and "there is no such task" in missing.err
    assert "abcd1234" not in missing.text


def test_the_export_carries_time_and_a_version_1_export_still_restores(home, run, tmp_path, at):
    with db.session(home) as conn:
        task = make(conn, "Draft the proposal", "work", do_on=TODAY)
        spent(conn, task, "09:00", "10:00", at=at)
        data = export.full(conn)
    assert data["version"] == 2
    assert data["time"] == [
        {"task_id": task, "start": "2026-12-20T20:00:00+00:00", "stop": "2026-12-20T21:00:00+00:00"}
    ]
    for name, old in (
        ("two", data),
        ("one", {k: v for k, v in data.items() if k != "time"} | {"version": 1}),
    ):
        file, second = tmp_path / f"{name}.json", tmp_path / name
        file.write_text(json.dumps(old))
        run("init", home=second)
        assert run("tasks", "restore", str(file), home=second).code == 0
        with db.session(second) as conn:
            assert spans.totals(conn) == ({task: 60} if name == "two" else {})
            assert store.get(conn, task).text == "Draft the proposal"


def test_the_report_counts_time_and_never_says_what_was_timed(home, run, at):
    with db.session(home) as conn:
        task = make(conn, f"Draft the proposal {MARK}", "work", do_on=TODAY)
        other = make(conn, f"Fix the tap {MARK}", "personal", do_on=TODAY)
        spent(conn, task, "07:00", "07:20", at=at)
        spent(conn, other, "08:00", "09:30", at=at)
        spent(conn, task, "01:00", "14:30", TODAY - timedelta(days=2), at=at)
        store.act(conn, other, "done", WEB)
        at("15:00")
        spans.start(conn, task)
        at("15:05")
    report = run("report", home=home)
    assert report.code == 0
    section = report.out[report.out.index("[time]") : report.out.index("[recent errors]")]
    assert section.splitlines()[1:6] == [
        "spans: 4, on 2 tasks, over 2 days",
        "the clock is running",
        "minutes min/median/max: 5/90/810",
        "spans over 12 hours: 1",
        "spans on tasks that are not open: 1",
    ]
    assert_clean(report.text + run("doctor", home=home).text, MARK, task, other)


# --- time tracking that cannot be read: the tasks carry on without it ---------------------

SECRET = "mzqleakbroken"  # only ever in the failure itself, so it must reach no page


@pytest.fixture(params=["the table is gone", "it raises"])
def broken(request, conn, task, at, monkeypatch) -> str:
    """Time tracking that fails, in two ways, with the clock running on a task."""
    at("09:00")
    spans.start(conn, task)
    if request.param == "the table is gone":
        conn.execute("DROP TABLE spans")
    else:

        def fails(*args):
            raise RuntimeError(f"a failure that quotes {SECRET}")

        monkeypatch.setattr(spans, "running", fails)
    return request.param


def test_time_tracking_that_fails_does_not_take_the_task_pages_with_it(client, home, task, broken):
    pages = ("/today", "/comb", "/later", "/someday", "/closed", "/log", f"/tasks/{task}/edit")
    for path in pages:
        page = client.get(path)
        assert page.status == 200, path
        assert (
            "Time tracking could not be read, so the clock is not shown: unexpected " in page.text
        )
        assert 'class="clock"' not in page.text and 'id="stop"' not in page.text
        assert_clean(page.text, SECRET)
    page = client.get("/today").text
    assert "Draft the proposal" in page and 'data-key="d"' in page  # the task and its other keys
    assert 'data-key="c"' not in page and "on the clock" not in page  # no button that would fail
    assert safe.journal(home)[-1]["where"] == "time"
    if broken == "it raises":
        assert SECRET in (home / safe.DETAIL_FILE).read_text()  # the owner can still see why

    # The time page is the part that failed. It says so safely and the others still work.
    assert_clean(client.get("/time").text, SECRET)
    assert client.get("/today").status == 200


def test_a_task_still_changes_when_time_tracking_fails(client, conn, task, broken):
    unchecked = "Time tracking could not be checked, so the clock is as it was."
    client.post(f"/tasks/{task}/act", {"action": "done", "next": "today"})
    assert store.get(conn, task).status == "done"  # it happened, and the page says the rest
    assert said(client) == [unchecked]

    for step, status in (("/undo", "open"), ("/redo", "done")):
        client.post(step, {"next": "today"})
        assert store.get(conn, task).status == status
        [message] = said(client)
        assert message.endswith(unchecked) and message != unchecked
        assert SECRET not in message


def test_the_command_line_carries_on_when_time_tracking_fails(home, run, conn, task, broken):
    listed = run("tasks", "list", home=home)
    assert listed.code == 0 and "Draft the proposal" in listed.out and "timed " not in listed.out
    assert "Time tracking could not be read, so no times are shown: unexpected " in listed.err

    done = run("tasks", "done", task[:8], home=home)
    assert done.code == 0 and done.out.startswith(f"{task[:8]}: done. Time tracking could not be")
    assert store.get(conn, task).status == "done"
    undone = run("tasks", "undo", home=home)
    assert undone.code == 0 and "Undid done" in undone.out
    assert store.get(conn, task).status == "open"
    assert_clean(listed.err + done.text + undone.text, SECRET, MARK)


def test_time_tracking_that_works_says_nothing_about_failing(client, run, home, conn, task, at):
    at("09:00")
    spans.start(conn, task)
    at("09:30")
    page = client.get("/today").text
    assert "Time tracking could not be" not in page and 'data-key="c"' in page
    listed = run("tasks", "list", home=home)
    assert listed.err == "" and "timed 30m" in listed.out
    assert safe.journal(home) == []

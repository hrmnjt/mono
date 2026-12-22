"""Time tracking: one clock, started and stopped from a task.

The moments here are set by the `at` fixture, on a wall 13 hours from UTC, so a
span that began on one day here began on another day in UTC.
"""

import json
import re
import sqlite3
from datetime import timedelta

import pytest

from mono.core import db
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
    assert spans.press(conn, task) is None  # nothing was running before
    clock_ = spans.running(conn)
    assert clock_.task.id == task and f"{clock_.start:%H:%M}" == "09:00" and clock_.stop is None
    at("09:25")
    assert clock_.minutes == 25 and spans.totals(conn) == {task: 25}  # it counts while it runs
    at("10:05")
    assert spans.press(conn, task) == 65
    assert spans.running(conn) is None and spans.totals(conn) == {task: 65}
    # Kept in UTC, to the second. 09:00 on the 21st here is the evening of the 20th there.
    assert stored(conn) == [(task, "2026-12-20T20:00:00+00:00", "2026-12-20T21:05:00+00:00")]


def test_under_a_minute_nothing_is_kept(conn, task, at):
    at("09:00:00")
    spans.press(conn, task)
    at("09:00:59")
    assert spans.press(conn, task) == 0
    assert stored(conn) == [] and spans.running(conn) is None
    assert spans.stopped(0) == "Under a minute on the clock, so nothing was kept."


def test_starting_another_task_stops_the_first(conn, task, at):
    other = make(conn, "Review the budget sheet", "personal", do_on=TODAY)
    at("09:00")
    spans.start(conn, task)
    at("09:40")
    assert spans.press(conn, other) == 40  # the first one's minutes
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
        spans.press(conn, closed)
    assert spans.running(conn).task.id == task  # the clock that was running still is
    with pytest.raises(store.NoSuchTask):
        spans.press(conn, store.new_id())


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
    assert store.undo(conn, WEB) == ("create", 1)  # the latest change is still the task itself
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


def clock_key(client, task_id, page="today"):
    return client.post(f"/tasks/{task_id}/act", {"action": "clock", "next": page})


def test_c_starts_the_clock_from_a_row_and_c_again_stops_it(client, conn, task, at):
    page = client.get("/today").text
    assert '<button name="action" value="clock" data-key="c"><kbd>c</kbd> start the clock' in page
    assert 'class="clock"' not in page and 'class="timed"' not in page

    at("09:00")
    assert clock_key(client, task).headers["location"] == "/today"
    at("09:42")
    page = client.get("/today").text
    since = 'On the clock since 09:00, <span id="elapsed" data-seconds="2520">42m</span>'
    assert since in page and '<button id="stop">' in page
    assert '<span class="running">on the clock</span>' in page
    assert "<kbd>c</kbd> stop the clock" in page and '<span class="timed">42m</span>' in page
    assert 'role="status"' not in page  # starting needs no message
    # The clock shows on every page, with the control that stops it.
    for other in ("/comb", "/later", "/closed", "/time", f"/tasks/{task}/edit"):
        assert f'action="/tasks/{task}/act" aria-label="The clock"' in client.get(other).text

    at("10:05")
    clock_key(client, task, "comb")
    page = client.get("/today").text
    assert "The clock stopped after 1h 05m." in page and 'class="clock"' not in page
    assert '<span class="timed">1h 05m</span>' in page and "on the clock" not in page


def test_a_slip_of_the_key_is_undone_by_pressing_it_again(client, conn, task, at):
    at("09:00:00")
    clock_key(client, task)
    at("09:00:20")
    clock_key(client, task)
    page = client.get("/today").text
    assert "Under a minute on the clock, so nothing was kept." in page and stored(conn) == []


@pytest.mark.parametrize(("action", "said"), [("done", "Undid: done."), ("drop", "Undid: drop.")])
def test_d_and_x_stop_the_clock_and_say_so(client, conn, task, at, action, said):
    at("09:00")
    clock_key(client, task)
    at("09:30")
    client.post(f"/tasks/{task}/act", {"action": action, "next": "today"})
    page = client.get("/today").text
    assert "The clock stopped after 30m." in page and spans.running(conn) is None
    client.post("/undo", {"next": "today"})
    page = client.get("/today").text
    assert said in page and spans.running(conn) is None  # reopened, and the clock stays stopped
    assert '<span class="timed">30m</span>' in page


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
    assert "Undid: create. The clock stopped after 10m." in page and 'class="clock"' not in page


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
    assert client.post(f"/tasks/{task}/act", {"action": "clock"}, headers=elsewhere).status == 403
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
    listed = run("time", "list", home=home).out.splitlines()
    assert listed[0] == "This week: 1h 15m (work 45m, personal 30m)"
    assert listed[1] == "  Mon 2026-12-21  1h 15m"
    assert listed[2] == f"    {task[:8]}  work          45m  Draft the proposal {MARK}"
    assert listed[3].startswith(f"    {other[:8]}  personal      30m  ")
    assert f"Draft the proposal {MARK}  [timed 45m]" in run("tasks", "list", home=home).out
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

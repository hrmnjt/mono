"""Acceptance test 4: every open task is in exactly one list."""

import random
import sqlite3
from datetime import date, timedelta

import pytest

from mono.core import clock, db
from mono.tasks import store
from tests.conftest import TODAY

CLI = "user:cli"


@pytest.fixture
def conn(home):
    with db.session(home) as conn:
        yield conn


def make(conn, text="A task", area="work", status="open", **given) -> str:
    """Put a task straight into a given state, through the one write function."""
    task_id = store.new_id()
    closed = {"closed_on": TODAY} if status in ("done", "dropped") else {}
    new = store.fields(text, area, status=status, **closed, **given)
    store.write(conn, [(task_id, "create", new)], CLI)
    return task_id


def spec_lists(task: store.Task, today: date) -> list[str]:
    """The table in section 5.2 of the spec, written out independently of the code."""
    found = []
    if (task.do_on is not None and task.do_on < today) or (task.do_on is None and not task.parked):
        found.append("comb")
    if task.do_on == today:
        found.append("today")
    if task.do_on is not None and task.do_on > today:
        found.append("later")
    if task.parked:
        found.append("someday")
    return found


@pytest.mark.parametrize("seed", range(20))
def test_every_open_task_is_in_exactly_one_list(conn, seed):
    rng = random.Random(seed)
    for n in range(60):
        parked = rng.random() < 0.2
        do_on = None
        if not parked and rng.random() < 0.7:
            do_on = TODAY + timedelta(days=rng.randint(-400, 400) if rng.random() < 0.8 else 0)
        make(conn, f"Task {n}", rng.choice(store.AREAS), do_on=do_on, parked=parked,
             status=rng.choice(["open", "open", "open", "done", "dropped"]))  # fmt: skip
    everything = [store.Task.from_row(r) for r in conn.execute("SELECT * FROM tasks")]
    still_open = {task.id for task in everything if task.status == "open"}
    for today in [TODAY + timedelta(days=rng.randint(-500, 500)) for _ in range(25)] + [TODAY]:
        for task in everything:
            assert spec_lists(task, today) == [store.which_list(task, today)]
        found = store.lists(conn, today)
        ids = [task.id for name in store.LISTS for task in found[name]]
        assert len(ids) == len(set(ids)), "a task is in two lists"
        assert set(ids) == still_open, "an open task is in no list, or a closed one is in one"
        for name in store.LISTS:
            assert all(store.which_list(task, today) == name for task in found[name])


def test_a_parked_task_cannot_also_have_a_day(conn):
    with pytest.raises(sqlite3.IntegrityError):
        make(conn, parked=True, do_on=TODAY)
    task_id = make(conn, do_on=TODAY)
    store.act(conn, task_id, "park", CLI)
    assert store.get(conn, task_id).do_on is None
    store.act(conn, task_id, "tomorrow", CLI)
    assert store.get(conn, task_id).parked is False


def test_a_task_left_undone_falls_back_into_the_comb_next_morning(conn, monkeypatch):
    task_id = store.add(conn, "Call the bank", "personal", CLI)
    assert [t.id for t in store.lists(conn, clock.today())["today"]] == [task_id]
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=1))
    found = store.lists(conn, clock.today())
    assert [t.id for t in found["comb"]] == [task_id]
    assert found["today"] == []


def test_the_comb_is_ordered_by_deadline_then_oldest_day_then_undated(conn):
    day = lambda n: TODAY + timedelta(days=n)  # noqa: E731
    make(conn, "undated")
    make(conn, "old", do_on=day(-30))
    make(conn, "older", do_on=day(-90))
    make(conn, "undated with a late deadline", deadline=day(40))
    make(conn, "recent with a soon deadline", do_on=day(-1), deadline=day(2))
    make(conn, "old with a past deadline", do_on=day(-50), deadline=day(-3))
    assert [task.text for task in store.lists(conn, TODAY)["comb"]] == [
        "old with a past deadline",
        "recent with a soon deadline",
        "undated with a late deadline",
        "older",
        "old",
        "undated",
    ]


def test_today_is_grouped_by_area_and_later_runs_by_day(conn):
    make(conn, "p", "personal", do_on=TODAY)
    make(conn, "w", "work", do_on=TODAY)
    make(conn, "far", do_on=TODAY + timedelta(days=30))
    make(conn, "near", do_on=TODAY + timedelta(days=2))
    found = store.lists(conn, TODAY)
    assert [task.text for task in found["today"]] == ["w", "p"]
    assert [task.text for task in found["later"]] == ["near", "far"]


def test_the_area_switch_filters_every_list(conn):
    make(conn, "w", "work")
    make(conn, "p", "personal", do_on=TODAY)
    make(conn, "closed p", "personal", status="done")
    assert [t.text for t in store.lists(conn, TODAY, "work")["comb"]] == ["w"]
    assert store.lists(conn, TODAY, "work")["today"] == []
    assert [t.text for t in store.lists(conn, TODAY, "personal")["today"]] == ["p"]
    assert store.closed(conn, TODAY, "work") == []
    assert [t.text for t in store.closed(conn, TODAY, "personal")] == ["closed p"]


@pytest.mark.parametrize(
    ("days_away", "shown"), [(-10, -10), (0, 0), (7, 7), (8, None), (300, None)]
)
def test_a_deadline_that_is_past_or_within_a_week_says_so(conn, days_away, shown):
    task_id = make(conn, deadline=TODAY + timedelta(days=days_away))
    [row] = store.rows(conn, [store.get(conn, task_id)], TODAY)
    assert row.deadline_in == shown


def test_a_row_counts_days_and_moves_from_the_change_log(conn):
    task_id = make(conn, do_on=TODAY - timedelta(days=12))
    row = lambda: store.rows(conn, [store.get(conn, task_id)], TODAY)[0]  # noqa: E731
    assert (row().days, row().moved) == (12, 0)
    store.act(conn, task_id, "week", CLI)
    store.act(conn, task_id, "tomorrow", CLI)
    store.act(conn, task_id, "park", CLI)
    assert (row().days, row().moved) == (None, 3)
    store.undo(conn, CLI)
    assert (row().days, row().moved) == (-1, 2)
    store.edit(conn, task_id, CLI, text="Edited", area="work", deadline=None)
    store.act(conn, task_id, "tomorrow", CLI)  # already tomorrow: nothing moves
    assert row().moved == 2


def test_recently_closed_covers_fourteen_days(conn, monkeypatch):
    task_id = store.add(conn, "Send the invoice", "work", CLI)
    store.act(conn, task_id, "done", CLI)
    dropped = store.add(conn, "Learn the cello", "personal", CLI)
    store.act(conn, dropped, "drop", CLI)
    assert [t.status for t in store.closed(conn, TODAY)] == ["dropped", "done"]
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=14))
    assert len(store.closed(conn, clock.today())) == 2
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=15))
    assert store.closed(conn, clock.today()) == []


def test_postponing_never_moves_a_deadline(conn):
    deadline = TODAY + timedelta(days=3)
    task_id = make(conn, do_on=TODAY - timedelta(days=2), deadline=deadline)
    for action in ("today", "tomorrow", "week", "month", "park"):
        store.act(conn, task_id, action, CLI)
        assert store.get(conn, task_id).deadline == deadline


@pytest.mark.parametrize(
    ("start", "expected"),
    [("2026-12-21", "2027-01-21"), ("2027-01-31", "2027-02-28"), ("2028-01-30", "2028-02-29"),
     ("2026-03-31", "2026-04-30")],
)  # fmt: skip
def test_in_a_month_lands_on_the_same_day_or_the_months_last(start, expected):
    assert store.month_later(date.fromisoformat(start)) == date.fromisoformat(expected)

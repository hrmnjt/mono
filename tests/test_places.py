"""Two places (Today & Maybe), 1 deadline, Golden Tickets, ageing, drift, steps, and settings."""

import random
from datetime import date, timedelta

import pytest

from mono.core import clock
from mono.core.safe import SafeError
from mono.tasks import line as lines
from mono.tasks import settings as cfg
from mono.tasks import store
from tests.conftest import TODAY

CLI = "user:cli"


def make(conn, text="A task", status="open", **given) -> str:
    """Put a task straight into a given state, through store.write."""
    task_id = store.new_id()
    closed = {"closed_on": TODAY} if status in ("done", "dropped") else {}
    new = store.fields(text, status=status, **(closed | given))
    store.write(conn, [(task_id, "create", new)], CLI)
    return task_id


# --- two places (Today & Maybe) and arriving deadlines -------------------------------


def test_every_open_task_is_in_exactly_one_place(conn):
    rng = random.Random(12)
    for n in range(60):
        in_today = rng.random() < 0.3
        deadline = TODAY + timedelta(days=rng.randint(-10, 40)) if rng.random() < 0.5 else None
        make(
            conn,
            f"Task {n}",
            in_today=in_today,
            deadline=deadline,
            golden=rng.random() < 0.15,
            status=rng.choice(["open", "open", "open", "done", "dropped"]),
        )
    all_t = store.all_tasks(conn)
    still_open = {t.id for t in all_t if t.status == "open"}
    found = store.places(conn, TODAY)
    placed = [t.id for name in store.PLACES for t in found[name]]
    assert len(placed) == len(set(placed))
    assert set(placed) == still_open


def test_new_tasks_land_in_maybe_and_arriving_deadlines_enter_today_automatically(conn):
    # Plain new task lands in Maybe.
    plain = store.add(conn, "Learn to sail", CLI)
    assert store.place_of(store.get(conn, plain), TODAY) == "maybe"

    # Explicit Today task sits in Today.
    planned = store.add(conn, "Call the dentist", CLI, in_today=True)
    assert store.place_of(store.get(conn, planned), TODAY) == "today"

    # Future deadline sits in Maybe until its day arrives, then enters Today automatically.
    fri = store.add(conn, "Submit report", CLI, deadline=date(2026, 12, 25))
    assert store.place_of(store.get(conn, fri), date(2026, 12, 21)) == "maybe"
    assert store.place_of(store.get(conn, fri), date(2026, 12, 25)) == "today"
    assert store.place_of(store.get(conn, fri), date(2026, 12, 26)) == "today"

    # Sending a future-dated Today task back to Maybe preserves its deadline.
    store.act(conn, fri, "today", CLI)
    assert store.place_of(store.get(conn, fri), TODAY) == "today"
    store.act(conn, fri, "maybe", CLI)
    back = store.get(conn, fri)
    assert (back.in_today, back.deadline) == (False, date(2026, 12, 25))
    assert store.place_of(back, TODAY) == "maybe"


# --- ageing, seen_days, drift, and undo after drift ----------------------------------


def test_ageing_counts_only_days_mono_was_opened_and_never_counts_twice(conn):
    t = store.add(conn, "Call the dentist", CLI, in_today=True)
    # Open mono 5 times on TODAY (reloads / multiple tabs): still 1 seen day, age 0.
    for _ in range(5):
        store.open_day(conn, TODAY)
    assert store.seen_days(conn) == (TODAY,)
    assert store.age(store.get(conn, t), TODAY, store.seen_days(conn)) == 0

    # A 14-day holiday away from mono ages nothing until opened.
    day_back = TODAY + timedelta(days=14)
    store.open_day(conn, day_back)
    assert store.seen_days(conn) == (TODAY, day_back)
    assert store.age(store.get(conn, t), day_back, store.seen_days(conn)) == 1
    assert store.get(conn, t).in_today is True


def test_task_drifts_to_maybe_after_life_seen_days_unless_deadline_arrived_or_touched(
    conn, monkeypatch
):
    plain = store.add(conn, "Sort the photos", CLI, in_today=True)
    arrived = store.add(conn, "Renew passport", CLI, deadline=TODAY)
    future_dl = store.add(
        conn, "Start tax prep", CLI, in_today=True, deadline=TODAY + timedelta(days=30)
    )
    touched = store.add(conn, "Clean desk", CLI, in_today=True)

    store.open_day(conn, TODAY)
    for k in range(1, 7):
        day = TODAY + timedelta(days=k)
        monkeypatch.setattr(clock, "today", lambda d=day: d)
        if k == 4:
            # Pressing `t` ("still today") refreshes `touched`.
            store.act(conn, touched, "today", CLI)
        drifted = store.open_day(conn, day)
        assert drifted == []

    # After 6 seen days since TODAY, plain is aged 6 and still in Today.
    assert store.age(store.get(conn, plain), TODAY + timedelta(days=6), store.seen_days(conn)) == 6
    assert store.get(conn, plain).in_today is True

    # On the 7th seen day: plain and future_dl drift to Maybe (future_dl keeps its deadline!);
    # arrived deadline stays in Today; touched (aged 3) stays in Today.
    day7 = TODAY + timedelta(days=7)
    monkeypatch.setattr(clock, "today", lambda: day7)
    drifted = store.open_day(conn, day7)
    assert set(drifted) == {plain, future_dl}
    p = store.get(conn, plain)
    assert (p.in_today, p.left_on) == (False, day7)
    fd = store.get(conn, future_dl)
    assert (fd.in_today, fd.deadline, fd.left_on) == (False, TODAY + timedelta(days=30), day7)
    assert store.place_of(store.get(conn, arrived), day7) == "today"
    assert store.get(conn, touched).in_today is True
    assert store.replay(conn) == store.snapshot(conn)


def test_undo_skips_automatic_drift_and_undoes_owners_last_action(conn, monkeypatch):
    drifter = store.add(conn, "Old task", CLI, in_today=True)
    mine = store.add(conn, "My recent task", CLI, in_today=True)
    store.open_day(conn, TODAY)

    # User completes `mine` on day 6.
    for k in range(1, 7):
        d = TODAY + timedelta(days=k)
        monkeypatch.setattr(clock, "today", lambda d=d: d)
        store.open_day(conn, d)
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=6))
    store.act(conn, mine, "done", CLI)

    # On day 7, `drifter` drifts to Maybe automatically.
    day7 = TODAY + timedelta(days=7)
    monkeypatch.setattr(clock, "today", lambda: day7)
    assert store.open_day(conn, day7) == [drifter]
    assert store.get(conn, drifter).in_today is False

    # Pressing `u` undoes completing `mine` — NOT `drifter`'s automatic move!
    undone = store.undo(conn, CLI)
    assert undone == ("done", 1, mine)
    assert store.get(conn, mine).status == "open"
    assert store.get(conn, drifter).in_today is False

    # And `drifter`'s move is in the log and reversed easily with `t` (today).
    store.act(conn, drifter, "today", CLI)
    brought = store.get(conn, drifter)
    assert (brought.in_today, brought.left_on, brought.touched_on) == (True, None, day7)
    assert store.replay(conn) == store.snapshot(conn)


# --- short running numbers, steps, and Golden Tickets --------------------------------


def test_short_numbers_are_running_and_never_reused(conn):
    a = store.add(conn, "First", CLI)
    b = store.add(conn, "Second", CLI)
    assert (store.get(conn, a).num, store.get(conn, b).num) == (1, 2)
    store.undo(conn, CLI)  # `b` becomes void
    assert store.get(conn, b).status == "void"
    c = store.add(conn, "Third", CLI)
    assert store.get(conn, c).num == 3  # 2 is never reused
    assert store.find(conn, "3").id == c
    assert store.find(conn, "#1").id == a
    with pytest.raises(store.NoSuchTask):
        store.find(conn, "2")


def test_steps_tick_edit_remove_and_keep_task_fresh(conn, monkeypatch):
    t = store.add(conn, "Ship release", CLI, in_today=True)
    s1 = store.add_step(conn, t, "Write changelog", CLI)
    s2 = store.add_step(conn, t, "Tag version", CLI)
    assert [(s.text, s.done) for s in store.get(conn, t).steps] == [
        ("Write changelog", False),
        ("Tag version", False),
    ]

    later = TODAY + timedelta(days=3)
    monkeypatch.setattr(clock, "today", lambda: later)
    assert store.toggle_step(conn, t, s1, CLI) is True
    assert store.get(conn, t).touched_on == later  # ticking a step refreshes the task

    assert store.edit_step(conn, t, s2, "Tag v1.0", CLI) == "saved"
    assert store.edit_step(conn, t, s1, "   ", CLI) == "removed"
    assert [(s.text, s.done) for s in store.get(conn, t).steps] == [("Tag v1.0", False)]

    store.undo(conn, CLI)  # brings back the removed step
    assert len(store.get(conn, t).steps) == 2
    assert store.replay(conn) == store.snapshot(conn)


def test_golden_tickets_float_to_top_allow_multiple_and_toggle_cleanly(conn):
    t1 = store.add(conn, "Today plain", CLI, in_today=True)
    t2 = store.add(conn, "Today gold 1", CLI, in_today=True)
    t3 = store.add(conn, "Today gold 2", CLI, in_today=True)
    m1 = store.add(conn, "Maybe plain", CLI)
    m2 = store.add(conn, "Maybe gold", CLI)

    store.act(conn, t2, "golden", CLI)
    store.act(conn, t3, "golden", CLI)
    store.act(conn, m2, "golden", CLI)

    # Multiple Golden Tickets coexist and float to the top of both Today and Maybe.
    assert (store.get(conn, t2).golden, store.get(conn, t3).golden) == (True, True)
    assert store.get(conn, m2).golden is True and store.get(conn, m2).in_today is False
    placed = store.places(conn, TODAY)
    assert [t.id for t in placed["today"]] == [t2, t3, t1]
    assert [t.id for t in placed["maybe"]] == [m2, m1]

    # Filtering by `*` or `golden` finds only Golden Tickets.
    only_gold = store.places(conn, TODAY, "*")
    assert [t.id for t in only_gold["today"]] == [t2, t3]
    assert [t.id for t in only_gold["maybe"]] == [m2]

    # Toggling again removes the Golden Ticket, and undo brings it back.
    store.act(conn, t2, "golden", CLI)
    assert store.get(conn, t2).golden is False
    store.undo(conn, CLI)
    assert store.get(conn, t2).golden is True
    assert store.replay(conn) == store.snapshot(conn)


# --- one-line parser & round trip ----------------------------------------------------


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("today", date(2026, 12, 21)),
        ("tomorrow", date(2026, 12, 22)),
        ("+3", date(2026, 12, 24)),
        ("2w", date(2027, 1, 4)),
        ("1m", date(2027, 1, 21)),
        ("fri", date(2026, 12, 25)),
        ("monday", date(2026, 12, 28)),  # weekday is next one, never today
        ("eom", date(2026, 12, 31)),
        ("weekend", date(2026, 12, 26)),
        ("next week", date(2026, 12, 28)),
        ("12 jan", date(2027, 1, 12)),
        ("mar", date(2027, 3, 1)),
        ("2027-02-14", date(2027, 2, 14)),
        ("20270214", date(2027, 2, 14)),
        ("20270230", None),
    ],
)
def test_read_day_understands_natural_dates(words, expected):
    assert lines.read_day(words, TODAY) == expected


def test_read_line_and_write_line_round_trip():
    compact = lines.read_line("Book flights >20270315 #travel", TODAY)
    assert (compact.text, compact.deadline, compact.tags, compact.in_today) == (
        "Book flights",
        date(2027, 3, 15),
        ("travel",),
        False,
    )

    parsed = lines.read_line("Renew the passport >today >12 mar #personal #travel issue #42", TODAY)
    assert parsed.text == "Renew the passport issue #42"
    assert parsed.in_today is True
    assert parsed.deadline == date(2027, 3, 12)
    assert parsed.tags == ("personal", "travel")

    formatted = lines.write_line(
        parsed.text, parsed.in_today, parsed.deadline, None, parsed.tags, TODAY
    )
    reparsed = lines.read_line(formatted, TODAY)
    assert (reparsed.text, reparsed.in_today, reparsed.deadline, reparsed.tags) == (
        parsed.text,
        parsed.in_today,
        parsed.deadline,
        parsed.tags,
    )


def test_add_line_handles_maybe_today_deadline_step_and_already_done(conn):
    kind, tid, text = store.add_line(conn, "Book flights >fri #work", CLI)
    assert (kind, text) == ("task", "Book flights")
    t = store.get(conn, tid)
    assert (t.in_today, t.deadline, t.tags) == (False, date(2026, 12, 25), ("work",))

    _, tid_today, _ = store.add_line(conn, "Call dentist >today", CLI)
    assert store.get(conn, tid_today).in_today is True

    kind2, tid2, st = store.add_line(conn, "- Check baggage allowance", CLI, context_task_id=tid)
    assert (kind2, tid2, st) == ("step", tid, "Check baggage allowance")
    assert len(store.get(conn, tid).steps) == 1

    kind3, tid3, done_text = store.add_line(conn, "x Posted stand-up notes #work", CLI)
    assert (kind3, done_text) == ("done", "Posted stand-up notes")
    done_task = store.get(conn, tid3)
    assert (done_task.status, done_task.closed_on, done_task.tags) == ("done", TODAY, ("work",))


def test_settings_persist_and_reset(conn):
    assert cfg.values(conn)["life"] == 7
    assert cfg.values(conn)["full"] == 5

    cfg.set_value(conn, "life", 14)
    cfg.set_value(conn, "full", 999)  # snaps to highest stop (10)
    cfg.set_value(conn, "palette", 1)
    assert cfg.values(conn)["life"] == 14
    assert cfg.values(conn)["full"] == 10
    assert cfg.palette_attr(conn) == "gruvbox"

    cfg.reset_defaults(conn)
    assert cfg.values(conn)["life"] == 7
    assert cfg.values(conn)["full"] == 5
    assert cfg.palette_attr(conn) == "nord"
    with pytest.raises(SafeError):
        store.add_line(conn, "   ", CLI)

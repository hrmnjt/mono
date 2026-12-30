"""Three places, Saturday week rollover, ageing, drift, steps, one-line parser, and settings."""

import random
import sqlite3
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


# --- three places & Saturday rollover ------------------------------------------------


def test_every_open_task_is_in_exactly_one_place(conn):
    rng = random.Random(12)
    for n in range(60):
        parked = rng.random() < 0.2
        do_on = None
        if not parked and rng.random() < 0.75:
            do_on = TODAY + timedelta(days=rng.randint(-40, 40))
        make(
            conn,
            f"Task {n}",
            do_on=do_on,
            parked=parked,
            status=rng.choice(["open", "open", "open", "done", "dropped"]),
        )
    all_t = store.all_tasks(conn)
    still_open = {t.id for t in all_t if t.status == "open"}
    found = store.places(conn, TODAY)
    placed = [t.id for name in store.PLACES for t in found[name]]
    assert len(placed) == len(set(placed))
    assert set(placed) == still_open


def test_the_week_turns_over_on_saturday(conn):
    # TODAY is Monday 2026-12-21. With default week_starts = Saturday (6):
    # this week runs Saturday 19 Dec .. Friday 25 Dec.
    # Friday 25 Dec -> Later this week; Saturday 26 Dec -> Maybe until Saturday arrives.
    fri = make(conn, "Friday task", do_on=date(2026, 12, 25))
    sat = make(conn, "Saturday task", do_on=date(2026, 12, 26))
    next_fri = make(conn, "Next Friday task", do_on=date(2027, 1, 1))
    next_sat = make(conn, "Next Saturday task", do_on=date(2027, 1, 2))

    # On Monday 21 Dec:
    assert store.week_end(date(2026, 12, 21), 6) == date(2026, 12, 25)
    p = store.places(conn, date(2026, 12, 21))
    assert [t.id for t in p["week"]] == [fri]
    assert [t.id for t in p["maybe"]] == [sat, next_fri, next_sat]

    # On Friday 25 Dec: Friday is Today, Saturday is still Maybe.
    assert store.week_end(date(2026, 12, 25), 6) == date(2026, 12, 25)
    p_fri = store.places(conn, date(2026, 12, 25))
    assert [t.id for t in p_fri["today"]] == [fri]
    assert p_fri["week"] == []
    assert [t.id for t in p_fri["maybe"]] == [sat, next_fri, next_sat]

    # On Saturday 26 Dec: week turns over! Saturday is Today, Next Friday rolls into week.
    assert store.week_end(date(2026, 12, 26), 6) == date(2027, 1, 1)
    p_sat = store.places(conn, date(2026, 12, 26))
    assert {t.id for t in p_sat["today"]} == {fri, sat}
    assert [t.id for t in p_sat["week"]] == [next_fri]
    assert [t.id for t in p_sat["maybe"]] == [next_sat]


def test_changing_week_starts_setting_changes_where_tasks_sit(conn):
    sat = make(conn, "Saturday task", do_on=date(2026, 12, 26))
    # Default Saturday start: Dec 26 is past Friday Dec 25 -> Maybe.
    assert store.place_of(store.get(conn, sat), TODAY, cfg.values(conn)["week_starts"]) == "maybe"
    # Switch week start to Monday (1): week ends Sunday Dec 27 -> Dec 26 is Later this week.
    cfg.set_value(conn, "week_starts", 1)
    assert store.place_of(store.get(conn, sat), TODAY, cfg.values(conn)["week_starts"]) == "week"


# --- ageing, seen_days, drift, and undo after drift ----------------------------------


def test_ageing_counts_only_days_mono_was_opened_and_never_counts_twice(conn):
    t = store.add(conn, "Call the dentist", CLI, do_on=TODAY)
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
    assert store.get(conn, t).parked is False


def test_task_drifts_to_maybe_after_life_seen_days_unless_hard_date_or_touched(conn, monkeypatch):
    plain = store.add(conn, "Sort the photos", CLI, do_on=TODAY)
    hard = store.add(conn, "Renew passport", CLI, do_on=TODAY, deadline=TODAY + timedelta(days=20))
    touched = store.add(conn, "Clean desk", CLI, do_on=TODAY)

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
    assert not store.get(conn, plain).parked

    # On the 7th seen day: plain drifts to Maybe; hard stays; touched (aged 3) stays.
    day7 = TODAY + timedelta(days=7)
    monkeypatch.setattr(clock, "today", lambda: day7)
    drifted = store.open_day(conn, day7)
    assert drifted == [plain]
    p = store.get(conn, plain)
    assert (p.parked, p.do_on, p.parked_by, p.parked_on) == (True, None, "itself", day7)
    assert not store.get(conn, hard).parked
    assert not store.get(conn, touched).parked
    assert store.replay(conn) == store.snapshot(conn)


def test_undo_skips_automatic_drift_and_undoes_owners_last_action(conn, monkeypatch):
    drifter = store.add(conn, "Old task", CLI, do_on=TODAY)
    mine = store.add(conn, "My recent task", CLI, do_on=TODAY)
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
    assert store.get(conn, drifter).parked is True

    # Pressing `u` undoes completing `mine` — NOT `drifter`'s automatic move!
    undone = store.undo(conn, CLI)
    assert undone == ("done", 1, mine)
    assert store.get(conn, mine).status == "open"
    assert store.get(conn, drifter).parked is True

    # And `drifter`'s move is in the log and reversed easily with `t` (today).
    store.act(conn, drifter, "today", CLI)
    brought = store.get(conn, drifter)
    assert (brought.parked, brought.do_on, brought.touched_on) == (False, day7, day7)
    assert store.replay(conn) == store.snapshot(conn)


# --- short running numbers, steps, and "Now" pin -------------------------------------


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
    t = store.add(conn, "Ship release", CLI, do_on=TODAY)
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


def test_pinning_now_keeps_at_most_one_pinned_task_and_undoes_cleanly(conn):
    a = store.add(conn, "Alpha", CLI)
    b = store.add(conn, "Beta", CLI)
    store.act(conn, a, "now", CLI)
    assert store.get(conn, a).pinned is True
    store.act(conn, b, "now", CLI)
    assert (store.get(conn, a).pinned, store.get(conn, b).pinned) == (False, True)

    store.undo(conn, CLI)
    assert (store.get(conn, a).pinned, store.get(conn, b).pinned) == (True, False)
    store.redo(conn, CLI)
    assert (store.get(conn, a).pinned, store.get(conn, b).pinned) == (False, True)
    assert store.replay(conn) == store.snapshot(conn)


def test_a_parked_task_cannot_also_have_a_day(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO tasks (id, num, text, status, do_on, parked) "
            "VALUES ('x', 1, 'T', 'open', '2026-12-21', 1)"
        )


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
    compact = lines.read_line("Book flights >20270315 !20270320 #travel", TODAY)
    assert (compact.text, compact.day, compact.deadline, compact.tags) == (
        "Book flights",
        date(2027, 3, 15),
        date(2027, 3, 20),
        ("travel",),
    )

    parsed = lines.read_line("Renew the passport >fri !12 mar #personal #travel issue #42", TODAY)
    assert parsed.text == "Renew the passport issue #42"
    assert parsed.day == date(2026, 12, 25)
    assert parsed.deadline == date(2027, 3, 12)
    assert parsed.tags == ("personal", "travel")
    assert not parsed.maybe

    formatted = lines.write_line(
        parsed.text, parsed.day, False, parsed.deadline, None, parsed.tags, TODAY
    )
    reparsed = lines.read_line(formatted, TODAY)
    assert (reparsed.text, reparsed.day, reparsed.deadline, reparsed.tags) == (
        parsed.text,
        parsed.day,
        parsed.deadline,
        parsed.tags,
    )


def test_add_line_handles_task_step_and_already_done(conn):
    kind, tid, text = store.add_line(conn, "Book flights >fri #work", CLI)
    assert (kind, text) == ("task", "Book flights")
    t = store.get(conn, tid)
    assert (t.do_on, t.tags) == (date(2026, 12, 25), ("work",))

    kind2, tid2, st = store.add_line(conn, "- Check baggage allowance", CLI, context_task_id=tid)
    assert (kind2, tid2, st) == ("step", tid, "Check baggage allowance")
    assert len(store.get(conn, tid).steps) == 1

    kind3, tid3, done_text = store.add_line(conn, "x Posted stand-up notes #work", CLI)
    assert (kind3, done_text) == ("done", "Posted stand-up notes")
    done_task = store.get(conn, tid3)
    assert (done_task.status, done_task.closed_on, done_task.tags) == ("done", TODAY, ("work",))


def test_settings_persist_and_reset(conn):
    assert cfg.values(conn)["life"] == 7

    cfg.set_value(conn, "life", 14)
    cfg.set_value(conn, "full", 999)  # clamped to max 60
    cfg.set_value(conn, "palette", 1)
    assert cfg.values(conn)["life"] == 14
    assert cfg.values(conn)["full"] == 60
    assert cfg.palette_attr(conn) == "gruvbox"

    cfg.reset_defaults(conn)
    assert cfg.values(conn)["life"] == 7
    assert cfg.palette_attr(conn) == "nord"
    with pytest.raises(SafeError):
        store.add_line(conn, "   ", CLI)

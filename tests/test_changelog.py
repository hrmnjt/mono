"""Acceptance test 5: the change log. Undo returns to the start; any past state can be rebuilt."""

import json
import random
import sqlite3
from datetime import timedelta

import pytest

from mono.core import db
from mono.core.safe import SafeError
from mono.tasks import store
from tests.conftest import TODAY
from tests.test_lists import make

CLI = "user:cli"
MOVES = ("today", "tomorrow", "week", "month", "park", "pick")


def last_seq(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(seq), 0) FROM changes").fetchone()[0]


def random_action(conn, rng: random.Random) -> bool:
    """Do one thing a person might do. True when it changed something."""
    before = last_seq(conn)
    tasks = [store.Task.from_row(r) for r in conn.execute("SELECT * FROM tasks")]
    still_open = [task for task in tasks if task.status == "open"]
    closed = [task for task in tasks if task.status in ("done", "dropped")]
    roll = rng.random()
    if roll < 0.15 or not still_open:
        on = TODAY + timedelta(days=rng.randint(0, 40)) if rng.random() < 0.5 else None
        store.add(conn, f"Task {rng.randint(0, 10**6)}", rng.choice(store.AREAS), CLI, on)
    elif roll < 0.60:
        action = rng.choice(MOVES)
        on = TODAY + timedelta(days=rng.randint(0, 90)) if action == "pick" else None
        store.act(conn, rng.choice(still_open).id, action, CLI, on)
    elif roll < 0.75:
        store.act(conn, rng.choice(still_open).id, rng.choice(["done", "drop"]), CLI)
    elif roll < 0.85 and closed:
        store.act(conn, rng.choice(closed).id, "reopen", CLI)
    else:
        deadline = TODAY + timedelta(days=rng.randint(-5, 60)) if rng.random() < 0.3 else None
        store.edit(conn, rng.choice(still_open).id, CLI, text=f"Edited {rng.random()}",
                   area=rng.choice(store.AREAS), deadline=deadline)  # fmt: skip
    return last_seq(conn) > before


@pytest.mark.parametrize("seed", range(25))
def test_undoing_everything_returns_the_start_and_every_past_state_can_be_rebuilt(conn, seed):
    rng = random.Random(seed)
    for n in range(5):  # the starting state: some tasks that were already there
        make(conn, f"Start {n}", do_on=TODAY - timedelta(days=n), parked=False)
    start = store.snapshot(conn)
    moments = [(last_seq(conn), start)]
    undoable = 0
    for _ in range(120):
        if undoable and rng.random() < 0.2:
            assert store.undo(conn, CLI) is not None
            undoable -= 1
        elif random_action(conn, rng):
            undoable += 1
        moments.append((last_seq(conn), store.snapshot(conn)))

    # The state at each past moment, from the log alone.
    for seq, state in moments:
        assert store.replay(conn, seq) == state
    assert store.replay(conn) == store.snapshot(conn)

    # Undo them all.
    for _ in range(undoable):
        assert store.undo(conn, CLI) is not None
    end = store.snapshot(conn)
    assert {task_id: end[task_id] for task_id in start} == start
    assert all(end[task_id]["status"] == "void" for task_id in end if task_id not in start)
    assert store.replay(conn) == end


def test_undo_reverses_the_latest_group_not_yet_undone_as_a_new_group(conn):
    a = store.add(conn, "First", "work", CLI)
    b = store.add(conn, "Second", "work", CLI)
    store.act(conn, a, "week", CLI)
    store.act(conn, b, "done", CLI)
    rows_before = last_seq(conn)

    assert store.undo(conn, CLI)[:2] == ("done", 1)
    assert store.get(conn, b).status == "open"
    assert store.undo(conn, CLI)[:2] == ("move", 1)  # not the undo itself: no redo ping-pong
    assert store.get(conn, a).do_on == TODAY
    store.act(conn, a, "park", CLI)
    assert store.undo(conn, CLI)[:2] == ("park", 1)
    assert store.undo(conn, CLI)[:2] == ("create", 1)
    assert store.get(conn, b).status == "void"
    assert store.undo(conn, CLI)[:2] == ("create", 1)
    assert store.undo(conn, CLI) is None

    log = conn.execute("SELECT kind, undoes, grp FROM changes ORDER BY seq").fetchall()
    assert [row["kind"] for row in log[:rows_before]] == ["create", "create", "move", "done"]
    assert all(row["undoes"] is None for row in log if row["kind"] != "undo")
    undone = [row["undoes"] for row in log if row["kind"] == "undo"]
    assert len(undone) == len(set(undone)) == 5, "each group is undone once, in a group of its own"


# --- redo: taking an undo back -----------------------------------------------------------


def test_redo_takes_back_the_latest_undo_and_undo_can_take_it_back_again(conn):
    a = store.add(conn, "First", "work", CLI)
    assert store.redoable(conn) is None and store.redo(conn, CLI) is None
    store.act(conn, a, "done", CLI)
    closed = store.snapshot(conn)
    assert store.undo(conn, CLI) == ("done", 1, a)
    opened = store.snapshot(conn)
    assert store.redo(conn, CLI) == ("done", 1, a)  # the decision that is back
    assert store.snapshot(conn) == closed and store.redo(conn, CLI) is None
    assert store.undo(conn, CLI) == ("done", 1, a)  # the same decision, undone a second time
    assert store.snapshot(conn) == opened
    assert store.redo(conn, CLI) == ("done", 1, a)
    assert store.snapshot(conn) == closed == store.replay(conn)

    log = conn.execute("SELECT kind, grp, undoes FROM changes ORDER BY seq").fetchall()
    assert [row["kind"] for row in log] == ["create", "done", "undo", "redo", "undo", "redo"]
    done, first_undo, first_redo, second_undo, second_redo = (row["grp"] for row in log[1:])
    # A redo is the undo of an undo, in a group of its own. Nothing is rewritten.
    assert [row["undoes"] for row in log] == [None, None, done, first_undo, done, second_undo]
    assert len({done, first_undo, first_redo, second_undo, second_redo}) == 5


def test_redo_goes_as_deep_as_the_undos_did_and_in_the_opposite_order(conn):
    a = store.add(conn, "First", "work", CLI)
    states = [store.snapshot(conn)]
    for action in ("week", "park", "done"):
        store.act(conn, a, action, CLI)
        states.append(store.snapshot(conn))
    for expected in (("done", 2), ("park", 1), ("move", 0)):
        assert store.undo(conn, CLI)[0] == expected[0]
        assert store.snapshot(conn) == states[expected[1]]
    for expected in (("move", 1), ("park", 2), ("done", 3)):
        assert store.redo(conn, CLI)[0] == expected[0]
        assert store.snapshot(conn) == states[expected[1]]
    assert store.redo(conn, CLI) is None
    assert store.undo(conn, CLI)[0] == "done"  # and undo carries on from there


def test_a_new_decision_ends_what_redo_can_put_back(conn):
    a = store.add(conn, "First", "work", CLI)
    b = store.add(conn, "Second", "work", CLI)
    store.act(conn, a, "week", CLI)
    store.undo(conn, CLI)
    store.act(conn, b, "park", CLI)  # a new decision: the undone move is history now
    assert store.redoable(conn) is None and store.redo(conn, CLI) is None
    assert store.get(conn, a).do_on == TODAY
    assert store.undo(conn, CLI)[:2] == ("park", 1)
    assert store.redo(conn, CLI)[:2] == ("park", 1)  # this one can come back
    assert store.redo(conn, CLI) is None  # the older one still cannot
    assert store.get(conn, a).do_on == TODAY and store.get(conn, b).parked


def test_redo_brings_back_a_task_whose_creation_was_undone(conn):
    a = store.add(conn, "Typed with care", "work", CLI)
    store.undo(conn, CLI)  # one `u` too many
    assert store.get(conn, a).status == "void"
    assert store.redo(conn, CLI) == ("create", 1, a)
    assert store.get(conn, a).status == "open" and store.lists(conn, TODAY)["today"][0].id == a
    assert store.replay(conn) == store.snapshot(conn)


def test_a_move_that_was_undone_and_put_back_counts_once(conn):
    a = store.add(conn, "First", "work", CLI)
    moved = lambda: store.rows(conn, [store.get(conn, a)], TODAY)[0].moved  # noqa: E731
    store.act(conn, a, "week", CLI)
    assert moved() == 1
    store.undo(conn, CLI)
    assert moved() == 0
    store.redo(conn, CLI)
    assert moved() == 1
    store.undo(conn, CLI)
    assert moved() == 0


@pytest.mark.parametrize("seed", range(25))
def test_any_run_of_decisions_undos_and_redos_walks_one_line_of_states(conn, seed):
    """Undo steps back along the states the tasks have been in, and redo steps forward again."""
    rng = random.Random(1000 + seed)
    line = [store.snapshot(conn)]  # the states in order, from the empty store
    for n in range(4):  # each of these is a decision too, and can be undone
        make(conn, f"Start {n}", do_on=TODAY - timedelta(days=n), parked=False)
        line.append(store.snapshot(conn))

    def same(then: dict) -> bool:
        # A task made after `then` is void, not gone: nothing is ever deleted.
        now = store.snapshot(conn)
        return all(now[task] == then[task] for task in then) and all(
            now[task]["status"] == "void" for task in now if task not in then
        )

    at, redos = len(line) - 1, 0  # where we stand on the line
    for _ in range(150):
        roll = rng.random()
        if roll < 0.25:
            undone = store.undo(conn, CLI)
            assert (undone is not None) == (at > 0)
            at -= undone is not None
        elif roll < 0.45:
            redone = store.redo(conn, CLI)
            assert (redone is not None) == (at < len(line) - 1)
            at += redone is not None
            redos += redone is not None
        elif random_action(conn, rng):
            line = [*line[: at + 1], store.snapshot(conn)]  # what was undone is left behind
            at += 1
        assert same(line[at])
        assert (store.redoable(conn) is not None) == (at < len(line) - 1)
        assert store.replay(conn) == store.snapshot(conn)
    assert redos > 0  # the walk did reach redo


# --- the log only grows, and every page asks it what has been undone -----------------------


def work(conn, ask) -> int:
    """How much SQLite did to answer, counted in steps of its own machine."""
    done = 0

    def step() -> int:
        nonlocal done
        done += 1
        return 0

    conn.set_progress_handler(step, 20)
    try:
        ask()
    finally:
        conn.set_progress_handler(None, 0)
    return done


@pytest.mark.parametrize("ask", ["a page", "undo"])
def test_what_is_asked_of_the_log_takes_no_longer_as_the_log_grows(tmp_path, run, ask):
    took = {}
    for past in (30, 900):  # decisions made long ago, on another task, some of them undone
        home = tmp_path / f"after-{past}"
        assert run("init", home=home).code == 0
        with db.session(home) as conn:
            other = make(conn, "Decided over and over")
            for n in range(past):
                store.act(conn, other, ("tomorrow", "week", "park")[n % 3], CLI)
                if n % 4 == 0:
                    store.undo(conn, CLI)
                if n % 8 == 0:
                    store.redo(conn, CLI)
            # Then the same last few things in both: four tasks, three moved, one move undone.
            shown = [make(conn, f"Shown {n}", do_on=TODAY) for n in range(4)]
            for task in shown[:3]:
                store.act(conn, task, "tomorrow", CLI)
            store.undo(conn, CLI)
            tasks = [store.get(conn, task) for task in shown]
            assert [row.moved for row in store.rows(conn, tasks, TODAY)] == [1, 1, 0, 0]
            assert store.redoable(conn) is not None
            if ask == "a page":  # each row's moves, and whether there is a redo to offer
                asked = lambda conn=conn, tasks=tasks: (  # noqa: E731
                    store.rows(conn, tasks, TODAY),
                    store.redoable(conn),
                )
            else:  # which decision is the latest that still stands, and then undoing it
                asked = lambda conn=conn: store.undo(conn, CLI)  # noqa: E731
            took[past] = work(conn, asked)
    assert took[30] > 0 and took[900] <= took[30] * 2, took


def test_a_task_whose_creation_is_undone_is_void_and_gone_from_view(conn):
    task_id = store.add(conn, "A slip of the keys", "work", CLI)
    store.undo(conn, CLI)
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1  # nothing is deleted
    assert store.get(conn, task_id).status == "void"
    assert all(found == [] for found in store.lists(conn, TODAY).values())
    assert store.closed(conn, TODAY) == []
    with pytest.raises(store.NoSuchTask):
        store.find(conn, task_id[:8])
    with pytest.raises(SafeError):
        store.act(conn, task_id, "today", CLI)


def test_one_action_is_one_group_and_a_group_is_all_or_nothing(conn):
    a, b = make(conn, "A"), make(conn, "B")
    before, seq = store.snapshot(conn), last_seq(conn)
    with pytest.raises(sqlite3.IntegrityError):
        store.write(conn, [(a, "move", {"do_on": TODAY}), (b, "edit", {"area": "nowhere"})], CLI)
    assert store.snapshot(conn) == before
    assert last_seq(conn) == seq

    group = store.write(conn, [(a, "move", {"do_on": TODAY}), (b, "park", {"parked": True})], CLI)
    rows = conn.execute("SELECT * FROM changes WHERE grp = ?", (group,)).fetchall()
    assert len(rows) == 2 and len({row["at"] for row in rows}) == 1
    assert store.undo(conn, CLI)[:2] == ("move", 2)
    assert store.snapshot(conn) == before


def test_a_change_records_what_changed_and_where_it_came_from(conn):
    task_id = make(conn, "Original", do_on=TODAY)
    store.edit(conn, task_id, "user:web", text="Rewritten", area="personal", deadline=None)
    row = conn.execute("SELECT * FROM changes ORDER BY seq DESC LIMIT 1").fetchone()
    assert (row["task_id"], row["kind"], row["source"]) == (task_id, "edit", "user:web")
    assert json.loads(row["before"]) == {"text": "Original", "area": "work"}
    assert json.loads(row["after"]) == {"text": "Rewritten", "area": "personal"}
    assert row["at"].endswith("+00:00")


def test_an_action_that_changes_nothing_logs_nothing(conn):
    task_id = store.add(conn, "Already today", "work", CLI)
    seq = last_seq(conn)
    store.act(conn, task_id, "today", CLI)
    assert last_seq(conn) == seq
    assert store.undo(conn, CLI)[:2] == ("create", 1)


def test_the_log_cannot_be_rewritten_and_tasks_cannot_be_deleted(conn):
    make(conn)
    for statement in (
        "UPDATE changes SET kind = 'other'",
        "DELETE FROM changes",
        "DELETE FROM tasks",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement)
    with pytest.raises(sqlite3.IntegrityError):  # only the four named sources
        store.write(conn, [(store.new_id(), "create", store.fields("X", "work"))], "someone")
    with pytest.raises(SafeError):
        store.write(conn, [(store.new_id(), "create", {"text; DROP": 1})], CLI)


def test_the_command_line_calls_the_same_functions(home, run):
    assert (
        run("tasks", "add", "Renew", "the", "passport", "--area", "personal", home=home).code == 0
    )
    listing = run("tasks", "list", "--list", "today", home=home).out
    assert "Renew the passport" in listing
    short = listing.splitlines()[1].split()[0]
    assert run("tasks", "postpone", short, "--days", "3", home=home).code == 0
    assert "2026-12-24" in run("tasks", "list", "--list", "later", home=home).out
    assert run("tasks", "done", short, home=home).code == 0
    assert "done 2026-12-21" in run("tasks", "list", "--list", "closed", home=home).out
    assert run("tasks", "redo", home=home).out == "Nothing to redo.\n"
    assert run("tasks", "undo", home=home).out == f"Undid done: task {short}.\n"
    assert "done 2026-12-21" not in run("tasks", "list", "--list", "closed", home=home).out
    assert run("tasks", "redo", home=home).out == f"Redid done: task {short}.\n"
    assert "done 2026-12-21" in run("tasks", "list", "--list", "closed", home=home).out
    assert run("tasks", "undo", home=home).out == f"Undid done: task {short}.\n"
    assert run("tasks", "drop", short, home=home).code == 0
    assert run("tasks", "drop", short, home=home).code == 2  # not open any more
    with db.session(home) as conn:
        assert {r["source"] for r in conn.execute("SELECT source FROM changes")} == {"user:cli"}
    assert "ok   every task matches its change log" in run("doctor", home=home).out

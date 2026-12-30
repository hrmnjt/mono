"""The change log. Undo returns to the start; any past state can be rebuilt."""

import random
import sqlite3
from datetime import timedelta

import pytest

from mono.core import db
from mono.core.safe import SafeError
from mono.tasks import store
from tests.conftest import TODAY
from tests.test_places import CLI, make


def last_seq(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(seq), 0) FROM changes").fetchone()[0]


def random_action(conn, rng: random.Random) -> bool:
    before = last_seq(conn)
    tasks = [store.Task.from_row(r) for r in conn.execute("SELECT * FROM tasks")]
    still_open = [task for task in tasks if task.status == "open"]
    closed = [task for task in tasks if task.status in ("done", "dropped")]
    roll = rng.random()
    if roll < 0.18 or not still_open:
        dl = TODAY + timedelta(days=rng.randint(0, 40)) if rng.random() < 0.5 else None
        tags = rng.sample(["work", "personal", "money", "home"], rng.randint(0, 2))
        store.add(
            conn,
            f"Task {rng.randint(0, 10**6)}",
            CLI,
            in_today=rng.random() < 0.4,
            deadline=dl,
            tags=tags,
        )
    elif roll < 0.45:
        t = rng.choice(still_open)
        choice = rng.choice(["today", "maybe", "golden", "due"])
        if choice == "due":
            on = TODAY + timedelta(days=rng.randint(0, 60))
            store.act(conn, t.id, "due", CLI, on=on)
        else:
            store.act(conn, t.id, choice, CLI)
    elif roll < 0.62:
        t = rng.choice(still_open)
        if t.steps and rng.random() < 0.5:
            store.toggle_step(conn, t.id, rng.choice(t.steps).id, CLI)
        else:
            store.add_step(conn, t.id, f"Step {rng.randint(0, 999)}", CLI)
    elif roll < 0.78:
        store.act(conn, rng.choice(still_open).id, rng.choice(["done", "drop"]), CLI)
    elif roll < 0.88 and closed:
        store.act(conn, rng.choice(closed).id, "reopen", CLI)
    else:
        t = rng.choice(still_open)
        tag = rng.choice(["", " #work", " #personal"])
        store.edit_line(conn, t.id, f"Edited {rng.randint(0, 999)}{tag}", CLI)
    return last_seq(conn) > before


@pytest.mark.parametrize("seed", range(8))
def test_undoing_everything_returns_the_start_and_every_past_state_can_be_rebuilt(conn, seed):
    rng = random.Random(seed)
    for n in range(5):
        make(conn, f"Start {n}", in_today=n % 2 == 0, deadline=TODAY + timedelta(days=n))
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

    for seq, state in moments:
        assert store.replay(conn, seq) == state
    assert store.replay(conn) == store.snapshot(conn)

    for _ in range(undoable):
        assert store.undo(conn, CLI) is not None
    end = store.snapshot(conn)
    assert {task_id: end[task_id] for task_id in start} == start
    assert all(end[task_id]["status"] == "void" for task_id in end if task_id not in start)
    assert store.replay(conn) == end


def test_undo_reverses_the_latest_group_not_yet_undone_as_a_new_group(conn):
    a = store.add(conn, "First", CLI)
    b = store.add(conn, "Second", CLI)
    store.act(conn, a, "due", CLI, on=TODAY + timedelta(days=7))
    store.act(conn, b, "done", CLI)
    rows_before = last_seq(conn)

    assert store.undo(conn, CLI)[:2] == ("done", 1)
    assert store.get(conn, b).status == "open"
    assert store.undo(conn, CLI)[:2] == ("move", 1)
    assert store.get(conn, a).deadline is None
    store.act(conn, a, "today", CLI)
    assert store.undo(conn, CLI)[:2] == ("move", 1)
    assert store.undo(conn, CLI)[:2] == ("create", 1)
    assert store.get(conn, b).status == "void"
    assert store.undo(conn, CLI)[:2] == ("create", 1)
    assert store.undo(conn, CLI) is None

    log = conn.execute("SELECT kind, undoes, grp FROM changes ORDER BY seq").fetchall()
    assert [row["kind"] for row in log[:rows_before]] == ["create", "create", "move", "done"]
    undone = [row["undoes"] for row in log if row["kind"] == "undo"]
    assert len(undone) == len(set(undone)) == 5


def test_redo_takes_back_the_latest_undo_and_undo_can_take_it_back_again(conn):
    a = store.add(conn, "First", CLI)
    assert store.redoable(conn) is None and store.redo(conn, CLI) is None
    store.act(conn, a, "done", CLI)
    closed = store.snapshot(conn)
    assert store.undo(conn, CLI) == ("done", 1, a)
    opened = store.snapshot(conn)
    assert store.redo(conn, CLI) == ("done", 1, a)
    assert store.snapshot(conn) == closed and store.redo(conn, CLI) is None
    assert store.undo(conn, CLI) == ("done", 1, a)
    assert store.snapshot(conn) == opened
    assert store.redo(conn, CLI) == ("done", 1, a)
    assert store.snapshot(conn) == closed == store.replay(conn)


def test_a_new_decision_ends_what_redo_can_put_back(conn):
    a = store.add(conn, "First", CLI)
    b = store.add(conn, "Second", CLI)
    store.act(conn, a, "due", CLI, on=TODAY + timedelta(days=7))
    store.undo(conn, CLI)
    store.act(conn, b, "today", CLI)
    assert store.redoable(conn) is None and store.redo(conn, CLI) is None
    assert store.get(conn, a).deadline is None
    assert store.undo(conn, CLI)[:2] == ("move", 1)
    assert store.redo(conn, CLI)[:2] == ("move", 1)
    assert store.redo(conn, CLI) is None


@pytest.mark.parametrize("seed", range(6))
def test_any_run_of_decisions_undos_and_redos_walks_one_line_of_states(conn, seed):
    rng = random.Random(1000 + seed)
    line = [store.snapshot(conn)]
    for n in range(4):
        make(conn, f"Start {n}", in_today=n % 2 == 0, deadline=TODAY + timedelta(days=n))
        line.append(store.snapshot(conn))

    def same(then: dict) -> bool:
        now = store.snapshot(conn)
        return all(now[task] == then[task] for task in then) and all(
            now[task]["status"] == "void" for task in now if task not in then
        )

    at, redos = len(line) - 1, 0
    for _ in range(120):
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
            line = [*line[: at + 1], store.snapshot(conn)]
            at += 1
        assert same(line[at])
        assert (store.redoable(conn) is not None) == (at < len(line) - 1)
        assert store.replay(conn) == store.snapshot(conn)
    assert redos > 0


def test_the_log_cannot_be_rewritten_and_tasks_cannot_be_deleted(conn):
    make(conn)
    for statement in (
        "UPDATE changes SET kind = 'other'",
        "DELETE FROM changes",
        "DELETE FROM tasks",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement)
    with pytest.raises(sqlite3.IntegrityError):
        store.write(conn, [(store.new_id(), "create", store.fields("X"))], "someone")
    with pytest.raises(SafeError):
        store.write(conn, [(store.new_id(), "create", {"text; DROP": 1})], CLI)


def test_the_command_line_calls_the_same_functions(home, run):
    added = run("tasks", "add", "Renew", "the", "passport", "#personal", home=home)
    assert added.code == 0 and "Added #1" in added.out
    listing = run("tasks", "list", "--place", "maybe", home=home).out
    assert "#1" in listing and "Renew the passport" in listing and "#personal" in listing

    assert run("tasks", "today", "1", home=home).code == 0
    assert run("tasks", "step", "1", "Get photos", home=home).code == 0
    assert "0/1 steps" in run("tasks", "list", "--place", "today", home=home).out

    assert run("tasks", "due", "1", "--days", "3", home=home).code == 0
    assert "2026-12-24" in run("tasks", "list", "--place", "today", home=home).out
    assert run("tasks", "maybe", "1", home=home).code == 0
    assert "2026-12-24" in run("tasks", "list", "--place", "maybe", home=home).out

    assert run("tasks", "done", "1", home=home).code == 0
    assert "done 2026-12-21" in run("tasks", "list", "--place", "closed", home=home).out

    assert run("tasks", "redo", home=home).out == "Nothing to redo.\n"
    assert "Undid done: task #1" in run("tasks", "undo", home=home).out
    assert "done 2026-12-21" not in run("tasks", "list", "--place", "closed", home=home).out
    assert "Redid done: task #1" in run("tasks", "redo", home=home).out
    assert "Undid done: task #1" in run("tasks", "undo", home=home).out
    assert run("tasks", "drop", "1", home=home).code == 0
    assert run("tasks", "drop", "1", home=home).code == 2

    with db.session(home) as conn:
        assert {r["source"] for r in conn.execute("SELECT source FROM changes")} == {"user:cli"}
    assert "ok   every task matches its change log" in run("doctor", home=home).out

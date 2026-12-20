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


@pytest.fixture
def conn(home):
    with db.session(home) as conn:
        yield conn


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

    assert store.undo(conn, CLI) == ("done", 1)
    assert store.get(conn, b).status == "open"
    assert store.undo(conn, CLI) == ("move", 1)  # not the undo itself: no redo ping-pong
    assert store.get(conn, a).do_on == TODAY
    store.act(conn, a, "park", CLI)
    assert store.undo(conn, CLI) == ("park", 1)
    assert store.undo(conn, CLI) == ("create", 1)
    assert store.get(conn, b).status == "void"
    assert store.undo(conn, CLI) == ("create", 1)
    assert store.undo(conn, CLI) is None

    log = conn.execute("SELECT kind, undoes, grp FROM changes ORDER BY seq").fetchall()
    assert [row["kind"] for row in log[:rows_before]] == ["create", "create", "move", "done"]
    assert all(row["undoes"] is None for row in log if row["kind"] != "undo")
    undone = [row["undoes"] for row in log if row["kind"] == "undo"]
    assert len(undone) == len(set(undone)) == 5, "each group is undone once, in a group of its own"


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
    assert store.undo(conn, CLI) == ("move", 2)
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
    assert store.undo(conn, CLI) == ("create", 1)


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
    assert "Undid: done (1 tasks)." in run("tasks", "undo", home=home).out
    assert run("tasks", "drop", short, home=home).code == 0
    assert run("tasks", "drop", short, home=home).code == 2  # not open any more
    with db.session(home) as conn:
        assert {r["source"] for r in conn.execute("SELECT source FROM changes")} == {"user:cli"}
    assert "ok   every task matches its change log" in run("doctor", home=home).out

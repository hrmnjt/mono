"""Acceptance test 8: the web app, through its HTTP endpoints.

Each key in section 7 presses a control in the page. These tests check that the
control is there for the key, and that its endpoint changes the task as the spec
says. Moving the focus (j, k) and opening the help (?) happen in the browser.
"""

import gzip
import re
from datetime import timedelta

import pytest

from mono.core import clock, safe
from mono.tasks import store
from mono.web.app import create_app
from tests.conftest import TODAY, Client
from tests.test_lists import make

KEYS = {  # key -> the action its control posts
    "t": "today", "1": "tomorrow", "w": "week", "m": "month", "s": "park", "d": "done",
    "x": "drop", "c": "start",
}  # fmt: skip


@pytest.fixture
def task(conn) -> str:
    """One overdue task, in the comb."""
    return make(conn, "Renew the car registration", "personal", do_on=TODAY - timedelta(days=12))


def act(client, task_id, action, **more):
    return client.post(f"/tasks/{task_id}/act", {"action": action, "next": "comb", **more})


def texts(html: str) -> list[str]:
    return re.findall(r'<span class="text">(.*?)</span>', html)


def said(client, page: str = "/comb") -> list[str]:
    """What the page says about the write before it."""
    return re.findall(r'<p class="flash" role="status">(.*?)</p>', client.get(page).text)


# --- every key has a control, and every control does what the key says ---------------


def test_each_row_carries_one_control_per_key(client, task):
    page = client.get("/comb").text
    for key, action in KEYS.items():
        # A decision takes its row off the page at once. The clock leaves the row there.
        stays = " data-stays" if key == "c" else ""
        assert f'<button name="action" value="{action}" data-key="{key}"{stays}>' in page
    assert page.count("data-stays") == 1
    assert f'<a href="/tasks/{task}/edit?next=comb" data-key="e">' in page
    assert 'data-key="p" data-pick' in page and 'name="action" value="pick"' in page
    assert '<button id="undo">' in page
    assert f'action="/tasks/{task}/act"' in page
    assert len(re.findall(r'data-key="', page)) == 10, "one control per key, no more"


def test_the_keys_are_listed_under_the_question_mark(client):
    page = client.get("/today").text
    help_ = page[page.index('<details id="help"') :]
    for key in [
        "j",
        "k",
        "t",
        "1",
        "w",
        "m",
        "p",
        "s",
        "d",
        "x",
        "e",
        "c",
        "C",
        "u",
        "U",
        "r",
        "?",
    ]:
        assert f"<kbd>{key}</kbd>" in help_, key


@pytest.mark.parametrize(
    ("key", "days"), [("t", 0), ("1", 1), ("w", 7), ("m", 31)]  # 21 December + a month
)  # fmt: skip
def test_t_1_w_m_move_the_day(client, conn, task, key, days):
    assert act(client, task, KEYS[key]).status == 303
    moved = store.get(conn, task)
    assert moved.do_on == TODAY + timedelta(days=days)
    assert moved.status == "open" and not moved.parked
    assert texts(client.get("/comb").text) == []  # the row has left the comb


def test_p_picks_a_day(client, conn, task):
    assert act(client, task, "pick", on="2027-02-14").headers["location"] == "/comb"
    assert store.get(conn, task).do_on.isoformat() == "2027-02-14"
    assert "Renew the car registration" in client.get("/later").text


@pytest.mark.parametrize("on", ["2026-12-20", "not-a-date", ""])
def test_p_refuses_a_day_that_is_past_or_unreadable(client, conn, task, on):
    before = store.get(conn, task)
    assert act(client, task, "pick", on=on).status == 303
    assert store.get(conn, task) == before
    page = client.get("/comb").text
    assert 'role="status"' in page and ("today or later" in page or "not a day" in page)
    assert 'role="status"' not in client.get("/comb").text  # shown once


def test_s_parks_a_task_for_someday(client, conn, task):
    act(client, task, "park")
    parked = store.get(conn, task)
    assert parked.parked and parked.do_on is None
    assert texts(client.get("/someday").text) == ["Renew the car registration"]
    assert texts(client.get("/comb").text) == []


@pytest.mark.parametrize(("key", "status"), [("d", "done"), ("x", "dropped")])
def test_d_and_x_close_a_task(client, conn, task, key, status):
    act(client, task, KEYS[key])
    closed = store.get(conn, task)
    assert (closed.status, closed.closed_on) == (status, TODAY)
    page = client.get("/closed").text
    assert texts(page) == ["Renew the car registration"]
    assert f"{status} 2026-12-21" in page
    assert re.findall(r'data-key="(.)"', page) == ["r"]  # a closed row can only be reopened


def test_r_reopens_a_closed_task(client, conn, task):
    act(client, task, "done")
    assert (
        client.post(f"/tasks/{task}/act", {"action": "reopen", "next": "closed"}).headers[
            "location"
        ]
        == "/closed"
    )
    reopened = store.get(conn, task)
    assert (reopened.status, reopened.closed_on) == ("open", None)
    assert texts(client.get("/closed").text) == []
    assert texts(client.get("/comb").text) == ["Renew the car registration"]


def test_u_undoes_the_latest_action_and_says_so(client, conn, task):
    other = make(conn, "Another", do_on=TODAY)
    act(client, task, "done")
    act(client, other, "week")
    assert client.post("/undo", {"next": "comb"}).headers["location"] == "/comb"
    assert said(client) == ["Undid move: “Another”."]
    client.post("/undo", {"next": "comb"})
    assert said(client) == ["Undid done: “Renew the car registration”."]
    assert store.get(conn, task).status == "open"
    client.post("/undo", {"next": "comb"})
    client.post("/undo", {"next": "comb"})
    client.post("/undo", {"next": "comb"})
    assert said(client)[-1] == "Nothing to undo."


def test_capital_u_puts_back_what_the_last_undo_took_away(client, conn, task):
    redo = '<button id="redo"><kbd>U</kbd> redo</button>'
    assert redo not in client.get("/comb").text  # nothing to put back: no button, so no key
    client.post("/redo", {"next": "comb"})
    assert said(client) == ["Nothing to redo."]

    client.post("/tasks", {"text": "Typed <with> care", "area": "work"})
    typed = conn.execute(
        "SELECT id FROM tasks WHERE source = 'manual' ORDER BY rowid DESC"
    ).fetchone()
    client.post("/undo", {"next": "today"})  # one `u` too many
    page = client.get("/today").text
    assert "Undid create: “Typed &lt;with&gt; care”." in page and "<with>" not in page
    assert redo in page and 'action="/redo"' in page and texts(page) == []
    assert client.post("/redo", {"next": "today"}).headers["location"] == "/today"
    page = client.get("/today").text
    assert "Redid create: “Typed &lt;with&gt; care”." in page
    assert texts(page) == ["Typed &lt;with&gt; care"] and redo not in page
    assert store.get(conn, typed["id"]).status == "open"

    client.post("/undo", {"next": "today"})
    act(client, task, "week")  # a new decision: the undone one cannot come back
    assert redo not in client.get("/comb").text
    assert (
        client.post("/redo", {"next": "x"}, headers={"origin": "https://example.com"}).status == 403
    )


def test_messages_come_out_in_the_order_things_happened_and_only_once(client, conn, task):
    """Two writes whose pages never loaded: a closed tab, two tabs, or two devices."""
    make(conn, "Added by mistake", do_on=TODAY)
    client.post("/undo", {"next": "comb"})
    act(client, task, "fly")
    assert said(client) == ["Undid create: “Added by mistake”.", "that is not an action mono knows"]
    assert said(client) == [] and said(client, "/later") == []  # nothing waits for a later page


def test_a_message_whose_page_never_loaded_is_not_shown_long_after(client, conn, task, at):
    at("09:00:00")
    act(client, task, "fly")
    at("09:00:50")
    act(client, task, "fly")
    at("09:01:10")  # the first has waited over a minute, the second has not
    assert said(client) == ["that is not an action mono knows"]
    act(client, task, "fly")
    at("17:00")
    assert said(client) == []


def test_reopening_a_repeating_task_says_what_became_of_its_repeat(client, conn):
    task = make(conn, "Send the weekly update", "work", do_on=TODAY, repeat={"every": "day"},
                series=store.new_id())  # fmt: skip
    act(client, task, "done")
    assert said(client) == ["It repeats: the next one is for 2026-12-22."]
    client.post(f"/tasks/{task}/act", {"action": "reopen", "next": "closed"})
    assert said(client, "/closed") == [
        "Reopened without its repeat, because the next one in the series is already open. "
        "To put it back as it was, undo this now."
    ]
    assert store.get(conn, task).repeat is None
    # When the series has not gone on, the task keeps its rule and there is nothing to say.
    following = next(t for t in store.lists(conn, TODAY)["later"] if t.series)
    act(client, following.id, "drop")
    client.post("/undo", {"next": "comb"})
    ended = make(conn, "Water the plants", "personal", do_on=TODAY, repeat={"every": "day"},
                 series=store.new_id(), status="done")  # fmt: skip
    said(client)
    client.post(f"/tasks/{ended}/act", {"action": "reopen", "next": "closed"})
    assert said(client, "/closed") == [] and store.get(conn, ended).repeat == {"every": "day"}


def test_e_edits_text_area_and_deadline(client, conn, task):
    form = client.get(f"/tasks/{task}/edit?next=comb")
    assert form.status == 200
    assert 'name="text" value="Renew the car registration"' in form.text
    assert 'value="personal" checked' in form.text
    assert f'action="/tasks/{task}/edit"' in form.text

    saved = client.post(
        f"/tasks/{task}/edit",
        {"text": "Renew the van registration", "area": "work", "deadline": "2026-12-24",
         "next": "comb"},
    )  # fmt: skip
    assert saved.headers["location"] == "/comb"
    edited = store.get(conn, task)
    assert (edited.text, edited.area) == ("Renew the van registration", "work")
    assert edited.deadline.isoformat() == "2026-12-24"
    assert edited.do_on == TODAY - timedelta(days=12)  # editing does not move its day
    page = client.get("/comb").text
    assert '<span class="deadline soon">deadline Thu 24 Dec, in 3 days</span>' in page
    assert '<span class="when">Wed 9 Dec · 12 days ago</span>' in page

    client.post(f"/tasks/{task}/edit", {"text": "Renew the van registration", "area": "work"})
    assert store.get(conn, task).deadline is None  # an empty box removes the deadline


def test_an_edit_that_cannot_be_saved_shows_the_form_again(client, conn, task):
    refused = client.post(f"/tasks/{task}/edit", {"text": "  ", "area": "work", "next": "comb"})
    assert refused.status == 400
    assert "a task needs some text" in refused.text
    assert f'action="/tasks/{task}/edit"' in refused.text
    assert store.get(conn, task).text == "Renew the car registration"
    assert client.get("/tasks/0000/edit").status == 404
    assert client.post("/tasks/0000/edit", {"text": "x", "area": "work"}).status == 404


# --- the answer to a write: a redirect, the page itself, or only that it is done ----------


def test_a_write_from_the_script_with_more_to_send_is_only_told_it_is_done(client, conn, task):
    more = {"prefer": "return=minimal"}
    done = client.post(f"/tasks/{task}/act", {"action": "done", "next": "comb"}, headers=more)
    assert (done.status, done.text) == (204, "") and "location" not in done.headers
    assert done.headers["cache-control"] == "no-store"
    assert store.get(conn, task).status == "done"
    assert client.post("/undo", {"next": "comb"}, headers=more).status == 204
    refused = client.post(f"/tasks/{task}/act", {"action": "fly", "next": "comb"}, headers=more)
    assert refused.status == 204  # what went wrong is said on the page, as it always is
    assert client.post("/area", {"area": "work", "next": "comb"}, headers=more).status == 204
    # Everything that was said has waited, in order, for the page that is asked for next.
    assert said(client) == [
        "Undid done: “Renew the car registration”.",
        "that is not an action mono knows",
    ]
    assert store.get(conn, task).status == "open" and store.area_switch(conn) == "work"


def test_the_last_write_from_the_script_is_answered_with_the_page(client, conn, task):
    other = make(conn, "Another overdue", do_on=TODAY - timedelta(days=2))
    page = {"prefer": "return=representation"}
    act(client, other, "fly")  # something said before, that no page has shown yet
    done = client.post(f"/tasks/{task}/act", {"action": "done", "next": "comb"}, headers=page)
    assert done.status == 200 and "location" not in done.headers
    assert done.headers["content-location"] == "/comb"  # which page it is
    assert done.headers["cache-control"] == "no-store"
    assert texts(done.text) == ["Another overdue"] and "<title>Comb · mono</title>" in done.text
    assert "that is not an action mono knows" in done.text
    assert said(client) == []  # and it was said once
    undone = client.post("/undo", {"next": "closed"}, headers=page)
    assert undone.headers["content-location"] == "/closed" and texts(undone.text) == []
    assert "Undid done: “Renew the car registration”." in undone.text
    elsewhere = client.post("/undo", {"next": "https://example.com/"}, headers=page)
    assert elsewhere.headers["content-location"] == "/comb"  # never a page of another site


def test_a_form_sent_by_htmx_is_answered_with_the_page_and_its_address(client, conn, task):
    """htmx would follow a redirect with a second request. It is given the page at once."""
    htmx = {"hx-request": "true"}
    added = client.post("/tasks", {"text": "From the add box", "area": "work"}, headers=htmx)
    assert added.status == 200 and "location" not in added.headers
    assert added.headers["hx-push-url"] == "/today"  # what htmx puts in the address bar
    assert texts(added.text) == ["From the add box"]
    refused = client.post("/tasks", {"text": " ", "area": "work"}, headers=htmx)
    assert refused.headers["hx-push-url"] == "/today" and "a task needs some text" in refused.text
    edited = client.post(
        f"/tasks/{task}/edit",
        {"text": "Renew it", "area": "personal", "next": "comb"},
        headers=htmx,
    )
    assert edited.headers["hx-push-url"] == "/comb" and texts(edited.text) == ["Renew it"]
    unsaved = client.post(f"/tasks/{task}/edit", {"text": "", "area": "work"}, headers=htmx)
    assert unsaved.status == 400 and "hx-push-url" not in unsaved.headers  # the form again
    span = client.post("/time/1", {"start": "09:00", "stop": "10:00", "back": "2"}, headers=htmx)
    assert span.headers["hx-push-url"] == "/time?back=2"
    assert "there is no such span of time" in span.text


def test_a_plain_form_is_still_answered_with_a_redirect(client, task):
    assert act(client, task, "week").status == 303
    assert client.post("/tasks", {"text": "Typed", "area": "work"}).headers["location"] == "/today"
    span = client.post("/time/1", {"start": "09:00", "stop": "10:00", "back": "2"})
    assert (span.status, span.headers["location"]) == (303, "/time?back=2")
    # Nothing but the two words the script uses changes that.
    odd = client.post("/undo", {"next": "comb"}, headers={"prefer": "respond-async"})
    assert (odd.status, odd.headers["location"]) == (303, "/comb")


def test_every_change_from_the_pages_is_logged_as_user_web(client, conn, task):
    act(client, task, "week")
    client.post("/tasks", {"text": "From the add box", "area": "work"})
    client.post("/undo", {"next": "today"})
    assert {row["source"] for row in conn.execute("SELECT source FROM changes")} == {
        "user:cli",  # the fixture
        "user:web",
    }


def test_an_action_on_a_task_that_is_gone_says_so_and_changes_nothing(client, conn, task):
    act(client, task, "done")
    assert act(client, task, "today").status == 303
    assert "that task is not open" in client.get("/comb").text
    assert act(client, "no-such-id", "today").status == 303
    assert "there is no such task" in client.get("/comb").text
    assert act(client, task, "explode").status == 303
    assert store.get(conn, task).status == "done"


# --- the pages ---------------------------------------------------------------------


def test_the_start_page_is_the_comb_whenever_something_needs_a_decision(client, conn):
    assert client.get("/").headers["location"] == "/today"
    waiting = make(conn, "Overdue", do_on=TODAY - timedelta(days=1))
    assert client.get("/").headers["location"] == "/comb"
    act(client, waiting, "today")
    assert client.get("/").headers["location"] == "/today"


def test_the_comb_shows_each_row_in_order_with_a_count_of_what_is_left(client, conn):
    make(conn, "No day")
    make(conn, "Twelve days", "personal", do_on=TODAY - timedelta(days=12))
    late = make(conn, "Deadline passed", do_on=TODAY - timedelta(days=1),
                deadline=TODAY - timedelta(days=2))  # fmt: skip
    page = client.get("/comb").text
    assert texts(page) == ["Deadline passed", "Twelve days", "No day"]
    assert '<strong id="left">3</strong> left to decide' in page
    assert re.findall(r'<span class="when">(.*?)</span>', page) == [
        "Sun 20 Dec · 1 day ago",
        "Wed 9 Dec · 12 days ago",
        "no day",
    ]
    assert '<span class="deadline soon">deadline Sat 19 Dec, passed 2 days ago</span>' in page
    assert '<span class="area personal">personal</span>' in page
    act(client, late, "week")
    act(client, late, "tomorrow")
    assert '<strong id="left">2</strong>' in client.get("/comb").text
    assert "moved 2×" in client.get("/later").text
    assert "Nothing needs a decision." not in page
    for row in store.lists(conn, TODAY)["comb"]:
        act(client, row.id, "done")
    assert "Nothing needs a decision." in client.get("/comb").text


def test_today_has_the_deadline_strip_then_tasks_by_area(client, conn):
    make(conn, "Work today", "work", do_on=TODAY)
    make(conn, "Personal today", "personal", do_on=TODAY)
    make(conn, "Due soon, planned later", "work", do_on=TODAY + timedelta(days=30),
         deadline=TODAY + timedelta(days=7))  # fmt: skip
    make(conn, "Due today, for today", "personal", do_on=TODAY, deadline=TODAY)
    make(conn, "Parked with a past deadline", parked=True, deadline=TODAY - timedelta(days=1))
    make(conn, "Deadline far off", do_on=TODAY + timedelta(days=3),
         deadline=TODAY + timedelta(days=8))  # fmt: skip
    page = client.get("/today").text
    assert re.findall(r"<h2>(\w+) ", page) == ["Deadlines", "Work", "Personal"]
    assert texts(page) == [
        "Parked with a past deadline",
        "Due today, for today",  # in the strip, and not repeated under its area
        "Due soon, planned later",
        "Work today",
        "Personal today",
    ]
    assert "deadline today" in page and "deadline Mon 28 Dec, in 7 days" in page
    assert "deadline Sun 20 Dec, passed 1 day ago" in page
    # A near deadline says so on its row on every page.
    later = client.get("/later").text
    assert '<span class="deadline soon">deadline Mon 28 Dec, in 7 days</span>' in later
    assert '<span class="deadline">deadline Tue 29 Dec</span>' in later


def test_the_add_box_makes_a_task_for_today_unless_a_day_is_given(client, conn):
    assert 'id="add"' in client.get("/today").text
    assert (
        client.post("/tasks", {"text": "Call the bank", "area": "personal"}).headers["location"]
        == "/today"
    )
    client.post("/tasks", {"text": "Plan the offsite", "area": "work", "on": "2027-01-15"})
    assert texts(client.get("/today").text) == ["Call the bank"]
    assert texts(client.get("/later").text) == ["Plan the offsite"]
    [today] = store.lists(conn, TODAY)["today"]
    assert (today.do_on, today.area, today.source) == (TODAY, "personal", "manual")


def test_adding_a_task_that_will_not_be_on_the_page_says_where_it_went(client, conn):
    client.post("/tasks", {"text": "For today", "area": "work"})
    assert said(client, "/today") == []  # it is on the page: nothing to say
    client.post("/tasks", {"text": "For the new year", "area": "work", "on": "2027-01-09"})
    assert said(client, "/today") == ["Added for Saturday 9 January. It is in Later."]
    client.post("/tasks", {"text": "Forgotten last week", "area": "work", "on": "2026-12-14"})
    assert said(client, "/today") == [
        "Added for Monday 14 December, which has passed. It is in the comb."
    ]
    client.post("/area", {"area": "work", "next": "today"})
    client.post("/tasks", {"text": "Book the dentist", "area": "personal"})
    hidden = "It is a personal task, and the area switch is hiding those."
    assert said(client, "/today") == [hidden]
    client.post("/tasks", {"text": "Renew the passport", "area": "personal", "on": "2027-01-09"})
    assert said(client, "/today") == ["Added for Saturday 9 January. It is in Later.", hidden]
    client.post("/tasks", {"text": "Send the report", "area": "work"})
    assert said(client, "/today") == []


@pytest.mark.parametrize(
    "form",
    [{"text": "", "area": "work"}, {"text": "No area"}, {"text": "X", "area": "elsewhere"},
     {"text": "Bad day", "area": "work", "on": "soon"}],
)  # fmt: skip
def test_the_add_box_refuses_what_it_cannot_use(client, conn, form):
    assert client.post("/tasks", form).status == 303
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
    assert 'role="status"' in client.get("/today").text


def test_later_and_someday_are_plain_lists_with_the_same_keys(client, conn):
    make(conn, "Far", do_on=TODAY + timedelta(days=40))
    make(conn, "Near", do_on=TODAY + timedelta(days=2))
    make(conn, "Parked", parked=True)
    later, someday = client.get("/later").text, client.get("/someday").text
    assert texts(later) == ["Near", "Far"] and texts(someday) == ["Parked"]
    # A row in Later says which day, not only how far off: the week is planned from here.
    assert re.findall(r'<span class="when">(.*?)</span>', later) == [
        "Wed 23 Dec · in 2 days",
        "Sat 30 Jan 2027 · in 40 days",  # another year says so
    ]
    assert re.findall(r'<span class="when">(.*?)</span>', someday) == ["someday"]
    for page in (later, someday):
        assert set(re.findall(r'data-key="(.)"', page)) == {*KEYS, "p", "e"}


def test_recently_closed_shows_fourteen_days(client, conn, task, monkeypatch):
    act(client, task, "drop")
    assert texts(client.get("/closed").text) == ["Renew the car registration"]
    monkeypatch.setattr(clock, "today", lambda: TODAY + timedelta(days=15))
    assert texts(client.get("/closed").text) == []


def test_the_area_switch_applies_to_every_page_and_is_remembered(client, conn, home):
    make(conn, "Work overdue", "work", do_on=TODAY - timedelta(days=1))
    make(conn, "Personal today", "personal", do_on=TODAY)
    make(conn, "Personal parked", "personal", parked=True)
    assert 'value="all" aria-pressed="true"' in client.get("/comb").text
    assert (
        client.post("/area", {"area": "personal", "next": "today"}).headers["location"] == "/today"
    )

    again = Client(create_app(home))  # a restart: the switch is in the store
    assert 'value="personal" aria-pressed="true"' in again.get("/comb").text
    assert texts(again.get("/comb").text) == []
    assert texts(again.get("/today").text) == ["Personal today"]
    assert texts(again.get("/someday").text) == ["Personal parked"]
    assert again.get("/").headers["location"] == "/today"  # nothing personal needs a decision
    assert '<option value="personal" selected>' in again.get("/today").text
    assert (
        ">Comb <span" in again.get("/today").text
        and '<span class="count">0</span>' in again.get("/today").text
    )

    again.post("/area", {"area": "work", "next": "comb"})
    assert texts(again.get("/comb").text) == ["Work overdue"]
    again.post("/area", {"area": "nonsense", "next": "comb"})
    assert 'value="all" aria-pressed="true"' in again.get("/comb").text


def test_a_page_is_sent_packed_small_to_a_browser_that_can_unpack_it(client, conn):
    for n in range(40):
        make(conn, f"Overdue {n}", do_on=TODAY - timedelta(days=1))
    plain = client.get("/comb")
    packed = client.get("/comb", headers={"accept-encoding": "gzip, deflate, br"})
    assert "content-encoding" not in plain.headers
    assert packed.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in packed.headers["vary"].lower()
    assert gzip.decompress(packed.body).decode() == plain.text  # the same page
    assert len(packed.body) * 10 < len(plain.body)
    assert packed.headers["cache-control"] == "no-store"  # and it is fenced like any other
    assert "default-src 'self'" in packed.headers["content-security-policy"]


def test_task_text_is_shown_as_text_never_as_markup(client, conn):
    make(conn, 'See <script>alert(1)</script> & [the form](https://example.com/form) "now"')
    page = client.get("/comb").text
    assert "<script>alert" not in page
    assert (
        "&lt;script&gt;alert(1)&lt;/script&gt; &amp; [the form](https://example.com/form)" in page
    )


def test_no_page_loads_or_posts_to_another_host(client, conn, task):
    make(conn, "With a link https://example.com/form", do_on=TODAY)
    act(client, make(conn, "Closed"), "done")
    pages = ["/comb", "/today", "/later", "/someday", "/closed", "/time", "/log",
             f"/tasks/{task}/edit", "/nowhere"]  # fmt: skip
    for url in pages:
        html = client.get(url).text
        targets = re.findall(r'(?:src|href|action)="([^"]*)"', html)
        assert targets, url
        assert all(target.startswith("/") and not target.startswith("//") for target in targets)
        assert "<style" not in html and "onclick" not in html and "<script>" not in html


def test_a_redirect_never_leaves_the_app(client, task):
    for target in ("https://example.com/", "//example.com", "../x", "tasks"):
        assert act(client, task, "today", next=target).headers["location"] == "/comb"
        assert client.post("/undo", {"next": target}).headers["location"] == "/comb"


def test_a_write_from_another_site_changes_nothing(client, conn, task):
    refused = client.post(
        f"/tasks/{task}/act", {"action": "drop"}, headers={"origin": "http://evil.example"}
    )
    assert refused.status == 403
    assert store.get(conn, task).status == "open"


def test_a_failure_behind_a_page_shows_the_safe_error_page(client, conn, task, home):
    conn.execute("ALTER TABLE tasks RENAME COLUMN text TO body")
    for response in (client.get("/comb"), act(client, task, "done"), client.get("/")):
        assert response.status == 500
        assert re.search(r"unexpected \w+Error at mono/tasks/store\.py:\d+ in \w+", response.text)
        assert "Renew the car registration" not in response.text
    assert [entry["where"] for entry in safe.journal(home)] == ["web"] * 3

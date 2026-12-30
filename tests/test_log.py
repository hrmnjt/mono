"""The audit log page: every change to a task, newest first, including automatic moves."""

import re
from datetime import date, timedelta

import pytest

from mono.core import clock, db
from mono.tasks import log, store
from mono.web import app as web
from tests.conftest import TODAY, Client
from tests.test_places import CLI, make

WEB = "user:web"


def groups(html: str) -> list[str]:
    found = re.findall(
        r'<li class="group">(.*?)</li>\s*(?=<li class="group">|</ol>\s*</section>)', html, re.S
    )
    return [" ".join(re.sub(r"<[^>]+>", " ", group).split()) for group in found]


def days(html: str) -> list[str]:
    return re.findall(r'<h2 class="log-day">(.*?)</h2>', html)


def test_an_empty_log_says_so(client):
    assert "Nothing has changed yet." in client.get("/log").text


def test_every_change_is_there_newest_first_under_its_day(client, conn, at):
    at("09:05", TODAY - timedelta(days=2))
    task = store.add(conn, "Renew the car registration", CLI, in_today=True, tags=["personal"])
    at("18:40", TODAY - timedelta(days=1))
    store.act(conn, task, "due", WEB, on=TODAY + timedelta(days=1))
    at("07:15")
    store.act(conn, task, "maybe", WEB)
    at("07:20")
    store.act(conn, task, "today", CLI)
    page = client.get("/log").text
    assert days(page) == ["Monday 21 December", "Sunday 20 December", "Saturday 19 December"]
    g = groups(page)
    assert len(g) == 4
    assert "07:20 on the command line moved 1 Renew the car registration" in g[0]
    assert "07:15 in the pages sent to maybe 1 Renew the car registration" in g[1]
    assert "18:40 in the pages moved 1 Renew the car registration" in g[2]
    assert "09:05 on the command line added 1 Renew the car registration" in g[3]


def test_a_day_is_the_day_on_the_wall_here_and_another_year_is_named(client, conn, at):
    at("00:30", date(2025, 12, 31))
    store.add(conn, "Book the venue", CLI, in_today=True)
    page = client.get("/log").text
    assert days(page) == ["Wednesday 31 December 2025"] and "00:30" in groups(page)[0]


def test_automatic_drift_appears_in_the_log(client, conn, monkeypatch):
    t = store.add(conn, "Forgotten chore", CLI, in_today=True)
    store.open_day(conn, TODAY)
    for k in range(1, 8):
        d = TODAY + timedelta(days=k)
        monkeypatch.setattr(clock, "today", lambda d=d: d)
        store.open_day(conn, d)
    assert store.get(conn, t).in_today is False
    page = client.get("/log").text
    assert "automatically" in page and "went to maybe" in page and "Forgotten chore" in page


def test_an_undo_is_a_change_of_its_own_and_marks_what_it_took_back(client, conn):
    task = store.add(conn, "Renew the car registration", CLI)
    store.act(conn, task, "drop", WEB)
    assert "undone since" not in client.get("/log").text
    store.undo(conn, WEB)
    undo, dropped, added = groups(client.get("/log").text)
    assert "undone 1 Renew the car registration status: dropped → open" in undo
    assert "undone since" in dropped and "undone since" not in undo + added
    store.redo(conn, WEB)
    redo, undo, dropped, added = groups(client.get("/log").text)
    assert "put back 1 Renew the car registration status: open → dropped" in redo
    assert "undone since" in undo and "undone since" not in redo + dropped + added


def test_a_task_whose_making_was_undone_is_named_but_has_no_edit_link(client, conn):
    task = store.add(conn, "Renew the car registration", CLI)
    page = client.get("/log").text
    assert f'<a class="task-name" href="/tasks/{task}/edit?next=log">' in page
    store.undo(conn, CLI)
    page = client.get("/log").text
    assert f"/tasks/{task}/edit" not in page
    assert page.count('<span class="task-name">Renew the car registration</span>') == 2


def test_an_edit_reached_from_the_log_returns_to_it(client, conn):
    task = store.add(conn, "Renew the car registration", CLI)
    form = {"line": "Renew the bike permit #personal", "next": "log"}
    assert client.post(f"/tasks/{task}/edit", form).headers["location"] == "/log"


def test_an_import_is_one_decision_shown_folded(demo):
    with db.session(demo) as conn:
        count = "SELECT count(*) FROM changes WHERE source = 'import'"
        made = conn.execute(count).fetchone()[0]
    page = Client(web.create_app(demo)).get("/log").text
    imported = groups(page)[-1]
    assert f"by an import {made} changes Show all {made}" in imported
    assert made > log.FOLD and page.count("<details>") == 1


def test_a_page_ends_between_two_decisions_and_the_next_goes_further_back(
    client, conn, monkeypatch
):
    for n in range(7):
        task = make(
            conn, f"Stretch {n}", deadline=TODAY, repeat={"every": "day"}, series=store.new_id()
        )
        store.act(conn, task, "done", WEB)
    whole = store.history
    monkeypatch.setattr(store, "history", lambda conn, before=None: whole(conn, before, 5))
    seen, pages, address = [], 0, "/log"
    while address:
        page = client.get(address).text
        found = groups(page)
        assert found and all("2 changes" in group or " added " in group for group in found)
        assert ("The latest changes" in page) == (address != "/log")
        seen += found
        pages += 1
        link = re.search(r'<a[^>]+href="(/log\?before=\d+)"[^>]*>Earlier changes</a>', page)
        address = link[1] if link else None
    assert pages > 2 and len(seen) == 14 and len(set(seen)) == 14


@pytest.mark.parametrize("before", ["", "x", "-3", "1.5", "9" * 30, "٣"])
def test_an_address_that_names_no_change_shows_the_latest(client, conn, before):
    store.add(conn, "Renew the car registration", CLI)
    page = client.get(f"/log?before={before}")
    assert page.status == 200 and len(groups(page.text)) == 1


def test_what_a_task_says_is_shown_as_text_never_as_markup(client, conn):
    task = store.add(conn, "<script>alert(1)</script>", CLI)
    store.edit_line(conn, task, "<b>bold</b>", WEB)
    page = client.get("/log").text
    assert "<script>alert" not in page and "<b>bold" not in page
    assert "&lt;b&gt;bold&lt;/b&gt;" in page and "&lt;script&gt;" in page

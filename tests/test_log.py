"""The audit log page: every change to a task, newest first, with what was there before."""

import re
from datetime import date, timedelta

import pytest

from mono.core import db
from mono.tasks import importer, log, store
from mono.web import app as web
from tests.conftest import TODAY, Client
from tests.test_leaks import assert_clean
from tests.test_lists import make

CLI, WEB = "user:cli", "user:web"


def groups(html: str) -> list[str]:
    """Each decision on the page, as its text with the markup taken out."""
    found = re.findall(r'<li class="group">(.*?)</li>\s*(?=<li class="group">|</ol>\s*</section>)',
                       html, re.S)  # fmt: skip
    return [" ".join(re.sub(r"<[^>]+>", " ", group).split()) for group in found]


def days(html: str) -> list[str]:
    return re.findall(r"<h2>(.*?)</h2>", html)


def test_the_log_is_one_of_the_pages_and_the_bar_at_the_top_leads_to_it(client, conn):
    make(conn, "Renew the car registration", "personal")
    assert '<a href="/log">Audit log</a>' in client.get("/comb").text
    page = client.get("/log")
    assert page.status == 200
    assert '<a href="/log" aria-current="page">Audit log</a>' in page.text


def test_an_empty_log_says_so(client):
    assert "Nothing has changed yet." in client.get("/log").text


def test_every_change_is_there_newest_first_under_its_day(client, conn, at):
    at("09:05", TODAY - timedelta(days=2))
    task = store.add(conn, "Renew the car registration", "personal", CLI, TODAY)
    at("18:40", TODAY - timedelta(days=1))
    store.act(conn, task, "tomorrow", WEB)
    at("07:15")
    store.act(conn, task, "park", WEB)
    at("07:20")
    store.act(conn, task, "today", CLI)
    page = client.get("/log").text
    assert days(page) == ["Monday 21 December", "Sunday 20 December", "Saturday 19 December"]
    assert groups(page) == [
        "07:20 on the command line moved Renew the car registration "
        "day: nothing → 2026-12-21 someday: yes → no",
        "07:15 in the pages put in someday Renew the car registration "
        "day: 2026-12-22 → nothing someday: no → yes",
        "18:40 in the pages moved Renew the car registration day: 2026-12-21 → 2026-12-22",
        "09:05 on the command line added Renew the car registration area: personal day: 2026-12-21",
    ]


def test_a_day_is_the_day_on_the_wall_here_and_another_year_is_named(client, conn, at):
    at("00:30", date(2025, 12, 31))  # still the 30th in UTC
    store.add(conn, "Book the venue", "work", CLI, TODAY)
    page = client.get("/log").text
    assert days(page) == ["Wednesday 31 December 2025"] and "00:30" in groups(page)[0]


def test_an_edit_shows_each_field_as_it_was_and_as_it_became(client, conn):
    task = store.add(conn, "Renew the car registration", "personal", CLI)
    store.edit(conn, task, WEB, text="Renew the bike permit", area="work",
               deadline=TODAY + timedelta(days=3), repeat="every week")  # fmt: skip
    changed = groups(client.get("/log").text)[0]
    assert "changed Renew the bike permit" in changed  # the task is named as it is now
    assert "text: Renew the car registration → Renew the bike permit" in changed
    assert "area: personal → work" in changed
    assert "deadline: nothing → 2026-12-24" in changed
    assert "repeat: nothing → every week on Monday" in changed


def test_a_new_task_shows_what_it_was_made_with_and_nothing_that_says_nothing(client, conn):
    store.add(conn, "Submit the tax return", "personal", CLI, TODAY, TODAY + timedelta(days=5))
    added = groups(client.get("/log").text)[0]
    assert added.endswith(
        "added Submit the tax return area: personal day: 2026-12-21 deadline: 2026-12-26"
    )
    assert_clean(added, "status", "series", "someday", "tags", "came from", "place in the notes")


def test_what_one_decision_changed_is_shown_together(client, conn):
    task = make(conn, "Stretch for ten minutes", "personal", do_on=TODAY,
                repeat={"every": "day"}, series=store.new_id())  # fmt: skip
    store.act(conn, task, "done", WEB)
    closed = groups(client.get("/log").text)[0]
    assert "2 changes" in closed and "in the pages" in closed
    assert closed.index("done Stretch for ten") < closed.index("next one made Stretch for ten")
    assert "day: 2026-12-22" in closed and "repeat: every day" in closed


def test_an_undo_is_a_change_of_its_own_and_marks_what_it_took_back(client, conn):
    task = store.add(conn, "Renew the car registration", "personal", CLI)
    store.act(conn, task, "drop", WEB)
    assert "undone since" not in client.get("/log").text
    store.undo(conn, WEB)
    undo, dropped, added = groups(client.get("/log").text)
    assert "undone Renew the car registration status: dropped → open" in undo
    assert "undone since" in dropped and "undone since" not in undo + added
    store.redo(conn, WEB)
    redo, undo, dropped, added = groups(client.get("/log").text)
    assert "put back Renew the car registration status: open → dropped" in redo
    assert "undone since" in undo and "undone since" not in redo + dropped + added


def test_a_task_whose_making_was_undone_is_named_but_has_no_page_to_go_to(client, conn):
    task = store.add(conn, "Renew the car registration", "personal", CLI)
    page = client.get("/log").text
    assert f'<a class="task" href="/tasks/{task}/edit?next=log">' in page
    store.undo(conn, CLI)
    page = client.get("/log").text
    assert f"/tasks/{task}/edit" not in page
    assert page.count('<span class="task">Renew the car registration</span>') == 2


def test_an_edit_reached_from_the_log_returns_to_it(client, conn):
    task = store.add(conn, "Renew the car registration", "personal", CLI)
    form = {"text": "Renew the bike permit", "area": "personal", "deadline": "", "next": "log"}
    assert client.post(f"/tasks/{task}/edit", form).headers["location"] == "/log"


def test_an_import_is_one_decision_shown_folded(demo, client):
    home, _ = demo
    with db.session(home) as conn:
        made = importer.apply(conn, importer.plan(conn, importer.settings(home)))
    page = Client(web.create_app(home)).get("/log").text
    imported = groups(page)[0]
    assert f"by an import from the notes {made} changes Show all {made}" in imported
    assert made > log.FOLD and page.count("<details>") == 1  # nothing else on it is folded
    assert re.search(r"came from: daily/\d{8}\.md:\d+", imported)


def test_a_page_ends_between_two_decisions_and_the_next_goes_further_back(
    client, conn, monkeypatch
):
    for n in range(7):  # two decisions each: one change to make it, two to close it
        task = make(conn, f"Stretch {n}", do_on=TODAY, repeat={"every": "day"},
                    series=store.new_id())  # fmt: skip
        store.act(conn, task, "done", WEB)
    whole = store.history
    monkeypatch.setattr(  # a page of about five changes, so that this log is several pages
        store, "history", lambda conn, area=None, before=None: whole(conn, area, before, 5)
    )
    seen, pages, address = [], 0, "/log"
    while address:
        page = client.get(address).text
        found = groups(page)
        # No decision is cut in two: closing a task and making the next are on one page.
        assert found and all("2 changes" in group or " added " in group for group in found)
        assert ("The latest changes" in page) == (address != "/log")
        seen += found
        pages += 1
        link = re.search(r'<a href="(/log\?before=\d+)">Earlier changes</a>', page)
        address = link[1] if link else None
    assert pages > 2 and len(seen) == 14 and len(set(seen)) == 14


def test_the_log_is_read_from_its_end_by_number_and_never_counted_through(conn):
    tasks = [store.add(conn, f"Task {n}", "work", CLI) for n in range(30)]
    asked = {"area": None, "before": 10, "about": 5, "grp": "one"}
    plans = {
        sql: " ".join(r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, asked))
        for sql in (store._LATEST, store._REST_OF_GROUP)
    }
    assert "SEARCH changes USING INTEGER PRIMARY KEY (rowid<?)" in plans[store._LATEST]
    assert "SEARCH changes USING INDEX changes_by_group (grp=?" in plans[store._REST_OF_GROUP]
    assert all("TEMP B-TREE" not in plan for plan in plans.values())  # and never sorted after
    assert [row["seq"] for row in store.history(conn, None, 11, 3)] == [10, 9, 8]
    assert store.earlier(conn, 2) and not store.earlier(conn, 1) and len(tasks) == 30


@pytest.mark.parametrize("before", ["", "x", "-3", "1.5", "9" * 30, "٣"])
def test_an_address_that_names_no_change_shows_the_latest(client, conn, before):
    store.add(conn, "Renew the car registration", "personal", CLI)
    page = client.get(f"/log?before={before}")
    assert page.status == 200 and len(groups(page.text)) == 1


def test_the_area_switch_applies_to_the_log_too(client, conn):
    store.add(conn, "Prepare the board pack", "work", CLI)
    store.add(conn, "Renew the car registration", "personal", CLI)
    client.post("/area", {"area": "work", "next": "log"})
    page = client.get("/log").text
    assert "Prepare the board pack" in page and "Renew the car registration" not in page


def test_what_a_task_says_is_shown_as_text_never_as_markup(client, conn):
    task = store.add(conn, "<script>alert(1)</script>", "work", CLI)
    store.edit(conn, task, WEB, text="<b>bold</b>", area="work", deadline=None)
    page = client.get("/log").text
    assert "<script>alert" not in page and "<b>bold" not in page
    assert "&lt;b&gt;bold&lt;/b&gt;" in page and "&lt;script&gt;" in page


def test_a_kind_or_a_value_this_mono_did_not_write_is_shown_as_it_is(conn):
    task = store.new_id()
    odd = store.fields("Imported elsewhere", "work", repeat="not a rule", tags="nor a list")
    store.write(conn, [(task, "merge", odd)], CLI)
    (_, (group,)), = log.page(conn).days  # fmt: skip
    assert group.entries[0].did == "merge"
    assert ("repeat", None, "not a rule") in group.entries[0].fields


def test_the_line_for_the_log_names_its_route_and_nothing_of_what_it_showed(home, conn):
    store.add(conn, "mzqsecret in a task", "work", CLI)
    lines: list[str] = []
    page = Client(web.create_app(home, lines.append)).get("/log?before=99&mzqsecret=1")
    assert page.status == 200 and "mzqsecret in a task" in page.text
    assert len(lines) == 1 and "/{page}" in lines[0]
    assert_clean(lines[0], "mzqsecret", "before", "99", "log")

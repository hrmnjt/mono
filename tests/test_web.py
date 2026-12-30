"""The web app, through its HTTP endpoints: one page, three places, one bar, settings & flags."""

import gzip
import re
from datetime import timedelta

from mono.core import safe
from mono.tasks import settings as cfg
from mono.tasks import store
from tests.conftest import TODAY
from tests.test_places import make


def texts(html: str) -> list[str]:
    return re.findall(r'<span class="ink">(.*?)</span>', html)


# --- the main page: three places, bubbled up, calendar, one bar, no tabs -------------


def test_root_renders_one_page_with_three_places_bubbled_up_and_calendar(client, conn):
    make(conn, "Today task", do_on=TODAY, tags=["work"])
    make(conn, "Week task", do_on=TODAY + timedelta(days=2), tags=["personal"])
    make(conn, "Maybe task", parked=True, tags=["ideas"])

    page = client.get("/")
    assert page.status == 200
    html = page.text
    assert 'id="today"' in html
    assert 'id="week"' in html
    assert 'id="maybe"' in html
    assert 'id="bubbled"' in html
    assert 'id="cal"' in html
    assert 'id="say-box"' in html
    assert 'id="keys"' in html
    assert 'id="settings"' in html
    # No tabs, no undo button in header, no footer.
    assert "nav.pages" not in html
    assert "<footer" not in html
    assert "Today task" in html and "Week task" in html and "Maybe task" in html


def test_adding_via_one_line_bar_handles_dates_hard_dates_tags_steps_and_done(client, conn):
    resp = client.post("/tasks", {"line": "Book the flights >fri !12 mar #work #travel"})
    assert resp.status == 303 and resp.headers["location"] == "/"
    tasks = store.all_tasks(conn)
    assert len(tasks) == 1
    t = tasks[0]
    assert t.text == "Book the flights"
    assert t.do_on.isoformat() == "2026-12-25"
    assert t.deadline.isoformat() == "2027-03-12"
    assert t.tags == ("work", "travel")

    # Add a step using `- ...` with context_task_id
    resp2 = client.post("/tasks", {"line": "- Compare airlines", "context_task_id": t.id})
    assert resp2.status == 303
    assert [(s.text, s.done) for s in store.get(conn, t.id).steps] == [("Compare airlines", False)]

    # Log something already done with `x ...`
    resp3 = client.post("/tasks", {"line": "x Sent the invite #work"})
    assert resp3.status == 303
    done = [x for x in store.all_tasks(conn) if x.status == "done"]
    assert len(done) == 1 and done[0].text == "Sent the invite" and done[0].closed_on == TODAY


def test_adding_while_filtered_to_a_tag_inherits_that_tag(client, conn):
    client.post("/tasks", {"line": "Call the dentist", "default_tags": "personal"})
    t = store.all_tasks(conn)[0]
    assert t.tags == ("personal",)


def test_actions_today_now_due_done_reopen_and_edit(client, conn):
    t = make(
        conn, "Call the bank", do_on=TODAY - timedelta(days=3), touched_on=TODAY - timedelta(days=3)
    )
    # Still today refreshes touched_on
    assert client.post(f"/tasks/{t}/act", {"action": "today"}).status == 303
    assert store.get(conn, t).do_on == TODAY and store.get(conn, t).touched_on == TODAY

    # Pin as Now
    assert client.post(f"/tasks/{t}/act", {"action": "now"}).status == 303
    assert store.get(conn, t).pinned is True

    # Due with natural words + hard date
    assert client.post(f"/tasks/{t}/act", {"action": "due", "when": "fri!"}).status == 303
    moved = store.get(conn, t)
    assert moved.do_on.isoformat() == "2026-12-25"
    assert moved.deadline.isoformat() == "2026-12-25"
    assert moved.pinned is False

    # Due -> maybe
    assert client.post(f"/tasks/{t}/act", {"action": "due", "when": "maybe"}).status == 303
    assert store.get(conn, t).parked is True

    # Done & reopen
    client.post(f"/tasks/{t}/act", {"action": "today"})
    client.post(f"/tasks/{t}/act", {"action": "done"})
    assert store.get(conn, t).status == "done"
    client.post(f"/tasks/{t}/act", {"action": "done"})  # done on a done line reopens
    assert store.get(conn, t).status == "open"

    # Edit via one line, then empty line drops (removes) it
    client.post(f"/tasks/{t}/edit", {"line": "Call the credit union #money"})
    edited = store.get(conn, t)
    assert edited.text == "Call the credit union" and edited.tags == ("money",)
    client.post(f"/tasks/{t}/edit", {"line": "   "})
    assert store.get(conn, t).status == "dropped"


def test_step_endpoints_add_toggle_edit_and_remove(client, conn):
    t = make(conn, "Plan trip", do_on=TODAY)
    client.post(f"/tasks/{t}/steps", {"text": "Book train"})
    step = store.get(conn, t).steps[0]
    assert step.text == "Book train" and step.done is False

    client.post(f"/tasks/{t}/steps/{step.id}/toggle")
    assert store.get(conn, t).steps[0].done is True

    client.post(f"/tasks/{t}/steps/{step.id}/edit", {"text": "Book sleeper train"})
    assert store.get(conn, t).steps[0].text == "Book sleeper train"

    client.post(f"/tasks/{t}/steps/{step.id}/edit", {"text": ""})
    assert store.get(conn, t).steps == ()


def test_find_uses_post_and_matches_words_tags_numbers_steps_and_done_earlier(client, conn):
    t1 = make(conn, "Buy oat milk", do_on=TODAY, tags=["groceries"])
    store.add_step(conn, t1, "Check fridge first", "user:web")
    make(conn, "File quarterly taxes", do_on=TODAY, tags=["money"])
    make(
        conn,
        "Old closed task",
        status="done",
        do_on=TODAY - timedelta(days=5),
        closed_on=TODAY - timedelta(days=5),
    )

    # Find by tag
    r_tag = client.post("/find", {"q": "#mon"})
    assert r_tag.status == 200
    assert "File quarterly taxes" in r_tag.text and "Buy oat milk" not in r_tag.text

    # Find by step word
    r_step = client.post("/find", {"q": "fridge"})
    assert "Buy oat milk" in r_step.text and "File quarterly taxes" not in r_step.text

    # Find by short task number
    num = store.get(conn, t1).num
    r_num = client.post("/find", {"q": str(num)})
    assert "Buy oat milk" in r_num.text and "File quarterly taxes" not in r_num.text

    # Find includes Done earlier
    r_past = client.post("/find", {"q": "closed"})
    assert "Done earlier" in r_past.text and "Old closed task" in r_past.text


def test_calendar_day_view_shows_that_day_alone(client, conn):
    tomorrow = TODAY + timedelta(days=1)
    make(conn, "Today only", do_on=TODAY)
    make(conn, "Tomorrow only", do_on=tomorrow)
    page = client.get(f"/?day={tomorrow.isoformat()}").text
    assert 'id="day"' in page
    assert "Tomorrow only" in page and "Today only" not in page


def test_settings_and_feature_flags_endpoints(client, conn):
    assert 'data-palette="nord"' in client.get("/").text
    assert client.post("/settings", {"key": "life", "value": "12"}).status == 303
    assert cfg.values(conn)["life"] == 12
    assert client.post("/settings", {"key": "palette", "value": "1"}).status == 303
    assert cfg.palette_attr(conn) == "gruvbox"
    assert 'data-palette="gruvbox"' in client.get("/").text
    assert client.post("/settings", {"key": "theme", "value": "2"}).status == 303
    dark_page = client.get("/").text
    assert 'class="no-js dark"' in dark_page and 'data-theme="dark"' in dark_page
    assert client.post("/settings", {"flag": "dim", "on": "0"}).status == 303
    assert cfg.flags(conn)["dim"] is False
    assert "off-dim" in client.get("/").text

    assert client.post("/settings", {"reset": "1"}).status == 303
    assert cfg.values(conn)["life"] == 7 and cfg.flags(conn)["dim"] is True
    assert cfg.palette_attr(conn) == "nord"


def test_prefer_headers_for_queued_script_writes(client, conn):
    t = make(conn, "Fast write", do_on=TODAY)
    minimal = client.post(
        f"/tasks/{t}/act", {"action": "done"}, headers={"prefer": "return=minimal"}
    )
    assert (minimal.status, minimal.text) == (204, "")
    assert minimal.headers["cache-control"] == "no-store"

    rep = client.post("/undo", {}, headers={"prefer": "return=representation"})
    assert rep.status == 200 and rep.headers["content-location"] == "/"
    assert 'id="desk"' in rep.text and "Fast write" in rep.text


def test_audit_log_is_a_standalone_page_and_closed_page_is_gone(client, conn):
    t = make(conn, "Closed item", do_on=TODAY)
    client.post(f"/tasks/{t}/act", {"action": "done"})
    main = client.get("/").text
    assert 'href="/log"' in main
    assert 'href="/closed"' not in main
    assert client.get("/closed").status == 404

    log_page = client.get("/log")
    assert log_page.status == 200 and "Closed item" in log_page.text


def test_a_page_is_sent_packed_small_and_escapes_html(client, conn):
    make(conn, 'See <script>alert(1)</script> & "now"', do_on=TODAY)
    for n in range(25):
        make(conn, f"Task number {n}", do_on=TODAY)
    plain = client.get("/")
    assert "<script>alert" not in plain.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in plain.text
    packed = client.get("/", headers={"accept-encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip"
    assert gzip.decompress(packed.body).decode() == plain.text


def test_no_page_loads_or_posts_to_another_host_or_uses_inline_scripts_or_styles(client, conn):
    t = make(conn, "With a link https://example.com/form", do_on=TODAY)
    for url in ("/", "/log", f"/tasks/{t}/edit", "/nowhere"):
        html = client.get(url).text
        targets = re.findall(r'(?:src|href|action)="([^"]*)"', html)
        assert targets, url
        assert all(target.startswith("/") and not target.startswith("//") for target in targets)
        assert "<style" not in html and "onclick" not in html and "<script>" not in html


def test_a_failure_behind_a_page_shows_the_safe_error_page(client, conn, home):
    make(conn, "Private secret task", do_on=TODAY)
    conn.execute("ALTER TABLE tasks RENAME COLUMN text TO body")
    resp = client.get("/")
    assert resp.status == 500
    assert "Private secret task" not in resp.text
    assert re.search(r"unexpected \w+Error at mono/tasks/", resp.text)
    assert safe.journal(home)[-1]["where"] == "web"

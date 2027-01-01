"""The web app, through its HTTP endpoints: Today & Maybe, 1 deadline, Golden Tickets, settings."""

import gzip
import json
import re
from datetime import timedelta

from mono.core import safe
from mono.tasks import settings as cfg
from mono.tasks import store
from mono.web import app as web
from tests.conftest import TODAY, Client
from tests.test_places import make


def texts(html: str) -> list[str]:
    return re.findall(r'<span class="ink">(.*?)</span>', html)


# --- the main page: two places, bubbled up, calendar, one bar, no tabs ---------------


def test_root_renders_one_page_with_two_places_bubbled_up_and_calendar(client, conn):
    make(conn, "Today task", in_today=True, tags=["work"])
    make(conn, "Maybe task", deadline=TODAY + timedelta(days=2), tags=["personal"])
    make(conn, "Undated idea", tags=["ideas"])

    page = client.get("/")
    assert page.status == 200
    html = page.text
    assert 'id="today"' in html
    assert 'id="week"' not in html
    assert 'id="maybe"' in html
    assert 'id="bubbled"' in html
    assert 'id="cal"' in html
    assert 'id="say-box"' in html
    assert 'data-do="keys"' in html
    assert 'id="keys"' not in html
    assert 'id="settings"' in html
    # No tabs, no undo button in header, no footer.
    assert "nav.pages" not in html
    assert "<footer" not in html
    assert "Today task" in html and "Maybe task" in html and "Undated idea" in html


def test_adding_via_one_line_bar_handles_maybe_today_deadlines_tags_steps_and_done(client, conn):
    resp = client.post("/tasks", {"line": "Book the flights >20270312 #work #travel"})
    assert resp.status == 303 and resp.headers["location"] == "/"
    tasks = store.all_tasks(conn)
    assert len(tasks) == 1
    t = tasks[0]
    assert t.text == "Book the flights"
    assert t.in_today is False
    assert t.deadline.isoformat() == "2027-03-12"
    assert t.tags == ("work", "travel")

    # Add straight to Today with `>today`
    resp_today = client.post("/tasks", {"line": "Call dentist >today"})
    assert resp_today.status == 303
    assert [x for x in store.all_tasks(conn) if x.text == "Call dentist"][0].in_today is True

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
    assert t.tags == ("personal",) and t.in_today is False


def test_actions_today_golden_due_maybe_done_reopen_and_edit(client, conn):
    t = make(conn, "Call the bank", in_today=True, touched_on=TODAY - timedelta(days=3))
    # Still today refreshes touched_on
    assert client.post(f"/tasks/{t}/act", {"action": "today"}).status == 303
    assert store.get(conn, t).in_today is True and store.get(conn, t).touched_on == TODAY

    # Toggle Golden Ticket
    assert client.post(f"/tasks/{t}/act", {"action": "golden"}).status == 303
    assert store.get(conn, t).golden is True
    assert client.post(f"/tasks/{t}/act", {"action": "golden"}).status == 303
    assert store.get(conn, t).golden is False

    # Set deadline with natural words
    assert client.post(f"/tasks/{t}/act", {"action": "due", "when": "fri"}).status == 303
    moved = store.get(conn, t)
    assert moved.deadline.isoformat() == "2026-12-25"

    # Send to Maybe preserves deadline
    assert client.post(f"/tasks/{t}/act", {"action": "maybe"}).status == 303
    parked = store.get(conn, t)
    assert parked.in_today is False and parked.deadline.isoformat() == "2026-12-25"

    # Clear deadline via `p` -> `clear`
    assert client.post(f"/tasks/{t}/act", {"action": "due", "when": "clear"}).status == 303
    assert store.get(conn, t).deadline is None

    # Done & reopen
    client.post(f"/tasks/{t}/act", {"action": "today"})
    client.post(f"/tasks/{t}/act", {"action": "done"})
    assert store.get(conn, t).status == "done"
    client.post(f"/tasks/{t}/act", {"action": "done"})  # done on a done line reopens
    assert store.get(conn, t).status == "open"

    # Edit via one line, then empty line drops (removes) it
    client.post(f"/tasks/{t}/edit", {"line": "Call the credit union >today #money"})
    edited = store.get(conn, t)
    assert edited.text == "Call the credit union" and edited.tags == ("money",) and edited.in_today
    client.post(f"/tasks/{t}/edit", {"line": "   "})
    assert store.get(conn, t).status == "dropped"


def test_step_endpoints_add_toggle_edit_and_remove(client, conn):
    t = make(conn, "Plan trip", in_today=True)
    client.post(f"/tasks/{t}/steps", {"text": "Book train"})
    step = store.get(conn, t).steps[0]
    assert step.text == "Book train" and step.done is False

    client.post(f"/tasks/{t}/steps/{step.id}/toggle")
    assert store.get(conn, t).steps[0].done is True

    client.post(f"/tasks/{t}/steps/{step.id}/edit", {"text": "Book sleeper train"})
    assert store.get(conn, t).steps[0].text == "Book sleeper train"

    client.post(f"/tasks/{t}/steps/{step.id}/edit", {"text": ""})
    assert store.get(conn, t).steps == ()


def test_find_uses_post_and_matches_words_tags_golden_numbers_steps_and_done_earlier(client, conn):
    t1 = make(conn, "Buy oat milk", in_today=True, golden=True, tags=["groceries"])
    store.add_step(conn, t1, "Check fridge first", "user:web")
    make(conn, "File quarterly taxes", in_today=True, tags=["money"])
    make(
        conn,
        "Old closed task",
        status="done",
        closed_on=TODAY - timedelta(days=5),
    )

    # Find by tag
    r_tag = client.post("/find", {"q": "#mon"})
    assert r_tag.status == 200
    assert "File quarterly taxes" in r_tag.text and "Buy oat milk" not in r_tag.text

    # Find Golden Tickets via `*`
    r_gold = client.post("/find", {"q": "*"})
    assert "Buy oat milk" in r_gold.text and "File quarterly taxes" not in r_gold.text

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
    make(conn, "Today only", in_today=True)
    make(conn, "Tomorrow only", deadline=tomorrow)
    page = client.get(f"/?day={tomorrow.isoformat()}").text
    assert 'id="day"' in page
    assert "Tomorrow only" in page and "Today only" not in page


def test_settings_endpoints(client, conn):
    home = client.get("/").text
    assert 'class="no-js dark"' in home and 'data-palette="nord"' in home
    assert client.post("/settings", {"key": "life", "value": "14"}).status == 303
    assert cfg.values(conn)["life"] == 14
    assert client.post("/settings", {"key": "life", "value": "12"}).status == 303
    assert cfg.values(conn)["life"] == 14  # snapped to nearest dial stop
    assert client.post("/settings", {"key": "palette", "value": "1"}).status == 303
    assert cfg.palette_attr(conn) == "gruvbox"
    assert 'data-palette="gruvbox"' in client.get("/").text

    assert client.post("/settings", {"reset": "1"}).status == 303
    assert cfg.values(conn)["life"] == 7
    assert cfg.palette_attr(conn) == "nord"


def test_prefer_headers_for_queued_script_writes(client, conn):
    t = make(conn, "Fast write", in_today=True)
    minimal = client.post(
        f"/tasks/{t}/act", {"action": "done"}, headers={"prefer": "return=minimal"}
    )
    assert (minimal.status, minimal.text) == (204, "")
    assert minimal.headers["cache-control"] == "no-store"

    rep = client.post("/undo", {}, headers={"prefer": "return=representation"})
    assert rep.status == 200 and rep.headers["content-location"] == "/"
    assert 'id="desk"' in rep.text and "Fast write" in rep.text


def test_audit_log_is_a_standalone_page_and_closed_page_is_gone(client, conn):
    t = make(conn, "Closed item", in_today=True)
    client.post(f"/tasks/{t}/act", {"action": "done"})
    main = client.get("/").text
    assert 'href="/log"' in main
    assert 'href="/closed"' not in main
    assert client.get("/closed").status == 404

    log_page = client.get("/log")
    assert log_page.status == 200 and "Closed item" in log_page.text


def test_a_page_is_sent_packed_small_and_escapes_html(client, conn):
    make(conn, 'See <script>alert(1)</script> & "now"', in_today=True)
    for n in range(25):
        make(conn, f"Task number {n}", in_today=True)
    plain = client.get("/")
    assert "<script>alert" not in plain.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in plain.text
    packed = client.get("/", headers={"accept-encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip"
    assert gzip.decompress(packed.body).decode() == plain.text


def test_no_page_loads_or_posts_to_another_host_or_uses_inline_scripts_or_styles(client, conn):
    t = make(conn, "With a link https://example.com/form", in_today=True)
    for url in ("/", "/log", f"/tasks/{t}/edit", "/nowhere"):
        html = client.get(url).text
        targets = re.findall(r'(?:src|href|action)="([^"]*)"', html)
        assert targets, url
        assert all(target.startswith("/") and not target.startswith("//") for target in targets)
        assert "<style" not in html and "onclick" not in html and "<script>" not in html


def test_pwa_manifest_icons_and_theme_color(client, conn):
    page = client.get("/")
    assert page.status == 200
    html = page.text
    assert '<link rel="manifest" href="/manifest.webmanifest">' in html
    assert '<meta name="theme-color" content="#2e3440">' in html
    assert '<meta name="mobile-web-app-capable" content="yes">' in html
    assert '<meta name="apple-mobile-web-app-capable" content="yes">' in html
    assert '<meta name="apple-mobile-web-app-title" content="mono">' in html
    assert re.search(r'<link rel="apple-touch-icon" href="/static/apple-touch-icon\.png\?v=', html)

    # Switching palette updates the theme-color meta tag on rendered pages too.
    assert client.post("/settings", {"key": "palette", "value": "1"}).status == 303
    assert '<meta name="theme-color" content="#282828">' in client.get("/").text
    assert '<meta name="theme-color" content="#282828">' in client.get("/log").text

    # Manifest is valid JSON with standalone display and versioned icons.
    manifest_resp = client.get("/manifest.webmanifest")
    assert manifest_resp.status == 200
    assert manifest_resp.headers["content-type"] == "application/manifest+json; charset=utf-8"
    assert manifest_resp.headers["cache-control"] == "no-store"
    manifest = json.loads(manifest_resp.text)
    assert manifest["id"] == "/"
    assert manifest["name"] == "mono"
    assert manifest["short_name"] == "mono"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["background_color"] == "#2e3440"
    assert manifest["theme_color"] == "#2e3440"

    icons = {(i["sizes"], i["type"], i["purpose"]): i["src"] for i in manifest["icons"]}
    assert ("any", "image/svg+xml", "any") in icons
    assert ("192x192", "image/png", "any") in icons
    assert ("512x512", "image/png", "any") in icons
    assert ("512x512", "image/png", "maskable") in icons
    for (_sizes, kind, _purpose), src in icons.items():
        assert re.fullmatch(r"/static/[\w.-]+\?v=[0-9a-f]+", src)
        fetched = client.get(src)
        assert fetched.status == 200
        assert fetched.headers["cache-control"] == "private, max-age=31536000, immutable"
        if kind == "image/png":
            assert fetched.body.startswith(b"\x89PNG\r\n\x1a\n")
        else:
            assert "<svg" in fetched.text

    # Real ICO favicon at /favicon.ico and PNG apple-touch-icon.
    ico = client.get("/favicon.ico")
    assert ico.status == 200
    assert ico.headers["content-type"] == "image/x-icon"
    assert ico.body.startswith(b"\x00\x00\x01\x00")

    touch = re.search(r'href="(/static/apple-touch-icon\.png\?v=[0-9a-f]+)"', html)
    assert touch and client.get(touch[1]).body.startswith(b"\x89PNG\r\n\x1a\n")


def test_server_boot_token_changes_on_restart_and_boot_endpoint_is_silent(home):
    lines: list[str] = []
    first = Client(web.create_app(home, lines.append))
    page = first.get("/")
    boot_one = page.headers["x-mono-boot"]
    assert re.fullmatch(r"[0-9a-f]{16}", boot_one)
    assert f'data-boot="{boot_one}"' in page.text
    assert 'id="swapped"' in page.text
    assert 'id="swapped"' in first.get("/log").text

    # /boot answers 204 with the live boot token, no-store, and stays quiet in request logs.
    lines.clear()
    ping = first.get("/boot")
    assert (ping.status, ping.text) == (204, "")
    assert ping.headers["x-mono-boot"] == boot_one
    assert ping.headers["cache-control"] == "no-store"
    assert lines == []

    # Versioned static assets stay immutable and omit the transient boot header.
    script = re.search(r'src="(/static/app\.js\?v=[0-9a-f]+)"', page.text)
    assert script and "x-mono-boot" not in first.get(script[1]).headers

    # A restarted server produces a fresh boot token.
    second = Client(web.create_app(home))
    boot_two = second.get("/boot").headers["x-mono-boot"]
    assert re.fullmatch(r"[0-9a-f]{16}", boot_two) and boot_two != boot_one


def test_a_failure_behind_a_page_shows_the_safe_error_page(client, conn, home):
    make(conn, "Private secret task", in_today=True)
    conn.execute("ALTER TABLE tasks RENAME COLUMN text TO body")
    resp = client.get("/")
    assert resp.status == 500
    assert "Private secret task" not in resp.text
    assert re.search(r"unexpected \w+Error at mono/tasks/", resp.text)
    assert safe.journal(home)[-1]["where"] == "web"

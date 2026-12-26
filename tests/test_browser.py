"""The pages in a real browser: every key, and every form with the script switched off.

The other tests reach the app through its HTTP endpoints. The keyboard script only runs
in a browser, and a browser sends a form in its own way, so this module drives the real
server with a real one. It is opt-in: it needs Playwright, which a plain `uv sync` does
not install, and a browser for it to start.

    uv run --group browser playwright install chromium    # once; this downloads a browser
    uv run --group browser pytest tests/test_browser.py

To use a browser that is already on the machine, put its path in MONO_TEST_BROWSER.
Without Playwright or without a browser, every test here is skipped and says why.
"""

import asyncio
import os
import re
import threading
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from mono.core import db
from mono.tasks import importer
from mono.time import spans
from mono.web import app as web
from tests.conftest import TODAY

NO_PLAYWRIGHT = (
    "Playwright is not installed, so the pages were not tried in a real browser. "
    "To try them: uv run --group browser pytest tests/test_browser.py"
)
NO_START = (
    "Playwright is installed but did not start on this machine, so the pages were not tried in "
    "a real browser"
)
NO_BROWSER = (
    "Playwright found no browser to start, so the pages were not tried in one. Fetch one with "
    "`uv run --group browser playwright install chromium`, or set MONO_TEST_BROWSER to the path "
    "of a browser on this machine"
)
playwright = pytest.importorskip("playwright.sync_api", reason=NO_PLAYWRIGHT)
expect = playwright.expect

# The browser's own note about an answer it did not like, such as the 400 for an edit the
# app refuses. Anything else on the console, or any error in the script, fails the test.
ITS_OWN_NOTE = "Failed to load resource"


@pytest.fixture(scope="module")
def browser():
    try:
        started = playwright.sync_playwright().start()
    except Exception:  # its own driver would not run here
        pytest.skip(NO_START)
    try:
        browser = started.chromium.launch(executable_path=os.environ.get("MONO_TEST_BROWSER"))
    except playwright.Error:
        started.stop()
        pytest.skip(NO_BROWSER)
    yield browser
    browser.close()
    started.stop()


class Late:
    """The app, answering late: what a tunnel, or a phone far from home, makes of it."""

    def __init__(self, app) -> None:
        self.app, self.seconds = app, 0.0

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            await asyncio.sleep(self.seconds)
        await self.app(scope, receive, send)


@pytest.fixture
def site(demo):
    """The real server, on a free loopback port, with the demo's tasks imported."""
    home, _ = demo
    with db.session(home) as conn:
        importer.apply(conn, importer.plan(conn, importer.settings(home)))
    server = web.server(home, port=0)
    late = server.config.app = Late(server.config.app)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    patience = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < patience, "the server did not start"
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]

    def stop() -> None:
        server.should_exit = True
        thread.join(timeout=10)

    def answer_after(seconds: float) -> None:
        late.seconds = seconds

    yield SimpleNamespace(url=f"http://{web.HOST}:{port}", stop=stop, answer_after=answer_after)
    stop()


@pytest.fixture
def asked() -> list[str]:
    """Every address the browser asked for during the test."""
    return []


@pytest.fixture
def errors() -> list[str]:
    """Every error the pages reported during the test."""
    return []


@pytest.fixture
def new_page(browser, site, asked, errors):
    """Open a page of the app, with the script or without it.

    When the test is over, nothing may have gone wrong in a page, and nothing may have
    been asked of any host but the app itself.
    """
    contexts = []

    def new_page(script: bool = True):
        context = browser.new_context(base_url=site.url, java_script_enabled=script)
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(5_000)
        page.on("request", lambda request: asked.append(request.url))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda said: said.type == "error" and errors.append(said.text))
        return page

    yield new_page
    for context in contexts:
        context.close()
    assert [error for error in errors if ITS_OWN_NOTE not in error] == []
    assert asked and all(address.startswith(site.url + "/") for address in asked)


@pytest.fixture
def page(new_page):
    """The comb, with the script running and the focus on its first row."""
    page = new_page()
    page.goto("/")
    expect(page.locator(".row.focus")).to_have_count(1)
    return page


def left(page) -> int:
    """How many rows the comb says are left to decide."""
    return int(page.locator("#left").inner_text())


def expect_left(page, count: int) -> None:
    expect(page.locator("#left")).to_have_text(str(count))


def tab_count(page, name: str) -> int:
    return int(page.locator(f'nav.pages a[href="/{name}"] .count').inner_text())


def expect_tab(page, name: str, count: int) -> None:
    """The count beside a list's name. It is the app's own, so it waits for the app's answer."""
    expect(page.locator(f'nav.pages a[href="/{name}"] .count')).to_have_text(str(count))


def caught_up(page) -> None:
    """Wait until everything the keys decided has reached the app and the page shows it."""
    expect(page.locator("html.sending")).to_have_count(0)


def flash(page):
    return page.locator(".flash[role=status]")


# --- the comb and its keys -----------------------------------------------------------


def test_the_start_page_is_the_comb_with_the_focus_on_its_first_row(page):
    expect(page).to_have_url("/comb")
    expect(page.locator("html")).not_to_have_class("no-js")  # the script ran
    expect(page.locator(".row").first).to_have_class("row focus")
    expect(page.locator(".actions:visible")).to_have_count(1)  # only that row shows its buttons


def test_j_and_k_move_the_focus(page):
    focused = page.locator(".row.focus .text")
    first, second = (page.locator(".row .text").nth(n).inner_text() for n in (0, 1))
    page.keyboard.press("j")
    expect(focused).to_have_text(second)
    page.keyboard.press("k")
    expect(focused).to_have_text(first)
    page.keyboard.press("k")  # there is nothing above the first row
    expect(focused).to_have_text(first)
    expect(page.locator(".row.focus")).to_have_count(1)


def test_one_key_decides_the_focused_row_and_the_focus_moves_on(page):
    start = left(page)
    before = {name: tab_count(page, name) for name in ("today", "later", "someday")}
    texts = page.locator(".row .text").all_inner_texts()

    page.keyboard.press("1")  # tomorrow
    expect_left(page, start - 1)
    expect(page.locator(".row.focus .text")).to_have_text(texts[1])  # the next row has the focus
    page.keyboard.press("u")
    expect_left(page, start)
    expect(flash(page)).to_have_text(f"Undid move: “{texts[0]}”.")
    expect(page.locator(".row.focus .text")).to_have_text(texts[0])
    page.keyboard.press("U")  # redo: the move is back, and so is the count
    expect_left(page, start - 1)
    expect(flash(page)).to_have_text(f"Redid move: “{texts[0]}”.")
    expect(page.locator("#redo")).to_have_count(0)
    page.keyboard.press("U")  # nothing more to put back: the key has nothing to press
    expect_left(page, start - 1)
    page.keyboard.press("u")
    expect_left(page, start)
    expect(page.locator("#redo")).to_have_count(1)
    expect(page.locator(".row.focus .text")).to_have_text(texts[0])

    for gone, key in enumerate("twmsdx", start=1):  # one row each, from the top
        page.keyboard.press(key)
        expect_left(page, start - gone)
        expect(page).to_have_url("/comb")
    expect_tab(page, "today", before["today"] + 1)  # t
    expect_tab(page, "later", before["later"] + 2)  # w and m
    expect_tab(page, "someday", before["someday"] + 1)  # s
    caught_up(page)
    page.goto("/closed")
    closed = page.locator(".row")
    expect(closed.filter(has_text=texts[4]).locator(".when").first).to_contain_text("done")
    expect(closed.filter(has_text=texts[5]).locator(".when").first).to_contain_text("dropped")


def test_p_picks_a_day(page):
    start = left(page)
    picker = page.locator(".row.focus form.pick input[type=date]")
    expect(picker).to_be_hidden()
    page.keyboard.press("p")
    expect(picker).to_be_focused()
    page.keyboard.press("Escape")
    expect(picker).to_be_hidden()
    page.keyboard.press("p")
    picker.fill((TODAY + timedelta(days=45)).isoformat())
    page.keyboard.press("Enter")
    expect_left(page, start - 1)


def test_a_held_key_acts_once(page):
    start = left(page)
    for _ in range(6):  # the first press, then what a held key sends
        page.keyboard.down("d")
    page.keyboard.up("d")
    expect_left(page, start - 1)
    page.wait_for_timeout(300)
    assert left(page) == start - 1


def test_two_keys_with_no_pause_never_act_on_the_same_row_twice(page):
    start, later = left(page), tab_count(page, "later")
    page.keyboard.press("w")
    page.keyboard.press("w")
    expect_left(page, start - 2)  # the first row went with its key, so the second has the next
    caught_up(page)
    expect_tab(page, "comb", start - 2)
    expect_tab(page, "later", later + 2)
    expect(flash(page)).to_have_count(0)  # nothing was sent for a row that had gone


def test_a_decision_shows_at_once_however_late_the_app_answers(page, site):
    start = left(page)
    texts = page.locator(".row .text").all_inner_texts()
    site.answer_after(1.5)
    page.keyboard.press("d")
    # Long before the app has answered: the row is gone, the next has the focus, and the
    # count of what is left has moved.
    expect(page.locator(".row.focus .text")).to_have_text(texts[1], timeout=300)
    expect(page.locator("#left")).to_have_text(str(start - 1), timeout=300)
    expect(page.locator(".row:visible .text").first).to_have_text(texts[1], timeout=300)
    assert tab_count(page, "comb") == start  # the app's own count has not come yet
    expect(page.locator("#sending")).to_have_css("opacity", "1")  # and after a while it says so
    expect_tab(page, "comb", start - 1)
    caught_up(page)
    expect(page.locator(".row .text").first).to_have_text(texts[1])  # the page as the app has it
    expect(page.locator("#sending")).to_have_css("opacity", "0")


def test_keys_pressed_before_the_app_answers_all_land_in_the_order_they_were_pressed(page, site):
    start = left(page)
    later, someday = tab_count(page, "later"), tab_count(page, "someday")
    texts = page.locator(".row .text").all_inner_texts()
    site.answer_after(0.25)
    for key in "dwsu":  # done, in a week, someday, and then: undo that last one
        page.keyboard.press(key)
    expect_left(page, start - 3)  # three rows went, each with its own key
    caught_up(page)
    expect(flash(page)).to_have_text(f"Undid park: “{texts[2]}”.")  # the undo came last
    expect_left(page, start - 2)
    expect(page.locator(".row .text").first).to_have_text(texts[2])  # and that row is back
    expect_tab(page, "later", later + 1)
    expect_tab(page, "someday", someday)
    site.answer_after(0)
    page.goto("/closed")
    done = page.locator(".row").filter(has_text=texts[0])
    expect(done.locator(".when").first).to_contain_text("done")


def test_a_key_that_turns_the_page_waits_for_what_is_on_its_way(page, site):
    start = left(page)
    site.answer_after(0.25)
    page.keyboard.press("d")
    page.keyboard.press("l")  # pressed while the decision is still on its way
    page.keyboard.press("n")  # and so is this one, which opens a box to type in
    expect(page).to_have_url("/today")
    expect_tab(page, "comb", start - 1)  # the decision reached the app before the page turned
    expect(page.locator("#add")).to_be_focused()
    caught_up(page)


def test_until_the_page_has_turned_no_key_decides_anything(page, site):
    start, today = left(page), tab_count(page, "today")
    site.answer_after(0.25)
    for key in "dlxw":  # done, then on to Today, and two keys before Today is there
        page.keyboard.press(key)
    expect(page).to_have_url("/today")
    caught_up(page)
    # Those two were about the comb, which was going, or about Today, which nobody had seen.
    expect_tab(page, "comb", start - 1)
    expect_tab(page, "today", today)
    page.keyboard.press("h")  # nothing is on its way now, so the page turns at once
    page.keyboard.press("x")  # and this was pressed while it did
    expect(page).to_have_url("/comb")
    caught_up(page)
    site.answer_after(0)
    page.reload()
    expect_left(page, start - 1)
    expect_tab(page, "today", today)
    expect(flash(page)).to_have_count(0)


def test_what_is_typed_in_the_add_box_is_text_even_right_after_a_decision(page, site):
    page.goto("/today")
    expect(page.locator(".row.focus")).to_have_count(1)
    add, rows = page.locator("#add"), page.locator(".row:visible")
    counts = page.locator("nav.pages .count")  # the app's own, so they show what it answered
    start, before = rows.count(), counts.all_inner_texts()
    site.answer_after(0.3)
    page.keyboard.press("d")
    page.keyboard.press("n")  # the box is on this page, so it opens at once
    page.keyboard.type("Water the plants d x u")  # and this is text, not seven keys
    expect(add).to_be_focused()
    caught_up(page)  # the answer to the decision has come
    page.wait_for_timeout(200)
    # It did not take the box away, nor what was typed in it. The page waits instead.
    expect(add).to_be_focused()
    expect(add).to_have_value("Water the plants d x u")
    assert rows.count() == start - 1 and counts.all_inner_texts() == before
    page.keyboard.press("Escape")  # the typing is over: now the page is drawn
    expect(counts).not_to_have_text(before)
    expect(rows).to_have_count(start - 1)  # one decision, and no more


def test_a_task_added_with_a_slow_click_right_after_a_decision_is_added_whole(page, site):
    page.goto("/today")
    expect(page.locator(".row.focus")).to_have_count(1)
    site.answer_after(0.3)
    page.keyboard.press("d")
    page.keyboard.press("n")
    page.keyboard.type("Water the plants")
    page.locator("form.add select").select_option("work")
    caught_up(page)  # the answer to the decision has come, and the page waits to be drawn
    spot = page.locator("form.add button").bounding_box()
    page.mouse.move(spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2)
    page.mouse.down()  # the focus leaves the boxes for the button
    page.wait_for_timeout(700)  # long enough to draw the page that waits, were it drawn now
    page.mouse.up()
    expect(page.locator(".row .text", has_text="Water the plants")).to_have_count(1)
    expect(page.locator("#add")).to_have_value("")


def test_a_day_typed_right_after_a_decision_goes_in_its_box(page, site):
    start, later = left(page), tab_count(page, "later")
    picker = page.locator(".row.focus form.pick input[type=date]")
    site.answer_after(0.3)
    page.keyboard.press("d")
    page.keyboard.press("p")  # opens at once, on the row that now has the focus
    page.keyboard.press("1")  # a digit of the day, and not the key for tomorrow
    expect(picker).to_be_focused()
    caught_up(page)  # the answer to the decision has come, and left the box alone
    page.wait_for_timeout(200)
    expect(picker).to_be_focused()
    assert left(page) == start - 1 and tab_count(page, "comb") == start
    picker.fill((TODAY + timedelta(days=45)).isoformat())
    page.keyboard.press("Enter")
    expect_left(page, start - 2)
    caught_up(page)
    expect_tab(page, "comb", start - 2)
    expect_tab(page, "later", later + 1)  # one picked day and no tomorrow


def test_a_decision_far_down_a_long_list_leaves_the_page_where_it_was(page, site):
    start = left(page)
    for _ in range(40):
        page.keyboard.press("j")
    texts = page.locator(".row .text").all_inner_texts()
    site.answer_after(0.25)
    page.keyboard.press("w")
    expect(page.locator(".row.focus .text")).to_have_text(texts[41])
    at = page.evaluate("scrollY")
    assert at > 0
    caught_up(page)
    expect_tab(page, "comb", start - 1)  # the page has been drawn again, from the app's answer
    assert page.evaluate("scrollY") == at
    expect(page.locator(".row.focus .text")).to_have_text(texts[41])
    expect(page.locator(".row.focus")).to_be_in_viewport()


def test_a_double_click_decides_one_row(page):
    start = left(page)
    page.locator(".row.focus button[value=done]").dblclick()
    expect_left(page, start - 1)
    caught_up(page)
    expect_tab(page, "comb", start - 1)  # the second click did not reach the row that moved up


def test_a_row_the_app_keeps_in_the_list_comes_back(page):
    page.goto("/later")
    expect(page.locator(".row.focus")).to_have_count(1)
    rows, first = page.locator(".row").count(), page.locator(".row.focus .text").inner_text()
    assert rows > 2
    page.keyboard.press("m")  # in a month: still later, so still in this list
    caught_up(page)
    expect(page.locator(".row:visible")).to_have_count(rows)
    expect(page.locator(".row .text").filter(has_text=first).first).to_be_visible()
    expect(page.locator(".row.focus")).to_have_count(1)
    expect(flash(page)).to_have_count(0)


def test_an_answer_that_is_not_done_is_shown_as_the_page_it_is(page, demo, errors):
    with db.session(demo[0]) as conn:
        conn.execute("ALTER TABLE tasks RENAME COLUMN text TO body")  # every write now fails
    page.keyboard.press("d")
    page.keyboard.press("d")
    expect(page.locator("main.error")).to_contain_text("unexpected")
    expect(page.locator("main.error")).to_contain_text("mono report")
    caught_up(page)
    with db.session(demo[0]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'done'").fetchone()[0] == 1
    assert errors and all(error.startswith(ITS_OWN_NOTE) for error in errors)  # the 500
    errors.clear()


def test_tab_reaches_a_row_and_then_its_buttons(page):
    start = left(page)
    third = page.locator(".row").nth(2)
    third.focus()
    expect(third).to_have_class("row focus")
    expect(page.locator(".actions:visible")).to_have_count(1)
    page.keyboard.press("Tab")
    expect(third.locator("button[value=today]")).to_be_focused()
    page.keyboard.press("Enter")
    expect_left(page, start - 1)


def test_u_reaches_undo_from_any_list_and_r_reopens(page):
    start = left(page)
    page.keyboard.press("d")
    expect_left(page, start - 1)
    caught_up(page)
    page.goto("/closed")
    expect(page.locator(".row.focus")).to_have_count(1)
    closed = page.locator(".row").count()
    page.keyboard.press("r")
    expect(page.locator(".row")).to_have_count(closed - 1)
    page.keyboard.press("u")
    expect(page.locator(".row")).to_have_count(closed)
    expect(flash(page)).to_contain_text("Undid reopen: “")


# --- the edit form ---------------------------------------------------------------------


def test_e_edits_the_focused_row(page):
    text = page.locator("form.edit input[name=text]")
    was = page.locator(".row.focus .text").inner_text()
    page.keyboard.press("e")
    expect(text).to_be_focused()
    expect(text).to_have_value(was)
    page.keyboard.press("Escape")  # cancel
    expect(page).to_have_url("/comb")
    expect(page.locator(".row.focus .text")).to_have_text(was)

    page.keyboard.press("e")
    text.fill("Edited in the browser")
    page.keyboard.press("Enter")
    expect(page).to_have_url("/comb")
    expect(page.locator(".row.focus .text")).to_have_text("Edited in the browser")


def test_after_an_edit_the_focus_is_back_on_the_row_that_was_edited(page):
    ids = lambda: page.locator("[data-row]").evaluate_all("rows => rows.map(r => r.dataset.id)")  # noqa: E731
    focus = page.locator(".row.focus")
    text = page.locator("form.edit input[name=text]")
    for _ in range(4):
        page.keyboard.press("j")
    fifth = ids()[4]
    expect(focus).to_have_attribute("data-id", fifth)

    page.keyboard.press("e")
    expect(text).to_be_focused()
    page.keyboard.press("Escape")  # cancelled: back on the fifth row, not the first
    expect(page).to_have_url("/comb")
    expect(focus).to_have_attribute("data-id", fifth)

    page.keyboard.press("e")
    text.fill("   ")  # refused once: the form comes back, and the row is still remembered
    page.keyboard.press("Enter")
    expect(page.locator(".flash[role=alert]:visible")).to_contain_text("a task needs some text")
    text.fill("Edited on the fifth row")
    page.keyboard.press("Enter")
    expect(page).to_have_url("/comb")
    expect(focus).to_have_attribute("data-id", fifth)
    expect(focus.locator(".text")).to_have_text("Edited on the fifth row")

    # An edit that takes the task off this list leaves the focus at its place.
    area = focus.locator(".area").inner_text()
    pressed = page.locator("form.areas button[aria-pressed=true]")
    for _ in range(3):  # all, work, personal, and round again
        shown = pressed.inner_text()
        if shown == area:
            break
        page.keyboard.press("a")
        # Wait for the answer before looking again. Reading the old page here pressed
        # `a` once too often now and then, and a key is dropped while the page waits.
        expect(pressed).not_to_have_text(shown)
    expect(pressed).to_have_text(area)
    expect(page.locator(".htmx-request")).to_have_count(0)
    before = ids()
    at = before.index(fifth)
    assert 0 < at < len(before) - 1, "the row needs one above it and one below"
    page.locator(f'[data-id="{fifth}"]').click()  # a click moves the focus as well
    expect(focus).to_have_attribute("data-id", fifth)
    page.keyboard.press("e")
    other = "personal" if area == "work" else "work"
    page.locator(f"form.edit input[name=area][value={other}]").check()
    text.press("Enter")
    expect(page).to_have_url("/comb")
    expect(page.locator(f'[data-id="{fifth}"]')).to_have_count(0)
    expect(focus).to_have_attribute("data-id", before[at + 1])

    # Another list still starts at its top.
    page.keyboard.press("l")
    expect(page).to_have_url("/today")
    expect(page.locator("[data-row]").first).to_have_class(re.compile(r"\bfocus\b"))


def test_an_edit_the_app_refuses_comes_back_as_the_form_with_the_reason(page):
    text = page.locator("form.edit input[name=text]")
    page.keyboard.press("e")
    text.fill("   ")  # the box is not empty, so the browser sends it; the app says no
    page.keyboard.press("Enter")
    expect(page.locator(".flash[role=alert]:visible")).to_contain_text("a task needs some text")
    expect(text).to_be_visible()


def test_the_repeat_box(page):
    start = left(page)
    repeat = page.locator("form.edit input[name=repeat]")
    page.keyboard.press("e")
    page.locator("form.edit input[name=text]").fill("Repeats from the browser")
    repeat.fill("every blue moon")
    page.keyboard.press("Enter")
    expect(page.locator(".flash[role=alert]:visible")).to_contain_text("not a repeat mono knows")
    expect(repeat).to_have_value("every blue moon")  # what was typed is there to correct

    repeat.fill("every month on the 31st")
    page.keyboard.press("Enter")
    row = page.locator(".row", has_text="Repeats from the browser")
    expect(row.locator(".repeat")).to_have_text("every month on the 31st")

    row.focus()
    page.keyboard.press("d")
    expect(flash(page)).to_contain_text("It repeats: the next one is for")
    expect_left(page, start - 1)
    page.keyboard.press("u")  # the close and the next occurrence go back together
    expect_left(page, start)
    expect(row).to_have_count(1)


# --- around the lists -------------------------------------------------------------------


def test_the_question_mark_shows_and_hides_the_keys(page):
    keys = page.locator("#help dl")
    expect(keys).to_be_hidden()
    page.keyboard.press("?")
    expect(keys).to_be_visible()
    page.keyboard.press("?")
    expect(keys).to_be_hidden()


def test_h_and_l_turn_the_lists(page):
    names = ("today", "later", "someday", "closed", "time", "log", "log")  # none after the last
    for name in names:
        page.keyboard.press("l")
        expect(page).to_have_url(f"/{name}")
    for name in ("time", "closed", "someday"):
        page.keyboard.press("h")
        expect(page).to_have_url(f"/{name}")
    expect(page.locator(".row.focus")).to_have_count(1)  # on a new list the focus starts again


def test_the_audit_log_shows_what_a_key_decided_and_leads_to_the_task(page):
    text = page.locator(".row.focus .text").inner_text()
    page.keyboard.press("d")
    caught_up(page)
    page.goto("/log")
    latest = page.locator(".group").first
    expect(latest.locator(".by")).to_have_text("in the pages")
    expect(latest.locator(".entries li").first).to_contain_text(f"done {text}")
    expect(latest.locator(".field").first).to_have_text("status: open → done")
    folded = page.locator(".log details")  # the import that made the demo's tasks
    expect(folded.locator(".entries")).to_be_hidden()
    folded.locator("summary").click()
    expect(folded.locator(".entries li").first).to_be_visible()
    page.keyboard.press("u")  # the keys of every page work here too
    expect(flash(page)).to_have_text(f"Undid done: “{text}”.")
    expect(page).to_have_url("/log")
    expect(page.locator(".group").nth(1).locator(".undone")).to_have_text("undone since")
    page.locator(".group").first.locator("a.task").click()
    expect(page.locator("form.edit")).to_be_visible()
    page.locator("form.edit button").first.click()
    expect(page).to_have_url("/log")  # saving returns to where the task was found


def test_c_starts_the_clock_on_the_focused_row_and_capital_c_stops_it_from_any_page(page):
    first, second = page.locator(".row .text").all_inner_texts()[:2]
    page.keyboard.press("c")
    expect(page.locator(".clock .text")).to_have_text(first)
    expect(page.locator("#elapsed")).to_have_text("0m")
    expect(page.locator(".row.focus .text")).to_have_text(first)  # the row stays where it is
    expect(page.locator(".row.focus .running")).to_have_text("on the clock")
    expect(page.locator(".row.focus .actions")).to_contain_text("stop the clock")

    page.keyboard.press("j")
    page.keyboard.press("c")  # one clock: it moves to this row
    expect(page.locator(".clock .text")).to_have_text(second)
    expect(page.locator(".row .running")).to_have_count(1)
    expect(flash(page)).to_have_text("Under a minute on the clock, so nothing was kept.")

    page.keyboard.press("l")  # the clock shows on every page
    expect(page).to_have_url("/today")
    expect(page.locator(".clock .text")).to_have_text(second)
    page.keyboard.press("C")
    expect(page.locator(".clock")).to_have_count(0)
    expect(page).to_have_url("/today")
    page.keyboard.press("C")  # with no clock running the key does nothing
    expect(page.locator(".clock")).to_have_count(0)


def test_the_time_page_puts_a_forgotten_clock_right(page, demo, at):
    at("09:00")
    with db.session(demo[0]) as conn:
        task = conn.execute("SELECT id, text FROM tasks WHERE status = 'open'").fetchone()
        spans.start(conn, task["id"])
    at("17:00")  # the clock was left running all day
    page.goto("/time")
    span = page.locator("form.span")
    expect(span).to_have_count(1)
    expect(page.locator("main .row .text")).to_have_text(task["text"])
    expect(span.locator(".timed")).to_have_text("8h 00m, running")
    span.locator("input[name=stop]").fill("10:30")
    span.locator("input[name=stop]").press("Enter")  # typing in a box is not a key for a row
    expect(span.locator(".timed")).to_have_text("1h 30m")
    expect(page.locator(".clock")).to_have_count(0)
    expect(page.locator("main h2")).to_contain_text("This week 1h 30m")
    expect(page.locator("main h3 .count")).to_contain_text("1h 30m")

    span.locator("input[name=stop]").fill("09:00")  # the same as the start: refused, with why
    span.get_by_role("button", name="Save").click()
    expect(flash(page)).to_contain_text("the end is the same as the start")
    expect(span.locator(".timed")).to_have_text("1h 30m")

    span.locator("input[name=start]").fill("")  # Remove works whatever is in the boxes
    span.get_by_role("button", name="Remove").click()
    expect(page.locator("form.span")).to_have_count(0)
    expect(page.locator("main")).to_contain_text("No time on the clock this week or last.")


def test_a_stop_key_on_a_page_that_is_out_of_date_never_starts_the_clock(page, demo):
    page.keyboard.press("c")
    expect(page.locator(".clock")).to_have_count(1)
    with db.session(demo[0]) as conn:
        spans.stop(conn)  # stopped from somewhere else; this page still shows it running
    late = "The clock was no longer on that task, so nothing was stopped."
    page.keyboard.press("C")
    expect(flash(page)).to_have_text(late)
    expect(page.locator(".clock")).to_have_count(0)
    with db.session(demo[0]) as conn:
        assert spans.running(conn) is None
        spans.start(conn, conn.execute("SELECT id FROM tasks WHERE status = 'open'").fetchone()[0])
    # Now it runs, on whichever task, and this page does not know. `c` on a row that
    # says start moves the clock to that row; it does not stop anything by surprise.
    page.keyboard.press("j")
    focused = page.locator(".row.focus .text").inner_text()
    page.keyboard.press("c")
    expect(page.locator(".clock .text")).to_have_text(focused)


def test_time_worked_without_the_clock_is_added_on_the_time_page(page, at):
    at("17:00")
    page.goto("/time")
    form = page.locator("form.add")
    wanted = form.locator("select[name=task] option").nth(3)
    text = wanted.inner_text()
    form.locator("select[name=task]").select_option(wanted.get_attribute("value"))
    form.locator("input[name=start]").fill("09:00")
    form.locator("input[name=stop]").fill("10:30")
    form.get_by_role("button", name="Add time").click()
    expect(flash(page)).to_contain_text("Added 1h 30m on ")
    expect(page.locator("main .row .text")).to_have_text(text)
    span = page.locator("form.span")
    expect(span.locator(".timed")).to_have_text("1h 30m")
    expect(page.locator(".clock")).to_have_count(0)  # added time is not a running clock
    # The same span is moved to the day before from its own row.
    day = span.locator("input[name=day]")
    before = date.fromisoformat(day.input_value()) - timedelta(days=1)
    day.fill(before.isoformat())
    span.get_by_role("button", name="Save").click()
    expect(page.locator("form.span input[name=day]")).to_have_value(before.isoformat())
    expect(page.locator("main h3")).to_contain_text(f"{before:%A} {before.day} {before:%B}")


def test_the_calendar_is_on_the_day_page_and_the_keys_pass_it_by(page):
    page.goto("/today")
    strip = page.locator("section.calendar")
    expect(strip.locator("h2")).to_contain_text("Calendar")
    assert strip.locator(".events li").count() >= 3
    expect(strip.locator(".hours").first).to_have_text("all day")
    expect(strip.get_by_text("Team offsite")).to_be_visible()
    expect(strip.locator("button, input, a, form")).to_have_count(0)  # nothing to press
    expect(strip).to_contain_text("could not be read in full")  # the demo has some it cannot
    first = page.locator("[data-row] .text").first.inner_text()
    expect(page.locator(".row.focus .text")).to_have_text(first)  # the focus is on a task
    page.keyboard.press("k")
    expect(page.locator(".row.focus .text")).to_have_text(first)  # and stays among the tasks


def test_a_switches_the_area(page):
    def pressed(area: str):
        return page.locator(f'form.areas button[value="{area}"]')

    page.keyboard.press("a")
    expect(pressed("work")).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".row .area.personal")).to_have_count(0)
    page.keyboard.press("a")
    expect(pressed("personal")).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".row .area.work")).to_have_count(0)
    page.keyboard.press("a")
    expect(pressed("all")).to_have_attribute("aria-pressed", "true")


def test_n_opens_the_add_box_and_text_area_enter_adds_a_task(page):
    add, area = page.locator("#add"), page.locator("form.add select")
    added = page.locator(".row .text", has_text="Typed with j k t d x in it")
    page.keyboard.press("n")  # from the comb: Today opens, with the box ready
    expect(page).to_have_url("/today")
    expect(add).to_be_focused()
    page.keyboard.type("Typed with j k t d x in it")
    expect(add).to_have_value("Typed with j k t d x in it")  # in a box, keys are text
    expect(page).to_have_url("/today")

    page.keyboard.press("Enter")  # no area yet: the browser does not send it
    expect(add).to_have_value("Typed with j k t d x in it")
    expect(added).to_have_count(0)

    area.select_option("work")
    area.focus()
    page.keyboard.press("Enter")  # Enter on the list of areas sends the form
    expect(added).to_have_count(1)
    expect(add).to_have_value("")


def test_the_back_button_leaves_a_whole_page(page):
    page.keyboard.press("l")
    expect(page).to_have_url("/today")
    page.go_back()
    expect(page).to_have_url("/comb")
    expect(page.locator("nav.pages")).to_have_count(1)
    expect(page.locator(".row.focus")).to_have_count(1)
    start = left(page)
    page.keyboard.press("d")  # and the keys still work there
    expect_left(page, start - 1)


# --- without the script, and without the app ----------------------------------------------


def test_without_the_script_every_row_shows_its_buttons_and_they_work(new_page):
    page = new_page(script=False)
    page.goto("/")
    expect(page).to_have_url("/comb")
    rows = page.locator(".row")
    count = rows.count()
    assert count > 3
    expect(page.locator(".actions:visible")).to_have_count(count)

    # A form sent without the script reaches the app as the browser alone shapes it.
    rows.first.get_by_role("button", name="done").click()
    expect(page).to_have_url("/comb")
    expect(rows).to_have_count(count - 1)
    rows.first.locator("form.pick input[type=date]").fill((TODAY + timedelta(days=9)).isoformat())
    rows.first.get_by_role("button", name="Set the day").click()
    expect(rows).to_have_count(count - 2)
    page.get_by_role("button", name="undo").click()
    expect(rows).to_have_count(count - 1)
    page.get_by_role("button", name="personal").click()  # the area switch
    expect(page.locator(".row .area.work")).to_have_count(0)
    rows.first.get_by_role("button", name="start the clock").click()
    expect(page.locator(".clock .text")).to_have_text(rows.first.locator(".text").inner_text())
    page.locator("#stop").click()
    expect(page.locator(".clock")).to_have_count(0)
    expect(flash(page)).to_contain_text("Under a minute on the clock")


def test_every_page_asks_only_the_app_itself(page, site, asked):
    page.keyboard.press("e")
    expect(page.locator("form.edit")).to_be_visible()
    for address in ("/today", "/later", "/someday", "/closed", "/time", "/log", "/nowhere"):
        page.goto(address)
    expect(page.locator("main.error")).to_contain_text("there is nothing at this address")
    files = {f"{site.url}/static/{name}" for name in ("app.css", "app.js", "htmx.min.js")}
    # The script and the styles come from the app, each asked for by its version.
    assert files <= {address.partition("?v=")[0] for address in asked if "?v=" in address}
    assert all(address.startswith(site.url + "/") for address in asked)  # and so does all else


def test_when_the_app_has_stopped_the_page_says_so(page, site, errors):
    note = page.locator("#unanswered")
    expect(note).to_be_hidden()
    site.stop()
    page.keyboard.press("l")  # a page is asked for through htmx
    expect(note).to_be_visible()
    # Reloading comes first: away from the machine it is all there is to try, and
    # through a tunnel it is what brings the sign-in back when that has run out.
    expect(note).to_contain_text("Reload the page.")
    expect(page).to_have_url("/comb")
    # The browser and htmx both report the request that went nowhere. That is this test.
    assert errors and all(error.startswith(("htmx:", ITS_OWN_NOTE)) for error in errors)
    assert any(error.startswith("htmx:sendError") for error in errors)
    errors.clear()


def test_a_decision_the_app_never_got_puts_its_row_back(page, site, errors):
    start, first = left(page), page.locator(".row.focus .text").inner_text()
    site.stop()
    page.keyboard.press("d")
    page.keyboard.press("x")  # the row after it, which is never sent
    expect(page.locator("#unanswered")).to_be_visible()
    # Both rows went with their keys. Neither reached the app, so both are back.
    expect_left(page, start)
    expect(page.locator(".row.focus .text")).to_have_text(first)
    expect(page.locator(".row[hidden]")).to_have_count(0)
    caught_up(page)
    # The script sent this one, so only the browser reports the request that went nowhere.
    assert errors and all(error.startswith(ITS_OWN_NOTE) for error in errors)
    errors.clear()

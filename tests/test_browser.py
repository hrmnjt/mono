"""The rebuilt one-page app in a real browser: keys, bar, calendar, settings, phone & no-JS."""

import asyncio
import os
import threading
import time
from types import SimpleNamespace

import pytest

from mono.web import app as web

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

ITS_OWN_NOTE = "Failed to load resource"


@pytest.fixture(scope="module")
def browser():
    try:
        started = playwright.sync_playwright().start()
    except Exception:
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
    """The app, answering late: simulates a tunnel or slow mobile connection."""

    def __init__(self, app) -> None:
        self.app, self.seconds = app, 0.0

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            await asyncio.sleep(self.seconds)
        await self.app(scope, receive, send)


@pytest.fixture
def site(demo):
    server = web.server(demo, port=0)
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

    def restart() -> None:
        late.app = web.create_app(demo)

    yield SimpleNamespace(
        url=f"http://{web.HOST}:{port}",
        stop=stop,
        answer_after=answer_after,
        restart=restart,
    )
    stop()


@pytest.fixture
def asked() -> list[str]:
    return []


@pytest.fixture
def errors() -> list[str]:
    return []


@pytest.fixture
def new_page(browser, site, asked, errors):
    contexts = []

    def make_page(script: bool = True, viewport=None):
        opts = {"base_url": site.url, "java_script_enabled": script}
        if viewport:
            opts["viewport"] = viewport
        context = browser.new_context(**opts)
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(5_000)
        page.on("request", lambda request: asked.append(request.url))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda said: said.type == "error" and errors.append(said.text))
        return page

    yield make_page
    for context in contexts:
        context.close()
    assert [error for error in errors if ITS_OWN_NOTE not in error] == []
    assert asked and all(address.startswith(site.url + "/") for address in asked)


@pytest.fixture
def page(new_page):
    p = new_page()
    p.goto("/")
    expect(p.locator(".row.focus")).to_have_count(1)
    return p


def caught_up(page) -> None:
    expect(page.locator("html.sending")).to_have_count(0)


# --- layout: three places, bubbled up, calendar, no tabs/footer ----------------------


def test_one_page_shows_two_places_bubbled_up_calendar_and_no_tabs(page):
    expect(page).to_have_url("/")
    expect(page.locator("html")).not_to_have_class("no-js")
    expect(page.locator("#today")).to_be_visible()
    expect(page.locator("#week")).to_have_count(0)
    expect(page.locator("#maybe")).to_be_visible()
    expect(page.locator("#bubbled")).to_be_visible()
    expect(page.locator("#cal")).to_be_visible()
    expect(page.locator("#today .task.first .eyebrow")).to_contain_text("Golden ticket")
    expect(page.locator("header.bar")).not_to_contain_text("undo")
    expect(page.locator("footer")).to_have_count(0)
    # Every task shows its short running number.
    assert page.locator(".row .num").first.inner_text().isdigit()


def test_j_k_brackets_g_m_and_step_folding_navigate_the_page(page):
    focused = page.locator(".row.focus .text")
    first_text = focused.inner_text()
    page.keyboard.press("j")
    expect(focused).not_to_have_text(first_text)
    page.keyboard.press("k")
    expect(focused).to_have_text(first_text)

    # Jump to Maybe with m, back to Today with g.
    page.keyboard.press("m")
    expect(page.locator("#maybe .row.focus")).to_have_count(1)
    page.keyboard.press("g")
    expect(page.locator("#today .row.focus")).to_have_count(1)

    # Jump between places with ] and [.
    page.keyboard.press("]")
    expect(page.locator("#maybe .row.focus")).to_have_count(1)
    page.keyboard.press("[")
    expect(page.locator("#today .row.focus")).to_have_count(1)


# --- the one centred bar: add (n), find (/), edit (i), due (p), step (s) -------------


def test_n_adds_task_to_maybe_by_default_plus_today_step_and_done_with_live_preview(page):
    page.keyboard.press("n")
    box = page.locator("#say-box")
    expect(box).to_be_focused()
    expect(page.locator("#say-panel")).to_be_visible()
    expect(page.locator("#say-syntax")).to_be_visible()
    expect(page.locator("#say-syntax")).to_contain_text("Renew the passport")
    expect(page.locator("#say-syntax")).to_contain_text("PREFIX")

    page.keyboard.type("Book ferry tickets >20270312 #travel")
    reads = page.locator("#say-reads")
    expect(reads).to_contain_text("maybe")
    expect(reads).to_contain_text("deadline Fri 12 Mar")
    expect(reads).to_contain_text("#travel")
    page.keyboard.press("Enter")
    caught_up(page)
    expect(box).to_be_focused()  # stays in the bar waiting for the next line!
    expect(box).to_have_value("")

    # Follow straight with a step for the task just added:
    page.keyboard.type("- Check vehicle deck height")
    page.keyboard.press("Enter")
    caught_up(page)

    # And log something already done:
    page.keyboard.type("x Paid the bridge toll #travel")
    page.keyboard.press("Enter")
    caught_up(page)
    page.keyboard.press("Escape")

    expect(page.locator("#maybe")).to_contain_text("Book ferry tickets")
    expect(page.locator("#today")).to_contain_text("Paid the bridge toll")


def test_slash_finds_by_words_and_tags_without_changing_url(page):
    page.keyboard.press("/")
    box = page.locator("#say-box")
    expect(box).to_be_focused()
    page.keyboard.type("#hiring")
    expect(page.locator("#stream")).to_contain_text("Tobias")
    expect(page.locator("#stream")).not_to_contain_text("Water the balcony plants")
    page.keyboard.press("Enter")
    expect(page).to_have_url("/")  # search words NEVER enter the URL!
    expect(page.locator(".found")).to_contain_text("#hiring")

    # Esc clears the search filter.
    page.keyboard.press("Escape")
    expect(page.locator(".found")).to_have_count(0)
    expect(page.locator("#stream")).to_contain_text("Water the balcony plants")


def test_tab_swaps_between_new_line_and_find_in_the_same_bar(page):
    page.keyboard.press("n")
    page.keyboard.type("dentist")
    page.keyboard.press("Tab")
    expect(page.locator('#say-head button[data-say="find"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.locator("#stream")).to_contain_text("Book the dentist")
    page.keyboard.press("Tab")
    expect(page.locator('#say-head button[data-say="new"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    page.keyboard.press("Escape")


def test_i_edits_a_task_and_emptying_removes_it_with_undo(page):
    # Focus an ordinary Today task (not a step).
    page.locator("#today .row[data-row]:not(.hero)").first.click()
    original = page.locator(".row.focus .text").inner_text()

    page.keyboard.press("i")
    box = page.locator("#say-box")
    hints = page.locator("#say-live-hints")
    syntax = page.locator("#say-syntax")
    expect(box).to_be_focused()
    expect(hints).to_be_visible()
    expect(hints).to_contain_text("Enter saves")
    expect(syntax).to_be_visible()
    expect(syntax).to_contain_text("Renew the passport")
    expect(syntax).not_to_contain_text("PREFIX")

    # Typing ` >` shows contextual date/place hints, highlights deadline, and clicking inserts.
    box.fill("Renamed in the centred bar >")
    expect(hints).to_contain_text("date / place:")
    expect(syntax.locator(".syn-part.syn-hard.match")).to_be_visible()
    hints.locator('button[data-insert=">fri"]').click()
    expect(box).to_have_value("Renamed in the centred bar >fri ")
    expect(page.locator("#say-reads")).to_contain_text("deadline Fri")

    box.fill("Renamed in the centred bar #edited")
    page.keyboard.press("Enter")
    caught_up(page)
    expect(page.locator("#stream")).to_contain_text("Renamed in the centred bar")

    # Emptying the line while editing removes (drops) it.
    page.locator('[data-row][data-text="Renamed in the centred bar"]').click()
    page.keyboard.press("i")
    box.fill("")
    page.keyboard.press("Enter")
    caught_up(page)
    expect(page.locator("#stream")).not_to_contain_text("Renamed in the centred bar")
    expect(page.locator("#toast")).to_contain_text("Removed")

    # Undo brings it right back!
    page.keyboard.press("u")
    caught_up(page)
    expect(page.locator("#stream")).to_contain_text("Renamed in the centred bar")
    # Undo once more puts back the original text.
    page.keyboard.press("u")
    caught_up(page)
    expect(page.locator("#stream")).to_contain_text(original)


def test_p_deadline_and_s_step_and_T_golden_and_t_today_and_M_maybe(page):
    row = page.locator('[data-row][data-text="Book the dentist"]')
    row.click()
    expect(row).to_have_class("row focus")
    expect(row).to_contain_text("passed over 6 of 7 days")

    # `t` ("still today") refreshes it so ageing clears.
    page.keyboard.press("t")
    caught_up(page)
    expect(page.locator('[data-row][data-text="Book the dentist"]')).not_to_contain_text(
        "passed over"
    )

    # `T` gives it a Golden Ticket (floats among the gold items at top of Today).
    page.locator('[data-row][data-text="Book the dentist"]').click()
    page.keyboard.press("T")
    caught_up(page)
    dentist_li = page.locator('li.task[data-golden="1"]', has_text="Book the dentist")
    expect(dentist_li).to_be_visible()

    # `s` adds a step to it.
    dentist_li.locator("[data-row]").click()
    page.keyboard.press("s")
    page.keyboard.type("Find insurance card")
    page.keyboard.press("Enter")
    caught_up(page)
    page.keyboard.press("Escape")
    expect(dentist_li.locator(".steps")).to_contain_text("Find insurance card")

    # `p` sets its deadline to Friday, and `M` sends it back to Maybe (keeping the deadline!).
    dentist_li.locator("[data-row]").click()
    page.keyboard.press("p")
    page.keyboard.type("fri")
    expect(page.locator("#say-reads")).to_contain_text("Friday")
    page.keyboard.press("Enter")
    caught_up(page)
    page.locator('[data-row][data-text="Book the dentist"]').click()
    page.keyboard.press("M")
    caught_up(page)
    expect(page.locator("#maybe")).to_contain_text("Book the dentist")
    expect(page.locator('#maybe [data-row][data-text="Book the dentist"]')).to_contain_text(
        "deadline"
    )


# --- command palette (`>` / `?`) & settings dialog ----------------------------------


def test_command_palette_searches_shortcuts_and_runs_on_enter(page):
    panel = page.locator("#say-panel")
    box = page.locator("#say-box")
    expect(panel).to_be_hidden()

    # Pressing `?` opens the centred combo box in `>` command mode (shortcuts only, no syntax box).
    page.keyboard.press("?")
    expect(panel).to_be_visible()
    expect(box).to_have_value(">")
    expect(page.locator("#say-syntax")).to_be_hidden()
    expect(panel.locator('[data-cmd="golden"]')).to_be_visible()

    # Typing a keyword filters shortcuts and highlights the top match.
    page.keyboard.type("deadline")
    expect(panel.locator('[data-cmd="due"].active')).to_be_visible()

    # First Esc clears the filter back to `>`; second Esc closes the bar.
    page.keyboard.press("Escape")
    expect(box).to_have_value(">")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()

    # VS Code style: typing `>` inside Find mode enters command lookup, and Enter runs the action.
    page.keyboard.press("/")
    page.keyboard.type(">settings")
    expect(panel.locator('[data-cmd="settings"].active')).to_be_visible()
    page.keyboard.press("Enter")
    expect(panel).to_be_hidden()
    expect(page.locator("dialog#settings")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("dialog#settings")).to_be_hidden()

    # Backspacing `>` inside command mode returns smoothly to Find mode.
    page.keyboard.press(">")
    expect(box).to_have_value(">")
    page.keyboard.press("Backspace")
    expect(box).to_have_value("")
    expect(panel.locator('[data-say="find"]')).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()


def test_settings_dialog_changes_settings_and_persists(page):
    page.keyboard.press(".")
    dlg = page.locator("dialog#settings")
    expect(dlg).to_be_visible()

    # Clicking a dial stop updates the dial readout and persists on reload.
    life_dial = dlg.locator('[data-dial="life"]')
    expect(life_dial.locator(".dial-value")).to_have_text("7d")
    life_dial.locator('[data-set="life"][data-val="14"]').click()
    caught_up(page)
    expect(life_dial.locator(".dial-value")).to_have_text("14d")
    expect(life_dial).to_have_attribute("data-idx", "2")

    # Clicking the dial face itself steps to the next stop (30d).
    life_dial.locator(".dial-face").click()
    caught_up(page)
    expect(life_dial.locator(".dial-value")).to_have_text("30d")

    # Switching Palette to Gruvbox updates <html> and theme-color immediately and persists.
    dlg.locator('[data-set="palette"][data-val="1"]').click()
    caught_up(page)
    expect(page.locator("html")).to_have_attribute("data-palette", "gruvbox")
    expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#282828")

    page.reload()
    expect(page.locator("html")).to_have_attribute("data-palette", "gruvbox")
    expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#282828")
    page.keyboard.press(".")
    expect(dlg.locator('[data-dial="life"] .dial-value')).to_have_text("30d")

    # Switch back to Nord; verify Settings holds only dials & palette (no Log/Closed links).
    dlg.locator('[data-set="palette"][data-val="0"]').click()
    caught_up(page)
    expect(page.locator("html")).to_have_attribute("data-palette", "nord")
    expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#2e3440")
    expect(dlg.locator('a[href="/log"]')).to_have_count(0)
    expect(dlg.locator('a[href="/closed"]')).to_have_count(0)
    page.keyboard.press(".")
    expect(dlg).to_be_hidden()

    # `L` opens the standalone Audit log page directly, and `Esc` returns to the main page.
    page.keyboard.press("L")
    expect(page).to_have_url("/log")
    expect(page.locator("main.log")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page).to_have_url("/")


# --- bubbled up & calendar day view --------------------------------------------------


def test_clicking_a_bubble_jumps_to_its_task_and_calendar_opens_a_day(page):
    bubble = page.locator("#bubbled .up-item").first
    expect(bubble).to_be_visible()
    bubble.click()
    expect(page.locator(".row.focus")).to_have_count(1)

    # Click tomorrow on the calendar -> opens single day view; g returns to Today.
    page.locator('#cal [data-pick="2026-12-22"]').click()
    expect(page.locator("#day")).to_be_visible()
    expect(page.locator("#day")).to_contain_text("Tuesday 22 December")
    page.keyboard.press("g")
    expect(page.locator("#today")).to_be_visible()


# --- zero-wait keyboard under latency ------------------------------------------------


def test_a_key_press_never_waits_for_a_slow_server(page, site):
    # Focus a non-hero task in Today, slow the server, press d twice rapidly.
    rows = page.locator("#today li.task")
    first_task = rows.nth(1).locator("[data-row]")
    second_task = rows.nth(2).locator("[data-row]")
    first_text = first_task.get_attribute("data-text")
    second_text = second_task.get_attribute("data-text")
    first_task.click()

    site.answer_after(0.8)
    page.keyboard.press("d")
    # Immediately hidden before server responds!
    expect(rows.nth(1)).to_be_hidden(timeout=250)
    page.keyboard.press("d")
    expect(rows.nth(2)).to_be_hidden(timeout=250)

    caught_up(page)
    site.answer_after(0)
    # Both completed in order and appear under Done today.
    done_section = page.locator("#today")
    expect(done_section).to_contain_text(first_text)
    expect(done_section).to_contain_text(second_text)


def test_reload_notice_appears_when_server_restarts(page, site):
    banner = page.locator("#swapped")
    expect(banner).to_be_hidden()
    before_boot = page.locator("html").get_attribute("data-boot")

    site.restart()
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("mono restarted")

    banner.locator("[data-reload]").click()
    expect(banner).to_be_hidden()
    assert page.locator("html").get_attribute("data-boot") != before_boot


# --- phone viewport, no-JS fallback, and host boundary -------------------------------


def test_phone_viewport_renders_cleanly_without_horizontal_overflow(new_page):
    p = new_page(viewport={"width": 390, "height": 844})
    p.goto("/")
    expect(p.locator("#bubbled")).to_be_visible()
    expect(p.locator("#today")).to_be_visible()
    expect(p.locator("#say-box")).to_be_visible()
    expect(p.locator("#mobile-dock")).to_be_visible()

    # Bubbled up sits above Today on mobile so deadlines are immediately visible.
    bubbled_y = p.locator("#bubbled").bounding_box()["y"]
    today_y = p.locator("#today").bounding_box()["y"]
    assert bubbled_y < today_y

    # Mobile dock toggles Golden Ticket on a tapped task in Maybe and pulls it to Today.
    dentist = p.locator('[data-row][data-text="Call the bank about the card limit"]')
    dentist.click()
    expect(p.locator("#mobile-dock [data-dock-place]")).to_have_text("Today")
    p.locator("#mobile-dock [data-dock-golden]").click()
    caught_up(p)
    expect(
        p.locator('li.task[data-golden="1"]', has_text="Call the bank about the card limit")
    ).to_be_visible()

    # Input font-size is at least 16px on phones so iOS Safari never auto-zooms on focus.
    say_font = p.evaluate(
        "parseFloat(getComputedStyle(document.getElementById('say-box')).fontSize)"
    )
    assert say_font >= 16.0

    # Focusing the bar opens the panel cleanly and the close button dismisses it without overflow.
    p.locator("#say-box").click()
    expect(p.locator("#say-panel")).to_be_visible()
    assert p.evaluate("document.documentElement.scrollWidth > window.innerWidth") is False
    p.locator("[data-say-close]").click()
    expect(p.locator("#say-panel")).to_be_hidden()

    overflow = p.evaluate("document.documentElement.scrollWidth > window.innerWidth")
    assert overflow is False


def test_without_the_script_forms_still_work(new_page):
    p = new_page(script=False)
    p.goto("/")
    expect(p.locator("#today")).to_be_visible()
    p.locator("#say-box").fill("Added without script #plain")
    p.locator("#say-form button[type=submit]").click()
    expect(p).to_have_url("/")
    expect(p.locator("#maybe")).to_contain_text("Added without script")

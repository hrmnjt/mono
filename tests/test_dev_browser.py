"""The development tool in a real browser: the strip and the comment box, over the rebuilt app."""

import os
import re
import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn

from mono import demo as generator
from mono.core import db
from mono.dev import app as dev
from mono.dev import checkout
from mono.tasks import store
from mono.web import app as web
from tests.conftest import TODAY

NO_PLAYWRIGHT = (
    "Playwright is not installed, so the development tool was not tried in a real browser. "
    "To try it: uv run --group browser pytest tests/test_dev_browser.py"
)
NO_START = (
    "Playwright is installed but did not start on this machine, so the development tool was "
    "not tried in a real browser"
)
NO_BROWSER = (
    "Playwright found no browser to start, so the development tool was not tried in one. Fetch "
    "one with `uv run --group browser playwright install chromium`, or set MONO_TEST_BROWSER to "
    "the path of a browser on this machine"
)
playwright = pytest.importorskip("playwright.sync_api", reason=NO_PLAYWRIGHT)
expect = playwright.expect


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


def serving(app):
    server = uvicorn.Server(uvicorn.Config(app, host=web.HOST, port=0, log_level="critical"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    patience = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < patience, "the server did not start"
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, f"http://{web.HOST}:{port}"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "scratch", lambda: tmp_path / "invented")
    monkeypatch.setattr(checkout, "where", lambda: ("feat/ux/rebuilt", "abc1234"))
    home, _ = dev.invented()
    kept = tmp_path / "scratch"
    app = dev.create_app(home, kept, lambda: dev.invented(reset=True))
    server, thread, url = serving(app)
    yield SimpleNamespace(url=url, kept=kept, home=home)
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def page(browser, site):
    asked, errors = [], []
    context = browser.new_context(base_url=site.url)
    page = context.new_page()
    page.set_default_timeout(5_000)
    page.on("request", lambda request: asked.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda said: said.type == "error" and errors.append(said.text))
    page.goto("/")
    expect(page.locator(".row.focus")).to_have_count(1)
    expect(page.locator(".dev-count")).to_have_text("0 comments")
    yield page
    context.close()
    assert errors == []
    assert asked and all(address.startswith(site.url + "/") for address in asked)


def write(page, *lines: str) -> None:
    expect(page.locator(".dev-words")).to_be_focused()
    for number, line in enumerate(lines):
        if number:
            page.keyboard.press("Shift+Enter")
        page.keyboard.type(line)
    page.keyboard.press("Enter")


def expect_saved(page, number: int) -> None:
    expect(page.locator(".dev-said")).to_have_text(f"Saved comment {number}.")
    expect(page.locator(".dev-box")).to_be_hidden()


def test_a_comment_on_a_row_is_kept_without_activating_the_button(page, site):
    page.keyboard.press("!")
    expect(page.locator(".dev-about-line")).to_have_text("About the whole page")
    page.locator(".row.focus button.tick").click()
    write(page, "Check spacing on the Now box")
    expect_saved(page, 1)
    expect(page.locator(".dev-count")).to_have_text("1 comment")

    [one] = dev.read(site.kept)
    assert one["page"] == "/"
    assert one["text"] == "Check spacing on the Now box"
    assert one["task"] == page.locator(".row.focus").get_attribute("data-id")


def test_in_the_top_bar_bang_is_a_hard_date_character_not_comment_box(page, site):
    page.keyboard.press("n")
    expect(page.locator("#say-box")).to_be_focused()
    page.keyboard.type("Renew passport !12 mar")
    expect(page.locator("#say-box")).to_have_value("Renew passport !12 mar")
    expect(page.locator(".dev-box")).to_be_hidden()
    page.keyboard.press("Escape")


def test_the_strip_leads_to_audit_log_and_reset_keeps_comments(page, site):
    strip = page.locator(".dev-strip")
    expect(strip.locator(".dev-data")).to_have_text("invented data")
    expect(strip.locator(".dev-where")).to_have_text("feat/ux/rebuilt · abc1234")

    page.keyboard.press("!")
    write(page, "Kept across reset")
    expect_saved(page, 1)

    strip.get_by_text("Audit log").click()
    expect(page).to_have_url("/log")
    expect(page.locator("main.log")).to_be_visible()

    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_navigation():
        page.locator(".dev-reset").click()
    expect(page).to_have_url("/log")
    expect(page.locator(".dev-count")).to_have_text("1 comment")
    assert [one["text"] for one in dev.read(site.kept)] == ["Kept across reset"]
    with db.session(site.home) as conn:
        assert store.places(conn, TODAY)["today"]


def test_the_comments_page_lists_and_removes_comments(page, site):
    page.keyboard.press("!")
    write(page, "Looks calm and clean")
    expect_saved(page, 1)
    page.locator(".dev-count").click()
    expect(page).to_have_url("/dev/comments")
    expect(page.locator(".dev-text")).to_have_text("Looks calm and clean")
    page.locator("#copy").click()
    expect(page.locator("#copied")).to_have_text(re.compile("^(Copied|Selected)"))
    page.locator(".dev-comment button").click()
    expect(page.locator(".dev-comment")).to_have_count(0)
    page.get_by_text("Back to mono").click()
    expect(page).to_have_url("/")

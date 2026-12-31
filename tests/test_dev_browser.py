"""The development strip in a real browser: branch/revision, audit log link, and reset."""

import os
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
    "Playwright is not installed, so the development strip was not tried in a real browser. "
    "To try it: uv run --group browser pytest tests/test_dev_browser.py"
)
NO_START = (
    "Playwright is installed but did not start on this machine, so the development strip "
    "was not tried in a real browser"
)
NO_BROWSER = (
    "Playwright found no browser to start, so the development strip was not tried in one. Fetch "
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
    app = dev.create_app(home, lambda: dev.invented(reset=True))
    server, thread, url = serving(app)
    yield SimpleNamespace(url=url, home=home)
    server.should_exit = True
    thread.join(timeout=10)


def test_the_strip_shows_branch_leads_to_audit_log_and_resets_data(browser, site):
    asked, errors = [], []
    context = browser.new_context(base_url=site.url)
    page = context.new_page()
    page.set_default_timeout(5_000)
    page.on("request", lambda request: asked.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda said: said.type == "error" and errors.append(said.text))
    try:
        page.goto("/")
        expect(page.locator(".row.focus")).to_have_count(1)
        strip = page.locator(".dev-strip")
        expect(strip.locator(".dev-data")).to_have_text("invented data")
        expect(strip.locator(".dev-where")).to_have_text("feat/ux/rebuilt · abc1234")

        strip.get_by_text("Audit log").click()
        expect(page).to_have_url("/log")
        expect(page.locator("main.log")).to_be_visible()

        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_navigation():
            page.locator(".dev-reset").click()
        expect(page).to_have_url("/log")
        with db.session(site.home) as conn:
            assert store.places(conn, TODAY)["today"]
    finally:
        context.close()
    assert errors == []
    assert asked and all(address.startswith(site.url + "/") for address in asked)

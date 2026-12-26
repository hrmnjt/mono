"""The development tool in a real browser: the strip and the comment box, over mono's pages.

Both are a script, and what matters most about them only shows in a browser: while the
box is open, a click points at something and presses nothing, and no key reaches mono.
Like tests/test_browser.py this is opt-in, because it needs Playwright and a browser.

    uv run --group browser pytest tests/test_dev_browser.py

To use a browser that is already on the machine, put its path in MONO_TEST_BROWSER.
"""

import os
import re
import threading
import time
from types import SimpleNamespace

import pytest

from mono import demo as generator
from mono.core import db
from mono.tasks import store
from mono.web import app as web
from tests.conftest import TODAY
from tools.dev import app as dev
from tools.dev import checkout, serve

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

EDIT = re.compile(r"/tasks/[^/]+/edit")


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


def serving(app):
    """A server for an app of the tool's, on a free loopback port, and its address."""
    server = dev.server(app, port=0)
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
    """The tool's own server on invented data it has just built, as one run of it has it."""
    monkeypatch.setattr(generator, "scratch", lambda: tmp_path / "invented")
    monkeypatch.setattr(checkout, "where", lambda: ("feat/some/branch", "abc1234"))
    monkeypatch.delenv(serve.HOST, raising=False)
    home, _, _ = serve.invented()
    kept = tmp_path / "scratch"
    app = dev.create_app(home, kept, lambda: serve.invented(reset=True))
    server, thread, url = serving(app)
    yield SimpleNamespace(url=url, kept=kept, home=home)
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def page(browser, site):
    """The comb, with the focus on its first row and the strip along the bottom.

    When the test is over, nothing may have gone wrong in a page, and nothing may have
    been asked of any host but the app itself.
    """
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
    """Type a comment into the open box and save it with Enter."""
    expect(page.locator(".dev-words")).to_be_focused()
    for number, line in enumerate(lines):
        if number:
            page.keyboard.press("Shift+Enter")
        page.keyboard.type(line)
    page.keyboard.press("Enter")


def expect_saved(page, number: int) -> None:
    expect(page.locator(".dev-said")).to_have_text(f"Saved comment {number}.")
    expect(page.locator(".dev-box")).to_be_hidden()


def test_a_comment_on_a_button_is_kept_and_the_button_is_not_pressed(page, site):
    texts = page.locator(".row .text").all_inner_texts()
    left = page.locator("#left").inner_text()
    page.keyboard.press("j")
    page.keyboard.press("!")
    expect(page.locator(".dev-about-line")).to_have_text("About the whole page")

    page.locator(".row.focus button[value=done]").click()  # this points at it, no more
    expect(page.locator(".dev-about-line")).to_have_text(
        'About form.actions > button[value="done"]'
    )
    expect(page.locator(".row.focus button[value=done]")).to_have_class(re.compile("dev-about"))
    write(page, "Is done the one I want first?")
    expect_saved(page, 1)
    expect(page.locator(".dev-count")).to_have_text("1 comment")
    expect(page.locator(".dev-about")).to_have_count(0)
    expect(page.locator("#left")).to_have_text(left)  # nothing was decided

    [one] = dev.read(site.kept)
    way = 'main > section > ol.rows > li.row.focus > form.actions > button[value="done"]'
    assert (one["page"], one["about"], one["text"]) == (
        "/comb",
        way,
        "Is done the one I want first?",
    )
    assert one["task"] == page.locator(".row.focus").get_attribute("data-id")
    assert (one["rows"], one["focus"], one["keys"]) == (len(texts), 2, ["j"])
    assert one["window"] == [page.viewport_size["width"], page.viewport_size["height"]]
    kept = (site.kept / dev.FILE).read_text()
    assert not any(text in kept for text in texts)  # nothing the page said is in the file

    page.keyboard.press("d")  # and the keys are mono's again
    expect(page.locator("#left")).to_have_text(str(int(left) - 1))


def test_the_keys_before_a_comment_go_with_it_and_what_was_typed_does_not(page, site):
    page.keyboard.press("j")
    page.keyboard.press("k")
    page.keyboard.press("n")  # to Today, and into its add box
    expect(page).to_have_url("/today")
    expect(page.locator("#add")).to_be_focused()
    page.keyboard.type("Buy mzqleakwords!")  # in one of mono's boxes, ! is a character
    expect(page.locator("#add")).to_have_value("Buy mzqleakwords!")
    expect(page.locator(".dev-box")).to_be_hidden()
    page.keyboard.press("Escape")

    expect(page.locator(".dev")).to_have_count(1)  # switching lists did not add a second one
    page.keyboard.press("!")
    write(page, "The add box is easy to miss", "and it is only on Today")
    expect_saved(page, 1)
    [one] = dev.read(site.kept)
    assert (one["page"], one["about"], one["task"]) == ("/today", None, None)
    assert one["text"] == "The add box is easy to miss\nand it is only on Today"
    assert one["keys"] == ["j", "k", "n"]
    assert "mzqleak" not in (site.kept / dev.FILE).read_text()

    page.keyboard.press("j")  # the keys start again after a comment
    page.keyboard.press("!")
    write(page, "Another")
    expect_saved(page, 2)
    assert dev.read(site.kept)[1]["keys"] == ["j"]


def test_while_the_box_is_open_no_key_or_click_reaches_mono(page, site):
    page.keyboard.press("e")
    expect(page).to_have_url(EDIT)
    expect(page.locator("input[name=text]")).to_be_focused()
    page.locator(".dev-start").click()  # the button: in the edit form's box, ! is a character
    expect(page.locator(".dev-words")).to_be_focused()

    page.locator("a[data-cancel]").click()  # pointing at the link does not follow it
    expect(page.locator(".dev-about-line")).to_have_text("About p > a")
    expect(page).to_have_url(EDIT)
    page.keyboard.type("x d u")  # letters that would act on a row are only letters here
    page.keyboard.press("Escape")  # closes the box, and does not cancel the edit
    expect(page.locator(".dev-box")).to_be_hidden()
    expect(page).to_have_url(EDIT)
    assert dev.read(site.kept) == []

    page.keyboard.press("Escape")  # now it is mono's key again
    expect(page).to_have_url("/comb")
    page.locator(".dev-start").click()  # what was written is still there, to carry on with
    expect(page.locator(".dev-words")).to_have_value("x d u")


def test_the_comments_page_lists_them_copies_them_and_removes_one(page, site):
    page.keyboard.press("!")
    write(page, "Why is the first list called Comb?")
    expect_saved(page, 1)
    page.locator(".dev-count").click()
    expect(page).to_have_url("/dev/comments")
    expect(page.locator(".dev-comment")).to_have_count(1)
    expect(page.locator(".dev-text")).to_have_text("Why is the first list called Comb?")
    expect(page.locator(".dev-start")).to_have_count(0)  # no comment box over this page

    expect(page.locator("#all")).to_have_value((site.kept / dev.FILE).read_text())
    page.locator("#copy").click()  # a browser may keep its clipboard to itself: then it selects
    expect(page.locator("#copied")).to_have_text(re.compile("^(Copied|Selected)"))

    page.locator(".dev-comment button").click()
    expect(page.locator(".dev-comment")).to_have_count(0)
    assert dev.read(site.kept) == []
    page.get_by_text("Back to mono").click()
    expect(page).to_have_url("/comb")


# --- the strip -------------------------------------------------------------------------


def test_the_strip_says_what_is_served_and_leads_to_the_audit_log(page, site):
    strip = page.locator(".dev-strip")
    expect(strip.locator(".dev-data")).to_have_text("invented data")
    expect(strip.locator(".dev-where")).to_have_text("feat/some/branch · abc1234")
    expect(strip.locator(".dev-reset")).to_have_text("Reset")
    expect(strip.locator(".dev-start")).to_have_text("! comment")
    box = strip.bounding_box()  # along the bottom, from edge to edge
    assert box["x"] == 0 and box["width"] == page.viewport_size["width"]
    assert box["y"] + box["height"] == page.viewport_size["height"]

    page.keyboard.press("n")  # switching lists swaps the page, and the strip is still the one
    expect(page).to_have_url("/today")
    expect(page.locator(".dev-strip")).to_have_count(1)
    strip.get_by_text("Audit log").click()
    expect(page).to_have_url("/log")
    expect(page.locator("main.log")).to_be_visible()
    expect(page.locator(".dev-strip .dev-data")).to_have_text("invented data")


def test_the_last_row_of_a_page_is_not_under_the_strip(page, site):
    last = page.locator(".row").last
    last.scroll_into_view_if_needed()
    page.mouse.wheel(0, 100_000)  # to the very end of the page
    expect(last).to_be_in_viewport(ratio=1)
    row, strip = last.bounding_box(), page.locator(".dev-strip").bounding_box()
    assert row["y"] + row["height"] <= strip["y"]


def test_reset_builds_the_data_again_and_keeps_the_comments(page, site):
    left = page.locator("#left").inner_text()
    page.keyboard.press("!")
    write(page, "Kept through a reset")
    expect_saved(page, 1)
    page.keyboard.press("d")  # a decision, which the reset takes back
    expect(page.locator("#left")).to_have_text(str(int(left) - 1))

    asked = []
    page.once("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    page.locator(".dev-reset").click()  # asked first, and "no" changes nothing
    expect(page.locator("#left")).to_have_text(str(int(left) - 1))
    assert "Comments are kept" in asked[0]

    page.once("dialog", lambda dialog: dialog.accept())
    page.locator(".dev-reset").click()
    expect(page.locator("#left")).to_have_text(left)
    expect(page).to_have_url("/comb")
    expect(page.locator(".dev-count")).to_have_text("1 comment")
    assert [one["text"] for one in dev.read(site.kept)] == ["Kept through a reset"]
    with db.session(site.home) as conn:
        assert len(store.lists(conn, TODAY)["comb"]) == int(left)


def test_a_reset_from_a_tasks_own_page_lands_on_its_list(page, site):
    page.keyboard.press("e")
    expect(page).to_have_url(EDIT)
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator(".dev-reset").click()  # the task went with the data, and so did its page
    expect(page).to_have_url("/comb")
    expect(page.locator(".row.focus")).to_have_count(1)


def test_on_a_copy_of_real_tasks_the_strip_says_so_and_has_no_reset_and_no_comments(
    browser, demo, run, tmp_path
):
    home, _ = demo
    assert run("tasks", "import", "--apply", home=home).code == 0
    assert run("backup", "--to", tmp_path / "copy", home=home).code == 0
    server, thread, url = serving(dev.create_app(serve.copied(tmp_path / "copy")))
    context = browser.new_context(base_url=url)
    page = context.new_page()
    page.set_default_timeout(5_000)
    try:
        page.goto("/")
        strip = page.locator(".dev-strip")
        expect(strip.locator(".dev-data")).to_have_text(
            "a copy of your real tasks, thrown away when this stops"
        )
        expect(page.locator(".dev.dev-real")).to_have_count(1)
        expect(strip.get_by_text("Audit log")).to_be_visible()
        for absent in (".dev-reset", ".dev-start", ".dev-count", ".dev-box"):
            expect(page.locator(absent)).to_have_count(0)
        left = page.locator("#left").inner_text()
        page.keyboard.press("!")  # no key of the tool's: nothing opens, and mono is as it was
        expect(page.locator(".dev-words")).to_have_count(0)
        page.keyboard.press("d")  # mono's own keys work on the copy
        expect(page.locator("#left")).to_have_text(str(int(left) - 1))
    finally:
        context.close()
        server.should_exit = True
        thread.join(timeout=10)
    assert not (tmp_path / "scratch").exists()

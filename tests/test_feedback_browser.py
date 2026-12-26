"""The feedback tool in a real browser: the comment box, laid over mono's own pages.

The box is a script, and what matters most about it only shows in a browser: while it
is open, a click points at something and presses nothing, and no key reaches mono. Like
tests/test_browser.py this is opt-in, because it needs Playwright and a browser.

    uv run --group browser pytest tests/test_feedback_browser.py

To use a browser that is already on the machine, put its path in MONO_TEST_BROWSER.
"""

import os
import re
import threading
import time
from types import SimpleNamespace

import pytest

from mono.web import app as web
from tools.feedback import app as feedback

NO_PLAYWRIGHT = (
    "Playwright is not installed, so the feedback tool was not tried in a real browser. "
    "To try it: uv run --group browser pytest tests/test_feedback_browser.py"
)
NO_START = (
    "Playwright is installed but did not start on this machine, so the feedback tool was not "
    "tried in a real browser"
)
NO_BROWSER = (
    "Playwright found no browser to start, so the feedback tool was not tried in one. Fetch one "
    "with `uv run --group browser playwright install chromium`, or set MONO_TEST_BROWSER to the "
    "path of a browser on this machine"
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


@pytest.fixture
def site(tmp_path):
    """The tool's own server, on a free loopback port, on a demo it has just built."""
    home, kept, _ = feedback.prepare(tmp_path / "try", seed=1)
    server = feedback.server(home, kept, port=0)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    patience = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < patience, "the server did not start"
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield SimpleNamespace(url=f"http://{web.HOST}:{port}", kept=kept)
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def page(browser, site):
    """The comb, with the focus on its first row and the comment button in its corner.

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
    expect(page.locator(".fb-count")).to_have_text("0 comments")
    yield page
    context.close()
    assert errors == []
    assert asked and all(address.startswith(site.url + "/") for address in asked)


def write(page, *lines: str) -> None:
    """Type a comment into the open box and save it with Enter."""
    expect(page.locator(".fb-words")).to_be_focused()
    for number, line in enumerate(lines):
        if number:
            page.keyboard.press("Shift+Enter")
        page.keyboard.type(line)
    page.keyboard.press("Enter")


def expect_saved(page, number: int) -> None:
    expect(page.locator(".fb-said")).to_have_text(f"Saved comment {number}.")
    expect(page.locator(".fb-box")).to_be_hidden()


def test_a_comment_on_a_button_is_kept_and_the_button_is_not_pressed(page, site):
    texts = page.locator(".row .text").all_inner_texts()
    left = page.locator("#left").inner_text()
    page.keyboard.press("j")
    page.keyboard.press("!")
    expect(page.locator(".fb-where")).to_have_text("About the whole page")

    page.locator(".row.focus button[value=done]").click()  # this points at it, no more
    expect(page.locator(".fb-where")).to_have_text('About form.actions > button[value="done"]')
    expect(page.locator(".row.focus button[value=done]")).to_have_class(re.compile("fb-about"))
    write(page, "Is done the one I want first?")
    expect_saved(page, 1)
    expect(page.locator(".fb-count")).to_have_text("1 comment")
    expect(page.locator(".fb-about")).to_have_count(0)
    expect(page.locator("#left")).to_have_text(left)  # nothing was decided

    [one] = feedback.read(site.kept)
    way = 'main > section > ol.rows > li.row.focus > form.actions > button[value="done"]'
    assert (one["page"], one["about"], one["text"]) == (
        "/comb",
        way,
        "Is done the one I want first?",
    )
    assert one["task"] == page.locator(".row.focus").get_attribute("data-id")
    assert (one["rows"], one["focus"], one["keys"]) == (len(texts), 2, ["j"])
    assert one["window"] == [page.viewport_size["width"], page.viewport_size["height"]]
    kept = (site.kept / feedback.FILE).read_text()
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
    expect(page.locator(".fb-box")).to_be_hidden()
    page.keyboard.press("Escape")

    expect(page.locator(".fb")).to_have_count(1)  # switching lists did not add a second one
    page.keyboard.press("!")
    write(page, "The add box is easy to miss", "and it is only on Today")
    expect_saved(page, 1)
    [one] = feedback.read(site.kept)
    assert (one["page"], one["about"], one["task"]) == ("/today", None, None)
    assert one["text"] == "The add box is easy to miss\nand it is only on Today"
    assert one["keys"] == ["j", "k", "n"]
    assert "mzqleak" not in (site.kept / feedback.FILE).read_text()

    page.keyboard.press("j")  # the keys start again after a comment
    page.keyboard.press("!")
    write(page, "Another")
    expect_saved(page, 2)
    assert feedback.read(site.kept)[1]["keys"] == ["j"]


def test_while_the_box_is_open_no_key_or_click_reaches_mono(page, site):
    page.keyboard.press("e")
    expect(page).to_have_url(EDIT)
    expect(page.locator("input[name=text]")).to_be_focused()
    page.locator(".fb-start").click()  # the button: in the edit form's box, ! is a character
    expect(page.locator(".fb-words")).to_be_focused()

    page.locator("a[data-cancel]").click()  # pointing at the link does not follow it
    expect(page.locator(".fb-where")).to_have_text("About p > a")
    expect(page).to_have_url(EDIT)
    page.keyboard.type("x d u")  # letters that would act on a row are only letters here
    page.keyboard.press("Escape")  # closes the box, and does not cancel the edit
    expect(page.locator(".fb-box")).to_be_hidden()
    expect(page).to_have_url(EDIT)
    assert feedback.read(site.kept) == []

    page.keyboard.press("Escape")  # now it is mono's key again
    expect(page).to_have_url("/comb")
    page.locator(".fb-start").click()  # what was written is still there, to carry on with
    expect(page.locator(".fb-words")).to_have_value("x d u")


def test_the_comments_page_lists_them_copies_them_and_removes_one(page, site):
    page.keyboard.press("!")
    write(page, "Why is the first list called Comb?")
    expect_saved(page, 1)
    page.locator(".fb-count").click()
    expect(page).to_have_url("/feedback/comments")
    expect(page.locator(".fb-comment")).to_have_count(1)
    expect(page.locator(".fb-text")).to_have_text("Why is the first list called Comb?")
    expect(page.locator(".fb-start")).to_have_count(0)  # no comment box over this page

    expect(page.locator("#all")).to_have_value((site.kept / feedback.FILE).read_text())
    page.locator("#copy").click()  # a browser may keep its clipboard to itself: then it selects
    expect(page.locator("#copied")).to_have_text(re.compile("^(Copied|Selected)"))

    page.locator(".fb-comment button").click()
    expect(page.locator(".fb-comment")).to_have_count(0)
    assert feedback.read(site.kept) == []
    page.get_by_text("Back to mono").click()
    expect(page).to_have_url("/comb")

# Working on mono's code

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. What has been decided, and why, is in
`decisions.md`, and what has not is in `open.md`.

## `mono dev`: a checkout on invented data

```sh
mono dev                            # or: uv run python -m tools.dev
```

That builds an invented notes folder of 200 daily notes and a data home,
imports the notes, serves the result with the code that is checked out, and
prints the address to open.

- **Each checkout has its own invented data and its own port,** the same
  every time, so two worktrees run side by side. The data is in a temp
  folder and is kept from one run to the next. The port is taken from the
  checkout's path, between 8400 and 8899, clear of the 8321 that serves your
  own data. `--port N` fixes it.
- **A strip along the bottom of every page** says "invented data", the branch
  and the revision. It has a link to the audit log, a **Reset** button that
  builds the invented data again, and the comment button.
- **It starts again when Python under `src/mono` or `tools` changes.** That
  is uvicorn's reload. Templates, styles and the script show on the next page
  without it. Code that cannot start shows its traceback, and is tried again
  at the next change.
- **The terminal shows a line for each request,** as `mono serve` does, and
  a failure in full, traceback and values: the data is invented.

`mono demo DIR` writes the same invented data into a new or empty folder
outside every repository, to take the steps one at a time. From a checkout,
`uv run mono` is that checkout's own app:

```sh
demo="$(mktemp -d)/demo"
uv run mono demo "$demo"
export MONO_HOME="$demo/home"
uv run mono tasks import            # a dry run: it writes nothing
uv run mono tasks import --apply    # creates exactly what the dry run listed
uv run mono serve                   # then open http://127.0.0.1:8321/
```

## The checks

```sh
mono dev check                      # or: uv run python -m tools.dev check
```

It runs these, says what was skipped and why, and fails when anything failed:

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
sh -n install.sh
shellcheck --shell=sh install.sh
```

The tests use invented data only. Those of `install.sh` run it in throwaway
repositories, so they need `git` and `uv`.

The pages are also tried in a real browser: every key, and every form with
the script switched off. That is opt-in, because it needs Playwright and a
browser, and `uv sync` installs neither:

```sh
uv run --group browser playwright install chromium   # once; downloads a browser
uv run --group browser pytest tests/test_browser.py tests/test_dev_browser.py
```

To use a browser that is already on the machine, set `MONO_TEST_BROWSER` to
its path. Every pull request runs the lint and all of these tests on GitHub,
with a browser installed there.

## A new shape in the invented data

Each shape that must be there whatever the seed is a small function in
`src/mono/demo.py`, listed in `CASES`:

```python
def a_day_to_start_and_no_day_it_is_for(demo: Demo) -> None:
    """A day to start on, with no day that it is for."""
    demo.note(2, f"- [ ] Renew the passport #personal ⏳ {demo.day(30)}")
```

`demo.note(ago, line, …)` puts lines at the end of the daily note of that
many days ago, and `demo.task(…)` makes a task in mono itself. A test builds
and imports every case by its name.

This is also how a bug seen on your own data is worked on. Nobody needs the
data: `mono report` shows its shape, as counts and masked samples. A case
with that shape, in invented words, makes the bug happen in a checkout.

## Where things are

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, importer, export, routes, templates
  web/     the app, its guards, base template, static files
  cli.py   the commands
  server.py  `mono server`: the services that launchd keeps running
  demo.py  the invented data
tools/dev/   `mono dev`: the development tool
install.sh   the installer, and the `mono` launcher it writes
```

## Commenting on the pages

A comment can be written on any part of any page that `mono dev` serves.

- Press `!`, or the comment button in the strip. A box opens to type in.
- Click anything on the page to say what the comment is about. While the box
  is open a click points and presses nothing, and no key reaches mono.
- Enter saves. Shift+Enter starts a new line. Esc closes the box and keeps
  what was typed.

The comments are kept in `scratch/comments.jsonl` at the top of the
checkout, a folder that git ignores. They are there for whoever works in
that checkout, a model included, to read. Reset does not touch them. The
count in the strip leads to `/dev/comments`, which lists them: remove the
ones not wanted, and "Copy all" puts the rest on the clipboard.

A comment holds the words typed into it and where it was made: the page's
path, the element's tags, ids and classes, the id of the task in that row,
the window's size, and the keys pressed before it. It never holds what the
page said.

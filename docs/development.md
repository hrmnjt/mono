# Working on mono's code

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. What has been decided, and why, is in
`decisions.md`, and what has not is in `open.md`.

## `mono dev`: a checkout on invented data

Clone the repository, and in the clone:

```sh
mono dev                            # or: uv run python -m tools.dev
```

That builds an invented notes folder of 200 daily notes, an invented calendar
and a data home, imports the notes, serves the result with the code that is
checked out, and prints the address to open. It needs no installed mono:
`uv run python -m tools.dev` is the same thing, and `uv` installs what the
lock file names the first time.

- **Each checkout has its own invented data and its own port,** the same
  every time, so two worktrees run side by side. The data is in a temp
  folder, outside every repository, and is kept from one run to the next.
  The port is taken from the checkout's path, between 8400 and 8899, so it
  never meets a mono that serves your own data on 8321. `--port N` fixes it.
- **A strip along the bottom of every page** says "invented data", the branch
  and the revision. It has a link to the audit log, a **Reset** button that
  builds the invented data again, and the comment button: see "Commenting on
  the pages". When the data that is there cannot be opened by the code that
  is checked out, as after a change to the store, it is built again by
  itself.
- **It starts again when the code changes:** Python under `src/mono` or
  `tools`. Templates, styles and the script show on the next page without
  that. Code that cannot start is shown in the terminal, and it waits for
  the next change.
- **The terminal shows a line for each request,** as `mono serve` does, and
  a failure in full, traceback and values: the data is invented.

To take the steps one at a time, with the dry run of the import, `mono demo`
writes the same invented data into a folder you name. The folder must be new
or empty, and outside every repository. From a checkout, `uv run mono` is
that checkout's own app:

```sh
demo="$(mktemp -d)/demo"
uv run mono demo "$demo"
export MONO_HOME="$demo/home"

uv run mono tasks import            # a dry run: it writes nothing. Read it
uv run mono tasks import --apply    # creates exactly what the dry run listed
uv run mono serve                   # then open http://127.0.0.1:8321/
```

Other things to try there:

```sh
uv run mono doctor                  # checks the data home
uv run mono report                  # counts and shapes, safe to paste
uv run mono tasks list
uv run mono tasks add "Call the bank" --area personal
uv run mono tasks undo
uv run mono tasks redo              # takes that undo back
uv run mono backup
uv run mono tasks export
uv run mono tasks export --format taskwarrior
uv run mono calendar                # today in the invented calendar
uv run mono calendar --on 2027-01-29
uv run mono time list               # empty until a clock has run: press c on a task
```

## The checks

```sh
mono dev check                      # or: uv run python -m tools.dev check
```

`mono dev` and `mono dev check` are typed anywhere inside a checkout, and the
installed launcher runs that checkout's tool with `uv`.

`mono dev check` runs the lint, the format check, every test,
`sh -n install.sh`, and shellcheck where there is one. It ends by saying what
was skipped and why, and fails when anything failed. One at a time, they are:

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
sh -n install.sh
shellcheck --shell=sh install.sh
```

The tests use invented data only and need a temp folder outside every git
work tree. The Taskwarrior export is tested against a real `task import`
when `task` is installed, and that test is skipped when it is not. The
tests of `install.sh` run it in throwaway repositories, so they need `git`
and `uv`, and `uv` fetches whatever the lock file names that it does not
already have.

The pages can also be tried in a real browser: every key, and every form with
the script switched off. That check is opt-in, because it needs Playwright
and a browser, and `uv sync` installs neither.

```sh
uv run --group browser playwright install chromium   # once; downloads a browser
uv run --group browser pytest tests/test_browser.py tests/test_dev_browser.py
```

That download is made by a development tool, when you choose to run it. mono
itself still makes no request of any kind. To use a browser that is already
on the machine, set `MONO_TEST_BROWSER` to its path. `uv sync` takes
Playwright out again, and without it the check is skipped and says so.

Every pull request runs the lint and all of these tests on GitHub, with
Taskwarrior and a browser installed there, so nothing is skipped.

## A new shape in the invented data

The invented data holds every shape the importer and the pages have to cope
with. Each shape that must be there whatever the seed is a small function in
`src/mono/demo.py`, listed in `CASES`. To add one, write a function that
takes a `Demo`, say in its docstring what the shape is, and add it to the
end of the list:

```python
def a_day_to_start_and_no_day_it_is_for(demo: Demo) -> None:
    """A day to start on, with no day that it is for."""
    demo.note(2, f"- [ ] Renew the passport #personal ⏳ {demo.day(30)}")


CASES = (
    ...,
    a_day_to_start_and_no_day_it_is_for,
)
```

`demo.note(ago, line, …)` puts lines at the end of the daily note of that
many days ago, and `demo.task(…)` makes a task in mono itself. A test builds
and imports every case by its name, and the Reset button puts the new one on
the pages.

This is also how a bug seen on your own data is worked on. Nobody needs the
data: `mono report` shows its shape, as counts and masked samples. A case
with that shape, in invented words, makes the bug happen in a checkout, and
it stays as the test that the bug is gone.

## When a bug does not show on invented data

`mono dev real` is for that, and for nothing else. Typed in a checkout:

1. The installed mono makes a whole copy of your data home, store and
   settings, in one private folder in the temp folder
   (`mono backup --to` does this). The copy's settings name no tunnel host.
2. The checkout's code serves the copy. It is given the copy and nothing
   else: not your data home, and not where it is.
3. When it stops, the copy is removed. One that was left behind, after a
   crash, is removed the next time `mono dev` or `mono dev real` starts.

The strip is red and says that this is a copy of your real tasks, thrown
away when it stops. What you change there changes nothing of yours. There is
no reset and no comment button, nothing is written into the checkout, and
the terminal keeps to the safe line for each request, with no traceback. The
full detail of a failure is in `detail.log` inside the copy, and goes with
it.

## Where things are

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, importer, export, routes, templates
  time/    the clock and its spans, the Time page
  calendar/  reading .ics files, repeat rules, the strip on the Today page
  web/     the app, its guards, base template, static files
  cli.py   the commands
  server.py  `mono server`: the services that launchd keeps running
  demo.py  the invented data
tools/dev/   `mono dev`: the development tool. No part of the app
install.sh   the installer, and the `mono` launcher it writes
```

## Commenting on the pages

To work on how mono looks and feels, a comment can be written on any part of
any page that `mono dev` serves, on invented data. This is part of the
development tool in `tools/dev` and no part of mono: nothing under `src/mono`
knows it is there.

Every page is mono's own, with the strip along the bottom.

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

A comment holds the words typed into it and where it was made: the page, the
element's tags, ids and classes, the id of the task in that row, the window's
size, and the keys pressed before it outside any text box. Of the page's
address it keeps the path, without what was asked after it. It never holds
what the page said.

The tool's tests are `tests/test_dev.py`, and `tests/test_dev_browser.py` for
the strip and the box themselves, which is opt-in like the other browser
check.

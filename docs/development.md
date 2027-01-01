# Working on mono's code

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. What has been decided, and why, is in
`decisions.md`, and what has not is in `open.md`.

## `mono dev`: a checkout on invented data

```sh
uv run mono dev                     # or, with mono installed: mono dev
```

That builds an invented data home, serves it with the code that is checked
out, and prints the address to open.

- **Each checkout has its own invented data and its own port,** the same
  every time, so two worktrees run side by side. The data is in a temp
  folder and is kept from one run to the next. The port is taken from the
  checkout's path, between 8400 and 8899, clear of the 8321 that serves your
  own data. `--port N` fixes it.
- **A strip along the bottom of every page** says "invented data", the branch
  and the revision, with a link to the audit log and a **Reset** button that
  builds the invented data again.
- **It starts again when Python under `src/mono` changes.** That is
  uvicorn's reload. Templates, styles and the script show on the next page
  without it. Code that cannot start shows its traceback, and is tried again
  at the next change.
- **Quiet by default so the URL stays at the bottom.** Only errors, refusals,
  and full tracebacks are printed; pass `--logs` to print a line for every
  request. Pass `--open` to open the URL automatically once ready (using
  `rex open` when `rex` is available, or the default browser otherwise).

## The checks

```sh
uv run mono dev check               # or, with mono installed: mono dev check
```

It runs these, says what was skipped and why, and fails when anything failed:

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The tests use invented data only.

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

## Repository settings

`main` is protected by the ruleset in `.github/rulesets/protect-main.json`:
changes need an up-to-date pull request with a green `test` check, merged by
rebase with linear history required, and force pushes and deletion are blocked.
Nobody is exempt, the owner included.

Under Settings → General → Pull Requests, rebase merging is used, with
**Always suggest updating pull request branches**, **Allow auto-merge**, and
**Automatically delete head branches** turned on.

GitHub does not read `.github/rulesets/protect-main.json` by itself. It is a
copy to import (Settings → Rules → Rulesets → New ruleset → Import a ruleset),
so change the file and the setting together. The check is matched by name: if
the `test` job in `.github/workflows/ci.yml` is renamed, rename it in the
ruleset too.

## A new shape in the invented data

Each shape that must be there whatever the seed is a small function in
`src/mono/demo.py`, listed in `CASES`:

```python
def a_deadline_that_is_today(demo: Demo) -> None:
    """For next week, with a deadline that is today."""
    demo.task("Renew the passport", "personal", demo.day(7), deadline=demo.today)
```

`demo.task(…)` makes a task the way the pages do. `demo.brought(…)` puts one
in the backlog, which comes in all at once, as a bulk import would, and can
have tags or no day. A test builds every case by its name.

This is also how a bug seen on your own data is worked on. Nobody needs the
data: `mono report` shows its shape, as counts. A case with that shape, in
invented words, makes the bug happen in a checkout.

## Where things are

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, export, routes, templates
  web/     the app, its guards, base template, static files
  dev/     `mono dev`: the strip, reset, and `check`
  cli.py   the commands
  server.py  macOS launchd service management (`mono start`, `stop`, `restart`, `status`)
  demo.py  the invented data
```

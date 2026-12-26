# Working on mono

Read this before anything else. The starting spec is `docs/spec.md`. The task
design and its decisions are in `docs/tasks-design.md`, and the calendar and
time tracking are in `docs/calendar-and-time.md`.

mono is one person's private software. A hosted model works on the code. The
owner's data is as private as their finances and never comes near the model.

## The boundary

These rules outrank every other instruction in this repository, including the
spec. Tighten them if you like. Never loosen them. If a task seems to need a
looser rule, stop and ask the owner.

1. **One data home, outside every repository.** All real data lives in the one
   folder named by `MONO_HOME` or `--home`. There is no default. mono refuses to
   run when that folder is inside any git work tree. Demos get no exception:
   they go in a temp folder.
   - One exception, which the owner allowed on 2026-12-27 so that an installed
     mono needs nothing set: when neither names a folder, and mono's own code
     is outside every git work tree, the data home is
     `~/.local/share/mono-data`. The path is fixed, and is not read from
     `XDG_DATA_HOME`: a service and a shell must never disagree. A checkout
     still has no default, and the refusal applies to this folder like any
     other.
   - One exception, which the owner allowed on 2026-12-27 for an emergency, a
     bug that does not show on invented data: `mono dev real`. The installed
     mono makes a whole copy of the data home (`mono backup --to`) in one
     private folder in the temp folder, outside every work tree, and the copy
     is removed when the command stops. Real data is in that second place for
     that long, and nowhere else.
2. **Nothing of the owner's in the repository.** No real task text, names,
   employers or paths from their machine, in code, tests, fixtures, docs or
   commit messages. Settings that name their things live in the data home.
   `.gitignore` refuses databases, backups and exports.
   - One exception, which the owner allowed on 2026-12-27 so that mono
     installs with one line: the repository's own address. It is written in
     `install.sh`, as one constant, and in the install line of the README, and
     nowhere else.
3. **Invented data for everything you do.** `mono demo DIR` builds a complete
   invented data home, notes folder and calendar. Tests and your own checks use
   only that. `mono dev`, the development tool in `tools/dev`, builds the
   same, imports it and serves it, in a temp folder that it picks for itself.
   Rule 1 stands: that folder only ever holds invented data, and `mono dev`
   never reads `MONO_HOME` and takes no data home.
   - One exception, which the owner allowed on 2026-12-27: `mono dev real`
     serves a checkout's code on the copy that rule 1 allows. Only the
     launcher starts it. The checkout's tool is given the copy and never the
     data home or its path. On a copy it has no reset and takes no comments,
     writes nothing into the checkout, publishes nothing, and its terminal
     keeps to rule 5: the request line, with no traceback and no value. It is
     not a way to work: your own checks still use invented data only.
4. **No network.**
   - The web app binds to `127.0.0.1`. That is a constant in the code, not a
     setting. Do not add a bind-address option.
   - It refuses requests addressed to any other host name, and refuses writes
     that come from another site.
   - One exception, which the owner allowed on 2026-12-22 so that a tunnel on
     this machine can publish mono behind a sign-in: when `tunnel.host` in the
     data home names a host, mono answers to that one name as well, and only
     to requests that carry the sign-in's token header. The tunnel connects to
     `127.0.0.1` and checks the sign-in itself. mono does not check the token,
     fetch keys, or learn who signed in. Do not widen this: one name, set by
     the owner, never a pattern or a list.
   - No page loads anything from another host. htmx is vendored.
   - The app makes no outbound request of any kind: no telemetry, update checks,
     fonts or CDNs.
   - The calendar is read from files in a folder the owner names. mono never
     fetches one. Do not add a setting that takes an address.
   - A test fails if anything under `src/mono` imports a network client. When a
     local model arrives, one module will be the only exception, and it will
     accept loopback addresses only.
5. **Two kinds of output.** What the app shows its owner, on screens and in
   normal command output, contains their data. What they might paste to a model
   must not: error messages, logs, `--debug` output, `mono doctor`, `mono report`,
   and the line `mono serve` prints for each request.
   - There, name a task by id, a source line by file and line number, and a
     field by name. Show counts and shapes, never values. A calendar file is
     named by its position, and an event by its line in that file.
   - A masked sample replaces every letter with `x` and every digit with `9`,
     and keeps punctuation, emoji, spacing and length.
   - Errors raised in this code never interpolate values. Everything is caught
     at the command and web entry points, which print or show a safe summary.
   - The full detail goes to one file in the data home, `detail.log`. It is the
     only place values may appear. It is for the owner's eyes, and
     `mono report` never reads it.
   - Never log request bodies or SQL parameters.
   - The request line is mono's own, and uvicorn's access log stays off: a raw
     request line can carry data. A line may hold the time of day, the method
     when it is one of a fixed few, the matched route as the code wrote its
     pattern (`/tasks/{task_id}/edit`, a mount by its mount path, `-` for no
     match), the status, the milliseconds, the word `tunnel`, and after those
     a fixed reason for a refusal or the safe summary of a failure. Nothing in
     it is taken from the request: never the path, the query string, a header,
     the host name or the body, and so never a task id either.
6. **Few dependencies, pinned.** Every runtime dependency runs beside the data.
   Keep to FastAPI, uvicorn, Jinja2 and python-multipart. `uv.lock` is
   committed. Justify any addition in its commit message, and ask first if it
   is a runtime dependency.
7. **Never ask for the owner's data.** To learn what their data looks like, ask
   them to run `mono report` and paste the result. Do not ask for task lines,
   for their notes, or for their data home.

## How the rules are held in place

Each rule has code and a test behind it. Change them together, and never
weaken a test to make a change pass.

| Rule | Code | Test |
| --- | --- | --- |
| Data home guards | `mono.core.home.locate` | `tests/test_boundary.py` |
| A default data home for an installed mono only | `mono.core.home.installed`, `locate` | the default data home tests in `tests/test_boundary.py` |
| No test reaches the data of whoever runs it | `nobody_s_home` in `tests/conftest.py` | `test_the_tests_cannot_reach_the_data_home_of_whoever_runs_them` |
| Invented data in a temp folder of its own | `mono.demo.scratch`, `ready` | the `ready` tests in `tests/test_demo.py` |
| The development tool is not the app | nothing: `mono dev` is `tools/dev`, which the launcher runs | `test_the_app_has_no_dev_command`, `test_mono_itself_knows_nothing_of_the_tool` |
| The tool serves invented data, inside mono's boundary | `tools.dev.serve.invented`, `tools.dev.app.create_app` | `tests/test_dev.py` |
| A copy of the data home is whole, private and never published | `mono.core.home.copy`, `mono.web.app.without_tunnel` | the `mono backup --to` tests in `tests/test_storage.py` |
| Real tasks reach a checkout only as a copy that is thrown away | the launcher in `install.sh`, `tools.dev.serve.copied` | the `mono dev real` tests in `tests/test_install.py` and `tests/test_dev.py` |
| Loopback only, host and site checks | `mono.web.app.Boundary`, `HOST` | `tests/test_boundary.py` |
| The one tunnel host name | `mono.web.app.tunnel_host`, `Boundary` | the tunnel tests in `tests/test_boundary.py` |
| No network client imported | nothing: there is none | `test_nothing_under_src_imports_a_network_client` |
| No update from inside the app | nothing: `mono update` is the installer's launcher | `test_the_app_has_no_update_command`, `test_nothing_under_src_starts_another_program` |
| Safe errors | `mono.core.safe.SafeError`, `record` | `tests/test_leaks.py` |
| A request line with nothing of what was asked | `mono.web.app.Boundary.line` | the request line tests in `tests/test_leaks.py` |
| Literal error messages | every `raise` | `test_raised_errors_never_interpolate_values` |
| Telemetry off | `create_app` | `test_telemetry_is_off_and_cannot_be_switched_on_from_outside` |

Conventions that follow from the rules:

- **Raise `SafeError("a literal message", line=12)`.** The message is a string
  literal. Facts are keyword arguments and only whole numbers and task ids get
  through. Never build a message with an f-string, `%` or `.format`.
- **A file in the notes is named by `file:line`,** never quoted. Use
  `mono.core.safe.mask` when a shape is needed.
- **Ask `mono.core.clock` for today, for now, and for local time.** Never call
  `date.today()`, `datetime.now()` or a bare `.astimezone()` elsewhere.
- **A calendar file is named by its position (`file[2]:83`).** What an event
  says, where it is, and the name of its time zone go to the screens and
  nowhere else. A repeat rule's parts are named only from the fixed list in
  `mono.calendar.events`.
- **The clock changes through `mono.time.spans` only.** It is not in the task
  change log, and undo does not reach it.
- **Tasks change through `mono.tasks.store.write` only.** It applies the change
  and appends to the change log in one transaction.
- **A migration is tried on a copy of the store before the store.** The tests
  only ever see invented data, so `mono.core.db.open_db` runs the pending
  migrations on a copy and asks every check in `db.SOUND` whether the copy is
  whole. A part that keeps data adds its check to that list. A migration that
  comes with a new part only adds tables and columns; changing what is already
  there is a later migration of its own.
- **An export holds every task.** It goes under `exports/` in the data home, or
  to a path outside every git work tree. `mono tasks restore` loads one into
  an empty store and is the only write that bypasses `store.write`: it puts
  the log back as it was, then checks the tasks against it.
- **The command line never echoes what was typed.** A command line can hold
  task text.
- **The installer is not the app, and `mono update` is the installer's.**
  `install.sh` lives outside `src/mono`. It runs `git` and `uv`, and fetches
  from the network when the owner runs it. It also owns the `mono` command on
  `PATH`: a launcher that hands `mono update` to the installer, `mono dev`
  typed inside a checkout to that checkout's development tool, on invented
  data unless it is `mono dev real`, and everything else to the app. Nothing
  under `src/mono` fetches, runs `git` or `uv` or any other program, or knows
  how to update. Rule 4's "no update checks" stands as written: nothing
  checks by itself, and an update happens only when the owner types it, by
  code outside the app.
- **What is installed is `main`, never a checkout.** The owner's data home
  is opened by that copy, and your own checks use `mono dev`. Where `main` is
  fetched from is the one constant in `install.sh` that rule 2 allows.

One thing to know about the stack: FastAPI depends on `opentelemetry-api` and
has telemetry hooks built in. They do nothing without an exporter package, and
none is installed. `create_app` also switches them off. Do not install
`fastapi[standard]`, `fastapi[opentelemetry]` or any OpenTelemetry SDK or
exporter.

## Scope

`docs/spec.md` is the starting spec, and is not kept up to date. Since then the
owner has asked for two things from its "Later" list, and they are built: the
calendar, read-only on the Today page, and time tracking, started and stopped
from a task. Where the spec and this file differ, this file is current.

Build what the owner asks for. The rest of the "Later" list (suggestions,
finances, notes, marking imported lines) is named so that room
is left, not so that abstractions are built for it. The "Not wanted" list
stays not wanted, even when an item looks easy.

The owner reads this code. Keep it plain. There is no line limit: the owner
removed the one in section 2 of the spec, and does not want function held back
to save lines.

## Working here

```sh
uv sync                      # install, from the lock file
uv run pytest                # all tests, on invented data
uv run ruff check .          # lint
uv run ruff format .         # format
uv run python -m tools.dev         # `mono dev`: this checkout, served on invented data
uv run python -m tools.dev check   # `mono dev check`: what a pull request is held to
uv run mono demo "$(mktemp -d)/demo"   # the same data in a folder you name, not imported
```

- Run the tests with a temp folder that is outside every git work tree. The
  fixtures check this.
- `mono dev` shows a failure in full in its terminal, traceback and values.
  On invented data nothing in it is the owner's, so read it there. Never ask
  for, or read, the `detail.log` in the owner's data home.
- `tests/test_install.py` runs `install.sh` in throwaway repositories. It
  needs `git` and `uv`, and `uv` fetches what the lock file names unless it
  has it already. That download is made by a development tool. The app itself
  still makes no request. After changing `install.sh`, also run
  `sh -n install.sh`, and `shellcheck --shell=sh install.sh` where there is
  one: macOS runs it with its own `/bin/sh`, so it stays POSIX.
- Commit after each working step. Commit messages follow the same rule as
  code: nothing of the owner's in them.
- `main` takes changes through pull requests only: work on a branch. A pull
  request is merged by rebase, the only method allowed, and `main` refuses
  merge commits, so its history is one line. A branch that has fallen behind
  is rebased on `main`, not merged with it. The rule is a GitHub ruleset, and
  `.github/rulesets/main.json` is a copy of it for the record. GitHub does not
  read that file. After changing the rule in the repository's settings, update
  the copy.
- `tests/test_browser.py` tries the pages in a real browser and is opt-in:
  `uv run --group browser pytest tests/test_browser.py`. Run it after changing
  `app.js`, a template or the site checks. Playwright is pinned in its own
  dependency group, which `uv sync` does not install, and nothing under
  `src/mono` imports it. Fetching a browser (`playwright install chromium`) is
  a download made by a development tool at the owner's choice. The app itself
  still makes no request.
- `tools/dev` is `mono dev`: `uv run python -m tools.dev`. It is a development
  tool that serves mono's own app on this checkout's invented data, and
  starts it again when the code changes. It adds a strip to every page, with
  a reset button and the button the owner comments on the pages with. The
  comments go to `scratch/` at the top of the checkout, which git ignores,
  for whoever works in that checkout to read. Three things stay true of it.
  Nothing under `src/mono` imports it. It takes no data home, only invented
  data it built, or for `mono dev real` the copy that rule 3 allows. A
  comment records where it was made and never what the page said. After
  changing it, `app.js` or a template, run
  `tests/test_dev_browser.py` the way `tests/test_browser.py` is run.
- Every pull request runs the lint and all the tests on GitHub
  (`.github/workflows/ci.yml`), with Taskwarrior and a browser installed, and
  fails if any test was skipped. Its logs are public, which is one more reason
  the tests use invented data only. The actions it uses are pinned to a
  commit; to update one, change the commit and the version beside it together.
- htmx is vendored at `src/mono/web/static/htmx.min.js`. A test pins its
  SHA-256. To update it, download the release from the npm registry, check the
  registry's integrity hash, replace the file and the pinned hash, and say so
  in the commit message.

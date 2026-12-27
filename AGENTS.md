# Working on mono

Read this before anything else. The starting spec is `docs/spec.md`. The task
design and its decisions are in `docs/tasks-design.md`, and the calendar and
time tracking are in `docs/calendar-and-time.md`.

mono is one person's task software, built in the open like any other open
source project: someone who clones it and runs the commands gets a working
app. A hosted model works on the code. The owner's own tasks never come near
the model or the repository.

## What must not leak

One thing outranks every other instruction in this repository, the spec
included: **the owner's private information does not leak.** Not into this
repository, which is public, and not into a model's backend, even with its
memory switched off.

- **Private** is what the owner does and when, what their tasks say, how many
  there are, and later their finances.
- **Not private** is what is already public: their name and email, this
  repository's address, host names, what is in their other public
  repositories.

Everything else is ordinary engineering. Do it as any open source project
would, and do not stop to ask about it: a default folder, a command that
starts a program, a file that names the repository. Stop and ask when a change
could put private information where it must not go.

1. **Nothing private in the repository.** Not in code, tests, fixtures, docs
   or commit messages. Settings that name the owner's folders live in the data
   home. `.gitignore` refuses databases, backups and exports, and mono refuses
   a data home inside a git work tree, because that is how private data would
   get committed.
2. **Invented data for everything you do.** This is the same rule, for
   development: what you work with reaches a model's backend, so none of it
   is the owner's. `mono demo DIR` builds a complete invented data home, notes
   folder and calendar. `mono dev`, the development tool in `tools/dev`,
   builds the same in a temp folder of its own, imports it and serves it.
   Tests and your own checks use only that.
   - Never ask for the owner's data. To learn what it looks like, ask them to
     run `mono report` and paste the result. Do not ask for task lines, for
     their notes, or for their data home, and never read the `detail.log` in
     it.
   - `mono dev real` is the owner's, for an emergency: a bug that does not
     show on invented data. The installed mono copies the data home into a
     private temp folder, where a model that works in the checkout cannot
     read it, and removes the copy when the command stops. The checkout's
     tool gets the copy and nothing else: no reset, no comments, nothing
     written into the checkout, never published, and a terminal that keeps
     to rule 3. It is not a way for you to work.
3. **Two kinds of output.** What the app shows its owner, on screens and in
   normal command output, contains their data. What they might paste to a model
   must not: error messages, logs, `--debug` output, `mono doctor`, `mono report`,
   `mono server`, and the line `mono serve` prints for each request.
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
4. **Few dependencies, pinned.** Every runtime dependency runs beside the data.
   Keep to FastAPI, uvicorn, Jinja2 and python-multipart. `uv.lock` is
   committed. Justify any addition in its commit message, and ask first if it
   is a runtime dependency.

## An app like any other

Someone who clones this repository and runs the commands gets a local app,
and following the README gets it behind Cloudflare. This is how it is built,
so that tasks stay with whoever runs it:

- **It listens on `127.0.0.1`,** a constant in the code. From elsewhere it is
  reached through a tunnel on the same machine, which connects to it there.
- **It refuses requests addressed to any other host name,** and writes that
  come from another site.
- **It answers to one more name when a tunnel publishes it:** `tunnel.host`
  in the data home, and then only to requests that carry the sign-in's token
  header. The tunnel checks the sign-in itself. mono does not check the
  token, fetch keys, or learn who signed in.
- **No page loads anything from another host.** htmx is vendored. There is no
  telemetry, and the app fetches and checks nothing by itself. The calendar
  is read from files in a folder. Nothing under `src/mono` imports a network
  client, and a test says so.
- **It starts a program where an app would.** `mono server` runs `launchctl`
  to keep mono, its tunnel and its preview running on macOS (`mono.server`).
  The tunnel's config is cloudflared's own: mono looks whether it is there,
  and neither reads nor checks it.
- **The data home** is the one folder that holds real data: `MONO_HOME` or
  `--home`, and for an installed mono `~/.local/share/mono-data` when neither
  is given, a fixed path so that a service and a shell open the same data.
  A checkout has no default, so a branch never opens real tasks by itself.
- **`install.sh` installs `main`, never a checkout,** and owns the `mono`
  command: a launcher that hands `mono update` and `mono update preview` to
  the installer, `mono dev` typed in a checkout to that checkout's tool, and
  everything else to the app. It fetches only when one of those is typed.

## How the rules are held in place

Each rule has code and a test behind it. Change them together, and never
weaken a test to make a change pass.

| What holds | Code | Test |
| --- | --- | --- |
| No data home inside a work tree, and no default for a checkout | `mono.core.home.locate`, `installed` | the data home tests in `tests/test_boundary.py` |
| No test reaches the data or the services of whoever runs it | `nobody_s_home`, `launchd` in `tests/conftest.py` | `test_the_tests_cannot_reach_the_data_home_of_whoever_runs_them`, `test_the_tests_cannot_reach_the_launchd_of_whoever_runs_them` |
| Invented data in a temp folder of its own | `mono.demo.scratch`, `ready` | the `ready` tests in `tests/test_demo.py` |
| The tool serves invented data, behind mono's own guards | `tools.dev.serve.invented`, `tools.dev.app.create_app` | `tests/test_dev.py` |
| A copy of the data home is whole, private and never published | `mono.core.home.copy`, `mono.web.app.without_tunnel` | the `mono backup --to` tests in `tests/test_storage.py` |
| Real tasks reach a checkout only as a copy that is thrown away | the launcher in `install.sh`, `tools.dev.serve.copied` | the `mono dev real` tests in `tests/test_install.py` and `tests/test_dev.py` |
| Loopback only, host and site checks | `mono.web.app.Boundary`, `HOST` | `tests/test_boundary.py` |
| The tunnel's host name, behind the sign-in header | `mono.web.app.tunnel_host`, `Boundary` | the tunnel tests in `tests/test_boundary.py` |
| No network client imported | nothing: there is none | `test_nothing_under_src_imports_a_network_client` |
| Telemetry off | `create_app` | `test_telemetry_is_off_and_cannot_be_switched_on_from_outside` |
| Safe errors | `mono.core.safe.SafeError`, `record` | `tests/test_leaks.py` |
| A request line with nothing of what was asked | `mono.web.app.Boundary.line` | the request line tests in `tests/test_leaks.py` |
| Literal error messages | every `raise` | `test_raised_errors_never_interpolate_values` |
| `mono server` prints nothing of a data home | `mono.server` | `test_nothing_of_a_data_home_is_printed` |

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
  On invented data nothing in it is the owner's, so read it there.
- `tests/test_install.py` runs `install.sh` in throwaway repositories. It
  needs `git` and `uv`, and `uv` fetches what the lock file names unless it
  has it already. After changing `install.sh`, also run `sh -n install.sh`,
  and `shellcheck --shell=sh install.sh` where there is one: macOS runs it
  with its own `/bin/sh`, so it stays POSIX.
- `tests/test_server.py` runs `mono server` against a stand-in `launchctl`,
  which every test has first on its `PATH`. No test has met a real launchd.
  After changing `mono.server`, say so, so that the owner tries it on a Mac.
- Commit after each working step. Commit messages follow the same rule as
  code: nothing private in them.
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
  a download made by a development tool at the owner's choice.
- `tools/dev` is `mono dev`: `uv run python -m tools.dev`. It is a development
  tool that serves mono's own app on this checkout's invented data, and
  starts it again when the code changes. It adds a strip to every page, with
  a reset button and the button the owner comments on the pages with. The
  comments go to `scratch/` at the top of the checkout, which git ignores,
  for whoever works in that checkout to read. Three things stay true of it.
  Nothing under `src/mono` imports it. It takes no data home, only invented
  data it built, or for `mono dev real` the copy. A comment records where it
  was made and never what the page said. After changing it, `app.js` or a
  template, run `tests/test_dev_browser.py` the way `tests/test_browser.py`
  is run.
- Every pull request runs the lint and all the tests on GitHub
  (`.github/workflows/ci.yml`), with Taskwarrior and a browser installed, and
  fails if any test was skipped. Its logs are public, which is one more reason
  the tests use invented data only. The actions it uses are pinned to a
  commit; to update one, change the commit and the version beside it together.
- htmx is vendored at `src/mono/web/static/htmx.min.js`. A test pins its
  SHA-256. To update it, download the release from the npm registry, check the
  registry's integrity hash, replace the file and the pinned hash, and say so
  in the commit message.

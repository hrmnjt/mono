# Decisions

What mono is, and what has been decided about it so far, each with its
reason. This page took the place of the starting spec.

It is not a set of rules. The one rule is in `AGENTS.md`. When the owner asks
for something that changes a decision here, build it and change the page in
place, so that it always says what is true now. Git keeps what it said before.

Two parts have a page of their own: `tasks-design.md` and
`calendar-and-time.md`. What was noticed and not decided is in `open.md`.
How to run mono is in `running.md`, and how to work on it in `development.md`.

## What mono is

- **One person's software for what they want in one private place.** Tasks
  first, then the calendar and time tracking. Finances and notes may follow.
- **A plain app that its owner operates.** No model is called.
- **Built for one person, not adopted.** It learns from Taskwarrior and
  Obsidian Tasks, depends on neither, and exports what Taskwarrior reads, so
  that leaving stays possible.
- **The problem it started from:** a task list that grows, gets old and stops
  meaning "today". The comb gets through a long overdue list in minutes, by
  keyboard, one decision for each task: today, a later day, done or dropped.

## How the one rule is kept

These are the means, not the rule. Change one when there is a better way to
keep private information away from models and out of version control.

- **Real data lives in one folder, the data home.** `MONO_HOME` or `--home`
  names it. An installed mono falls back to `~/.local/share/mono-data`, a
  fixed path so that a service and a shell open the same data. A checkout has
  no fallback, so a branch never opens real tasks by itself.
- **A data home inside a git work tree is refused,** and `.gitignore` refuses
  databases, backups and exports. That is how real data would get committed.
- **Invented data comes from `mono.demo`.** It is seeded, and holds every
  shape the importer and the pages have to cope with. A new shape is one
  function in `CASES`.
- **Errors carry no values.** `SafeError` takes a fixed message, and its
  facts are whole numbers and task ids. The command line and the web app
  catch everything and show that summary. The full detail goes to
  `detail.log` in the data home, which `mono report` never reads.
- **`mono report` gives counts and masked shapes.** A mask turns every letter
  into `x` and every digit into `9`.
- **The line printed for each request is mono's own:** the route as the code
  wrote its pattern, the status and the time taken. uvicorn's access log is
  off, because a raw request line can carry task text.
- **The app sends nothing anywhere.** It has no telemetry and no update
  check, and no page loads anything from another host. FastAPI comes with
  telemetry hooks that do nothing without an exporter. None is installed, and
  `create_app` switches them off.
- **`mono dev real` is for a bug that invented data does not show.** The
  installed mono makes a copy of the data home in a private temp folder, the
  checkout's tool serves the copy, and the copy is removed when it stops.
- **The tests plant marker strings in the invented data** and check that none
  shows in an error, a log, `mono doctor` or `mono report`.

## Tasks

- **A task** has a UUID, one line of text, an area (`work` or `personal`), a
  status (`open`, `done`, `dropped`), and tags.
- **The day to act is not the deadline.** `do_on` is the day a task comes up,
  and postponing moves it. `deadline` is a real outside date, and nothing
  moves it. `parked` means put aside on purpose, with no day. One date doing
  both jobs is how the old list stopped meaning "today".
- **Every open task is in exactly one list:** the comb (its day has passed, or
  it never had one), Today, Later, or Someday (parked). A task left undone
  falls back into the comb the next morning.
- **Nothing is deleted.** Dropping is the delete.
- **Every change is logged and can be undone.** Tasks change through
  `mono.tasks.store.write`, which applies the change and appends to the log in
  one transaction. Undo and redo add to the log and never rewrite it, and the
  state of any task at any past moment can be rebuilt from it. The Audit log
  page shows it.
- **Repeating tasks never pile up.** Closing one creates the next, missed
  occurrences are skipped, and a series has one open task at a time. The date
  arithmetic is mono's own and is checked against `dateutil` in the tests.
- **Tasks come in from Markdown notes once.** The importer reads the Obsidian
  Tasks emoji format and never writes to the notes. `mono tasks import` is a
  dry run and `--apply` creates what the dry run showed. Running it twice
  changes nothing. `📅` becomes `do_on`, never `deadline`.
- **The export holds everything:** every task, the whole log and the tracked
  time, and it restores into an empty data home.

The reasons behind each of these, and what was taken from the two earlier
tools, are in `tasks-design.md`.

## The calendar and time tracking

- **The calendar is read-only,** a strip on the Today page, read from `.ics`
  files in a folder. mono fetches no calendar.
- **There is one clock,** started and stopped from a task. Tracked time is not
  in the task change log, and undo does not reach it.

Both are in `calendar-and-time.md`.

## The pages

- **The server renders the pages,** with htmx and one script. There is no
  build step and no JavaScript framework.
- **Every action has a key,** and `?` lists them. Each key presses a real
  button, so the pages work without the script too.
- **The area switch** (all, work, personal) applies to every page and is
  remembered.

## Storage

- **One SQLite file,** through the standard library, in plain SQL.
- **Migrations are numbered and only go forward.** A pending one is tried on a
  copy of the store first, and the store is copied to `backups/` before it is
  changed.
- **`mono backup` keeps the last 30 copies,** and the app makes one a day
  without being asked. Backing up off the machine is the owner's job.
- **The data home is readable by its owner alone.** `mono doctor` checks that,
  and warns when the folder looks like one that syncs to a cloud service.

## Running it

- **mono listens on `127.0.0.1`.** From another device it is reached through
  a tunnel on the same machine. It refuses requests addressed to another host
  name, and writes that come from another site.
- **A tunnel publishes it under one more name,** `tunnel.host` in the data
  home's settings, and only for requests that carry the sign-in's token
  header. The tunnel checks the sign-in. The header is the one Cloudflare
  Access adds, so today only a Cloudflare tunnel passes. The owner wants any
  tunnel to work, and that is not built yet. `running.md` has the steps.
- **`mono server` keeps mono, its tunnel and its preview running** under
  launchd on macOS. Their logs are in `~/.local/state/mono/`.
- **`install.sh` installs `main`** and writes the `mono` launcher. The
  launcher answers `mono update`, `mono update preview`, and `mono dev` typed
  in a checkout, and hands everything else to the app.
- **`mono dev` is a development tool in `tools/dev`,** not part of the app. It
  serves a checkout on invented data, starts again when the code changes, and
  adds a strip with a reset button and comments. The comments go to
  `scratch/` in the checkout, which git ignores.

## The code

- **The stack:** Python 3.12 or newer, `uv`, FastAPI with uvicorn, Jinja2 and
  python-multipart, pytest and ruff. `dateutil` is for the tests, and
  Playwright is in a dependency group of its own.
- **Dependencies are pinned and `uv.lock` is committed.** Each runtime
  dependency runs beside the data, so there are few. Add one when it is the
  plain choice for the job, and say why in the commit.
- **Today and now come from `mono.core.clock`,** so that a test can set them.
- **htmx is a file in the repository,** and a test pins its SHA-256. To
  update it, take the release from the npm registry, check the registry's
  hash, and replace the file and the pinned hash together.
- **Every pull request runs the lint and all the tests** on GitHub, with
  Taskwarrior and a browser installed there. Its logs are public.
- **`main` takes pull requests only, merged by rebase.** The rule is a GitHub
  ruleset, and `.github/rulesets/main.json` is a copy of it for the record.

## Left out so far

Accounts and login, sync, notifications, plugins, a query language,
priorities, subtasks, projects, dates typed as words, charts, a settings
page, and calls to a model. Nobody has needed them yet. None is forbidden:
when the owner asks for one, build it.

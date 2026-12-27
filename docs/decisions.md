# Decisions

What mono is, and what has been decided about it so far, each with its
reason.

It is not a set of rules. The one rule is in `AGENTS.md`. When the owner asks
for something that changes a decision here, build it and change the page in
place, so that it always says what is true now. Git keeps what it said before.

What was noticed and not decided is in `open.md`. How to run mono is in
`running.md`, and how to work on it in `development.md`.

## What mono is

- **One person's software for what they want in one private place.** Tasks
  first. A calendar, time tracking, finances and notes may follow.
- **A plain app that its owner operates.** No model is called.
- **Built for one person, not adopted.** It learns from Taskwarrior and
  Obsidian Tasks and depends on neither.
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
  check, and no page loads anything from another host.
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
- **Nothing is deleted.** Dropping is the delete. A task whose creation is
  undone stays in the table as `void`, and is in no list.
- **Every change is logged and can be undone.** Tasks change through
  `mono.tasks.store.write`, which applies the change and appends to the log in
  one transaction. Undo and redo add to the log and never rewrite it, so the
  state of any task at any past moment can be rebuilt. The Audit log page
  shows it.
- **Undo says what it undid,** because it reaches whatever was decided last,
  from any page or the command line. Redo takes the latest undo back, until a
  new decision is made.
- **The export holds everything:** every task and the whole log, in one JSON
  file. `mono tasks restore` reads it into an empty data home, replays the
  log, and keeps nothing unless the result equals the restored tasks.

## Repeating tasks

- **They never pile up.** Closing one creates the next, and a series has one
  open task at a time. The next day is the first one that matches the rule
  after both today and the day of the one that was closed, so missed
  occurrences are skipped.
- **Closing writes two changes in one group:** the close, and the next task.
  One undo takes both back. The next task copies the text, area, tags and
  rule, and not the deadline, which belonged to that one occurrence.
- **A rule is a phrase that starts with `every`,** in a few fixed shapes. The edit
  form shows it with its day written out, so what is shown reads back as the
  same rule. "On the 31st" means the last day of a shorter month.
- **Reopening an occurrence whose series has moved on** takes it out of the
  series and removes its rule. Undo straight afterwards reverses the close
  exactly.
- **The date arithmetic is mono's own,** and is checked against `dateutil` in
  the tests.

## Bringing tasks in from notes

- **The importer reads the Obsidian Tasks emoji format** and never writes to
  the notes. Like that plugin, it peels fields, tags and block links off the
  end of a line.
- **`mono tasks import` is a dry run,** and `--apply` creates what the dry run
  showed. Running it twice changes nothing.
- **`📅` becomes `do_on`, never `deadline`.** In these notes it only ever
  meant "show me this that day".
- **`[ ]` is imported and `[x]` is skipped.** Any other mark, a date that
  does not exist, and a field followed by more text are listed as unread, by
  file and line number. Priorities and the other dates are dropped and
  counted.
- **A line is recognised by its file and its content,** not by its line
  number or its checkbox, so moving or ticking it does not change what it is.
- **After import, mono is where a task changes.** A later import never
  updates an imported task. It lists lines that were ticked, edited or
  removed in the notes, and does nothing about them. A line whose text was
  edited in place is matched when more than half its words are the same.
  That errs towards importing: a rewritten line may come in as a second task,
  which shows and can be dropped.
- **A repeat phrase mono does not know does not block the import.** The task
  comes in without a rule, the phrase is kept beside it, and the report lists
  the line.
- **A daily folder that is not there stops the import.** Reading nothing would
  look as if every imported line had been deleted.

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
  Access adds, so today only a Cloudflare tunnel passes: see `open.md`.
- **`mono server` keeps mono and its tunnel running** under launchd on macOS.
  Their logs are in `~/.local/state/mono/`.
- **mono is installed as any Python program is:**
  `uv tool install git+https://github.com/hrmnjt/mono`. It has no installer
  of its own. `mono update` is `uv tool upgrade mono`, which takes the newest
  commit of `main`, and then starts again what launchd keeps running. The
  installed copy gets the versions that `pyproject.toml` pins. `uv.lock` is
  for a checkout and the tests.
- **`mono dev` is a command of the app,** in `mono.dev`. It serves the
  checkout it is typed in on invented data with uvicorn, which starts it
  again when the code changes. It adds a strip with a reset button and
  comments to every page, through the `head` that `web.create_app` takes. The
  comments go to `scratch/` in the checkout, which git ignores. An installed
  mono holds no checkout, so it hands `mono dev` to the one it is typed in,
  with `uv run`, and does not pass on `MONO_HOME`.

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
- **Every pull request runs the lint and all the tests** on GitHub, with a
  browser installed there. Its logs are public.
- **`main` takes pull requests only, merged by rebase.** The rule is a
  ruleset in the repository's settings on GitHub.

## Built and removed

- **Time tracking and the calendar,** on 2026-12-27. The owner does not want
  them built the way they were: one clock started from a task, and a
  read-only strip of `.ics` events on Today. Both went whole, to be built
  again from nothing when the owner says how. A store that held tracked time
  keeps it in the backup made before that update.
- **The Taskwarrior export,** the same day. It kept a door open that nothing
  went through. mono's own export is the way out.
- **`mono dev real`,** which served a copy of real data from a checkout.
- **`install.sh` and the shell launcher it wrote,** on 2026-12-28. They
  cloned `main`, built an environment and answered `mono update` and
  `mono dev`. uv does the first two for any Python program, and the app
  answers the other two itself.
- **The preview,** the same day: a clone of `main` kept running on invented
  data beside the real mono, with a host name of its own. `mono dev` in a
  checkout of `main` shows the same. `mono server restart` removes the
  service that an earlier mono set up for it.

## Left out so far

Accounts and login, sync, notifications, plugins, a query language,
priorities, subtasks, projects, dates typed as words, charts, a settings
page, and calls to a model. Nobody has needed them yet. None is forbidden:
when the owner asks for one, build it.

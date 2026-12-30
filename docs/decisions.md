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
- **Built for one person, not adopted.** It learns from Taskwarrior, Obsidian
  Tasks and Fizzy and depends on none of them.
- **The problem it started from:** a task list that grows faster than it is
  read and stops meaning "today". Instead of tabs and a comb that demands a
  decision on every overdue task, mono puts everything on one page with three
  places, lets neglected tasks rise up Today and then drift to Maybe by
  themselves, and puts adding and finding in one bar.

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
  shape the pages have to cope with. A new shape is one function in `CASES`.
- **Errors carry no values.** `SafeError` takes a fixed message, and its
  facts are whole numbers and task ids. The command line and the web app
  catch everything and show that summary. The full detail goes to
  `detail.log` in the data home, which `mono report` never reads.
- **`mono report` gives counts and shapes,** and never what a task says.
- **Search words never appear in a URL.** Live filtering runs in the page and
  server search posts to `/find`, so task text, tags, steps and search words
  never reach a URL, a request line or browser history.
- **The line printed for each request is mono's own:** the route as the code
  wrote its pattern, the status and the time taken. uvicorn's access log is
  off, because a raw request line can carry task text.
- **The app sends nothing anywhere.** It has no telemetry and no update
  check, and no page loads anything from another host.
- **The tests plant marker strings in the invented data** (in task text, tags
  and steps) and check that none shows in an error, a log, `mono doctor` or
  `mono report`.

## Tasks

- **A task** has a UUID, a short running number (`num`, never reused), one line
  of text, free-word `#tags` (zero, one or many), optional checklist steps,
  a status (`open`, `done`, `dropped`, `void`), and dates.
- **Tags replace the area switch.** Tasks from before this change keep their
  `work` or `personal` area as a `#tag`, so nothing is lost. Filtering is by
  `#tag` typed in the search bar, and a task added while filtered to a tag
  inherits that tag.
- **The day to act is not the hard date.** `do_on` is the day a task comes up,
  and setting a new due day moves it. `deadline` is a hard date (`!12 mar`),
  and nothing moves it. `parked` means put in Maybe with no day.
- **Three places on one page:** Today, Later this week, and Maybe for
  everything else. A task's place is worked out from its day and is not
  stored. The week starts over on Saturday (configurable in Settings). A task
  dated past this week waits in Maybe, showing its day, until its week comes.
- **Ageing and bubbling up.** A task open in Today ages by one day for each
  calendar day on which mono was opened (`seen_days`), so a week away ages
  nothing, and reloading or opening multiple tabs never counts a day twice.
  Passed-over tasks rise up Today and say how many days they have been passed
  over. After 7 such days (configurable) a task without a hard date drifts to
  Maybe by itself, recorded in the change log as automatic. Any change to a
  task, ticking a step, or pressing `t` ("still today") resets its count.
  A task with a hard date never drifts to Maybe.
- **One task is Now.** `T` pins one task at the top of Today in a "Now" box
  with its steps open; with none pinned, whatever presses hardest takes that
  spot.
- **One line of text carries everything.** `>fri` names the day, `!12 mar` a
  hard date, `>sat every week` a repeat, `>maybe` no day, `#tag` a tag,
  `- step` a step, and `x already done` something already done today. Editing
  (`i`) edits the task's line; emptying the line drops the task.
- **Nothing is deleted.** Dropping (or emptying a line while editing) is the
  delete. A task whose creation is undone stays in the table as `void`.
- **Every change is logged and can be undone.** Tasks change through
  `mono.tasks.store.write`, which applies the change and appends to the log in
  one transaction. Automatic moves to Maybe (and schema upgrades) are logged
  with `source = 'auto'` so the log stays complete while `u` skips them and
  reverses the owner's own last decision. Reversing an automatic move is one
  `t` press from Bubbled up or Maybe.
- **The export holds everything:** every task (including steps and short
  numbers), the whole log, seen days, and settings in one JSON file.
  `mono tasks restore` reads v4 exports verbatim and upgrades v1–v3 exports
  from before the rebuild into an empty data home, replaying the log to verify
  every task matches.

## Repeating tasks

- **They never pile up.** Closing one creates the next, with unticked copies
  of its steps, and a series has one open task at a time. The next day is the
  first one that matches the rule after both today and the day of the one that
  was closed, so missed occurrences are skipped.
- **Closing writes two changes in one group:** the close, and the next task.
  One undo takes both back. The next task copies the text, tags, steps
  (unticked) and rule, and not the hard date, which belonged to that one
  occurrence.
- **Rules accept plain phrases:** `every day`, `every week`, `every 2 weeks`,
  `every Friday`, `every week on Friday`, `every month on the 15th`, `every
  year`, and `every March on the 15th`. "On the 31st" means the last day of a
  shorter month.
- **Reopening an occurrence whose series has moved on** takes it out of the
  series and removes its rule. Undo straight afterwards reverses the close
  exactly.
- **The date arithmetic is mono's own,** and is checked against `dateutil` in
  the tests.

## The pages

- **One main page, three columns, no tabs and no footer.** The centred stream
  (Today, Later this week, Maybe) scrolls with no scroll bar; Today stands
  out, and the places under it brighten as they are scrolled to. Bubbled up
  sits on the left (hard dates, tasks leaving for Maybe, tasks that went to
  Maybe by themselves, tasks that came up today). A three-week calendar sits
  at the bottom right (this week as tall shaded columns, last and next week as
  thin shaded lines; clicking a day opens that day alone).
- **One centred bar** at the top handles adding (`n`), searching (`/`),
  editing (`i`), setting due dates (`p`) and adding steps (`s`), showing live
  how it reads the line before Enter.
- **Keys and Settings are dialogs** (`?` and `,`, closed with `Esc`). Undo
  leaves the header and appears in the toast after changes (and via `u`/`U`).
  Settings hold tunable day counts and feature flags (adding a flag is one
  entry in `mono.tasks.settings.FLAGS`). The Audit log (`/log`) is a page of
  its own, reached from the top-right bar (`L` log). The Recently closed page
  is gone: earlier done tasks are found via `/` search (`Done earlier`), the
  calendar, and the Audit log.
- **The server renders the pages,** with htmx, vendored Basecoat UI CSS, and
  one script, no build step and no JavaScript framework. Every key press acts
  immediately and queues writes sequentially so it never waits for the server.
  The page works on a phone, supports Nord (default) and Gruvbox palettes in
  System / Light / Dark appearance (all set in `,` Settings), and loads nothing
  from another host.

## Storage

- **One SQLite file,** through the standard library, in plain SQL.
- **Migrations are numbered and only go forward.** A pending one is tried on a
  copy of the store first, and the store is copied to `backups/` before it is
  changed. Upgrading a pre-rebuild store merges each task's `area` into its
  `tags`, assigns running short numbers, and records the upgrade in the change
  log so replay matches. Undated tasks land in Maybe automatically, and dated
  tasks age normally over opened days.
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
  commit of `main`, and then starts again what launchd keeps running.
- **`mono dev` is a command of the app,** in `mono.dev`. It serves the
  checkout it is typed in on invented data with uvicorn, which starts it
  again when the code changes. It adds a strip with a reset button and
  comments to every page, through the `head` that `web.create_app` takes.

## The code

- **The stack:** Python 3.12 or newer, `uv`, FastAPI with uvicorn, Jinja2 and
  python-multipart, pytest and ruff. `dateutil` is for the tests, and
  Playwright is in a dependency group of its own.
- **Dependencies are pinned and `uv.lock` is committed.**
- **Today and now come from `mono.core.clock`,** so that a test can set them.
- **`htmx.min.js` and `basecoat.min.css` are vendored in the repository,** and
  tests pin their SHA-256 hashes. To update either, take the release from the
  npm registry, verify its integrity hash, and replace the file and pinned hash
  together. No CSS or JS build step is required.
- **Every pull request runs the lint and all the tests** on GitHub, with a
  browser installed there. Its logs are public.
- **`main` takes pull requests only, merged by rebase.**

## Built and removed

- **The comb, the four-list tabs, Recently closed, and the area switch,**
  replaced by the one page with three places (Today, Later this week, Maybe),
  free `#tags`, automatic ageing/drift, steps, short numbers, one centred bar,
  Settings, and the standalone Audit log page (`L`).
- **Time tracking and the calendar,** on 2026-12-27.
- **The Taskwarrior export,** the same day.
- **`mono dev real`,** which served a copy of real data from a checkout.
- **The importer,** on 2026-12-28. The store still takes many tasks as one
  decision, and keeps `source_key` and `repeat_phrase` for old change logs.
- **`install.sh` and the shell launcher it wrote,** on 2026-12-28.
- **The preview,** the same day.

## Left out so far

Accounts and login, sync, notifications, plugins, a query language,
priorities, projects, charts, and calls to a model. Nobody has needed them
yet. None is forbidden: when the owner asks for one, build it.

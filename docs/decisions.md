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
  decision on every overdue task, mono puts everything on one page with two
  places (Today and Maybe), lets neglected tasks rise up Today and then drift
  to Maybe by themselves, and puts adding and finding in one bar.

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
- **Tags replace the area switch.** Filtering is by `#tag` typed in the
  search bar, and a task added while filtered to a tag inherits that tag.
- **One date = deadline.** A task has one optional date (`deadline`, written
  `>fri`, `>12 mar`, or `>20260315`), plus a boolean `in_today`. There is no
  separate start date vs hard date. When a task's deadline arrives or passes
  (`deadline <= today`), it enters Today automatically and never drifts away.
- **Two places on one page: Today and Maybe.** New tasks land in Maybe by
  default (add `>today` to put one straight into Today). Planning Today means
  pulling your ~5 focus tasks from Maybe with `t` (and sending them back with
  `M`, keeping any future deadline).
- **Golden Tickets (`T`, Fizzy-style).** Any open task — in Today or in Maybe —
  can hold a Golden Ticket (`golden = 1`, multiple allowed). Golden Tickets
  highlight in gold and float straight to the top of their section, replacing
  manual drag-sorting and the single `Now` pin. Search supports `*` / `golden`.
- **Ageing and bubbling up.** A task pulled into Today without an arrived
  deadline ages by one day for each calendar day on which mono was opened
  (`seen_days`), so a week away ages nothing. After 7 opened days (dial in `.`
  Settings) it drifts back to Maybe by itself (`source = 'auto'`, keeping any
  future deadline). Any edit, step tick, Golden Ticket toggle, or pressing `t`
  ("still today") resets its count.
- **One line of text carries everything.** `>12 mar` / `>20260315` sets a
  deadline, `>today` puts straight into Today, `>sat every week` repeats,
  `#tag` tags, `- step` adds a step, and `x already done` logs something done
  today. Editing (`i`) edits the task's line; emptying the line drops the task.
- **Nothing is deleted.** Dropping (or emptying a line while editing) is the
  delete. A task whose creation is undone stays in the table as `void`.
- **Every change is logged and can be undone.** Tasks change through
  `mono.tasks.store.write`, which applies the change and appends to the log in
  one transaction. Automatic moves to Maybe are logged with `source = 'auto'`
  so the log stays complete while `u` skips them and reverses the owner's own
  last decision. Reversing an automatic move is one `t` press from Bubbled up
  or Maybe.
- **The export holds everything:** every task (including steps and short
  numbers), the whole log, seen days, and settings in one JSON file.
  `mono tasks restore` reads it into an empty data home and replays the log to
  verify every task matches.

## Repeating tasks

- **They never pile up.** Closing one creates the next, with unticked copies
  of its steps, and a series has one open task at a time. The next day is the
  first one that matches the rule after both today and the day of the one that
  was closed, so missed occurrences are skipped.
- **Closing writes two changes in one group:** the close, and the next task.
  One undo takes both back. The next task copies the text, tags, steps
  (unticked), and rule, with its `deadline` set to the next computed day.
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
  (Today and Maybe) scrolls with no scroll bar; Today stands out, and Maybe
  brightens as it is scrolled to. Bubbled up sits on the left (approaching and
  overdue deadlines, tasks leaving for Maybe, tasks that went to Maybe by
  themselves, tasks that came up today). A three-week calendar sits at the
  bottom right (this week as tall shaded columns, last and next week as thin
  shaded lines; clicking a day opens that day alone).
- **One centred bar** at the top handles adding (`n`), searching (`/`),
  searching/running shortcuts (`>` or `?`), editing (`i`), setting due dates
  (`p`) and adding steps (`s`), showing live parse chips, clickable hints, and
  the man-page line syntax anatomy while adding or editing tasks.
- **Settings is a dialog** (`.`, closed with `Esc`), holding discrete dials
  for day/line thresholds and the Nord / Gruvbox dark palette switcher. Undo
  leaves the header and appears in the toast after changes (and via `u`/`U`).
  The Audit log (`/log`) is a page of its own, reached from the top-right bar
  (`L` log). The Recently closed page is gone: earlier done tasks are found via
  `/` search (`Done earlier`), the calendar, and the Audit log.
- **The server renders the pages,** with vendored Basecoat UI CSS and one
  script (`fetch()`), no build step and no JavaScript framework. Every key press
  acts immediately and queues writes sequentially so it never waits for the
  server. The page is dark-only with Nord (default) and Gruvbox palettes (`.`),
  and loads nothing from another host.
- **Installable PWA for the installed app only.** The installed mono serves
  `/manifest.webmanifest` (`display: standalone`, `scope: "/"`, Nord app icons)
  and matching `theme-color` / Apple web-app tags so it can be installed as a
  standalone desktop app (e.g. Chrome/Edge install or Safari *Add to Dock*) and
  switched to with `Cmd+Tab`. There is no service worker, so pages carrying
  owner data remain strictly `Cache-Control: no-store`. `mono dev` turns PWA
  metadata off (`pwa=False`) so a checkout being developed is not offered for
  installation. Each server process carries an opaque `boot` token (`data-boot`
  on `<html>`, `X-Mono-Boot` header, and a quiet `204` `GET /boot`) so an open
  window notices when mono has restarted and shows a quiet reload banner
  instead of running old script/styles against new HTML.

## Storage

- **One SQLite file,** through the standard library, in plain SQL.
- **Migrations are numbered and only go forward.** Starting fresh for the
  one-page rebuild, schema version 1 creates `tasks`, `changes`, `settings`,
  and `seen_days` directly. Any future pending migration is tried on a copy of
  the store first, and the store is copied to `backups/` before it is changed.
- **`mono backup` keeps the last 30 copies,** and the app makes one a day
  without being asked. Backing up off the machine is the owner's job.
- **The data home is readable by its owner alone.** `mono doctor` checks that,
  and warns when the folder looks like one that syncs to a cloud service.

## Running it

- **mono listens on `127.0.0.1` and answers to `127.0.0.1` and `localhost`
  only.** It refuses requests addressed to any other host name, and refuses
  writes that come from another site.
- **`mono start`, `stop`, `restart`, and `status` manage mono under `launchd`
  on macOS.** `mono start` creates the data home automatically if it does not
  exist yet. `launchd` invokes a hidden internal foreground entrypoint
  (`mono _run`) so there is no top-level `mono serve` command competing with
  the background service. Logs go to `~/.local/state/mono/`.
- **mono is installed as any Python program is:**
  `uv tool install git+https://github.com/hrmnjt/mono`. It has no installer
  of its own. `mono update` runs `uv tool upgrade mono` (with an optional
  `--backup` flag to back up the data home first) and then restarts mono if
  `launchd` is running it.
- **`mono dev` is a command of the app,** in `mono.dev`. It serves the
  checkout it is typed in on invented data with uvicorn, which starts it
  again when the code changes. It stays quiet by default so the URL stays
  visible (`--logs` prints request lines; `--open` opens via `rex open` or
  browser) and adds a strip with branch/revision and a reset button through
  the `head` that `web.create_app` takes.

## The code

- **The stack:** Python 3.12 or newer, `uv`, FastAPI with uvicorn, Jinja2 and
  python-multipart, pytest and ruff. `dateutil` is for the tests, and
  Playwright is in a dependency group of its own.
- **Dependencies are pinned and `uv.lock` is committed.**
- **Today and now come from `mono.core.clock`,** so that a test can set them.
- **`basecoat.min.css` is vendored in the repository,** and tests pin its
  SHA-256 hash. To update it, take the release from the npm registry, verify
  its integrity hash, and replace the file and pinned hash together. No CSS or
  JS build step is required.
- **Every pull request runs the lint and all the tests** on GitHub, with a
  browser installed there. Its logs are public.
- **`main` takes pull requests only, merged by rebase.**

## Built and removed

- **The comb, the four-list tabs, Recently closed, and the area switch,**
  replaced by the one page with two places (Today and Maybe), free `#tags`,
  automatic ageing/drift, steps, short numbers, one centred bar, Settings, and
  the standalone Audit log page (`L`).
- **Time tracking and the calendar,** on 2026-12-27.
- **The Taskwarrior export,** the same day.
- **`mono dev real`,** which served a copy of real data from a checkout.
- **The importer,** on 2026-12-28. The store still takes many tasks as one
  decision.
- **`install.sh` and the shell launcher it wrote,** on 2026-12-28.
- **The preview,** the same day.
- **`mono serve`, `mono server`, `mono init`, `mono demo`, `cloudflared`
  tunnel management, unused `htmx.min.js`, and the `mono dev` comment overlay,**
  replaced by `mono start`, `stop`, `restart`, `status`, `mono update
  --backup`, and a quiet `mono dev` (`--logs`, `--open`), keeping mono strictly
  loopback-only (`127.0.0.1` / `localhost`).

## Left out so far

Accounts and login, sync, notifications, plugins, a query language,
priorities, projects, charts, and calls to a model. Nobody has needed them
yet. None is forbidden: when the owner asks for one, build it.

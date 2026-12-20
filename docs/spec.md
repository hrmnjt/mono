# mono: starting spec (v0.1)

**Status:** draft for a first build · **Covers:** the repository's foundations and its first part, tasks · **Written:** 2026-12-21

## 1. What this is

`mono` is my own software for the parts of my life I want in one private place: tasks first, then calendar, time tracking, finances, and later my notes. I am the only user.

Three ideas shape everything here.

1. **A deterministic app first.** Plain code that I operate. No model is called in this phase. AI comes later, as suggestions I approve, never as the way in.
2. **Built for me, not adopted.** Taskwarrior, Obsidian Tasks and similar tools spent years getting things right. Learn from them, take only the parts listed here, and don't make any of them a runtime dependency. Keep the door open by exporting in their formats.
3. **Code and data are separate.** You, a hosted model, work on the code. My real data never enters this repository, your session, or any hosted service.

The problem tasks solves: I capture tasks fine, as lines in my daily notes, but I don't keep up with combing them. The list grows, gets old, and stops meaning "today". I need to get through a long overdue list in minutes, by keyboard, deciding each task once: today, a later date, done, or dropped.

This session builds the foundations and that first slice. Nothing else.

## 2. How I'll judge it

- On my Mac I can import my open tasks from my notes after reviewing a dry run, then comb the whole list by keyboard, with undo.
- Everything was built and tested on invented data. You never needed mine, and nothing you built can send it anywhere.
- When something fails on my real data, I can hand you a report with no task text in it, and it is enough for you to fix the problem.
- I can read the code. Aim for about 2,000 lines of Python outside tests. If you are heading past 3,000, stop and tell me what is costing the lines.

## 3. The boundary

These rules outrank everything else in this spec. The repository is private today but may become public, and hosted models will keep working on it. The data is as private as my finances.

1. **One data home, outside every repository.** All real data lives in one folder given by `MONO_HOME` or `--home`. There is no default. Refuse to run when that folder is inside any git work tree. No exception for demos: put those in a temp folder.
2. **Nothing of mine in the repository.** No real task text, names, employers, or paths from my machine in code, tests, fixtures, docs or commit messages. Settings that name my things live in the data home. `.gitignore` refuses databases, backups and exports.
3. **Invented data for everything you do.** `mono demo DIR` creates a complete invented data home and an invented notes folder (section 6). Tests and your own checks use only that.
4. **No network.**
   - The web app binds to `127.0.0.1`. That is fixed in code, not a setting.
   - It refuses requests addressed to any other host name, and refuses writes that come from another site.
   - No page loads anything from another host. Vendor htmx.
   - The app makes no outbound request of any kind: no telemetry, update checks, fonts or CDNs.
   - A test fails if anything under `src/mono` imports a network client. When a local model arrives later, one module will be the only exception, and it will accept loopback addresses only.
5. **Two kinds of output.** What the app shows me, on its screens and in normal command output, contains my data. What I might paste to you must not: error messages, logs, `--debug` output, `mono doctor`, `mono report`.
   - In those, refer to a task by id, to a source line by file and line number, and to a field by name. Show counts and shapes, never values.
   - A masked sample replaces every letter with `x` and every digit with `9`, and keeps punctuation, emoji, spacing and length.
   - Errors you raise never interpolate values. Catch everything at the command and web entry points, and print or show a safe summary.
   - The full detail goes to one file inside the data home. That file is the only place values may appear, it is for my eyes, and `mono report` never includes it.
   - Never log request bodies or SQL parameters.
6. **Few dependencies, pinned.** Each runtime dependency runs on my Mac beside my data. Keep to the list in section 9, commit `uv.lock`, and justify any addition in its commit message.
7. **You never ask for my data.** If you need to know what my data looks like, ask me to run `mono report` and paste the result. Don't ask me to paste task lines or to point you at my notes or my data home.

Write these rules into `AGENTS.md` at the repository root, so every later session starts with them. You may tighten the wording, not the rules.

## 4. Scope

**In this session:**

- Foundations: the package, the command line, the data home and its guards, the demo generator, safe errors and `mono report`, tests, `AGENTS.md`, `README.md`.
- Tasks: the store, the importer from my notes, the comb, the other lists, add and edit, undo, repeating tasks, export, backup.

**Later, named so you leave room but don't build:**

- Calendar, read-only, on the day page.
- Time tracking, started and stopped from a task.
- Suggestions: rules first, then a local model on a loopback address.
- Finances: an existing separate project of mine moves in.
- My notes.
- Marking imported lines in my notes, and importing finished tasks as history.
- Reaching the app from my phone. This will be handled outside the app, so don't add a bind-address setting.

Don't build abstractions for these. Only two things are done now because they are cheap now and expensive later: every task has an `area`, and every change is logged with its source (section 5.3).

**Not wanted:** accounts or login, sync, notifications, a plugin system, a query language, priorities or urgency scores, subtasks or dependencies, projects, natural-language dates, charts, a settings page, any model call.

## 5. Tasks: the model

### 5.1 What to take from earlier tools

Before writing code, write `docs/tasks-design.md`, one page: what we take from Taskwarrior and from Obsidian Tasks, what we leave, and one line of why for each. Check their documentation rather than your memory (<https://taskwarrior.org/docs/>, <https://publish.obsidian.md/tasks/>). My starting list, which you should verify and may challenge:

Take:

- **Identity is a UUID that never changes.** Short numbers on screen are for display only.
- **A deadline is not the day I plan to act.** Taskwarrior keeps `due` apart from `wait` and `scheduled`. See 5.2.
- **Every change is recorded and can be undone.**
- **One named filter applies everywhere.** Taskwarrior calls it a context. Here it is the work and personal switch.
- **A plain export another tool can read,** so I can leave or cross-check.

Leave: urgency coefficients, priorities, projects, dependencies, annotations, user-defined attributes, hooks, sync, and the filter and report language.

One thing I want done differently: repeating tasks never pile up (5.4).

### 5.2 A task

| Field | Meaning |
| --- | --- |
| `id` | UUID. |
| `text` | One line, kept as written, links included. |
| `area` | `work` or `personal`. Required. |
| `status` | `open`, `done` or `dropped`. |
| `do_on` | The day the task should come up. Postponing moves this. May be empty. |
| `parked` | True when I have put it aside on purpose, with no day. |
| `deadline` | A real outside deadline. Rare. Postponing never moves it. May be empty. |
| `repeat` | A rule from 5.4, or empty. |
| `series` | Shared by every occurrence of a repeating task. |
| `tags` | Other tags from the source line. No behaviour yet. |
| `source` | `manual`, or where in my notes it came from. |

- Dates are calendar dates in my local time zone. Tasks have no time of day.
- "Today" comes from one clock function that tests can replace.
- Nothing is ever deleted. Dropping is the delete.

Every open task is in exactly one list:

| List | Open tasks where |
| --- | --- |
| Comb | `do_on` is before today, or `do_on` is empty and the task isn't parked |
| Today | `do_on` is today |
| Later | `do_on` is after today |
| Someday | the task is parked |

- A task left undone on its day falls back into the comb the next morning and needs a new decision.
- A row shows the text, the area, how many days since `do_on`, how many times I have moved its day, and any deadline. The moved count comes from the change log.
- The comb is ordered by deadline, soonest first, then by oldest `do_on`, with undated tasks last.
- A task whose deadline is past or within 7 days says so on its row everywhere, and Today lists it in a strip at the top even when its `do_on` is another day.

### 5.3 The change log

Every write goes through one function. In one transaction it applies the change and appends to an append-only log: when, which task, what changed, the source (`user:web`, `user:cli`, `import`, `rule`), and a group id, so that one action of mine is one undo step.

- **Undo** reverses the latest group that hasn't been undone, as a new group. The log is never rewritten.
- **The state of any task at any past moment can be rebuilt from the log.** Test this.

It matters beyond undo. Later, a rule or a local model will have to earn its place by replaying this log: given a task as it was, would it have suggested what I actually did?

### 5.4 Repeating tasks

Support only the shapes my notes use: `every day`, `every week`, `every week on <weekday>`, `every month`, `every month on the <N>th`, `every year`, and `every <month name>`.

- Store a small structured rule, not the phrase.
- Where the phrase gives no day, take it from the task's `do_on` at import and store it in the rule. A repeating line with neither is listed in the import report.
- An unknown phrase doesn't block the import. The task comes in without a rule, the phrase is kept beside it, and the import report lists it.
- Marking a repeating task done, or dropping it, creates the next occurrence: a new task in the same series. Its `do_on` is the first date matching the rule that is after both today and the closed occurrence's `do_on`, so closing one early doesn't bring the same occurrence back.
- Missed occurrences are skipped, never stacked. There is never more than one open task in a series.
- "On the 31st" in a shorter month means its last day.
- To end a series, I remove the rule from the task, then drop it.

Write the date arithmetic yourself; it is small. Test it against `dateutil.rrule` as a dev-only dependency, across many generated rules and dates, month ends and leap years included. That is the pattern I want throughout: our own small code, checked against the tool that has had the edge cases for years.

### 5.5 Export

`mono tasks export` writes mono's own full format, tasks and change log, and that format reads back into an empty data home without loss.

With `--format taskwarrior` it writes JSON that `task import` accepts. Choose the field mapping and record it in the design page. If Taskwarrior is available in your sandbox, or you can install it there, test against the real thing with a throwaway Taskwarrior data folder, and note the version. Otherwise skip that test with a clear message.

## 6. Importing from my notes

My tasks are lines in Markdown notes, written in Obsidian with the Tasks plugin's emoji format. The notes folder sits outside mono's boundary and stays as it is for now. mono reads it and never writes to it.

`config.toml` in the data home says where the notes are, which files to read (a folder of daily notes named `YYYYMMDD.md`, plus named extra files), which tags mean which area, and which area untagged repeating tasks get.

The shapes, with invented text:

```markdown
- [ ] Renew the car registration #personal 📅 2026-12-20
- [x] Reply to the vendor about the contract #work 📅 2026-12-01 ✅ 2026-12-03
- [ ] Pay the electricity bill #recurring 🔁 every month on the 1st 📅 2027-01-01
- [ ] Read the [[onboarding guide]] and [the form](https://example.com/form) #work
    - [ ] Book the venue #personal 📅 2026-12-22
- [ ] Sort out the backlog #work #grooming ⏫ 📅 2026-11-02
```

What the real notes look like, as shapes and rough proportions:

- About 600 tagged task lines across about 200 daily notes. Roughly one in ten is open.
- A third of the open ones have no date.
- Tags come after the text and before the emoji fields. Dates are always `YYYY-MM-DD`.
- A few percent are indented with a tab, under another task or under a plain bullet.
- A few percent contain links. Some lines end in a space.
- The same text sometimes appears twice in one file, usually a finished repeating task and its open successor.
- Lines tagged `#recurring` carry no area tag.
- The notes also hold about 800 untagged checkbox lines, which are checklists and not tasks, and fenced code blocks.

Rules:

1. **Which lines.** A checkbox item, at any indent, that carries an area tag or the repeating tag. Ignore everything else, including anything inside a fenced code block.
2. **Open only.** `[ ]` becomes an open task. `[x]` is skipped in this phase. Any other mark is listed as unread.
3. **Text.** The line without its checkbox, its area and repeating tags, and its emoji fields. Other tags go to `tags`. Links stay in the text. Indentation is ignored: each line is its own task.
4. **`📅` becomes `do_on`, never `deadline`.** In my notes every task gets a date when I write it, only so that it shows up that day. A line without `📅` comes in with no `do_on`, not parked, so it lands in the comb. Priority emoji are dropped and counted.
5. **`🔁`** becomes a rule (5.4).
6. **Running it twice changes nothing.** Each imported task remembers its source well enough to be recognised again. Don't key on line number alone, because lines move as I edit, and handle the same text twice in one file. After import, mono is where a task changes. Choose the key, and record what it does when I later edit or tick an imported line in my notes: the import report should list such lines for me rather than act on them.
7. **Always two steps.** `mono tasks import` is a dry run: counts by area and by file, the tasks it would create, and every line it skipped or couldn't read, with a reason. `mono tasks import --apply` creates exactly what the dry run showed.
8. **A line it can't read never stops the import.** It is listed by file, line number and reason, and `mono report` shows it masked.

The demo generator is seeded and produces every shape above, plus the awkward ones: untagged checkboxes, task-like lines inside code fences, tab-indented lines, duplicate text in one file, an impossible date, an unknown repeat phrase, trailing spaces, and a tag in the middle of the text. It also plants marker strings for the leak tests (section 10).

## 7. Screens and keys

One local web app, with pages rendered on the server and vendored htmx. No build step, no JavaScript framework, and every action works without a mouse. `mono serve` starts it.

- **Comb.** The start page whenever anything needs a decision. One row has the focus. After an action the row leaves and the focus moves on. A counter shows how many are left.
- **Today.** Tasks for today, by area, with the deadline strip above and an add box: text, area, Enter. A new task is for today unless I give a date.
- **Later** and **Someday.** Plain lists with the same keys.
- **Recently closed.** Done and dropped in the last 14 days, so I can see what I did and reopen a slip.
- **Area switch.** All, Work or Personal. It applies to every page and is remembered.

Suggested keys. Change any that clash, but keep one key per action and list them under `?`.

| Key | Action |
| --- | --- |
| `j` `k` | Move down, up |
| `t` | Today |
| `1` | Tomorrow |
| `w` | In 7 days |
| `m` | In a month |
| `p` | Pick a date |
| `s` | Someday (park it) |
| `d` | Done |
| `x` | Drop |
| `e` | Edit text, area, deadline, repeat |
| `u` | Undo |
| `r` | Reopen, in Recently closed |

The command line is thin, calls the same functions as the web app, and exists for scripting and for your tests: `mono init`, `demo`, `serve`, `doctor`, `report`, `backup`, and `mono tasks import`, `list`, `add`, `done`, `drop`, `postpone`, `undo`, `export`.

## 8. Storage

- One SQLite file in the data home, through the standard library. Foreign keys on. No ORM: plain SQL, in one module per part.
- The schema version is stored in the file. Migrations are numbered, forward-only, and applied at start. Copy the file to `backups/` in the data home before migrating.
- `mono backup` makes a consistent copy with SQLite's backup API and keeps the last 30.
- The data home is created readable by me alone, and `mono doctor` checks that. It also warns if the data home is inside a folder that syncs to a cloud service.
- Backing up off the machine, encrypted, is my job. Say so in the README.

## 9. Stack and layout

Use the stack of my finance project, so the two can merge later: Python 3.12 or newer, `uv`, a `src/` layout, FastAPI with uvicorn and Jinja2 (and `python-multipart` for forms), pytest, ruff. Those are the runtime dependencies. `dateutil` is for tests only.

A suggested layout, not a mandate. Keep `core` to what tasks actually uses.

```text
src/mono/
  core/    data home and guards, database and migrations, change log,
           safe errors and report, demo generator
  tasks/   model, lists, repeat, importer, export, routes, templates
  web/     app, base template, static files
  cli.py
tests/
docs/spec.md  docs/tasks-design.md
AGENTS.md  README.md
```

## 10. Acceptance tests

All on invented data, all passing before you call a step done.

1. **Boundary.** Starting with a data home inside a git work tree is refused. The server binds to `127.0.0.1`. A request with another host name is refused, and so is a write from another site. No template refers to another host. Nothing under `src/mono` imports a network client.
2. **Leaks.** With the marker strings in the demo data, force failures: an unreadable line, a broken config, a database error. No marker appears in anything printed to the terminal, in an error page, in `mono report` or in `mono doctor`. The detail file in the data home is the one place a marker may appear.
3. **Import.** A dry run writes nothing. Apply creates exactly what the dry run listed. A second apply creates nothing. Untagged lines and lines in code fences are ignored. `📅` never becomes a deadline.
4. **Lists.** For any set of tasks and any "today", every open task is in exactly one list.
5. **Change log.** For random sequences of actions, undoing them all returns the starting state, and the state at each past moment can be rebuilt.
6. **Repeat.** Next dates match `dateutil.rrule`. Closing an occurrence creates exactly one successor. No series ever has two open tasks.
7. **Export.** mono's own format round-trips. The Taskwarrior format is accepted by a real `task import` when one is available.
8. **Web.** Each key's action changes a task as section 7 says, tested through the HTTP endpoints. Browser automation isn't required.
9. **Migrations.** A fresh data home and one upgraded from the previous version end with the same schema, and a backup exists from before the upgrade.

## 11. Order of work

Commit after each step. Each step leaves the repository working.

1. `AGENTS.md`, package, `mono init` and `doctor`, the data-home guards, safe errors and `mono report`, with tests 1 and 2.
2. `docs/tasks-design.md`.
3. The store, the change log, undo and the lists.
4. The demo generator, then the importer.
5. The web app: comb, Today, the other lists, the area switch, the keys.
6. Repeating tasks.
7. Backup and exports.
8. `README.md`: what it is, how to try it on demo data, and the exact steps for my first real import.

If you have to cut, cut in this order: the Taskwarrior export, Recently closed, the command-line commands the tests don't need. Never cut the boundary guards, the leak tests, undo, or the dry run.

## 12. Working with me

- Where this spec is silent, choose the simplest thing that meets sections 2 and 3, and list the choice in your report.
- Where you disagree with the spec, say so before building that part. I would rather hear it.
- Don't add anything from "Later" or "Not wanted", even when it looks easy.
- Stop and ask only when a choice would loosen a rule in section 3 or needs a runtime dependency that section 9 doesn't list.
- Follow my standing instructions for commits and pushing.

When you finish, report: what works and what doesn't, the commands to try it on demo data, the steps for my first real import, the choices you made that the spec didn't dictate, the line counts for source and tests, and what you would do next.

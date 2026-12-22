# mono

One private place for my tasks. It runs on this machine only, and its first
part is a task list that makes me decide about every task that has gone stale.

- **Comb.** Every task whose day has passed, or that never had one, waits here.
  One key each: today, tomorrow, in a week, in a month, a picked day, someday,
  done, or dropped. Nothing rolls over by itself.
- **Today, Later, Someday, Recently closed.** Every open task is in exactly one
  list.
- **Repeating tasks never pile up.** Closing one creates the next, and a
  series has one open task at a time.
- **Every change is logged and can be undone.** Nothing is ever deleted.
- **It imports from Markdown notes once,** read-only, and then it is where
  tasks change.

The full description is `docs/spec.md`. The decisions about tasks, and what
was taken from Taskwarrior and Obsidian Tasks, are in `docs/tasks-design.md`.

## What it will not do

The rules are in `AGENTS.md`, each with a test behind it. In short:

- The data lives in one folder, the **data home**, named by `MONO_HOME` or
  `--home`. There is no default, and mono refuses a folder inside a git
  repository.
- The web app listens on `127.0.0.1` only. That is fixed in the code. It
  makes no outbound request of any kind, and no page loads anything from
  another host. htmx is a file in this repository.
- Errors, logs, `mono doctor` and `mono report` never contain task text, tags,
  file names from the notes or settings. They are safe to paste to a hosted
  model. The screens, `mono tasks list` and the import report do contain
  tasks, and are not.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run mono --help
```

Every command below is run as `uv run mono …` from this folder.

## Try it on invented data

`mono demo` writes a complete invented data home and an invented notes folder
of 200 daily notes. The folder must be new or empty, and outside every
repository.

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
uv run mono backup
uv run mono tasks export
uv run mono tasks export --format taskwarrior
```

## The first real import

Do these in order. Nothing is written to the notes at any step.

1. **Choose the data home.** A new folder that is not inside a repository and
   not inside a folder that syncs to a cloud service. Put the line in your
   shell profile so that every command finds it.

   ```sh
   export MONO_HOME="$HOME/mono-data"
   uv run mono init
   ```

2. **Say where the notes are.** Edit `config.toml` in the data home. It has a
   comment on every setting: the notes folder, the folder of daily notes named
   `YYYYMMDD.md` inside it, any other files to read, which tags mean work and
   which mean personal, and the tag on repeating tasks.

3. **Check.**

   ```sh
   uv run mono doctor
   ```

   Every line should say `ok`, except the warning that there are no backups
   yet.

4. **Do the dry run, and read it.**

   ```sh
   uv run mono tasks import
   ```

   It writes nothing. It lists the files it read, the lines it could not
   read, by file and line number with the reason, the repeating lines that
   would come in without a repeat rule, and every task it would create with
   its area and day. Finished lines are skipped. `📅` becomes the day a task
   comes up, never a deadline.

   Fix a line in the notes and run it again as often as you like. A line you
   leave unread is simply not imported.

   This output contains your tasks. If something looks wrong and you want
   help with it, paste the output of `uv run mono report` instead. It has
   counts and masked shapes only.

5. **Import.**

   ```sh
   uv run mono tasks import --apply
   uv run mono backup
   ```

   The import is one change. `uv run mono tasks undo` straight afterwards
   takes all of it back.

6. **Start.**

   ```sh
   uv run mono serve
   ```

   Open <http://127.0.0.1:8321/>. It starts in the comb.

From here mono is where tasks change. Running the import again creates only
lines it has not seen, and lists, without acting on them, lines that were
ticked, edited or removed in the notes since.

## Keys

Each key presses a real button on the focused row. Tab reaches the same
buttons, and with the script switched off every row shows its own.

| Key | Action |
| --- | --- |
| `j` `k` | Move down, up |
| `t` | Today |
| `1` | Tomorrow |
| `w` | In 7 days |
| `m` | In a month |
| `p` | Pick a day |
| `s` | Someday (park it) |
| `d` | Done |
| `x` | Drop |
| `e` | Edit text, area, deadline, repeat |
| `u` | Undo |
| `r` | Reopen, in Recently closed |
| `n` | New task: text, area, Enter |
| `h` `l` | Previous, next list |
| `a` | Switch area: all, work, personal |
| `Esc` | Leave a box, or cancel |
| `?` | Show or hide the keys |

A repeat is written as `every day`, `every week`, `every week on Friday`,
`every month`, `every month on the 15th`, `every year`, `every March` or
`every March on the 15th`. To end a series, empty the repeat box of its open
task, then drop the task.

## Backups

`mono backup` makes a consistent copy of the store in `backups/` in the data
home and keeps the last 30. mono also makes a copy there before it changes
the store's layout after an update. `mono doctor` says how old the newest
copy is.

**Those copies are on the same disk as the data. Backing up off this machine,
encrypted, is your job.** mono makes no network connection and will not do it
for you.

To go back to a copy, stop `mono serve`, then put the copy in place of
`mono.db` in the data home.

`mono tasks export` writes every task and the whole change log as one JSON
file under `exports/` in the data home. `mono tasks restore FILE` reads it
into a new, empty data home, and checks every task against the log before it
keeps anything. With `--format taskwarrior` the export is JSON that
`task import` accepts. An export holds everything, so mono refuses to write
one inside a repository.

## When something goes wrong

An error prints one safe line. `--debug` adds where in the code it happened.
The full detail goes to `detail.log` in the data home. That file can contain
your data. It is for you, and `mono report` never reads it.

To ask for help, run these and paste what they print:

```sh
uv run mono doctor
uv run mono report
```

## Working on the code

Read `AGENTS.md` first. It holds the rules that outrank everything else.

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format .
```

The tests use invented data only and need a temp folder outside every git
work tree. The Taskwarrior export is tested against a real `task import`
when `task` is installed, and that test is skipped when it is not.

The pages can also be tried in a real browser: every key, and every form with
the script switched off. That check is opt-in, because it needs Playwright
and a browser, and `uv sync` installs neither.

```sh
uv run --group browser playwright install chromium   # once; downloads a browser
uv run --group browser pytest tests/test_browser.py
```

That download is made by a development tool, when you choose to run it. mono
itself still makes no request of any kind. To use a browser that is already
on the machine, set `MONO_TEST_BROWSER` to its path. `uv sync` takes
Playwright out again, and without it the check is skipped and says so.

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, importer, export, routes, templates
  web/     the app, its guards, base template, static files
  cli.py   the commands
  demo.py  the invented data
```

# mono

One private place for my tasks, my calendar and my time. It runs on this
machine only. Its first part is a task list that makes me decide about every
task that has gone stale.

- **Comb.** Every task whose day has passed, or that never had one, waits here.
  One key each: today, tomorrow, in a week, in a month, a picked day, someday,
  done, or dropped. Nothing rolls over by itself.
- **Today, Later, Someday, Recently closed.** Every open task is in exactly one
  list.
- **Repeating tasks never pile up.** Closing one creates the next, and a
  series has one open task at a time.
- **Every change is logged and can be undone.** Nothing is ever deleted, and
  an undo too many can be taken back.
- **It imports from Markdown notes once,** read-only, and then it is where
  tasks change.
- **The calendar is on the Today page,** read-only, from `.ics` files in a
  folder on this machine.
- **One clock tracks time,** started and stopped from a task, with a Time page
  for this week and last.

The starting spec is `docs/spec.md`. The decisions about tasks, and what was
taken from Taskwarrior and Obsidian Tasks, are in `docs/tasks-design.md`. The
calendar and time tracking are in `docs/calendar-and-time.md`.

## What it will not do

The rules are in `AGENTS.md`, each with a test behind it. In short:

- The data lives in one folder, the **data home**, named by `MONO_HOME` or
  `--home`. An installed mono that is told neither uses
  `~/.local/share/mono-data`. A checkout has no default, and mono refuses a
  folder inside a git repository.
- The web app listens on `127.0.0.1` only. That is fixed in the code. To use
  it from another device you run a tunnel yourself, behind a sign-in: see
  "Reaching mono from another device". It
  makes no outbound request of any kind, and no page loads anything from
  another host. htmx is a file in this repository. It never fetches a
  calendar: it reads files that are already on this machine.
- Errors, logs, the line `mono serve` prints for each request, `mono doctor`
  and `mono report` never contain task text, tags,
  what a calendar event says, file names from the notes or the calendar, or
  settings. They are safe to paste to a hosted model. The screens,
  `mono tasks list`, `mono time list`, `mono calendar` and the import report
  do contain your data, and are not.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). There
are two ways to have it, for two uses.

**To look at it, or to work on it,** run it from this folder, on invented
data:

```sh
uv sync
uv run mono --help
uv run mono dev                     # see "Try it on invented data"
```

**To use it for real,** install it apart from this folder, with one line:

```sh
curl -fsSL https://raw.githubusercontent.com/hrmnjt/mono/main/install.sh | sh
mono update                         # afterwards, to update
```

That installs `main` of this repository, with exactly the dependencies in
`uv.lock`, into an environment of its own under `~/.local/share/mono` (under
`XDG_DATA_HOME` instead, when that is set), and puts the `mono` command in
`~/.local/bin`. What it installs is a copy: it never holds what is checked
out anywhere, and it does not change when this folder does. After an update,
start `mono serve` again.

The `mono` command it writes is a small launcher. `mono update` is the
installer's: it fetches `main` and installs it again, when you type it.
`mono dev`, typed inside a checkout of mono, runs that checkout: the branch
that is checked out there, served on invented data, with the comment button
when the checkout has it (see "Commenting on the pages"). Everything else
goes to the app, which makes no request, checks for nothing, and does not
know how to update.

Keep the two apart, and open your data home with the installed `mono` only.
A checkout may be on a branch that changes the store in a way `main` does not
know yet, and a store written by a newer mono is refused by an older one. So
from here on `uv run mono …` is this folder, on invented data, and a bare
`mono …` is the installed one, on yours. `mono dev` inside a checkout is the
one thing of a checkout that the installed command runs, and it never opens a
data home.

## Try it on invented data

One command builds an invented notes folder of 200 daily notes, an invented
calendar and a data home, imports the notes, and serves the result:

```sh
uv run mono dev                     # then open http://127.0.0.1:8322/
```

The data goes in a temp folder that mono picks, one for each copy of the
code, outside every repository. It is kept from one run to the next, until
the system clears its temp folder or `uv run mono dev --reset` builds it
again. `mono dev` never reads `MONO_HOME`, and its port is not the one
`mono serve` uses, so it can run beside a mono that serves your own data. It
prints the `export MONO_HOME=…` line that points the other commands at the
same invented data, and where that data home's `detail.log` is: on invented
data, that file is the place to read a failure in full.

To take the steps one at a time, with the dry run of the import, `mono demo`
writes the same invented data into a folder you name. The folder must be new
or empty, and outside every repository.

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

## The first real import

Do these in order, with the installed `mono`. Nothing is written to the notes
at any step.

1. **Make the data home.**

   ```sh
   mono init
   ```

   With nothing named, that is `~/.local/share/mono-data`: one fixed place,
   so that a service and a terminal always open the same data. To keep it
   somewhere else, set `MONO_HOME` to a new folder that is not inside a
   repository and not inside a folder that syncs to a cloud service, in your
   shell profile and for anything that runs `mono serve` for you.

2. **Say where the notes are.** Edit `config.toml` in the data home. It has a
   comment on every setting: the notes folder, the folder of daily notes named
   `YYYYMMDD.md` inside it, any other files to read, which tags mean work and
   which mean personal, and the tag on repeating tasks.

3. **Check.**

   ```sh
   mono doctor
   ```

   Every line should say `ok`, except the warning that there are no backups
   yet.

4. **Do the dry run, and read it.**

   ```sh
   mono tasks import
   ```

   It writes nothing. It lists the files it read, the lines it could not
   read, by file and line number with the reason, the repeating lines that
   would come in without a repeat rule, and every task it would create with
   its area and day. Finished lines are skipped. `📅` becomes the day a task
   comes up, never a deadline.

   Fix a line in the notes and run it again as often as you like. A line you
   leave unread is simply not imported.

   This output contains your tasks. If something looks wrong and you want
   help with it, paste the output of `mono report` instead. It has
   counts and masked shapes only.

5. **Import.**

   ```sh
   mono tasks import --apply
   mono backup
   ```

   The import is one change. `mono tasks undo` straight afterwards
   takes all of it back.

6. **Start.**

   ```sh
   mono serve
   ```

   Open <http://127.0.0.1:8321/>. It starts in the comb.

From here mono is where tasks change. Running the import again creates only
lines it has not seen, and lists, without acting on them, lines that were
ticked, edited or removed in the notes since.

## The calendar

mono shows a calendar; it does not keep one. Name a folder of `.ics` files in
`config.toml` in the data home:

```toml
[calendar]
folder = "/the/full/path/to/a/folder"
```

A data home made before the calendar existed has no `[calendar]` section: add
those two lines. Leave the folder empty, or the section out, for no calendar.

mono reads every `.ics` file under that folder, never writes to them, and
never fetches anything. Getting the files there is done outside mono: export
a calendar from the app that holds it, or let a tool of your choice keep a
folder in step with it. mono reads the files again when one changes, so there
is nothing to restart.

The Today page then shows the day: whole-day events first, then the rest by
the time on this machine's clock, with the place if the event has one.
`mono calendar` prints the same, and `--on YYYY-MM-DD` prints another day.

Repeating events are followed when they repeat by day, week, month or year,
including shapes like "the last Friday of the month", days struck out, extra
days, and single occurrences that were moved or cancelled. A rule mono does
not follow (one that repeats by the hour, or by week number) shows the event
on its first day only. When that happens, or a file or an event cannot be
read, the strip says how many, and `mono report` says where, by position and
line number.

## Time tracking

There is one clock. `c` on a task starts it on that task, and `c` again stops
it. Starting it on another task stops it on the first. `C` stops it from any
page. While it runs, it shows above every list.

- Marking a task done, or dropping it, stops its clock.
- Stopping within a minute keeps nothing, so a slip of the key costs nothing.
  The clock is not undone by `u`.
- Each row shows the total time on its task.
- The **Time** page lists this week and last, by day and task, with totals by
  area. A week begins on Monday, and a stretch of time belongs to the day it
  began. "Earlier weeks" steps back two weeks at a time.
- On that page each stretch can be given another day or other times, or be
  removed. If the clock was left running, it is there however long ago it
  began: give it an end.
- Time worked without the clock is added at the top of that page: the task,
  the day, and the two times.
- A button that stops the clock only ever stops it. If the clock has stopped
  or moved on since the page was drawn, on another device for example, it
  says so and does nothing.

```sh
mono time start 3f2a      # a task id, or any unique start of one
mono time stop
mono time add 3f2a 09:00 10:30 --on 2026-12-20   # without --on, today
mono time list            # this week and last; it prints your tasks
mono time list --back 1   # the two weeks before those
```

## Reaching mono from another device

mono stays on this machine, with its data. To open it from a phone or another
computer, a tunnel on this machine can publish it under a host name of yours,
with a sign-in in front. This is set up outside mono. What follows is for
Cloudflare Tunnel with Cloudflare Access, on macOS. The steps were run end to
end on 2026-12-26. Cloudflare's screens change, so check each step as you go.

What changes when you do this:

- Pages and what you type pass through Cloudflare's network. It decrypts them
  on its side to pass them on, so it could read them. mono stores nothing
  there, and the data home stays on this machine.
- It works only while this machine is awake and both `mono serve` and the
  tunnel are running.
- Anyone who can pass the sign-in can read and change everything.

Each step ends with a check. Do not go on until it shows what it should.
`mono.example.com` stands for your host name everywhere below.

1. **Put the sign-in in place first.** In Cloudflare Zero Trust, add a
   self-hosted Access application for the host name, with a policy that
   allows only you, and a way to sign in. Note two things: the application's
   Audience (AUD) tag, and your team name. The team name is the part before
   `.cloudflareaccess.com` in the team domain that Zero Trust shows under
   Settings.
2. **Create the tunnel** on this machine with `cloudflared`, a program from
   Cloudflare that you install yourself:

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create mono
   ```

   The second command prints the tunnel's id and the path of its credentials
   file. That file is the tunnel's secret.
3. **Point it at mono and make it check the sign-in.** In
   `~/.cloudflared/config.yml`:

   ```yaml
   tunnel: <the tunnel's id>
   credentials-file: <the path `tunnel create` printed>
   ingress:
     - hostname: mono.example.com
       service: http://127.0.0.1:8321
       originRequest:
         access:
           required: true
           teamName: <your team name>
           audTag:
             - <the application's AUD tag>
     - service: http_status:404
   ```

   The `access` part makes `cloudflared` verify each request's sign-in token
   before it reaches mono. Do not leave it out: it is the lock. Then check
   the file. This must say `OK`:

   ```sh
   cloudflared tunnel ingress validate
   ```

4. **Tell mono the name.** In `config.toml` in the data home, set `host`
   under `[tunnel]`. A new data home already has that section, with an empty
   `host`: fill the line in. Adding a second `[tunnel]` section would make
   the file invalid.

   ```toml
   [tunnel]
   host = "mono.example.com"
   ```

   Start `mono serve` again. It now says that it also answers to the tunnel
   host name. Check that it does, and that it refuses a request with no
   sign-in:

   ```sh
   curl -si -H "Host: mono.example.com" 127.0.0.1:8321 | head -1
   ```

   `403 Forbidden` is right. `421` means mono has not picked the name up: it
   was not started again, or it is serving another data home.
5. **Publish the name, and check the lock before opening the tunnel.**

   ```sh
   cloudflared tunnel route dns mono mono.example.com
   curl -sI https://mono.example.com | head -5
   ```

   The answer must be a `302` whose `location` is at
   `<your team name>.cloudflareaccess.com`. The sign-in answers before the
   tunnel runs, so this shows that it is in front. If the name is not found
   yet, wait a minute and ask again. On any other answer, stop and go back
   to step 1.
6. **Open the tunnel and try it.**

   ```sh
   cloudflared tunnel run mono
   ```

   Open the name in a private window: Cloudflare's sign-in must come before
   anything of mono's. Then change something, such as adding a task, to see
   that a write gets through. `mono doctor` warns that a tunnel is named, as
   a reminder.

Both have to be running for the name to answer. To have that without a
terminal, this machine's service manager can start them when you log in, as
two jobs: one runs `mono serve` with `MONO_HOME` set, the other runs the
tunnel. That is set up outside mono, as the tunnel is, and has not been tried
here.

When it stops working:

| What you see | What it means |
| --- | --- |
| Cloudflare's error 1033 | The tunnel is not running. |
| Cloudflare's 502, "Unable to reach the origin service" | The tunnel is running and `mono serve` is not, or it is on another port. |
| "mono refuses a tunnel with no sign-in before it" | A request reached mono without the sign-in's header. The `access` part is missing from `config.yml`, and the Access application does not cover this host name. Stop the tunnel. |
| "mono did not answer", on a page that was open | Reload the page. The sign-in may have run out. |

The terminal where `mono serve` runs says what reached mono: one line for each
request, with the word `tunnel` on those that came by the name, and the reason
on those it refused. No line at all means that the request never reached mono,
so look at the tunnel. "When something goes wrong" says what a line holds.

mono still listens on `127.0.0.1` only. With the name set, it answers requests
addressed to that one name as well, and only when they carry the token header
Cloudflare Access adds. That catches a tunnel set up with no sign-in at all.
It is a seat belt: mono does not verify the token, `cloudflared` does.

If a page looks wrong through the tunnel, turn off Cloudflare features that
rewrite pages or add scripts to them for that host name. mono's pages are
meant to arrive as mono wrote them.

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
| `c` | Start the clock on this task, or stop it |
| `C` | Stop the clock, from any page |
| `u` | Undo: it says what was undone |
| `U` | Redo: put back what the last undo took away |
| `r` | Reopen, in Recently closed |
| `n` | New task: text, area, Enter |
| `h` `l` | Previous, next list |
| `a` | Switch area: all, work, personal |
| `Esc` | Leave a box, or cancel |
| `?` | Show or hide the keys |

A decision shows at once. Its row leaves and the focus moves to the next one
while the decision is on its way to mono, so the next key can follow as fast
as it is pressed. When the answer takes a while, the page says `sending…`.
When there is no answer at all, the rows that were waiting come back and the
page says that mono did not answer.

- A key that leaves the page waits for what is on its way: `h`, `l`, `e`, and
  `n` from a list other than Today. Until the page has turned, no other key
  is taken.
- While something is typed in a box, the page is left as it is. It is drawn
  again from mono's answer when the box is left.

A repeat is written as `every day`, `every week`, `every week on Friday`,
`every month`, `every month on the 15th`, `every year`, `every March` or
`every March on the 15th`. To end a series, empty the repeat box of its open
task, then drop the task.

## Backups

`mono backup` makes a consistent copy of the store in `backups/` in the data
home and keeps the last 30. mono also makes that copy itself, so there is one
without anyone remembering: when `mono serve` starts, and as a page is shown,
whenever the newest copy is more than a day old. If it cannot, the page says
so. `mono doctor` says how old the newest copy is.

When a new version of mono needs to change the store's layout, it tries the
change on a copy first and checks the copy: SQLite's own checks, and every
task against its change log. Only then does it keep a copy from before and
change the store itself. If the copy does not come through, the store is left
exactly as it was and mono says so and stops. Go back to the mono you had,
which still opens the store, and run `mono report`.

**Those copies are on the same disk as the data. Backing up off this machine,
encrypted, is your job.** mono makes no network connection and will not do it
for you.

To go back to a copy, stop `mono serve`, then put the copy in place of
`mono.db` in the data home.

`mono tasks export` writes every task, the whole change log and all the
tracked time as one JSON file under `exports/` in the data home. `mono tasks restore FILE` reads it
into a new, empty data home, and checks every task against the log before it
keeps anything. With `--format taskwarrior` the export is JSON that
`task import` accepts; Taskwarrior has nowhere to put tracked time, so that
export leaves it out. An export holds everything, so mono refuses to write
one inside a repository. The calendar is not exported: its files are yours
already.

## When something goes wrong

An error prints one safe line. `--debug` adds where in the code it happened.
The full detail goes to `detail.log` in the data home. That file can contain
your data. It is for you, and `mono report` never reads it.

While it runs, `mono serve` prints one line for each request, and `mono dev`
does the same:

```
14:02:11  GET      /{page}                 200     8 ms
14:02:15  POST     /tasks/{task_id}/act    303    21 ms  tunnel
14:02:20  GET      -                       421     0 ms  refused: wrong host
14:02:31  GET      /{page}                 500     4 ms  unexpected KeyError at mono/tasks/routes.py:214 in show
```

A line holds the time, the method, the route, the status, how long the answer
took, and the word `tunnel` when the request came by the tunnel's host name.
The route is the pattern the code names it by, such as `/tasks/{task_id}/act`,
and never the address that was asked for, so no task id is in it. `-` means
that no route was matched. A request that mono refused has the reason after
it: `wrong host`, `no sign-in token`, `another site` or `method`. One that
failed has the same safe line the error page shows. A static file that was
served gets no line.

Nothing in a line is taken from the request: not the address, a query, a
header, the host name, or anything that was typed. So these lines are safe to
paste too.

The tasks do not wait on the parts built around them. If the calendar cannot
be read, the Today page says so where the calendar would be. If time tracking
cannot be read, each page says so, hides the clock and its buttons, and the
tasks work as before: a task still moves, closes and undoes, and
`mono tasks list` still lists. `mono doctor` makes every check it can, even
when one of them fails.

To ask for help, run these and paste what they print:

```sh
mono doctor
mono report
```

## Working on the code

Read `AGENTS.md` first. It holds the rules that outrank everything else.
What was noticed and not decided yet is in `docs/open.md`.

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mono dev                     # the pages, on invented data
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
uv run --group browser pytest tests/test_browser.py
```

That download is made by a development tool, when you choose to run it. mono
itself still makes no request of any kind. To use a browser that is already
on the machine, set `MONO_TEST_BROWSER` to its path. `uv sync` takes
Playwright out again, and without it the check is skipped and says so.

Every pull request runs the lint and all of these tests on GitHub, with
Taskwarrior and a browser installed there, so nothing is skipped.

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, importer, export, routes, templates
  time/    the clock and its spans, the Time page
  calendar/  reading .ics files, repeat rules, the strip on the Today page
  web/     the app, its guards, base template, static files
  cli.py   the commands
  demo.py  the invented data
```

## Commenting on the pages

To work on how mono looks and feels, a comment can be written on any part of
any page, on invented data. This is a development tool in `tools/feedback`
and no part of mono: nothing under `src/mono` knows it is there.

```sh
uv run python -m tools.feedback                    # a new folder under /tmp each time
uv run python -m tools.feedback ~/mono-feedback    # a folder you name, to carry on in
```

The tool builds the invented demo in a folder, imports its tasks, and serves
mono on it at `http://127.0.0.1:8322/`, beside a mono of your own on its
usual port. It only ever serves a demo it made itself: it takes no data home,
does not read `MONO_HOME`, and refuses any other folder.

With no folder named, it makes a new one under `/tmp` every time it starts
and says which, so each start is a fresh demo with no comments. That suits
one sitting: comment, copy the comments, stop. The machine clears `/tmp` in
time, and when it restarts. To gather comments over several sittings, name a
folder: a new or empty one outside every repository, or one the tool made
before, which it carries on with as it was left.

Every page is mono's own, with a button in the corner.

- Press `!`, or the button. A box opens to type in.
- Click anything on the page to say what the comment is about. While the box
  is open a click points and presses nothing, and no key reaches mono.
- Enter saves. Shift+Enter starts a new line. Esc closes the box and keeps
  what was typed.

`/feedback/comments` lists them. Remove the ones not wanted, and "Copy all"
puts the rest on the clipboard, to paste to the model that works on the
code. They are also in `feedback/comments.jsonl` in that folder.

A comment holds the words typed into it and where it was made: the page, the
element's tags, ids and classes, the id of the task in that row, the window's
size, and the keys pressed before it outside any text box. It never holds
what the page said.

Its tests are `tests/test_feedback.py`, and `tests/test_feedback_browser.py`
for the box itself, which is opt-in like the other browser check.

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
  an undo too many can be taken back. The **Audit log** page shows every
  change, with what was there before.
- **It imports from Markdown notes once,** read-only, and then it is where
  tasks change.
- **The calendar is on the Today page,** read-only, from `.ics` files in a
  folder on this machine.
- **One clock tracks time,** started and stopped from a task, with a Time page
  for this week and last.

What has been decided, and why, is in `docs/decisions.md`. The decisions about
tasks, and what was taken from Taskwarrior and Obsidian Tasks, are in
`docs/tasks-design.md`. The calendar and time tracking are in
`docs/calendar-and-time.md`.

## Your data stays with you

- The data lives in one folder, the **data home**. For an installed mono
  that is `~/.local/share/mono-data`, unless `MONO_HOME` or `--home` names
  another folder. mono refuses a folder inside a git repository.
- The web app listens on `127.0.0.1` only. That is fixed in the code. To use
  it from another device you run a tunnel yourself, behind a sign-in: see
  "Reaching mono from another device". The app makes no outbound request and
  has no telemetry, and no page loads anything from another host: htmx is a
  file in this repository. It never fetches a calendar: it reads files that
  are already on this machine.
- Errors, logs, the line `mono serve` prints for each request, `mono server`,
  `mono doctor` and `mono report` never contain task text, tags, what a
  calendar event says, file names from the notes or the calendar, or
  settings. They are safe to paste to a hosted model. The screens,
  `mono tasks list`, `mono time list`, `mono calendar` and the import report
  do contain your data, and are not.

How each of these is done is in `docs/decisions.md`.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). One
line installs it:

```sh
curl -fsSL https://raw.githubusercontent.com/hrmnjt/mono/main/install.sh | sh
```

That installs `main` of this repository, with exactly the dependencies in
`uv.lock`, into an environment of its own under `~/.local/share/mono` (under
`XDG_DATA_HOME` instead, when that is set), and puts the `mono` command in
`~/.local/bin`. What it installs is a copy: it never holds what is checked
out anywhere, and it does not change when a checkout does.

The commands, as you type them:

```sh
mono init              # once: make the data home
mono serve             # the web app, at http://127.0.0.1:8321/
mono server            # on macOS: how mono, its tunnel and its preview are running
mono server restart    # start them at login and now, or start them again
mono server stop       # stop them
mono update            # fetch main and install it again
mono update preview    # make the preview of main, or bring it to the latest main
mono dev               # in a checkout: that checkout, on invented data
mono dev check         # in a checkout: what a pull request is held to
mono dev real          # in a checkout, for an emergency: see "Working on the code"
mono                   # every command: tasks, time, calendar, backup, doctor, report
```

- **The data home** is `~/.local/share/mono-data`, unless `MONO_HOME` or
  `--home` names another folder. It is one fixed place, so that a terminal
  and a service always open the same data. Only an installed mono has this
  default: code that runs from a checkout has none, and never finds your
  data by itself.
- **`mono serve`** is the web app, for as long as its terminal is open.
  **`mono server`** keeps it running without one, on macOS: see "Keeping it
  running on macOS".
- **`mono update`** is the installer again. It fetches `main` and installs
  it, when you type it and at no other time. A mono that `mono server` keeps
  running is started again on the new code. One that runs in a terminal is
  yours to start again.
- **The `mono` command is a small launcher.** It hands `update` to the
  installer, `dev` to the development tool of the checkout it is typed in,
  and everything else to the app.

Keep the two apart, and open your data home with the installed `mono` only.
A checkout may be on a branch that changes the store in a way `main` does not
know yet, and a store written by a newer mono is refused by an older one. So
`mono …` is the installed one, on your data, and `mono dev` is a checkout, on
invented data.

## Start it

```sh
mono init
mono serve
```

`mono init` makes the data home, and `mono serve` starts the web app: open
<http://127.0.0.1:8321/>. It starts in the comb, which is empty. `n` adds a
task, and `?` shows the keys.

- To bring tasks in from Markdown notes, see "The first real import".
- To look around a few hundred invented tasks first, see "Try it on invented
  data".
- To keep it running without a terminal, see the next section.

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
   shell profile. `mono server restart` puts a folder that is named into the
   service it sets up.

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

   Open <http://127.0.0.1:8321/>. It starts in the comb. On macOS,
   `mono server restart` starts it instead, and keeps it running.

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

## The audit log

The **Audit log** page, the last one along the top of every page, shows
every change to a task, newest first, day by day: when it was made, what
happened (added, changed, moved, done, dropped, reopened, undone and so on),
which task, what each field held before and after, and where the change came
from: the pages, the command line, an import from the notes, or a repeat
rule.

- Changes made by one decision stay together. An import is one decision, and
  is folded until you open it.
- A change that was undone since is marked so. Nothing leaves the log: an
  undo is one more entry.
- A task's name leads to its own page, and comes back to the log.
- "Earlier changes" goes further back, as far as the first one.
- Time on the clock is not in this log yet. It is on the Time page.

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

To go back to a copy, stop mono (`mono server stop`, or Ctrl+C where
`mono serve` runs), then put the copy in place of `mono.db` in the data home.

`mono tasks export` writes every task, the whole change log and all the
tracked time as one JSON file under `exports/` in the data home. `mono tasks restore FILE` reads it
into a new, empty data home, and checks every task against the log before it
keeps anything. With `--format taskwarrior` the export is JSON that
`task import` accepts; Taskwarrior has nowhere to put tracked time, so that
export leaves it out. An export holds everything, so mono refuses to write
one inside a repository. The calendar is not exported: its files are yours
already.

## Keeping it running on macOS

`mono serve` runs for as long as its terminal does. `mono server` hands mono
to launchd instead, which starts it when you log in and starts it again when
it fails:

```sh
mono server restart
mono server
mono server stop
```

- **`mono server restart`** sets up what is missing and starts it, or starts
  it again. It makes the data home when there is none. For each service it
  writes one file into `~/Library/LaunchAgents`, with the full path of the
  program in it, so nothing depends on your shell's settings. Type it again
  after something a service depends on has changed: a data home named in
  `MONO_HOME`, the preview's name, a program that moved.
- **`mono server`** says how each service is, which revision is installed,
  and what can be typed. It leaves with 0 when mono is running and so is
  every other service that is set up, and with 1 otherwise. Nothing it
  prints is your data.
- **`mono server stop`** stops them, the tunnel first. Their files stay, so
  they start again at the next `mono server restart`, and when you next log
  in. To stop them for good, also remove the `com.hrmnjt.mono*.plist` files
  from `~/Library/LaunchAgents`.
- **`mono server restart NAME`** starts one of them again: `mono`, `tunnel`
  or `preview`.

There are up to three services:

| Service | What it runs | When it is set up |
| --- | --- | --- |
| `mono` | `mono serve`, on your data, on port 8321 | Always. |
| `tunnel` | `cloudflared tunnel run` | When `cloudflared` is installed and `~/.cloudflared/config.yml` is there: see "Reaching mono from another device". |
| `preview` | `main` on invented data, on port 8322 | Once `mono update preview` has made it: see "The preview". |

Each has a log in `~/.local/state/mono/`. `mono.log` holds the line for each
request and is safe to paste. `tunnel.log` is what `cloudflared` prints, your
host names included. `preview.log` holds invented data only. Nothing trims
these files.

This was written on 2026-12-27 and has been tried against a stand-in for
launchd only. It has not yet run on a Mac.

On another system `mono server` says that there is no launchd, and
`mono serve` is the command to give to whatever keeps programs running there.

## Reaching mono from another device

mono stays on this machine, with its data. To open it from a phone or another
computer, a tunnel on this machine can publish it under a host name of yours,
with a sign-in in front. The tunnel is a program of its own with a config of
its own. What follows is for Cloudflare Tunnel with Cloudflare Access, on
macOS. The steps were run end to end on 2026-12-26. Cloudflare's screens
change, so check each step as you go.

What changes when you do this:

- Pages and what you type pass through Cloudflare's network. It decrypts them
  on its side to pass them on, so it could read them. mono stores nothing
  there, and the data home stays on this machine.
- It works only while this machine is awake and both mono and the tunnel
  are running.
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
     - hostname: preview.example.com
       service: http://127.0.0.1:8322
       originRequest:
         access:
           required: true
           teamName: <your team name>
           audTag:
             - <the AUD tag of the preview's application>
     - service: http_status:404
   ```

   The `access` part makes `cloudflared` verify each request's sign-in token
   before it reaches mono. Do not leave it out: it is the lock, and each
   name that is published needs one of its own. The second rule is for the
   preview: leave it out until you want one, see "The preview". The `tunnel`
   line says which tunnel this is, so `cloudflared tunnel run` needs no name,
   and that is how `mono server` runs it.

   This file is `cloudflared`'s own. Keep it wherever you keep your
   configuration, with a link at `~/.cloudflared/config.yml` if it lives
   elsewhere. mono neither reads nor checks it, so the `access` parts are
   yours to keep right. The secrets are the two files beside it, the
   credentials file and `cert.pem`: those belong in no repository.

   Then check the file. This must say `OK`:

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

   Start mono again: `mono server restart`, or `mono serve` in its
   terminal, which then says that it also answers to the tunnel host name.
   Check that it does, and that it refuses a request with no sign-in:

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
   cloudflared tunnel run
   ```

   Open the name in a private window: Cloudflare's sign-in must come before
   anything of mono's. Then change something, such as adding a task, to see
   that a write gets through. `mono doctor` warns that a tunnel is named, as
   a reminder.

Both have to be running for the name to answer. On macOS, stop the tunnel in
its terminal and type `mono server restart`: with `cloudflared` installed and
its config in place, the tunnel becomes a service beside mono, and both start
when you log in. `mono server` says how each is.

When it stops working:

| What you see | What it means |
| --- | --- |
| Cloudflare's error 1033 | The tunnel is not running. `mono server` says how it is, and `~/.local/state/mono/tunnel.log` says why. |
| Cloudflare's 502, "Unable to reach the origin service" | The tunnel is running and mono is not, or it is on another port. |
| "mono refuses a tunnel with no sign-in before it" | A request reached mono without the sign-in's header. The `access` part is missing from `config.yml`, and the Access application does not cover this host name. Stop the tunnel. |
| "mono did not answer", on a page that was open | Reload the page. The sign-in may have run out. |

The terminal where `mono serve` runs, or `~/.local/state/mono/mono.log` when
it is a service, says what reached mono: one line for each request, with the
word `tunnel` on those that came by the name, and the reason on those it
refused. No line at all means that the request never reached mono, so look at
the tunnel. "When something goes wrong" says what a line holds.

mono still listens on `127.0.0.1` only. With the name set, it answers requests
addressed to that one name as well, and only when they carry the token header
Cloudflare Access adds. That catches a tunnel set up with no sign-in at all.
It is a seat belt: mono does not verify the token, `cloudflared` does.

If a page looks wrong through the tunnel, turn off Cloudflare features that
rewrite pages or add scripts to them for that host name. mono's pages are
meant to arrive as mono wrote them.

## The preview

The preview is `main` on invented data: a second mono beside the one that
holds your tasks, to look at what has been merged before `mono update`
installs it. It is the development tool, running in a clone of `main`, so its
pages carry the strip that says which revision they are, and comments can be
made on them.

```sh
mono update preview
mono server restart
```

- **`mono update preview`** makes the clone beside the installed mono, in
  `~/.local/share/mono/preview`, with an environment of its own. Typed
  again, it brings the clone to the latest `main`, and starts the preview
  again when it runs as a service. The preview follows `main` only when you
  type this: nothing checks by itself.
- **`mono server restart`** then keeps it running on macOS, at
  <http://127.0.0.1:8322/>. Elsewhere, or by hand, it is
  `uv run python -m tools.dev --port 8322` in the clone.
- **The clone is not a place to work.** What is changed in it is thrown away
  for `main` at the next update. What git ignores there stays: the comments
  made on its pages, in `scratch/`.

To publish it, behind a sign-in as mono is:

1. **Give it a name at Cloudflare.** Add an Access application for the name,
   as in step 1 of "Reaching mono from another device". Add the second rule
   to `cloudflared`'s config, as in step 3, with the `access` part of that
   application. Then publish the name:

   ```sh
   cloudflared tunnel route dns mono preview.example.com
   ```

2. **Tell mono the name.** In `config.toml` in the data home, under
   `[tunnel]`. A data home made before the preview existed has no such line:
   add it there.

   ```toml
   preview = "preview.example.com"
   ```

3. **Start both again.**

   ```sh
   mono server restart
   ```

   The name is given to the preview when this is typed.

The preview answers to that name only for requests that carry the sign-in's
header, as mono does for its own. It has none of your data to show: its
tasks are invented. By hand, the name is passed as
`MONO_DEV_HOST=preview.example.com` before the command above.

## When something goes wrong

An error prints one safe line. `--debug` adds where in the code it happened.
The full detail goes to `detail.log` in the data home. That file can contain
your data. It is for you, and `mono report` never reads it.

While it runs, `mono serve` prints one line for each request, and `mono dev`
does the same. When mono runs as a service, the lines are in
`~/.local/state/mono/mono.log`, and `mono server` says whether it is running:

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
paste too. After a failure, `mono dev` also prints the traceback in full. Its
data is invented, so that is safe as well.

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

## Try it on invented data

Clone the repository, and in the clone:

```sh
mono dev                            # or: uv run python -m tools.dev
```

That builds an invented notes folder of 200 daily notes, an invented calendar
and a data home, imports the notes, serves the result with the code that is
checked out, and prints the address to open. It needs no installed mono:
`uv run python -m tools.dev` is the same thing, and `uv` installs what the
lock file names the first time.

- **Each checkout has its own invented data and its own port,** the same
  every time, so two worktrees run side by side. The data is in a temp
  folder, outside every repository, and is kept from one run to the next.
  The port is taken from the checkout's path, between 8400 and 8899, so it
  never meets a mono that serves your own data on 8321. `--port N` fixes it.
- **A strip along the bottom of every page** says "invented data", the branch
  and the revision. It has a link to the audit log, a **Reset** button that
  builds the invented data again, and the comment button: see "Commenting on
  the pages". When the data that is there cannot be opened by the code that
  is checked out, as after a change to the store, it is built again by
  itself.
- **It starts again when the code changes:** Python under `src/mono` or
  `tools`. Templates, styles and the script show on the next page without
  that. Code that cannot start is shown in the terminal, and it waits for
  the next change.
- **The terminal shows a line for each request,** as `mono serve` does, and
  a failure in full, traceback and values: the data is invented.

To take the steps one at a time, with the dry run of the import, `mono demo`
writes the same invented data into a folder you name. The folder must be new
or empty, and outside every repository. From a checkout, `uv run mono` is
that checkout's own app:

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

## Working on the code

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. What has been decided is in
`docs/decisions.md`, and what has not is in `docs/open.md`.

```sh
mono dev                            # this checkout, served on invented data
mono dev check                      # what a pull request is held to
```

Both are typed anywhere inside a checkout, and the installed launcher runs
that checkout's tool with `uv`. Without an installed mono they are
`uv run python -m tools.dev` and `uv run python -m tools.dev check`.
`mono dev` is described under "Try it on invented data".

`mono dev check` runs the lint, the format check, every test,
`sh -n install.sh`, and shellcheck where there is one. It ends by saying what
was skipped and why, and fails when anything failed. One at a time, they are:

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
sh -n install.sh
shellcheck --shell=sh install.sh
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
uv run --group browser pytest tests/test_browser.py tests/test_dev_browser.py
```

That download is made by a development tool, when you choose to run it. mono
itself still makes no request of any kind. To use a browser that is already
on the machine, set `MONO_TEST_BROWSER` to its path. `uv sync` takes
Playwright out again, and without it the check is skipped and says so.

Every pull request runs the lint and all of these tests on GitHub, with
Taskwarrior and a browser installed there, so nothing is skipped.

### A new shape in the invented data

The invented data holds every shape the importer and the pages have to cope
with. Each shape that must be there whatever the seed is a small function in
`src/mono/demo.py`, listed in `CASES`. To add one, write a function that
takes a `Demo`, say in its docstring what the shape is, and add it to the
end of the list:

```python
def a_day_to_start_and_no_day_it_is_for(demo: Demo) -> None:
    """A day to start on, with no day that it is for."""
    demo.note(2, f"- [ ] Renew the passport #personal ⏳ {demo.day(30)}")


CASES = (
    ...,
    a_day_to_start_and_no_day_it_is_for,
)
```

`demo.note(ago, line, …)` puts lines at the end of the daily note of that
many days ago, and `demo.task(…)` makes a task in mono itself. A test builds
and imports every case by its name, and the Reset button puts the new one on
the pages.

This is also how a bug seen on your own data is worked on. Nobody needs the
data: `mono report` shows its shape, as counts and masked samples. A case
with that shape, in invented words, makes the bug happen in a checkout, and
it stays as the test that the bug is gone.

### When a bug does not show on invented data

`mono dev real` is for that, and for nothing else. Typed in a checkout:

1. The installed mono makes a whole copy of your data home, store and
   settings, in one private folder in the temp folder
   (`mono backup --to` does this). The copy's settings name no tunnel host.
2. The checkout's code serves the copy. It is given the copy and nothing
   else: not your data home, and not where it is.
3. When it stops, the copy is removed. One that was left behind, after a
   crash, is removed the next time `mono dev` or `mono dev real` starts.

The strip is red and says that this is a copy of your real tasks, thrown
away when it stops. What you change there changes nothing of yours. There is
no reset and no comment button, nothing is written into the checkout, and
the terminal keeps to the safe line for each request, with no traceback. The
full detail of a failure is in `detail.log` inside the copy, and goes with
it.

```text
src/mono/
  core/    data home, store and migrations, clock, safe errors, doctor and report
  tasks/   store and lists, repeat, importer, export, routes, templates
  time/    the clock and its spans, the Time page
  calendar/  reading .ics files, repeat rules, the strip on the Today page
  web/     the app, its guards, base template, static files
  cli.py   the commands
  server.py  `mono server`: the services that launchd keeps running
  demo.py  the invented data
tools/dev/   `mono dev`: the development tool. No part of the app
install.sh   the installer, and the `mono` launcher it writes
```

## Commenting on the pages

To work on how mono looks and feels, a comment can be written on any part of
any page that `mono dev` serves, on invented data. This is part of the
development tool in `tools/dev` and no part of mono: nothing under `src/mono`
knows it is there.

Every page is mono's own, with the strip along the bottom.

- Press `!`, or the comment button in the strip. A box opens to type in.
- Click anything on the page to say what the comment is about. While the box
  is open a click points and presses nothing, and no key reaches mono.
- Enter saves. Shift+Enter starts a new line. Esc closes the box and keeps
  what was typed.

The comments are kept in `scratch/comments.jsonl` at the top of the
checkout, a folder that git ignores. They are there for whoever works in
that checkout, a model included, to read. Reset does not touch them. The
count in the strip leads to `/dev/comments`, which lists them: remove the
ones not wanted, and "Copy all" puts the rest on the clipboard.

A comment holds the words typed into it and where it was made: the page, the
element's tags, ids and classes, the id of the task in that row, the window's
size, and the keys pressed before it outside any text box. Of the page's
address it keeps the path, without what was asked after it. It never holds
what the page said.

The tool's tests are `tests/test_dev.py`, and `tests/test_dev_browser.py` for
the strip and the box themselves, which is opt-in like the other browser
check.

# mono

One private place for my tasks. It runs on this machine only, and makes me
decide about every task that has gone stale.

- **Comb.** Every task whose day has passed, or that never had one, waits here.
  One key each: today, tomorrow, in a week, in a month, a picked day, someday,
  done, or dropped. Nothing rolls over by itself.
- **Today, Later, Someday, Recently closed.** Every open task is in exactly one
  list.
- **Repeating tasks never pile up.** Closing one creates the next.
- **Every change is logged and can be undone.** Nothing is ever deleted, and
  the Audit log page shows every change.
- **Tasks come in from Markdown notes.** mono reads them and never writes to
  them.

Your data stays in one folder on your machine. The app listens on `127.0.0.1`
only, sends nothing anywhere, and loads nothing from another host.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
curl -fsSL https://raw.githubusercontent.com/hrmnjt/mono/main/install.sh | sh
mono init       # once: make the data home
mono serve      # the web app, at http://127.0.0.1:8321/
```

That installs `main` of this repository into an environment of its own under
`~/.local/share/mono`, and puts the `mono` command in `~/.local/bin`.
`mono update` fetches `main` and installs it again.

Your data is in `~/.local/share/mono-data`, unless `MONO_HOME` or `--home`
names another folder. mono refuses a folder inside a git repository.

## Use it

Open <http://127.0.0.1:8321/>. It starts in the comb. `n` adds a task, and
`?` lists the keys.

| Keys | What they do |
| --- | --- |
| `j` `k` | Move down, up |
| `t` `1` `w` `m` `p` | Today, tomorrow, in 7 days, in a month, pick a day |
| `s` `d` `x` | Someday, done, drop |
| `n` `e` | New task, edit |
| `u` `U` | Undo, redo |
| `h` `l` `a` | Previous list, next list, switch area: all, work, personal |
| `r` | Reopen, in Recently closed |

A repeat is written as `every day`, `every week on Friday`, `every month on
the 15th`, `every year` or `every March on the 15th`. To end a series, empty
the repeat box of its open task, then drop the task.

`mono` alone lists every command.

## Bring tasks in from notes

mono reads task lines written in the Obsidian Tasks emoji format.

1. **Say where the notes are,** in `config.toml` in the data home. Every
   setting there has a comment.
2. **Check:** `mono doctor`.
3. **Do the dry run:** `mono tasks import`. It writes nothing. It lists every
   task it would create, and every line it could not read, by file and line
   number with the reason.
4. **Import:** `mono tasks import --apply` creates what the dry run showed.
   `mono tasks undo` straight afterwards takes all of it back.

From then on mono is where tasks change. Running the import again creates
only lines it has not seen. `📅` becomes the day a task comes up, never a
deadline.

## Backups

`mono backup` makes a copy of the store in `backups/` in the data home and
keeps the last 30. mono also makes one a day by itself. To go back to a copy,
stop mono and put the copy in place of `mono.db`.

**Those copies are on the same disk as the data. Backing up off this machine,
encrypted, is your job.**

`mono tasks export` writes every task and the whole change log as one JSON
file, and `mono tasks restore FILE` reads it into an empty data home.

## Keep it running, and reach it from another device

On macOS, launchd can keep mono running without a terminal:

```sh
mono server restart    # start it at login and now, or start it again
mono server            # how it is running
mono server stop
```

To open mono from a phone, a tunnel on this machine publishes it under a host
name of yours, behind a sign-in. `docs/running.md` has the steps for
Cloudflare Tunnel. It also describes the preview: `main` on invented data, to
look at before `mono update`.

## When something goes wrong

An error prints one line with nothing of your tasks in it. The full detail
goes to `detail.log` in the data home, which can contain your data and is for
you alone.

To ask for help, run these and paste what they print. They hold counts and
masked shapes, never what a task says:

```sh
mono doctor
mono report
```

## Work on the code

```sh
git clone https://github.com/hrmnjt/mono
cd mono
uv run python -m tools.dev          # this checkout, served on invented data
uv run python -m tools.dev check    # the lint and every test
```

With mono installed, those two are `mono dev` and `mono dev check`, typed
anywhere in a checkout.

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. Under `docs/`:

- `development.md`: the development tool, the invented data, and commenting
  on the pages.
- `decisions.md`: what has been decided, and why.
- `open.md`: what has not been decided yet.
- `running.md`: services, the tunnel and the preview.

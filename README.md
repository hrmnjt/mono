# mono

One private place for my tasks. It runs on this machine only, puts everything
on one page with three places, and lets neglected tasks rise and then drift
out of the way by themselves.

- **One page, three places:** Today, Later this week (starting over on
  Saturday), and Maybe for everything else.
- **Bubbling up and drifting:** tasks passed over in Today rise up and say for
  how many opened days, then move to Maybe by themselves unless they have a
  hard date. What has bubbled up sits on the left; a three-week calendar sits
  at the bottom right.
- **One centred bar:** add (`n`), search (`/`), and command/shortcut lookup
  (`>` or `?`), with natural dates (`>fri`), hard dates (`!12 mar`), repeats
  (`>sat every week`), free `#tags`, steps (`- step`), and already-done lines
  (`x done`).
- **Every change is logged and can be undone.** Nothing is ever deleted, and
  the Audit log (`/log`, key `L`) shows every change on its own page.

Your data stays in one folder on your machine. The app listens on `127.0.0.1`
only, sends nothing anywhere, and loads nothing from another host.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/hrmnjt/mono
mono init       # once: make the data home
mono serve      # the web app, at http://127.0.0.1:8321/
```

Your data is in `~/.local/share/mono-data`, unless `MONO_HOME` or `--home`
names another folder. mono refuses a folder inside a git repository.

## Use it

Open <http://127.0.0.1:8321/>. Press `?` for all keys, `.` for settings.

| Keys | What they do |
| --- | --- |
| `j` `k` | Move down, up |
| `[` `]` `g` `m` | Previous/next place (or day), Today, Maybe |
| `l` `h` | Open/close a task's steps |
| `t` `p` `d` `T` | Today (or still today), due, done/reopen/tick, pin as Now |
| `n` `s` `i` | New line, add step, edit line (empty removes) |
| `/` `Tab` `Esc` | Find (words, `#tags`, task number), swap new/find, back |
| `u` `U` | Undo, redo |
| `>` `?` `.` `L` | Command palette, Settings dials & palette (Nord / Gruvbox), Audit log |

`mono` alone lists every command.

## Backups

`mono backup` makes a copy of the store in `backups/` in the data home and
keeps the last 30. mono also makes one a day by itself.

`mono tasks export` writes every task, the whole change log, seen days, and
settings as one JSON file, and `mono tasks restore FILE` reads it into an
empty data home.

## Keep it running, and reach it from another device

On macOS, launchd can keep mono running without a terminal:

```sh
mono server restart    # start it at login and now, or start it again
mono server            # how it is running
mono server stop
```

To open mono from a phone, a tunnel on this machine publishes it under a host
name of yours, behind a sign-in. `docs/running.md` has the steps for
Cloudflare Tunnel.

## Work on the code

```sh
git clone https://github.com/hrmnjt/mono
cd mono
uv run mono dev          # this checkout, served on invented data
uv run mono dev check    # the lint and every test
```

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control.

# mono

One private place for my tasks. It runs on this machine only, puts everything
on one page with two places (Today and Maybe), and lets neglected tasks rise
and then drift out of the way by themselves.

- **One page, two places:** **Today** (your focused ~5-item plan for today) and
  **Maybe** (your infinite pool of everything else). New tasks land in Maybe by
  default; press `t` to pull what you want into Today.
- **One date = deadline:** give a task a deadline (`>fri`, `>12 mar`,
  `>20260315`, or `>sat every week`). Approaching deadlines warn you on the
  left and appear on the 3-week calendar; when a deadline arrives (or passes),
  the task enters Today automatically and never drifts away.
- **Golden Tickets (`T`) & gentle drift:** press `T` on any task (in Today or
  Maybe) to give it a Golden Ticket — highlighted in gold and floated straight
  to the top. Untouched Today tasks without an arrived deadline drift quietly
  back to Maybe after 7 opened days.
- **One centred bar:** add (`n`), search (`/` — words, `#tags`, `*` for Golden
  Tickets), and command lookup (`>` or `?`), with steps (`- step`) and
  already-done lines (`x done`).
- **Every change is logged and can be undone.** Nothing is ever deleted, and
  the Audit log (`/log`, key `L`) shows every change on its own page.

Your data stays in one folder on your machine. The app listens on `127.0.0.1`
only, sends nothing anywhere, and loads nothing from another host.

## Install

mono needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/hrmnjt/mono
mono start      # creates the data home if needed and starts mono on http://127.0.0.1:8321/
```

Your data is in `~/.local/share/mono-data`, unless `MONO_HOME` or `--home`
names another folder. mono refuses a folder inside a git repository.

## Use it

Open <http://127.0.0.1:8321/> (you can also install it as a standalone PWA via
your browser's install button or Safari's *File → Add to Dock…* to `Cmd+Tab` to
it). Press `?` or `>` for commands, `.` for settings.

| Keys | What they do |
| --- | --- |
| `j` `k` | Move down, up |
| `[` `]` `g` `m` | Previous/next place (or day), jump to Today, jump to Maybe |
| `l` `h` | Open/close a task's steps |
| `t` `M` `p` `d` `T` | Pull to Today, send to Maybe, deadline, done/reopen, Golden Ticket |
| `n` `s` `i` | New line (to Maybe; `>today` for Today), add step, edit line |
| `/` `Tab` `Esc` | Find (words, `#tags`, `*` golden, number), swap new/find, back |
| `u` `U` | Undo, redo |
| `>` `?` `.` `L` | Command palette, Settings dials & palette (Nord / Gruvbox), Audit log |

`mono` alone lists every command.

## Backups

`mono backup` makes a copy of the store in `backups/` in the data home and
keeps the last 30. mono also makes one a day by itself.

`mono tasks export` writes every task, the whole change log, seen days, and
settings as one JSON file, and `mono tasks restore FILE` reads it into an
empty data home.

## Keep it running on macOS

`mono` runs in the background under `launchd` on macOS:

```sh
mono start               # set up and start mono (creates data home if missing)
mono status              # see whether mono is running
mono restart             # restart it
mono stop                # stop it until the next start or login
mono update [--backup]   # install the latest mono and restart if running
```

Logs live in `~/.local/state/mono/mono.log`. See `docs/running.md` for details.

mono answers `127.0.0.1` and `localhost` only. To open it from another device,
forward port `8321` locally over a private tool (such as Rex port forwarding or
`ssh -L 8321:127.0.0.1:8321`) and visit `http://127.0.0.1:8321/`.

## Work on the code

```sh
git clone https://github.com/hrmnjt/mono
cd mono
uv run mono dev          # serve on invented data (quiet; --logs, --open)
uv run mono dev check    # the lint and every test
```

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control.

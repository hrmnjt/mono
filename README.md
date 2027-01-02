# mono

One private place for my tasks. A local-first TypeScript PWA for Mac (Safari →
File → Add to Dock) and iPhone (Safari → Share → Add to Home Screen) —
**$0/yr, zero Apple Developer account** — that puts everything on one page with
two places (Today and Maybe), lets neglected tasks rise and then drift out of
the way by themselves, and syncs devices through a tiny client-side
AES-256-GCM encrypted Cloudflare Worker + D1 relay.

- **One page, two places:** **Today** (your focused ~5-item plan for today) and
  **Maybe** (your infinite pool of everything else). New tasks land in Maybe by
  default; press `t` (or tap Today on iPhone) to pull what you want into Today.
- **One date = deadline:** give a task a deadline (`>fri`, `>12 mar`,
  `>20260315`, or `>sat every week`). Approaching deadlines warn you in
  Bubbled up and appear on the 3-week calendar; when a deadline arrives (or
  passes), the task enters Today automatically and never drifts away.
- **Golden Tickets (`T`) & gentle drift:** press `T` on any task (in Today or
  Maybe) to give it a Golden Ticket — highlighted in gold and floated straight
  to the top. Untouched Today tasks without an arrived deadline drift quietly
  back to Maybe after 7 opened days.
- **One centred bar:** add (`n`), search (`/` — words, `#tags`, `*` for Golden
  Tickets, or task number), and command lookup (`>` or `?`), with steps
  (`- step`) and already-done lines (`x done`).
- **Every change is logged and can be undone.** Nothing is ever deleted, and
  the Audit log (`L`) shows every change grouped by decision.
- **Local IndexedDB + encrypted Cloudflare sync:** writes commit to local
  IndexedDB immediately and work offline indefinitely via a Service Worker app
  shell. Append-only op-log batches are encrypted client-side with Web Crypto
  AES-256-GCM (with a Crockford Base32 Recovery Key) and stored as opaque blobs
  in your own Cloudflare Worker + D1 database. Zero telemetry and zero
  third-party servers.

## Keyboard shortcuts

Press `?` or `>` for the command palette, `.` for Settings.

| Keys | What they do |
| --- | --- |
| `j` `k` | Move down, up |
| `[` `]` `g` `m` | Previous/next day, jump to Today, jump to Maybe |
| `l` `h` | Open/close a task's steps |
| `t` `M` `p` `d` `T` | Pull to Today, send to Maybe, deadline, done/reopen, Golden Ticket |
| `n` `s` `i` | New line (to Maybe; `>today` for Today), add step, edit line |
| `/` `Tab` `Esc` | Find (words, `#tags`, `*` golden, number), swap new/find, back |
| `u` `U` | Undo, redo |
| `>` `?` `.` `L` | Command palette, Settings dials & palette (Nord / Gruvbox), Audit log |

## Quick setup

Requires Node.js 24+ (and [just](https://github.com/casey/just) if you use the
recipes below):

```sh
npm install
just dev          # open http://127.0.0.1:8321 in Demo Mode (invented MonoDemo data, sync disabled)
just test         # run typecheck + Vitest test suite
just setup-cf     # print one-time Cloudflare D1 & Worker setup commands
just deploy       # build dist/ and deploy to your own Cloudflare Worker + D1
```

## Install on Mac & iPhone

Once deployed to your own Cloudflare Worker URL (runs on Cloudflare's free tier,
$0/yr, no Apple Developer account):

- **Mac:** open your URL in Safari → **File → Add to Dock…**
- **iPhone:** open your URL in Safari → **Share → Add to Home Screen**

See [docs/running.md](docs/running.md) for Cloudflare setup, pairing your
second device with your Recovery Key + sync token, JSON backup export/restore,
and `MonoDoctor`/`MonoReport`.

## Work on the code

Read [AGENTS.md](AGENTS.md) first. It holds the one rule: private information
stays away from models and out of version control. Architecture decisions are
in [docs/decisions.md](docs/decisions.md), development details in
[docs/development.md](docs/development.md), and the local-first design in
[docs/local-first-design.md](docs/local-first-design.md).

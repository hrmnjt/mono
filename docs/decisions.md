# Decisions

What mono is, and what has been decided about it so far, each with its
reason.

It is not a set of rules. The one rule is in `AGENTS.md`. When the owner asks
for something that changes a decision here, build it and change the page in
place, so that it always says what is true now. Git keeps what it said before.

What was noticed and not decided is in `open.md`. How to deploy and run mono is
in `running.md`, how to work on it in `development.md`, and the full
local-first specification in `local-first-design.md`.

## What mono is

- **One person's software for what they want in one private place.** Tasks
  first. A calendar, time tracking, notes, and finances may follow as sibling
  modules in `src/core/`.
- **A plain app that its owner operates.** No model is called.
- **Built for one person, not adopted.** It learns from Taskwarrior, Obsidian
  Tasks and Fizzy and depends on none of them.
- **Local-first PWA on Mac and iPhone ($0/yr, zero Apple Developer account).**
  Installed via Safari **Add to Dock** on Mac and Safari **Add to Home Screen**
  on iPhone. Every write commits to local IndexedDB in milliseconds, works
  offline indefinitely via a Service Worker app shell, and syncs between
  devices through client-side AES-256-GCM encrypted batches on the owner's own
  Cloudflare Worker + D1 relay.
- **The problem it started from:** a task list that grows faster than it is
  read and stops meaning "today". Instead of tabs and a comb that demands a
  decision on every overdue task, mono puts everything on one page with two
  places (Today and Maybe), lets neglected tasks rise up Today and then drift
  to Maybe by themselves, and puts adding and finding in one bar.

## How the one rule is kept

These are the means, not the rule. Change one when there is a better way to
keep private information away from models and out of version control.

- **Real data stays in the owner's browser and encrypted D1 relay.** Plaintext
  tasks live only in local IndexedDB on the owner's Mac and iPhone. Every op
  batch leaving the device is encrypted client-side with Web Crypto AES-256-GCM
  so the owner's Cloudflare Worker and D1 database see only opaque blobs.
- **Secrets and local state stay out of version control.** `.gitignore`
  excludes `wrangler.jsonc` (which holds the owner's D1 `database_id`),
  `.dev.vars` (local Worker secrets), `.wrangler/`, databases, backups,
  exports, and logs. Only `wrangler.jsonc.example` is committed.
- **Invented data comes from `MonoDemo`.** Local dev (`just dev` /
  `npm run dev` / `import.meta.env.DEV`) and `?demo=1` default strictly to Demo
  Mode — an isolated store seeded from `MonoDemo` with sync disabled — so a
  checkout never opens real tasks or talks to Cloudflare by itself.
- **Errors carry no values.** `SafeError` (`src/core/safe.ts`) accepts only
  static error messages and typed facts (counts, UUIDs, integer codes) — never
  task text, tags, steps, search words, or raw error strings.
- **`MonoReport` gives counts and shapes,** and never what a task says.
- **Zero telemetry and zero third-party hosts.** Network traffic is strictly
  same-origin `/api/sync/*` to the owner's own Cloudflare Worker carrying only
  client-side encrypted blobs.
- **Leak tests plant canary marker strings** (`mzqleakvalue`, `mzqleaktext`,
  `mzqleaktag`, `mzqleakstep`) in task text, tags, steps, and forced errors,
  asserting none appear in `SafeError`, `MonoDoctor`, `MonoReport`, or
  encrypted sync payloads and metadata.

## Tasks

- **A task** has a UUID, a short running number (`num`, never reused), one line
  of text, free-word `#tags` (zero, one or many), optional checklist steps,
  a status (`open`, `done`, `dropped`, `void`), and dates.
- **Tags replace the area switch.** Filtering is by `#tag` typed in the search
  bar, and a task added while filtered to a tag inherits that tag. Tags are
  stored as an LWW-Element-Set and materialized in canonical alphabetical order
  so concurrent edits on Mac and iPhone keep both tags.
- **One date = deadline.** A task has one optional floating local date
  (`deadline`, written `>fri`, `>12 mar`, or `>20260315`), plus a boolean
  `in_today`. There is no separate start date vs hard date. When a task's
  deadline arrives or passes (`deadline <= today`), it enters Today
  automatically and never drifts away.
- **Two places on one page: Today and Maybe.** New tasks land in Maybe by
  default (add `>today` to put one straight into Today). Planning Today means
  pulling your ~5 focus tasks from Maybe with `t` (and sending them back with
  `M`, keeping any future deadline).
- **Golden Tickets (`T`, Fizzy-style).** Any open task — in Today or in Maybe —
  can hold a Golden Ticket (`golden = true`, multiple allowed). Golden Tickets
  highlight in gold and float straight to the top of their section, replacing
  manual drag-sorting and the single `Now` pin. Search supports `*` / `golden`.
- **Ageing and guarded drift.** A task pulled into Today without an arrived
  deadline ages by one day for each calendar day on which mono was opened
  (`seen_days`, a grow-only set union), so a week away ages nothing. After 7
  opened days (dial in `.` Settings) it drifts back to Maybe by itself
  (`source = 'auto'`, keeping any future deadline). `drift` ops carry
  `expected_touched_on` and user touches re-assert `in_today = true`, so
  offline touches on one device are never lost to stale drift on another.
- **One line of text carries everything.** `>12 mar` / `>20260315` sets a
  deadline, `>today` puts straight into Today, `>sat every week` repeats,
  `#tag` tags, `- step` adds a step, and `x already done` logs something done
  today. Editing (`i`) edits the task's line; emptying the line drops the task.
- **Nothing is deleted.** Dropping (or emptying a line while editing) is the
  delete. A task whose creation is undone stays in the projection as `void`.
- **Collision-free short numbers (`tasks.num`).** Internal references always
  use UUIDs. Offline creates propose `MAX(num) + 1`; if two offline devices
  mint the same `num`, deterministic reconciliation shifts the later
  `created_hlc` once on first sync while never reusing numbers from `void`
  tasks.
- **Every change is recorded in an append-only HLC op-log (`ops`) and can be
  undone.** Writes mint a 37-byte fixed-width Hybrid Logical Clock
  (`<15-digit UTC ms>-<4-hex counter>-<16-hex device_id>`) and fold ops
  deterministically into `tasks`, `seen_days`, and `settings`
  (`replay == snapshot`). Coupled LWW registers (`lifecycle`, `placement`,
  `recurrence`) preserve invariants across concurrent edits, and steps use a
  per-step OR-Map so concurrent ticks and renames never clobber each other.
- **Undo (`u`) and redo (`U`) are device-scoped.** Compensating ops
  (`undoes_grp`) are appended without rewriting history, filtering to
  `device_id = self` and skipping `source = 'auto'` so background sync from
  the other device never hijacks local undo.

## Repeating tasks

- **They never pile up.** Closing one creates the next, with unticked copies
  of its steps, and a series has one open task at a time
  (`one_open_task_per_series`). The next day is the first one that matches the
  rule after both today and the day of the one that was closed, so missed
  occurrences are skipped.
- **Deterministic IDs and anti-zombie convergence.** Closing writes the close
  and the next task in one `grp` (one undo reverses both), minting a
  deterministic UUIDv5 for the successor task (`series:following_day`) and its
  unticked steps so offline double-closes merge into one task without duplicate
  steps. If two offline devices spawn different dates in the same series, the
  superseded auto-spawned task becomes `void` permanently, while any
  user-edited rival detaches cleanly (`repeat = null, series = null`).
- **Rules accept plain phrases:** `every day`, `every week`, `every 2 weeks`,
  `every Friday`, `every week on Friday`, `every month on the 15th`, `every
  year`, and `every March on the 15th`. "On the 31st" means the last day of a
  shorter month.
- **Reopening an occurrence whose series has moved on** takes it out of the
  series and removes its rule. Undo straight afterwards reverses the close
  exactly.
- **The date arithmetic is mono's own,** verified against parity test vectors
  in `tests/fixtures/parity_vectors.json`.

## The app (PWA on Mac & iPhone)

- **Plain TypeScript + CSS, zero UI framework bloat.** No React, Vue, Svelte,
  or third-party UI libraries. Built with Vite into a small static bundle.
- **Dark-only monospace ledger:** system monospace type, crisp flat surfaces,
  `1 px` dashed editorial rules, wavy strikethrough on completed rows and
  steps, and Nord (default) / Gruvbox palettes synced via `set.palette`.
- **Mac (Safari → File → Add to Dock) keeps the one-page, three-column desk:**
  Bubbled up on the left, Today + scroll-lit Maybe in the centre, and the
  3-week calendar (Saturday week start, thin last/next week heatmaps, tall
  this-week open/done bars, live ghost-date preview) at the bottom right. One
  centred bar handles all six modes (`new`, `find`, `keys`, `due`, `step`,
  `edit`) with live parse chips and the inline syntax guide, driven by the full
  Vim keymap.
- **iPhone (Safari → Share → Add to Home Screen) adapts the same ledger for
  one-handed reach:** compact sticky top bar, horizontal Bubbled up snap rail,
  `44 px` rows with quick actions, sticky bottom action dock, Quick Capture
  with live parse chips and a syntax token strip (`>today`, `>tom`, `>fri`,
  `every week`, `#tag`, `- `, `x `), and Calendar, Settings, and Audit log
  views.
- **Settings (`.`) and Audit log (`L`):** Settings holds the `full`/`life`/`soon`
  thresholds, palette picker, sync configuration (bearer token + Recovery Key
  view/copy/import), JSON backup export/restore, Copy Diagnostic Report, and
  reset-to-defaults. The Audit log groups changes by day and decision (`grp`).

## Storage and sync

- **Local IndexedDB + Service Worker offline shell:** `src/storage/` persists
  the append-only `ops` log, materialized `tasks`/`seen_days`/`settings`, and
  sync watermarks in IndexedDB so every local write commits in ~1 ms and works
  offline indefinitely. A Service Worker (`public/sw.js`) caches the static app
  shell (`dist/`) for instant offline cold starts.
- **Self-healing restore against browser eviction:** `mono` calls
  `navigator.storage.persist()` on launch. Even if Safari ever evicts idle
  local storage, the encrypted Cloudflare D1 op-log holds every synced batch,
  so re-entering the sync token + Recovery Key restores 100% of history
  automatically.
- **Client-side Web Crypto AES-256-GCM (`src/core/crypto.ts`):**
  - Every op batch is serialized as UTF-8 JSON, padded with trailing ASCII
    spaces (`0x20`) to a **1,024-byte bucket**, and encrypted with Web Crypto
    `AES-GCM` (256-bit key, fresh 96-bit IV) with AAD binding
    `mono-op-batch|v<v>|kv<kv>|<batch_id>`.
  - The 256-bit key is encoded as a typo-checked Crockford Base32 **Recovery
    Key** (`MONO-1-XXXX-...` with a 2-byte SHA-256 checksum) for offline backup
    and pairing a second device.
  - Because `globalThis.crypto.subtle` is standard in both browsers and Node
    24, the exact same cipher runs in Safari, iOS WebKit, and Vitest with zero
    crypto dependencies.
- **Tiny Cloudflare Worker + D1 (`src/worker/`):**
  - One deployment via `cloudflare.config.ts` (`cf` 1.0 + `@cloudflare/vite-plugin`)
    serves the static PWA (`dist/`) via Workers Static Assets and routes
    `/api/sync/*` to the Worker on `https://mono.hrmnjt.dev` (`workersDev: false`).
  - D1 holds one forward-migrated table (`migrations/0001_sync_batches.sql`):
    `sync_batches(seq, batch_id, v, kv, blob, created_at)` — opaque ciphertext
    blobs only, zero task metadata.
  - Requests to `/api/sync/*` require a bearer `SYNC_TOKEN` configured via
    `npx cf workers secrets update SYNC_TOKEN --worker mono`.
  - Encryption lives above the sync transport, keeping Cloudflare D1 swappable
    for any other dumb blob store later without touching `src/core/` or
    `src/app/`.
- **Lossless JSON export and restore (`mono-tasks` v2):** Built into Settings
  so the owner can download a plain JSON backup (complete `ops`, `tasks`,
  `seen_days`, `settings`) or restore into an empty store anytime.

## The code

- **The stack:** Plain TypeScript (`ES2022`, strict mode), Vite, Vitest, and
  Cloudflare Workers + D1 (`cf` 1.0 + `@cloudflare/vite-plugin`). Zero runtime
  UI frameworks.
- **Modular core ready for future domains:**
  - `src/core/`: shared domain-agnostic primitives (`clock.ts`, `safe.ts`,
    `hlc.ts`, `op.ts`, `crypto.ts`, doctor/report).
  - `src/core/tasks/`: the tasks domain (`model.ts`, parser, repeats, places,
    ageing/drift, calendar, search, reducer, `MonoDemo`). Future domains
    (`src/core/calendar/`, `src/core/notes/`, `src/core/finances/`) plug into
    the same op-log and encrypted sync relay.
  - `src/storage/`: IndexedDB store, sync client, JSON export/restore.
  - `src/worker/`: Cloudflare Worker `/api/sync/*` handler.
  - `src/app/`: Mac + iPhone PWA UI and styles.
- **Today and now come from an injected `Clock`,** so tests are deterministic.
- **Every pull request runs CI on GitHub:** `test` on `ubuntu-24.04` (Node 24)
  running `npm ci`, `npm run typecheck`, `npm test`, and `npm run build`. Its
  logs are public.
- **`main` takes pull requests only, merged by rebase.**

## Built and removed

- **The Swift / SwiftUI / Xcode / `GRDB.swift` / CloudKit prototype
  (`Packages/MonoCore`, `Packages/MonoSync`, `MonoApp`),** retired in favour of
  the single local-first TypeScript PWA + encrypted Cloudflare Worker/D1 relay.
  Native CloudKit, Push, App Groups, and non-expiring iPhone installs required
  Apple's $99/yr Developer Program and Xcode signing overhead; Option A delivers
  one plain codebase across Mac and iPhone for $0/yr with full client-side E2EE
  and zero vendor lock-in.
- **The Python / FastAPI / Jinja2 / `launchd` / vendored Basecoat web app
  (`src/mono/`, `pyproject.toml`, `uv.lock`, and Python `mono-tasks` v1
  export/import),** retired earlier because a Mac-only loopback server failed
  offline on iPhone and depended on the laptop being awake.
- **The comb, the four-list tabs, Recently closed, and the area switch,**
  replaced by the one page with two places (Today and Maybe), free `#tags`,
  automatic ageing/drift, steps, short numbers, one centred bar, Settings, and
  the standalone Audit log (`L`).
- **Time tracking and the calendar,** on 2026-12-27.
- **The Taskwarrior export,** the same day.
- **`mono dev real`,** which served a copy of real data from a checkout.
- **The importer,** on 2026-12-28.
- **`install.sh` and the shell launcher it wrote,** on 2026-12-28.
- **The preview,** the same day.
- **`mono serve`, `mono server`, `mono init`, `mono demo`, `cloudflared`
  tunnel management, unused `htmx.min.js`, and the `mono dev` comment
  overlay,** retired earlier in the Python web app.

## Left out so far

Multi-user accounts and sharing, push notifications/reminders, plugins, a query
language, priorities, projects, charts, key rotation and op-log compaction
snapshots, native iOS widgets / Action Button Shortcuts, and calls to a model.
Nobody has needed them yet. None is forbidden: when the owner asks for one,
build it.

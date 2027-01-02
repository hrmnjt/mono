# Working on mono's code

Read `AGENTS.md` first. It holds the one rule: private information stays away
from models and out of version control. What has been decided, and why, is in
`decisions.md`, how to deploy and run the app in `running.md`, and what has
not been decided yet in `open.md`.

## Common commands (`justfile` & `npm`)

Install dependencies once with `npm install`, then use either `just` or `npm`
directly:

```sh
just dev           # npm run dev — Vite on 127.0.0.1:8321 in Demo Mode (sync disabled)
just test          # npm run typecheck && npm test
just build         # npm run build — production bundle into dist/
just setup-cf      # print one-time Cloudflare D1 + Worker setup commands
just deploy        # verify CLOUDFLARE_D1_DATABASE_ID is set and run npx cf deploy
```

## Demo Mode default (One Rule isolation)

- In local development (`import.meta.env.DEV`, i.e. `just dev` / `npm run dev`),
  `mono` starts strictly in **Demo Mode**: an isolated demo store seeded
  deterministically from `MonoDemo` with sync disabled. Working in a checkout
  never reads your real tasks or contacts your Cloudflare Worker.
- Appending `?demo=1` to any built preview URL triggers the same isolated
  Demo Mode store.
- `.env` (your real `CLOUDFLARE_D1_DATABASE_ID`) and `.dev.vars` (local Worker
  secrets) are git-ignored; commit only `.env.example` and
  `cloudflare.config.ts`.

## Running checks and tests

```sh
npm run typecheck  # tsc --noEmit (strict TypeScript)
npm test           # vitest run (core, storage, worker & leak suites)
npm run build      # vite build into dist/
```

All tests run on Linux and macOS in Node 24 using invented `MonoDemo` data and
JSON parity fixtures (`tests/fixtures/`). No Cloudflare account or browser is
required to run the full test suite:

- **`src/core/` tests:** clock and floating date math, HLC and clock-skew
  guard, RFC 4122 `uuidV5`, Web Crypto AES-256-GCM + AAD tamper rejection +
  1 KB padding + Crockford Base32 Recovery Key, line parser, repeating rules,
  places, ageing/guarded drift, 3-week calendar, remarks, search, deterministic
  CRDT reducers, multi-device conflict simulations, device-scoped undo/redo,
  and `MonoDoctor`/`MonoReport`.
- **`src/storage/` tests:** IndexedDB persistence, op-log batching, deferred
  batch replay after key import, sync state transitions, and lossless JSON
  export/restore.
- **`src/worker/` tests:** `/api/sync/*` bearer auth (`SYNC_TOKEN`), idempotent
  batch inserts, cursor pagination (`after`), and payload validation against an
  in-memory D1 mock.

### Leak tests (`LeakTests`)

Leak tests plant four canary marker strings from `MonoDemo` (`mzqleakvalue`,
`mzqleaktext`, `mzqleaktag`, `mzqleakstep`) across task text, tags, steps, and
forced errors, asserting none ever appear in `SafeError`, `MonoDoctor`,
`MonoReport`, or encrypted sync envelopes and metadata:

```sh
npx vitest run tests/leaks.test.ts
```

### Optional local Worker smoke test

If you want to exercise local Workers + D1 emulation against invented data,
put a throwaway `SYNC_TOKEN` in git-ignored `.dev.vars` and run `npm run dev`
(`@cloudflare/vite-plugin` runs the Worker locally alongside Vite).

## Working across the modules

- **`src/core/`** — zero DOM, IndexedDB, or Cloudflare imports; runs identically
  in Node 24 and browsers. Keep time reads behind the injected `Clock` so every
  test stays deterministic. `src/core/tasks/` is the tasks domain module; future
  domains (`calendar`, `notes`, `finances`) belong beside it sharing `clock.ts`,
  `safe.ts`, `hlc.ts`, `op.ts`, and `crypto.ts`.
- **`src/storage/`** — local IndexedDB persistence, sync coordinator/transport,
  and lossless `mono-tasks` v2 JSON export/restore.
- **`src/worker/`** — tiny Cloudflare Worker entry point handling `/api/sync/*`
  against D1 (`DB` binding) while Workers Static Assets serves `dist/`.
- **`src/app/`** — plain TypeScript + CSS PWA shell (no UI framework). Keeps
  the 3-column desktop desk + Vim keymap for Mac Safari ("Add to Dock") and the
  one-handed mobile layout + bottom dock + Quick Capture for iPhone Safari
  ("Add to Home Screen").

## Adding a new shape to `MonoDemo`

Invented data lives in `MonoDemo` under `src/core/tasks/`, seeded
deterministically against a fixed reference day with all task shapes the UI and
engine must handle (Today, Maybe, Golden Tickets, approaching and overdue
deadlines, repeating series, steps, tags, auto-drift, done/dropped/void, and
undo/redo).

This is also how a bug seen on real data is worked on. Nobody needs the real
data: copy `MonoReport` for its counts and shapes, add an invented case with
that shape in `MonoDemo` (plus a regression test in `tests/`), and fix it
against invented data.

## Repository settings

`main` is protected by the ruleset in `.github/rulesets/protect-main.json`:
changes need an up-to-date pull request with a green required `test` CI check,
merged by rebase with linear history required, and force pushes and deletion
are blocked. Nobody is exempt, the owner included.

Under Settings → General → Pull Requests, rebase merging is used, with
**Always suggest updating pull request branches**, **Allow auto-merge**, and
**Automatically delete head branches** turned on.

GitHub does not read `.github/rulesets/protect-main.json` by itself. It is a
copy to import (Settings → Rules → Rulesets → New ruleset → Import a ruleset),
so change the file and the GitHub setting together whenever required job names
in `.github/workflows/ci.yml` (`test`) change.

## Where things are

```text
src/
  core/
    clock.ts            Clock interface, SystemClock, FixedClock, LocalDay math
    safe.ts             SafeError (static messages + numeric/UUID facts only)
    hlc.ts              37-byte HLC generator/observer + pure-TS RFC 4122 uuidV5
    op.ts               Op taxonomy, MAX_OP_BYTES, canonicalJSON
    crypto.ts           Web Crypto AES-256-GCM + 1 KB padding + Crockford Base32 Recovery Key
    diagnostics.ts      MonoDoctor integrity checks & safe MonoReport generator
    tasks/              Tasks domain: model, parser, repeats, places, ageing/drift,
                        bubbled-up, calendar, remarks, search, reducer, store, MonoDemo
  storage/              IndexedDB replica, op-log sync client, JSON export/restore
  worker/               Cloudflare Worker (/api/sync/*) over D1 sync_batches
  app/                  Plain TypeScript + CSS PWA UI (Mac 3-col + Vim, iPhone mobile)
public/
  manifest.webmanifest  PWA manifest (standalone, Nord dark theme)
  sw.js                 Offline Service Worker app-shell cache
  icons/                Nord icons (apple-touch-icon, icon-192, icon-512, favicon)
migrations/
  0001_sync_batches.sql Forward-only D1 schema for opaque encrypted batches
tests/
  fixtures/             parity_vectors.json & demo fixtures
  *.test.ts             Vitest suites (core, storage, worker, leaks)
cloudflare.config.ts    Typed Cloudflare Worker + D1 + custom domain config (`cf` 1.0)
.env.example            Template for local CLOUDFLARE_D1_DATABASE_ID (`.env` is git-ignored)
package.json            Minimal dev deps (typescript, vite, vitest, cf, @cloudflare/vite-plugin)
justfile                test, dev, build, setup-cf, db-migrate, deploy recipes
docs/                   decisions, running, development, open items, local-first design
.github/                CI workflow (test), PR template, and branch ruleset copy
```

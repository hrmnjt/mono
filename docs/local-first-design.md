# Local-First Architecture Design (`mono` — Option A)

This document records the chosen **Option A** architecture for `mono`: one
plain, **Local-First TypeScript PWA** (installed on Mac via Safari **Add to
Dock** and on iPhone via Safari **Add to Home Screen**, **$0/yr**, zero Apple
Developer account) backed by local **IndexedDB** + offline **Service Worker**
and synced across devices through a tiny **end-to-end encrypted Cloudflare
Worker + D1** mailbox.

The design follows [Ink & Switch's seven ideals for local-first
software](https://www.inkandswitch.com/local-first/) and preserves `mono`'s
one rule (`AGENTS.md`): **the owner's private information stays away from
models and out of version control.**

The guiding priority is **"just works now, scales later"**: get reliable,
private, instant Mac ↔ iPhone sync working in one plain codebase with minimal
dependencies first, while keeping clean hooks for op-log compaction and sibling
domains (calendar, time tracking, notes, finances).

---

## 1. Context & Why Option A Won

Previously, `mono` went through two earlier forms:
1. A loopback-only Python/FastAPI web app (`127.0.0.1:8321`) under `launchd` on
   one Mac — fast locally, but broken offline on iPhone and dependent on the
   laptop being awake.
2. A native Swift/SwiftUI + `GRDB.swift` + CloudKit (`CKSyncEngine`) prototype
   — clean locally, but gated behind Apple's **$99/yr Developer Program** for
   CloudKit, Push Notifications, App Groups, shared Keychain, and non-expiring
   TestFlight iPhone installs, plus Xcode signing and provisioning overhead.

The owner chose **Option A** so one plain TypeScript codebase runs natively in
Safari Web Apps on both Mac and iPhone for **$0/yr**, with full client-side
encryption and zero platform lock-in.

### Mapping Ink & Switch's 7 Ideals to `mono`

| Ideal | How Option A delivers it |
| --- | --- |
| **1. No spinners (fast)** | Every write commits directly to local IndexedDB in ~1 ms and updates the DOM immediately. Network sync is strictly asynchronous and never blocks input. |
| **2. Your work is not trapped on one device** | Mac and iPhone converge automatically through the owner's own Cloudflare Worker + D1 sync mailbox. |
| **3. The network is optional** | A Service Worker caches the static app shell (`dist/`) and IndexedDB holds the full replica. Both devices work offline indefinitely — creating tasks, ticking steps, closing repeating tasks, undoing, and ageing — and merge cleanly on reconnect. |
| **4. Seamless collaboration (multi-device merge)** | Deterministic HLC op-log reducers merge concurrent Mac and iPhone edits automatically at the field and per-step level with zero silent clobbering. |
| **5. The Long Now** | Plain TypeScript with zero UI frameworks, a dumb 1-table D1 mailbox behind a tiny swappable transport boundary, and lossless JSON export/restore (`mono-tasks` v2) let the owner move off Cloudflare or any browser anytime with 100% of history intact. |
| **6. Security & privacy by default** | Client-side Web Crypto AES-256-GCM encrypts every batch before bytes leave the browser. Cloudflare sees only random UUIDs and 1 KB-bucketed opaque blobs — zero task text, tags, counts, or dates. |
| **7. You retain ultimate ownership & control** | The owner operates their own Worker + D1 database on Cloudflare's free tier, holds their own Crockford Base32 Recovery Key, can export plain JSON anytime, and sends zero telemetry anywhere. |

### Architecture Comparison

| Option | Strengths | Trade-offs / Verdict |
| --- | --- | --- |
| **Option A: Local-First TypeScript PWA + E2EE Cloudflare Worker & D1** (**Chosen**) | Single plain codebase for Mac (Safari Add to Dock) & iPhone (Safari Add to Home Screen); **$0/yr**, zero Apple Developer account, zero Xcode signing or 7-day sideload expiry; standard Web Crypto AES-256-GCM runs identically in Safari and Node 24 tests; tiny 1-table D1 mailbox; self-healing restore if browser storage is ever cleared; modular `src/core/` ready for future domains. | No native iOS Action Button / Widgets without a wrapper; Safari can evict unused browser storage (mitigated by `navigator.storage.persist()` + automatic full replay from encrypted D1). |
| **Swift + `GRDB.swift` + CloudKit (`CKSyncEngine`)** *(Retired prototype)* | Native macOS/iOS shell, SQLite WAL, silent push, iCloud Keychain. | Requires $99/yr Apple Developer Program for CloudKit, Push, App Groups, and non-expiring iPhone installs; XcodeGen + signing/provisioning maintenance; Apple-only transport and toolchain. |
| **Swift Mac + PWA iPhone hybrid** *(Rejected)* | Native Mac window without paying $99/yr for iPhone signing. | Splits the codebase in two (double UI, double storage, cross-language parity drift) while still needing a web sync relay for the iPhone PWA anyway. |
| **Python/FastAPI + `launchd` loopback server** *(Retired)* | Zero sync logic on one laptop. | Fails offline on iPhone; depends on the laptop being awake and tunneled. |

---

## 2. Module Layout & Domain Extensibility

```text
src/
├── core/                       # Pure TypeScript (Node 24 + Browser; zero DOM/IDB/CF imports)
│   ├── clock.ts                # Clock, SystemClock, FixedClock, floating LocalDay math
│   ├── safe.ts                 # SafeError (static messages + numeric/UUID facts only)
│   ├── hlc.ts                  # 37-byte HLC generator/observer + pure-TS RFC 4122 uuidV5
│   ├── op.ts                   # EntityType, OpKind, OpSource, Op, MAX_OP_BYTES, canonicalJSON
│   ├── crypto.ts               # Web Crypto AES-256-GCM + AAD + 1 KB padding + Recovery Key
│   └── tasks/                  # First domain module (sibling domains plug in beside this)
│       ├── model.ts            # Task, Step, Status, Place, RepeatRule, Settings, Palette
│       └── ...                 # LineParser, RepeatRule, Places, Ageing/Drift, BubbledUp,
│                               # CalendarView (Saturday week start), Remarks, Search,
│                               # OpReducer, AuditLog, MonoDoctor/MonoReport, MonoDemo
├── storage/                    # Local IndexedDB replica, sync coordinator/transport, JSON v2 export/restore
├── worker/                     # Tiny Cloudflare Worker (/api/sync/*) over D1 sync_batches
└── app/                        # Plain TypeScript + CSS PWA shell (zero UI framework)
public/
├── manifest.webmanifest        # Standalone PWA manifest (dark Nord #2e3440)
├── sw.js                       # Offline Service Worker app-shell cache
└── icons/                      # apple-touch-icon (180), icon-192, icon-512, favicon (32)
migrations/
└── 0001_sync_batches.sql       # Single D1 table: sync_batches(seq, batch_id, v, kv, blob, created_at)
tests/
├── fixtures/                   # parity_vectors.json & demo fixtures
└── *.test.ts                   # Vitest suites (core, storage, worker, leaks)
```

### Target Boundaries & Plain Dependencies

- **Zero runtime UI frameworks.** No React, Vue, Svelte, Tailwind runtime, or
  state-management packages. Minimal dev dependencies (`typescript`, `vite`,
  `vitest`, `@cloudflare/workers-types`, `wrangler`).
- **`src/core/`** has zero DOM, IndexedDB, or Cloudflare imports. All time reads
  flow through an injected `Clock` (`today()`, `now()`, `nowMs()`), keeping
  ageing, drift, repeat math, and calendar views 100% deterministic in Vitest.
- **Modular path for future domains:** Because `hlc.ts`, `op.ts`, `crypto.ts`,
  `src/storage/`, and `src/worker/` operate on generic `(entity_type, entity_id,
  op_kind, field, payload)` ops and opaque encrypted batches, adding
  `src/core/calendar/`, `src/core/notes/`, or `src/core/finances/` later adds
  new `entity_type`s and reducers without touching the Worker, D1 schema, or
  encryption layer.

---

## 3. Unified HLC Op-Log & Deterministic CRDT Reducers

Every domain invariant is preserved by construction: append-only `ops` (never
rewritten or deleted), soft-`void` tasks (nothing ever deleted),
`one_open_task_per_series`, `closed_on` consistency, and
`replay(ops) == snapshot(store)`.

### Hybrid Logical Clock (HLC), Clock Skew & Floating Dates

**37-byte fixed-width ASCII HLC** (lexicographic order equals
`(ts_ms, counter, device_id)`):

```text
<15-digit zero-padded UTC epoch ms>-<4-hex-digit counter>-<16-hex-digit device_id>
Example: 001773580800000-0000-3f8a1c92b04d7e11
```

- `device_id`: 8 random bytes encoded as 16 lowercase hex characters, generated
  once per browser profile in local metadata.
- **Local tick (`next(nowMs)`):** Advances `ts_ms` when `nowMs > last.ts_ms`,
  else increments `counter` (rolling `ts_ms += 1, counter = 0` on `0xFFFF`).
- **Remote observe (`observe(remote, nowMs)`):** Advances local clock to
  `max(nowMs, last, remote)` so subsequent local writes causally follow every
  observed remote op.
- **Clock skew guard:** Remote ops are never dropped. If
  `remote.ts_ms > nowMs + 86_400_000` (>24 h in the future), clamp the physical
  component update to `nowMs + 86_400_000` and record a non-private clock-skew
  warning surfaced by `MonoDoctor` / `MonoReport`.
- **Floating local dates vs. UTC HLC:** Calendar dates (`today`, `deadline`,
  `seen_days`, `touched_on`, `left_on`, `closed_on`) remain floating local
  `YYYY-MM-DD` strings so travelling across timezones never shifts deadlines,
  while HLC timestamps stay UTC epoch milliseconds.

### Immutable Op Taxonomy

| `entity_type` | `op_kind` | `field` | `payload` JSON |
| --- | --- | --- | --- |
| `task` | `create` / `next` | `""` | `{"num":42,"text":"...","lifecycle":{"status":"open","closed_on":null},"placement":{"in_today":false,"left_on":null},"deadline":null,"recurrence":{"repeat":null,"series":null},"golden":false,"touched_on":"2026-04-01","source":"manual"}` |
| `task` | `edit`, `move`, `stay`, `park`, `golden`, `ungolden`, `done`, `drop`, `reopen`, `undo`, `redo` | scalar or coupled register (`text`, `lifecycle`, `placement`, `deadline`, `recurrence`, `golden`, `touched_on`, `source`) | field JSON value |
| `task` | `drift` | `"placement"` | `{"in_today":false,"left_on":"2026-04-01","golden":false,"expected_touched_on":"2026-03-20"}` |
| `step` | `step.add` | `<step_id>` | `{"text":"...","done":false,"position":"<hlc_or_key>"}` |
| `step` | `step.done` | `<step_id>` | `{"done":true}` |
| `step` | `step.rename` | `<step_id>` | `{"text":"..."}` |
| `step` | `step.remove` / `step.restore` | `<step_id>` | `{"deleted":true}` / `{"deleted":false}` |
| `step` | `step.move` | `<step_id>` | `{"position":"<key>"}` *(future hook)* |
| `tag` | `tag.add` / `tag.remove` | `<lowercased_tag>` | `{"present":true}` / `{"present":false}` |
| `seen_day` | `day.seen` | `""` | `{}` (`entity_id = "YYYY-MM-DD"`, `source = "auto"`) |
| `setting` | `setting.set` | `""` | `{"value":"7"}` or `{"value":null}` (`entity_id = "set.life"`) |

- **Max single-op size:** Hard cap of **512 KB** (`MAX_OP_BYTES`) throwing a
  `SafeError` so no single op can exceed Worker/D1 request limits.
- **Canonical serialization:** `canonicalJSON()` produces deterministic
  sorted-key JSON for reproducible hashing, tests, and audit diffs.

### Deterministic Merge Rules

All reducers fold `ops` in strict `hlc ASC` order, so Mac and iPhone always
converge to bit-identical materialized state regardless of arrival order:

- **Scalar & coupled task registers (field-level LWW):** Independent LWW
  registers (`text`, `deadline`, `golden`, `touched_on`, `source`) plus three
  atomic coupled registers (`lifecycle = {status, closed_on}`,
  `recurrence = {repeat, series}`, `placement = {in_today, left_on}`) so
  invariants hold across concurrent offline edits.
- **`steps` (per-step OR-Map of LWW sub-registers):** Keyed by `step_id`
  (UUIDv4 for user steps, deterministic UUIDv5 for repeat-spawned steps) with
  independent LWW `text`, `done`, `deleted`, and `position` sub-registers.
  Concurrent ticks on different steps, rename + tick on the same step, and
  concurrent additions all merge cleanly without clobbering.
- **`tags` (LWW-Element-Set), `seen_days` (G-Set), `settings` (per-key LWW):**
  Concurrent tags on Mac and iPhone keep both and materialize in alphabetical
  order; `seen_days` unions across devices; `setting.set` with `value: null`
  syncs resets to default.
- **Collision-free short numbers (`tasks.num`):** Internal references always
  use UUIDs. Offline creates propose `MAX(num) + 1`; if two offline devices
  mint the same `num`, deterministic reconciliation in `created_hlc ASC` order
  shifts the later task once on first sync while never reusing numbers from
  `void` tasks.
- **Repeating tasks (`one_open_task_per_series`):** Closing spawns the next
  occurrence in the same `grp` using deterministic pure-TS `uuidV5` IDs for the
  successor task (`series:following_day`) and its unticked steps so offline
  double-closes merge into one task with zero duplicate steps. Anti-zombie
  convergence voids superseded auto-spawned successors permanently while
  detaching any user-edited rival (`repeat = null, series = null`).
- **Device-scoped undo (`u`) & redo (`U`):** Appends compensating ops
  (`undoes_grp`) filtered to `device_id = self` and skipping `source = 'auto'`,
  so synced edits from the other device never hijack local undo.
- **Guarded automatic `drift` (`source = 'auto'`):** `drift` carries
  `expected_touched_on` and applies only when the task is still open, in Today,
  without an arrived deadline, and untouched since `expected_touched_on`. User
  touches on a Today task also re-assert `placement = {in_today: true, left_on:
  null}`, preventing offline touch loss in both HLC orders.

### Places & Sort Orders

- Open task partition: **Today** iff `in_today === true || (deadline != null &&
  deadline <= today)`, otherwise **Maybe**.
- **Today sort:** `(-golden, -pressure, created_hlc)` where
  `pressure = 100 - diffDays(today, deadline)` for arrived deadlines, else age
  in opened days.
- **Maybe sort:** `(-golden, deadline === null, deadline, created_hlc)`.
- **Done today sort:** `done_hlc ASC`.
- **Search `past` (Done earlier):** `closed_on DESC, done_hlc DESC`, cap 30.

---

## 4. Web Crypto E2E Encryption & Cloudflare Worker/D1 Sync Relay

### Client-Side Cipher (`src/core/crypto.ts`)

Using standard Web Crypto (`globalThis.crypto.subtle`) gives identical behavior
in macOS Safari, iOS WebKit, and Node 24 Vitest with zero third-party crypto
libraries:

- **Algorithm:** `AES-GCM` with a 256-bit random key and a fresh 96-bit IV per
  batch.
- **Plaintext padding:** UTF-8 JSON array of ops padded with trailing ASCII
  spaces (`0x20`, valid RFC 8259 JSON) to a **1,024-byte bucket** to mask
  single-task length.
- **Associated Data (AAD):**
  `UTF8("mono-op-batch|v${v}|kv${kv}|${batchId.toLowerCase()}")` — prevents
  swapping or tampering with envelope metadata or batch IDs.
- **Wire `blob`:** Base64 of `12-byte IV || ciphertext || 16-byte GCM tag`.
- **Recovery Key:** 32-byte key + 2-byte SHA-256 checksum (272 bits) encoded in
  typo-checked Crockford Base32 (`MONO-1-XXXX-...`, 55 Base32 characters).
  Stored offline by the owner and used to pair a second device or recover after
  browser storage eviction.

### Tiny Cloudflare Worker + D1 Mailbox (`src/worker/` & `migrations/`)

One Wrangler deployment serves the static PWA (`dist/`) via Workers Static
Assets (`not_found_handling: "single-page-application"`,
`run_worker_first: ["/api/*"]`) and handles `/api/sync/*` in the Worker:

```sql
-- migrations/0001_sync_batches.sql
CREATE TABLE IF NOT EXISTS sync_batches (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id   TEXT NOT NULL UNIQUE,
  v          INTEGER NOT NULL,
  kv         INTEGER NOT NULL,
  blob       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
```

- **Authentication:** Every `/api/sync/*` request requires
  `Authorization: Bearer <SYNC_TOKEN>` checked in constant time against the
  Worker secret (`npx wrangler secret put SYNC_TOKEN`).
- **Endpoints:**
  - `GET /api/health`: returns `{ ok: true }` (no auth required) for health checks.
  - `POST /api/sync/batches`: idempotently inserts an opaque encrypted batch
    (`INSERT OR IGNORE` on `batch_id`), returning the assigned `seq` watermark.
  - `GET /api/sync/batches?after=<seq>&limit=<n>`: streams batches with
    `seq > after` in ascending `seq` order so any device can catch up or
    rebuild its entire store from `after=0`.
- **Zero private metadata on the server:** D1 stores only `seq`, random UUIDv4
  `batch_id`, format/key versions `v`/`kv`, opaque base64 `blob`, and UTC
  `created_at`. Zero task IDs, text, tags, counts, HLCs, or device names ever
  leave the browser unencrypted.
- **Deferred batches:** If a device fetches a batch with an unknown key version
  `kv` or newer format `v`, it stores the raw envelope in local IndexedDB
  without dropping it and replays it automatically once the matching key is
  entered or the app updates.

---

## 5. IndexedDB, Offline Service Worker & Self-Healing Restore

- **Local IndexedDB replica (`src/storage/`):** Stores `ops`, materialized
  projections (`tasks`, `seen_days`, `settings`), pending outbox ops, received
  `batch_id`s, `last_sync_seq`, and deferred envelopes. Every mutation commits
  locally in ~1 ms before scheduling a debounced async sync push.
- **Offline Service Worker (`public/sw.js`):** Precaches/caches the Vite static
  app shell (`index.html`, JS/CSS bundles, manifest, icons) and serves it
  immediately offline while keeping `/api/*` network-only.
- **Persistence & self-healing restore:**
  - On startup, `mono` calls `navigator.storage.persist()` so Safari marks the
    PWA's IndexedDB storage durable.
  - Because the D1 `sync_batches` table retains the full append-only encrypted
    op-log, if browser storage is ever cleared on an idle device, re-entering
    `SYNC_TOKEN` and the Crockford Base32 Recovery Key fetches `after=0`,
    decrypts every batch, and rebuilds 100% of `tasks`, `seen_days`,
    `settings`, and Audit history automatically.
- **Lossless JSON export/restore (`mono-tasks` v2):** Available in Settings so
  the owner can save plain offline backups anytime and restore into an empty
  store with full `replay == snapshot` verification.
- **One Rule safety:**
  - `import.meta.env.DEV` (`just dev`) and `?demo=1` open an isolated Demo Mode
    store seeded from `MonoDemo` with sync disabled.
  - `SafeError`, `MonoDoctor`, `MonoReport`, and `LeakTests` (canary markers
    `mzqleakvalue`, `mzqleaktext`, `mzqleaktag`, `mzqleakstep`) guarantee zero
    private content leaks into errors, diagnostics, or sync metadata.

---

## 6. Mac & iPhone PWA UX

### Shared Visual Identity

- **Dark-only monospace ledger:** System monospace font, crisp flat surfaces
  (`2–4 px` radius), `1 px` dashed editorial rules, wavy strikethrough on
  completed rows and steps, and **Nord** (default) / **Gruvbox** palettes
  synced via `set.palette`.
- **Signature elements:** Hero first task card in Today (`★ Golden ticket` or
  `Up next`, steps expanded by default, progress pill), multiple Golden Tickets
  (`T`) floated to the top of Today and Maybe, inline `next:` step preview,
  human remarks (`passed over X of Y days`, `leaves for maybe tomorrow`,
  `came up today`, `left for maybe`, `moved N×`), and 7-second undo toast
  (`<msg> · [u] undo`).

### Mac (Safari → File → Add to Dock)

- **Three-column desk (`1fr | minmax(0, 760px) | 1fr`):** Bubbled up on the
  left, Today + scroll-lit Maybe in the centre, and the 3-week calendar
  (Saturday week start, thin last/next week heatmaps, tall this-week open/done
  bars, live ghost-date preview) at the bottom right.
- **One centred bar (all 6 modes):** `new` (`n` — live parse chips, inline
  syntax guide, `- step`, `x done`), `find` (`/` — words, `#tags`, `*`/`golden`,
  task `num`, `Tab` swaps to `new`), `keys` (`>` / `?`), `due` (`p`), `step`
  (`s`), and `edit` (`i` / `Enter`).
- **Full Vim keymap:** `j`/`k`, `[`/`]`, `g`/`m`, `l`/`h`,
  `t`/`M`/`p`/`d`/`T`, `n`/`s`/`i`, `/`/`Tab`/`Esc`, `u`/`U`, `>`/`?`/`.`/`L`,
  ignoring modifier shortcuts (`⌘`/`⌃`/`⌥`) and active text inputs.

### iPhone (Safari → Share → Add to Home Screen)

- **Standalone full-screen mobile ledger:** Compact sticky top bar (`mono` +
  passive sync indicator, Calendar, Audit Log, Settings, search pill, `+ New`),
  horizontal Bubbled up snap rail, `44 px` touch rows, sticky bottom action
  dock, and Quick Capture with `16 px` input (no Safari auto-zoom), live parse
  chips, and a scrollable syntax token strip (`>today`, `>tom`, `>fri`,
  `every week`, `#tag`, `- `, `x `).

---

## 7. Future Scaling & Sibling Domains

At personal scale (~20–50 ops/day ≈ 15k ops/year ≈ 3–5 MB/year), full replay
runs in milliseconds and stays tiny inside Cloudflare D1's free 5 GB limit, so
no compaction is needed initially. Clean hooks remain built in:

1. **Total HLC watermark (`checkpoint_hlc`):** Every op carries a totally
   ordered 37-byte HLC.
2. **Pure functional reducer (`reduceEntity(from, ops)`):** Starts from empty
   today; compaction can fold only `hlc > checkpoint_hlc` later.
3. **Opaque `sync_batches` relay:** Future sibling domains
   (`src/core/calendar/`, `src/core/notes/`, `src/core/finances/`) emit ops
   into the exact same HLC op-log, Web Crypto cipher, IndexedDB store, and D1
   relay with zero Worker or database schema changes.

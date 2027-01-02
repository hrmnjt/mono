# Running mono

How to deploy `mono` to your own Cloudflare free-tier account ($0/yr, no Apple
Developer account), install it on Mac and iPhone, pair your devices with
end-to-end encryption, and back up or diagnose your store.

## Prerequisites

- **Node.js 24+** (`npm install` in this repo).
- **[just](https://github.com/casey/just)** (optional; every recipe wraps a
  short `npm` or `npx cf` command).
- **A free Cloudflare account** (Workers + D1 free tier easily covers personal
  op-log sync at $0/yr).

## One-time Cloudflare free-tier setup

Run `just setup-cf` anytime to print these exact commands, or follow them here:

1. **Authenticate the Cloudflare CLI (`cf`):**

   ```sh
   npx cf auth login
   ```

2. **Create the D1 database:**

   ```sh
   npx cf d1 create --name mono-sync
   ```

   Copy the database ID printed by `cf`.

3. **Set `CLOUDFLARE_D1_DATABASE_ID` locally (optional — for manual deploys):**

   ```sh
   cp .env.example .env
   ```

   Paste your database ID into `.env`. (`.env` is git-ignored; `cloudflare.config.ts`
   reads `CLOUDFLARE_D1_DATABASE_ID` from the environment.)

4. **Apply the D1 migration remotely:**

   ```sh
   npx cf d1 migrations apply "$CLOUDFLARE_D1_DATABASE_ID" --dir migrations
   ```

   This creates the single `sync_batches` table from
   `migrations/0001_sync_batches.sql` (storing opaque encrypted blobs only).

5. **Set your sync bearer token secret:**

   Generate a random token (for example `openssl rand -hex 32`), save it in
   your password manager, and store it as a Cloudflare Worker secret:

   ```sh
   npx cf workers secrets update SYNC_TOKEN --worker mono
   ```

6. **Deploy (or wire automatic deploy on merge to `main`):**

   ```sh
   just deploy   # or: npx cf deploy
   ```

   `cloudflare.config.ts` binds the Worker and static PWA directly to
   `https://mono.hrmnjt.dev` (`workersDev: false`). To auto-deploy on every
   merge to `main` via `.github/workflows/deploy.yml`, set three GitHub
   Actions secrets once: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, and
   `CLOUDFLARE_D1_DATABASE_ID`.

## Installing on Mac & iPhone

### Mac (Safari → Add to Dock)

1. Open your deployed `mono` URL in **Safari** on macOS.
2. In the menu bar, choose **File → Add to Dock…**.
3. Keep the name `mono` and click **Add**.

`mono` opens as a standalone dark Nord app in your Dock with its own window,
full Vim keyboard shortcuts, local IndexedDB storage, and offline Service
Worker caching.

### iPhone (Safari → Add to Home Screen)

1. Open your deployed `mono` URL in **Safari** on iPhone.
2. Tap the **Share** button, then tap **Add to Home Screen**.
3. Confirm the name `mono` and tap **Add**.

Launching from the Home Screen runs `mono` full-screen (`display: standalone`)
with no Safari toolbar, touch-sized rows, bottom action dock, and offline
support.

## First-device setup & pairing a second device

Every op batch is encrypted client-side with Web Crypto AES-256-GCM before
leaving your device. Cloudflare only ever sees random `batch_id`s and
1 KB-bucketed ciphertext blobs.

### On your first device (e.g., Mac)

1. Open **Settings (`.`) → Sync**.
2. Paste your `SYNC_TOKEN` (the secret you set with `wrangler secret put`).
3. Generate your `v1` encryption key.
4. **Save your Recovery Key** (`MONO-1-XXXX-...`, Crockford Base32 with a
   2-byte SHA-256 checksum) offline in your password manager or on paper.

### On your second device (e.g., iPhone)

1. Open **Settings (`.`) → Sync**.
2. Enter the same `SYNC_TOKEN`.
3. Paste or type your **Recovery Key** (`MONO-1-...`) — do **not** generate a
   new key.
4. `mono` fetches all encrypted batches from D1, decrypts and replays them into
   local IndexedDB, and stays converged automatically.

### Self-healing restore (Safari storage eviction)

`mono` requests `navigator.storage.persist()` on startup so Safari keeps your
local IndexedDB database. If Safari ever evicts browser storage on an unused
device, your data is not lost: open **Settings (`.`) → Sync**, re-enter your
`SYNC_TOKEN` and **Recovery Key**, and `mono` replays 100% of your encrypted
op-log from Cloudflare D1 automatically.

## JSON backup export and restore

For offline file backups ("The Long Now"):

- **Export:** Open **Settings (`.`) → Export JSON** to download a complete,
  lossless `mono-tasks` v2 JSON file containing all `ops`, `tasks`,
  `seen_days`, and `settings`. Keep backups outside any git repository.
- **Restore:** Open **Settings (`.`) → Restore JSON** on an empty store and
  select a backup file. `mono` validates the payload, replays `ops`, and
  verifies `replay == snapshot` before committing.

## Diagnostics (`MonoDoctor` and `MonoReport`)

Open **Settings (`.`) → Copy Diagnostic Report** to copy the output of
`MonoReport`. It includes app version, storage persistence status,
`MonoDoctor` checks (`replay == snapshot`, `one_open_task_per_series`,
clock-skew warnings, pending and deferred sync batch counts), aggregate
`[tasks]` counts and shapes, and safe error summaries.

`MonoReport` never includes task text, tags, steps, sync tokens, or Recovery
Keys, so it is safe to paste when reporting a bug.

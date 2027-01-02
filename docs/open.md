# Open items

Things that were noticed and not decided. Each says what would be built if
nothing more is said. Ask for one and it is built that way. An item leaves
this file when it is built or dropped, and what was decided goes into
`decisions.md`.

## Future domains (calendar, time tracking, notes, finances)

Calendar and time tracking were removed on 2026-12-27 because the owner did not
want them built the way they were; notes and finances have not been built yet.

Suggested: nothing until the owner describes what they want. Then a design
first, and each new domain added as a sibling module beside `src/core/tasks/`
(`src/core/calendar/`, `src/core/notes/`, `src/core/finances/`) plugging
directly into the shared HLC op-log (`src/core/hlc.ts`, `src/core/op.ts`),
Web Crypto batch cipher (`src/core/crypto.ts`), local IndexedDB replica, and
encrypted Cloudflare D1 sync relay with zero server schema changes.

## Optional one-off bulk import

The old importer was removed on 2026-12-28. The owner may still want to bring
tasks in from their notes once, and has not said when.

Suggested: when asked, write a one-off TypeScript script against
`src/core/tasks/`, tried on invented notes first. It writes all imported tasks
in one `grp` so one undo takes them back, places stale tasks calmly in Maybe,
and is not kept in the app afterwards.

## Op-log compaction snapshots and key rotation

At personal scale (~15k ops/year ≈ 3–5 MB/year), replaying from the start is
instantaneous and a single `v1` Recovery Key guarantees 100% history recovery.

Suggested: leave compaction and key rotation out until op-log size or a key
rotation request warrants them, then publish an encrypted `Snapshot` checkpoint
at `checkpoint_hlc` using the pure `reduceEntity(from, ops)` hook already in
place.

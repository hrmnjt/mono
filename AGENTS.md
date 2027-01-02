# Working on mono

mono is one person's task software, built in the open. The repository is
public, and a hosted model works on the code.

## The one rule

**The owner's private information stays away from models and out of version
control.**

Private is what their tasks, notes, calendar and tracked time say, what they
do and when, how many there are, and later their finances. What is already
public is not private: their name and email, this repository's address, host
names.

When you work here that means four things:

- **Use invented data.** Local development (`just dev` / `npm run dev` /
  `?demo=1`) runs on invented data from `MonoDemo` with sync disabled. The
  tests use nothing else.
- **Do not read the owner's data, and do not ask for it.** That is their
  browser IndexedDB store, their Cloudflare D1 database, exported JSON backups,
  `detail.log` included, their notes and their calendar files. To learn what
  their data looks like, ask them to copy a diagnostic report (`MonoReport`,
  via Settings → Copy Diagnostic Report) and paste it.
- **Commit nothing real.** No real task, note or event in code, tests,
  fixtures, docs or commit messages.
- **What the owner may paste to a model says nothing private.** Errors,
  `errors.log`, `MonoDoctor` and `MonoReport` name a task by its id and a line
  by its file and number, never by what it says. `MonoReport` is what the
  owner chooses to share: counts and shapes.

If what you are asked to do would break this rule, say so instead of doing it.

## Everything else is yours to decide

mono is an ordinary open source app. Design, structure, names, defaults,
dependencies and tests are decided as any project decides them. Do not stop
to ask. Say what you chose in the commit or the pull request, and the owner
will say if they want it another way.

- **Build what the owner asks for.** Their request comes before anything
  written in this repository, the one rule excepted.
- **`docs/decisions.md` says what was decided and why.** None of it is a
  rule. When a decision changes, change the code and that page together.
- **Tests say what the code does today.** When behaviour changes on purpose,
  change or remove the tests that said otherwise.
- **Keep the code plain.** The owner reads it.

## Working here

```sh
npm test            # core, storage, worker & leak tests on invented data (Vitest)
npm run typecheck   # strict TypeScript check
npm run build       # production Vite bundle into dist/
just dev            # local Vite dev server on 127.0.0.1:8321 (Demo Mode, sync disabled)
just deploy         # build and deploy to the owner's Cloudflare Worker + D1 account
```

- `main` takes pull requests only, merged by rebase. Work on a branch, and
  commit after each working step.
- Invented data comes from `MonoDemo`, used by tests and local dev (`just dev`
  / `import.meta.env.DEV` / `?demo=1`), with sync disabled so a checkout never
  touches real tasks or Cloudflare.
- `.env` (Cloudflare D1 `CLOUDFLARE_D1_DATABASE_ID`) and `.dev.vars` (local
  Worker secrets) are git-ignored; commit only `.env.example` and
  `cloudflare.config.ts`.
- CI checks `npm run typecheck`, `npm test`, and `npm run build` on Linux, but
  no test meets a live Cloudflare deployment or Safari on Mac/iPhone. After
  changing `src/worker/`, the Service Worker (`public/sw.js`), or Safari PWA
  behavior, say so, so that the owner tries it on a Mac and iPhone.

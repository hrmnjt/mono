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

- **Use invented data.** `mono dev` serves this checkout on invented data, and
  `mono demo DIR` writes the same into a folder. The tests use nothing else.
- **Do not read the owner's data, and do not ask for it.** That is their data
  home, `detail.log` included, their notes and their calendar files.
  `mono dev real` serves a copy of it, so it is theirs to run and not yours.
  To learn what their data looks like, ask them to run `mono report` and
  paste it.
- **Commit nothing real.** No real task, note or event in code, tests,
  fixtures, docs or commit messages.
- **What the owner may paste to a model says nothing private.** Errors, logs
  and `mono doctor` name a task by its id and a line by its file and number,
  never by what it says. `mono report` is what the owner chooses to share:
  counts and masked shapes.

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
uv sync                              # install, from the lock file
uv run pytest                        # the tests, on invented data
uv run ruff check .                  # lint
uv run ruff format .                 # format
uv run python -m tools.dev           # `mono dev`: this checkout, on invented data
uv run python -m tools.dev check     # `mono dev check`: what a pull request is held to
```

- `main` takes pull requests only, merged by rebase. Work on a branch, and
  commit after each working step.
- The pages are tried in a real browser by tests that are opt-in:
  `uv run --group browser pytest tests/test_browser.py tests/test_dev_browser.py`.
- The owner comments on the pages that `mono dev` serves. The comments are in
  `scratch/comments.jsonl` in the checkout. More is in `docs/development.md`.
- No test has met a real launchd. After changing `mono.server` or
  `install.sh`, say so, so that the owner tries it on a Mac.

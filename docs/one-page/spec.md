# mono: one page, three places

A spec for rebuilding mono's task pages. `prototype.html`, beside this file, is
a working wireframe on invented data: open it in a browser and use it, with
`?` for the keys. It is there to settle questions of behaviour. **It is not code
to port, and its plain look is deliberate, not a design to match.**

Where this spec and the prototype differ, the spec wins. Where neither says,
decide, and say what you chose in the commit or pull request.

Read `AGENTS.md` first. Its one rule applies throughout: invented data only,
and never the owner's. Start from the current `main`.

## Why

The task pages have too many tabs, too many buttons on each row, and a backlog
that only shrinks by deciding on every task. The owner wants to see today, have
neglected things rise and then get out of the way by themselves, and write and
find from one place.

## What the owner asked for

These came from the owner. Treat them as requirements.

### The page

1. **One page instead of tabs.** The content is centred and is the main thing.
2. **Three places:** Today, Later this week, and Maybe for everything else.
   The week starts over on Saturday.
3. **Today stands out.** The other two are faint below it and come up to full
   strength as they are scrolled to.
4. **What bubbles up is on the left:** hard dates coming near, and tasks that
   moved to Maybe.
5. **A small calendar is at the bottom right.** This week stands tall, with
   shading for how much is on each day. Last week and next week are a thin line
   each. It has to stay readable on a busy day, which is why it has no dot per
   task.
6. **No footer, and no scroll bar** on the centre column.

### Behaviour

7. **Things bubble up, then move to Maybe if not worked on,** with something
   visible on the task that says so. Fizzy (fizzy.do) is the inspiration.
8. **Tasks can have steps:** a simple checklist under a task.
9. **Tasks have a short id, and it is shown.**
10. **Tags replace the area switch.** Filtering is by `#tag`, typed in the
    search.

### Typing and keys

11. **One centred bar** both adds (`n`) and searches (`/`).
12. **`i` edits,** as in vim.
13. **`?` opens the keys as a dialog, and `Esc` goes back.**
14. **Fewer actions on a row.** Tomorrow, in 7 days, in a month, someday and
    drop go. "Pick a day" becomes "due".
15. **Undo leaves the header.** The owner found it odd among tabs and filters.
    The ability to undo stays.

### Settings

16. **A settings screen** for values that would otherwise be in code, such as
    the number of days before a task goes to Maybe.
17. **Feature flags** in the same screen. Adding one should be a small change
    in one place.

## What the prototype chose

The owner has used these without objecting, but did not ask for them. They are
good defaults. Change one if mono gives you a reason to.

- A task's place is worked out from its day and is not stored. A task dated
  past this week waits in Maybe, showing its day.
- "Passed over" counts only days on which mono was opened, so a week away ages
  nothing. After 7 such days a task goes to Maybe. Any change to it, or saying
  "still today", starts the count again.
- A task with a hard date (`deadline`) never goes to Maybe by itself.
- Ids are running numbers, never reused.
- Tags are free words. A task can have several or none. A task added while
  filtered to a tag gets that tag.
- One line of text carries everything: `>fri` for the day, `!12 mar` for a hard
  date, `#tag`, `- step`, `x already done`. The bar shows how it read the line
  before Enter.
- `T` picks one task as "now", boxed at the top of Today with its steps.
- Clicking a day in the calendar shows that day alone.
- Emptying a task's line while editing removes it. This stands in for drop.
- Other settings: how early a hard date is shown and rises, how many open tasks
  make Today "full", and which day the week starts.

## How it meets mono

mono already holds most of what this needs:

| In the design | In mono today |
|---|---|
| the day a task comes up | `do_on` |
| hard date | `deadline` |
| put aside with no day | `parked` |
| done today, and past days | `closed_on` |
| moved N times, last touched | the change log |
| remembered settings and flags | the `settings` table |

New data is needed for steps, the short number, the days mono was opened, and
the "now" task. How to store them is yours to decide.

These need care:

- **Areas.** `area` is required and limited to `work` or `personal`. Existing
  tasks should keep theirs as a tag, so nothing is lost. The command
  line, the export and the invented data all use areas too.
- **Undo.** Undo reverses the latest decision in the log. A task that moved to
  Maybe by itself must not be what `u` undoes when the owner meant their own
  last action. The move should still be in the log, and be easy to reverse.
- **The first day, and the one bulk import still to come** (see `../open.md`).
  Everything in the comb has to land somewhere, and it may be a long list. Pouring it all into Today would defeat the point. Choose
  something calm that loses nothing, and explain it in the pull request.
- **Old exports.** `mono tasks restore` should still read an export made before
  this change, or say plainly that it cannot.
- **What a page view may write.** Ageing depends on mono having been opened.
  Reloading, or having two tabs open, must not count a day twice.
- **Errors and logs.** Steps, tags and search words are private text like any
  task. They must not reach an error, a log, `mono doctor` or `mono report`.
  A search in a URL is an easy way to get this wrong.

## What must not get worse

- Every change to a task is logged and can be undone. Nothing is deleted.
- Repeating tasks work as they do now, and never pile up.
- The store is updated by a new numbered migration, tried on a copy first.
- Every action works from the keyboard, and a key press never waits for the
  server.
- The page works on a phone and in dark mode, and loads nothing from another
  host.

The current stack (pages from the server, htmx, one script, no build step) is
expected to be enough. If it is not, say why before changing it.

## Not part of this

- Time tracking, or calendar events. The calendar here shows tasks only.
- Visual design beyond clear and plain. The look is a later round.
- Sync, accounts, notifications.

## Left for you to decide

- What becomes of the Recently closed and Audit log pages. They need to be
  reachable, but not as tabs.
- Which `mono` commands need to change to match.
- How to split the work. The owner wants to judge it as a whole, so one pull
  request with clear commits suits them better than many small ones.

## Done when

- All seventeen requests above can be seen working in `mono dev`.
- A store from before the change opens with every task, tag and log entry
  accounted for, shown by a test on invented data.
- Tests cover ageing, the move to Maybe, the week turning over on Saturday, and
  undo after an automatic move.
- `mono dev check` and the browser tests pass.
- `docs/decisions.md` says what is now true, including the parts this replaces:
  the comb, the four lists, the area switch, and "subtasks", "dates typed as
  words" and "a settings page" under "Left out so far".

Work on a branch. Push or open a pull request only when the owner says so.

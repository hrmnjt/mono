# Open items

Things that were noticed and not decided. Each says what it is, what it would
cost, and what it waits for. An item leaves this file when it is decided,
either way.

## Switching between lists at once

Noted on 2026-12-26.

A decision about a row no longer waits for mono's answer: the row leaves at
once. Switching to another list still waits. `h`, `l` or a name in the bar at
the top asks mono for that page, and the page shows when the answer is there.
On the machine mono runs on that is a few milliseconds. Through a tunnel it is
one trip there and back: about 120 ms when each way takes 40 ms, measured on
invented data with a delay added on purpose.

It could show at once. The browser would ask for the lists on either side
ahead of time and keep them. When the key is pressed it would show the kept
page, and put the fresh one in its place when that arrives.

What it would cost:

- A kept page can be out of date, when something was changed from another tab
  or another device after it was fetched. The list would show for a moment as
  it was, and a key pressed in that moment would be about a row as it was
  shown.
- Two more requests for every page that is opened.
- More in `app.js` that has to be right.

It waits for the owner, who is going over how the app is used as a whole and
will say what they want after that.

## A calendar view

Noted on 2026-12-26.

The owner asked where the calendar view is. There is none. The calendar is a
read-only strip at the top of Today that lists the day's events, and
`mono calendar --on DAY` prints another day in the terminal. No page shows
another day, a week or a month.

A view could be as little as the same strip for a day that is chosen, or the
days ahead one under another. The reading is there already: the events of any
day can be asked for, and a day's events are kept until a file changes.

What it would cost:

- A page, its route and its keys, and a place for it in the bar at the top.
- A choice of what it shows. Some days in a list are a small page. A grid of
  a month is a layout of its own, and has to work on a phone.
- It stays read-only, and still reads only the files in the folder that is
  named. Nothing here changes rule 4.

It waits for the owner, who asked whether there is one and said not to build
one yet. They have not said whether they want one, or what it should show.

## A page that shows the change log

Noted on 2026-12-26.

The owner asked whether there is a log of what is done, in place of changes
that destroy what was there. In the store there is. Every change is added to
the change log with its time, the task, what it was before and after, and
where it came from. Nothing is deleted: done and dropped are statuses, and an
undo adds an entry that reverses another.

No page shows it. What can be seen is Recently closed, which holds the last
14 days, the "moved N×" mark on a row, and the sentence an undo or a redo
says. A task closed longer ago, and the log itself, can only be read from
`mono tasks export`.

A page could show what was closed and decided, day by day, or one task's own
history, or only a Recently closed that reaches further back.

What it would cost:

- A page and its route. What it asks of the log has to be read by index,
  because the log only grows: that was the lesson of migration 4.
- A choice of what counts as a line. An undo and the decision it took back,
  and the next task that a repeat rule makes, are entries too.
- A long page: it needs an end, or a way to go further back.

Added on 2026-12-27: the owner now wants this, as an audit log in the app. In
their words: "so that we can track what task was added/deleted/updated when
with all details", and "changes done to tasks or any element in mono should
be also shown as a page in ui". It is an open item for now: wanted, and not
yet asked for as a build.

What that adds to the cost:

- "Any element" reaches past tasks. The clock is not in the change log: time
  spans change through `mono.time.spans`, outside it. An audit log of every
  element has to say what it does about those.
- "Deleted" has no entry of its own today, because nothing is deleted. The
  page would show a task dropped, or a change undone.

It waits for the owner to say when to build it, and what a line should show.

## Adding several tasks in a row

Noted on 2026-12-26.

The owner asked how to add one task after another quickly: when a day is
planned, and when one is written up at its end, with things to do later among
them. Tried in a browser on invented data, this is what happens now:

- With the area switch on work or personal: `n` once, then type and Enter,
  again and again. The focus stays in the add box.
- With the area switch on all: each task needs its area chosen, and after
  each one the focus leaves the box, so `n` has to be pressed again.
- A task is for today unless the date box is filled in, two Tabs away.
- Nothing can be added as already done. It is added, then `d` on its row.

Three things would close the gaps, and each can be had without the others:

1. The focus stays in the add box after every task, and with the switch on
   all the box starts on the area that was chosen last.
2. A way to add a task as done, so that what happened goes straight to
   Recently closed.
3. A key or a button in the add box for tomorrow and for in 7 days. Dates
   that are typed as words are on the spec's "Not wanted" list.

What it would cost:

- The first is small: the add form and `app.js`. The area chosen last needs
  a place to be remembered.
- The second is a new change through `store.write`: the task is added and
  closed in one group, so one undo takes both back.
- The third puts more into an add box that already holds four things.

It waits for the owner to say which of the three they want.

## Going over AGENTS.md

Noted on 2026-12-27.

The owner wants `AGENTS.md` reviewed. In their words: "there are things in
there that I don't align with per se". Which things has not been said, and
nothing here guesses at them.

What it would cost:

- It depends on which things. Each rule in that file has code and a test
  behind it, so a rule that changes takes those with it.

It waits for the owner to say which things.

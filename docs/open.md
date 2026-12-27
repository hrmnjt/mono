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
  named. mono still fetches nothing.

It waits for the owner, who asked whether there is one and said not to build
one yet. They have not said whether they want one, or what it should show.

## Time tracking in the audit log

Noted on 2026-12-27.

The audit log is a page now. It shows every change to a task, back to the
first, because the change log has recorded those from the start.

The clock is not in it. Time spans change through `mono.time.spans`, outside
the change log, and nothing has kept what a span was before it was changed or
removed. So the owner's "any element in mono" is not met yet for time.

What it would cost:

- A migration that adds a log for spans, and `spans` writing to it with every
  start, stop, change and removal, in the transaction that makes the change.
- The history would begin on the day that ships. What was done to a span
  before then is not known and cannot be shown.
- A choice of how the two logs read on one page: by time, with a span named
  by its task.

It waits for the owner to ask for this second step.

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

## Going over the rest of AGENTS.md

Noted on 2026-12-27.

The owner wanted `AGENTS.md` reviewed: "there are things in there that I
don't align with per se", and later the same day "this agents.md is getting
too much in the way". They then went over its first four rules, and the file
was rewritten to what they said:

- The rule of one data home with no default: "rule1 is gone - should be
  removed". It is no longer a rule. What the code does about the data home is
  said as fact.
- Nothing of the owner's in the repository: "should be softer - I don't want
  my private information to leak e.g. what I'm doing tomorrow and how many and
  what things I want to do; I don't mind having things which already are out
  in the open like my email and name". It is now a rule about private
  information only.
- Invented data: "applies to development and is extension of rule 2 ... I
  don't want my private information in model backend even if memory is
  switched off". It is now the same rule, for development.
- No network: "rule4 is not correct ... we need to make it like any other
  open source repo without leaking my personal todos in there". It is no
  longer a rule. How the app is built is said as fact, and it starts a
  program where an app would: `mono server` runs `launchctl`.

What has not been gone over:

- The rule about two kinds of output, with its request line.
- The rule about few, pinned dependencies.
- The conventions, and the notes under "Working here".

These stand as they were. They wait for the owner to say whether any of them
is in the way.

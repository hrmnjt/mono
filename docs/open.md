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

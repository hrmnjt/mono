# Open items

Things that were noticed and not decided. Each says what would be built if
nothing more is said. Ask for one and it is built that way. An item leaves
this file when it is built or dropped, and what was decided goes into
`decisions.md`.

## One page, three places

The task pages are to become one page: Today, Later this week and Maybe, with
one bar for adding and finding. What the owner asked for is in
`one-page/spec.md`, with a working wireframe beside it. None of it is built.

Suggested: build it as the spec says, in one pull request.

## The calendar and time tracking, again

Both were removed on 2026-12-27, because the owner does not want them built
the way they were. How they should work instead has not been said.

Suggested: nothing until the owner describes what they want. Then a design
first, and one build.

## Any tunnel, not only Cloudflare's

mono lets a request through under the tunnel's host name only when it carries
the header that Cloudflare Access adds. The owner wants any tunnel to work,
and a home server reached with Tailscale later.

Suggested: a setting under `[tunnel]` for the name of the header a sign-in
adds, with Cloudflare's as the default, and a way to say that the tunnel
needs none because the network itself is private.

## Switching between lists at once

A decision about a row shows at once. Switching to another list still waits
for mono's answer: a few milliseconds on the machine itself, about 120 ms
through a tunnel. The browser could fetch the lists on either side ahead of
time and show the kept page first. A kept page can be out of date, and a key
pressed in that moment would be about a row as it was shown.

Suggested: not yet. Worth it once switching feels slow in daily use.

## Adding several tasks in a row

With the area switch on work or personal, `n` once and then type and Enter,
again and again. With the switch on all, each task needs its area chosen and
the focus leaves the box after each one. Nothing can be added as already
done, and a day other than today is two Tabs away.

Suggested: keep the focus in the add box after every task, and with the
switch on all start the box on the area that was chosen last. Adding a task
as done, and a key for tomorrow, when they are missed.

## The one bulk import

The importer was removed on 2026-12-28. The owner will bring their tasks in
from their notes once, and has not said when.

Suggested: when they ask, a script for that one run, started from the parser
in commit `3ef226a` and tried on invented notes. It writes the tasks as one
decision, so one undo takes them back. It is not kept in the app afterwards.

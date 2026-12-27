# Open items

Things that were noticed and not decided. Each says what would be built if
nothing more is said. Ask for one and it is built that way. An item leaves
this file when it is built or dropped, and what was decided goes into
`decisions.md`.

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

## Whether the import still earns its size

Recognising a line that was imported before, after it was moved, ticked or
edited in the notes, is the largest part of the importer and of its tests.
It matters only if tasks are imported from the notes more than once.

Suggested: keep it until the owner has imported their notes. If that turns
out to be done once, cut it down to "skip what was imported before".

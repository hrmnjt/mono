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

## The one bulk import

The importer was removed on 2026-12-28. The owner will bring their tasks in
from their notes once, and has not said when.

Suggested: when they ask, a script for that one run, started from the parser
in commit `3ef226a` and tried on invented notes. It writes the tasks as one
decision, so one undo takes them back, placing stale tasks calmly in Maybe. It
is not kept in the app afterwards.

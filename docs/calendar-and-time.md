# The calendar and time tracking

The spec named both under "Later". The owner asked for them on 2026-12-22, and
this page records what was built and the decisions taken. It is kept current
with the code in `src/mono/calendar/` and `src/mono/time/`.

## The calendar

**What it is.** A read-only strip on the Today page: the day's events, whole
days first, then by time. `mono calendar [--on DAY]` prints a day. There is no
other calendar page, and nothing in the calendar can be changed from mono.

**Where it comes from.** A folder of `.ics` files, named under `[calendar]` in
`config.toml`. mono reads every `.ics` file under it. It never fetches a
calendar, because rule 4 says the app makes no request, and it has no setting
that takes an address. Whatever puts the files there runs outside mono.

**Reading.** The files are read again only when one changes: its name, its
size, or the time it was last written. A day's events are worked out once and
kept until then.

**Time zones.** A time is read on its own wall: UTC, a named zone from this
machine's zone data, or no zone, which means the wall here. It is shown by the
clock on this machine. A repeat is stepped on the event's own wall, so a
weekly 10:00 somewhere stays at 10:00 there when either place changes its
clocks. A zone name this machine does not know is taken as the wall here, and
counted. An event over midnight shows on both days, with `…` for the end that
is not on the day shown.

**Repeat rules.** Followed: `FREQ` of `DAILY`, `WEEKLY`, `MONTHLY` or `YEARLY`,
with `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` (numbered or not), `BYMONTHDAY`,
`BYMONTH`, `BYSETPOS` and `WKST`; `EXDATE`; `RDATE`; and a single occurrence
replaced or cancelled by another event with the same `UID` and a
`RECURRENCE-ID`. The tests compare 50 rules from five starting dates with
python-dateutil, which stays a test-only dependency.

Not followed: `HOURLY` and finer, `BYWEEKNO`, `BYYEARDAY`, `BYHOUR`,
`BYMINUTE`, `BYSECOND`, a numbered `BYDAY` where it has no meaning, and
`RANGE=THISANDFUTURE` on a replaced occurrence, which is read as that one
occurrence. An event with a rule that is not followed shows on its first day
only.

One place where mono and dateutil differ on purpose: an `UNTIL` written as a
day, on an event that has a time, runs through that day. Calendars that write
it that way mean the last day inclusive.

**Gaps are never silent.** A file that is not text, an event whose dates
cannot be read, and a rule that is not followed are each counted. The strip
says how many, and `mono doctor` warns.

**What is shown where.** An event's title and place are the owner's data and
go to the Today page and `mono calendar` only. `mono report` gives counts, the
names of rule parts from a fixed list, and each unreadable event as
`file[N]:LINE`. A file is named by its position among the files, in name
order, never by its name. A zone name is never printed.

**A failure stays in the strip.** If the calendar cannot be read at all, the
Today page still shows the tasks, the strip shows the safe summary, and the
detail goes to `detail.log`.

**Not done.** The calendar is not filtered by the area switch, because an
event has no area. It is not exported: the files are the owner's already.

## Time tracking

**One clock.** `c` on a task starts the clock on it, or stops it if it is
already on that task. Starting on another task stops the first. `C` stops it
from any page. The store allows one running span, by a unique index.

**A button does what it says.** The control behind `c` posts `start` or
`stop`, whichever it showed, and the one behind `C` posts `stop` for the task
it showed. Nothing toggles. A page can be out of date, because the clock can
change from another tab, another device or the command line. A stop that
arrives late does nothing and says so, and a start that arrives late leaves
the clock where it already is.

**A span.** A row in `spans`: a task, a start, and a stop that is empty while
the clock runs. Moments are kept in UTC to the second and shown by the clock
on this machine. A span belongs to the day it began here, even when it runs
past midnight.

**Slips.** Stopping within a minute keeps nothing. That is the undo for a
mistaken key. The clock is not in the task change log, and `u` does not reach
it: the log is the history of decisions about tasks, and replaying it must
give the tasks back exactly.

**Closing a task stops its clock.** Done, dropped, or its creation undone. The
page says how long it ran. Undoing the close reopens the task and leaves the
clock stopped.

**Putting it right.** The Time page shows this week and last, by day and task,
with totals by area. Each span has its day, its two times of day, a Save and a
Remove. An end earlier than the start is the next day. Giving a running span
an end stops it there, which is the fix for a clock left running. A time that
has not come yet is refused. A week begins on Monday.

**A forgotten clock is never out of sight.** The first page always lists the
running span, under its own week, however long ago it began. A span over 12
hours is marked with the question of whether the clock was left running.

**Earlier weeks.** The page steps back two weeks at a time (`/time?back=1`),
and names a week by its Monday. The link is there only when there is earlier
time to see.

**Time without the clock.** A form at the top of the Time page adds a finished
span: a task, a day, a start and an end. `mono time add` does the same. The
task may be closed by now. The page says what was added, because a day far
back is not on the page that follows.

**Export.** mono's own export carries every span from format version 2, and a
version 1 file still restores. The Taskwarrior export leaves time out:
Taskwarrior has no field for it.

**Reports.** `mono report` counts spans, tasks and days, gives the shortest,
middle and longest span in minutes, and counts spans over 12 hours, which
usually mean a clock was left running. It never says what was timed.

### When time tracking cannot be read

The clock is on every page and the totals are on every row, so a fault in time
tracking would otherwise be a fault in everything. It is kept apart instead,
as the calendar is on the Today page.

- A page asks `spans.glance` for the clock and the totals. If that fails, the
  page shows its tasks, says in one safe line that time tracking could not be
  read, and leaves out the clock bar, the totals and the `c` button. A button
  that would only fail is not offered.
- After a task changes, `spans.after` stops a clock whose task is no longer
  open. The task has changed by then. If the clock cannot be checked, the
  message says so beside what did happen: a change that was made is never
  reported as an error.
- `mono tasks list` lists the tasks without times and says why on standard
  error. `mono tasks done`, `undo` and the rest do their work and say the
  clock could not be checked.
- The Time page and the `mono time` commands are time tracking itself. They
  fail with the usual safe line.
- Each failure is recorded as `time` in the journal that `mono report` reads,
  with the detail in the owner's file only.


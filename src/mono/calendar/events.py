"""The calendar: read-only, from .ics files in a folder the owner names.

mono never fetches a calendar and never writes to one: whatever puts the files
in the folder (an export, a sync tool) runs outside mono. What an event says is
the owner's data. It goes to the day page and nowhere else: reports name a file
by its position and an event by its line, and count the rest.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from mono.core import clock, safe
from mono.core.home import read_config
from mono.core.safe import SafeError

SETTINGS = """
[calendar]
# A folder of .ics files. mono reads every one under it and never writes to
# them. It never fetches a calendar: getting the files there is done outside
# mono. Leave it empty for no calendar.
folder = {folder}
"""

PROPERTY = re.compile(r'^([\w.-]+)((?:;[\w-]+=(?:"[^"]*"|[^;:"]*))*):(.*)$', re.S)
PARAM = re.compile(r';([\w-]+)=(?:"([^"]*)"|([^;:"]*))')
BYDAY = re.compile(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)")
DURATION = re.compile(r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
FOLLOWED = {
    "FREQ",
    "INTERVAL",
    "COUNT",
    "UNTIL",
    "BYDAY",
    "BYMONTHDAY",
    "BYMONTH",
    "BYSETPOS",
    "WKST",
}
NAMED = FOLLOWED | {"BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE", "BYSECOND"}
_kept: dict[Path, tuple[tuple, "Calendar"]] = {}  # what was read, until a file changes


@dataclass(frozen=True)
class Rule:
    """A repeat rule (RRULE), with the parts mono follows."""

    freq: str  # DAILY, WEEKLY, MONTHLY or YEARLY
    every: int  # INTERVAL
    count: int  # how many times in all; 0 when the rule does not say
    until: datetime | None  # the last moment it may give, on the event's own wall
    days: tuple[
        tuple[int, int], ...
    ]  # BYDAY as (nth, weekday): 2 is the second, -1 the last, 0 all
    monthdays: tuple[int, ...]  # BYMONTHDAY; -1 is the last day of the month
    months: tuple[int, ...]  # BYMONTH
    setpos: tuple[int, ...]  # BYSETPOS: which of a period's days to keep, counted like `days`
    wkst: int  # the weekday a week begins on


@dataclass(frozen=True)
class Event:
    uid: str
    text: str
    where: str  # the location, or nothing
    start: datetime  # the time on the wall where the event is; midnight for a whole day
    zone: tzinfo | None  # None is the wall here: a whole day, or a time with no zone
    length: timedelta
    all_day: bool
    rule: Rule | None
    extra: frozenset[datetime]  # further starts, on the event's own wall (RDATE)
    skip: frozenset[datetime]  # moments on which the event does not happen after all (EXDATE)
    replaces: datetime | None  # the moment of the one occurrence this event stands in for
    cancelled: bool


@dataclass(frozen=True)
class Shown:
    """An event as the day page shows it. A time is empty when it is not on that day."""

    text: str
    where: str
    all_day: bool
    begins: datetime
    start: str
    end: str


@dataclass
class Calendar:
    events: list[Event] = field(default_factory=list)
    files: int = 0
    unreadable: int = 0  # files
    problems: list[tuple[int, int]] = field(default_factory=list)  # (file, line) of an event
    counts: Counter = field(default_factory=Counter)  # for the report
    days: dict[date, list[Shown]] = field(default_factory=dict)

    @property
    def gaps(self) -> int:
        """How many files, events and repeat rules could not be read in full."""
        return self.unreadable + len(self.problems) + self.counts["rule not followed"]


# --- reading the files --------------------------------------------------------------


def settings(home: Path) -> Path | None:
    """The calendar folder from config.toml, or None when there is none."""
    section = read_config(home).get("calendar", {})
    folder = section.get("folder", "") if isinstance(section, dict) else None
    if not isinstance(folder, str):
        raise SafeError("config.toml: calendar.folder must be a folder, or empty")
    if not folder:
        return None
    path = Path(folder).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise SafeError("config.toml: calendar.folder is not a folder that exists")
    return path


def read(folder: Path) -> Calendar:
    """Every event in every .ics file under the folder. Read again only when a file changes."""
    paths = [path for path in sorted(folder.rglob("*.ics")) if path.is_file()]
    stamp = tuple(
        (path, info.st_mtime_ns, info.st_size) for path in paths for info in [path.stat()]
    )
    if _kept.get(folder, (None,))[0] != stamp:
        calendar = Calendar(files=len(paths))
        for number, path in enumerate(paths):
            try:
                _parse(path.read_text(encoding="utf-8-sig"), number, calendar)
            except (OSError, UnicodeDecodeError):
                calendar.unreadable += 1
        _kept[folder] = (stamp, calendar)
    return _kept[folder][1]


def _parse(text: str, file: int, into: Calendar) -> None:
    lines: list[tuple[int, str]] = []  # long lines are folded; put them back together
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] = (lines[-1][0], lines[-1][1] + raw[1:])
        else:
            lines.append((number, raw))
    inside: list[str] = []  # an event holds alarms, and a time zone holds its own DTSTART
    began, props = 0, {}
    for number, line in lines:
        found = PROPERTY.match(line)
        if not found:
            continue
        name, value = found[1].upper(), found[3]
        if name == "BEGIN":
            inside.append(value.strip().upper())
            if inside[-1] == "VEVENT":
                began, props = number, {}
        elif name == "END":
            if inside and inside.pop() == "VEVENT":
                _event(props, file, began, into)
        elif inside and inside[-1] == "VEVENT":
            params = {
                key.upper(): quoted or plain for key, quoted, plain in PARAM.findall(found[2])
            }
            props.setdefault(name, []).append((params, value))
    if "VEVENT" in inside:  # the file stops in the middle of an event
        into.problems.append((file, began))


def _event(props: dict, file: int, line: int, into: Calendar) -> None:
    """One event from its properties, or a note of where the one that cannot be read is."""

    def value(name: str) -> str:
        return props[name][0][1].strip() if name in props else ""

    def listed(name: str) -> list[tuple[datetime, tzinfo | None]]:
        """Every moment in a property that lists them. A period counts as its beginning."""
        return [
            _moment(params, part.split("/")[0])[:2]
            for params, values in props.get(name, [])
            for part in values.split(",")
        ]

    try:
        start, zone, all_day = _moment(*props["DTSTART"][0])
        if "DTEND" in props:
            end, end_zone, _ = _moment(*props["DTEND"][0])
            same = end_zone == zone
            length = end - start if same else _instant(end, end_zone) - _instant(start, zone)
        elif "DURATION" in props:
            length = _duration(value("DURATION"))
        else:
            length = timedelta(days=1) if all_day else timedelta(0)
        if length < timedelta(0):
            raise ValueError
        extra = frozenset(_wall(_instant(*moment), zone) for moment in listed("RDATE"))
        skip = frozenset(_instant(*moment) for moment in listed("EXDATE"))
        stands_in = "RECURRENCE-ID" in props
        replaces = _instant(*_moment(*props["RECURRENCE-ID"][0])[:2]) if stands_in else None
    except (KeyError, ValueError):
        into.problems.append((file, line))
        return
    rule, odd = _rule(value("RRULE"), zone) if "RRULE" in props else (None, [])
    cancelled = value("STATUS").upper() == "CANCELLED"
    kinds = {
        "whole day": all_day, "timed": not all_day, "repeating": rule is not None,
        "with extra dates": bool(extra), "stands in for one occurrence": stands_in,
        "cancelled": cancelled, "rule not followed": bool(odd),
        "zone not known": "TZID" in props["DTSTART"][0][0] and not zone and not all_day,
    }  # fmt: skip
    into.counts.update(kind for kind, true in kinds.items() if true)
    into.counts.update(f"not followed: {name}" for name in odd)
    into.events.append(
        Event(
            uid=value("UID"), text=_text(value("SUMMARY")) or "(no title)",
            where=_text(value("LOCATION")), start=start, zone=zone, length=length,
            all_day=all_day, rule=rule, extra=extra, skip=skip, replaces=replaces,
            cancelled=cancelled,
        )
    )  # fmt: skip


def _moment(params: dict, value: str) -> tuple[datetime, tzinfo | None, bool]:
    """A date or a date and time as (the time on its wall, its zone, whole day)."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or len(value) == 8:
        return datetime.strptime(value, "%Y%m%d"), None, True
    if value[-1:] in ("Z", "z"):
        return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S"), UTC, False
    try:
        zone = ZoneInfo(params["TZID"])
    except (KeyError, ValueError, OSError):  # no zone, or a name this machine does not know
        zone = None
    return datetime.strptime(value, "%Y%m%dT%H%M%S"), zone, False


def _instant(wall: datetime, zone: tzinfo | None) -> datetime:
    """A time on some wall as the moment it is, on the clock here."""
    return clock.local(wall if zone is None else wall.replace(tzinfo=zone))


def _wall(moment: datetime, zone: tzinfo | None) -> datetime:
    """A moment as the wall in a zone shows it; with no zone, the wall here."""
    return (clock.local(moment) if zone is None else moment.astimezone(zone)).replace(tzinfo=None)


def _duration(text: str) -> timedelta:
    found = DURATION.fullmatch(text)
    if not found or not any(found.groups()):
        raise ValueError
    weeks, days, hours, minutes, seconds = (int(n or 0) for n in found.groups())
    return timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _text(value: str) -> str:
    """A title or a place as one line of plain text."""
    plain = re.sub(r"\\(.)", lambda found: " " if found[1] in "nN" else found[1], value)
    return " ".join(plain.split())


# --- repeat rules ---------------------------------------------------------------------


def _rule(text: str, zone: tzinfo | None) -> tuple[Rule | None, list[str]]:
    """A repeat rule as mono follows it, or the names of the parts it does not follow."""
    parts = dict(part.split("=", 1) for part in text.upper().split(";") if "=" in part)
    odd = [name if name in NAMED else "another part" for name in sorted(set(parts) - FOLLOWED)]
    numbers = lambda name: tuple(int(n) for n in parts.get(name, "").split(",") if n)  # noqa: E731
    try:
        days = [BYDAY.fullmatch(day) for day in parts.get("BYDAY", "").split(",") if day]
        rule = Rule(
            freq=parts["FREQ"],
            every=int(parts.get("INTERVAL", 1)),
            count=int(parts.get("COUNT", 0)),
            until=_until(parts["UNTIL"], zone) if "UNTIL" in parts else None,
            days=tuple((int(day[1] or 0), WEEKDAYS.index(day[2])) for day in days),
            monthdays=numbers("BYMONTHDAY"),
            months=numbers("BYMONTH"),
            setpos=numbers("BYSETPOS"),
            wkst=WEEKDAYS.index(parts.get("WKST", "MO")),
        )
        if not all(1 <= month <= 12 for month in rule.months):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        return None, [*odd, "a rule that cannot be read"]
    numbered = any(nth for nth, _ in rule.days)
    if rule.freq not in FREQS or rule.every < 1:
        odd.append("FREQ")
    elif numbered and (rule.freq in ("DAILY", "WEEKLY") or rule.monthdays):
        odd.append("a numbered BYDAY where it means nothing")
    return (None, odd) if odd else (rule, [])


def _until(text: str, zone: tzinfo | None) -> datetime:
    """The last moment a rule may give, on the event's own wall."""
    wall, its_zone, whole_day = _moment({}, text)
    if whole_day:
        return wall + timedelta(days=1) - timedelta.resolution
    return wall if its_zone is None else _wall(wall.replace(tzinfo=its_zone), zone)


def starts(event: Event, lo: datetime, hi: datetime) -> list[datetime]:
    """When the event begins from `lo` up to `hi`, on its own wall: repeats and extra dates."""
    rule, start = event.rule, event.start
    out = {at for at in event.extra if lo <= at < hi}
    if rule is None:
        return sorted(out | {start}) if lo <= start < hi else sorted(out)
    first, last = _period(rule, start.date()), _period(rule, hi.date())
    # A rule with a count is walked from its beginning. Any other starts near `lo`.
    step = 0 if rule.count else max(0, (_period(rule, lo.date()) - first) // rule.every)
    seen = 0
    while first + step * rule.every <= last:
        for day in _days(rule, start.date(), first + step * rule.every):
            at = datetime.combine(day, start.time())
            if at < start:
                continue
            seen += 1
            if (rule.count and seen > rule.count) or (rule.until and at > rule.until):
                return sorted(out)
            if lo <= at < hi:
                out.add(at)
        step += 1
    return sorted(out)


def _period(rule: Rule, day: date) -> int:
    """The number of the day, week, month or year that a day is in."""
    if rule.freq == "DAILY":
        return day.toordinal()
    if rule.freq == "WEEKLY":  # weeks begin on WKST; day 1 of the calendar was a Monday
        return (day.toordinal() - 1 - rule.wkst) // 7
    return day.year * 12 + day.month - 1 if rule.freq == "MONTHLY" else day.year


def _days(rule: Rule, start: date, period: int) -> list[date]:
    """The days the rule gives in one period, in order."""
    marks = {weekday for _, weekday in rule.days}
    if rule.freq == "DAILY":
        days = [day for day in [date.fromordinal(period)] if not marks or day.weekday() in marks]
    elif rule.freq == "WEEKLY":
        opens = period * 7 + 1 + rule.wkst
        days = [
            date.fromordinal(opens + (mark - rule.wkst) % 7) for mark in marks or {start.weekday()}
        ]
    elif rule.freq == "MONTHLY":
        days = _in_month(rule, start, period // 12, period % 12 + 1)
    elif rule.days and not rule.months and not rule.monthdays:  # weekdays counted through the year
        new_year = date(period, 1, 1)
        days = _weekdays(rule, new_year, (date(period + 1, 1, 1) - new_year).days)
    else:  # a day of the month with no month named means that day in every month
        months = rule.months or (range(1, 13) if rule.monthdays else [start.month])
        days = [day for month in months for day in _in_month(rule, start, period, month)]
    if rule.freq in ("DAILY", "WEEKLY") and rule.monthdays:
        days = [
            d for d in days if {d.day, d.day - _length(d.year, d.month) - 1} & {*rule.monthdays}
        ]
    days = sorted({day for day in days if not rule.months or day.month in rule.months})
    if rule.setpos:  # only some of the period's days: the last weekday of the month, say
        kept = {days[n - 1 if n > 0 else n] for n in rule.setpos if n and abs(n) <= len(days)}
        days = sorted(kept)
    return days


def _in_month(rule: Rule, start: date, year: int, month: int) -> list[date]:
    """The days the rule gives in one month. A day the month does not have is skipped."""
    first, last = date(year, month, 1), _length(year, month)
    if rule.monthdays:  # with weekdays as well, only those that fall on them: Friday the 13th
        marks = {weekday for _, weekday in rule.days}
        wanted = [n if n > 0 else last + 1 + n for n in rule.monthdays]
        days = [first.replace(day=day) for day in wanted if 1 <= day <= last]
        return [day for day in days if not marks or day.weekday() in marks]
    if rule.days:
        return _weekdays(rule, first, last)
    return [first.replace(day=start.day)] if start.day <= last else []


def _weekdays(rule: Rule, first: date, length: int) -> list[date]:
    """The weekdays the rule names in a run of days: every one, or the nth of each."""
    out = []
    for nth, weekday in rule.days:
        hits = [
            first + timedelta(days=n) for n in range(length) if (first.weekday() + n) % 7 == weekday
        ]
        if not nth:
            out += hits
        elif abs(nth) <= len(hits):
            out.append(hits[nth - 1 if nth > 0 else nth])
    return out


def _length(year: int, month: int) -> int:
    """How many days a month has."""
    return (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day


# --- one day ------------------------------------------------------------------------


def on(calendar: Calendar, day: date) -> list[Shown]:
    """What is in the calendar on one day here: whole days first, then by time."""
    if day not in calendar.days:
        midnight = datetime.combine(day, time.min)
        opens, closes = clock.local(midnight), clock.local(midnight + timedelta(days=1))
        moved = {(event.uid, event.replaces) for event in calendar.events if event.replaces}
        out = []
        for event in calendar.events:
            if event.cancelled:
                continue
            # Its own wall may be most of a day from this one, so look a day either side.
            lo, hi = midnight - event.length - timedelta(days=1), midnight + timedelta(days=2)
            for at in starts(event, lo, hi):
                begins, ends = _instant(at, event.zone), _instant(at + event.length, event.zone)
                replaced = event.replaces is None and (event.uid, begins) in moved
                if begins in event.skip or replaced:
                    continue
                if begins < closes and max(ends, begins + timedelta.resolution) > opens:
                    start = f"{begins:%H:%M}" if begins >= opens else ""
                    end = f"{ends:%H:%M}" if ends <= closes else ""
                    out.append(Shown(event.text, event.where, event.all_day, begins, start, end))
        order = lambda shown: (not shown.all_day, shown.begins, shown.text)  # noqa: E731
        calendar.days[day] = sorted(out, key=order)
    return calendar.days[day]


def strip(home: Path, day: date) -> dict | None:
    """The calendar on the day page, or None when no folder is set.

    Whatever goes wrong in here must not take the day page with it.
    """
    try:
        folder = settings(home)
        if folder is None:
            return None
        calendar = read(folder)
        return {"events": on(calendar, day), "gaps": calendar.gaps, "failed": ""}
    except SafeError as exc:
        return {"events": [], "gaps": 0, "failed": exc.safe()}
    except Exception as exc:
        return {"events": [], "gaps": 0, "failed": safe.record(home, "calendar", exc)}


# --- for `mono doctor` and `mono report`: counts and places, never what an event says ----


def checks(home: Path, conn) -> list[tuple[str, str]]:
    try:
        folder = settings(home)
    except SafeError as exc:
        return [("warn", f"the calendar is not ready: {exc.safe()}")]
    if folder is None:
        return [("ok", "no calendar folder is set")]
    calendar = read(folder)
    return [
        (
            "warn" if calendar.gaps else "ok",
            f"the calendar has {len(calendar.events)} events in {calendar.files} files; "
            f"{calendar.gaps} files, events or repeat rules could not be read in full",
        )
    ]


def section(home: Path, conn) -> list[str]:
    folder = settings(home)
    if folder is None:
        return ["no calendar folder is set"]
    calendar = read(folder)
    kinds = ", ".join(f"{kind} {n}" for kind, n in sorted(calendar.counts.items()))
    places = ", ".join(f"file[{file}]:{line}" for file, line in calendar.problems)
    return [
        f"files read: {calendar.files}, unreadable: {calendar.unreadable}",
        f"events: {len(calendar.events)}, on the day page today: "
        f"{len(on(calendar, clock.today()))}",
        f"kinds: {kinds or 'none'}",
        f"events mono could not read: {places or 'none'}",
    ]

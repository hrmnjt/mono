"""One task is one line of text. Read a line into its parts, and write it back.

Signs in any order:
  >fri              a deadline ('>20260315', '>12 mar', '!12 mar' also accepted)
  >sat every week   a deadline and repeat rule ('>every friday' works too)
  >today            put straight into Today (without setting a deadline)
  >maybe            send back to Maybe (the default for new lines)
  #work             a tag (as many as you like; '#42' stays as text)

Pure date and string parsing: no store, no clock, no I/O.
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

from mono.tasks import repeat as repeats

DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
# '#work' is a tag; '#42' and a bare '#' are words.
_TAG_START = re.compile(r"^#([^\W\d_][\w-]*)$", re.UNICODE)
_OFFSET = re.compile(r"^(\+)?(\d{1,3}) ?(d|w|m|y|days?|weeks?|months?|years?)?$")
_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_COMPACT_ISO = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DM = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)? ?([a-z]{3,9})(?: (\d{4}))?$")
_MD = re.compile(r"^([a-z]{3,9}) ?(\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?$")
_DAY_ONLY = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?$")
_EVERY_SPLIT = re.compile(r"^(.*?) ?\bevery (.+)$", re.IGNORECASE)
_EVERY_SIMPLE = re.compile(r"^(?:(\d{1,2}) )?(day|week|month|year)s?$")


@dataclass(frozen=True)
class When:
    day: date | None
    repeat: dict | None = None
    maybe: bool = False
    in_today: bool = False
    clear: bool = False


@dataclass(frozen=True)
class Parsed:
    text: str
    deadline: date | None
    repeat: dict | None
    tags: tuple[str, ...]
    in_today: bool
    maybe: bool
    unread: tuple[str, ...]


def sunday0(day: date) -> int:
    """Weekday with Sunday = 0, Monday = 1, ..., Saturday = 6."""
    return (day.weekday() + 1) % 7


def add_months(day: date, months: int) -> date:
    """The same day `months` later, or that month's last day when it is shorter."""
    total = (day.year * 12 + (day.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _real(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _named(names: tuple[str, ...], word: str) -> int:
    if len(word) < 3:
        return -1
    for idx, name in enumerate(names):
        if name.startswith(word):
            return idx
    return -1


def read_day(words: str, today: date) -> date | None:
    """Natural words for a day, relative to `today`: fri, +3, 2w, 12 jan, mar, eom."""
    s = " ".join(words.strip().lower().split())
    if not s:
        return None
    if s in ("today", "tod", "now"):
        return today
    if s in ("tomorrow", "tom", "tmr"):
        return today + timedelta(days=1)

    m = _OFFSET.fullmatch(s)
    if m and (m[1] or m[3]):
        n = int(m[2])
        unit = (m[3] or "d")[0]
        if unit == "d":
            return today + timedelta(days=n)
        if unit == "w":
            return today + timedelta(days=7 * n)
        return add_months(today, n if unit == "m" else 12 * n)

    wd = sunday0(today)
    if s == "next week":
        return today + timedelta(days=(8 - wd) % 7 or 7)
    if s == "weekend":
        return today + timedelta(days=(6 - wd + 7) % 7 or 7)
    if s == "next month":
        year, month = (today.year, today.month + 1) if today.month < 12 else (today.year + 1, 1)
        return date(year, month, 1)
    if s == "next year":
        return date(today.year + 1, 1, 1)
    if s in ("eom", "end of month"):
        return date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    m = _ISO.fullmatch(s) or _COMPACT_ISO.fullmatch(s)
    if m:
        return _real(int(m[1]), int(m[2]), int(m[3]))

    # A weekday is the next one, never today.
    hit = _named(DAYS, s)
    if hit >= 0:
        return today + timedelta(days=(hit - wd + 7) % 7 or 7)

    # A month alone is its 1st day, the next time that month starts.
    month = _named(MONTHS, s)
    if month >= 0:
        year = today.year if month + 1 > today.month else today.year + 1
        return date(year, month + 1, 1)

    day_str = name = year_str = None
    if m := _DM.fullmatch(s):
        day_str, name, year_str = m[1], m[2], m[3]
    elif m := _MD.fullmatch(s):
        name, day_str, year_str = m[1], m[2], m[3]
    if day_str is not None and name is not None:
        mo = _named(MONTHS, name)
        if mo < 0:
            return None
        d = int(day_str)
        if year_str:
            return _real(int(year_str), mo + 1, d)
        this_year = _real(today.year, mo + 1, d)
        if this_year is not None and this_year >= today:
            return this_year
        return _real(today.year + 1, mo + 1, d)

    m = _DAY_ONLY.fullmatch(s)
    if m:
        d = int(m[1])
        for k in range(12):
            total = (today.year * 12 + (today.month - 1)) + k
            yr, mo = divmod(total, 12)
            cand = _real(yr, mo + 1, d)
            if cand is not None and cand >= today:
                return cand
    return None


def _read_every(words: str, anchor: date) -> tuple[dict, date] | None:
    """Parse what follows 'every' into (repeat_rule, start_day)."""
    s = " ".join(words.strip().lower().split())
    # First try mono's full repeat phrase grammar (e.g. 'week on Friday', 'month on the 15th').
    try:
        rule = repeats.parse(f"every {s}", anchor)
        return rule, anchor
    except (repeats.Unknown, repeats.NeedsDay):
        pass

    # Prototype shorthands: 'every 2 weeks', 'every friday', 'every 3 days'.
    m = _EVERY_SIMPLE.fullmatch(s)
    if m:
        n = int(m[1] or 1)
        if n < 1:
            return None
        unit = m[2]
        rule = _rule_for(unit, anchor, n)
        return rule, anchor

    wd = _named(DAYS, s)
    if wd >= 0:
        py_wd = (wd - 1) % 7  # Python weekday: Mon=0..Sun=6
        day = anchor if sunday0(anchor) == wd else read_day(DAYS[wd], anchor) or anchor
        return {"every": "week", "weekday": py_wd}, day
    return None


def _rule_for(unit: str, anchor: date, n: int = 1) -> dict:
    if unit == "day":
        rule: dict = {"every": "day"}
    elif unit == "week":
        rule = {"every": "week", "weekday": anchor.weekday()}
    elif unit == "month":
        rule = {"every": "month", "day": anchor.day}
    else:
        rule = {"every": "year", "month": anchor.month, "day": anchor.day}
    if n > 1:
        rule["n"] = n
    return rule


def read_when(words: str, today: date) -> When | None:
    """What follows '>': a deadline day, repeat rule, 'today', 'maybe', or 'clear'."""
    s = " ".join(words.strip().split())
    if not s:
        return None
    low = s.lower()
    if low in ("maybe", "someday", "?"):
        return When(day=None, maybe=True)
    if low in ("clear", "none", "no date", "-"):
        return When(day=None, clear=True)
    if low in ("today", "tod", "now"):
        return When(day=None, in_today=True)
    m = _EVERY_SPLIT.fullmatch(s)
    if not m:
        day = read_day(s, today)
        return When(day=day) if day is not None else None
    prefix, every_part = m[1].strip(), m[2].strip()
    if prefix:
        anchor = read_day(prefix, today)
        if anchor is None:
            return None
    else:
        anchor = today
    parsed = _read_every(every_part, anchor)
    if parsed is None:
        return None
    rule, start_day = parsed
    if not prefix and rule["every"] == "week" and rule["weekday"] != today.weekday():
        delta = (rule["weekday"] - today.weekday()) % 7
        start_day = today + timedelta(days=delta)
    return When(day=start_day, repeat=rule)


def read_due(value: str, today: date) -> When | None:
    """Read the `p` (deadline) bar: a deadline day (with optional repeat), 'maybe', or 'clear'."""
    s = value.strip()
    if not s:
        return None
    if s.endswith("!"):
        s = s[:-1].strip()
    if s.lower() in ("today", "tod", "now"):
        return When(day=today)
    return read_when(s, today)


def is_tag(word: str) -> str | None:
    """Return the lowercased tag name if `word` is a `#tag`, else None."""
    m = _TAG_START.fullmatch(word)
    return m[1].lower() if m else None


def read_line(line: str, today: date) -> Parsed:
    """Parse one line of task text into text, deadline, repeat, tags, and Today/Maybe choice."""
    words = line.strip().split()
    text_parts: list[str] = []
    tags: list[str] = []
    unread: list[str] = []
    deadline: date | None = None
    repeat_rule: dict | None = None
    in_today = False
    maybe = False

    def is_sign(w: str) -> bool:
        return w[0] in (">", "!", "#")

    i = 0
    while i < len(words):
        w = words[i]
        tag = is_tag(w)
        if tag is not None:
            if tag not in tags:
                tags.append(tag)
            i += 1
            continue

        sign = w[0] if w[0] in (">", "!") else ""
        own = len(w) > 1
        if sign and (own or (i + 1 < len(words) and not is_sign(words[i + 1]))):
            run = [w[1:]] if own else []
            j = i + 1
            while j < len(words) and len(run) < 6 and not is_sign(words[j]):
                run.append(words[j])
                j += 1

            got: When | None = None
            took = 0
            for n in range(len(run), 0, -1):
                candidate = " ".join(run[:n])
                if candidate.endswith("!"):
                    candidate = candidate[:-1]
                if sign == "!":
                    d = read_day(candidate, today)
                    got = When(day=d) if d is not None else None
                else:
                    got = read_when(candidate, today)
                if got is not None:
                    took = n
                    break

            if got is not None:
                if got.in_today:
                    in_today = True
                    maybe = False
                elif got.maybe:
                    maybe = True
                    in_today = False
                elif got.clear:
                    deadline = None
                    repeat_rule = None
                else:
                    deadline = got.day
                    if got.repeat is not None:
                        repeat_rule = got.repeat
                i += took - (1 if own else 0) + 1
                continue

            if sign == ">" and own:
                unread.append(w)

        text_parts.append(w)
        i += 1

    return Parsed(
        text=" ".join(text_parts),
        deadline=deadline,
        repeat=repeat_rule,
        tags=tuple(tags),
        in_today=in_today,
        maybe=maybe,
        unread=tuple(unread),
    )


def write_day(day: date, today: date) -> str:
    """The shortest words that read back as the same day."""
    short = f"{day.day} {MONTHS[day.month - 1][:3]}"
    return short if read_day(short, today) == day else f"{short} {day.year}"


def write_line(
    text: str,
    in_today: bool,
    deadline: date | None,
    repeat_rule: dict | None,
    tags: tuple[str, ...],
    today: date,
) -> str:
    """Format a task as an editable one-line string that reads back to the same task."""
    out = text
    if in_today and (deadline is None or deadline > today):
        out += " >today"
    if deadline is not None:
        day_str = write_day(deadline, today)
        if repeat_rule:
            out += f" >{day_str} {repeats.short_phrase(repeat_rule)}"
        else:
            out += f" >{day_str}"
    if tags:
        out += "".join(f" #{t}" for t in tags)
    return out


def say_date(day: date) -> str:
    return (
        f"{DAYS[sunday0(day)][:3].capitalize()} {day.day} {MONTHS[day.month - 1][:3].capitalize()}"
    )


def say_long(day: date) -> str:
    return f"{DAYS[sunday0(day)].capitalize()} {day.day} {MONTHS[day.month - 1].capitalize()}"


def say_day(day: date, today: date) -> str:
    n = (day - today).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n == -1:
        return "yesterday"
    return f"{say_date(day)} {day.year}" if abs(n) > 300 else say_date(day)


def say_in(day: date, today: date) -> str:
    n = (day - today).days
    a = abs(n)
    if a == 0:
        return "today"
    if a < 14:
        much = f"{a} day{'' if a == 1 else 's'}"
    elif a < 60:
        much = f"{round(a / 7)} weeks"
    else:
        much = f"{round(a / 30)} months"
    return f"in {much}" if n > 0 else f"{much} ago"


def on_day(day: date, today: date) -> str:
    return say_day(day, today) if abs((day - today).days) <= 1 else f"on {say_day(day, today)}"

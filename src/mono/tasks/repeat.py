"""Repeating tasks: the phrases a rule is typed in, a small rule, and the date after a date.

A rule is one of
    {"every": "day"}
    {"every": "week", "weekday": 0}             Monday is 0
    {"every": "month", "day": 31}               in a shorter month, its last day
    {"every": "year", "month": 2, "day": 29}    likewise
"""

import calendar
import re
from datetime import date, timedelta

from mono.core.safe import SafeError

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december")  # fmt: skip
_NTH = r"(?: on the (\d{1,2})(?:st|nd|rd|th))?"
_PHRASE = re.compile(
    rf"every (?:(day)|(week)(?: on ({'|'.join(WEEKDAYS)}))?|(month){_NTH}|(year)"
    rf"|({'|'.join(MONTHS)}){_NTH})"
)


class Unknown(SafeError):
    """The phrase is not one of the shapes."""


class NeedsDay(SafeError):
    """The phrase leaves the day open, and the task has no day to take it from."""


def parse(phrase: str, day: date | None) -> dict:
    """The rule for a phrase. Where the phrase leaves the day open, it comes from `day`."""
    hit = _PHRASE.fullmatch(" ".join(phrase.lower().split()))
    if not hit:
        raise Unknown("that is not a repeat mono knows")
    daily, weekly, weekday, monthly, nth, yearly, month, month_nth = hit.groups()
    number = int(nth or month_nth or 0)
    if (nth or month_nth) and not 1 <= number <= 31:
        raise Unknown("that is not a repeat mono knows")
    if daily:
        return {"every": "day"}
    if weekday:
        return {"every": "week", "weekday": WEEKDAYS.index(weekday)}
    if day is None and not number:
        raise NeedsDay("that repeat needs a day to count from, and the task has none")
    if weekly:
        return {"every": "week", "weekday": day.weekday()}
    if monthly:
        return {"every": "month", "day": number or day.day}
    if yearly:
        return {"every": "year", "month": day.month, "day": day.day}
    return {"every": "year", "month": MONTHS.index(month) + 1, "day": number or day.day}


def phrase(rule: dict) -> str:
    """The rule in words, with its day written out. `parse` reads it back to the same rule."""
    every = rule["every"]
    if every == "day":
        return "every day"
    if every == "week":
        return f"every week on {WEEKDAYS[rule['weekday']].capitalize()}"
    n = rule["day"]
    nth = f"{n}{'th' if 11 <= n <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
    if every == "month":
        return f"every month on the {nth}"
    return f"every {MONTHS[rule['month'] - 1].capitalize()} on the {nth}"


def day_in(year: int, month: int, day: int) -> date:
    """That day of that month, or the month's last day when it is shorter."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_after(rule: dict, after: date) -> date:
    """The first date that matches the rule and is later than `after`."""
    every = rule["every"]
    if every == "day":
        return after + timedelta(days=1)
    if every == "week":
        return after + timedelta(days=(rule["weekday"] - after.weekday() - 1) % 7 + 1)
    if every == "month":
        this = day_in(after.year, after.month, rule["day"])
        if this > after:
            return this
        year, month = (after.year, after.month + 1) if after.month < 12 else (after.year + 1, 1)
        return day_in(year, month, rule["day"])
    this = day_in(after.year, rule["month"], rule["day"])
    return this if this > after else day_in(after.year + 1, rule["month"], rule["day"])

"""The audit log page: every change to a task, newest first, as the change log has it.

The store keeps the log and reads it (`store.history`). This module puts a page of it
into words: the days, the decisions made on each, and for every change what it did to
which task, with what was there before and after.
"""

import json
from dataclasses import dataclass
from datetime import date, datetime

from mono.core import clock
from mono.tasks import repeat as repeats
from mono.tasks import store

FOLD = 12  # a decision that changed more tasks than this is shown folded: an import
DID = {  # a change's kind, in words
    "create": "added",
    "edit": "changed",
    "move": "moved",
    "park": "put in someday",
    "done": "done",
    "drop": "dropped",
    "reopen": "reopened",
    "next": "next one made",
    "undo": "undone",
    "redo": "put back",
}
BY = {  # where a change came from, in words
    "user:web": "in the pages",
    "user:cli": "on the command line",
    "import": "by an import from the notes",
    "rule": "by a repeat rule",
}
NAMES = {  # a task's fields, as a reader would name them
    "text": "text",
    "area": "area",
    "status": "status",
    "do_on": "day",
    "parked": "someday",
    "deadline": "deadline",
    "repeat": "repeat",
    "repeat_phrase": "repeat as written",
    "series": "series",
    "tags": "tags",
    "source": "came from",
    "source_key": "place in the notes",
    "closed_on": "closed on",
}
# What a new task says of itself when the field holds this: nothing worth a line.
PLAIN = {"status": "open", "parked": 0, "tags": "[]", "source": "manual"}
IDS = ("series", "source_key")  # these name a task for mono, and say nothing to a reader


@dataclass(frozen=True)
class Entry:
    """One change to one task."""

    task_id: str
    text: str  # the task's text as it is now
    gone: bool  # the task is void: making it was undone, and it has no page of its own
    did: str
    fields: list[tuple[str, str | None, str]]  # name, before, after; before is None when new


@dataclass(frozen=True)
class Group:
    """What one decision changed: the changes of one undo step, in the order they were made."""

    at: datetime  # as the clock on the wall here showed it
    by: str
    undone: bool  # an undo took this back, and that undo still stands
    entries: list[Entry]


@dataclass(frozen=True)
class Page:
    days: list[tuple[date, list[Group]]]  # newest day first, and in a day the newest decision
    before: int | None  # where this page began, when it is not the end of the log
    earlier: int | None  # where the page before this one in time begins, if there is one


def shown(field: str, value) -> str:
    """A field's value as the page says it."""
    if value is None:
        return "nothing"
    if field == "parked":
        return "yes" if value else "no"
    try:
        if field == "repeat":
            return repeats.phrase(json.loads(value))
        if field == "tags":
            return ", ".join(json.loads(value)) or "none"
        if field == "source":  # a line in the notes, for a task that an import made
            origin = json.loads(value)
            return f"{origin['file']}:{origin['line']}"
    except (ValueError, TypeError, KeyError, AttributeError):
        pass  # a log put back from an export can hold what this mono did not write
    return str(value)[:8] if field == "series" else str(value)


def entry(row) -> Entry:
    after = json.loads(row["after"])
    if row["before"] is None:  # a new task: what it was made with, less what says nothing
        fields = [
            (NAMES.get(field, field), None, shown(field, value))
            for field, value in after.items()
            if field != "text" and value is not None
            if PLAIN.get(field) != value and field not in IDS
        ]
    else:
        before = json.loads(row["before"])
        fields = [
            (NAMES.get(field, field), shown(field, before.get(field)), shown(field, value))
            for field, value in after.items()
        ]
    return Entry(
        task_id=row["task_id"], text=row["text"], gone=row["status"] == "void",
        did=DID.get(row["kind"], row["kind"]), fields=fields,
    )  # fmt: skip


def page(conn, area: str | None = None, before: int | None = None) -> Page:
    """A page of the log, for one area or for all, ending before change number `before`."""
    rows = store.history(conn, area, before)
    together: dict[str, list] = {}
    for row in rows:  # newest first, so the groups come out newest first too
        together.setdefault(row["grp"], []).append(row)
    days: dict[date, list[Group]] = {}
    for found in together.values():
        first = found[-1]  # the decision itself. What a rule made of it comes after
        at = clock.local(datetime.fromisoformat(first["at"]))
        entries = [entry(row) for row in reversed(found)]
        by = BY.get(first["source"], first["source"])
        days.setdefault(at.date(), []).append(Group(at, by, bool(first["undone"]), entries))
    further = rows[-1]["seq"] if rows and store.earlier(conn, rows[-1]["seq"], area) else None
    return Page(list(days.items()), before, further)

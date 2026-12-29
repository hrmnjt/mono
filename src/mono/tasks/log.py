"""The audit log page: every change to a task, newest first, as the change log has it."""

import json
from dataclasses import dataclass
from datetime import date, datetime

from mono.core import clock
from mono.tasks import repeat as repeats
from mono.tasks import store

FOLD = 12  # a decision that changed more tasks than this is shown folded: a bulk import
DID = {
    "create": "added",
    "edit": "changed",
    "move": "moved",
    "stay": "kept for today",
    "park": "put in maybe",
    "drift": "went to maybe",
    "pin": "set as now",
    "unpin": "unpinned",
    "step": "updated steps",
    "done": "done",
    "drop": "dropped",
    "reopen": "reopened",
    "next": "next one made",
    "undo": "undone",
    "redo": "put back",
    "migrate": "upgraded",
}
BY = {
    "user:web": "in the pages",
    "user:cli": "on the command line",
    "import": "by an import",
    "rule": "by a repeat rule",
    "auto": "automatically",
}
NAMES = {
    "num": "number",
    "text": "text",
    "area": "area",
    "status": "status",
    "do_on": "day",
    "parked": "maybe",
    "deadline": "hard date",
    "repeat": "repeat",
    "repeat_phrase": "repeat as written",
    "series": "series",
    "tags": "tags",
    "steps": "steps",
    "touched_on": "touched",
    "pinned": "now",
    "parked_by": "how in maybe",
    "parked_on": "in maybe since",
    "source": "came from",
    "source_key": "place in the notes",
    "closed_on": "closed on",
}
# What a new task says of itself when the field holds this: nothing worth a line.
PLAIN = {
    "status": "open",
    "parked": 0,
    "pinned": 0,
    "tags": "[]",
    "steps": "[]",
    "source": "manual",
}
IDS = ("series", "source_key", "num", "touched_on")


@dataclass(frozen=True)
class Entry:
    """One change to one task."""

    task_id: str
    num: int
    text: str
    gone: bool
    did: str
    fields: list[tuple[str, str | None, str]]


@dataclass(frozen=True)
class Group:
    """What one decision changed, in the order the changes were made."""

    at: datetime
    by: str
    undone: bool
    entries: list[Entry]


@dataclass(frozen=True)
class Page:
    days: list[tuple[date, list[Group]]]
    before: int | None
    earlier: int | None


def shown(field: str, value) -> str:
    """A field's value as the page says it."""
    if value is None:
        return "nothing"
    if field in ("parked", "pinned"):
        return "yes" if value else "no"
    try:
        if field == "repeat":
            return repeats.phrase(json.loads(value))
        if field == "tags":
            tags = json.loads(value)
            return ", ".join(f"#{t}" for t in tags) or "none"
        if field == "steps":
            steps = json.loads(value)
            if not steps:
                return "none"
            done = sum(1 for s in steps if s.get("done"))
            return f"{done}/{len(steps)} done"
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return str(value)[:8] if field == "series" else str(value)


def entry(row) -> Entry:
    after = json.loads(row["after"])
    if row["before"] is None:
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
            if field != "touched_on" or len(after) == 1
        ]
    return Entry(
        task_id=row["task_id"],
        num=int(row["num"]),
        text=row["text"],
        gone=row["status"] == "void",
        did=DID.get(row["kind"], row["kind"]),
        fields=fields,
    )


def page(conn, before: int | None = None) -> Page:
    """A page of the log, ending before change number `before`."""
    rows = store.history(conn, before)
    together: dict[str, list] = {}
    for row in rows:
        together.setdefault(row["grp"], []).append(row)
    days: dict[date, list[Group]] = {}
    for found in together.values():
        first = found[-1]
        at = clock.local(datetime.fromisoformat(first["at"]))
        entries = [entry(row) for row in reversed(found)]
        by = BY.get(first["source"], first["source"])
        days.setdefault(at.date(), []).append(Group(at, by, bool(first["undone"]), entries))
    further = rows[-1]["seq"] if rows and store.earlier(conn, rows[-1]["seq"]) else None
    return Page(list(days.items()), before, further)

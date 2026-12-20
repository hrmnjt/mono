"""`mono demo DIR`: an invented data home and an invented notes folder.

Seeded: the same seed on the same day writes the same notes. Every shape the
importer has to cope with is here, the awkward ones included, and so are the
marker strings the leak tests look for. Nothing in this file comes from
anyone's real notes.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

from mono.core import db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import importer, store

MARK_TEXT = "mzqleaktext"  # in ordinary task text: fine on screen, never in safe output
MARK_LINE = "mzqleakline"  # in lines mono cannot read or must ignore: printed nowhere
MARK_TAG = "mzqleaktag"  # a tag that is not an area
MARK_FILE = "mzqleakfile"  # in the extra file's name, and so in config.toml
MARK_PHRASE = "mzqleakphrase"  # in a repeat phrase mono does not know
MARKERS = (MARK_TEXT, MARK_LINE, MARK_TAG, MARK_FILE, MARK_PHRASE)
EXTRA = f"lists/{MARK_FILE}.md"
DAYS = 200
CLI = "user:cli"

VERBS = ("Renew", "Book", "Call about", "Order", "Return", "Review", "Draft", "Send", "Fix",
         "Plan", "Check", "Update")  # fmt: skip
THINGS = {
    "work": ("the vendor contract", "the quarterly summary", "the budget sheet",
             "the meeting room", "the onboarding guide", "the expense report",
             "the review slides", "the open ticket", "the team offsite", "the release notes"),
    "personal": ("the car registration", "the dentist visit", "the leaking tap",
                 "the printer ink", "the library books", "the gutters", "the birthday card",
                 "the passport", "the bike tyre", "the recycling"),
}  # fmt: skip
CHECKLIST = ("milk", "eggs", "a charger", "a notebook", "an umbrella", "keys", "tickets", "socks")
REPEATS = (  # text, phrase, days between occurrences
    ("Stretch for ten minutes", "every day", 1),
    ("Take out the bins", "every week", 7),
    ("Send the weekly update", "every week on Friday", 7),
    ("Check the smoke alarm", "every month", 30),
    ("Pay the electricity bill", "every month on the 1st", 30),
    ("Renew the domain name", "every year", 365),
    ("Book the boiler service", "every March", 365),
)


def build(target: Path, seed: int, today: date) -> tuple[Path, Path]:
    """Write DIR/home and DIR/notes. DIR is new or empty, and outside every work tree."""
    target = target.expanduser().resolve()
    if homes.in_git_work_tree(target):
        raise SafeError("demo data does not go inside a git work tree; use a temp folder")
    if target.exists() and any(target.iterdir()):
        raise SafeError("that folder is not empty")
    home, notes = target / "home", target / "notes"
    write_notes(notes, random.Random(seed), today)
    homes.create(
        home, importer.SETTINGS.format(folder=json.dumps(str(notes)), extra=json.dumps([EXTRA]))
    )
    with db.session(home) as conn:  # a few tasks made in mono itself, so every page has a row
        day = lambda n: today + timedelta(days=n)  # noqa: E731
        store.add(conn, "Submit the tax return", "personal", CLI, day(10), deadline=day(5))
        store.add(conn, "Prepare the board pack", "work", CLI, day(-3), deadline=day(-1))
        store.act(conn, store.add(conn, "Learn to bake sourdough", "personal", CLI), "park", CLI)
        store.act(conn, store.add(conn, "Confirm the hotel booking", "work", CLI), "done", CLI)
        store.act(conn, store.add(conn, "Alphabetise the spice rack", "personal", CLI), "drop", CLI)
    return home, notes


def write_notes(notes: Path, rng: random.Random, today: date) -> None:
    (notes / "daily").mkdir(parents=True)
    (notes / "lists").mkdir()
    days = [today - timedelta(days=n) for n in range(DAYS - 1, -1, -1)]  # oldest first
    pages = {day: _page(day, rng, today) for day in days}
    for index, lines in _planted(today).items():
        pages[days[index]] += lines
    for day, lines in pages.items():
        ending = "\r\n" if day == days[-3] else "\n"  # one file written on another system
        path = notes / "daily" / f"{day:%Y%m%d}.md"
        path.write_text(ending.join(lines) + ending, encoding="utf-8", newline="")
    (notes / "daily" / "README.md").write_text(
        f"- [ ] In the daily folder but not a daily note {MARK_LINE} #work\n", encoding="utf-8"
    )
    (notes / EXTRA).write_text(
        "# Errands and odd jobs\n\n"
        f"- [ ] Replace the hallway bulb {MARK_TEXT} #personal\n"
        f"- [x] Cancel the old subscription #personal 📅 {today - timedelta(days=20)} "
        f"✅ {today - timedelta(days=18)}\n"
        f"- [ ] Ask about the parking permit #work 📅 {today - timedelta(days=3)}\n"
        "- [ ] Buy stamps\n",
        encoding="utf-8",
    )


def _page(day: date, rng: random.Random, today: date) -> list[str]:
    lines = [f"# {day:%A} {day.day} {day:%B %Y}", "", "Notes for the day.", "", "## Tasks"]
    for _ in range(rng.choice((1, 2, 3, 3, 4, 5))):
        lines += _task(day, rng, today)
    lines += ["", "## Checklist"]
    for _ in range(rng.randint(2, 6)):  # untagged checkboxes: checklists, not tasks
        lines.append(
            f"- [{rng.choice(' x')}] {rng.choice(('Pack', 'Buy'))} {rng.choice(CHECKLIST)}"
        )
    if rng.random() < 0.08:
        example = f"- [ ] An example inside a code block {MARK_LINE} #work 📅 {day}"
        lines += ["", "```markdown", example, "```"]
    return lines


def _task(day: date, rng: random.Random, today: date) -> list[str]:
    area = rng.choice(store.AREAS)
    text = f"{rng.choice(VERBS)} {rng.choice(THINGS[area])}"
    if rng.random() < 0.04:
        text += rng.choice((" from the [[onboarding guide]]",
                            " with [the form](https://example.com/form)"))  # fmt: skip
    tags = f"#{area}" + (" #grooming" if rng.random() < 0.06 else "")
    priority = rng.choice((" ⏫", " 🔼", " 🔽")) if rng.random() < 0.05 else ""
    if rng.random() < 0.1:  # roughly one in ten is open, and a third of those have no day
        due = "" if rng.random() < 1 / 3 else f" 📅 {day + timedelta(days=rng.randint(-2, 9))}"
        line = f"- [ ] {text} {tags}{priority}{due}"
    else:
        done = min(today, day + timedelta(days=rng.randint(0, 4)))
        line = f"- [x] {text} {tags}{priority} 📅 {day} ✅ {done}"
    line += " " if rng.random() < 0.05 else ""
    if rng.random() < 0.04:  # under a plain bullet, or under another checkbox
        return [rng.choice(("- Errands", "- [ ] Get ready for the week")), f"\t{line}"]
    return [line]


def _planted(today: date) -> dict[int, list[str]]:
    """The shapes that must be there whatever the seed. The key counts back from today (-1)."""
    ago = lambda n: today - timedelta(days=n)  # noqa: E731
    soon = today + timedelta(days=3)
    planted = {
        -1: [
            f"- [ ] Draft the {MARK_TEXT} proposal #work 📅 {today}",
            f"- [ ] Review the #work budget draft {MARK_TEXT} 📅 {soon}",  # a tag mid-text
            f"- [ ] Sort out the backlog #work #grooming #{MARK_TAG} ⏫ 📅 {ago(49)}",
            f"- [ ] Send the agenda #work 📅 {today} ^agenda",
            "1. [ ] Read the [[onboarding guide]] and [the form](https://example.com/form) #work",
            "* [ ] Water the balcony plants #recurring 🔁 every week",  # no day anywhere
        ],
        -2: [
            f"- [ ] Collect the parcel {MARK_LINE} #personal 📅 {today.year}-02-30",
            f"- [/] Halfway through the audit {MARK_LINE} #work 📅 {ago(1)}",
            f"- [X] Shouted as done {MARK_LINE} #personal",
            f"- [ ] Move the 📅 {ago(1)} meeting {MARK_LINE} #work",  # a field before more text
            f"- [ ] Decide who owns the shared calendar {MARK_LINE} #work #personal",
            f"- [ ] Rotate the backup drives #recurring 🔁 every fortnight {MARK_PHRASE} 📅 {soon}",
        ],
        -4: [
            "- [ ] Chase the missing invoice #work",  # the same text twice in one file
            "- [ ] Chase the missing invoice #work",
            "- Errands",
            f"\t- [ ] Book the venue #personal 📅 {soon}",
            "- [ ] Tidy the shared drive #work ",  # ends in a space
            f"- [ ] Compare the quotes #personal ⏳ {ago(2)} 📅 {ago(1)}",
        ],
    }
    friday = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    march = date(today.year + (today.month >= 3), 3, 15)
    nexts = (today, today + timedelta(days=2), friday, today + timedelta(days=11), first,
             today + timedelta(days=200), march)  # fmt: skip
    for n, ((text, phrase, every), due) in enumerate(zip(REPEATS, nexts, strict=True)):
        last = due - timedelta(days=every)
        planted[-6 - n] = [  # a finished occurrence and its open successor, same text
            f"- [ ] {text} #recurring 🔁 {phrase} 📅 {due}",
            f"- [x] {text} #recurring 🔁 {phrase} 📅 {last} ✅ {last}",
        ]
    return planted

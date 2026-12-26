"""`mono demo DIR`: an invented data home, notes folder and calendar.

Seeded: the same seed on the same day writes the same notes. Every shape the
importer and the calendar reader have to cope with is here, the awkward ones
included, and so are the marker strings the leak tests look for. Nothing in
this file comes from anyone's real notes or calendar.

`mono dev` keeps one of these in a temp folder of its own, imported and ready
to serve: see `scratch` and `ready`.
"""

import hashlib
import json
import os
import random
import shutil
import stat
import tempfile
from datetime import date, timedelta
from pathlib import Path

from mono.calendar import events
from mono.core import db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import importer, store
from mono.web import app as web

MARK_TEXT = "mzqleaktext"  # in ordinary task text: fine on screen, never in safe output
MARK_LINE = "mzqleakline"  # in lines mono cannot read or must ignore: printed nowhere
MARK_TAG = "mzqleaktag"  # a tag that is not an area
MARK_FILE = "mzqleakfile"  # in the extra file's name, and so in config.toml
MARK_PHRASE = "mzqleakphrase"  # in a repeat phrase mono does not know
MARKERS = (MARK_TEXT, MARK_LINE, MARK_TAG, MARK_FILE, MARK_PHRASE)
EXTRA = f"lists/{MARK_FILE}.md"
CALENDAR = "calendar"  # the folder of .ics files, beside the notes
DAYS = 200
SEED = 1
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
    ("Renew the travel card", "every year", 365),
    ("Book the boiler service", "every March", 365),
)


def build(target: Path, seed: int, today: date) -> tuple[Path, Path]:
    """Write DIR/home, DIR/notes and DIR/calendar. DIR is new or empty, outside every work tree."""
    target = target.expanduser().resolve()
    if homes.in_git_work_tree(target):
        raise SafeError("demo data does not go inside a git work tree; use a temp folder")
    if target.exists() and any(target.iterdir()):
        raise SafeError("that folder is not empty")
    home, notes = target / "home", target / "notes"
    write_notes(notes, random.Random(seed), today)
    write_calendar(target / CALENDAR, today)
    homes.create(
        home,
        importer.SETTINGS.format(folder=json.dumps(str(notes)), extra=json.dumps([EXTRA]))
        + events.SETTINGS.format(folder=json.dumps(str(target / CALENDAR)))
        + web.SETTINGS.format(host='""'),
    )
    with db.session(home) as conn:  # a few tasks made in mono itself, so every page has a row
        day = lambda n: today + timedelta(days=n)  # noqa: E731
        store.add(conn, "Submit the tax return", "personal", CLI, day(10), deadline=day(5))
        store.add(conn, "Prepare the board pack", "work", CLI, day(-3), deadline=day(-1))
        store.act(conn, store.add(conn, "Learn to bake sourdough", "personal", CLI), "park", CLI)
        store.act(conn, store.add(conn, "Confirm the hotel booking", "work", CLI), "done", CLI)
        store.act(conn, store.add(conn, "Alphabetise the spice rack", "personal", CLI), "drop", CLI)
    return home, notes


def scratch() -> Path:
    """The temp folder `mono dev` keeps its invented data in: one for each copy of this code.

    Two checkouts get two folders, so a branch that changes the store never opens the
    store that another branch wrote.
    """
    code = hashlib.sha256(str(Path(__file__).resolve().parent).encode()).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"mono-dev-{os.getuid()}-{code}"


def ready(folder: Path, seed: int, today: date, reset: bool = False) -> Path:
    """The invented data home in `folder`, built and imported when it is not there yet.

    A temp folder has a name anyone on the machine could have taken first. What is
    already there is used, or removed for `reset`, only when it is a real folder of
    this user's. A build that stops part-way leaves nothing behind.
    """
    home = folder / "home"
    if os.path.lexists(folder):
        found = folder.lstat()
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            raise SafeError(
                "the temp folder for invented data is not a folder of yours, so mono leaves "
                "it alone; move it out of the way"
            )
        if reset:
            shutil.rmtree(folder)
    if not folder.exists():
        try:
            build(folder, seed, today)
            with db.session(home) as conn:
                importer.apply(conn, importer.plan(conn, importer.settings(home)))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return home
    try:
        with db.session(homes.require(home)):
            pass
    except Exception as exc:
        raise SafeError(
            "the invented data that is there cannot be opened by this mono; "
            "`mono dev --reset` builds it again"
        ) from exc
    return home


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
    tags = f"#{area}" + (" #cleaning" if rng.random() < 0.06 else "")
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
            f"- [ ] Sort out the backlog #work #cleaning #{MARK_TAG} ⏫ 📅 {ago(49)}",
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


def write_calendar(folder: Path, today: date) -> None:
    """Invented .ics files: every shape the calendar reader meets, and some it cannot read."""
    day = lambda n=0: f"{today + timedelta(days=n):%Y%m%d}"  # noqa: E731
    weekday = events.WEEKDAYS[today.weekday()]
    lisbon = "TZID=Europe/Lisbon"
    work = [  # uid, title, then the lines that say when
        ("standup", "Standup", f"DTSTART:{day(-70)}T091500", f"DTEND:{day(-70)}T093000",
         "RRULE:FREQ=DAILY", f"EXDATE:{day(1)}T091500", "LOCATION:Room 4\\, second floor",
         "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{MARK_LINE}", "TRIGGER:-PT10M",
         "END:VALARM"),
        ("standup", f"Standup\\, moved to the afternoon {MARK_TEXT}",
         f"RECURRENCE-ID:{day()}T091500", f"DTSTART:{day()}T150000", "DURATION:PT15M"),
        ("planning", "Weekly plan\r\n ning", f"DTSTART;{lisbon}:{day(-28)}T100000",
         f"DTEND;{lisbon}:{day(-28)}T110000", f"RRULE:FREQ=WEEKLY;BYDAY={weekday}"),
        ("close", "Quarter close", f"DTSTART;VALUE=DATE:{day()}"),
        ("offsite", "Team offsite", f"DTSTART;VALUE=DATE:{day(-1)}", f"DTEND;VALUE=DATE:{day(2)}"),
        ("supplier", "Supplier call", f"DTSTART:{day()}T130000Z", f"DTEND:{day()}T134500Z"),
        ("review", "Cancelled review", f"DTSTART:{day()}T160000", "STATUS:CANCELLED"),
        ("course", "A course that has finished", f"DTSTART:{day(-21)}T180000",
         "RRULE:FREQ=WEEKLY;COUNT=3"),
        ("payday", "Last working day of the month", f"DTSTART;VALUE=DATE:{day(-400)}",
         "RRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1"),
        ("hourly", "Check the build", f"DTSTART:{day(-3)}T080000", "RRULE:FREQ=HOURLY;BYHOUR=8,14"),
        ("unreadable", f"A day mono cannot read {MARK_LINE}", f"DTSTART:{MARK_LINE}"),
        ("zone", "Call in a zone this machine does not know",
         f"DTSTART;TZID=Custom {MARK_LINE} Time:{day()}T140000", "DURATION:PT30M"),
    ]  # fmt: skip
    personal = [
        ("train", "Night train", f"DTSTART:{day(-1)}T223000", f"DTEND:{day()}T061000"),
        ("dinner", "Dinner with the neighbours", f"DTSTART:{day(1)}T190000",
         f"DTEND:{day(1)}T210000"),
        ("birthday", "Aunt Marguerite's birthday", f"DTSTART;VALUE=DATE:{day(-1461)}",
         "RRULE:FREQ=YEARLY;INTERVAL=4"),
        ("bins", "Put the bins out", f"DTSTART:{day(-14)}T070000", "DURATION:PT10M",
         "RRULE:FREQ=WEEKLY;INTERVAL=2"),
    ]  # fmt: skip
    zones = [
        "BEGIN:VTIMEZONE", "TZID:Europe/Lisbon", "BEGIN:STANDARD", "DTSTART:19701025T020000",
        "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0000",
        "END:STANDARD", "END:VTIMEZONE",
    ]  # fmt: skip
    folder.mkdir(parents=True)
    for name, listed in (("work", work), (MARK_FILE, personal)):
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//mono//demo//EN", *zones]
        for uid, title, *when in listed:
            lines += ["BEGIN:VEVENT", f"UID:{uid}@demo.invalid", f"SUMMARY:{title}", *when]
            lines.append("END:VEVENT")
        text = "\r\n".join([*lines, "END:VCALENDAR", ""])
        (folder / f"{name}.ics").write_text(text, encoding="utf-8", newline="")
    (folder / "damaged.ics").write_bytes(b"BEGIN:VCALENDAR\r\n\xff\xfe not text\r\n")
    (folder / "not-a-calendar.txt").write_text(f"SUMMARY:{MARK_LINE}\n", encoding="utf-8")

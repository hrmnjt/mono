"""`mono demo DIR`: an invented data home, notes folder and calendar.

Seeded: the same seed on the same day writes the same notes. Every shape the
importer and the calendar reader have to cope with is here, the awkward ones
included, and so are the marker strings the leak tests look for. Nothing in
this file comes from anyone's real notes or calendar.

The shapes that must be there whatever the seed are the cases in `CASES`. To
add one, write a function that takes a `Demo` and plants what it needs, with
`note` for lines in a daily note and `task` for a task made in mono itself.
Say in its docstring what the shape is, and add it to the end of `CASES`. A
test builds and imports every case by name.

That is also how a bug seen on real data is worked on. Nobody sends their
data: `mono report` shows the shape of it, as counts and masked samples. A
case with that shape, in invented words, makes the bug happen here, and it
stays as the test that the bug is gone.

The development tool keeps one of these in a temp folder of its own, imported
and ready to serve: see `scratch` and `ready`.
"""

import hashlib
import json
import os
import random
import shutil
import stat
import tempfile
from collections.abc import Callable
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


class Demo:
    """What a case plants into: the daily notes, and the tasks made in mono itself."""

    def __init__(self, today: date) -> None:
        self.today = today
        self.notes: dict[int, list[str]] = {}  # by how many days ago the daily note is for
        self.tasks: list[tuple[str, str, date | None, date | None, str | None]] = []

    def day(self, ahead: int = 0) -> date:
        """The day that many days from today. A negative number is that many days ago."""
        return self.today + timedelta(days=ahead)

    def note(self, ago: int, *lines: str) -> None:
        """Lines at the end of the daily note of that many days ago. 0 is today's."""
        if not 0 <= ago < DAYS:
            raise SafeError("a case names a daily note that the demo does not write")
        self.notes.setdefault(ago, []).extend(lines)

    def task(self, text: str, area: str, on: date | None = None, deadline: date | None = None,
             then: str | None = None) -> None:  # fmt: skip
        """A task added in mono itself, for today unless `on` says otherwise.

        `then` is one decision taken on it afterwards: park, done or drop.
        """
        self.tasks.append((text, area, on, deadline, then))


# --- the cases: in the notes ------------------------------------------------------------


def ordinary_for_today(demo: Demo) -> None:
    """An open task for today, with nothing unusual about it."""
    demo.note(0, f"- [ ] Draft the {MARK_TEXT} proposal #work 📅 {demo.today}")


def tag_in_the_middle(demo: Demo) -> None:
    """The area tag comes before the end of the text."""
    demo.note(0, f"- [ ] Review the #work budget draft {MARK_TEXT} 📅 {demo.day(3)}")


def more_tags_a_priority_and_long_overdue(demo: Demo) -> None:
    """Two tags that are not areas, a priority mark, and a day seven weeks back."""
    demo.note(0, f"- [ ] Sort out the backlog #work #cleaning #{MARK_TAG} ⏫ 📅 {demo.day(-49)}")


def block_reference(demo: Demo) -> None:
    """The line ends in a block reference, which is not part of the text."""
    demo.note(0, f"- [ ] Send the agenda #work 📅 {demo.today} ^agenda")


def numbered_with_links(demo: Demo) -> None:
    """A numbered item, with a wiki link and a web link in its text."""
    demo.note(
        0, "1. [ ] Read the [[onboarding guide]] and [the form](https://example.com/form) #work"
    )


def repeat_with_no_day(demo: Demo) -> None:
    """A star for a bullet, and a repeat rule with no day anywhere to start from."""
    demo.note(0, "* [ ] Water the balcony plants #recurring 🔁 every week")


def day_that_does_not_exist(demo: Demo) -> None:
    """The day is the 30th of February."""
    demo.note(1, f"- [ ] Collect the parcel {MARK_LINE} #personal 📅 {demo.today.year}-02-30")


def half_done_box(demo: Demo) -> None:
    """A checkbox that is neither open nor done."""
    demo.note(1, f"- [/] Halfway through the audit {MARK_LINE} #work 📅 {demo.day(-1)}")


def done_with_a_capital(demo: Demo) -> None:
    """Done, written with a capital X and no day it was done on."""
    demo.note(1, f"- [X] Shouted as done {MARK_LINE} #personal")


def field_before_more_text(demo: Demo) -> None:
    """The day is in the middle of the text."""
    demo.note(1, f"- [ ] Move the 📅 {demo.day(-1)} meeting {MARK_LINE} #work")


def both_areas(demo: Demo) -> None:
    """Tagged with both areas, so it belongs to neither."""
    demo.note(1, f"- [ ] Decide who owns the shared calendar {MARK_LINE} #work #personal")


def repeat_phrase_mono_does_not_know(demo: Demo) -> None:
    """A repeat written in words mono has no rule for."""
    demo.note(
        1,
        "- [ ] Rotate the backup drives #recurring 🔁 every fortnight "
        f"{MARK_PHRASE} 📅 {demo.day(3)}",
    )


def same_text_twice(demo: Demo) -> None:
    """Two lines in one file that say the same."""
    demo.note(3, "- [ ] Chase the missing invoice #work", "- [ ] Chase the missing invoice #work")


def under_a_plain_bullet(demo: Demo) -> None:
    """Indented with a tab, under a bullet that is not a task."""
    demo.note(3, "- Errands", f"\t- [ ] Book the venue #personal 📅 {demo.day(3)}")


def ends_in_a_space(demo: Demo) -> None:
    """The line ends in a space."""
    demo.note(3, "- [ ] Tidy the shared drive #work ")


def scheduled_and_due(demo: Demo) -> None:
    """A day to start on as well as the day it is for."""
    demo.note(3, f"- [ ] Compare the quotes #personal ⏳ {demo.day(-2)} 📅 {demo.day(-1)}")


def repeats_with_a_finished_occurrence(demo: Demo) -> None:
    """Each rule mono knows: an occurrence that was finished, and the open one after it."""
    today = demo.today
    friday = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    march = date(today.year + (today.month >= 3), 3, 15)
    nexts = (today, demo.day(2), friday, demo.day(11), first, demo.day(200), march)
    for n, ((text, phrase, every), due) in enumerate(zip(REPEATS, nexts, strict=True)):
        last = due - timedelta(days=every)
        demo.note(
            5 + n,  # the two have the same text
            f"- [ ] {text} #recurring 🔁 {phrase} 📅 {due}",
            f"- [x] {text} #recurring 🔁 {phrase} 📅 {last} ✅ {last}",
        )


# --- the cases: made in mono itself, so every page has a row ----------------------------


def deadline_before_its_day(demo: Demo) -> None:
    """For a day ahead, with a deadline that comes sooner."""
    demo.task("Submit the tax return", "personal", demo.day(10), deadline=demo.day(5))


def deadline_that_has_passed(demo: Demo) -> None:
    """Overdue, and its deadline has passed as well."""
    demo.task("Prepare the board pack", "work", demo.day(-3), deadline=demo.day(-1))


def parked(demo: Demo) -> None:
    """Put in someday."""
    demo.task("Learn to bake sourdough", "personal", then="park")


def done_today(demo: Demo) -> None:
    """Closed as done today, so Recently closed has a row."""
    demo.task("Confirm the hotel booking", "work", then="done")


def dropped_today(demo: Demo) -> None:
    """Closed as dropped today."""
    demo.task("Alphabetise the spice rack", "personal", then="drop")


# Every shape that must be there whatever the seed. A new case goes at the end.
CASES: tuple[Callable[[Demo], None], ...] = (
    ordinary_for_today,
    tag_in_the_middle,
    more_tags_a_priority_and_long_overdue,
    block_reference,
    numbered_with_links,
    repeat_with_no_day,
    day_that_does_not_exist,
    half_done_box,
    done_with_a_capital,
    field_before_more_text,
    both_areas,
    repeat_phrase_mono_does_not_know,
    same_text_twice,
    under_a_plain_bullet,
    ends_in_a_space,
    scheduled_and_due,
    repeats_with_a_finished_occurrence,
    deadline_before_its_day,
    deadline_that_has_passed,
    parked,
    done_today,
    dropped_today,
)


def build(
    target: Path, seed: int, today: date, cases: tuple[Callable[[Demo], None], ...] = CASES
) -> tuple[Path, Path]:
    """Write DIR/home, DIR/notes and DIR/calendar. DIR is new or empty, outside every work tree."""
    target = target.expanduser().resolve()
    if homes.in_git_work_tree(target):
        raise SafeError("demo data does not go inside a git work tree; use a temp folder")
    if target.exists() and any(target.iterdir()):
        raise SafeError("that folder is not empty")
    home, notes = target / "home", target / "notes"
    demo = Demo(today)
    for case in cases:
        case(demo)
    write_notes(notes, random.Random(seed), today, demo.notes)
    write_calendar(target / CALENDAR, today)
    homes.create(
        home,
        importer.SETTINGS.format(folder=json.dumps(str(notes)), extra=json.dumps([EXTRA]))
        + events.SETTINGS.format(folder=json.dumps(str(target / CALENDAR)))
        + web.SETTINGS.format(host='""'),
    )
    with db.session(home) as conn:
        for text, area, on, deadline, then in demo.tasks:
            made = store.add(conn, text, area, CLI, on, deadline=deadline)
            if then:
                store.act(conn, made, then, CLI)
    return home, notes


def scratch() -> Path:
    """The temp folder the development tool keeps its invented data in: one for each checkout.

    Two checkouts get two folders, so a branch that changes the store never opens the
    store that another branch wrote.
    """
    code = hashlib.sha256(str(Path(__file__).resolve().parent).encode()).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"mono-dev-{os.getuid()}-{code}"


def ready(folder: Path, seed: int, today: date, reset: bool = False) -> tuple[Path, str]:
    """The invented data home in `folder`, and what it took to have it there.

    That is "kept" when it was there already, "built" when it was not, or when `reset`
    asked for a new one, and "rebuilt" when what was there could not be opened by this
    code. The data is invented, so it is not repaired: it is built again from nothing.

    A temp folder has a name anyone on the machine could have taken first. What is
    already there is used or removed only when it is a real folder of this user's. A
    build that stops part-way leaves nothing behind.
    """
    home, did = folder / "home", "built"
    if os.path.lexists(folder):
        found = folder.lstat()
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            raise SafeError(
                "the temp folder for invented data is not a folder of yours, so mono leaves "
                "it alone; move it out of the way"
            )
        if not reset:
            try:
                with db.session(homes.require(home)):
                    return home, "kept"
            except Exception:  # written by other code, or not whole: invented, so not mended
                did = "rebuilt"
        shutil.rmtree(folder)
    try:
        build(folder, seed, today)
        with db.session(home) as conn:
            importer.apply(conn, importer.plan(conn, importer.settings(home)))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return home, did


def write_notes(
    notes: Path, rng: random.Random, today: date, planted: dict[int, list[str]]
) -> None:
    """A daily note for each of the last DAYS days, with what the cases planted at its end."""
    (notes / "daily").mkdir(parents=True)
    (notes / "lists").mkdir()
    days = [today - timedelta(days=n) for n in range(DAYS - 1, -1, -1)]  # oldest first
    pages = {day: _page(day, rng, today) for day in days}
    for ago, lines in planted.items():
        pages[today - timedelta(days=ago)] += lines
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

"""`mono demo DIR`: an invented data home.

Seeded: the same seed on the same day makes the same tasks. Nothing in this file
comes from anyone's real tasks.

Two kinds of task are in it. The backlog is what a bulk import would bring: open
tasks left over from the last months, written into the store as one decision. The
rest are added one at a time, the way the pages and the command line add them.

The shapes that must be there whatever the seed are the cases in `CASES`. To add
one, write a function that takes a `Demo` and plants what it needs, with `brought`
for a task in the backlog and `task` for one made in mono itself. Say in its
docstring what the shape is, and add it to the end of `CASES`. A test builds every
case by name.

That is also how a bug seen on real data is worked on. Nobody sends their data:
`mono report` shows the shape of it, as counts. A case with that shape, in
invented words, makes the bug happen here, and it stays as the test that the bug
is gone.

The development tool keeps one of these in a temp folder of its own: see
`scratch` and `ready`.
"""

import hashlib
import os
import random
import shutil
import stat
import tempfile
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from mono.core import db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import store
from mono.web import app as web

MARK_TEXT = "mzqleaktext"  # in ordinary task text: fine on screen, never in safe output
MARK_TAG = "mzqleaktag"  # a tag: on the pages, and never printed by a command
MARKERS = (MARK_TEXT, MARK_TAG)
DAYS = 200  # how far back the backlog goes
SEED = 1
CLI = "user:cli"
IMPORT = "import"  # what the store calls many tasks that came in at once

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
LINKS = (" from the [[onboarding guide]]", " with [the form](https://example.com/form)")
REPEATS = (  # text, area, the rule as it is typed
    ("Stretch for ten minutes", "personal", "every day"),
    ("Take out the bins", "personal", "every week"),
    ("Send the weekly update", "work", "every week on Friday"),
    ("Check the smoke alarm", "personal", "every month"),
    ("Pay the electricity bill", "personal", "every month on the 1st"),
    ("Renew the travel card", "personal", "every year"),
    ("Book the boiler service", "personal", "every March"),
)


class Demo:
    """What a case plants into: the backlog, and the tasks made in mono itself."""

    def __init__(self, today: date) -> None:
        self.today = today
        self.backlog: list[dict] = []  # the fields of each task
        self.tasks: list[tuple] = []

    def day(self, ahead: int = 0) -> date:
        """The day that many days from today. A negative number is that many days ago."""
        return self.today + timedelta(days=ahead)

    def brought(self, text: str, area: str, on: date | None = None, tags: tuple = ()) -> None:
        """A task in the backlog. With no `on` it has no day at all."""
        self.backlog.append(store.fields(text, area, do_on=on, tags=list(tags), source=IMPORT))

    def task(self, text: str, area: str, on: date | None = None, deadline: date | None = None,
             repeat: str | None = None, then: str | None = None) -> None:  # fmt: skip
        """A task added in mono itself, for today unless `on` says otherwise.

        `repeat` is a rule in words, as it is typed on the edit page. `then` is one
        decision taken on the task afterwards: park, done or drop.
        """
        self.tasks.append((text, area, on, deadline, repeat, then))


# --- the cases: in the backlog ----------------------------------------------------------


def ordinary_for_today(demo: Demo) -> None:
    """An open task for today, with nothing unusual about it."""
    demo.brought(f"Draft the {MARK_TEXT} proposal", "work", demo.today)


def tags_and_long_overdue(demo: Demo) -> None:
    """Two tags, and a day seven weeks back."""
    demo.brought("Sort out the backlog", "work", demo.day(-49), tags=("cleaning", MARK_TAG))


def links_and_no_day(demo: Demo) -> None:
    """A wiki link and a web link in its text, and no day."""
    demo.brought("Read the [[onboarding guide]] and [the form](https://example.com/form)", "work")


def same_text_twice(demo: Demo) -> None:
    """Two tasks that say the same."""
    demo.brought("Chase the missing invoice", "work")
    demo.brought("Chase the missing invoice", "work")


def a_few_days_ahead(demo: Demo) -> None:
    """For a day later this week."""
    demo.brought("Book the venue", "personal", demo.day(3))


# --- the cases: made in mono itself, so every page has a row ----------------------------


def a_handful_for_today(demo: Demo) -> None:
    """Enough for today, in both areas, for the Today page to be worth looking at."""
    demo.task("Send the agenda", "work")
    demo.task("Reply to the landlord", "personal")
    demo.task("Review the budget draft", "work")
    demo.task("Pick up the dry cleaning", "personal")


def repeats_with_a_finished_occurrence(demo: Demo) -> None:
    """Each rule mono knows: an occurrence that was finished, and the open one after it."""
    for text, area, rule in REPEATS:
        demo.task(text, area, demo.day(-1), repeat=rule, then="done")


def repeats_and_is_for_today(demo: Demo) -> None:
    """A repeating task that is open today."""
    demo.task("Water the balcony plants", "personal", repeat="every week")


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
    tags_and_long_overdue,
    links_and_no_day,
    same_text_twice,
    a_few_days_ahead,
    a_handful_for_today,
    repeats_with_a_finished_occurrence,
    repeats_and_is_for_today,
    deadline_before_its_day,
    deadline_that_has_passed,
    parked,
    done_today,
    dropped_today,
)


def backlog(rng: random.Random, today: date) -> list[dict]:
    """Open tasks left from the last DAYS days, oldest first. One in three has no day."""
    found = []
    for ago in range(DAYS - 1, -1, -1):
        if rng.random() < 0.3:
            area = rng.choice(store.AREAS)
            text = f"{rng.choice(VERBS)} {rng.choice(THINGS[area])}"
            text += rng.choice(LINKS) if rng.random() < 0.1 else ""
            tags = ["cleaning"] if rng.random() < 0.1 else []
            on = today - timedelta(days=ago) + timedelta(days=rng.randint(-2, 9))
            on = None if rng.random() < 1 / 3 else on
            found.append(store.fields(text, area, do_on=on, tags=tags, source=IMPORT))
    return found


def build(
    target: Path, seed: int, today: date, cases: tuple[Callable[[Demo], None], ...] = CASES
) -> Path:
    """Make DIR an invented data home. DIR is new or empty, outside every work tree."""
    home = target.expanduser().resolve()
    if homes.in_git_work_tree(home):
        raise SafeError("demo data does not go inside a git work tree; use a temp folder")
    if home.exists() and any(home.iterdir()):
        raise SafeError("that folder is not empty")
    demo = Demo(today)
    for case in cases:
        case(demo)
    homes.create(home, web.SETTINGS.format(host='""'))
    with db.session(home) as conn:
        # The backlog comes in as one decision, so one undo takes all of it back.
        brought = backlog(random.Random(seed), today) + demo.backlog
        store.write(conn, [(store.new_id(), "create", new) for new in brought], IMPORT)
        for text, area, on, deadline, repeat, then in demo.tasks:
            made = store.add(conn, text, area, CLI, on, deadline=deadline)
            if repeat:
                store.edit(conn, made, CLI, text=text, area=area, deadline=deadline, repeat=repeat)
            if then:
                store.act(conn, made, then, CLI)
    return home


def scratch() -> Path:
    """The temp folder the development tool keeps its invented data in: one for each checkout.

    Two checkouts get two folders, so a branch that changes the store never opens the
    store that another branch wrote.
    """
    code = hashlib.sha256(str(Path(__file__).resolve().parent).encode()).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"mono-dev-{os.getuid()}-{code}"


def ready(folder: Path, seed: int, today: date, reset: bool = False) -> tuple[Path, str]:
    """`folder` as an invented data home, and what it took to have it there.

    That is "kept" when it was there already, "built" when it was not, or when `reset`
    asked for a new one, and "rebuilt" when what was there could not be opened by this
    code. The data is invented, so it is not repaired: it is built again from nothing.

    A temp folder has a name anyone on the machine could have taken first. What is
    already there is used or removed only when it is a real folder of this user's. A
    build that stops part-way leaves nothing behind.
    """
    did = "built"
    if os.path.lexists(folder):
        found = folder.lstat()
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            raise SafeError(
                "the temp folder for invented data is not a folder of yours, so mono leaves "
                "it alone; move it out of the way"
            )
        if not reset:
            try:
                with db.session(homes.require(folder)):
                    return folder, "kept"
            except Exception:  # written by other code, or not whole: invented, so not mended
                did = "rebuilt"
        shutil.rmtree(folder)
    try:
        build(folder, seed, today)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder, did

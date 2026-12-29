"""`mono demo DIR`: an invented data home for the one-page, three-places app.

Seeded: the same seed on the same day makes the same tasks. Nothing in this file
comes from anyone's real tasks.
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

from mono.core import clock, db
from mono.core import home as homes
from mono.core.safe import SafeError
from mono.tasks import repeat as repeats
from mono.tasks import store
from mono.web import app as web

MARK_TEXT = "mzqleaktext"
MARK_TAG = "mzqleaktag"
MARK_STEP = "mzqleakstep"
MARKERS = (MARK_TEXT, MARK_TAG, MARK_STEP)
SEED = 1
CLI = "user:cli"
IMPORT = "import"

VERBS = (
    "Renew",
    "Book",
    "Call about",
    "Order",
    "Return",
    "Review",
    "Draft",
    "Send",
    "Fix",
    "Plan",
    "Check",
    "Update",
)
THINGS = (
    ("the vendor contract", ("work",)),
    ("the quarterly summary", ("work",)),
    ("the budget sheet", ("work", "money")),
    ("the meeting room", ("work",)),
    ("the onboarding guide", ("work",)),
    ("the expense report", ("work", "money")),
    ("the review slides", ("work",)),
    ("the open ticket", ("work",)),
    ("the car registration", ("personal",)),
    ("the dentist visit", ("personal",)),
    ("the leaking tap", ("personal",)),
    ("the printer ink", ("personal",)),
    ("the library books", ("personal",)),
    ("the gutters", ("personal",)),
    ("the birthday card", ("personal",)),
    ("the passport", ("personal",)),
)
REPEATS = (
    ("Stretch for ten minutes", ("personal",), "every day"),
    ("Take out the bins", ("personal",), "every week"),
    ("Send the weekly update", ("work",), "every week on Friday"),
    ("Check the smoke alarm", ("personal",), "every month"),
    ("Pay the electricity bill", ("personal", "money"), "every month on the 1st"),
    ("Renew the travel card", ("personal",), "every year"),
    ("Book the boiler service", ("personal",), "every March"),
)


def _steps(*items: str) -> list[dict]:
    out = []
    for raw in items:
        done = raw.startswith("+ ")
        text = raw[2:] if done else raw
        out.append({"id": store.new_step_id(), "text": text, "done": done})
    return out


class Demo:
    """What a case plants into: the bulk-imported backlog and individual tasks."""

    def __init__(self, today: date) -> None:
        self.today = today
        self.backlog: list[dict] = []
        self.tasks: list[dict] = []

    def day(self, ahead: int = 0) -> date:
        return self.today + timedelta(days=ahead)

    def brought(
        self,
        text: str,
        tags: tuple[str, ...] = (),
        on: date | None = None,
        parked: bool = True,
        parked_by: str | None = "itself",
        parked_on: date | None = None,
    ) -> None:
        """A task in the bulk-imported backlog. Defaults calmly to Maybe."""
        extra: dict = {
            "do_on": None if parked else on,
            "parked": parked,
            "tags": list(tags),
            "source": IMPORT,
            "touched_on": on or self.day(-10),
        }
        if parked:
            extra["parked_by"] = parked_by
            extra["parked_on"] = parked_on or self.day(-10)
        self.backlog.append(store.fields(text, **extra))

    def task(
        self,
        text: str,
        tags: tuple[str, ...] = (),
        on: date | None = None,
        *,
        deadline: date | None = None,
        repeat: str | None = None,
        steps: tuple[str, ...] = (),
        touched: date | None = None,
        pinned: bool = False,
        parked: bool = False,
        parked_by: str | None = None,
        parked_on: date | None = None,
        done_on: date | None = None,
        then: str | None = None,
    ) -> None:
        self.tasks.append(
            {
                "text": text,
                "tags": tags,
                "on": on,
                "deadline": deadline,
                "repeat": repeat,
                "steps": steps,
                "touched": touched,
                "pinned": pinned,
                "parked": parked,
                "parked_by": parked_by,
                "parked_on": parked_on,
                "done_on": done_on,
                "then": then,
            }
        )


# --- the cases: every shape the pages have to cope with ------------------------------


def pinned_now_with_steps(demo: Demo) -> None:
    """The pinned 'Now' task at the top of Today with ticked and unticked steps."""
    demo.task(
        f"Write the Q1 plan for the {MARK_TEXT} team",
        ("work",),
        demo.today,
        pinned=True,
        steps=(
            "+ Pull last quarter’s numbers",
            f"+ List what slipped ({MARK_STEP})",
            "Draft the three bets",
            "Cost each bet in weeks",
            "Send it to Odile for a read",
        ),
    )


def aged_and_leaving_for_maybe(demo: Demo) -> None:
    """Passed over for 6 days (leaving tomorrow), 5 days, and 3 days."""
    demo.task("Book the dentist", ("personal",), demo.day(-6), touched=demo.day(-6))
    demo.task(
        "Send the signed lease back to the agency",
        ("personal",),
        demo.day(-5),
        touched=demo.day(-5),
    )
    demo.task(
        "Read Imogen’s draft of the onboarding guide",
        ("work",),
        demo.day(-3),
        touched=demo.day(-3),
    )


def hard_dates_near_and_passed(demo: Demo) -> None:
    """A near hard date that rises in Today, an upcoming one, and one that passed."""
    demo.task(
        "Cancel the gym trial before it bills",
        ("personal", "money"),
        demo.day(-4),
        deadline=demo.day(2),
        touched=demo.day(-4),
    )
    demo.task(
        "Prepare the board pack",
        ("work",),
        demo.day(-2),
        deadline=demo.day(-1),
        touched=demo.day(-2),
    )
    demo.task(
        "Claim the conference tickets on expenses",
        ("work", "money"),
        demo.day(2),
        deadline=demo.day(3),
    )
    demo.task("Renew the car insurance", ("personal", "money"), demo.day(3), deadline=demo.day(3))
    demo.task(
        "Pay the quarterly tax estimate", ("personal", "money"), demo.day(7), deadline=demo.day(7)
    )


def came_up_today_and_steps(demo: Demo) -> None:
    """A task whose scheduled day arrived today, and one with collapsible steps."""
    demo.task(
        "Water the balcony plants",
        ("personal",),
        demo.today,
        repeat="every week",
        touched=demo.day(-7),
    )
    demo.task(
        "Fix the checkout test that fails one run in ten",
        ("work",),
        demo.today,
        steps=("Make it fail on my machine", "Find the commit that started it"),
    )


def later_this_week_and_beyond(demo: Demo) -> None:
    """Tasks for later this week and tasks dated past this week (waiting in Maybe)."""
    demo.task("Call the bank about the card limit", ("personal",), demo.day(1))
    demo.task(
        "Prepare the slides for the design review",
        ("work",),
        demo.day(1),
        steps=("+ Outline", "Screenshots of the new flow", "A dry run with Tobias"),
    )
    demo.task("Reply to the landlord about the boiler", ("personal",), demo.day(1))
    demo.task("One-to-one with Tobias: bring the hiring plan", ("work", "hiring"), demo.day(4))
    demo.task("Book flights for the March offsite", ("work",), demo.day(12))
    demo.task("Get passport photos taken", ("personal",), demo.day(18))
    demo.task("Renew the domain name", ("work",), demo.day(45), deadline=demo.day(45))


def repeats_with_a_finished_occurrence(demo: Demo) -> None:
    """Each repeat rule mono knows: one finished occurrence and the open successor."""
    for text, tags, rule in REPEATS:
        demo.task(text, tags, demo.day(-1), repeat=rule, then="done")


def maybe_by_itself_and_by_hand(demo: Demo) -> None:
    """Tasks in Maybe: one drifted today, one drifted earlier, and one parked by hand."""
    demo.task(
        "Sort the photo backlog",
        ("personal", MARK_TAG),
        parked=True,
        parked_by="itself",
        parked_on=demo.today,
    )
    demo.task(
        "Decide on the standing desk",
        ("personal",),
        parked=True,
        parked_by="itself",
        parked_on=demo.day(-9),
    )
    demo.task(
        "Learn window functions well enough to stop looking them up",
        ("work",),
        parked=True,
        parked_by="hand",
        parked_on=demo.day(-20),
    )


def done_today_and_earlier_days(demo: Demo) -> None:
    """Closed tasks across today and the last 12 days so the calendar and search shine."""
    demo.task("Post the stand-up notes", ("work",), done_on=demo.today)
    demo.task("Order printer ink", ("personal",), done_on=demo.today)
    demo.task("Alphabetise the spice rack", ("personal",), then="drop")
    earlier = (
        ("Ship the copy for the pricing page", ("work",), 1),
        ("Take the bike in for a service", ("personal",), 1),
        ("Send the November invoice", ("work",), 1),
        ("Buy a birthday card for Wren", ("personal",), 1),
        ("Merge the logging clean-up", ("work",), 2),
        ("Return the library books", ("personal",), 2),
        ("Answer the security questionnaire", ("work",), 2),
        ("Debrief on the designer interview", ("work", "hiring"), 3),
        ("Defrost the freezer", ("personal",), 3),
        ("Close out the December budget", ("work", "money"), 4),
        ("Pick up the dry cleaning", ("personal",), 4),
        ("Rotate the API keys", ("work",), 4),
        ("Fix the dripping tap", ("personal",), 6),
        ("Plan the week", ("work",), 7),
        ("Book the train to the coast", ("personal",), 7),
        ("Archive last year’s projects", ("work",), 10),
        ("Renew the parking permit", ("personal",), 12),
    )
    for text, tags, ago in earlier:
        demo.task(text, tags, done_on=demo.day(-ago))


def links_and_duplicates_in_backlog(demo: Demo) -> None:
    """Wiki/web links and duplicate text in the bulk-imported backlog."""
    demo.brought(
        "Read the [[onboarding guide]] and [the form](https://example.com/form)", ("work",)
    )
    demo.brought("Chase the missing invoice", ("work",))
    demo.brought("Chase the missing invoice", ("work",))


CASES: tuple[Callable[[Demo], None], ...] = (
    pinned_now_with_steps,
    aged_and_leaving_for_maybe,
    hard_dates_near_and_passed,
    came_up_today_and_steps,
    later_this_week_and_beyond,
    repeats_with_a_finished_occurrence,
    maybe_by_itself_and_by_hand,
    done_today_and_earlier_days,
    links_and_duplicates_in_backlog,
)


def backlog(rng: random.Random, today: date) -> list[dict]:
    """A bulk-imported backlog that lands calmly in Maybe as one undoable decision."""
    found = []
    for _n in range(18):
        thing, tags = rng.choice(THINGS)
        text = f"{rng.choice(VERBS)} {thing}"
        ago = rng.randint(12, 90)
        found.append(
            store.fields(
                text,
                do_on=None,
                parked=True,
                parked_by="itself",
                parked_on=today - timedelta(days=ago),
                touched_on=today - timedelta(days=ago),
                tags=list(tags),
                source=IMPORT,
            )
        )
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

    orig_today = clock.today
    clock.today = lambda: today  # type: ignore[assignment]
    try:
        with db.session(home) as conn:
            # Record 14 seen days up to today so ageing shows immediately.
            with db.transaction(conn):
                for offset in range(-13, 1):
                    conn.execute(
                        "INSERT OR IGNORE INTO seen_days (day) VALUES (?)",
                        ((today + timedelta(days=offset)).isoformat(),),
                    )
            brought = backlog(random.Random(seed), today) + demo.backlog
            if brought:
                store.write(conn, [(store.new_id(), "create", new) for new in brought], IMPORT)

            for spec in demo.tasks:
                on = spec["on"]
                rule = repeats.parse(spec["repeat"], on or today) if spec["repeat"] else None
                steps = _steps(*spec["steps"]) if spec["steps"] else []
                if spec["done_on"] is not None:
                    d = spec["done_on"]
                    tid = store.new_id()
                    f = store.fields(
                        spec["text"],
                        status="done",
                        do_on=d,
                        closed_on=d,
                        touched_on=d,
                        tags=list(spec["tags"]),
                        steps=steps,
                    )
                    store.write(conn, [(tid, "create", f)], CLI)
                    continue

                if spec["parked"]:
                    tid = store.new_id()
                    f = store.fields(
                        spec["text"],
                        parked=True,
                        parked_by=spec["parked_by"] or "hand",
                        parked_on=spec["parked_on"] or today,
                        touched_on=spec["parked_on"] or today,
                        tags=list(spec["tags"]),
                        steps=steps,
                    )
                    store.write(conn, [(tid, "create", f)], CLI)
                    continue

                tid = store.add(
                    conn,
                    spec["text"],
                    CLI,
                    do_on=on,
                    deadline=spec["deadline"],
                    tags=spec["tags"],
                    repeat_rule=rule,
                    steps=steps,
                    touched_on=spec["touched"] or on or today,
                    pinned=spec["pinned"],
                )
                if spec["then"]:
                    store.act(conn, tid, spec["then"], CLI)
    finally:
        clock.today = orig_today  # type: ignore[assignment]
    return home


def scratch() -> Path:
    code = hashlib.sha256(str(Path(__file__).resolve().parent).encode()).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"mono-dev-{os.getuid()}-{code}"


def ready(folder: Path, seed: int, today: date, reset: bool = False) -> tuple[Path, str]:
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
            except Exception:
                did = "rebuilt"
        shutil.rmtree(folder)
    try:
        build(folder, seed, today)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder, did

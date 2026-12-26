"""The calendar: read-only, from .ics files in a folder, on the day page.

Repeat rules are checked against `dateutil.rrule`. The days are worked out on a
wall 13 hours from UTC (the `zone` fixture), so an event's own day and the day
here are often not the same day.
"""

from datetime import datetime, timedelta

import pytest
from dateutil import rrule

from mono import demo as generator
from mono.calendar import events
from mono.core import safe
from mono.core.safe import SafeError
from mono.web.app import create_app
from tests.conftest import TODAY, Client
from tests.test_leaks import assert_clean

MARK = "mzqleakevent"


@pytest.fixture
def folder(tmp_path, zone):
    path = tmp_path / "calendar"
    path.mkdir()
    return path


def event(*lines: str, uid: str = "one") -> list[str]:
    return ["BEGIN:VEVENT", f"UID:{uid}", *lines, "END:VEVENT"]


def write(folder, *listed: list[str], name: str = "a.ics", ending: str = "\r\n") -> None:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", *(line for one in listed for line in one)]
    (folder / name).write_text(ending.join([*lines, "END:VCALENDAR", ""]), newline="")


def shown(folder, day=TODAY) -> list[str]:
    """A day as the page shows it: one line for each event."""
    return [
        f"{'all day' if e.all_day else f'{e.start or "…"}–{e.end or "…"}'} {e.text}"
        for e in events.on(events.read(folder), day)
    ]


def day(n: int):
    return TODAY + timedelta(days=n)


# --- one event on one day -------------------------------------------------------------


def test_a_whole_day_shows_on_its_day_and_on_no_other(folder):
    write(folder, event("SUMMARY:Quarter close", "DTSTART;VALUE=DATE:20261221"))
    assert shown(folder) == ["all day Quarter close"]
    assert shown(folder, day(-1)) == [] and shown(folder, day(1)) == []


def test_several_whole_days_end_before_the_day_the_file_names(folder):
    lines = ["SUMMARY:Team offsite", "DTSTART;VALUE=DATE:20261219", "DTEND;VALUE=DATE:20261222"]
    write(folder, event(*lines))
    on = [n for n in range(-4, 4) if shown(folder, day(n))]
    assert on == [-2, -1, 0]  # the 19th, 20th and 21st


@pytest.mark.parametrize(
    ("start", "end", "here"),
    [
        ("DTSTART:20261221T093000", "DTEND:20261221T101500", "09:30–10:15"),  # no zone: this wall
        ("DTSTART:20261220T203000Z", "DTEND:20261220T211500Z", "09:30–10:15"),  # UTC
        ("DTSTART;TZID=Europe/Lisbon:20261221T100000", "DTEND;TZID=Europe/Lisbon:20261221T110000",
         "23:00–00:00"),
        ('DTSTART;TZID="America/New_York":20261220T170000', "DURATION:PT1H30M", "11:00–12:30"),
        ("DTSTART:20261221T120000", "", "12:00–12:00"),  # no end: a moment
        ("DTSTART:20261221T120000", "DURATION:P1DT2H", "12:00–…"),
        ("dtstart;tzid=Europe/Lisbon:20261221T100000", "duration:PT30M", "23:00–23:30"),
    ],
)  # fmt: skip
def test_a_time_of_day_is_shown_by_the_clock_here(folder, start, end, here):
    write(folder, event("SUMMARY:Supplier call", start, *([end] if end else [])))
    assert shown(folder) == [f"{here} Supplier call"]


def test_an_event_over_midnight_shows_on_both_days(folder):
    write(folder, event("SUMMARY:Night train", "DTSTART:20261220T223000", "DTEND:20261221T061000"))
    assert shown(folder, day(-1)) == ["22:30–… Night train"]
    assert shown(folder) == ["…–06:10 Night train"]
    assert shown(folder, day(1)) == []


def test_whole_days_come_first_then_the_times_in_order(folder):
    write(
        folder,
        event("SUMMARY:Lunch", "DTSTART:20261221T123000", "DURATION:PT1H", uid="a"),
        event("SUMMARY:Standup", "DTSTART:20261221T091500", "DURATION:PT15M", uid="b"),
        event("SUMMARY:Quarter close", "DTSTART;VALUE=DATE:20261221", uid="c"),
        event("SUMMARY:Breakfast", "DTSTART:20261221T091500", "DURATION:PT5M", uid="d"),
    )
    write(folder, event("SUMMARY:Birthday", "DTSTART;VALUE=DATE:20261221"), name="b.ics")
    assert shown(folder) == [
        "all day Birthday", "all day Quarter close", "09:15–09:20 Breakfast",
        "09:15–09:30 Standup", "12:30–13:30 Lunch",
    ]  # fmt: skip


def test_the_place_is_kept_beside_the_title(folder):
    place = "LOCATION:Room 4\\, second floor"
    write(folder, event("SUMMARY:Standup", place, "DTSTART:20261221T091500"))
    [one] = events.on(events.read(folder), TODAY)
    assert (one.text, one.where) == ("Standup", "Room 4, second floor")


# --- the file as it is written --------------------------------------------------------


def test_folded_lines_escapes_and_other_line_endings(folder):
    lines = event("SUMMARY:Lunch\\, then the re", " view\\nwith notes \\\\ and; more",
                  "DTSTART:20261221T123000")  # fmt: skip
    write(folder, lines, name="crlf.ics")
    write(folder, lines, name="lf.ics", ending="\n")
    (folder / "bom.ics").write_bytes(b"\xef\xbb\xbf" + (folder / "lf.ics").read_bytes())
    assert shown(folder) == ["12:30–12:30 Lunch, then the review with notes \\ and; more"] * 3


def test_what_is_inside_an_alarm_or_a_time_zone_is_not_the_events(folder):
    zone = ["BEGIN:VTIMEZONE", "TZID:Europe/Lisbon", "BEGIN:STANDARD", "DTSTART:19701025T020000",
            "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "SUMMARY:Not an event", "END:STANDARD",
            "END:VTIMEZONE"]  # fmt: skip
    alarm = ["BEGIN:VALARM", "DESCRIPTION:Reminder", "SUMMARY:Reminder", "TRIGGER:-PT10M",
             "DTSTART:20200101T000000", "END:VALARM"]  # fmt: skip
    write(folder, zone, event("SUMMARY:Standup", *alarm, "DTSTART:20261221T091500"))
    assert shown(folder) == ["09:15–09:15 Standup"]
    assert len(events.read(folder).events) == 1


def test_an_event_with_no_title_still_shows(folder):
    write(folder, event("DTSTART:20261221T091500"))
    assert shown(folder) == ["09:15–09:15 (no title)"]


def test_a_zone_this_machine_does_not_know_is_taken_as_the_wall_here_and_counted(folder):
    write(folder, event("SUMMARY:Call", f"DTSTART;TZID=Custom {MARK} Time:20261221T140000"))
    assert shown(folder) == ["14:00–14:00 Call"]
    assert events.read(folder).counts["zone not known"] == 1


def test_only_ics_files_are_read_wherever_they_are_under_the_folder(folder):
    (folder / "work" / "deep").mkdir(parents=True)
    write(folder / "work" / "deep", event("SUMMARY:Nested", "DTSTART;VALUE=DATE:20261221"))
    (folder / "notes.txt").write_text("BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261221\nEND:VEVENT\n")
    assert shown(folder) == ["all day Nested"] and events.read(folder).files == 1


# --- what cannot be read ----------------------------------------------------------------


def test_an_event_that_cannot_be_read_is_named_by_file_and_line_and_the_rest_is_read(folder):
    write(
        folder,
        event("SUMMARY:Fine", "DTSTART;VALUE=DATE:20261221", uid="a"),
        event(f"SUMMARY:{MARK}", f"DTSTART:{MARK}", uid="b"),  # begins on line 8
        event(f"SUMMARY:{MARK}", uid="c"),  # no start at all; begins on line 13
        event(f"SUMMARY:{MARK}", "DTSTART:20261221T100000", "DTEND:20261221T090000", uid="d"),
        event(f"SUMMARY:{MARK}", "DTSTART:20261221T100000", "DURATION:soon", uid="e"),
        event(f"SUMMARY:{MARK}", "DTSTART:20261221T100000", "EXDATE:20261301T100000", uid="f"),
        event("SUMMARY:Also fine", "DTSTART:20261221T100000", uid="g"),
        name="b.ics",
    )
    write(folder, event("SUMMARY:First file", "DTSTART;VALUE=DATE:20261221"), name="a.ics")
    (folder / "c.ics").write_bytes(b"BEGIN:VCALENDAR\r\n\xff\xfe\r\n")
    calendar = events.read(folder)
    assert shown(folder) == ["all day Fine", "all day First file", "10:00–10:00 Also fine"]
    assert calendar.problems == [(1, 8), (1, 13), (1, 17), (1, 23), (1, 29)]
    assert (calendar.files, calendar.unreadable, calendar.gaps) == (3, 1, 6)


def test_a_file_that_stops_in_the_middle_of_an_event_is_a_gap_not_a_silence(folder):
    whole = event("SUMMARY:Fine", "DTSTART;VALUE=DATE:20261221", uid="a")
    cut = ["BEGIN:VEVENT", "UID:b", f"SUMMARY:{MARK}", "DTSTART;VALUE=DATE:20261221"]
    (folder / "a.ics").write_text("\r\n".join(["BEGIN:VCALENDAR", *whole, *cut]), newline="")
    calendar = events.read(folder)
    assert shown(folder) == ["all day Fine"]
    assert calendar.problems == [(0, 7)] and calendar.gaps == 1


def test_lines_that_are_not_properties_are_passed_over(folder):
    lines = ["nonsense", "", "BEGIN:VEVENT", ":::", "SUMMARY:Fine", "DTSTART;VALUE=DATE:20261221",
             "END:VEVENT", "END:X", ""]  # fmt: skip
    (folder / "a.ics").write_text("\n".join(lines))
    assert shown(folder) == ["all day Fine"] and events.read(folder).gaps == 0


# --- repeats ----------------------------------------------------------------------------


def repeating(rule: str, start: datetime) -> events.Event:
    made, odd = events._rule(rule, None)
    assert odd == [], rule
    return events.Event(
        uid="", text="", where="", start=start, zone=None, length=timedelta(0), all_day=False,
        rule=made, extra=frozenset(), skip=frozenset(), replaces=None, cancelled=False,
    )  # fmt: skip


RULES = [
    "FREQ=DAILY", "FREQ=DAILY;INTERVAL=3", "FREQ=DAILY;COUNT=10", "FREQ=DAILY;BYDAY=MO,WE,FR",
    "FREQ=DAILY;BYMONTH=1,12", "FREQ=DAILY;BYMONTHDAY=1,15,-1", "FREQ=DAILY;UNTIL=20270301T000000",
    "FREQ=DAILY;INTERVAL=2;BYDAY=SA,SU;COUNT=7",
    "FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=2", "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH", "FREQ=WEEKLY;INTERVAL=2;BYDAY=SU,MO;WKST=SU",
    "FREQ=WEEKLY;INTERVAL=2;BYDAY=SU,MO;WKST=MO", "FREQ=WEEKLY;COUNT=5;BYDAY=MO,FR",
    "FREQ=WEEKLY;UNTIL=20270301T091500", "FREQ=WEEKLY;BYDAY=FR;BYMONTHDAY=13",
    "FREQ=WEEKLY;BYDAY=MO,WE,FR;BYSETPOS=2", "FREQ=WEEKLY;INTERVAL=3;BYMONTH=6,7,8",
    "FREQ=MONTHLY", "FREQ=MONTHLY;INTERVAL=5", "FREQ=MONTHLY;BYMONTHDAY=1,15,-1",
    "FREQ=MONTHLY;BYMONTHDAY=31", "FREQ=MONTHLY;BYMONTHDAY=-31", "FREQ=MONTHLY;BYDAY=2TU",
    "FREQ=MONTHLY;BYDAY=-1FR", "FREQ=MONTHLY;BYDAY=MO", "FREQ=MONTHLY;BYDAY=5WE",
    "FREQ=MONTHLY;BYDAY=-5MO", "FREQ=MONTHLY;INTERVAL=3;BYDAY=1MO,-1FR",
    "FREQ=MONTHLY;BYMONTH=3,6;BYMONTHDAY=10", "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13",
    "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", "FREQ=MONTHLY;BYDAY=SA,SU;BYSETPOS=1,-1",
    "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=6",
    "FREQ=MONTHLY;BYMONTHDAY=1,2,3;BYSETPOS=9",
    "FREQ=YEARLY", "FREQ=YEARLY;INTERVAL=2", "FREQ=YEARLY;COUNT=3", "FREQ=YEARLY;BYMONTH=1,7",
    "FREQ=YEARLY;BYMONTHDAY=15", "FREQ=YEARLY;INTERVAL=2;BYMONTH=1,7;BYMONTHDAY=1,-1",
    "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH", "FREQ=YEARLY;BYMONTH=1;BYDAY=MO", "FREQ=YEARLY;BYDAY=20MO",
    "FREQ=YEARLY;BYDAY=-1SU", "FREQ=YEARLY;BYDAY=WE", "FREQ=YEARLY;BYDAY=FR;BYMONTHDAY=13",
    "FREQ=YEARLY;BYMONTH=3,9;BYDAY=SU;BYSETPOS=-1", "FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
]  # fmt: skip
STARTS = [
    datetime(2026, 12, 21, 9, 15), datetime(2024, 2, 29, 18, 0), datetime(2025, 1, 31, 7, 30),
    datetime(2026, 3, 1, 0, 0), datetime(2025, 11, 30, 23, 59),
]  # fmt: skip


@pytest.mark.parametrize("rule", RULES)
def test_a_repeat_rule_gives_the_days_dateutil_gives(rule):
    for start in STARTS:
        theirs = rrule.rrulestr(f"RRULE:{rule}", dtstart=start)
        for begin, length in ((-5, 400), (380, 420), (3000, 120), (9000, 60)):
            lo = start + timedelta(days=begin)
            hi = lo + timedelta(days=length)
            mine = events.starts(repeating(rule, start), lo, hi)
            assert mine == theirs.between(lo, hi - timedelta.resolution, inc=True), (start, begin)


@pytest.mark.parametrize(
    ("rule", "why"),
    [
        ("FREQ=HOURLY;INTERVAL=4", ["FREQ"]),
        ("FREQ=DAILY;BYHOUR=9,15", ["BYHOUR"]),
        ("FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO", ["BYWEEKNO"]),
        ("FREQ=YEARLY;BYYEARDAY=100,200", ["BYYEARDAY"]),
        ("FREQ=WEEKLY;BYDAY=2MO", ["a numbered BYDAY where it means nothing"]),
        ("FREQ=MONTHLY;BYDAY=2MO;BYMONTHDAY=13", ["a numbered BYDAY where it means nothing"]),
        ("FREQ=MONTHLY;BYMONTH=13", ["a rule that cannot be read"]),
        ("FREQ=MONTHLY;BYDAY=XX", ["a rule that cannot be read"]),
        ("INTERVAL=2", ["a rule that cannot be read"]),
        ("FREQ=DAILY;INTERVAL=0", ["FREQ"]),
        (f"FREQ=DAILY;X-{MARK}=1;BYSECOND=5", ["BYSECOND", "another part"]),
    ],
)
def test_a_rule_mono_does_not_follow_shows_the_event_once_and_is_counted(folder, rule, why):
    write(folder, event("SUMMARY:Check the build", "DTSTART:20261214T080000", f"RRULE:{rule}"))
    calendar = events.read(folder)
    assert shown(folder, day(-7)) == ["08:00–08:00 Check the build"]  # its first day
    assert [n for n in range(-6, 30) if shown(folder, day(n))] == []
    assert calendar.gaps == 1 and calendar.counts["rule not followed"] == 1
    assert sorted(k[14:] for k in calendar.counts if k.startswith("not followed: ")) == sorted(why)
    assert_clean(" ".join(calendar.counts), MARK, MARK.upper())


def test_a_weekly_meeting_keeps_its_time_where_it_is_held(folder):
    # Lisbon moves its clocks on 29 March 2026 and the wall here moves on 5 April.
    lisbon = "TZID=Europe/Lisbon"
    write(
        folder,
        event("SUMMARY:Planning", f"DTSTART;{lisbon}:20260302T100000", "DURATION:PT1H",
              "RRULE:FREQ=WEEKLY", uid="there"),
        event("SUMMARY:Standup", "DTSTART:20260302T091500", "DURATION:PT15M", "RRULE:FREQ=WEEKLY",
              uid="here"),
        event("SUMMARY:Sync", "DTSTART:20260302T100000Z", "DURATION:PT1H", "RRULE:FREQ=WEEKLY",
              uid="utc"),
    )  # fmt: skip
    monday = lambda month, on: shown(folder, datetime(2026, month, on).date())  # noqa: E731
    assert monday(3, 9) == ["09:15–09:30 Standup", "23:00–00:00 Planning", "23:00–00:00 Sync"]
    assert monday(3, 30) == ["09:15–09:30 Standup", "22:00–23:00 Planning", "23:00–00:00 Sync"]
    assert monday(4, 6) == ["09:15–09:30 Standup", "21:00–22:00 Planning", "22:00–23:00 Sync"]


def test_a_repeating_whole_day_and_an_end_date_in_utc(folder):
    write(
        folder,
        event("SUMMARY:Birthday", "DTSTART;VALUE=DATE:20200229", "RRULE:FREQ=YEARLY", uid="a"),
        # The last one allowed is 09:00 on the 21st here, which is 20:00 on the 20th in UTC.
        event("SUMMARY:Course", "DTSTART:20261207T090000",
              "RRULE:FREQ=WEEKLY;UNTIL=20261220T200000Z", uid="b"),
        event("SUMMARY:Pills", "DTSTART;VALUE=DATE:20261219", "RRULE:FREQ=DAILY;UNTIL=20261221",
              uid="c"),
        # An end given as a day, on an event with a time, runs through that day.
        event("SUMMARY:Class", "DTSTART:20261207T180000", "RRULE:FREQ=WEEKLY;UNTIL=20261221",
              uid="d"),
    )  # fmt: skip
    assert shown(folder) == ["all day Pills", "09:00–09:00 Course", "18:00–18:00 Class"]
    assert shown(folder, day(1)) == [] and shown(folder, day(7)) == []
    assert shown(folder, datetime(2028, 2, 29).date()) == ["all day Birthday"]
    assert shown(folder, datetime(2027, 2, 28).date()) == []  # 29 February only when there is one


def test_days_struck_out_and_days_added(folder):
    write(
        folder,
        event("SUMMARY:Standup", "DTSTART:20261201T091500", "RRULE:FREQ=DAILY",
              "EXDATE:20261221T091500,20261223T091500", "EXDATE:20261224T091500"),
        event("SUMMARY:Review", "DTSTART;TZID=Europe/Lisbon:20261201T100000", "RRULE:FREQ=DAILY",
              "EXDATE:20261221T100000Z", uid="in utc"),  # the same moment, written in UTC
        event("SUMMARY:Workshop", "DTSTART:20261110T140000", "RDATE:20261221T140000,20261222T1000"
              "00", "RDATE;VALUE=PERIOD:20261223T080000/PT2H", uid="added"),
    )  # fmt: skip
    seen = {n: shown(folder, day(n)) for n in range(-1, 4)}
    assert seen[-1] == ["09:15–09:15 Standup", "23:00–23:00 Review"]
    assert seen[0] == ["14:00–14:00 Workshop"]
    assert seen[1] == ["09:15–09:15 Standup", "10:00–10:00 Workshop", "23:00–23:00 Review"]
    assert seen[2] == ["08:00–08:00 Workshop", "23:00–23:00 Review"]
    assert seen[3] == ["23:00–23:00 Review"]


def test_one_occurrence_moved_and_one_cancelled(folder):
    lisbon = "TZID=Europe/Lisbon"
    write(
        folder,
        event("SUMMARY:Standup", "DTSTART:20261201T091500", "DURATION:PT15M", "RRULE:FREQ=DAILY"),
        event("SUMMARY:Standup\\, moved", "RECURRENCE-ID:20261221T091500",
              "DTSTART:20261221T150000", "DURATION:PT15M"),
        event("SUMMARY:Standup", "RECURRENCE-ID:20261222T091500", "DTSTART:20261222T091500",
              "STATUS:CANCELLED"),
        event("SUMMARY:Planning", f"DTSTART;{lisbon}:20261201T100000", "RRULE:FREQ=DAILY",
              uid="two"),
        # The occurrence is named in UTC, and moved to the next day.
        event("SUMMARY:Planning\\, late", "RECURRENCE-ID:20261221T100000Z",
              f"DTSTART;{lisbon}:20261222T083000", uid="two"),
        event("SUMMARY:Gone", "DTSTART:20261221T160000", "STATUS:CANCELLED", uid="three"),
    )  # fmt: skip
    assert shown(folder, day(-1)) == ["09:15–09:30 Standup", "23:00–23:00 Planning"]
    assert shown(folder) == ["15:00–15:15 Standup, moved"]
    assert shown(folder, day(1)) == ["21:30–21:30 Planning, late", "23:00–23:00 Planning"]
    assert shown(folder, day(2)) == ["09:15–09:30 Standup", "23:00–23:00 Planning"]


# --- the folder and its settings ----------------------------------------------------------


def configure(home, folder) -> None:
    """Name the calendar folder in the settings `mono init` wrote."""
    config = home / "config.toml"
    before, section = config.read_text(encoding="utf-8").split("[calendar]")
    config.write_text(before + "[calendar]" + section.replace('folder = ""', f"folder = {folder}"))


def test_no_folder_means_no_calendar(home, run):
    assert events.settings(home) is None and events.strip(home, TODAY) is None
    assert 'folder = ""' in (home / "config.toml").read_text()  # `mono init` leaves it empty
    assert "ok   no calendar folder is set" in run("doctor", home=home).out
    assert run("calendar", home=home).out.startswith("No calendar folder is set.")
    (home / "config.toml").write_text("")  # a data home from before there was a calendar
    assert events.settings(home) is None


@pytest.mark.parametrize("value", ['"/nowhere/mzqleakevent"', '"relative/mzqleakevent"', "7",
                                   '["mzqleakevent"]'])  # fmt: skip
def test_a_folder_that_cannot_be_used_is_refused_without_being_named(home, run, value):
    (home / "config.toml").write_text(f"[calendar]\nfolder = {value}\n")
    with pytest.raises(SafeError, match=r"config\.toml: calendar\.folder"):
        events.settings(home)
    assert "config.toml: calendar.folder" in events.strip(home, TODAY)["failed"]
    said = run("doctor", home=home).text + run("report", home=home).text
    assert "the calendar is not ready: config.toml: calendar.folder" in said
    assert run("calendar", home=home).code == 2
    assert_clean(said + run("--debug", "calendar", home=home).text, MARK)


def test_the_files_are_read_again_only_when_one_changes(folder):
    write(folder, event("SUMMARY:One", "DTSTART;VALUE=DATE:20261221"))
    first = events.read(folder)
    assert events.read(folder) is first  # nothing changed: nothing is read again
    write(folder, event("SUMMARY:Another one", "DTSTART;VALUE=DATE:20261221"))
    assert events.read(folder) is not first and shown(folder) == ["all day Another one"]
    write(folder, event("SUMMARY:Two", "DTSTART;VALUE=DATE:20261221"), name="b.ics")
    assert shown(folder) == ["all day Another one", "all day Two"]
    (folder / "a.ics").unlink()
    assert shown(folder) == ["all day Two"]


# --- the day page -------------------------------------------------------------------------


def test_the_day_page_shows_the_calendar_and_nothing_can_be_changed_there(home, folder):
    write(
        folder,
        event("SUMMARY:Standup <b>&", "LOCATION:Room 4 <i>", "DTSTART:20261221T091500",
              "DURATION:PT15M", uid="a"),
        event("SUMMARY:Quarter close", "DTSTART;VALUE=DATE:20261221", uid="b"),
        event("SUMMARY:Tomorrow's", "DTSTART;VALUE=DATE:20261222", uid="c"),
        event("SUMMARY:Night train", "DTSTART:20261220T223000", "DTEND:20261221T061000", uid="d"),
    )  # fmt: skip
    configure(home, f'"{folder}"')
    client = Client(create_app(home))
    page = client.get("/today").text
    strip = page[page.index('<section class="calendar"') : page.index("</section>")]
    assert 'Calendar <span class="count">3</span>' in strip
    assert ">all day</span>" in strip and "Quarter close" in strip and "Tomorrow" not in strip
    assert ">09:15–09:30</span>" in strip and ">…–06:10</span>" in strip
    assert "Standup &lt;b&gt;&amp;" in strip and "Room 4 &lt;i&gt;" in strip and "<b>" not in strip
    assert "could not be read in full" not in strip
    for control in ("<form", "<button", "<a ", "<input", "data-row", "data-key"):
        assert control not in strip
    for other in ("/comb", "/later", "/someday", "/closed", "/time", "/log"):
        assert 'class="calendar"' not in client.get(other).text  # the day page only


def test_an_empty_day_and_a_calendar_with_gaps_say_so(home, folder):
    configure(home, f'"{folder}"')
    client = Client(create_app(home))
    assert "Nothing in the calendar today." in client.get("/today").text
    build = event("SUMMARY:Build", "DTSTART:20261221T080000", "RRULE:FREQ=HOURLY", uid="b")
    write(folder, event(f"SUMMARY:{MARK}", "DTSTART:unreadable"), build)
    page = client.get("/today").text
    assert "2 files, events or repeat rules could not be read in full" in page
    assert "08:00–08:00" in page and MARK not in page


def test_a_calendar_that_fails_does_not_take_the_day_page_with_it(home, folder, monkeypatch):
    configure(home, f'"{folder}"')
    with_task = Client(create_app(home))
    with_task.post("/tasks", {"text": "Still here", "area": "work"})

    def broken(folder):
        raise RuntimeError(f"a failure that quotes {MARK}")

    monkeypatch.setattr(events, "read", broken)
    page = with_task.get("/today")
    assert page.status == 200 and "Still here" in page.text
    assert "unexpected RuntimeError at " in page.text  # where it was, and not what it said
    assert_clean(page.text, MARK)
    assert MARK in (home / safe.DETAIL_FILE).read_text()  # the owner can still see why
    assert safe.journal(home)[-1]["where"] == "calendar"


# --- the demo, the command and the report -------------------------------------------------


def test_the_demo_calendar_on_its_day(demo, run, zone):
    home, _ = demo
    listed = run("calendar", home=home).out.splitlines()
    assert listed == [
        "Monday 2026-12-21",
        "  all day      Team offsite",
        "  all day      Aunt Marguerite's birthday",
        "  all day      Quarter close",
        "  …–06:10      Night train",
        "  07:00–07:10  Put the bins out",
        "  14:00–14:30  Call in a zone this machine does not know",
        f"  15:00–15:15  Standup, moved to the afternoon {generator.MARK_TEXT}",
        "  23:00–00:00  Weekly planning",
        "3 files, events or repeat rules could not be read in full, so something may be missing. "
        "`mono report` says where.",
    ]
    later = run("calendar", "--on", "2026-12-31", home=home).out.splitlines()
    assert later[:3] == [
        "Thursday 2026-12-31",
        "  all day      Last working day of the month",
        "  09:15–09:30  Standup  (Room 4, second floor)",
    ]
    assert run("calendar", "--on", "2026-12-22", home=home).out.count("Standup") == 0  # struck out
    assert run("calendar", "--on", "soon", home=home).code == 2


def test_the_report_counts_the_calendar_and_shows_nothing_from_it(demo, run, zone):
    home, _ = demo
    report = run("report", home=home).out
    section = report[report.index("[calendar]") : report.index("[recent errors]")].splitlines()
    assert section[1:5] == [
        "files read: 3, unreadable: 1",
        "events: 15, on the day page today: 8",
        "kinds: cancelled 1, not followed: BYHOUR 1, not followed: FREQ 1, repeating 6, "
        "rule not followed 1, stands in for one occurrence 1, timed 11, whole day 4, "
        "zone not known 1",
        "events mono could not read: file[2]:83",
    ]
    doctor = run("doctor", home=home).out
    assert "warn the calendar has 15 events in 3 files; 3 files, events or repeat rules" in doctor
    titles = ("Standup", "Marguerite", "Quarter", "offsite", "Room 4", "Lisbon", "Custom")
    assert_clean(report + doctor, *generator.MARKERS, *titles, "demo.invalid")


def test_the_same_day_writes_the_same_demo_calendar(tmp_path):
    first, again = tmp_path / "a", tmp_path / "b"
    generator.write_calendar(first, TODAY)
    generator.write_calendar(again, TODAY)
    names = sorted(path.name for path in first.iterdir())
    assert names == ["damaged.ics", f"{generator.MARK_FILE}.ics", "not-a-calendar.txt", "work.ics"]
    assert all((first / name).read_bytes() == (again / name).read_bytes() for name in names)
    assert b"\r\n " in (first / "work.ics").read_bytes()  # a folded line is in there

"""The one clock. Everything asks here what day it is, so tests can replace it."""

from datetime import UTC, date, datetime


def today() -> date:
    """Today as a calendar date in the local time zone."""
    return date.today()


def now() -> datetime:
    """The current moment, in UTC. Used to stamp the change log and file names."""
    return datetime.now(UTC)


def local(moment: datetime) -> datetime:
    """A moment as the clock on the wall here shows it. One without a zone is taken as local."""
    return moment.astimezone()

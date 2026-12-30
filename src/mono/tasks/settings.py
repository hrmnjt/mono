"""Settings: values that would otherwise be in code.

Adding a setting is one entry in SETTINGS below. The settings dialog renders
from this tuple, and the store persists overrides in the `settings` table.
"""

import sqlite3
from dataclasses import dataclass

WEEKDAYS = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)
THEMES = ("System", "Light", "Dark")
THEME_ATTR = ("", "light", "dark")
PALETTES = ("Nord", "Gruvbox")
PALETTE_ATTR = ("nord", "gruvbox")


@dataclass(frozen=True)
class Setting:
    key: str
    name: str
    default: int
    unit: str = ""
    min: int = 0
    max: int = 60
    choices: tuple[str, ...] = ()

    def clamp(self, value: int) -> int:
        if self.choices:
            return value if 0 <= value < len(self.choices) else self.default
        return max(self.min, min(self.max, value))


SETTINGS: tuple[Setting, ...] = (
    Setting(
        "life",
        "A line leaves for maybe after",
        7,
        unit="days passed over",
        min=1,
        max=60,
    ),
    Setting(
        "soon",
        "A hard date is named on the left",
        7,
        unit="days before",
        min=0,
        max=60,
    ),
    Setting(
        "near",
        "A hard date rises to the top of today",
        3,
        unit="days before",
        min=0,
        max=60,
    ),
    Setting(
        "full",
        "Today is called full past",
        7,
        unit="open lines",
        min=1,
        max=60,
    ),
    Setting(
        "week_starts",
        "The week starts over on",
        6,
        choices=WEEKDAYS,
    ),
    Setting(
        "palette",
        "Palette",
        0,
        choices=PALETTES,
    ),
    Setting(
        "theme",
        "Appearance",
        0,
        choices=THEMES,
    ),
)

SETTING_BY_KEY = {s.key: s for s in SETTINGS}


def _stored(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {row["key"]: row["value"] for row in rows}


def values(conn: sqlite3.Connection) -> dict[str, int]:
    """Every numeric setting, with its default where none is stored."""
    saved = _stored(conn)
    out: dict[str, int] = {}
    for item in SETTINGS:
        raw = saved.get(f"set.{item.key}")
        try:
            out[item.key] = item.clamp(int(raw)) if raw is not None else item.default
        except ValueError:
            out[item.key] = item.default
    return out


def set_value(conn: sqlite3.Connection, key: str, raw: int) -> tuple[Setting, int] | None:
    """Save one setting, clamped to its range. Returns (setting, clamped) or None if unknown."""
    item = SETTING_BY_KEY.get(key)
    if item is None:
        return None
    clamped = item.clamp(raw)
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (f"set.{key}", str(clamped)),
    )
    return item, clamped


def theme_attr(conn: sqlite3.Connection) -> str:
    """Theme attribute for <html>: '', 'light', or 'dark'."""
    return THEME_ATTR[values(conn)["theme"]]


def palette_attr(conn: sqlite3.Connection) -> str:
    """Palette attribute for <html>: 'nord' or 'gruvbox'."""
    return PALETTE_ATTR[values(conn)["palette"]]


def reset_defaults(conn: sqlite3.Connection) -> None:
    """Remove all stored settings overrides so everything returns to its default."""
    conn.execute("DELETE FROM settings WHERE key LIKE 'set.%'")

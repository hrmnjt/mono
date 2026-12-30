"""Settings: opinionated dials and palette, persisted in the `settings` table."""

import sqlite3
from dataclasses import dataclass

WEEK_STARTS = 6  # Saturday
PALETTES = ("Nord", "Gruvbox")
PALETTE_ATTR = ("nord", "gruvbox")


@dataclass(frozen=True)
class Setting:
    key: str
    name: str
    default: int
    unit: str = ""
    short_unit: str = ""
    stops: tuple[int, ...] = ()
    choices: tuple[str, ...] = ()

    def clamp(self, value: int) -> int:
        if self.choices:
            return value if 0 <= value < len(self.choices) else self.default
        if self.stops:
            return min(self.stops, key=lambda stop: (abs(stop - value), stop))
        return value


SETTINGS: tuple[Setting, ...] = (
    Setting(
        "life",
        "Leaves for maybe",
        7,
        unit="days passed over",
        short_unit="d",
        stops=(3, 7, 14, 30),
    ),
    Setting(
        "soon",
        "Hard date on the left",
        7,
        unit="days before",
        short_unit="d",
        stops=(3, 7, 14, 30),
    ),
    Setting(
        "near",
        "Hard date rises to Today",
        3,
        unit="days before",
        short_unit="d",
        stops=(1, 3, 5, 7),
    ),
    Setting(
        "full",
        "Today feels full past",
        7,
        unit="open lines",
        stops=(5, 7, 10, 15),
    ),
    Setting(
        "palette",
        "Palette",
        0,
        choices=PALETTES,
    ),
)

DIALS: tuple[Setting, ...] = tuple(s for s in SETTINGS if s.stops)
SETTING_BY_KEY = {s.key: s for s in SETTINGS}


def _stored(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {row["key"]: row["value"] for row in rows}


def values(conn: sqlite3.Connection) -> dict[str, int]:
    """Every setting, with its default where none is stored."""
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
    """Save one setting, snapped to its allowed stops or choices."""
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


def palette_attr(conn: sqlite3.Connection) -> str:
    """Palette attribute for <html>: 'nord' or 'gruvbox'."""
    return PALETTE_ATTR[values(conn)["palette"]]


def reset_defaults(conn: sqlite3.Connection) -> None:
    """Remove all stored settings overrides so everything returns to its default."""
    conn.execute("DELETE FROM settings WHERE key LIKE 'set.%'")

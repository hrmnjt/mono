"""Two kinds of output.

What mono shows its owner may contain their data. What they might paste to a
hosted model must not: errors, logs, --debug, `mono doctor`, `mono report`.
This module is the second kind. Values go to one file in the data home and
nowhere else.
"""

import json
import re
import traceback
import unicodedata
from pathlib import Path

from mono.core import clock

DETAIL_FILE = "detail.log"  # full detail, values included: for the owner's eyes only
JOURNAL_FILE = "errors.log"  # safe summaries only: this is what `mono report` reads
_ROTATE_AT = 2_000_000
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SOURCE_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds the mono package


class SafeError(Exception):
    """An error that is safe to show anywhere.

    The message is a literal written in this repository. Facts are whole numbers
    (a line, a count) or task ids. Nothing else gets through, so a caller cannot
    leak a value by accident.
    """

    status = 400  # what the web app answers with

    def __init__(self, message: str, **facts: int | str) -> None:
        super().__init__(message)
        self.message = message
        self.facts = {
            name: value
            for name, value in facts.items()
            if (isinstance(value, int) and not isinstance(value, bool))
            or (isinstance(value, str) and _ID.fullmatch(value))
        }

    def safe(self) -> str:
        if not self.facts:
            return self.message
        return f"{self.message} ({', '.join(f'{k} {v}' for k, v in self.facts.items())})"


def mask(text: str) -> str:
    """A masked sample: every letter becomes x and every digit 9.

    Punctuation, emoji, spacing and length are kept. Combining marks count as
    letters, because in many scripts they carry the vowels.
    """
    out = []
    for char in text:
        kind = unicodedata.category(char)[0]
        if kind == "L" or (kind == "M" and not 0xFE00 <= ord(char) <= 0xFE0F):
            out.append("x")
        elif kind == "N":
            out.append("9")
        else:
            out.append(char)
    return "".join(out)


def frames(exc: BaseException) -> list[str]:
    """Where an error happened, as code locations. No messages, no absolute paths."""
    return [
        f"{_short(frame.filename)}:{frame.lineno} in {frame.name}"
        for frame in traceback.extract_tb(exc.__traceback__)[-12:]
    ]


def describe(exc: BaseException) -> str:
    """One line about an error that is safe to print."""
    if isinstance(exc, SafeError):
        return exc.safe()
    where = frames(exc)
    return f"unexpected {type(exc).__name__}" + (f" at {where[-1]}" if where else "")


def record(home: Path | None, where: str, exc: BaseException) -> str:
    """Keep an error: full detail in the detail file, a safe line in the journal.

    `where` is a literal naming the entry point. Returns the safe line.
    """
    summary = describe(exc)
    if home is None or not home.is_dir():
        return summary
    stamp = clock.now().isoformat(timespec="seconds")
    detail = "".join(traceback.format_exception(exc))
    entry = {"at": stamp, "where": where, "error": summary, "frames": frames(exc)}
    try:
        _append(home / DETAIL_FILE, f"--- {stamp} {where}\n{detail}\n")
        _append(home / JOURNAL_FILE, json.dumps(entry) + "\n")
    except OSError:
        pass  # failing to keep a record must not hide the error itself
    return summary


def journal(home: Path, last: int = 10) -> list[dict]:
    """The most recent safe error lines."""
    try:
        lines = (home / JOURNAL_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-last:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append(path: Path, text: str) -> None:
    if path.exists() and path.stat().st_size > _ROTATE_AT:
        path.replace(path.with_name(path.name + ".1"))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)


def _short(filename: str) -> str:
    path = Path(filename)
    if "site-packages" in path.parts:
        return "/".join(path.parts[path.parts.index("site-packages") + 1 :])
    try:
        return path.resolve().relative_to(_SOURCE_ROOT).as_posix()
    except (ValueError, OSError):
        return "/".join(path.parts[-2:])

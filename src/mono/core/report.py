"""`mono doctor` and `mono report`. Both are safe to paste: counts and shapes, never values."""

import platform
import sqlite3
import sys
from collections.abc import Callable, Iterable
from importlib import metadata
from pathlib import Path

from mono.core import clock, db, safe
from mono.core.home import BACKUP_DIR, cloud_mark, open_to_others, read_config

Check = tuple[str, str]  # (level, message); level is "ok", "warn" or "FAIL"
Section = tuple[str, Callable[[Path, sqlite3.Connection], list[str]]]  # (title, lines)
STALE_BACKUP_DAYS = 7


def doctor(home: Path, checks: Iterable[Callable[[Path, sqlite3.Connection], list[Check]]] = ()):
    """Check the data home. Messages are literals and counts."""
    out: list[Check] = [("ok", "the data home is outside every git work tree")]
    loose = open_to_others(home)
    if loose:
        out.append(
            (
                "FAIL",
                f"{loose} entries in the data home are open to other users; "
                "run `chmod -R go-rwx` on it",
            )
        )
    else:
        out.append(("ok", "only you can read the data home"))
    mark = cloud_mark(home)
    if mark:
        out.append(("warn", f"the data home looks like it syncs to a cloud service ({mark})"))
    else:
        out.append(("ok", "the data home does not look cloud-synced"))
    try:
        read_config(home)
        out.append(("ok", "config.toml parses"))
    except safe.SafeError as exc:
        out.append(("FAIL", exc.safe()))
    try:
        with db.session(home) as conn:
            out.append(("ok", f"the store opens at schema version {db.version(conn)}"))
            damage = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            orphans = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            if damage != ["ok"] or orphans:
                out.append(
                    (
                        "FAIL",
                        f"the store is damaged: {len(damage)} integrity findings, "
                        f"{orphans} broken references; restore a backup",
                    )
                )
            else:
                out.append(("ok", "the store passes SQLite's integrity checks"))
            for check in checks:  # each part's own: one that fails does not hide the rest
                try:
                    out.extend(check(home, conn))
                except Exception as exc:
                    summary = safe.record(home, "doctor", exc)
                    out.append(("FAIL", f"a check could not be made: {summary}"))
    except Exception as exc:
        out.append(("FAIL", f"the store cannot be checked: {safe.record(home, 'doctor', exc)}"))
    out.append(_backups(home))
    return out


def _backups(home: Path) -> Check:
    copies = sorted((home / BACKUP_DIR).glob("*.db"), key=lambda p: p.stat().st_mtime)
    if not copies:
        return ("warn", "no backups yet; run `mono backup`")
    age = int((clock.now().timestamp() - copies[-1].stat().st_mtime) // 86400)
    level = "warn" if age > STALE_BACKUP_DAYS else "ok"
    return (level, f"{len(copies)} backups; the newest is {age} days old")


def report(home: Path, checks=(), sections: Iterable[Section] = ()) -> list[str]:
    """Everything a hosted model may see about a problem. The detail file is never read here."""
    lines = [
        "mono report: counts and shapes only. Safe to paste.",
        f"mono {metadata.version('mono')} | python {platform.python_version()} | "
        f"sqlite {sqlite3.sqlite_version} | {platform.system()} {platform.release()} "
        f"{platform.machine()} | {sys.implementation.name}",
        " | ".join(
            f"{name} {metadata.version(name)}"
            for name in ("fastapi", "starlette", "uvicorn", "jinja2", "python-multipart")
        ),
        "",
        "[doctor]",
        *(f"{level:<4} {message}" for level, message in doctor(home, checks)),
    ]
    for title, section in sections:
        try:
            with db.session(home) as conn:
                body = section(home, conn)
        except safe.SafeError as exc:
            body = [exc.safe()]
        except Exception as exc:
            body = [safe.record(home, "report", exc)]
        lines += ["", f"[{title}]", *body]
    lines += ["", "[recent errors]"]
    recent = safe.journal(home)
    for entry in recent:
        lines.append(f"{entry.get('at')} {entry.get('where')}: {entry.get('error')}")
        lines += [f"    {frame}" for frame in entry.get("frames", [])]
    if not recent:
        lines.append("none recorded")
    return lines

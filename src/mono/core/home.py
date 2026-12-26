"""The data home: the one folder that holds real data, and the guards on it."""

import os
import re
import stat
import sys
import tomllib
from pathlib import Path

from mono.core.safe import SafeError

DEFAULT = ".local/share/mono-data"  # under the user's own folder, for an installed mono only
CONFIG_FILE = "config.toml"
DB_FILE = "mono.db"
BACKUP_DIR = "backups"
EXPORT_DIR = "exports"
COPY_FILE = "copy.txt"  # in a folder that `mono backup --to` made, and in no data home
COPY_NOTE = """\
This folder is a copy of a mono data home, made by `mono backup --to`.
It holds its owner's tasks in full, and it is there to be thrown away.
"""

CONFIG_HEADER = """\
# mono settings. This file lives in the data home and names your own things,
# so it never goes into a repository or a message to a hosted model.
"""

# Folder names that usually mean "this syncs to a cloud service".
_CLOUD_MARKS = (
    "Mobile Documents",
    "CloudDocs",
    "CloudStorage",
    "iCloud",
    "Dropbox",
    "Google Drive",
    "GoogleDrive",
    "OneDrive",
    "pCloud",
    "Box Sync",
    "Nextcloud",
    "ownCloud",
    "MEGA",
    "MEGAsync",
    "Syncthing",
)


def in_git_work_tree(path: Path) -> bool:
    """True when the path, or any folder above it, is a git work tree."""
    path = path.expanduser().resolve()
    return any(os.path.lexists(folder / ".git") for folder in (path, *path.parents))


def installed() -> bool:
    """Whether this mono is an installed copy: its own code is outside every git work tree.

    A checkout is code that is being worked on. It must never find the owner's data by
    itself, so it is the installed copy alone that has a default data home.
    """
    return not in_git_work_tree(Path(__file__).parent)


def locate(arg: str | None) -> Path:
    """The data home from --home or MONO_HOME, or the one default of an installed mono.

    The default is a fixed place, and is not read from XDG_DATA_HOME: a service and a
    shell have different surroundings, and must never disagree about where the data is.
    """
    raw = arg or os.environ.get("MONO_HOME")
    if raw:
        home = Path(raw).expanduser().resolve()
    elif installed():
        home = (Path.home() / DEFAULT).resolve()
    else:
        raise SafeError(
            "no data home: this mono runs from a git work tree, so it has no default. "
            "`mono dev` serves a checkout on invented data; --home or MONO_HOME names a folder"
        )
    if in_git_work_tree(home):
        raise SafeError("the data home is inside a git work tree; mono refuses to run there")
    return home


def create(home: Path, settings: str = "") -> bool:
    """Make the data home, readable by its owner alone. False when it already existed."""
    if (home / CONFIG_FILE).is_file():
        return False
    if home.exists() and (not home.is_dir() or any(home.iterdir())):
        raise SafeError("that folder is not empty and is not a mono data home")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    (home / BACKUP_DIR).mkdir(mode=0o700, exist_ok=True)
    (home / CONFIG_FILE).write_text(CONFIG_HEADER + settings, encoding="utf-8")
    os.chmod(home / CONFIG_FILE, 0o600)
    return True


def copy(target: Path, settings: str) -> Path:
    """The folder for a copy of a data home, with its settings and the note that it is one.

    A new folder, or an empty one of this user's own, outside every git work tree. A name
    someone else could have taken first is not trusted: a link, or a folder of theirs,
    is refused. The store is put beside these by `mono.core.db.copy`.
    """
    target = target.expanduser()
    if in_git_work_tree(target):
        raise SafeError("a copy of the data home does not go inside a git work tree")
    if os.path.lexists(target):
        found = target.lstat()
        ours = stat.S_ISDIR(found.st_mode) and found.st_uid == os.getuid()
        if not ours or any(target.iterdir()):
            raise SafeError("a copy goes into a new folder, or an empty one of your own")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(target, 0o700)
    for name, text in ((CONFIG_FILE, settings), (COPY_FILE, COPY_NOTE)):
        (target / name).touch(mode=0o600)  # for the owner alone, whatever the process allows
        (target / name).write_text(text, encoding="utf-8")
    return target


def require(home: Path) -> Path:
    """Refuse a folder that `mono init` has not prepared."""
    if not (home / CONFIG_FILE).is_file():
        raise SafeError("that folder is not a mono data home; run `mono init` first")
    return home


def read_config(home: Path) -> dict:
    """The settings as plain data. Errors say where, never what."""
    try:
        with open(home / CONFIG_FILE, "rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as exc:
        raise SafeError("config.toml is missing from the data home") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        at = re.search(r"line (\d+), column (\d+)", str(exc))
        facts = {"line": int(at[1]), "column": int(at[2])} if at else {}
        raise SafeError("config.toml is not valid TOML", **facts) from exc


def open_to_others(home: Path) -> int:
    """How many entries in the data home someone other than the owner can reach."""
    entries = [home, *home.rglob("*")]
    return sum(1 for entry in entries if entry.lstat().st_mode & 0o077)


def cloud_mark(home: Path) -> str | None:
    """The name of a cloud-sync folder the data home seems to sit in, if any.

    A folder counts when its name is one of the marks, or begins with one and goes on
    with something that is not a letter or a digit: `Dropbox (Personal)`, `OneDrive - Work`,
    `iCloud~com~example`. A name that only contains a mark, like `omega-data`, does not.
    """
    for part in home.parts:
        for mark in _CLOUD_MARKS:
            name, rest = part[: len(mark)], part[len(mark) : len(mark) + 1]
            if name.lower() == mark.lower() and not rest.isalnum():
                return mark
    if sys.platform == "darwin":
        try:
            top = home.relative_to(Path.home()).parts[:1]
        except ValueError:
            return None
        if top in (("Documents",), ("Desktop",)):
            return "Desktop and Documents (synced when iCloud Drive covers them)"
    return None

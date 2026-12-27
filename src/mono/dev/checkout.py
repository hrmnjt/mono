"""What `mono dev` knows of the checkout it runs from: where it is, its port, its branch."""

import hashlib
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the top of the checkout this code is in
WATCHED = ("src/mono",)  # the Python under these is the code that is served
SCRATCH = "scratch"  # at the top of the checkout, ignored by git: the comments are kept here
PORTS = range(8400, 8900)  # clear of 8321, where a mono serves real data


def containing(folder: Path) -> Path | None:
    """The checkout of mono that a folder is in, or None."""
    for top in (folder, *folder.parents):
        try:
            project = tomllib.loads((top / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if project.get("project", {}).get("name") == "mono" and (top / "src" / "mono").is_dir():
            return top
    return None


def port(root: Path = ROOT) -> int:
    """The port of a checkout: taken from its path, so it is the same every time."""
    return PORTS[int(hashlib.sha256(str(root).encode()).hexdigest(), 16) % len(PORTS)]


def where(root: Path = ROOT) -> tuple[str, str]:
    """The branch that is checked out and the short revision, as git says them now.

    Either is empty when git does not say: no branch is checked out, or there is no git.
    The pages ask each time they are shown, because a pull changes both while this runs.
    """
    return _git(root, "branch", "--show-current"), _git(root, "rev-parse", "--short", "HEAD")


def _git(root: Path, *asked: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *asked],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""

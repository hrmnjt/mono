"""What the tool knows of the checkout it runs from: where it is, its port, its branch."""

import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the top of the checkout
WATCHED = ("src/mono", "tools")  # the Python under these is the code that is served
SCRATCH = "scratch"  # at the top of the checkout, ignored by git: the comments are kept here
PORTS = range(8400, 8900)  # clear of 8321, where a mono serves real data, and of 8322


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

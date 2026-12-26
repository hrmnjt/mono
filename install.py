"""Install mono for real use, apart from this checkout. Run it again to update.

    uv run install.py

What is installed is `main` as the remote has it, never what is checked out
here: a branch that is being worked on must not reach a real data home. The
code, with exactly the dependencies in uv.lock and nothing for development,
goes into an environment of its own, and `mono` is linked onto the PATH.

This is a development tool, like `uv sync`: it fetches from the network, when
you choose to run it. The app it installs still makes no request of any kind,
which is why this file lives outside `src/mono`. It never touches or chooses
a data home: that is `MONO_HOME` and `mono init`, afterwards.
"""

import argparse
import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
REMOTE, BRANCH = "origin", "main"
REVISION_FILE = "mono-revision"  # in the environment: the commit it was installed from


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    parser = argparse.ArgumentParser(description="Install mono's main branch, or update it.")
    parser.add_argument("--to", type=Path, default=data / "mono" / "app", metavar="DIR",
                        help="the environment to install into")  # fmt: skip
    parser.add_argument("--bin", type=Path, default=Path.home() / ".local" / "bin", metavar="DIR",
                        help="where to link the `mono` command")  # fmt: skip
    args = parser.parse_args(argv)
    target = args.to.expanduser().resolve()
    link = args.bin.expanduser().resolve() / "mono"
    if link.exists() and not link.is_symlink():
        print(f"install: {link} is a file, not a link; it was left as it is", file=sys.stderr)
        return 1
    first = not target.exists()

    try:
        revision = fetch_and_install(target)
    except FileNotFoundError as missing:
        print(f"install: `{missing.filename}` was not found, so nothing was installed",
              file=sys.stderr)  # fmt: skip
        return 1
    except subprocess.CalledProcessError as failed:
        print(f"install: `{failed.cmd[0]}` failed, and said why above. The install is not "
              "complete: run this again once that is put right", file=sys.stderr)  # fmt: skip
        return 1

    (target / REVISION_FILE).write_text(revision + "\n", encoding="utf-8")
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        link.unlink()
    link.symlink_to(target / "bin" / "mono")

    print(f"Installed mono at {revision}, from {BRANCH}, in {target}.")
    print(f"`mono` is linked in {link.parent}.")
    if str(link.parent) not in os.environ.get("PATH", "").split(os.pathsep):
        print(f"That folder is not on your PATH: add it, or run {link} by its full name.")
    if first:
        print("It has no data home yet: set MONO_HOME to a folder outside every repository, "
              "then run `mono init`.")  # fmt: skip
    else:
        print("If `mono serve` is running, restart it now: it still runs the code from before.")
    return 0


def fetch_and_install(target: Path) -> str:
    """Fill `target` with the remote's main and its locked dependencies. Returns the commit."""

    def git(*args: str) -> bytes:  # what it prints; a complaint goes to the terminal
        command = ["git", "-C", str(REPO), *args]
        return subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout

    # FETCH_HEAD is what the remote answered just now, however this checkout tracks it.
    git("fetch", "--quiet", REMOTE, BRANCH)
    commit = git("rev-parse", "FETCH_HEAD").decode().strip()
    with tempfile.TemporaryDirectory(prefix="mono-install-") as tree:
        with tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", commit))) as tar:
            tar.extractall(tree, filter="data")
        # uv is told where the environment goes; one that is active here is not it.
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(target)}
        env.pop("VIRTUAL_ENV", None)
        subprocess.run(
            ["uv", "sync", "--locked", "--no-dev", "--no-editable", "--reinstall-package", "mono",
             "--project", tree],
            check=True, env=env,
        )  # fmt: skip
    return commit[:7]


if __name__ == "__main__":
    sys.exit(main())

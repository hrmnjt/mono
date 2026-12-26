"""The installer: what it installs is the remote's `main`, whole, and never the checkout.

`install.py` is a development tool, outside `src/mono`: it runs git and uv, and uv fetches
what the lock file names. These tests run it in throwaway repositories made from this
repository's own files, which read no settings of this machine's and commit as nobody real.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APART = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "mono test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "mono test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **APART},
    )
    return done.stdout.strip()


def install(script: Path, *args: Path | str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True,
        text=True,
        env={**os.environ, **APART, **env},
    )


def files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def a_remote_and_a_checkout(tmp_path: Path) -> tuple[Path, Path]:
    """A remote whose `main` is this repository's files as they are now, and a clone of it."""
    remote, checkout = tmp_path / "remote", tmp_path / "checkout"
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    )
    for name in filter(None, listed.stdout.decode().split("\0")):
        if (REPO / name).is_file():
            (remote / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, remote / name)
    git(remote, "init", "--quiet", "--initial-branch=main")
    git(remote, "add", "--all")
    git(remote, "commit", "--quiet", "--message", "the files of this repository")
    git(tmp_path, "clone", "--quiet", str(remote), str(checkout))
    return remote, checkout


def test_the_installer_installs_the_remotes_main_whole_and_never_the_checkout(tmp_path):
    remote, checkout = a_remote_and_a_checkout(tmp_path)
    source = remote / "src" / "mono"

    # The checkout is on a branch with a commit of its own, and holds an edit not committed.
    git(checkout, "switch", "--quiet", "--create", "work")
    (checkout / "src" / "mono" / "on_a_branch.py").write_text("WHERE = 'a commit on a branch'\n")
    git(checkout, "add", "--all")
    git(checkout, "commit", "--quiet", "--message", "work on a branch")
    with open(checkout / "src" / "mono" / "__init__.py", "a", encoding="utf-8") as handle:
        handle.write("EDITED = 'and not committed'\n")

    # Meanwhile the remote's main has moved on since the checkout was cloned.
    (source / "arrived.py").write_text("WHEN = 'after the checkout was cloned'\n")
    (source / "web" / "static" / "arrived.txt").write_text("a file that is not Python\n")
    git(remote, "add", "--all")
    git(remote, "commit", "--quiet", "--message", "main moves on")

    app, bin_ = tmp_path / "app", tmp_path / "bin"
    done = install(checkout / "install.py", "--to", app, "--bin", bin_)
    assert done.returncode == 0, done.stderr

    python = [str(app / "bin" / "python"), "-c", "import mono; print(mono.__file__)"]
    where = subprocess.run(python, check=True, capture_output=True, text=True).stdout.strip()
    installed = Path(where).parent
    assert app.resolve() in installed.resolve().parents  # a copy of its own, not the checkout
    assert checkout.resolve() not in installed.resolve().parents
    # Whole: every template and static file. The newest main, and neither change made here.
    assert files(installed) == files(source)
    assert [name for name in files(installed) if not name.endswith(".py")]

    link = bin_ / "mono"
    assert link.is_symlink() and link.resolve() == (app / "bin" / "mono").resolve()
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    assert "MONO_HOME" in done.stdout and "mono init" in done.stdout  # what comes next
    assert "not on your PATH" in done.stdout

    # The installed mono runs by itself, on invented data.
    assert subprocess.run([str(link), "--help"], capture_output=True).returncode == 0
    assert subprocess.run([str(link), "demo", str(tmp_path / "demo")]).returncode == 0
    doctor = [str(link), "--home", str(tmp_path / "demo" / "home"), "doctor"]
    assert subprocess.run(doctor, capture_output=True).returncode == 0

    # Run again after main has moved once more: the new code is in, under the same link.
    (source / "arrived.py").write_text("WHEN = 'later still'\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves again")
    again = install(checkout / "install.py", "--to", app, "--bin", bin_)
    assert again.returncode == 0, again.stderr
    assert files(installed) == files(source)
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    assert link.is_symlink() and "restart" in again.stdout
    assert "MONO_HOME" not in again.stdout


def test_the_installer_stops_before_it_changes_anything(tmp_path):
    alone = tmp_path / "alone"  # the installer by itself, in a folder that is no repository
    alone.mkdir()
    shutil.copy2(REPO / "install.py", alone / "install.py")
    app, bin_ = tmp_path / "app", tmp_path / "bin"

    no_remote = install(alone / "install.py", "--to", app, "--bin", bin_)
    assert no_remote.returncode == 1 and "`git` failed" in no_remote.stderr
    (tmp_path / "empty").mkdir()  # a PATH with neither git nor uv on it
    no_git = install(alone / "install.py", "--to", app, "--bin", bin_, PATH=str(tmp_path / "empty"))
    assert no_git.returncode == 1 and "`git` was not found" in no_git.stderr
    assert not app.exists() and not bin_.exists()

    bin_.mkdir()  # a file of that name that is someone's own
    (bin_ / "mono").write_text("not a link\n")
    taken = install(alone / "install.py", "--to", app, "--bin", bin_)
    assert taken.returncode == 1 and "left as it is" in taken.stderr
    assert (bin_ / "mono").read_text() == "not a link\n" and not app.exists()

"""The installer: what it installs is `main` at the address it is given, whole, never a checkout.

`install.sh` is not part of the app: it runs git and uv, and uv fetches what the lock file
names. These tests run it in throwaway repositories made from this repository's own files,
which read no settings of this machine's and commit as nobody real. The address is a folder.
Every run is told where to install, so nothing here reaches this machine's own mono.
"""

import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SH = "/bin/sh"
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


def run(*command: Path | str, script: str | None = None, **env: str) -> subprocess.CompletedProcess:
    """Run a command apart from this machine's settings. `script` is what it reads, if given."""
    return subprocess.run(
        [str(part) for part in command],
        input=script,
        stdin=None if script is not None else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env={**os.environ, **APART, **env},
    )


def places(tmp_path: Path) -> dict[str, str]:
    """Where a run installs, and where it keeps what it fetches: all inside this test's folder."""
    (tmp_path / "tmp").mkdir(exist_ok=True)
    return {
        "MONO_INSTALL_DIR": str(tmp_path / "share" / "mono"),
        "MONO_INSTALL_BIN": str(tmp_path / "bin"),
        "TMPDIR": str(tmp_path / "tmp"),
    }


def files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def package(app: Path) -> Path:
    """Where the mono that an environment holds really is."""
    asked = [str(app / "bin" / "python"), "-c", "import mono; print(mono.__file__)"]
    return Path(subprocess.run(asked, check=True, capture_output=True, text=True).stdout.strip())


def a_remote(tmp_path: Path) -> Path:
    """A repository whose `main` is this repository's files as they are now."""
    remote = tmp_path / "remote"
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
    return remote


def test_the_installer_installs_main_whole_and_never_a_checkout(tmp_path):
    remote, checkout, env = a_remote(tmp_path), tmp_path / "checkout", places(tmp_path)
    source = remote / "src" / "mono"
    share, launcher = Path(env["MONO_INSTALL_DIR"]), Path(env["MONO_INSTALL_BIN"]) / "mono"
    app = share / "app"

    # The checkout is on a branch with a commit of its own, and holds an edit not committed.
    git(tmp_path, "clone", "--quiet", str(remote), str(checkout))
    git(checkout, "switch", "--quiet", "--create", "work")
    (checkout / "src" / "mono" / "on_a_branch.py").write_text("WHERE = 'a commit on a branch'\n")
    git(checkout, "add", "--all")
    git(checkout, "commit", "--quiet", "--message", "work on a branch")
    with open(checkout / "src" / "mono" / "__init__.py", "a", encoding="utf-8") as handle:
        handle.write("EDITED = 'and not committed'\n")

    # Meanwhile main has moved on at the address since the checkout was cloned.
    (source / "arrived.py").write_text("WHEN = 'after the checkout was cloned'\n")
    (source / "web" / "static" / "arrived.txt").write_text("a file that is not Python\n")
    git(remote, "add", "--all")
    git(remote, "commit", "--quiet", "--message", "main moves on")

    # A link is where the launcher goes: it is replaced, and what it pointed at is not.
    launcher.parent.mkdir()
    (tmp_path / "linked").write_text("what a link pointed at\n")
    launcher.symlink_to(tmp_path / "linked")

    done = run(SH, checkout / "install.sh", remote, **env)
    assert done.returncode == 0, done.stderr

    installed = package(app).parent
    assert app.resolve() in installed.resolve().parents  # a copy of its own, in no checkout
    assert checkout.resolve() not in installed.resolve().parents
    # Whole: every template and static file. The newest main, and neither change made here.
    assert files(installed) == files(source)
    assert [name for name in files(installed) if not name.endswith(".py")]
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    assert (share / "source").read_text().strip() == str(remote)
    assert (share / "install.sh").read_bytes() == (remote / "install.sh").read_bytes()
    assert "MONO_HOME" in done.stdout and "mono init" in done.stdout  # what comes next
    assert "not on your PATH" in done.stdout
    assert not list((tmp_path / "tmp").glob("mono-install.*"))  # the clone it made is gone

    # The launcher is the mono command, and it runs the app, on invented data here.
    assert launcher.is_file() and not launcher.is_symlink() and os.access(launcher, os.X_OK)
    assert (tmp_path / "linked").read_text() == "what a link pointed at\n"
    helped = run(launcher, "--help")
    assert helped.returncode == 0 and "usage: mono" in helped.stdout
    assert run(launcher, "demo", tmp_path / "demo").returncode == 0
    assert run(launcher, "--home", tmp_path / "demo" / "home", "doctor").returncode == 0

    # `mono update` is the installer again. Main has moved, and nobody says the address or
    # the places: the launcher knows its own, whatever the surroundings say.
    (source / "arrived.py").write_text("WHEN = 'later still'\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves again")
    assert str(share) in launcher.read_text() and str(launcher.parent) in launcher.read_text()
    elsewhere = {"MONO_INSTALL_DIR": str(tmp_path / "no"), "MONO_INSTALL_BIN": str(tmp_path / "no")}
    updated = run(launcher, "update", **{**env, **elsewhere})
    assert updated.returncode == 0, updated.stderr
    assert files(installed) == files(source) and not (tmp_path / "no").exists()
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    assert "restart" in updated.stdout and "MONO_HOME" not in updated.stdout

    # From a file with no address, the remembered one is used. Main's installer has changed
    # as well: the copy kept for `mono update` is main's own, and the launcher still works.
    with open(remote / "install.sh", "a", encoding="utf-8") as handle:
        handle.write("# a later installer\n")
    (source / "arrived.py").write_text("WHEN = 'and once more'\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves once more")
    again = run(SH, checkout / "install.sh", **env)
    assert again.returncode == 0, again.stderr
    assert files(installed) == files(source)
    assert (share / "install.sh").read_bytes() == (remote / "install.sh").read_bytes()
    assert run(launcher, "--help").returncode == 0
    assert not list((tmp_path / "tmp").glob("mono-install.*"))


def test_the_piped_form_installs_the_same(tmp_path):
    remote, env = a_remote(tmp_path), places(tmp_path)
    share, launcher = Path(env["MONO_INSTALL_DIR"]), Path(env["MONO_INSTALL_BIN"]) / "mono"
    script = (remote / "install.sh").read_text(encoding="utf-8")

    # A download that was cut off does nothing, wherever it stopped.
    lines = script.splitlines(keepends=True)
    cuts = ["".join(lines[:n]) for n in range(len(lines))]
    cuts += [script[: len(script) - n] for n in range(2, len(lines[-1]))]  # inside the last line
    for cut in cuts:
        run(SH, "-s", "--", remote, script=cut, **env)
        assert not share.exists() and not launcher.parent.exists()

    done = run(SH, "-s", "--", remote, script=script, **env)
    assert done.returncode == 0, done.stderr
    assert files(package(share / "app").parent) == files(remote / "src" / "mono")
    assert (share / "source").read_text().strip() == str(remote)
    helped = run(launcher, "--help")
    assert helped.returncode == 0 and "usage: mono" in helped.stdout


def test_the_installer_stops_before_it_changes_anything(tmp_path):
    env, script = places(tmp_path), REPO / "install.sh"
    share, bin_ = Path(env["MONO_INSTALL_DIR"]), Path(env["MONO_INSTALL_BIN"])
    (tmp_path / "empty").mkdir()
    (tmp_path / "git-only").mkdir()
    (tmp_path / "git-only" / "git").symlink_to(shutil.which("git"))
    (tmp_path / "not-a-repository").mkdir()

    for said, argv, extra in (
        ("say where the repository is", [], {}),  # no address, and none remembered
        ("one address at most", ["one", "two"], {}),
        ("`git` was not found", ["anywhere"], {"PATH": str(tmp_path / "empty")}),
        ("`uv` was not found", ["anywhere"], {"PATH": str(tmp_path / "git-only")}),
        ("`git` could not fetch main", [tmp_path / "not-a-repository"], {}),
    ):
        refused = run(SH, script, *argv, **{**env, **extra})
        assert refused.returncode == 1 and said in refused.stderr, refused.stderr
        assert not share.exists() and not bin_.exists()
        assert not list((tmp_path / "tmp").glob("mono-install.*"))

    bin_.mkdir()  # a file of that name that is someone's own
    (bin_ / "mono").write_text("#!/bin/sh\necho not the launcher\n")
    taken = run(SH, script, tmp_path / "not-a-repository", **env)
    assert taken.returncode == 1 and "left as it is" in taken.stderr
    assert (bin_ / "mono").read_text() == "#!/bin/sh\necho not the launcher\n"
    assert not share.exists()

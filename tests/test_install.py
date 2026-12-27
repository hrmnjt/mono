"""The installer: what it installs is `main`, whole, never a checkout.

`install.sh` is not part of the app: it runs git and uv, and uv fetches what the lock file
names. These tests run it in throwaway repositories made from this repository's own files,
which read no settings of this machine's and commit as nobody real. Every run is told where
to take `main` from, a folder, and where to install, so nothing here fetches from the real
repository or reaches this machine's own mono.
"""

import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import asked_of

REPO = Path(__file__).resolve().parents[1]
SH = "/bin/sh"


def kept_by_uv() -> dict[str, str]:
    """Where uv keeps what it has fetched, and its Pythons, asked before any test runs.

    Both are under the user's own folder, and for the length of a test that folder is a
    temp folder (see conftest). Without these, every install here would fetch it all again.
    """
    if shutil.which("uv") is None:
        return {}  # the tests that need it say so
    said = {}
    for name, asked in (
        ("UV_CACHE_DIR", ["cache", "dir"]),
        ("UV_PYTHON_INSTALL_DIR", ["python", "dir"]),
    ):
        done = subprocess.run(["uv", *asked], capture_output=True, text=True, check=False)
        if done.returncode == 0 and done.stdout.strip():
            said[name] = done.stdout.strip()
    return said


APART = {
    **kept_by_uv(),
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


def run(
    *command: Path | str, script: str | None = None, cwd: Path | None = None, **env: str | None
) -> subprocess.CompletedProcess:
    """Run a command apart from this machine's settings. `script` is what it reads, if given.

    A variable given as None is one the command does not get, whatever this machine has set.
    """
    around = {**os.environ, **APART, **env}
    return subprocess.run(
        [str(part) for part in command],
        input=script,
        stdin=None if script is not None else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        cwd=cwd,
        env={name: value for name, value in around.items() if value is not None},
    )


def places(tmp_path: Path, remote: Path) -> dict[str, str]:
    """Where a run takes `main` from, installs, and keeps what it fetches: all in this test."""
    (tmp_path / "tmp").mkdir(exist_ok=True)
    return {
        "MONO_INSTALL_FROM": str(remote),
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


def tracked() -> list[str]:
    """Every file of this repository as it is now, by name: committed or not, never ignored."""
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    )
    return [name for name in listed.stdout.decode().split("\0") if name and (REPO / name).is_file()]


def a_remote(tmp_path: Path) -> Path:
    """A repository whose `main` is this repository's files as they are now."""
    remote = tmp_path / "remote"
    for name in tracked():
        (remote / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, remote / name)
    git(remote, "init", "--quiet", "--initial-branch=main")
    git(remote, "add", "--all")
    git(remote, "commit", "--quiet", "--message", "the files of this repository")
    return remote


def named() -> str:
    """The repository the installer names: the one line of it that says where mono lives."""
    [address] = re.findall(r"^REPOSITORY=(\S+)$", (REPO / "install.sh").read_text(), re.MULTILINE)
    return address


def a_tool_that_only_notes(folder: Path, name: str, code: int) -> Path:
    """A stand-in for a program: it notes where it was run and what it was asked, in $NOTED."""
    folder.mkdir()
    tool = folder / name
    tool.write_text(f'#!/bin/sh\n{{ pwd; printf "%s\\n" "$@"; }} >"$NOTED"\nexit {code}\n')
    tool.chmod(0o755)
    return folder


def test_the_installer_installs_main_whole_and_never_a_checkout(tmp_path, launchd):
    remote, checkout = a_remote(tmp_path), tmp_path / "checkout"
    env, source = places(tmp_path, remote), remote / "src" / "mono"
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

    # Meanwhile main has moved on since the checkout was cloned.
    (source / "arrived.py").write_text("WHEN = 'after the checkout was cloned'\n")
    (source / "web" / "static" / "arrived.txt").write_text("a file that is not Python\n")
    git(remote, "add", "--all")
    git(remote, "commit", "--quiet", "--message", "main moves on")

    # A link is where the launcher goes: it is replaced, and what it pointed at is not.
    launcher.parent.mkdir()
    (tmp_path / "linked").write_text("what a link pointed at\n")
    launcher.symlink_to(tmp_path / "linked")

    done = run(SH, checkout / "install.sh", **env)
    assert done.returncode == 0, done.stderr

    installed = package(app).parent
    assert app.resolve() in installed.resolve().parents  # a copy of its own, in no checkout
    assert checkout.resolve() not in installed.resolve().parents
    # Whole: every template and static file. The newest main, and neither change made here.
    assert files(installed) == files(source)
    assert [name for name in files(installed) if not name.endswith(".py")]
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    assert (share / "install.sh").read_bytes() == (remote / "install.sh").read_bytes()
    assert sorted(kept.name for kept in share.iterdir()) == ["app", "install.sh"]
    assert "mono init" in done.stdout and "~/.local/share/mono-data" in done.stdout  # what is next
    assert "not on your PATH" in done.stdout
    assert 'Set that for "mono update" too' in done.stdout  # it came from somewhere else
    assert not list((tmp_path / "tmp").glob("mono-install.*"))  # the clone it made is gone

    # The launcher is the mono command, and it runs the app, on invented data here.
    assert launcher.is_file() and not launcher.is_symlink() and os.access(launcher, os.X_OK)
    assert (tmp_path / "linked").read_text() == "what a link pointed at\n"
    assert run(SH, "-n", launcher).returncode == 0
    helped = run(launcher, "--help")
    assert helped.returncode == 0 and "usage: mono" in helped.stdout
    alone = run(launcher)  # `mono` with nothing after it shows the same, and is no mistake
    assert alone.returncode == 0 and alone.stdout == helped.stdout
    assert run(launcher, "demo", tmp_path / "demo").returncode == 0
    assert run(launcher, "--home", tmp_path / "demo" / "home", "doctor").returncode == 0

    # An installed mono has one default data home, under the user's own folder: here a temp
    # folder. Nothing makes it but `mono init`, and from then on no folder need be named.
    default = Path(os.environ["HOME"]) / ".local" / "share" / "mono-data"
    assert tmp_path in default.parents and not default.exists()
    assert run(launcher, "doctor").returncode == 2
    assert run(launcher, "init").returncode == 0 and (default / "config.toml").is_file()
    assert run(launcher, "doctor").returncode == 0
    assert run(launcher, "doctor", XDG_DATA_HOME=str(tmp_path / "xdg")).returncode == 0
    assert not (tmp_path / "xdg").exists()

    # `mono update` is the installer again. Main has moved, and nobody says the places: the
    # launcher knows its own, whatever the surroundings say.
    (source / "arrived.py").write_text("WHEN = 'later still'\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves again")
    assert str(share) in launcher.read_text() and str(launcher.parent) in launcher.read_text()
    elsewhere = {"MONO_INSTALL_DIR": str(tmp_path / "no"), "MONO_INSTALL_BIN": str(tmp_path / "no")}
    updated = run(launcher, "update", **{**env, **elsewhere})
    assert updated.returncode == 0, updated.stderr
    assert files(installed) == files(source) and not (tmp_path / "no").exists()
    assert (app / "mono-revision").read_text().strip() == git(remote, "rev-parse", "main")[:7]
    # No service was running, so none was started and none was set up: it says to restart.
    assert "restart it now" in updated.stdout and "mono init" not in updated.stdout
    assert asked_of(launchd) == [] and not (Path(os.environ["HOME"]) / "Library").exists()

    # Where `main` came from is not remembered. With nothing said, an update asks for the
    # repository the installer names: a git that only notes what it was asked shows that.
    (source / "arrived.py").write_text("WHEN = 'and not fetched'\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves, and is not asked")
    before, noted = files(installed), tmp_path / "noted"
    aside = a_tool_that_only_notes(tmp_path / "aside", "git", code=1)
    path = f"{aside}{os.pathsep}{os.environ['PATH']}"
    unsaid = {**env, "MONO_INSTALL_FROM": None, "PATH": path, "NOTED": str(noted)}
    for command in ([launcher, "update"], [SH, checkout / "install.sh"]):
        noted.unlink(missing_ok=True)
        refused = run(*command, **unsaid)
        assert refused.returncode == 1 and "could not fetch main" in refused.stderr
        asked = noted.read_text().splitlines()[1:]
        assert asked[0] == "clone" and named() in asked and str(remote) not in asked
        assert files(installed) == before

    # Main's installer has changed as well: the copy kept for `mono update` is main's own,
    # and the launcher still works. By now launchd keeps this mono running, so the update
    # starts it again on the new code, and says that it did.
    assert run(launcher, "server", "restart").returncode == 0
    asked_of(launchd)
    with open(remote / "install.sh", "a", encoding="utf-8") as handle:
        handle.write("# a later installer\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves once more")
    again = run(SH, checkout / "install.sh", **env)
    assert again.returncode == 0, again.stderr
    assert "mono     started again: running" in again.stdout
    assert "restart it now" not in again.stdout
    assert asked_of(launchd) == [f"kickstart -k gui/{os.getuid()}/com.hrmnjt.mono"]
    assert files(installed) == files(source)
    assert (share / "install.sh").read_bytes() == (remote / "install.sh").read_bytes()
    assert run(launcher, "--help").returncode == 0
    assert not list((tmp_path / "tmp").glob("mono-install.*"))


def test_the_piped_form_installs_the_same(tmp_path):
    remote = a_remote(tmp_path)
    env = places(tmp_path, remote)
    share, launcher = Path(env["MONO_INSTALL_DIR"]), Path(env["MONO_INSTALL_BIN"]) / "mono"
    script = (remote / "install.sh").read_text(encoding="utf-8")

    # A download that was cut off does nothing, wherever it stopped.
    lines = script.splitlines(keepends=True)
    cuts = ["".join(lines[:n]) for n in range(len(lines))]
    cuts += [script[: len(script) - n] for n in range(2, len(lines[-1]))]  # inside the last line
    for cut in cuts:
        run(SH, script=cut, **env)
        assert not share.exists() and not launcher.parent.exists()

    done = run(SH, script=script, **env)
    assert done.returncode == 0, done.stderr
    assert files(package(share / "app").parent) == files(remote / "src" / "mono")
    helped = run(launcher, "--help")
    assert helped.returncode == 0 and "usage: mono" in helped.stdout


def test_the_installer_stops_before_it_changes_anything(tmp_path):
    (tmp_path / "not-a-repository").mkdir()
    env, script = places(tmp_path, tmp_path / "not-a-repository"), REPO / "install.sh"
    share, bin_ = Path(env["MONO_INSTALL_DIR"]), Path(env["MONO_INSTALL_BIN"])
    (tmp_path / "empty").mkdir()
    (tmp_path / "git-only").mkdir()
    (tmp_path / "git-only" / "git").symlink_to(shutil.which("git"))

    for said, argv, extra in (
        ("it takes no arguments", ["somewhere"], {}),  # what to install is not asked
        ("it takes no arguments", ["preview", "somewhere"], {}),
        ("mono is not installed", ["preview"], {}),  # the preview goes beside an install
        ("`git` was not found", [], {"PATH": str(tmp_path / "empty")}),
        ("`uv` was not found", [], {"PATH": str(tmp_path / "git-only")}),
        ("`git` could not fetch main", [], {}),
    ):
        refused = run(SH, script, *argv, **{**env, **extra})
        assert refused.returncode == 1 and said in refused.stderr, refused.stderr
        assert not share.exists() and not bin_.exists()
        assert not list((tmp_path / "tmp").glob("mono-install.*"))

    bin_.mkdir()  # a file of that name that is someone's own
    (bin_ / "mono").write_text("#!/bin/sh\necho not the launcher\n")
    taken = run(SH, script, **env)
    assert taken.returncode == 1 and "left as it is" in taken.stderr
    assert (bin_ / "mono").read_text() == "#!/bin/sh\necho not the launcher\n"
    assert not share.exists()


# A uv that starts nothing. It notes where it was run, whether it was told where a data
# home is, and what it was asked. Asked for `real`, it also notes what the copy held then.
A_UV_THAT_ONLY_NOTES = """#!/bin/sh
{ pwd; printf '%s\\n' "${MONO_HOME-no MONO_HOME}" "$@"; } >"$NOTED"
if [ "${5-}" = real ]; then
    ls "$6" >"$NOTED.held"
    cat "$6/config.toml" >"$NOTED.settings"
    cat "$6/kept-by" >"$NOTED.keeper"
fi
exit "${UV_LEAVES_WITH-0}"
"""


def a_checkout_of_nothing(folder: Path, project: str = "mono", tool: bool = True) -> Path:
    """A folder the launcher takes for a checkout of mono. It holds no code at all."""
    (folder / "docs" / "deep").mkdir(parents=True)
    (folder / "src" / "mono").mkdir(parents=True)
    (folder / "pyproject.toml").write_text(f'[project]\nname = "{project}"\n')
    if tool:
        (folder / "tools" / "dev").mkdir(parents=True)
        (folder / "tools" / "dev" / "__main__.py").write_text("")
    return folder


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> SimpleNamespace:
    """One install of this repository's files as they are now, for the tests of the launcher.

    They only type words at it, so one will do for them all. It is made with the user's
    own folder in a temp folder, as every test here runs.
    """
    base = tmp_path_factory.mktemp("installed")
    remote = a_remote(base)
    env = places(base, remote)
    done = run(SH, remote / "install.sh", **env, HOME=str(base / "user"))
    assert done.returncode == 0, done.stderr
    return SimpleNamespace(
        remote=remote,
        launcher=Path(env["MONO_INSTALL_BIN"]) / "mono",
        share=Path(env["MONO_INSTALL_DIR"]),
    )


class Typed:
    """`mono WORDS` typed in a folder, with an installed mono and a uv that only notes."""

    def __init__(self, tmp_path: Path, launcher: Path) -> None:
        self.launcher = launcher
        (tmp_path / "tmp").mkdir()
        (tmp_path / "aside").mkdir()
        (tmp_path / "aside" / "uv").write_text(A_UV_THAT_ONLY_NOTES)
        (tmp_path / "aside" / "uv").chmod(0o755)
        self.noted = tmp_path / "noted"
        self.path = f"{tmp_path / 'aside'}{os.pathsep}{os.environ['PATH']}"
        self.copy = tmp_path / "tmp" / f"mono-dev-real-{os.getuid()}"  # under TMPDIR

    def __call__(self, where: Path, *words: str, **env: str | None):
        """What came of it, and what uv noted: None when uv was not run."""
        for left in self.noted.parent.glob("noted*"):
            left.unlink()
        around = {"PATH": self.path, "NOTED": str(self.noted), "TMPDIR": str(self.copy.parent)}
        done = run(self.launcher, *words, cwd=where, **(around | env))
        return done, self.noted.read_text().splitlines() if self.noted.exists() else None

    def a_home(self, tmp_path: Path) -> Path:
        """An invented data home, standing in for a real one. It names a tunnel host."""
        assert run(self.launcher, "demo", tmp_path / "stand-in").returncode == 0
        home = tmp_path / "stand-in" / "home"
        settings = (home / "config.toml").read_text()
        (home / "config.toml").write_text(
            settings.replace('host = ""', 'host = "mono.example.com"')
        )
        assert run(self.launcher, "tasks", "import", "--apply", MONO_HOME=str(home)).returncode == 0
        return home


def test_mono_dev_is_the_tool_of_the_checkout_it_is_typed_in(tmp_path, installed):
    typed = Typed(tmp_path, installed.launcher)
    checkout = a_checkout_of_nothing(tmp_path / "checkout")
    unlike = a_checkout_of_nothing(tmp_path / "unlike", project="other")
    before = a_checkout_of_nothing(tmp_path / "before", tool=False)
    bare = tmp_path / "bare"  # a project of that name with no code beside it is not a checkout
    bare.mkdir()
    (bare / "pyproject.toml").write_text('[project]\nname = "mono"\n')
    with open(unlike / "pyproject.toml", "a", encoding="utf-8") as project:
        project.write('\n[tool.x]\nname = "mono"\n')

    # From any folder of a checkout: that checkout's tool, run there with uv, and never
    # told where a data home is, whatever the surroundings say.
    for where in (checkout, checkout / "docs" / "deep", checkout / "src" / "mono"):
        for words in ((), ("check",), ("--port", "9")):
            done, asked = typed(where, "dev", *words, MONO_HOME="/somewhere/a-data-home")
            assert done.returncode == 0, done.stderr
            assert Path(asked[0]).resolve() == checkout.resolve()
            assert asked[1] == "no MONO_HOME"
            assert asked[2:] == ["run", "python", "-m", "tools.dev", *words]
    done, _ = typed(checkout, "dev", UV_LEAVES_WITH="7")
    assert done.returncode == 7  # how the tool left is how this leaves

    # Outside a checkout it says so. Nothing is run, and the app is not asked either.
    for where in (unlike, unlike / "docs" / "deep", bare, tmp_path):
        for words in (("dev",), ("dev", "check"), ("dev", "real"), ("dev", "--help")):
            done, asked = typed(where, *words)
            assert asked is None and done.stdout == ""
            assert done.returncode == 2 and "not inside a checkout of mono" in done.stderr
    done, asked = typed(before / "docs", "dev")  # a checkout from before there was a tool
    assert asked is None and done.returncode == 2 and "from before the tool" in done.stderr

    # `dev` is the only word that reaches a checkout. Every other one is the installed app,
    # `server` among them: the app's own command, whatever folder it is typed in.
    for words in ("--help", "--debug serve --help", "server --help"):
        done, asked = typed(checkout, *words.split())
        assert asked is None
        assert done.returncode == 0 and "usage: mono" in done.stdout
    done, asked = typed(checkout, "server")
    assert asked is None and done.returncode == 1 and "mono     not set up" in done.stdout

    # With no uv to run a checkout with, it says so and starts nothing.
    (tmp_path / "few").mkdir()
    for tool in ("sed", "grep", "id", "rm", "cat"):  # what the launcher itself uses
        (tmp_path / "few" / tool).symlink_to(shutil.which(tool))
    done = run(typed.launcher, "dev", cwd=checkout, PATH=str(tmp_path / "few"))
    assert done.returncode == 1 and "uv was not found" in done.stderr


def test_mono_dev_real_gives_the_tool_a_copy_and_removes_it_afterwards(tmp_path, installed):
    typed = Typed(tmp_path, installed.launcher)
    checkout = a_checkout_of_nothing(tmp_path / "checkout")
    home = typed.a_home(tmp_path)
    before = files(home)

    done, asked = typed(checkout / "docs", "dev", "real", "--port", "9", MONO_HOME=str(home))
    assert done.returncode == 0, done.stderr
    assert Path(asked[0]).resolve() == checkout.resolve()
    assert asked[1] == "no MONO_HOME"  # the tool is given the copy, and nothing else
    assert asked[2:] == ["run", "python", "-m", "tools.dev", "real", str(typed.copy), "--port", "9"]
    assert str(home) not in "\n".join(asked) + done.stdout + done.stderr

    # While the tool ran, the copy was there: whole, marked, and naming no tunnel host.
    held = (tmp_path / "noted.held").read_text().split()
    assert held == ["config.toml", "copy.txt", "kept-by", "mono.db"]
    settings = (tmp_path / "noted.settings").read_text()
    assert "[notes]" in settings and "tunnel" not in settings and "example.com" not in settings
    assert (tmp_path / "noted.keeper").read_text().strip().isdigit()
    # Afterwards it is gone, and the data home is as it was, to the byte.
    assert not typed.copy.exists()
    assert files(home) == before and "mono.example.com" in (home / "config.toml").read_text()

    # However the tool leaves, the copy goes, and the launcher leaves the same way.
    done, _ = typed(checkout, "dev", "real", MONO_HOME=str(home), UV_LEAVES_WITH="7")
    assert done.returncode == 7 and not typed.copy.exists()

    # With a slash at the end of the temp folder's name, as macOS writes it.
    done, asked = typed(checkout, "dev", "real", MONO_HOME=str(home), TMPDIR=f"{tmp_path / 'tmp'}/")
    assert done.returncode == 0 and asked[7] == str(typed.copy)

    # With no data home to copy, the installed mono says so, and no tool is run.
    done, asked = typed(checkout, "dev", "real", MONO_HOME=str(tmp_path / "no-such-home"))
    assert asked is None and done.returncode == 1
    assert "not a mono data home" in done.stderr and "could not make the copy" in done.stderr
    assert not typed.copy.exists()
    done, asked = typed(checkout, "dev", "real")  # none named, and no default one made yet
    assert asked is None and done.returncode == 1 and not typed.copy.exists()


def test_a_copy_that_was_left_behind_is_removed_and_one_in_use_is_not(tmp_path, installed):
    typed = Typed(tmp_path, installed.launcher)
    checkout = a_checkout_of_nothing(tmp_path / "checkout")
    home = typed.a_home(tmp_path)

    def leave_a_copy(keeper: str | None) -> None:
        typed.copy.mkdir(parents=True, exist_ok=True)
        (typed.copy / "mono.db").write_text("left behind")
        if keeper is not None:
            (typed.copy / "kept-by").write_text(keeper)

    gone = subprocess.Popen(["true"])
    gone.wait()  # a launcher that is no longer there
    for keeper in (None, str(gone.pid), "not a number"):
        for words in (("dev",), ("dev", "real")):
            leave_a_copy(keeper)
            done, asked = typed(checkout, *words, MONO_HOME=str(home))
            assert done.returncode == 0 and asked is not None, done.stderr
            assert not typed.copy.exists()  # removed as it started, or when it was done

    leave_a_copy(str(os.getpid()))  # a `mono dev real` that is running now, in another terminal
    done, asked = typed(checkout, "dev", MONO_HOME=str(home))
    assert done.returncode == 0 and asked is not None  # `mono dev` goes on beside it
    assert (typed.copy / "mono.db").read_text() == "left behind"
    done, asked = typed(checkout, "dev", "real", MONO_HOME=str(home))
    assert asked is None and done.returncode == 1 and "running already" in done.stderr
    assert (typed.copy / "mono.db").read_text() == "left behind"  # and the one in use stands


def test_mono_update_preview_makes_a_clone_of_main_and_follows_main_when_it_is_typed(
    tmp_path, installed, launchd
):
    typed = Typed(tmp_path, installed.launcher)
    (tmp_path / "main").mkdir()
    remote, clone = a_remote(tmp_path / "main"), installed.share / "preview"
    mark, preview = clone / ".git" / "made-by-mono-update-preview", "com.hrmnjt.mono-preview"
    said = {"MONO_INSTALL_FROM": str(remote)}
    assert not clone.exists()
    try:
        # The first time: a clone of main, marked as this command's own, and an environment
        # for it made by uv in the clone. Nothing is started, and it says what comes next.
        done, asked = typed(tmp_path, "update", "preview", **said)
        assert done.returncode == 0, done.stderr
        assert git(clone, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert mark.is_file() and git(clone, "status", "--porcelain") == ""
        assert Path(asked[0]).resolve() == clone.resolve() and asked[2:] == ["sync", "--locked"]
        assert f"The preview is main at {git(remote, 'rev-parse', 'main')[:7]}" in done.stdout
        for next_step in ("mono server restart", "127.0.0.1:8322", "preview under [tunnel]"):
            assert next_step in done.stdout
        assert asked_of(launchd) == [] and not (Path(os.environ["HOME"]) / "Library").exists()
        assert sorted(kept.name for kept in installed.share.iterdir()) == [
            "app",
            "install.sh",
            "preview",
        ]

        # Main moves on. The clone follows when this is typed again: what was changed in it
        # goes, and what git ignores there stays, as the comments made on its pages do.
        (remote / "src" / "mono" / "arrived.py").write_text("WHEN = 'after the clone'\n")
        git(remote, "add", "--all")
        git(remote, "commit", "--quiet", "--message", "main moves on")
        (clone / "README.md").write_text("changed in the clone\n")
        (clone / "scratch").mkdir()
        (clone / "scratch" / "comments.jsonl").write_text("kept\n")
        assert git(clone, "rev-parse", "HEAD") != git(remote, "rev-parse", "main")
        done, asked = typed(tmp_path, "update", "preview", **said)
        assert done.returncode == 0, done.stderr
        assert git(clone, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert (clone / "src" / "mono" / "arrived.py").is_file()
        assert (clone / "README.md").read_bytes() == (remote / "README.md").read_bytes()
        assert (clone / "scratch" / "comments.jsonl").read_text() == "kept\n"
        assert asked[2:] == ["sync", "--locked"]
        assert "It is not running." in done.stdout and "preview under [tunnel]" not in done.stdout
        assert asked_of(launchd) == []

        # Once `mono server` keeps it running, an update of it starts it again.
        done, _ = typed(tmp_path, "server", "restart")
        assert done.returncode == 0 and "preview  started: running" in done.stdout, done.stderr
        asked_of(launchd)
        done, _ = typed(tmp_path, "update", "preview", **said)
        assert done.returncode == 0 and "preview  started again: running" in done.stdout
        assert asked_of(launchd) == [f"kickstart -k gui/{os.getuid()}/{preview}"]

        # When uv fails it says so, and the clone is main's all the same.
        done, _ = typed(tmp_path, "update", "preview", UV_LEAVES_WITH="7", **said)
        assert done.returncode == 1 and "`uv` failed" in done.stderr
        assert asked_of(launchd) == []

        # Only the clone this made, of that repository, is ever thrown away for main.
        (clone / "README.md").write_text("changed in the clone\n")
        head = git(clone, "rev-parse", "HEAD")
        for spoil, mend, env in (
            (mark.unlink, lambda: mark.write_text(""), said),  # not marked as its own
            (lambda: None, lambda: None, {"MONO_INSTALL_FROM": str(tmp_path)}),  # another's
        ):
            spoil()
            done, asked = typed(tmp_path, "update", "preview", **env)
            assert done.returncode == 1 and "is not the preview that this made" in done.stderr
            assert asked is None and git(clone, "rev-parse", "HEAD") == head
            assert (clone / "README.md").read_text() == "changed in the clone\n"
            mend()
        shutil.rmtree(clone)
        for stands_there in (lambda: clone.mkdir(), lambda: clone.symlink_to(tmp_path / "main")):
            stands_there()  # a folder of someone's own, and a link to somewhere else
            done, asked = typed(tmp_path, "update", "preview", **said)
            assert done.returncode == 1 and "is not the preview that this made" in done.stderr
            assert asked is None and (remote / "README.md").is_file()
            clone.unlink() if clone.is_symlink() else clone.rmdir()

        done, _ = typed(tmp_path, "update", "something", **said)
        assert done.returncode == 1 and "or the one word preview" in done.stderr
    finally:
        if clone.is_symlink():
            clone.unlink()
        shutil.rmtree(clone, ignore_errors=True)  # the install is shared by these tests


def ask(port: int, path: str) -> tuple[int, str]:
    """One request to a server on this machine's own address: the status, and the page."""
    asking = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        asking.request("GET", path)
        answer = asking.getresponse()
        return answer.status, answer.read().decode()
    finally:
        asking.close()


def test_mono_dev_real_serves_the_copy_and_no_value_reaches_the_terminal_or_the_checkout(
    tmp_path, installed
):
    """The real thing: an installed mono, a checkout of this code, and uv as it is."""
    launcher, checkout = installed.launcher, tmp_path / "checkout"
    (tmp_path / "tmp").mkdir()
    copy = tmp_path / "tmp" / f"mono-dev-real-{os.getuid()}"
    git(tmp_path, "clone", "--quiet", str(installed.remote), str(checkout))

    # The data home that stands in for a real one: invented, with marks in every value.
    assert run(launcher, "demo", tmp_path / "stand-in").returncode == 0
    home = tmp_path / "stand-in" / "home"
    assert run(launcher, "tasks", "import", "--apply", MONO_HOME=str(home)).returncode == 0
    marks = ("mzqleaktext", "mzqleakline", "mzqleaktag", "mzqleakfile", "mzqleakphrase")
    before = files(home)
    assert b"mzqleaktext" in before["mono.db"]

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    around = {**os.environ, **APART, "TMPDIR": str(tmp_path / "tmp"), "PYTHONUNBUFFERED": "1"}
    around["MONO_HOME"] = str(home)
    around["MONO_DEV_HOST"] = "preview.example.com"  # set for a preview: a copy ignores it
    tool = subprocess.Popen(
        [str(launcher), "dev", "real", "--port", str(port)],
        cwd=checkout / "docs",
        env=around,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,  # a terminal of its own, so that Ctrl+C can be pressed in it
    )
    said: list[str] = []
    reader = threading.Thread(
        target=lambda: said.extend(iter(tool.stdout.readline, "")), daemon=True
    )
    reader.start()
    try:
        until = time.monotonic() + 180  # uv makes the checkout's environment the first time
        while not any(f"http://127.0.0.1:{port}/" in line for line in said):
            assert tool.poll() is None and time.monotonic() < until, said
            time.sleep(0.1)
        assert any("A copy of your real tasks" in line for line in said)
        assert sorted(path.name for path in copy.iterdir())[:3] == [
            "config.toml",
            "copy.txt",
            "kept-by",
        ]

        status, page = 0, ""
        while status != 200:  # the line is printed a moment before the server listens
            assert tool.poll() is None and time.monotonic() < until, said
            try:
                status, page = ask(port, "/comb")
            except OSError:
                time.sleep(0.1)
        assert "mzqleaktext" in page and "/dev/static/dev.js" in page  # the tasks, and the strip
        assert json.loads(ask(port, "/dev/about")[1])["data"] == "copy"
        assert ask(port, "/dev/comments")[0] == 404
        assert ask(port, "/nowhere/mzqleakpath?mzqleakquery=1")[0] == 404
    finally:
        os.killpg(tool.pid, signal.SIGINT)  # Ctrl+C in its terminal
        try:
            code = tool.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(tool.pid, signal.SIGKILL)
            code = tool.wait()
        reader.join(timeout=5)

    assert code == 130 and not copy.exists()  # the copy went as it stopped
    terminal = "".join(said)
    assert "/{page}" in terminal and " 404 " in terminal  # mono's own line for each request
    assert not any(mark in terminal for mark in marks) and "Traceback" not in terminal
    assert str(home) not in terminal and "example.com" not in terminal
    assert files(home) == before  # the data home was read, and not written
    # Nothing of the data is in the checkout. No file that git follows was changed or
    # added, and all it ignores there is uv's environment and what Python keeps of the
    # code: no comments folder, no store, no log.
    assert not (checkout / "scratch").exists()
    assert git(checkout, "status", "--porcelain") == ""
    ignored = [
        line[3:] for line in git(checkout, "status", "--porcelain", "--ignored").splitlines()
    ]
    assert ignored and all(
        name.startswith(".venv") or name.endswith("__pycache__/") for name in ignored
    ), ignored


def test_the_readme_s_install_line_fetches_the_installer_of_the_repository_it_names():
    _, owner, name = named().removeprefix("https://").split("/")
    script, readme = (REPO / "install.sh").read_text(), (REPO / "README.md").read_text()
    assert script.count("\nREPOSITORY=") == 1  # one constant, which a fork changes
    assert "${MONO_INSTALL_FROM:-$REPOSITORY}" in script  # and the one way to say another
    [line] = [line for line in readme.splitlines() if line.startswith("curl ")]
    assert (
        line == f"curl -fsSL https://raw.githubusercontent.com/{owner}/{name}/main/install.sh | sh"
    )

"""The installer: what it installs is `main`, whole, never a checkout.

`install.sh` is not part of the app: it runs git and uv, and uv fetches what the lock file
names. These tests run it in throwaway repositories made from this repository's own files,
which read no settings of this machine's and commit as nobody real. Every run is told where
to take `main` from, a folder, and where to install, so nothing here fetches from the real
repository or reaches this machine's own mono.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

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


def test_the_installer_installs_main_whole_and_never_a_checkout(tmp_path):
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
    assert "restart" in updated.stdout and "mono init" not in updated.stdout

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
    # and the launcher still works.
    with open(remote / "install.sh", "a", encoding="utf-8") as handle:
        handle.write("# a later installer\n")
    git(remote, "commit", "--quiet", "--all", "--message", "main moves once more")
    again = run(SH, checkout / "install.sh", **env)
    assert again.returncode == 0, again.stderr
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


def test_mono_dev_typed_in_a_checkout_is_that_checkout_and_anywhere_else_the_app(tmp_path):
    remote = a_remote(tmp_path)
    env = places(tmp_path, remote)
    launcher = Path(env["MONO_INSTALL_BIN"]) / "mono"
    done = run(SH, remote / "install.sh", **env)
    assert done.returncode == 0, done.stderr

    # Folders that are, and are not, a checkout of mono. None of them holds any code.
    mono = '[project]\nname = "mono"\n'
    other = '[project]\nname = "other"\n\n[tool.x]\nname = "mono"\n'
    commented, plain = tmp_path / "commented", tmp_path / "plain"
    unlike, bare = tmp_path / "unlike", tmp_path / "bare"
    for folder, project in ((commented, mono), (plain, mono), (unlike, other), (bare, mono)):
        (folder / "docs" / "deep").mkdir(parents=True)
        (folder / "pyproject.toml").write_text(project)
        if folder != bare:  # a project of that name with no code beside it is not a checkout
            (folder / "src" / "mono").mkdir(parents=True)
    (commented / "tools" / "feedback").mkdir(parents=True)
    (commented / "tools" / "feedback" / "__main__.py").write_text("")

    # A uv that only notes where it was run and what it was asked: nothing is served here.
    aside, noted = a_tool_that_only_notes(tmp_path / "aside", "uv", code=0), tmp_path / "noted"
    path = f"{aside}{os.pathsep}{os.environ['PATH']}"

    def typed(where: Path, *words: str) -> tuple[subprocess.CompletedProcess, list[str] | None]:
        """What came of `mono WORDS` typed in a folder, and what uv was asked, if it was."""
        noted.unlink(missing_ok=True)
        done = run(launcher, *words, cwd=where, PATH=path, NOTED=str(noted))
        return done, noted.read_text().splitlines() if noted.exists() else None

    # In a checkout, from any folder of it: that checkout, with its comments when it has them.
    for where in (commented, commented / "docs" / "deep", commented / "src" / "mono"):
        done, asked = typed(where, "dev", "--reset", "--port", "9")
        assert done.returncode == 0, done.stderr
        assert Path(asked[0]).resolve() == commented.resolve()  # run in the checkout's own folder
        assert asked[1:] == ["run", "python", "-m", "tools.feedback", "--reset", "--port", "9"]
    done, asked = typed(plain / "docs" / "deep", "dev", "--reset")
    assert Path(asked[0]).resolve() == plain.resolve()
    assert asked[1:] == ["run", "mono", "dev", "--reset"]

    # Anywhere else `dev` is the installed app's own, and no checkout is run.
    for where in (unlike, unlike / "docs" / "deep", bare, tmp_path):
        done, asked = typed(where, "dev", "--help")
        assert asked is None
        assert done.returncode == 0 and "usage: mono dev" in done.stdout

    # `dev` is the only word that reaches a checkout. Every other one is the installed app.
    for words in ("--help", "serve --help", "tasks --help", "--debug dev --help"):
        done, asked = typed(commented, *words.split())
        assert asked is None
        assert done.returncode == 0 and "usage: mono" in done.stdout

    # With no uv to run a checkout with, it says so and starts nothing.
    (tmp_path / "few").mkdir()
    for tool in ("sed", "grep"):  # what the launcher itself uses, and nothing else
        (tmp_path / "few" / tool).symlink_to(shutil.which(tool))
    done = run(launcher, "dev", cwd=commented, PATH=str(tmp_path / "few"))
    assert done.returncode == 1 and "uv was not found" in done.stderr


def test_the_repository_is_named_once_in_the_installer_and_in_the_readme_s_install_line():
    _, owner, name = named().removeprefix("https://").split("/")
    script, readme = (REPO / "install.sh").read_text(), (REPO / "README.md").read_text()
    assert script.count(owner) == 1  # one constant, which a fork changes
    assert "${MONO_INSTALL_FROM:-$REPOSITORY}" in script  # and the one way to say another
    [line] = [line for line in readme.splitlines() if owner in line]
    assert line.startswith("curl -fsSL https://")
    assert line.endswith(f"/{owner}/{name}/main/install.sh | sh")  # no argument after it
    for other in tracked():
        if other not in ("install.sh", "README.md"):
            assert owner.lower().encode() not in (REPO / other).read_bytes().lower(), other

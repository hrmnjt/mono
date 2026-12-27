"""`mono server`: mono, its tunnel and its preview as services that launchd keeps running.

There is no launchd where these tests run. A stand-in launchctl (see conftest) notes
what it was asked and keeps which services are loaded, so what is tested is what mono
writes and what it asks for. Nothing here has met a real launchd.
"""

import os
import plistlib
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from mono import server
from mono.core import home as homes
from tests.conftest import A_LAUNCHCTL, asked_of

MONO, TUNNEL, PREVIEW = (server.LABELS[name] for name in server.ORDER)


@pytest.fixture
def mac(tmp_path, monkeypatch, nobody_s_home, launchd) -> SimpleNamespace:
    """A machine with launchd and an installed mono, as far as mono can tell."""
    kept = launchd
    app = tmp_path / "share" / "mono" / "app"
    (app / "bin").mkdir(parents=True)
    (app / "bin" / "mono").write_text("never run here\n")
    (app / "mono-revision").write_text("abc1234\n")
    programs: dict[str, str] = {}  # the programs this machine has, by name
    really = server.find
    monkeypatch.setattr(server, "installed_at", lambda: app)
    monkeypatch.setattr(server, "find", programs.get)
    monkeypatch.setattr(homes, "installed", lambda: True)
    monkeypatch.setattr(server, "PATIENCE", 0)  # the stand-in answers at once

    def asked() -> list[str]:
        return asked_of(kept)

    def file(label: str) -> dict:
        with open(nobody_s_home / "Library" / "LaunchAgents" / f"{label}.plist", "rb") as handle:
            return plistlib.load(handle)

    def a_tunnel() -> Path:
        """cloudflared and its config are on this machine. The config is a link, as stow makes."""
        programs["cloudflared"] = "/opt/homebrew/bin/cloudflared"
        kept_elsewhere = tmp_path / "dotfiles" / "config.yml"
        kept_elsewhere.parent.mkdir(exist_ok=True)
        kept_elsewhere.write_text("not: [valid, mzqleakconfig\n")  # never read, so never a fault
        config = nobody_s_home / ".cloudflared" / "config.yml"
        config.parent.mkdir(parents=True, exist_ok=True)
        if not config.is_symlink():
            config.symlink_to(kept_elsewhere)
        return config

    def a_preview() -> Path:
        """`mono update preview` has made its clone, and uv is on this machine."""
        programs["uv"] = "/opt/homebrew/bin/uv"
        clone = app.parent / "preview"
        (clone / "tools" / "dev").mkdir(parents=True, exist_ok=True)
        (clone / "tools" / "dev" / "__main__.py").write_text("")
        return clone

    return SimpleNamespace(
        kept=kept,
        app=app,
        home=nobody_s_home / ".local" / "share" / "mono-data",
        agents=nobody_s_home / "Library" / "LaunchAgents",
        programs=programs,
        asked=asked,
        file=file,
        a_tunnel=a_tunnel,
        a_preview=a_preview,
        find=really,
        domain=f"gui/{os.getuid()}",
    )


def lines(text: str) -> dict[str, str]:
    """What was said of each service: its name, then the rest of its line.

    The first line that begins with a name: the commands listed below them begin with `mono`.
    """
    said = {}
    for line in text.splitlines():
        name, _, rest = line.partition(" ")
        if name in server.ORDER:
            said.setdefault(name, rest.strip())
    return said


def test_server_says_how_each_service_is_and_changes_nothing(run, mac):
    shown = run("server")
    assert shown.code == 1 and shown.err == ""  # mono is not running
    assert lines(shown.out) == {
        "mono": "not set up: `mono server restart` sets it up",
        "tunnel": "not set up: cloudflared was not found",
        "preview": "not set up: `mono update preview` makes it",
    }
    assert "Installed: main at abc1234" in shown.out
    assert "Logs: ~/.local/state/mono/" in shown.out
    for typed in ("mono server restart", "mono server stop", "mono update", "mono update preview"):
        assert typed in shown.out
    assert mac.asked() == []  # it only looked
    assert not mac.home.exists() and not mac.agents.exists()  # and made nothing

    mac.programs["cloudflared"] = "/opt/homebrew/bin/cloudflared"
    mac.programs["uv"] = "/opt/homebrew/bin/uv"
    said = lines(run("server").out)
    assert said["tunnel"] == "not set up: there is no ~/.cloudflared/config.yml"
    assert said["preview"] == "not set up: `mono update preview` makes it"
    mac.a_tunnel(), mac.a_preview()
    del mac.programs["uv"]
    said = lines(run("server").out)
    assert said["tunnel"] == "not set up: `mono server restart` sets it up"
    assert said["preview"] == "not set up: uv was not found"


def test_restart_writes_the_file_makes_the_data_home_and_starts_mono(run, mac, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(Path.home() / "elsewhere"))  # it is not asked
    done = run("server", "restart")
    assert done.code == 0, done.text
    assert "Created the data home." in done.out  # as `mono init` does, when there is none
    assert (mac.home / "config.toml").is_file()
    said = lines(done.out)
    assert list(said) == ["mono"]  # the others cannot run here, and that is not a fault
    assert said["mono"].startswith("started: running, pid ")
    assert said["mono"].endswith(", at http://127.0.0.1:8321/")

    job = mac.file(MONO)
    assert job["Label"] == MONO
    assert job["ProgramArguments"] == [str(mac.app / "bin" / "mono"), "serve"]  # by its full path
    assert job["RunAtLoad"] is True
    assert job["KeepAlive"] == {"SuccessfulExit": False}  # started again only after a failure
    assert job["ThrottleInterval"] == server.THROTTLE
    log = Path(job["StandardOutPath"])
    assert job["StandardErrorPath"] == str(log) and log.name == "mono.log"
    assert log.parent == Path.home() / ".local" / "state" / "mono" and log.parent.is_dir()
    around = job["EnvironmentVariables"]
    assert around["PYTHONUNBUFFERED"] == "1"
    folders = around["PATH"].split(os.pathsep)
    assert folders[0] == str(mac.app / "bin") and len(set(folders)) == len(folders)
    assert {"/opt/homebrew/bin", "/usr/bin", "/bin"} <= set(folders)
    assert "MONO_HOME" not in around  # the default data home needs no naming
    assert "WorkingDirectory" not in job
    assert sorted(path.name for path in mac.agents.iterdir()) == [f"{MONO}.plist"]
    assert mac.asked() == [f"bootstrap {mac.domain} {mac.agents / f'{MONO}.plist'}"]

    shown = run("server")
    assert shown.code == 0 and lines(shown.out)["mono"].startswith("running, pid ")


def test_restart_again_starts_what_is_loaded_again_and_leaves_its_file(run, mac):
    assert run("server", "restart").code == 0
    before = (mac.agents / f"{MONO}.plist").read_bytes()
    mac.asked()
    again = run("server", "restart")
    assert again.code == 0 and "Created" not in again.out
    assert lines(again.out)["mono"].startswith("started again: running, pid ")
    assert mac.asked() == [f"kickstart -k {mac.domain}/{MONO}"]
    assert (mac.agents / f"{MONO}.plist").read_bytes() == before


def test_a_data_home_that_was_named_is_carried_and_a_changed_file_is_loaded_again(
    run, mac, tmp_path, monkeypatch
):
    assert run("server", "restart").code == 0
    mac.asked()
    named = tmp_path / "another" / "mzqleakhome"
    monkeypatch.setenv("MONO_HOME", str(named))
    again = run("server", "restart")
    assert again.code == 0 and (named / "config.toml").is_file()
    assert "started again, as its file says now: running" in lines(again.out)["mono"]
    # launchd reads a file when it loads it: out, then in again.
    assert mac.asked() == [
        f"bootout {mac.domain}/{MONO}",
        f"bootstrap {mac.domain} {mac.agents / f'{MONO}.plist'}",
    ]
    assert mac.file(MONO)["EnvironmentVariables"]["MONO_HOME"] == str(named.resolve())
    assert "mzqleakhome" not in again.text  # the folder is in the file, and is not printed
    for words in (("server",), ("server", "stop")):
        assert "mzqleakhome" not in run(*words).text

    monkeypatch.delenv("MONO_HOME")  # and --home is carried the same
    assert run("--home", named, "server", "restart").code == 0
    assert mac.file(MONO)["EnvironmentVariables"]["MONO_HOME"] == str(named.resolve())


def test_the_tunnel_is_a_service_only_with_cloudflared_and_its_config(run, mac):
    mac.programs["cloudflared"] = "/opt/homebrew/bin/cloudflared"
    assert run("server", "restart").code == 0
    assert not (mac.agents / f"{TUNNEL}.plist").exists()  # no config: there is nothing to run

    config = mac.a_tunnel()
    mac.asked()
    done = run("server", "restart")
    assert done.code == 0 and lines(done.out)["tunnel"].startswith("started: running, pid ")
    job = mac.file(TUNNEL)
    # cloudflared by its full path, told where its config is. The link is not followed, and
    # the tunnel has no name here: the config says which one it is.
    assert job["ProgramArguments"] == [
        "/opt/homebrew/bin/cloudflared", "tunnel", "--config", str(config), "run",
    ]  # fmt: skip
    assert job["EnvironmentVariables"]["PATH"].split(os.pathsep)[0] == "/opt/homebrew/bin"
    assert job["KeepAlive"] == {"SuccessfulExit": False} and job["RunAtLoad"] is True
    assert Path(job["StandardOutPath"]).name == "tunnel.log"
    assert mac.asked() == [
        f"kickstart -k {mac.domain}/{MONO}",
        f"bootstrap {mac.domain} {mac.agents / f'{TUNNEL}.plist'}",
    ]
    # The config is cloudflared's own. This one is not even valid, and nobody minded.
    assert "mzqleakconfig" not in done.text + (mac.agents / f"{TUNNEL}.plist").read_text()
    assert lines(run("server").out)["tunnel"].startswith("running, pid ")

    # cloudflared is gone again: its service would only fail, so it is taken away.
    del mac.programs["cloudflared"]
    mac.asked()
    done = run("server", "restart")
    assert done.code == 0
    assert lines(done.out)["tunnel"] == "removed: cloudflared was not found"
    assert f"bootout {mac.domain}/{TUNNEL}" in mac.asked()
    assert not (mac.agents / f"{TUNNEL}.plist").exists()
    shown = run("server")
    assert shown.code == 0 and lines(shown.out)["tunnel"] == "not set up: cloudflared was not found"


def test_the_preview_is_a_service_only_with_its_clone_and_is_named_in_the_settings(run, mac):
    assert run("server", "restart").code == 0
    assert not (mac.agents / f"{PREVIEW}.plist").exists()

    clone = mac.a_preview()
    done = run("server", "restart")
    assert done.code == 0
    assert lines(done.out)["preview"].endswith(", at http://127.0.0.1:8322/")
    job = mac.file(PREVIEW)
    assert job["ProgramArguments"] == [
        "/opt/homebrew/bin/uv", "run", "--locked", "python", "-m", "tools.dev", "--port", "8322",
    ]  # fmt: skip
    assert job["WorkingDirectory"] == str(clone)  # the clone's own code, on invented data
    around = job["EnvironmentVariables"]
    assert "MONO_DEV_HOST" not in around and "MONO_HOME" not in around  # this machine only
    assert {"/opt/homebrew/bin", "/usr/bin"} <= set(around["PATH"].split(os.pathsep))  # uv, git

    # A name for it is a setting in the data home, read when restart is typed.
    config = mac.home / "config.toml"
    settings = config.read_text()
    assert settings.count('preview = ""') == 1  # `mono init` leaves the preview unnamed
    config.write_text(settings.replace('preview = ""', 'preview = "Preview.Example.com"'))
    mac.asked()
    done = run("server", "restart")
    assert done.code == 0
    assert mac.file(PREVIEW)["EnvironmentVariables"]["MONO_DEV_HOST"] == "preview.example.com"
    assert mac.asked()[-2:] == [
        f"bootout {mac.domain}/{PREVIEW}",
        f"bootstrap {mac.domain} {mac.agents / f'{PREVIEW}.plist'}",
    ]
    assert "example.com" not in done.text + run("server").text  # the name is never printed
    assert "MONO_DEV_HOST" not in mac.file(MONO)["EnvironmentVariables"]

    # A name that is not one stops it before anything is touched, and is not printed either.
    before = (mac.agents / f"{PREVIEW}.plist").read_bytes()
    mac.asked()
    for written in ('"https://mzqleakname.example.com/"', '"*.example.com"', '"localhost"', "7"):
        config.write_text(settings.replace('preview = ""', f"preview = {written}"))
        for words in (("server",), ("server", "restart"), ("server", "stop")):
            refused = run(*words)
            assert refused.code == 2 and "tunnel.preview must be" in refused.err, written
            assert "mzqleakname" not in refused.text
    assert mac.asked() == [] and (mac.agents / f"{PREVIEW}.plist").read_bytes() == before


def test_restart_takes_one_name(run, mac):
    mac.a_tunnel()
    assert run("server", "restart").code == 0
    mac.asked()
    one = run("server", "restart", "tunnel")
    assert one.code == 0 and list(lines(one.out)) == ["tunnel"]
    assert mac.asked() == [f"kickstart -k {mac.domain}/{TUNNEL}"]

    cannot = run("server", "restart", "preview")  # no clone of main has been made
    assert cannot.code == 2 and "cannot run on this machine yet" in cannot.err
    assert mac.asked() == []
    unknown = run("server", "restart", "mzqleakword")
    assert unknown.code == 2 and "NAME was not accepted" in unknown.err
    assert "mzqleakword" not in unknown.text


def test_stop_stops_the_tunnel_first_and_keeps_the_files(run, mac):
    mac.a_tunnel(), mac.a_preview()
    assert run("server", "restart").code == 0
    files = sorted(path.name for path in mac.agents.iterdir())
    assert files == sorted(f"{label}.plist" for label in (MONO, TUNNEL, PREVIEW))
    mac.asked()

    stopped = run("server", "stop")
    assert stopped.code == 0
    assert list(lines(stopped.out)) == ["tunnel", "mono", "preview"]  # the open door first
    assert set(lines(stopped.out).values()) == {"stopped"}
    assert mac.asked() == [f"bootout {mac.domain}/{label}" for label in (TUNNEL, MONO, PREVIEW)]
    assert sorted(path.name for path in mac.agents.iterdir()) == files

    shown = run("server")
    assert shown.code == 1
    assert set(lines(shown.out).values()) == {"stopped: `mono server restart` starts it"}
    again = run("server", "stop")
    assert again.code == 0 and again.out.strip() == "Nothing was running." and mac.asked() == []

    back = run("server", "restart")  # and restart brings them back, from the files that stayed
    assert back.code == 0 and all(said.startswith("started: ") for said in lines(back.out).values())
    assert [line.split()[0] for line in mac.asked()] == ["bootstrap"] * 3


def test_with_if_running_nothing_is_set_up(run, mac, monkeypatch):
    """How `mono update` ends: what runs is started again, and nothing else happens."""
    nothing = run("server", "restart", "mono", "--if-running")
    assert nothing.code == 0 and nothing.text == "" and mac.asked() == []
    assert not mac.agents.exists() and not mac.home.exists()

    mac.a_tunnel()
    assert run("server", "restart").code == 0
    assert run("server", "stop").code == 0  # stopped on purpose: an update leaves it stopped
    mac.asked()
    assert run("server", "restart", "--if-running").text == "" and mac.asked() == []

    assert run("server", "restart").code == 0
    mac.asked()
    one = run("server", "restart", "mono", "--if-running")
    assert one.code == 0 and list(lines(one.out)) == ["mono"]
    assert mac.asked() == [f"kickstart -k {mac.domain}/{MONO}"]

    monkeypatch.setenv("PATH", "/nowhere")  # a machine with no launchd: nothing to do or say
    assert run("server", "restart", "mono", "--if-running").text == ""


def test_server_is_refused_without_launchd_and_in_a_checkout(run, mac, monkeypatch):
    monkeypatch.setattr(homes, "installed", lambda: False)
    for words in (("server",), ("server", "restart"), ("server", "stop")):
        refused = run(*words)
        assert refused.code == 2 and "for an installed mono" in refused.err, words
        assert "`mono dev`" in refused.err
    monkeypatch.setenv("PATH", "/nowhere")
    for words in (("server",), ("server", "restart"), ("server", "stop")):
        refused = run(*words)
        assert refused.code == 2 and "`launchctl` was not found" in refused.err, words
        assert "macOS" in refused.err and "`mono serve`" in refused.err
    assert mac.asked() == [] and not mac.agents.exists() and not mac.home.exists()


def test_a_launchctl_that_fails_is_named_by_its_code_and_not_by_what_it_said(run, mac):
    (mac.kept / "refuses").write_text("")
    failed = run("server", "restart")
    assert failed.code == 2
    assert "launchctl could not load a service (code 5)" in failed.err
    assert "mzqleaklaunchctl" not in failed.text and "Input/output" not in failed.text
    (mac.kept / "refuses").unlink()
    assert run("server", "restart").code == 0


def test_a_service_that_does_not_stay_running_is_said_so(run, mac):
    (mac.kept / "fails").write_text("")
    done = run("server", "restart")
    assert done.code == 1
    told = "started: not running, it last left with code 78: see ~/.local/state/mono/mono.log"
    assert lines(done.out)["mono"] == told
    shown = run("server")
    assert shown.code == 1
    assert lines(shown.out)["mono"] == told.removeprefix("started: ")


def test_nothing_of_a_data_home_is_printed(run, mac, demo, monkeypatch):
    home, _ = demo
    assert run("tasks", "import", "--apply", home=home).code == 0
    config = home / "config.toml"
    config.write_text(
        config.read_text()
        .replace('host = ""', 'host = "mzqleakhost.example.com"')
        .replace('preview = ""', 'preview = "mzqleakpreview.example.com"')
    )
    mac.a_tunnel(), mac.a_preview()
    monkeypatch.setenv("MONO_HOME", str(home))
    said = ""
    for words in (("server",), ("server", "restart"), ("server",), ("server", "stop")):
        done = run(*words)
        assert done.code in (0, 1), done.text
        said += done.text
    for mark in ("mzqleak", str(home), home.name, "example.com", str(Path.home())):
        assert mark not in said, mark
    assert "~/.local/state/mono/" in said  # the one place it names, and not by this machine's path


def test_the_tests_cannot_reach_the_launchd_of_whoever_runs_them(launchd, tmp_path_factory):
    """Services are asked for by name, and on a Mac with mono installed the names are taken."""
    found = Path(shutil.which("launchctl"))
    assert found.read_text() == A_LAUNCHCTL and found.parent.parent == launchd.parent
    assert tmp_path_factory.getbasetemp() in found.parents  # a stand-in, in a temp folder
    assert os.environ["LAUNCHD"] == str(launchd)  # where it keeps what it was asked


def test_a_program_is_found_on_the_path_or_where_such_programs_are_installed(
    mac, tmp_path, monkeypatch
):
    real, usual = tmp_path / "cellar" / "tool", tmp_path / "usual"
    real.parent.mkdir()
    usual.mkdir()
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    (usual / "tool").symlink_to(real)
    monkeypatch.setattr(server, "WHERE_PROGRAMS_ARE", (str(tmp_path / "none"), str(usual)))
    monkeypatch.setenv("PATH", "/nowhere")
    assert mac.find("tool") == str(usual / "tool")  # the link, not what it points at today
    assert mac.find("mzq-no-such-tool") is None
    monkeypatch.setenv("PATH", str(real.parent))
    assert mac.find("tool") == str(real)  # PATH comes first

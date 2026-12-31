"""`mono start`, `stop`, `restart`, `status`, and `update` on macOS (launchd).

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

from mono import cli, server
from mono.core import db
from mono.core import home as homes
from tests.conftest import A_LAUNCHCTL, asked_of

MONO = server.LABEL
TUNNEL = server.RETIRED["tunnel"][0]
PREVIEW = server.RETIRED["preview"][0]


@pytest.fixture
def mac(tmp_path, monkeypatch, nobody_s_home, launchd) -> SimpleNamespace:
    """A machine with launchd and an installed mono, as far as mono can tell."""
    kept = launchd
    app = tmp_path / "share" / "uv" / "tools" / "mono"
    (app / "bin").mkdir(parents=True)
    (app / "bin" / "mono").write_text("never run here\n")
    monkeypatch.setattr(server, "installed_at", lambda: app)
    monkeypatch.setattr(homes, "installed", lambda: True)
    monkeypatch.setattr(homes, "source", lambda: ("https://example.com/mono", "abc1234" + "0" * 33))
    monkeypatch.setattr(server, "PATIENCE", 0)  # the stand-in answers at once

    def asked() -> list[str]:
        return asked_of(kept)

    def file(label: str) -> dict:
        with open(nobody_s_home / "Library" / "LaunchAgents" / f"{label}.plist", "rb") as handle:
            return plistlib.load(handle)

    return SimpleNamespace(
        kept=kept,
        app=app,
        home=nobody_s_home / ".local" / "share" / "mono-data",
        agents=nobody_s_home / "Library" / "LaunchAgents",
        asked=asked,
        file=file,
        domain=f"gui/{os.getuid()}",
    )


def mono_line(text: str) -> str:
    """The first status/action line for mono (ignoring the command cheat-sheet below)."""
    for line in text.splitlines():
        if line.startswith("mono     "):
            return line.split(None, 1)[1].strip()
    raise AssertionError(f"no mono line in:\n{text}")


def test_status_says_how_mono_is_and_changes_nothing(run, mac):
    shown = run("status")
    assert shown.code == 1 and shown.err == ""  # mono is not running
    assert mono_line(shown.out) == "not set up: `mono start` sets it up"
    assert "Installed: revision abc1234\n" in shown.out
    assert "Logs: ~/.local/state/mono/" in shown.out
    for typed in ("mono start", "mono stop", "mono restart", "mono update"):
        assert typed in shown.out
    assert mac.asked() == []  # it only looked
    assert not mac.home.exists() and not mac.agents.exists()  # and made nothing


def test_start_writes_the_file_makes_the_data_home_and_starts_mono(run, mac, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(Path.home() / "elsewhere"))  # it is not asked
    done = run("start")
    assert done.code == 0, done.text
    assert "Created the data home." in done.out  # auto-inits when missing
    assert (mac.home / "config.toml").is_file()
    line = mono_line(done.out)
    assert line.startswith("started: running, pid ")
    assert line.endswith(", at http://127.0.0.1:8321/")

    job = mac.file(MONO)
    assert job["Label"] == MONO
    assert job["ProgramArguments"] == [str(mac.app / "bin" / "mono"), "_run"]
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
    assert sorted(path.name for path in mac.agents.iterdir()) == [f"{MONO}.plist"]
    assert mac.asked() == [f"bootstrap {mac.domain} {mac.agents / f'{MONO}.plist'}"]

    shown = run("status")
    assert shown.code == 0 and mono_line(shown.out).startswith("running, pid ")

    # Calling `mono start` again while already running leaves it running without restarting.
    mac.asked()
    already = run("start")
    assert already.code == 0 and "already running:" in mono_line(already.out)
    assert mac.asked() == []


def test_restart_restarts_what_is_loaded_and_leaves_its_file(run, mac):
    assert run("start").code == 0
    before = (mac.agents / f"{MONO}.plist").read_bytes()
    mac.asked()
    again = run("restart")
    assert again.code == 0 and "Created" not in again.out
    assert mono_line(again.out).startswith("restarted: running, pid ")
    assert mac.asked() == [f"kickstart -k {mac.domain}/{MONO}"]
    assert (mac.agents / f"{MONO}.plist").read_bytes() == before


def test_a_data_home_that_was_named_is_carried_and_a_changed_file_is_loaded_again(
    run, mac, tmp_path, monkeypatch
):
    assert run("start").code == 0
    mac.asked()
    named = tmp_path / "another" / "mzqleakhome"
    monkeypatch.setenv("MONO_HOME", str(named))
    again = run("restart")
    assert again.code == 0 and (named / "config.toml").is_file()
    assert "restarted, as its file says now: running" in mono_line(again.out)
    # launchd reads a file when it loads it: out, then in again.
    assert mac.asked() == [
        f"bootout {mac.domain}/{MONO}",
        f"bootstrap {mac.domain} {mac.agents / f'{MONO}.plist'}",
    ]
    assert mac.file(MONO)["EnvironmentVariables"]["MONO_HOME"] == str(named.resolve())
    assert "mzqleakhome" not in again.text  # the folder is in the file, and is not printed
    for words in (("status",), ("stop",)):
        assert "mzqleakhome" not in run(*words).text

    monkeypatch.delenv("MONO_HOME")  # and --home is carried the same
    assert run("--home", named, "restart").code == 0
    assert mac.file(MONO)["EnvironmentVariables"]["MONO_HOME"] == str(named.resolve())


def test_leftover_tunnel_and_preview_services_are_stopped_and_removed(run, mac):
    assert run("start").code == 0
    for label in (TUNNEL, PREVIEW):
        left = mac.agents / f"{label}.plist"
        left.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": ["/bin/true"]}))
        (mac.kept / "loaded" / label).write_text("")
    mac.asked()

    shown = run("status")  # looking changes nothing
    assert shown.code == 0 and "tunnel" not in shown.out and "preview" not in shown.out
    assert (mac.agents / f"{TUNNEL}.plist").is_file()
    one = run("restart", "--if-running")  # nor does an update
    assert one.code == 0 and (mac.agents / f"{TUNNEL}.plist").is_file()
    mac.asked()

    done = run("restart")
    assert done.code == 0
    assert "tunnel   removed: mono no longer manages a tunnel" in done.out
    assert "preview  removed: mono no longer has a preview" in done.out
    asked = mac.asked()
    assert f"bootout {mac.domain}/{TUNNEL}" in asked
    assert f"bootout {mac.domain}/{PREVIEW}" in asked
    assert sorted(path.name for path in mac.agents.iterdir()) == [f"{MONO}.plist"]
    again = run("restart")
    assert "tunnel" not in again.out and "preview" not in again.out


def test_stop_stops_mono_and_keeps_its_file(run, mac):
    assert run("start").code == 0
    files = sorted(path.name for path in mac.agents.iterdir())
    assert files == [f"{MONO}.plist"]
    mac.asked()

    stopped = run("stop")
    assert stopped.code == 0 and mono_line(stopped.out) == "stopped"
    assert mac.asked() == [f"bootout {mac.domain}/{MONO}"]
    assert sorted(path.name for path in mac.agents.iterdir()) == files

    shown = run("status")
    assert shown.code == 1 and mono_line(shown.out) == "stopped: `mono start` starts it"
    again = run("stop")
    assert again.code == 0 and again.out.strip() == "Nothing was running." and mac.asked() == []

    back = run("start")  # and start brings it back, from the file that stayed
    assert back.code == 0 and mono_line(back.out).startswith("started: ")
    assert [line.split()[0] for line in mac.asked()] == ["bootstrap"]


def test_with_if_running_nothing_is_set_up(run, mac, monkeypatch):
    """How `mono update` ends: what runs is started again, and nothing else happens."""
    nothing = run("restart", "--if-running")
    assert nothing.code == 0 and nothing.text == "" and mac.asked() == []
    assert not mac.agents.exists() and not mac.home.exists()

    assert run("start").code == 0
    assert run("stop").code == 0  # stopped on purpose: an update leaves it stopped
    mac.asked()
    assert run("restart", "--if-running").text == "" and mac.asked() == []

    assert run("start").code == 0
    mac.asked()
    one = run("restart", "--if-running")
    assert one.code == 0 and mono_line(one.out).startswith("restarted: ")
    assert mac.asked() == [f"kickstart -k {mac.domain}/{MONO}"]

    monkeypatch.setenv("PATH", "/nowhere")  # a machine with no launchd: nothing to do or say
    assert run("restart", "--if-running").text == ""


def test_update_upgrades_mono_supports_backup_and_restarts_if_running(run, mac, monkeypatch):
    ran, codes = [], [0, 0]

    def instead(words, check):
        ran.append(words)
        return SimpleNamespace(returncode=codes[len(ran) - 1])

    monkeypatch.setattr(cli.subprocess, "run", instead)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/opt/homebrew/bin/{name}")
    assert run("update").code == 0
    upgrade = ["/opt/homebrew/bin/uv", "tool", "upgrade", "mono"]
    assert ran == [upgrade, [str(mac.app / "bin" / "mono"), "restart", "--if-running"]]
    assert not mac.home.exists()  # it needs no data home, and makes none

    # --backup refuses before upgrading if there is no data home yet.
    ran.clear()
    no_home = run("update", "--backup")
    assert no_home.code == 2 and "run `mono start` first" in no_home.err
    assert ran == []

    # With a data home present, --backup creates a backup before running uv upgrade.
    homes.create(mac.home)
    with db.session(mac.home):
        pass
    ran.clear()
    backed = run("update", "--backup")
    assert backed.code == 0 and "Backed up to backups/mono-" in backed.out
    assert len(list((mac.home / "backups").glob("mono-*.db"))) == 1
    assert ran == [upgrade, [str(mac.app / "bin" / "mono"), "restart", "--if-running"]]

    ran.clear()
    codes[0] = 2  # uv could not: nothing is started again, and its code is mono's
    assert run("update").code == 2 and ran == [upgrade]

    ran.clear()
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert "uv was not found" in run("update").err
    monkeypatch.setattr(homes, "installed", lambda: False)
    refused = run("update")
    assert refused.code == 2 and "A checkout is updated with git" in refused.err and ran == []


def test_lifecycle_commands_are_refused_without_launchd_and_in_a_checkout(run, mac, monkeypatch):
    monkeypatch.setattr(homes, "installed", lambda: False)
    for words in (("start",), ("stop",), ("restart",), ("status",)):
        refused = run(*words)
        assert refused.code == 2 and "for an installed mono" in refused.err, words
        assert "`mono dev`" in refused.err
    monkeypatch.setenv("PATH", "/nowhere")
    for words in (("start",), ("stop",), ("restart",), ("status",)):
        refused = run(*words)
        assert refused.code == 2 and "`launchctl` was not found" in refused.err, words
        assert "macOS" in refused.err
    assert mac.asked() == [] and not mac.agents.exists() and not mac.home.exists()


def test_a_launchctl_that_fails_is_named_by_its_code_and_not_by_what_it_said(run, mac):
    (mac.kept / "refuses").write_text("")
    failed = run("start")
    assert failed.code == 2
    assert "launchctl could not load a service (code 5)" in failed.err
    assert "mzqleaklaunchctl" not in failed.text and "Input/output" not in failed.text
    (mac.kept / "refuses").unlink()
    assert run("start").code == 0


def test_a_service_that_does_not_stay_running_is_said_so(run, mac):
    (mac.kept / "fails").write_text("")
    done = run("start")
    assert done.code == 1
    told = "started: not running, it last left with code 78: see ~/.local/state/mono/mono.log"
    assert mono_line(done.out) == told
    shown = run("status")
    assert shown.code == 1
    assert mono_line(shown.out) == told.removeprefix("started: ")


def test_the_tests_cannot_reach_the_launchd_of_whoever_runs_them(launchd, tmp_path_factory):
    """Services are asked for by name, and on a Mac with mono installed the names are taken."""
    found = Path(shutil.which("launchctl"))
    assert found.read_text() == A_LAUNCHCTL and found.parent.parent == launchd.parent
    assert tmp_path_factory.getbasetemp() in found.parents  # a stand-in, in a temp folder
    assert os.environ["LAUNCHD"] == str(launchd)  # where it keeps what it was asked

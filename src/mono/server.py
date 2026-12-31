"""macOS launchd service management for mono (`mono start`, `stop`, `restart`, `status`).

launchd starts mono when you log in, and starts it again when it fails. It writes one
file in ~/Library/LaunchAgents:

    mono      `mono _run`: this installed mono, on your own data, on port 8321

The file holds full paths, found when start or restart is typed, so the service depends
on no shell's settings. This is the one module that starts another program, and that
program is launchctl.

What these commands print holds nothing of anyone's data: service names, states, numbers.
"""

import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from mono.core import home as homes
from mono.core.safe import SafeError
from mono.web import app as web

LABEL = "com.hrmnjt.mono"
RETIRED = {
    "tunnel": ("com.hrmnjt.mono-tunnel", "mono no longer manages a tunnel"),
    "preview": ("com.hrmnjt.mono-preview", "mono no longer has a preview"),
}
PORT = web.DEFAULT_PORT
THROTTLE = 10  # seconds launchd waits before it starts a service that failed again
PATIENCE = 10  # seconds a service is given to start, or to stop
PAUSE = 0.2  # seconds between two looks at it
WHERE_PROGRAMS_ARE = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "~/.cargo/bin")
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
LOGS = "~/.local/state/mono/"  # as it is printed: the folder, and never a path of this machine


@dataclass(frozen=True)
class Service:
    name: str
    label: str
    job: dict | None  # what launchd is told to run

    @property
    def file(self) -> Path:
        return agents() / f"{self.label}.plist"


@dataclass(frozen=True)
class State:
    set_up: bool  # its file is there
    loaded: bool  # launchd knows it
    running: bool
    pid: int | None
    left_with: int | None  # the exit code it last left with, when launchd says one


def agents() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def logs() -> Path:
    """Beside the rest of mono, under ~/.local. A fixed place, as the default data home
    is, and not read from XDG_STATE_HOME: a terminal and a service name the same folder."""
    return Path.home() / ".local" / "state" / "mono"


def installed_at() -> Path:
    """The environment this mono runs from: the one `uv tool install` made for it."""
    return Path(sys.prefix)


def job(name: str, label: str, program: list[str], settings: dict[str, str]) -> dict:
    """What launchd is told about the service."""
    path = dict.fromkeys(
        [str(Path(program[0]).parent), *WHERE_PROGRAMS_ARE[:2], *SYSTEM_PATH]
    )  # each folder once, the program's own first
    log = str(logs() / f"{name}.log")
    return {
        "Label": label,
        "ProgramArguments": program,
        "EnvironmentVariables": {
            "PATH": os.pathsep.join(path),
            "PYTHONUNBUFFERED": "1",  # each line reaches the log as it is printed
            **settings,
        },
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # started again only after a failure
        "ThrottleInterval": THROTTLE,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def service(home: Path) -> Service:
    """The mono service as it would run on this machine now."""
    app = installed_at() / "bin" / "mono"
    default = (Path.home() / homes.DEFAULT).resolve()
    # A data home that was named goes into the file, so the service opens the same one.
    named = {} if home == default else {"MONO_HOME": str(home)}
    return Service("mono", LABEL, job("mono", LABEL, [str(app), "_run"], named))


def ready() -> None:
    """Refuse where these commands cannot work: no launchd here, or a mono that is a checkout."""
    if shutil.which("launchctl") is None:
        raise SafeError(
            "`launchctl` was not found. `mono start`, `stop`, `restart` and `status` keep "
            "mono running with launchd on macOS"
        )
    if not homes.installed():
        raise SafeError(
            "this command is for an installed mono, on your own data. This one runs from "
            "a checkout: `mono dev` serves it on invented data"
        )


def launchctl(*asked: str) -> subprocess.CompletedProcess:
    """Ask launchctl one thing. What it says back stays here: its exit code is what counts."""
    program = shutil.which("launchctl")
    if program is None:
        raise SafeError("`launchctl` was not found")
    try:
        return subprocess.run(
            [program, *asked],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SafeError("`launchctl` could not be run") from exc


def target(svc: Service | None = None) -> str:
    """How launchctl names this user's services, or one of them."""
    domain = f"gui/{os.getuid()}"
    return domain if svc is None else f"{domain}/{svc.label}"


def state(svc: Service) -> State:
    said = launchctl("print", target(svc))
    if said.returncode != 0:
        return State(svc.file.is_file(), False, False, None, None)

    def told(name: str) -> str | None:
        found = re.search(rf"^\s*{name} = (.+?)\s*$", said.stdout, re.MULTILINE)
        return found[1] if found else None

    pid, left = told("pid"), told("last exit code")
    return State(
        set_up=svc.file.is_file(),
        loaded=True,
        running=told("state") == "running",
        pid=int(pid) if pid and pid.isdigit() else None,
        left_with=int(left) if left and left.isdigit() else None,
    )


def until(wanted, svc: Service) -> State:
    """Look at a service until it is as wanted, or its time is up. How it is at the end."""
    stop_at = time.monotonic() + PATIENCE
    while True:
        now = state(svc)
        if wanted(now) or time.monotonic() >= stop_at:
            return now
        time.sleep(PAUSE)


def words(now: State) -> str:
    """The service's state, in words."""
    if now.running:
        where = f", at http://{web.HOST}:{PORT}/"
        return f"running, pid {now.pid}{where}" if now.pid else f"running{where}"
    if now.loaded:
        left = f", it last left with code {now.left_with}" if now.left_with else ""
        return f"not running{left}: see {LOGS}mono.log"
    if now.set_up:
        return "stopped: `mono start` starts it"
    return "not set up: `mono start` sets it up"


def status(home: Path) -> tuple[list[str], bool]:
    """What to print for `mono status`, and whether mono is running."""
    now = state(service(home))
    source = homes.source()
    lines = [
        f"mono     {words(now)}",
        "",
        f"Installed: revision {source[1][:7]}" if source else "Installed: unknown",
        f"Logs: {LOGS}",
        "",
        "mono start      set up and start mono in the background",
        "mono stop       stop it, until a start or the next login",
        "mono restart    start it again (picks up changes)",
        "mono update     install the latest mono, and restart it if running",
    ]
    return lines, now.running


def _write(svc: Service) -> bool:
    """Put the service's file in place. False when it was there already, and the same."""
    wanted = plistlib.dumps(svc.job, fmt=plistlib.FMT_XML, sort_keys=True)
    try:
        if svc.file.read_bytes() == wanted:
            return False
    except OSError:
        pass
    svc.file.parent.mkdir(parents=True, exist_ok=True)
    logs().mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = svc.file.with_name(svc.file.name + ".new")
    fresh.write_bytes(wanted)
    fresh.replace(svc.file)  # in place at once, so launchd never reads half a file
    return True


def _unload(svc: Service) -> None:
    done = launchctl("bootout", target(svc))
    # launchd may say that it is still at it. What counts is that the service goes.
    if until(lambda now: not now.loaded, svc).loaded:
        raise SafeError("launchctl could not stop a service", code=done.returncode)


def _load(svc: Service) -> None:
    done = launchctl("bootstrap", target(), str(svc.file))
    if done.returncode != 0:
        raise SafeError("launchctl could not load a service", code=done.returncode)


def _retire() -> list[str]:
    """Stop and remove services that an earlier mono set up (tunnel, preview)."""
    lines = []
    for name, (label, reason) in RETIRED.items():
        old = Service(name, label, None)
        if not old.file.is_file() and not state(old).loaded:
            continue
        if state(old).loaded:
            _unload(old)
        if old.file.is_file():
            old.file.unlink()
        lines.append(f"{name:<8} removed: {reason}")
    return lines


def start(home: Path) -> tuple[list[str], bool]:
    """Set up and start mono if it is not already running."""
    lines = _retire()
    svc = service(home)
    now = state(svc)
    changed = _write(svc)
    if now.loaded and not changed and now.running:
        lines.append(f"mono     already running: {words(now)}")
        return lines, True
    if now.loaded and not changed:
        done = launchctl("kickstart", "-k", target(svc))
        if done.returncode != 0:
            raise SafeError("launchctl could not start a service again", code=done.returncode)
        did = "started"
    else:
        if now.loaded:  # its file changed: launchd reads a file only when it loads it
            _unload(svc)
        _load(svc)
        did = "started again, as its file says now" if now.loaded else "started"
    after = until(lambda s: s.running, svc)
    lines.append(f"mono     {did}: {words(after)}")
    return lines, after.running


def restart(home: Path, running_only: bool = False) -> tuple[list[str], bool]:
    """Start mono again, writing its file if missing or stale.

    With `running_only`, only restart when launchd already has it loaded: nothing is set
    up, which is how `mono update` restarts a running mono.
    """
    lines = [] if running_only else _retire()
    svc = service(home)
    now = state(svc)
    if running_only and not now.loaded:
        return lines, True
    changed = _write(svc)
    if now.loaded and not changed:
        done = launchctl("kickstart", "-k", target(svc))
        if done.returncode != 0:
            raise SafeError("launchctl could not start a service again", code=done.returncode)
        did = "restarted"
    else:
        if now.loaded:  # its file changed: launchd reads a file only when it loads it
            _unload(svc)
        _load(svc)
        did = "restarted, as its file says now" if now.loaded else "started"
    after = until(lambda s: s.running, svc)
    lines.append(f"mono     {did}: {words(after)}")
    return lines, after.running


def stop(home: Path) -> list[str]:
    """Stop mono if it is loaded, keeping its file so `mono start` brings it back."""
    lines = _retire()
    svc = service(home)
    if state(svc).loaded:
        _unload(svc)
        lines.append("mono     stopped")
    return lines or ["Nothing was running."]

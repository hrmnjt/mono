"""`mono server`: mono, its tunnel and its preview, kept running by launchd on macOS.

launchd starts each of them when you log in, and starts one again when it fails. Each is
one file in ~/Library/LaunchAgents, which `mono server restart` writes:

    mono      `mono serve`: this installed mono, on your own data, on port 8321
    tunnel    `cloudflared tunnel run`, when cloudflared and its config are on this machine
    preview   `main` on invented data, on port 8322, once `mono update preview` has made it

A file holds full paths, found when restart is typed, so a service depends on no shell's
settings. This is the one module that starts another program, and that program is
launchctl. cloudflared's config is cloudflared's own: mono looks whether it is there, and
neither reads nor checks it.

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

ORDER = ("mono", "tunnel", "preview")  # the order they are started in; stopped, tunnel first
LABELS = {
    "mono": "com.hrmnjt.mono",
    "tunnel": "com.hrmnjt.mono-tunnel",
    "preview": "com.hrmnjt.mono-preview",
}
PREVIEW_PORT = 8322  # the preview, beside the mono that serves real data on 8321
PORTS = {"mono": web.DEFAULT_PORT, "preview": PREVIEW_PORT}
THROTTLE = 10  # seconds launchd waits before it starts a service that failed again
PATIENCE = 10  # seconds a service is given to start, or to stop
PAUSE = 0.2  # seconds between two looks at it
WHERE_PROGRAMS_ARE = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "~/.cargo/bin")
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
LOGS = "~/.local/state/mono/"  # as it is printed: the folder, and never a path of this machine
REVISION = re.compile(r"[0-9a-f]{7,40}")


@dataclass(frozen=True)
class Service:
    name: str
    job: dict | None  # what launchd is told to run, when it can run on this machine
    needs: str  # what is missing when it cannot, in words

    @property
    def label(self) -> str:
        return LABELS[self.name]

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
    """The environment this mono runs from. An installed one is `app` in the install folder."""
    return Path(sys.prefix)


def preview_clone() -> Path:
    """Where `mono update preview` keeps its clone of main: beside the installed mono."""
    return installed_at().parent / "preview"


def cloudflared_config() -> Path:
    return Path.home() / ".cloudflared" / "config.yml"


def find(program: str) -> str | None:
    """The full path of a program: on PATH, or in one of the usual places it is installed to.

    A link is kept as it is, so that an upgrade which moves what it points at changes nothing.
    """
    found = shutil.which(program)
    if found:
        return os.path.abspath(found)
    for folder in WHERE_PROGRAMS_ARE:
        candidate = Path(folder).expanduser() / program
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def preview_host(home: Path) -> str | None:
    """The host name the preview is published under, from config.toml, or None."""
    if not (home / homes.CONFIG_FILE).is_file():
        return None
    section = homes.read_config(home).get("tunnel", {})
    host = section.get("preview", "") if isinstance(section, dict) else None
    if not isinstance(host, str):
        raise SafeError("config.toml: tunnel.preview must be a host name, or empty")
    host = host.strip().lower()
    last = host.split(".")[-1]
    if host and (not web.TUNNEL_HOST.fullmatch(host) or last in ("localhost", "local")):
        raise SafeError(
            "config.toml: tunnel.preview must be a bare host name such as preview.example.com"
        )
    return host or None


def job(
    name: str, program: list[str], settings: dict[str, str], folder: Path | None = None
) -> dict:
    """What launchd is told about one service."""
    path = dict.fromkeys(
        [str(Path(program[0]).parent), *WHERE_PROGRAMS_ARE[:2], *SYSTEM_PATH]
    )  # each folder once, the program's own first
    log = str(logs() / f"{name}.log")
    made = {
        "Label": LABELS[name],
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
    if folder is not None:
        made["WorkingDirectory"] = str(folder)
    return made


def services(home: Path) -> list[Service]:
    """The three services as they would run on this machine now, or what each still needs."""
    app = installed_at() / "bin" / "mono"
    default = (Path.home() / homes.DEFAULT).resolve()
    # A data home that was named goes into the file, so the service opens the same one.
    named = {} if home == default else {"MONO_HOME": str(home)}
    mono = Service("mono", job("mono", [str(app), "serve"], named), "")

    cloudflared, config = find("cloudflared"), cloudflared_config()
    if cloudflared is None:
        tunnel = Service("tunnel", None, "cloudflared was not found")
    elif not config.is_file():
        tunnel = Service("tunnel", None, "there is no ~/.cloudflared/config.yml")
    else:
        asked = [cloudflared, "tunnel", "--config", str(config), "run"]
        tunnel = Service("tunnel", job("tunnel", asked, {}), "")

    uv, clone = find("uv"), preview_clone()
    if not (clone / "tools" / "dev" / "__main__.py").is_file():
        preview = Service("preview", None, "`mono update preview` makes it")
    elif uv is None:
        preview = Service("preview", None, "uv was not found")
    else:
        host = preview_host(home)
        asked = [uv, "run", "--locked", "python", "-m", "tools.dev", "--port", str(PREVIEW_PORT)]
        published = {"MONO_DEV_HOST": host} if host else {}
        preview = Service("preview", job("preview", asked, published, clone), "")
    return [mono, tunnel, preview]


def ready() -> None:
    """Refuse where these commands cannot work: no launchd here, or a mono that is a checkout."""
    if shutil.which("launchctl") is None:
        raise SafeError(
            "`launchctl` was not found. `mono server` keeps mono running with launchd, "
            "which is macOS. On this machine, run `mono serve`"
        )
    if not homes.installed():
        raise SafeError(
            "`mono server` is for an installed mono, on your own data. This one runs from "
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


def target(service: Service | None = None) -> str:
    """How launchctl names this user's services, or one of them."""
    domain = f"gui/{os.getuid()}"
    return domain if service is None else f"{domain}/{service.label}"


def state(service: Service) -> State:
    said = launchctl("print", target(service))
    if said.returncode != 0:
        return State(service.file.is_file(), False, False, None, None)

    def told(name: str) -> str | None:
        found = re.search(rf"^\s*{name} = (.+?)\s*$", said.stdout, re.MULTILINE)
        return found[1] if found else None

    pid, left = told("pid"), told("last exit code")
    return State(
        set_up=service.file.is_file(),
        loaded=True,
        running=told("state") == "running",
        pid=int(pid) if pid and pid.isdigit() else None,
        left_with=int(left) if left and left.isdigit() else None,
    )


def until(wanted, service: Service) -> State:
    """Look at a service until it is as wanted, or its time is up. How it is at the end."""
    stop_at = time.monotonic() + PATIENCE
    while True:
        now = state(service)
        if wanted(now) or time.monotonic() >= stop_at:
            return now
        time.sleep(PAUSE)


def words(service: Service, now: State) -> str:
    """One service's state, in words."""
    if now.running:
        where = f", at http://{web.HOST}:{PORTS[service.name]}/" if service.name in PORTS else ""
        return f"running, pid {now.pid}{where}" if now.pid else f"running{where}"
    if now.loaded:
        left = f", it last left with code {now.left_with}" if now.left_with else ""
        return f"not running{left}: see {LOGS}{service.name}.log"
    if now.set_up:
        return "stopped: `mono server restart` starts it"
    if service.job is None:
        return f"not set up: {service.needs}"
    return "not set up: `mono server restart` sets it up"


def status(home: Path) -> tuple[list[str], bool]:
    """What to print for `mono server`, and whether all is well.

    All is well when mono is running, and so is every other service that is set up.
    """
    lines, well = [], True
    for service in services(home):
        now = state(service)
        lines.append(f"{service.name:<8} {words(service, now)}")
        if service.name == "mono" or now.set_up or now.loaded:
            well = well and now.running
    try:
        revision = (installed_at() / "mono-revision").read_text(encoding="utf-8").strip()
    except OSError:
        revision = ""
    lines += [
        "",
        f"Installed: main at {revision}" if REVISION.fullmatch(revision) else "Installed: unknown",
        f"Logs: {LOGS}",
        "",
        "mono server restart    start these, or start them again; sets up what is missing",
        "mono server stop       stop them, until a restart or the next login",
        "mono update            fetch main, install it, and start mono again",
        "mono update preview    bring the preview to the latest main",
    ]
    return lines, well


def _write(service: Service) -> bool:
    """Put a service's file in place. False when it was there already, and the same."""
    wanted = plistlib.dumps(service.job, fmt=plistlib.FMT_XML, sort_keys=True)
    try:
        if service.file.read_bytes() == wanted:
            return False
    except OSError:
        pass
    service.file.parent.mkdir(parents=True, exist_ok=True)
    logs().mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = service.file.with_name(service.file.name + ".new")
    fresh.write_bytes(wanted)
    fresh.replace(service.file)  # in place at once, so launchd never reads half a file
    return True


def _unload(service: Service) -> None:
    done = launchctl("bootout", target(service))
    # launchd may say that it is still at it. What counts is that the service goes.
    if until(lambda now: not now.loaded, service).loaded:
        raise SafeError("launchctl could not stop a service", code=done.returncode)


def _load(service: Service) -> None:
    done = launchctl("bootstrap", target(), str(service.file))
    if done.returncode != 0:
        raise SafeError("launchctl could not load a service", code=done.returncode)


def restart(
    home: Path, name: str | None = None, running_only: bool = False
) -> tuple[list[str], bool]:
    """Start the services, or start them again, writing the files that are missing or stale.

    All of them, or the one named. With `running_only`, only what launchd has loaded now:
    nothing is set up, which is how `mono update` starts a running mono again. Returns
    what to print, and whether everything it touched is running.
    """
    lines, well = [], True
    for service in services(home):
        if name not in (None, service.name):
            continue
        now = state(service)
        if running_only and not now.loaded:
            continue
        if service.job is None:
            if name is not None:
                raise SafeError(
                    "that service cannot run on this machine yet: `mono server` says what it needs"
                )
            if now.loaded:
                _unload(service)
            if now.set_up:  # what it ran is gone, so launchd would only fail at it
                service.file.unlink()
                lines.append(f"{service.name:<8} removed: {service.needs}")
            continue
        changed = _write(service)
        if now.loaded and not changed:
            done = launchctl("kickstart", "-k", target(service))
            if done.returncode != 0:
                raise SafeError("launchctl could not start a service again", code=done.returncode)
            did = "started again"
        else:
            if now.loaded:  # its file changed: launchd reads a file only when it loads it
                _unload(service)
            _load(service)
            did = "started again, as its file says now" if now.loaded else "started"
        after = until(lambda now: now.running, service)
        well = well and after.running
        lines.append(f"{service.name:<8} {did}: {words(service, after)}")
    return lines, well


def stop(home: Path) -> list[str]:
    """Stop every service that is loaded, the tunnel first. Their files stay."""
    lines = []
    for service in sorted(services(home), key=lambda one: one.name != "tunnel"):
        if state(service).loaded:
            _unload(service)
            lines.append(f"{service.name:<8} stopped")
    return lines or ["Nothing was running."]

"""Shared fixtures. Everything here runs on invented data in temporary folders."""

import asyncio
import os
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from datetime import time as time_of_day
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pytest

from mono import cli
from mono.core import clock, db
from mono.core import home as homes
from mono.core.home import in_git_work_tree
from mono.web.app import create_app

TODAY = date(2026, 12, 21)
SITE = "127.0.0.1:8321"
ZONE = "Pacific/Auckland"  # 13 hours from UTC on TODAY: a day here is not a day there


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def text(self) -> str:
        return self.out + self.err


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    """Every test runs on the same day unless it moves the clock itself."""
    monkeypatch.setattr(clock, "today", lambda: TODAY)
    monkeypatch.delenv("MONO_HOME", raising=False)
    return TODAY


@pytest.fixture(autouse=True)
def nobody_s_home(monkeypatch, tmp_path) -> Path:
    """The user's own folder is a temp folder for the length of a test.

    An installed mono keeps its data under that folder when none is named. No test, and
    no program a test starts, can then reach the data of whoever runs the tests.
    """
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    return tmp_path / "user"


@pytest.fixture
def zone():
    """Put the clock on the wall far from UTC, in a zone that has summer time."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = ZONE
    time.tzset()
    yield ZoneInfo(ZONE)
    os.environ.pop("TZ")
    if before is not None:
        os.environ["TZ"] = before
    time.tzset()


@pytest.fixture
def at(monkeypatch, zone):
    """Set the moment: at("09:30") makes it that time of day here, today unless a day is given."""

    def at(hhmm: str, day: date = TODAY) -> datetime:
        moment = datetime.combine(day, time_of_day.fromisoformat(hhmm), zone).astimezone(UTC)
        monkeypatch.setattr(clock, "now", lambda: moment)
        return moment

    return at


@pytest.fixture
def run(capsys):
    """Run the command line in-process and capture everything it prints."""

    def run(*argv: str, home: Path | None = None) -> Result:
        args = (["--home", str(home)] if home else []) + [str(a) for a in argv]
        capsys.readouterr()
        try:
            code = cli.main(args)
        except SystemExit as exit_:
            code = exit_.code if isinstance(exit_.code, int) else 1
        captured = capsys.readouterr()
        return Result(code, captured.out, captured.err)

    return run


@pytest.fixture
def home(tmp_path) -> Path:
    """A fresh data home, outside every work tree."""
    path = tmp_path / "home"
    assert not in_git_work_tree(path), "run the tests with a temp folder outside any repository"
    homes.create(path)
    with db.session(path):
        pass
    return path


@pytest.fixture
def conn(home):
    """The store of a fresh data home, open for the length of a test."""
    with db.session(home) as conn:
        yield conn


@pytest.fixture
def demo(tmp_path) -> Path:
    """An invented data home."""
    from mono import demo as generator

    return generator.build(tmp_path / "demo", seed=1, today=TODAY)


# A stand-in for launchctl, for a machine with no launchd. $LAUNCHD is a folder. Every
# line it was asked goes into `asked` there, and `loaded` holds one file for each service
# that is loaded: what `print` says of it, in the shape launchctl prints. Two files change
# how it behaves: `refuses` makes a bootstrap fail, and `fails` makes whatever is started
# leave at once with a code.
A_LAUNCHCTL = r"""#!/bin/sh
printf '%s\n' "$*" >>"$LAUNCHD/asked"
say() {
    if [ -f "$LAUNCHD/fails" ]; then now='spawn scheduled' pid='' left=78
    else now=running pid=$$ left='(never exited)'; fi
    {
        printf 'gui/%s/%s = {\n\tactive count = 1\n' "$(id -u)" "$1"
        printf '\ttype = LaunchAgent\n\tstate = %s\n\n' "$now"
        printf '\tprogram = /somewhere/a-program\n\tdefault environment = {\n'
        printf '\t\tPATH => /usr/bin:/bin\n\t}\n\n'
        [ -z "$pid" ] || printf '\tpid = %s\n' "$pid"
        printf '\tlast exit code = %s\n}\n' "$left"
    } >"$LAUNCHD/loaded/$1"
}
case ${1-} in
print)
    cat "$LAUNCHD/loaded/${2##*/}" 2>/dev/null || exit 113
    ;;
bootstrap)
    name=${3##*/}
    name=${name%.plist}
    [ -f "$3" ] || exit 5
    [ ! -f "$LAUNCHD/loaded/$name" ] || exit 37
    if [ -f "$LAUNCHD/refuses" ]; then
        echo 'Bootstrap failed: 5: Input/output error, mzqleaklaunchctl' >&2
        exit 5
    fi
    say "$name"
    ;;
bootout)
    rm "$LAUNCHD/loaded/${2##*/}" 2>/dev/null || exit 113
    ;;
kickstart)
    [ "$2" = -k ] && [ -f "$LAUNCHD/loaded/${3##*/}" ] || exit 113
    say "${3##*/}"
    ;;
*)
    exit 64
    ;;
esac
"""


@pytest.fixture(autouse=True)
def launchd(monkeypatch, tmp_path_factory) -> Path:
    """launchctl is a stand-in for the length of a test. This is the folder it keeps.

    `mono start`/`stop`/`restart`/`status` and `mono update` ask launchctl about services by
    name, and on a Mac where mono is installed those names are taken. No test, and no program
    a test starts, can then stop, start or replace the services of whoever runs the tests.
    """
    folder = tmp_path_factory.mktemp("launchd")
    (folder / "bin").mkdir()
    (folder / "state" / "loaded").mkdir(parents=True)
    tool = folder / "bin" / "launchctl"
    tool.write_text(A_LAUNCHCTL)
    tool.chmod(0o755)
    monkeypatch.setenv("LAUNCHD", str(folder / "state"))
    monkeypatch.setenv("PATH", f"{folder / 'bin'}{os.pathsep}{os.environ['PATH']}")
    return folder / "state"


def asked_of(launchd: Path, looks: bool = False) -> list[str]:
    """What launchctl was asked since this was last read. Its looks are left out."""
    try:
        lines = (launchd / "asked").read_text().splitlines()
    except FileNotFoundError:
        return []
    (launchd / "asked").unlink()
    return [line for line in lines if looks or not line.startswith("print ")]


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode()


class Client:
    """A tiny in-process ASGI client, so the tests need no network client at all."""

    def __init__(self, app, host: str = SITE) -> None:
        self.app = app
        self.host = host

    def request(self, method: str, url: str, data: dict | None = None, headers=None) -> Response:
        path, _, query = url.partition("?")
        body = urlencode(data or {}).encode()
        sent = {"host": self.host}
        if method == "POST":
            sent |= {
                "origin": f"http://{self.host}",
                "content-type": "application/x-www-form-urlencoded",
                "content-length": str(len(body)),
            }
        sent |= {k.lower(): v for k, v in (headers or {}).items()}
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": [(k.encode(), v.encode()) for k, v in sent.items() if v is not None],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8321),
        }
        messages: list[dict] = []
        pending = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if pending:
                return pending.pop(0)
            # A browser does not hang up when it has sent its request. It waits for the
            # answer, and an answer that is a file is only sent to one that is waiting.
            return await asyncio.Future()

        async def send(message):
            messages.append(message)

        asyncio.run(self.app(scope, receive, send))
        start = next(m for m in messages if m["type"] == "http.response.start")
        bodies = [m.get("body", b"") for m in messages if m["type"] == "http.response.body"]
        got = {k.decode().lower(): v.decode() for k, v in start["headers"]}
        return Response(start["status"], got, b"".join(bodies))

    def get(self, url: str, **kwargs) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, data: dict | None = None, **kwargs) -> Response:
        return self.request("POST", url, data, **kwargs)


@pytest.fixture
def client(home) -> Client:
    return Client(create_app(home))

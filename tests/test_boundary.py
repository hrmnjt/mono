"""Acceptance test 1: the boundary. Section 3 of the spec outranks everything else."""

import ast
import contextlib
import hashlib
import importlib.util
import re
import subprocess
import threading
import time
from pathlib import Path

import pytest

from mono import cli
from mono.core.home import in_git_work_tree
from mono.web import app as web
from tests.conftest import Client

SRC = Path(web.__file__).parents[1]
REPO = SRC.parents[1]
HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"

# Anything that can open a connection to somewhere else.
NETWORK_CLIENTS = {
    "socket",
    "ssl",
    "http.client",
    "urllib.request",
    "urllib3",
    "requests",
    "httpx",
    "httpx2",
    "aiohttp",
    "websockets",
    "websocket",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
    "telnetlib",
    "nntplib",
    "xmlrpc",
    "asyncio",
    "socketserver",
    "webbrowser",
    "subprocess",
    "multiprocessing",
    "opentelemetry",
    "grpc",
    "pycurl",
    "boto3",
    "paramiko",
}


def sources() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


# --- the data home -----------------------------------------------------------------


def test_there_is_no_default_data_home(run):
    result = run("doctor")
    assert result.code == 2
    assert "no data home" in result.err


@pytest.mark.parametrize("marker", ["dir", "file"])
def test_a_data_home_inside_a_git_work_tree_is_refused(tmp_path, run, marker):
    repo = tmp_path / "repo"
    repo.mkdir()
    if marker == "dir":
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    else:  # a linked work tree or a submodule has a .git file, not a folder
        (repo / ".git").write_text("gitdir: elsewhere\n")
    inside = repo / "deep" / "data"
    for command in ("init", "doctor", "report", "serve"):
        result = run(command, home=inside)
        assert result.code == 2, command
        assert "git work tree" in result.err
    assert not inside.exists()


def test_the_refusal_also_covers_mono_home(tmp_path, run, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("MONO_HOME", str(tmp_path / "data"))
    assert run("init").code == 2
    assert in_git_work_tree(tmp_path / "data")


def test_this_repository_cannot_hold_a_data_home(run):
    assert run("init", home=REPO / "data").code == 2
    assert not (REPO / "data").exists()


def test_the_data_home_is_for_its_owner_alone(home, run):
    assert home.stat().st_mode & 0o777 == 0o700
    for entry in home.rglob("*"):
        assert entry.stat().st_mode & 0o077 == 0, entry.name
    assert "only you can read" in run("doctor", home=home).out
    (home / "config.toml").chmod(0o644)
    result = run("doctor", home=home)
    assert result.code == 1
    assert "FAIL 1 entries in the data home are open to other users" in result.out


def test_doctor_warns_about_cloud_synced_folders(tmp_path, run):
    synced = tmp_path / "Dropbox" / "home"
    assert run("init", home=synced).code == 0
    assert (
        "warn the data home looks like it syncs to a cloud service (Dropbox)"
        in run("doctor", home=synced).out
    )


def test_gitignore_refuses_databases_backups_and_exports(tmp_path):
    ignore = (REPO / ".gitignore").read_text()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(ignore)
    names = [
        "mono.db",
        "mono.db-wal",
        "x.sqlite",
        "backups/mono-1.db",
        "exports/a.json",
        "mono-export-1.json",
        "detail.log",
        "errors.log",
        "config.toml",
    ]
    checked = subprocess.run(
        ["git", "-C", str(tmp_path), "check-ignore", *names], capture_output=True, text=True
    )
    assert checked.stdout.split() == names


# --- the network -------------------------------------------------------------------


def test_the_server_binds_to_loopback_only(home):
    server = web.server(home, port=0)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.02)
        assert server.started
        bound = {sock.getsockname()[0] for s in server.servers for sock in s.sockets}
        assert bound == {"127.0.0.1"}
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_the_bind_address_is_not_a_setting():
    assert web.HOST == "127.0.0.1"
    serve = cli._parser().parse_args(["serve"])
    assert set(vars(serve)) == {"home", "debug", "run", "where", "port"}
    for path in sources():
        assert "0.0.0.0" not in path.read_text(), path.name


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "evil.example:8321",
        "127.0.0.1.evil.example",
        "0.0.0.0:8321",
        "192.168.1.20:8321",
        "[::1]:8321",
        "",
    ],
)
def test_a_request_for_another_host_name_is_refused(home, host):
    response = Client(web.create_app(home), host=host).get("/")
    assert response.status == 421
    assert "<" not in response.text


@pytest.mark.parametrize("host", ["127.0.0.1:8321", "localhost:8321", "127.0.0.1", "LOCALHOST:9"])
def test_loopback_names_are_served(home, host):
    assert Client(web.create_app(home), host=host).get("/today").status == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://evil.example"},
        {"origin": "https://127.0.0.1:8321"},
        {"origin": "http://127.0.0.1:9999"},
        {"origin": "http://localhost:8321"},  # another origin, even if it is this machine
        {"origin": "null"},
        {"origin": None},  # no Origin and nothing else to go on
        {"origin": None, "sec-fetch-site": "cross-site"},
        {"origin": None, "sec-fetch-site": "same-site"},
        {"origin": None, "sec-fetch-site": "none"},
        {"origin": "null", "sec-fetch-site": "cross-site"},  # a sandboxed frame elsewhere
        {"origin": "http://evil.example", "sec-fetch-site": "same-origin"},  # the two disagree
        {"sec-fetch-site": "cross-site"},  # our origin, but the browser says another site
    ],
)
def test_a_write_from_another_site_is_refused(client, headers):
    assert client.post("/undo", headers=headers).status == 403


def test_a_write_from_the_app_itself_passes_the_fence(client):
    assert client.post("/undo").status == 303
    same_origin = {"origin": None, "sec-fetch-site": "same-origin"}
    assert client.post("/undo", headers=same_origin).status == 303
    # A form posted without the script: the pages send no referrer, so a browser sends
    # `Origin: null` with it. Seen in a real browser; without this no form works unscripted.
    plain_form = {"origin": "null", "sec-fetch-site": "same-origin"}
    assert client.post("/undo", headers=plain_form).status == 303
    assert client.post("/undo", headers={"sec-fetch-site": "same-origin"}).status == 303


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_are_refused(client, method):
    assert client.request(method, "/").status == 405


def test_every_response_forbids_other_hosts(client):
    for url in ("/", "/today", "/static/app.css", "/nothing-here"):
        policy = client.get(url).headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "http" not in policy
    assert client.get("/today").headers["cache-control"] == "no-store"


def test_no_page_refers_to_another_host():
    files = [*SRC.rglob("*.html"), *SRC.rglob("*.css"), *SRC.rglob("*.js")]
    assert len(files) >= 4
    for path in files:
        text = path.read_text()
        assert not re.search(r"(?:https?:|wss?:)?//[\w-]", text), path.name


def test_htmx_is_the_vendored_copy(client):
    vendored = SRC / "web" / "static" / "htmx.min.js"
    assert hashlib.sha256(vendored.read_bytes()).hexdigest() == HTMX_SHA256
    assert 'src="/static/htmx.min.js"' in client.get("/today").text
    assert client.get("/static/htmx.min.js").status == 200


def test_the_stock_docs_pages_are_off(client):
    # FastAPI's /docs and /redoc pull their scripts from a CDN.
    for url in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(url).status == 404


def test_nothing_under_src_imports_a_network_client():
    seen = set()
    for path in sources():
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for name in names:
                seen.add(name)
                parts = name.split(".")
                prefixes = {".".join(parts[: i + 1]) for i in range(len(parts))}
                assert not prefixes & NETWORK_CLIENTS, f"{path.name} imports {name}"
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "__import__":
                raise AssertionError(f"{path.name} imports by name at line {node.lineno}")
    assert "sqlite3" in seen  # the scan really did read the imports


def test_telemetry_is_off_and_cannot_be_switched_on_from_outside(home, monkeypatch):
    # FastAPI ships OpenTelemetry hooks. They are inert without an exporter, and
    # mono also turns them off in code. This fails if either stops being true.
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9/")
    app = web.create_app(home).app
    assert app._telemetry["auto_configure"] is False
    assert not any(app._telemetry[signal] for signal in ("tracing", "metrics", "logs"))
    assert app._native_telemetry.enabled() is False
    for module in ("opentelemetry.sdk", "opentelemetry.exporter"):
        with contextlib.suppress(ModuleNotFoundError):
            assert importlib.util.find_spec(module) is None, f"{module} is installed"


# --- errors ------------------------------------------------------------------------


def test_raised_errors_never_interpolate_values():
    """Every `raise` in src/mono passes literals only. Facts go in as keywords."""
    raises = 0
    for path in sources():
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                raises += 1
                for arg in node.exc.args:
                    ok = isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    assert ok, f"{path.name}:{node.lineno} builds its message at run time"
    assert raises >= 5

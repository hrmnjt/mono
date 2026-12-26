"""Acceptance test 1: the boundary. Section 3 of the spec outranks everything else."""

import ast
import contextlib
import gzip
import hashlib
import importlib.util
import os
import pwd
import re
import subprocess
import threading
import time
from pathlib import Path

import pytest

from mono import cli
from mono.core import home as homes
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


def test_a_checkout_has_no_default_data_home(run, nobody_s_home):
    assert not homes.installed()  # these tests run from a checkout: the code is in a work tree
    for command in ("doctor", "init", "serve"):
        result = run(command)
        assert result.code == 2, command
        assert "no data home" in result.err and "mono dev" in result.err
    assert not nobody_s_home.exists()


def test_an_installed_mono_keeps_its_data_in_one_fixed_place(run, nobody_s_home, monkeypatch):
    monkeypatch.setattr(homes, "installed", lambda: True)
    monkeypatch.setenv("XDG_DATA_HOME", str(nobody_s_home / "elsewhere"))  # it is not asked
    default = nobody_s_home / ".local" / "share" / "mono-data"
    assert run("doctor").code == 2 and not default.exists()  # nothing makes it but `mono init`
    made = run("init")
    assert made.code == 0 and "Created the data home" in made.out
    assert (default / "config.toml").is_file() and not (nobody_s_home / "elsewhere").exists()
    assert default.stat().st_mode & 0o777 == 0o700
    assert run("tasks", "add", "Renew the car registration", "--area", "personal").code == 0
    assert run("doctor").code == 0


def test_a_folder_that_is_named_comes_before_the_default(run, home, nobody_s_home, monkeypatch):
    monkeypatch.setattr(homes, "installed", lambda: True)
    default = nobody_s_home / ".local" / "share" / "mono-data"
    assert run("doctor", home=home).code == 0
    monkeypatch.setenv("MONO_HOME", str(home))
    assert run("doctor").code == 0
    assert not default.exists()


def test_the_default_is_refused_like_any_other_folder_inside_a_work_tree(
    run, nobody_s_home, monkeypatch
):
    monkeypatch.setattr(homes, "installed", lambda: True)
    (nobody_s_home / ".git").mkdir(parents=True)  # someone keeps their own folder in git
    refused = run("init")
    assert refused.code == 2 and "git work tree" in refused.err
    assert not (nobody_s_home / ".local").exists()


def test_the_tests_cannot_reach_the_data_home_of_whoever_runs_them(tmp_path, monkeypatch):
    theirs = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()  # whatever the surroundings say
    assert Path.home().resolve() != theirs and tmp_path.resolve() in Path.home().resolve().parents
    assert os.environ["HOME"] == str(tmp_path / "user")  # and so for a program a test starts
    monkeypatch.setattr(homes, "installed", lambda: True)
    found = homes.locate(None)
    assert found == (tmp_path / "user" / homes.DEFAULT).resolve()
    assert theirs not in found.parents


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


# --- the one other host name: a tunnel on this machine --------------------------------------

TUNNEL = "mono.example.com"
SIGNED_IN = {web.ACCESS_TOKEN: "a-token-the-tunnel-has-already-checked"}


def name_the_tunnel(home, value: str = f'"{TUNNEL}"') -> None:
    config = home / "config.toml"
    text = config.read_text()
    assert text.count('host = ""') == 1  # `mono init` leaves the tunnel unnamed
    config.write_text(text.replace('host = ""', f"host = {value}"))


@pytest.fixture
def tunnelled(home) -> Client:
    """The app as a tunnel reaches it: addressed by the name the owner set."""
    name_the_tunnel(home)
    return Client(web.create_app(home), host=TUNNEL)


def test_with_no_tunnel_named_its_host_name_is_refused_like_any_other(home):
    assert web.tunnel_host(home) is None
    there = Client(web.create_app(home), host=TUNNEL)
    assert there.get("/today", headers=SIGNED_IN).status == 421
    assert there.post("/undo", headers=SIGNED_IN | {"origin": f"https://{TUNNEL}"}).status == 421


def test_the_tunnel_name_is_served_once_the_owner_names_it(tunnelled, home):
    assert tunnelled.get("/today", headers=SIGNED_IN).status == 200
    shouted = Client(web.create_app(home), host=TUNNEL.upper())
    assert shouted.get("/today", headers=SIGNED_IN).status == 200
    # Loopback is served as before, and needs no token.
    assert Client(web.create_app(home)).get("/today").status == 200


@pytest.mark.parametrize("token", [None, ""])
def test_a_request_through_the_tunnel_with_no_sign_in_token_is_refused(tunnelled, token):
    for response in (
        tunnelled.get("/today", headers={web.ACCESS_TOKEN: token}),
        tunnelled.post("/undo", headers={web.ACCESS_TOKEN: token, "origin": f"https://{TUNNEL}"}),
    ):
        assert response.status == 403
        assert response.text == "mono refuses a tunnel with no sign-in before it.\n"


@pytest.mark.parametrize(
    "host",
    [f"{TUNNEL}:8321", f"{TUNNEL}:443", f"evil.{TUNNEL}", f"{TUNNEL}.evil.example",
     f"x{TUNNEL}", "example.com", "evil.example", "192.168.1.20:8321", ""],
)  # fmt: skip
def test_naming_a_tunnel_lets_in_that_one_name_and_no_other(home, host):
    name_the_tunnel(home)
    assert Client(web.create_app(home), host=host).get("/today", headers=SIGNED_IN).status == 421


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": f"https://{TUNNEL}"},
        {"origin": f"https://{TUNNEL}", "sec-fetch-site": "same-origin"},
        {"origin": "null", "sec-fetch-site": "same-origin"},  # a form sent without the script
        {"origin": None, "sec-fetch-site": "same-origin"},
    ],
)
def test_a_write_from_the_apps_own_page_passes_through_the_tunnel(tunnelled, headers):
    assert tunnelled.post("/undo", headers=SIGNED_IN | headers).status == 303


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": f"http://{TUNNEL}"},  # the tunnel's pages are https
        {"origin": f"https://{TUNNEL}:8443"},
        {"origin": f"https://evil.{TUNNEL}"},
        {"origin": "https://evil.example"},
        {"origin": "http://127.0.0.1:8321"},  # a page of the local app is another origin
        {"origin": "null"},
        {"origin": None},
        {"origin": f"https://{TUNNEL}", "sec-fetch-site": "cross-site"},
        {"origin": f"https://{TUNNEL}", "sec-fetch-site": "same-site"},  # a sibling host name
        {"origin": "https://evil.example", "sec-fetch-site": "same-origin"},
    ],
)
def test_a_write_from_another_site_is_refused_through_the_tunnel_too(tunnelled, headers):
    assert tunnelled.post("/undo", headers=SIGNED_IN | headers).status == 403


def test_a_page_reached_through_the_tunnel_cannot_write_to_the_local_address(tunnelled, home):
    local = Client(web.create_app(home))
    assert local.post("/undo", headers={"origin": f"https://{TUNNEL}"}).status == 403
    assert local.post("/undo").status == 303


def test_naming_a_tunnel_does_not_change_where_mono_listens(home):
    name_the_tunnel(home)
    server = web.server(home, port=0)
    assert (server.config.host, server.config.proxy_headers) == ("127.0.0.1", False)
    test_the_server_binds_to_loopback_only(home)


@pytest.mark.parametrize(
    "value",
    ['"https://mzqleakhost.example.com"', '"mzqleakhost.example.com:443"', '"mzqleakhost"',
     '"mzqleakhost.example.com/path"', '"*.mzqleakhost.example.com"', '"mzqleakhost.localhost"',
     '"mzqleakhost.local"', '"192.168.1.20"', '"127.0.0.1"', '"mzqleak host.example.com"',
     '["mzqleakhost.example.com"]', "7"],
)  # fmt: skip
def test_a_tunnel_name_that_is_not_a_bare_host_name_stops_the_app(home, run, value):
    name_the_tunnel(home, value)
    with pytest.raises(web.safe.SafeError, match=r"config\.toml: tunnel\.host must be"):
        web.create_app(home)
    serve = run("--debug", "serve", home=home)
    assert serve.code == 2 and "config.toml: tunnel.host must be" in serve.err
    doctor = run("doctor", home=home)
    assert doctor.code == 1 and "FAIL config.toml: tunnel.host must be" in doctor.out
    assert "mzqleak" not in serve.text + doctor.text + run("report", home=home).text


def test_doctor_says_a_tunnel_is_named_and_never_names_it(home, run):
    assert "ok   mono answers to 127.0.0.1 and localhost only" in run("doctor", home=home).out
    name_the_tunnel(home, '"Mono.Example.com "')  # case and stray spaces are forgiven
    assert web.tunnel_host(home) == TUNNEL
    said = run("doctor", home=home).out + run("report", home=home).out
    assert "warn mono also answers to a tunnel's host name; keep a sign-in in front of it" in said
    assert "example.com" not in said.lower()
    (home / "config.toml").write_text("")  # a data home from before there was this setting
    assert web.tunnel_host(home) is None


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_are_refused(client, method):
    assert client.request(method, "/").status == 405


def test_every_response_forbids_other_hosts(client):
    for url in ("/", "/today", "/static/app.css", "/nothing-here"):
        policy = client.get(url).headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "http" not in policy
    assert client.get("/today").headers["cache-control"] == "no-store"


def test_only_the_script_and_the_styles_are_kept_and_only_by_the_browser(client):
    """A page holds the owner's data and is never kept. mono's own files hold none of it."""
    page = client.get("/today")
    assert page.headers["cache-control"] == "no-store"
    files = re.findall(r'(?:src|href)="(/static/[^"]+)"', page.text)
    assert len(files) == 3
    for address in files:
        assert re.fullmatch(r"/static/[\w.]+\?v=[0-9a-f]+", address)
        kept = client.get(address)
        assert kept.status == 200
        assert kept.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert "default-src 'self'" in kept.headers["content-security-policy"]
        # Asked for without its version, a file is not kept: an old copy never passes for new.
        assert client.get(address.partition("?")[0]).headers["cache-control"] == "no-store"
    for address in ("/today?v=1", "/?v=1", "/static/nothing.js?v=1", "/static/../today?v=1"):
        assert client.get(address).headers["cache-control"] == "no-store"
    wrote = client.post("/undo?v=1", {"next": "today"}, headers={"prefer": "return=minimal"})
    assert wrote.headers["cache-control"] == "no-store"


def test_a_static_file_that_changes_is_asked_for_by_a_new_address(tmp_path, monkeypatch):
    (tmp_path / "static").mkdir()
    for name in ("app.js", "app.css"):
        (tmp_path / "static" / name).write_text("")
    monkeypatch.setattr(web, "_WEB", tmp_path)
    before = web.static_version()
    assert re.fullmatch(r"[0-9a-f]+", before) and web.static_version() == before
    later = (tmp_path / "static" / "app.js").stat().st_mtime_ns + 1_000_000_000
    os.utime(tmp_path / "static" / "app.js", ns=(later, later))
    assert web.static_version() != before


def test_no_page_refers_to_another_host():
    files = [*SRC.rglob("*.html"), *SRC.rglob("*.css"), *SRC.rglob("*.js")]
    assert len(files) >= 4
    for path in files:
        text = path.read_text()
        assert not re.search(r"(?:https?:|wss?:)?//[\w-]", text), path.name


def test_htmx_is_the_vendored_copy(client):
    vendored = SRC / "web" / "static" / "htmx.min.js"
    assert hashlib.sha256(vendored.read_bytes()).hexdigest() == HTMX_SHA256
    asked = re.search(r'src="(/static/htmx\.min\.js\?v=[0-9a-f]+)"', client.get("/today").text)
    served = client.get(asked[1])  # what a page is given is that same file, byte for byte
    assert served.status == 200 and hashlib.sha256(served.body).hexdigest() == HTMX_SHA256
    packed = client.get(asked[1], headers={"accept-encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip"
    assert hashlib.sha256(gzip.decompress(packed.body)).hexdigest() == HTMX_SHA256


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


def test_nothing_under_src_starts_another_program():
    """No git, no uv, nothing else: the app cannot fetch or update through a helper either."""
    starters = ("system", "popen", "exec", "spawn", "posix_spawn", "fork", "startfile")
    seen = 0
    for path in sources():
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == "os":
                names = [node.attr]
            elif isinstance(node, ast.ImportFrom) and node.module == "os":
                names = [alias.name for alias in node.names]
            seen += len(names)
            for name in names:
                assert not name.startswith(starters), f"{path.name}:{node.lineno} uses os.{name}"
    assert seen >= 5  # the scan really did read what is used from os


def test_the_app_has_no_update_command(run):
    """`mono update` is the installer's: its launcher answers it. The app does not know it."""
    refused = run("update")
    assert refused.code == 2 and "was not accepted" in refused.err
    helped = run("--help")
    assert helped.code == 0 and "mono update" in helped.out and "installer" in helped.out


def test_the_app_has_no_dev_command(run):
    """`mono dev` is a checkout's development tool, under tools/. The app does not know it."""
    refused = run("dev")
    assert refused.code == 2 and "was not accepted" in refused.err
    helped = run("--help")
    assert helped.code == 0 and "mono dev" in helped.out and "development tool" in helped.out
    assert not hasattr(web, "DEV_PORT")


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

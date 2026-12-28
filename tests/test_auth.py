"""The login. The shared app gets an auth.json of its own for each test."""

import json
import re
import sys
import threading
import time
from collections.abc import Iterator
from http.client import HTTPConnection, HTTPResponse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest
from homebase.cli.cli import main
from homebase.server import auth

from tests.conftest import PASSWORD

READER = "only for reading"


class Client:
    """One browser: keeps its cookie, follows no redirect."""

    def __init__(self, base: str):
        self.netloc = urlsplit(base).netloc
        self.cookie = ""
        self.set_cookie = ""

    def __call__(
        self,
        method: str,
        path: str,
        form: dict | None = None,
        body: dict | None = None,
        **headers: str,
    ) -> tuple[HTTPResponse, str]:
        sent = {k.replace("_", "-"): v for k, v in headers.items()}
        data = None
        if form is not None:
            data = urlencode(form)
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        if body is not None:
            data = json.dumps(body)
            sent["Content-Type"] = "application/json"
        if self.cookie:
            sent["Cookie"] = self.cookie
        connection = HTTPConnection(self.netloc, timeout=10)
        connection.request(method, path, data, sent)
        response = connection.getresponse()
        text = response.read().decode(errors="replace")
        connection.close()
        if set_cookie := response.headers.get("set-cookie"):
            self.set_cookie = set_cookie
            self.cookie = set_cookie.partition(";")[0]
        return response, text

    def status(self, method: str, path: str, **kwargs) -> int:
        return self(method, path, **kwargs)[0].status

    def log_in(self, password: str = PASSWORD, next: str = "/") -> str:
        response, text = self(
            "POST", "/login", form={"password": password, "next": next}
        )
        assert response.status == 303, text
        return response.headers["location"]


@pytest.fixture
def empty(base_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The app without a password."""
    monkeypatch.setattr(auth, "store", auth.Store(tmp_path / "auth.json"))
    monkeypatch.setattr(auth, "_failures", {})
    return base_url


@pytest.fixture
def base(empty: str) -> str:
    auth.store.set_first_password(PASSWORD)
    return empty


def _reader(base: str) -> Client:
    with auth.store.edit() as data:
        data["reader"] = auth.hash_password(READER)
    client = Client(base)
    assert client.log_in(READER) == "/handbook"
    return client


def _token(owner: Client, scope: str) -> str:
    response, text = owner(
        "POST", "/api/access/tokens", body={"name": "t", "scope": scope}
    )
    assert response.status == 201, text
    return json.loads(text)["token"]


def _owner(base: str) -> Client:
    client = Client(base)
    client.log_in()
    return client


# --- Deny by default ---

OPEN = {"/login", "/setup", "/health"}
READERS = {
    ("GET", "/handbook"),
    ("GET", "/handbook/document/{id}"),
    ("GET", "/handbook/record/{entity_type}/{id}"),
    ("GET", "/handbook/print"),
    ("GET", "/handbook.pdf"),
    ("GET", "/files/{name}"),
    ("HEAD", "/health"),
    ("GET", "/health"),
    ("POST", "/logout"),
}


def _routes() -> list[tuple[str, str]]:
    from homebase.server.api import app

    found = []
    routes = list(app.routes)
    while routes:
        route = routes.pop()
        if inner := getattr(route, "original_router", None):
            routes += inner.routes
        elif methods := getattr(route, "methods", None):
            found += [(method, route.path) for method in methods]  # type: ignore[attr-defined]
    assert len(found) > 60
    return found


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def test_every_route_needs_a_login(base: str) -> None:
    nobody = Client(base)
    unknown = [("GET", "/nothing"), ("POST", "/api/nothing"), ("GET", "/docs")]
    for method, path in _routes() + unknown:
        if path in OPEN:
            continue
        for accept in ("text/html", "application/json"):
            response, _ = nobody(method, _fill(path), accept=accept)
            assert response.status in (401, 303), (method, path)
            if response.status == 303:
                assert response.headers["location"].startswith("/login"), path


def test_a_reader_reaches_the_handbook_only(base: str) -> None:
    reader = _reader(base)
    for method, path in sorted(_routes(), key=lambda r: r[1] == "/logout"):
        if path in ("/login", "/setup"):
            continue
        response, text = reader(method, _fill(path), accept="text/html")
        refused = response.status == 403 or (
            response.status == 303 and response.headers["location"] == "/handbook"
        )
        assert refused != ((method, path) in READERS), (method, path)


def test_reader_pages(base: str) -> None:
    reader = _reader(base)
    response, page = reader("GET", "/handbook")
    assert response.status == 200
    assert "Log out" in page and "Edit (for the owner)" not in page
    assert "Create the handbook" not in page
    response, _ = reader("GET", "/", accept="text/html")
    assert response.headers["location"] == "/handbook"
    response, _ = reader("GET", "/settings", hx_request="true")
    assert (response.status, response.headers["hx-redirect"]) == (403, "/handbook")


def test_removing_the_reader_password_ends_its_sessions(base: str) -> None:
    reader = _reader(base)
    assert _owner(base).status("DELETE", "/api/access/reader") == 200
    assert reader.status("GET", "/handbook") == 401


# --- First start ---


def test_setup(empty: str) -> None:
    browser = Client(empty)
    response, _ = browser("GET", "/inventory/host", accept="text/html")
    assert response.headers["location"] == "/setup"
    response, _ = browser("GET", "/login")
    assert response.headers["location"] == "/setup"
    response, text = browser("GET", "/api/schema")
    assert response.status == 401 and "/setup" in text
    response, page = browser("GET", "/setup")
    assert response.status == 200 and 'autocomplete="new-password"' in page

    for first, again in (("short", "short"), (PASSWORD, PASSWORD + "x")):
        form = {"password": first, "again": again}
        assert browser.status("POST", "/setup", form=form) == 422
    assert auth.store.read()["owner"] is None

    form = {"password": PASSWORD, "again": PASSWORD}
    assert browser.status("POST", "/setup", form=form) == 303
    assert browser.status("GET", "/") == 200
    stored = auth.store.path.read_text()
    assert PASSWORD not in stored
    assert browser.cookie.partition("=")[2] not in stored
    if sys.platform != "win32":
        assert auth.store.path.stat().st_mode & 0o777 == 0o600

    other = Client(empty)
    taken = {"password": "somebody else", "again": "somebody else"}
    assert other.status("POST", "/setup", form=taken) == 403
    response, _ = other("GET", "/setup")
    assert response.headers["location"] == "/login"
    assert not auth.store.set_first_password("somebody else")


def test_setup_race(empty: str) -> None:
    won = []
    threads = [
        threading.Thread(
            target=lambda n=n: won.append(auth.store.set_first_password(f"password{n}"))
        )
        for n in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert won.count(True) == 1


def test_settings_of_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(auth, "enabled", True)
    monkeypatch.setattr(auth, "store", auth.store)
    monkeypatch.setenv("HOMEBASE_LOGIN", "false")
    with pytest.raises(SystemExit, match="must be on or off"):
        auth.start(tmp_path / "db.json")
    monkeypatch.setenv("HOMEBASE_LOGIN", "off")
    auth.start(tmp_path / "db.json")
    assert not auth.enabled and capsys.readouterr().err.count("\n") == 1
    monkeypatch.delenv("HOMEBASE_LOGIN")
    monkeypatch.setenv("HOMEBASE_PASSWORD", "short")
    with pytest.raises(SystemExit, match="At least 10"):
        auth.start(tmp_path / "db.json")
    monkeypatch.setenv("HOMEBASE_PASSWORD", "from the environment")
    auth.start(tmp_path / "db.json")
    assert auth.verify("from the environment", auth.store.read()["owner"])
    monkeypatch.setenv("HOMEBASE_PASSWORD", "a later, other one")
    auth.start(tmp_path / "db.json")  # only the first password
    assert auth.verify("from the environment", auth.store.read()["owner"])


def test_login_off(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "enabled", False)
    nobody = Client(base)
    response, page = nobody("GET", "/settings/login")
    assert response.status == 200 and "Login is off" in page
    assert "Change password" not in page and 'action="/logout"' not in page
    assert "Login is off" in nobody("GET", "/settings/tokens")[1]
    body = {"name": "t", "scope": "full"}
    assert nobody.status("POST", "/api/access/tokens", body=body) == 403
    for path in ("/login", "/setup"):
        response, _ = nobody("GET", path)
        assert response.headers["location"] == "/"


# --- Logging in ---


def test_login_and_logout(base: str) -> None:
    browser = Client(base)
    response, _ = browser("GET", "/inventory/host?q=a", accept="text/html")
    assert response.headers["location"] == "/login?next=/inventory/host%3Fq%3Da"
    response, page = browser("POST", "/login", form={"password": "not the password"})
    assert response.status == 401 and "Wrong password." in page
    assert not browser.cookie

    assert browser.log_in(next="/inventory/host?q=a") == "/inventory/host?q=a"
    assert "HttpOnly" in browser.set_cookie and "SameSite=lax" in browser.set_cookie
    assert "Path=/" in browser.set_cookie and "Secure" not in browser.set_cookie
    response, page = browser("GET", "/")
    assert response.status == 200 and 'action="/logout"' in page
    assert response.headers["cache-control"] == "no-store"
    response, _ = browser("GET", "/static/app.js")
    assert response.headers["cache-control"] == "no-cache"

    first = browser.cookie
    browser.log_in()  # a new id, and the old one is gone
    assert browser.cookie != first
    assert len(auth.store.read()["sessions"]) == 1

    assert browser.status("GET", "/logout") != 303  # only a POST logs out
    old = browser.cookie
    assert browser.status("POST", "/logout") == 303
    browser.cookie = old
    assert browser.status("GET", "/") == 401


def test_secure_cookie_behind_https(base: str) -> None:
    browser = Client(base)
    browser(
        "POST", "/login", form={"password": PASSWORD}, x_forwarded_proto="https"
    )  # uvicorn trusts a proxy on this machine
    assert "Secure" in browser.set_cookie


def test_tampered_expired_and_renewed_sessions(base: str) -> None:
    browser = _owner(base)
    real = browser.cookie
    browser.cookie = real[:-2] + ("aa" if not real.endswith("aa") else "bb")
    assert browser.status("GET", "/") == 401

    browser.cookie = real
    browser.set_cookie = ""
    assert browser.status("GET", "/") == 200 and not browser.set_cookie
    with auth.store.edit() as data:
        (session,) = data["sessions"].values()
        session["renewed"] -= 2 * auth.DAY
        session["expires"] -= 2 * auth.DAY
    assert browser.status("GET", "/") == 200 and "Max-Age=2592000" in browser.set_cookie
    browser.set_cookie = ""
    assert browser.status("GET", "/") == 200 and not browser.set_cookie

    data = json.loads(auth.store.path.read_text())
    next(iter(data["sessions"].values()))["expires"] = time.time() - 1
    auth.store.path.write_text(json.dumps(data))  # read again: it changed
    assert browser.status("GET", "/") == 401


@pytest.mark.parametrize(
    "address",
    [
        "//evil.example",
        "/\\evil.example",
        "https://evil.example",
        "evil.example",
        "javascript:alert(1)",
        "/\t/evil.example",
        "/\r\nSet-Cookie: a=b",
        "/login",
        "/logout",
        "",
    ],
)
def test_next_stays_here(base: str, address: str) -> None:
    assert auth.safe_next(address) == "/"
    assert Client(base).log_in(next=address) == "/"


def test_refusals_for_htmx_and_the_api(base: str) -> None:
    nobody = Client(base)
    response, _ = nobody(
        "GET",
        "/settings/menu",
        hx_request="true",
        hx_current_url=f"{base}/document/3?x=1",
    )
    assert response.status == 401
    assert response.headers["hx-redirect"] == "/login?next=/document/3%3Fx%3D1"
    response, text = nobody("PUT", "/api/document/1", body={})
    assert response.status == 401 and "Log in" in json.loads(text)["detail"]


def test_other_sites_cannot_use_the_forms(base: str) -> None:
    browser = _owner(base)
    for path in ("/login", "/setup", "/logout"):
        form = {"password": PASSWORD}
        status = browser.status("POST", path, form=form, sec_fetch_site="cross-site")
        assert status == 403, path
    assert browser.status("GET", "/") == 200


def test_a_stranger_cannot_send_much(base: str) -> None:
    form = {"password": "x" * 20_000}
    assert Client(base).status("POST", "/login", form=form) == 413


def test_guessing_is_limited(base: str) -> None:
    owner = _owner(base)
    token = _token(owner, "full")
    guess = Client(base)
    for _ in range(5):
        assert guess.status("POST", "/login", form={"password": "a guess!!!"}) == 401
    assert guess.status("POST", "/login", form={"password": PASSWORD}) == 429
    assert owner.status("GET", "/") == 200  # sessions and tokens go on
    bearer = f"Bearer {token}"
    assert Client(base).status("GET", "/api/schema", authorization=bearer) == 200
    # Through a proxy each client counts for itself.
    other = Client(base).status(
        "POST", "/login", form={"password": PASSWORD}, x_forwarded_for="10.0.0.9"
    )
    assert other == 303


def test_limit_for_all_clients_together(base: str) -> None:
    for n in range(30):
        auth._attempt(f"client {n}")
    assert Client(base).status("POST", "/login", form={"password": PASSWORD}) == 429


def test_checkpoints_leave_it_alone(base: str) -> None:
    from homebase.core.config import DB_PATH

    response, text = _owner(base)("POST", "/api/settings/checkpoints", body={})
    assert response.status == 200, text
    folder = DB_PATH.parent / "checkpoints" / json.loads(text)["id"]
    assert {p.name for p in folder.iterdir()} == {
        "db.json",
        "schema.yaml",
        "info.json",
    }


def test_no_checkpoint_for_the_refused(
    base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from homebase.core.config import checkpoints

    made: list[int] = []
    monkeypatch.setattr(checkpoints, "daily", lambda: made.append(1))
    nobody = Client(base)
    nobody("POST", "/api/note", body={"text": "x"})
    nobody.log_in()
    assert not made


@pytest.mark.parametrize(
    "content",
    ["", "{", "[]", '{"owner": null}', '{"owner":1,"reader":null}', "\xff"],
)
def test_damaged_file_locks(base: str, content: str) -> None:
    owner = _owner(base)
    auth.store.path.write_text(content, encoding="latin-1")
    for method, path in (("GET", "/"), ("GET", "/setup"), ("POST", "/setup")):
        response, text = owner(method, path, form={} if method == "POST" else None)
        assert response.status == 503 and "auth.json is damaged" in text
    assert auth.store.path.read_text(encoding="latin-1") == content
    assert owner.status("GET", "/health") == 200


def test_reading_goes_on_if_the_file_cannot_be_written(
    base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = _owner(base)
    with auth.store.edit() as data:
        next(iter(data["sessions"].values()))["renewed"] = 0

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(auth, "replace_file", full)
    browser.set_cookie = ""
    assert browser.status("GET", "/") == 200 and not browser.set_cookie


def test_health_tells_nothing(base: str) -> None:
    response, text = Client(base)("GET", "/health")
    assert (response.status, text) == (200, "ok")


# --- Access ---


def test_passwords(base: str) -> None:
    owner, second = _owner(base), _owner(base)
    reader = _reader(base)
    url = "/api/access/password"
    new = "a much better one"

    def change(current: str, password: str) -> int:
        body = {"current": current, "password": password}
        return owner.status("POST", url, body=body)

    assert change("wrong one!!", new) == 422
    assert change(PASSWORD, "short") == 422
    assert change(PASSWORD, READER) == 422
    assert second.status("GET", "/") == 200
    assert change(PASSWORD, new) == 200
    assert owner.status("GET", "/") == 200
    assert second.status("GET", "/") == 401
    assert reader.status("GET", "/handbook") == 200

    same = {"password": new}
    assert owner.status("POST", "/api/access/reader", body=same) == 422
    other = {"password": "another reader one"}
    assert owner.status("POST", "/api/access/reader", body=other) == 200
    assert reader.status("GET", "/handbook") == 401

    assert owner.status("POST", "/api/access/logout-everywhere") == 200
    assert owner.status("GET", "/") == 401
    assert auth.store.read()["sessions"] == {}


def test_tokens(base: str) -> None:
    owner = _owner(base)
    full, sync = _token(owner, "full"), _token(owner, "sync")
    assert full not in auth.store.path.read_text()
    page = owner("GET", "/settings/tokens")[1]
    assert "never used" in page and full not in page

    def ask(token: str, method: str, path: str, **kwargs) -> int:
        header = f"Bearer {token}"
        return Client(base).status(method, path, authorization=header, **kwargs)

    report = {"host": "auth-test", "items": []}
    assert ask(sync, "POST", "/api/sync/docker", body=report) == 200
    assert ask(sync, "GET", "/api/schema") == 403
    assert ask(sync, "GET", "/handbook") == 403
    assert ask(sync, "POST", "/api/note", body={"text": "no"}) == 403
    assert ask(full, "GET", "/api/schema") == 200
    assert ask(full, "GET", "/settings/tokens") == 403
    assert ask(full, "GET", "/settings/login") == 403
    assert ask(full, "POST", "/api/access/tokens", body={}) == 403
    assert ask("hb_wrong", "GET", "/api/schema") == 401
    # A browser is not sent on to the login page for a refused token.
    assert ask("hb_wrong", "GET", "/", accept="text/html") == 401

    tokens = auth.store.read()["tokens"]
    assert all(t["used"] for t in tokens.values())
    before = auth.store.path.stat().st_mtime_ns
    assert ask(full, "GET", "/api/schema") == 200
    assert auth.store.path.stat().st_mtime_ns == before  # once a day at most

    for key in list(tokens):
        assert owner.status("DELETE", f"/api/access/tokens/{key}") == 200
    assert ask(full, "GET", "/api/schema") == 401
    assert ask(sync, "POST", "/api/sync/docker", body=report) == 401


# --- Command line ---


def _cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["homebase", *argv])
    try:
        main()
    except SystemExit as e:
        return int(e.code or 0)
    return 0


def test_cli_token(
    base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.delenv("HOMEBASE_TOKEN", raising=False)
    owner = _owner(base)
    api = f"{base}/api"
    assert _cli(monkeypatch, "--api", api, "timeline") == 1
    assert "HOMEBASE_TOKEN" in capsys.readouterr().err

    full, sync = _token(owner, "full"), _token(owner, "sync")
    for argv in (
        ["--token", full, "--api", api, "timeline"],
        ["--api", api, "timeline", f"--token={full}"],
    ):
        assert _cli(monkeypatch, *argv) == 0, capsys.readouterr().err
    monkeypatch.setenv("HOMEBASE_TOKEN", sync)
    assert _cli(monkeypatch, "--api", api, "timeline") == 1
    assert "may not do that" in capsys.readouterr().err
    monkeypatch.setenv("HOMEBASE_TOKEN", "hb_secretbutwrong")
    assert _cli(monkeypatch, "--api", api, "timeline") == 1
    for argv in (["--token", "hb_secret\nbutwrong"], ["--tok", "hb_secretbutwrong"]):
        assert _cli(monkeypatch, "--api", api, *argv, "timeline") != 0
    out = capsys.readouterr()
    assert "butwrong" not in out.out + out.err


class Elsewhere(BaseHTTPRequestHandler):
    seen: list[str | None] = []
    to = ""

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self.send_response(302)
            self.send_header("Location", self.to)
            self.end_headers()
            return
        self.seen.append(self.headers.get("Authorization"))
        body = b'{"items": []}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def two_servers() -> Iterator[tuple[str, str]]:
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere) for _ in "ab"]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tuple(f"http://127.0.0.1:{s.server_port}" for s in servers)  # type: ignore[misc]
    for server in servers:
        server.shutdown()


def test_cli_keeps_the_token_to_one_server(
    two_servers: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    first, second = two_servers
    monkeypatch.setenv("HOMEBASE_TOKEN", "hb_test")
    Elsewhere.seen = []
    for to in (f"{first}/moved", f"{second}/moved"):
        monkeypatch.setattr(Elsewhere, "to", to)
        assert _cli(monkeypatch, "--api", f"{first}/api", "timeline") == 0
    assert Elsewhere.seen == ["Bearer hb_test", None]
    monkeypatch.setattr(Elsewhere, "to", "/login?next=/api/timeline")
    assert _cli(monkeypatch, "--api", f"{first}/api", "timeline") == 1
    assert "asks for a login" in capsys.readouterr().err


def test_cli_password(
    base: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    owner = _owner(base)
    reader = _reader(base)
    database = tmp_path / "db.json"  # next to the auth.json of this test
    answers: list[str] = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: answers.pop(0))
    argv = ["password", "--db", str(database)]
    assert _cli(monkeypatch, *argv) == 1  # no database there
    database.write_text("{}")
    for typed in (["short"], ["long enough 1", "long enough 2"], [READER, READER]):
        answers[:] = typed
        assert _cli(monkeypatch, *argv) == 1
    assert owner.status("GET", "/") == 200
    answers[:] = ["forgot the old one", "forgot the old one"]
    assert _cli(monkeypatch, *argv) == 0
    assert "forgot the old one" not in capsys.readouterr().out
    assert owner.status("GET", "/") == 401
    assert reader.status("GET", "/handbook") == 200
    assert Client(base).log_in("forgot the old one") == "/"

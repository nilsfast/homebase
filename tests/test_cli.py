"""Drive the command line client against the real app (and a stub for the rest)."""

import io
import json
import os
import subprocess
import sys
import threading
import types
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

import pytest
from homebase.cli.cli import main


def run(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["homebase", *argv])
    try:
        main()
    except SystemExit as e:
        return int(e.code or 0)
    return 0


def test_records(
    base_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def cli(*argv: str) -> str:
        code = run(monkeypatch, "--api", f"{base_url}/api", *argv)
        out, err = capsys.readouterr()
        assert code == 0, err
        return out

    def get(kind: str, ref: str) -> dict:
        number = ref.split()[0].split("/")[1]
        return json.load(urlopen(f"{base_url}/api/inventory/{kind}/{number}"))

    name = "[red]cli box " + "x" * 120
    host = cli("host", "create", name, "--os", "13").split()[0]
    assert get("host", host)["os"] == "13"
    number = host.split("/")[1]

    made = cli(
        *("service", "create", "cli svc", "--port", "80", "--host", number),
        *("--depends-on", f"{host},homebase://{host}", "--criticality", "true"),
    )
    service = get("service", made)
    assert (service["port"], service["criticality"]) == (80, True)
    assert service["depends_on"] == [f"homebase://{host}"] * 2

    sid = str(made.split()[0].split("/")[1])
    cli("service", "update", sid, "--port", "", "--depends-on", "", "--status", "")
    assert not {"port", "depends_on"} & get("service", made).keys()

    exact = json.loads(cli("host", "get", number, "-o", "json"))
    assert exact["name"] == name
    shown = "".join(cli("host", "get", number).split())  # wrapped, not cut off
    assert "[red]clibox" in shown and "x" * 40 in shown
    listed = cli("host", "list", "--q", "cli box x", "-o", "json")
    assert [h["name"] for h in json.loads(listed)] == [name]
    cli("service", "list", "--status", "active", "--where", "name=a b&c")

    assert run(monkeypatch, "--api", f"{base_url}/api", "host", "get", "999999") == 1
    assert "HTTP 404" in capsys.readouterr().err


class Stub(BaseHTTPRequestHandler):
    status = 200
    body = b""
    record_status = 200
    posts: list[tuple[str, bytes]] = []
    gets: list[str] = []
    schema: dict = {}

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.gets.append(self.path)
        if self.path == "/api/schema":
            self._send(200, json.dumps(self.schema).encode())
        elif self.path.startswith("/api/inventory/"):
            self._send(200, b'{"items": [], "total": 0}')
        else:
            self._send(self.status, self.body)

    def do_POST(self) -> None:
        sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.posts.append((self.path, sent))
        answer = {"created": 1, "updated": 0, "missing": 0, "warnings": ["[x] odd"]}
        self._send(self.record_status, json.dumps(answer).encode())

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(Stub, "posts", [])
    monkeypatch.setattr(Stub, "gets", [])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api"
    server.shutdown()
    server.server_close()


def test_awkward_schema(stub: str, monkeypatch: pytest.MonkeyPatch) -> None:
    flag = {"type": "boolean", "label": "100%"}
    names = ["help", "output", "limit", "where", "q", "api", "id", "action"]
    fields = {n: flag for n in ["name", *names]}
    monkeypatch.setattr(
        Stub,
        "schema",
        {"entities": {n: {"fields": fields} for n in ["thing", "export", "sync"]}},
    )
    argv = ("--api", stub, "thing", "list", "--field-help", "true", "--api", "false")
    assert run(monkeypatch, *argv) == 0
    assert Stub.gets[-1] == "/api/inventory/thing?help=true&api=false"
    assert run(monkeypatch, "--api", stub, "thing", "create", "--help") == 0


def test_export(
    stub: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "handbook.pdf"
    target.write_bytes(b"old")

    def export(status: int, body: bytes, *extra: str) -> int:
        monkeypatch.setattr(Stub, "status", status)
        monkeypatch.setattr(Stub, "body", body)
        return run(monkeypatch, "--api", stub, "export", str(target), *extra)

    for status, body in [
        (404, b'{"detail": "No handbook yet"}'),
        (501, b'{"detail": "Install the pdf extra"}'),
        (200, b""),
        (200, b"<html>oops</html>"),
        (200, b"%PDF-1.7 cut off"),
    ]:
        assert export(status, body) == 1
        assert target.read_bytes() == b"old" and not Stub.posts
    assert "Install the pdf extra" in capsys.readouterr().err

    target.chmod(0o600)
    link = tmp_path / "link.pdf"
    link.symlink_to(target)
    monkeypatch.setattr(Stub, "body", b"%PDF-1.7 new %%EOF\n")
    assert run(monkeypatch, "--api", stub, "export", str(link)) == 0
    assert link.is_symlink() and target.stat().st_mode & 0o777 == 0o600
    link.unlink()
    assert run(monkeypatch, "--api", stub, "export", "") == 1
    assert "is a folder" in capsys.readouterr().err
    assert target.read_bytes() == b"%PDF-1.7 new %%EOF\n"
    assert Stub.posts[-1][0] == "/api/export/recorded"
    assert list(tmp_path.iterdir()) == [target]

    assert export(200, b"<html></html>", "--html") == 0
    assert Stub.gets[-1] == "/handbook/print"

    monkeypatch.setattr(Stub, "record_status", 500)
    assert export(200, b"%PDF-2 %%EOF") == 1
    assert target.read_bytes() == b"%PDF-2 %%EOF"
    assert "was written" in capsys.readouterr().err


def test_sync(
    stub: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class CollectorError(Exception):
        pass

    items = [{"key": "a/b", "facts": {}, "labels": {}}]
    fake = types.ModuleType("homebase.collector")
    fake.__dict__.update(CollectorError=CollectorError, collect_docker=lambda: items)
    monkeypatch.setitem(sys.modules, "homebase.collector", fake)
    argv = ("--api", stub, "sync", "docker", "--host-name", "nas")

    assert run(monkeypatch, *argv, "--dry-run") == 0
    assert json.loads(capsys.readouterr().out) == {"host": "nas", "items": items}
    assert not Stub.posts

    assert run(monkeypatch, *argv) == 0
    out, err = capsys.readouterr()
    assert "1 created" in out and "[x] odd" in err
    assert Stub.posts[0][0] == "/api/sync/docker"
    assert not Stub.gets  # no schema needed

    def broken() -> None:
        raise CollectorError("Docker is not running")

    fake.__dict__["collect_docker"] = broken
    assert run(monkeypatch, *argv) == 1
    assert len(Stub.posts) == 1
    assert "Docker is not running" in capsys.readouterr().err


def test_wrong_server(
    stub: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def redirect(self: Stub) -> None:
        self.send_response(301)
        self.send_header("Location", "/elsewhere")
        self.end_headers()

    monkeypatch.setattr(Stub, "schema", {"entities": {"thing": {"fields": {}}}})
    monkeypatch.setattr(Stub, "do_POST", redirect)
    assert run(monkeypatch, "--api", stub, "thing", "create", "x") == 1
    assert "redirects to" in capsys.readouterr().err

    monkeypatch.setattr(Stub, "status", 502)
    monkeypatch.setattr(Stub, "body", b"<html><style>p{}</style><h1>Bad</h1></html>")
    assert run(monkeypatch, "--api", stub, "export", "never.pdf") == 1
    assert "HTTP 502: Bad\n" in capsys.readouterr().err

    monkeypatch.setattr(Stub, "schema", [1])
    assert run(monkeypatch, "--api", stub, "schema") == 1
    assert "JSON from homebase" in capsys.readouterr().err


def test_wide_list_and_ascii_output(stub: str, monkeypatch: pytest.MonkeyPatch) -> None:
    items = [{"id": 1, "name": "ä"}, {"id": 2, "name": "b", "port": 80}]

    def answer(self: Stub) -> None:
        schema: dict = {"entities": {"thing": {"fields": {}}}}
        body = schema if self.path == "/api/schema" else {"items": items}
        self._send(200, json.dumps(body).encode())

    monkeypatch.setattr(Stub, "do_GET", answer)
    for output, expected in [("wide", b"PORT"), ("json", rb"\u00e4")]:
        out = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        monkeypatch.setattr(sys, "stdout", out)
        assert run(monkeypatch, "--api", stub, "thing", "list", "-o", output) == 0
        out.flush()
        assert expected in out.buffer.getvalue()  # type: ignore[attr-defined]


def _serve(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`homebase serve` in `cwd`, up to the point where it would start to listen."""
    code = (
        "import uvicorn; uvicorn.run = lambda *a, **k: None; "
        "from homebase.cli import main; main()"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("HOMEBASE_")}
    return subprocess.run(
        [sys.executable, "-c", code, "serve", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_first_start(tmp_path: Path) -> None:
    example = (Path(__file__).parents[1] / "schema.yaml").read_bytes()
    first = _serve(tmp_path)
    assert first.returncode == 0, first.stderr
    assert "Created" in first.stdout and "serving" in first.stdout
    schema = tmp_path / "schema.yaml"
    assert schema.read_bytes() == example

    schema.write_bytes(example + b"# mine\n")
    again = _serve(tmp_path)
    assert again.returncode == 0 and "Created" not in again.stdout
    assert schema.read_bytes() == example + b"# mine\n"


def test_missing_schema_that_was_asked_for(tmp_path: Path) -> None:
    result = _serve(tmp_path, "--schema", "typo.yaml")
    assert result.returncode != 0 and "typo.yaml" in result.stderr
    assert "serving" not in result.stdout and not list(tmp_path.iterdir())


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_first_start_in_read_only_folder(tmp_path: Path) -> None:
    tmp_path.chmod(0o500)
    try:
        result = _serve(tmp_path)
    finally:
        tmp_path.chmod(0o700)
    assert result.returncode != 0 and "cannot create" in result.stderr
    assert "Traceback" not in result.stderr

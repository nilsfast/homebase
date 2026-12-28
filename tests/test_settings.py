"""The settings pages: saving the schema as text, and checkpoints.

Everything that writes runs in its own server process: a restore would wipe the
other tests' records.
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import log_in

SCHEMA = """\
entities:
  host:
    label: Host
    fields:
      name: string
      ip: {type: string, label: IP Address}
      port: {type: string}
      twin: {type: relation, target: host}
  service:
    fields:
      name: string
"""
EVIL = "<img src=x onerror=alert(1)>"

Call = Callable[..., tuple[int, Any]]


def _caller(base: str) -> Call:
    def call(
        url: str,
        body: dict | None = None,
        method: str | None = None,
        headers: dict | None = None,
    ) -> tuple[int, Any]:
        request = urllib.request.Request(
            base + url,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"Content-Type": "application/json"} | (headers or {}),
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status, text = response.status, response.read().decode()
                kind = response.headers["content-type"]
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read().decode()
            kind = e.headers["content-type"]
        return status, json.loads(text) if "json" in kind else text

    return call


@contextmanager
def running(tmp_path: Path, text: str) -> Iterator[Call]:
    """The app in its own process, on this schema and an empty database."""
    path = tmp_path / "schema.yaml"
    path.write_text(text, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ | {
        "HOMEBASE_SCHEMA_PATH": str(path),
        "HOMEBASE_DB_PATH": str(tmp_path / "db.json"),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "homebase.server.api:app"]
        + ["--port", str(port), "--log-level", "warning"],
        env=env,
    )
    call = _caller(f"http://127.0.0.1:{port}")
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                log_in(f"http://127.0.0.1:{port}")
                break
            except urllib.error.URLError:
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
        yield call
    finally:
        process.terminate()
        process.wait()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Call]:
    with running(tmp_path, SCHEMA) as call:
        yield call


def _version(call: Call) -> str:
    page = call("/settings/yaml")[1]
    return page.split('data-version="')[1].split('"')[0]


def _checkpoints(call: Call) -> int:
    return call("/settings/checkpoints")[1].count('class="doc-row checkpoint-row"')


def test_saving_the_schema(server: Call):
    api = "/api/settings/schema"
    server("/api/inventory/host", {"name": "nas", "ip": "10.0.0.2", "port": "web"})
    server("/api/inventory/host", {"name": "pi", "twin": 1})
    server("/api/inventory/service", {"name": "plex"})
    version = _version(server)
    before = _checkpoints(server)

    # A broken text: reported with its line, saved nowhere, no checkpoint
    status, data = server(f"{api}/check", {"text": "entities:\n  host: [a\n"})
    assert status == 200 and data["error"].startswith("Line 3:")
    broken = {"text": "entities: {}", "version": version}
    status, data = server(api, broken, "PUT")
    assert status == 422 and "at least one entity" in data["detail"]
    assert server(f"{api}/check", {"text": "x" * 1_000_001})[0] == 413
    assert _checkpoints(server) == before

    changed = SCHEMA.replace(
        "      ip: {type: string, label: IP Address}\n", ""
    ).replace("port: {type: string}", "port: {type: number}")
    changed = changed[: changed.index("  service:")]
    status, data = server(f"{api}/check", {"text": changed})
    assert data["effects"][:3] == [
        "1 host has a value for “IP Address”, which will no longer be shown",
        "1 host has a value for “Port” that does not fit",
        "1 service will no longer be shown",
    ]
    assert "Nothing is deleted" in data["effects"][3]
    retargeted = SCHEMA.replace("target: host", "target: service")
    assert server(f"{api}/check", {"text": retargeted})[1]["effects"][0] == (
        "1 host has a value for “Twin” that does not fit"
    )
    assert server(f"{api}/check", {"text": SCHEMA})[1] == {"effects": []}
    assert _version(server) == version  # checking changes nothing

    status, saved = server(api, {"text": changed, "version": version}, "PUT")
    assert status == 200 and saved["previous"] == SCHEMA
    assert len(saved["effects"]) == 4  # as announced
    assert server(f"{api}/check", {"text": changed})[1] == {"effects": []}
    assert _checkpoints(server) == before + 1
    assert "service" not in server("/api/schema")[1]["entities"]

    status, conflict = server(api, {"text": SCHEMA, "version": version}, "PUT")
    assert status == 409 and conflict["text"] == changed
    assert conflict["version"] == saved["version"]
    status, _ = server(api, {"text": SCHEMA, "version": saved["version"]}, "PUT")
    assert status == 200


def test_checkpoints_and_restore(server: Call):
    api = "/api/settings/checkpoints"
    server("/api/inventory/host", {"name": "nas"})
    status, made = server(api, {"name": f"  {EVIL} "})
    assert status == 200
    assert server(api, {"name": "x" * 101})[0] == 422

    server("/api/inventory/host/1", {"name": EVIL}, "PUT")
    server("/api/inventory/host", {"name": "later"})
    labelled = SCHEMA.replace("label: Host", f'label: "{EVIL}"')
    server(
        "/api/settings/schema", {"text": labelled, "version": _version(server)}, "PUT"
    )

    page = server("/settings/checkpoints")[1]
    assert EVIL not in page and "&lt;img src=x" in page
    assert "Since then: 1 new, 1 changed" in page
    assert "New: later (&lt;img" in page
    assert "The schema was different" in page
    for url in ("/settings/yaml", "/settings/sidebar", "/"):
        assert EVIL not in server(url)[1]

    status, restored = server(f"{api}/{made['id']}/restore", method="POST")
    assert status == 200 and restored["schema_restored"] is True
    assert server("/api/inventory/host/1")[1]["name"] == "nas"
    assert server("/api/inventory/host/2")[0] == 404
    assert server("/api/schema")[1]["entities"]["host"]["label"] == "Host"
    shown = server(f"/settings/checkpoints?restored={restored['before']}")[1]
    assert "Restored. The state before is kept" in shown
    assert "read-only, so only" not in shown
    odd = server("/settings/checkpoints?restored=%3Cb%3Eodd&schema_kept=%3Cb%3E")[1]
    assert "Restored." not in odd and "<b>odd" not in odd

    # Undo is a restore of the state kept before
    server(f"{api}/{restored['before']}/restore", method="POST")
    assert server("/api/inventory/host/2")[1]["name"] == "later"

    count = _checkpoints(server)
    assert server(f"{api}/{made['id']}", method="DELETE") == (200, {"deleted": 1})
    assert _checkpoints(server) == count - 1
    assert server(f"{api}/{made['id']}", method="DELETE")[0] == 404
    assert server(f"{api}/nonsense/restore", method="POST")[0] == 404


def test_damaged_checkpoint(server: Call, tmp_path: Path):
    made = server("/api/settings/checkpoints", {"name": "old"})[1]["id"]
    (tmp_path / "checkpoints" / made / "db.json").write_text("{", encoding="utf-8")
    assert "Damaged" in server("/settings/checkpoints")[1]
    status, data = server(f"/api/settings/checkpoints/{made}/restore", method="POST")
    assert status == 422 and "damaged" in data["detail"]


@pytest.mark.parametrize(
    "url", ["/settings", "/settings/yaml", "/settings/checkpoints"]
)
def test_settings_pages(base_url: str, url: str):
    call = _caller(base_url)
    status, page = call(url)
    assert status == 200 and "<html" in page and 'class="settings page-column"' in page
    assert 'class="sidebar-scroll settings-only"' in page
    status, fragment = call(url, headers={"HX-Request": "true"})
    assert status == 200 and "<html" not in fragment
    assert 'class="settings page-column"' in fragment


def test_read_only_and_other_websites(base_url: str, monkeypatch: pytest.MonkeyPatch):
    from homebase.server import settings

    call = _caller(base_url)
    version = _version(call)
    text = settings.schema_text()
    cross = {"Sec-Fetch-Site": "cross-site"}
    body = {"text": text, "version": version}
    assert call("/api/settings/schema", body, "PUT", cross)[0] == 403
    assert call("/api/settings/checkpoints", {}, headers=cross)[0] == 403

    monkeypatch.setattr(settings, "schema_writable", lambda: False)
    status, data = call("/api/settings/schema", body, "PUT")
    assert status == 403 and "read-only" in data["detail"]
    page = call("/settings/yaml")[1]
    assert "schema.yaml is read-only" in page and "yaml-save" not in page
    assert settings.schema_text() == text

"""Runs the real app on a temporary database, once per test session."""

import json
import os
import shutil
import socket
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlencode

import pytest
import uvicorn
from homebase.server import auth  # opens no database

PASSWORD = "correct horse battery"
auth.SCRYPT = (2**4, 8, 1)  # hashing is slow on purpose; not in the tests
# Before anything imports the server: it becomes the first password, also of the
# servers some tests start themselves.
os.environ["HOMEBASE_PASSWORD"] = PASSWORD


@pytest.fixture(scope="session")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    # Must be set before homebase.server is imported: config.py opens the DB then.
    os.environ["HOMEBASE_DB_PATH"] = str(tmp_path_factory.mktemp("db") / "db.json")
    # A copy: tests that save the schema must not touch the repository's file.
    schema = tmp_path_factory.mktemp("schema") / "schema.yaml"
    shutil.copy(Path(__file__).parents[1] / "schema.yaml", schema)
    os.environ["HOMEBASE_SCHEMA_PATH"] = str(schema)
    from homebase.server.api import app

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, args=([sock],), daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "no startup"
            time.sleep(0.02)
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        log_in(url)
        # The CLI cannot use a session: give it a token.
        request = urllib.request.Request(
            f"{url}/api/access/tokens",
            data=b'{"name": "tests", "scope": "full"}',
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            os.environ["HOMEBASE_TOKEN"] = json.load(response)["token"]
        yield url
        server.should_exit = True
        thread.join(timeout=5)


class Sessions(urllib.request.BaseHandler):
    """The session cookie of each server. A browser's cookie jar does not tell ports
    apart, and the tests run several servers on 127.0.0.1."""

    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}

    def http_request(self, request):
        cookie = self.cookies.get(request.host)
        if cookie and not request.has_header("Authorization"):
            request.add_unredirected_header("Cookie", cookie)
        return request

    def http_response(self, request, response):
        if set_cookie := response.headers.get("set-cookie"):
            self.cookies[request.host] = set_cookie.partition(";")[0]
        return response


urllib.request.install_opener(urllib.request.build_opener(Sessions()))


def log_in(url: str) -> None:
    """urlopen() then carries the session of this server."""
    urllib.request.urlopen(f"{url}/login", urlencode({"password": PASSWORD}).encode())

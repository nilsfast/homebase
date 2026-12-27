"""The schema can change while the server runs: every page must survive that."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode


class App:
    """An own server on an own schema and database; remembers every 5xx."""

    def __init__(self, folder: Path, schema: dict):
        self.path = folder / "schema.yaml"
        self.path.write_text(json.dumps(schema), encoding="utf-8")
        self.log = folder / "server.log"
        self.failed: list[str] = []
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        env = os.environ | {
            "HOMEBASE_SCHEMA_PATH": str(self.path),
            "HOMEBASE_DB_PATH": str(folder / "db.json"),
        }
        with self.log.open("w") as log:
            self.server = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "homebase.server.api:app"]
                + ["--port", str(port), "--log-level", "warning"],
                env=env,
                stderr=log,
            )
        deadline = time.monotonic() + 10
        while True:
            try:
                self.call("/api/schema")
                return
            except urllib.error.URLError:
                assert self.server.poll() is None, self.log.read_text()
                assert time.monotonic() < deadline
                time.sleep(0.05)

    def close(self) -> None:
        self.server.terminate()
        self.server.wait()

    def call(
        self,
        url: str,
        body: dict | None = None,
        method: str | None = None,
        form: dict | None = None,
        htmx: bool = False,
    ) -> tuple[int, str]:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if form is not None:
            data, headers = urlencode(form).encode(), {}
        if htmx:  # the page as a fragment, as a link inside the app loads it
            headers["HX-Request"] = "true"
        request = urllib.request.Request(
            self.base + quote(url, safe="/?&=%:,+"),
            data=data,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            if error.code >= 500:
                self.failed.append(f"{error.code} {method or ''} {url}")
            return error.code, error.read().decode()

    def ok(self, url: str, body: dict | None = None, **kwargs) -> dict:
        status, text = self.call(url, body, **kwargs)
        assert status < 300, f"{status} {url}: {text}\n{self.log.read_text()[-3000:]}"
        return json.loads(text)

    def check(self) -> None:
        log = self.log.read_text()
        assert not self.failed, "\n".join(self.failed[:40]) + "\n" + log[-4000:]

"""Runs the real app on a temporary database, once per test session."""

import os
import shutil
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn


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
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        server.should_exit = True
        thread.join(timeout=5)

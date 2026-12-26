"""Deleting with a way back."""

import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from homebase.core import db as storage


def _send(url: str, body: dict | None = None, method: str = "POST"):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    return json.load(urlopen(Request(url, data, headers, method=method)))


def _status(url: str, method: str = "GET") -> int:
    try:
        return urlopen(Request(url, method=method)).status
    except HTTPError as error:
        return error.code


def test_restore_record(base_url: str) -> None:
    api = f"{base_url}/api/inventory/host"
    host = _send(api, {"name": "zz-trash-host", "ip": "10.9.9.9"})["id"]
    before = _send(f"{api}/{host}", method="GET")
    assert _status(f"{api}/{host}/restore", "POST") == 404  # nothing deleted yet

    _send(f"{api}/{host}", method="DELETE")
    assert _send(f"{base_url}/api/search?q=zz-trash-host", method="GET") == []
    links = _send(f"{base_url}/api/links", method="GET")
    assert f"homebase://host/{host}" not in {link["link"] for link in links}
    newer = _send(api, {"name": "zz-trash-newer"})["id"]
    assert newer != host

    assert _send(f"{api}/{host}/restore") == {"id": host}
    assert _send(f"{api}/{host}", method="GET") == before
    assert _status(f"{api}/{host}/restore", "POST") == 404
    for record in (host, newer):
        _send(f"{api}/{record}", method="DELETE")


def test_restored_handbook_gives_way(base_url: str) -> None:
    from homebase.core.config import db

    previous = [d["id"] for d in db.docs.all() if d.get("handbook")]
    api = f"{base_url}/api/document"

    def make() -> int:
        form = urlencode({"title": "zz-trash-book", "markdown": "x"}).encode()
        doc = json.load(urlopen(api, form))["id"]
        _send(f"{api}/{doc}/handbook")
        return doc

    old = make()
    _send(f"{api}/{old}", method="DELETE")
    new = make()
    _send(f"{api}/{old}/restore")
    try:
        assert [d["id"] for d in db.docs.all() if d.get("handbook")] == [new]
        assert _send(f"{api}/{old}", method="GET")["markdown"] == "x"
        assert _status(f"{api}/{old}/restore", "POST") == 404
    finally:  # the database is shared
        db.docs.delete(old)
        db.docs.delete(new)
        db.docs.update_many({i: {"handbook": True} for i in previous})


def test_trash_expires(tmp_path: Path, monkeypatch) -> None:
    table = storage.Database(tmp_path / "db.json").table("t")
    first, second = table.create({"n": "a"}), table.create({"n": "b"})
    table.delete(first)
    later = time.time() + storage.TRASH_SECONDS + 1
    monkeypatch.setattr(storage.time, "time", lambda: later)
    assert not table.restore(first)
    table.delete(second)
    trash = storage.Database(tmp_path / "db.json").trash.all()
    assert [row["record"]["n"] for row in trash] == ["b"]
    assert table.restore(second)
    assert table.get(second) == {"n": "b", "id": second}


@pytest.mark.parametrize("kind", ["inventory/nope/1", "document/999999"])
def test_restore_unknown(base_url: str, kind: str) -> None:
    assert _status(f"{base_url}/api/{kind}/restore", "POST") == 404

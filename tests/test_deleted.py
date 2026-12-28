"""The page "Recently deleted", and deleting for good."""

import json
import time
from html import unescape
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from homebase.core import db as storage


def _send(url: str, body: dict | None = None, method: str = "POST"):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    return json.load(urlopen(Request(url, data, headers, method=method)))


def _page(base_url: str) -> str:
    return urlopen(f"{base_url}/deleted").read().decode()


def test_list_restore_and_purge(base_url: str) -> None:
    api = f"{base_url}/api/inventory/host"
    name = "zz-gone <img src=x>"
    host = _send(api, {"name": name, "ip": "10.8.8.8"})["id"]
    _send(f"{api}/{host}", method="DELETE")

    page = _page(base_url)
    assert "<img src=x>" not in page
    assert name in unescape(page)
    assert "10.8.8.8" in page and "30 days left" in page
    assert f'data-url="/api/inventory/host/{host}"' in page
    fragment = urlopen(Request(f"{base_url}/deleted", headers={"HX-Request": "true"}))
    assert b"<html" not in fragment.read()

    _send(f"{api}/{host}/restore")
    assert f"/api/deleted/host/{host}" not in _page(base_url)

    _send(f"{api}/{host}", method="DELETE")
    purge = f"{base_url}/api/deleted/host/{host}"
    assert _send(purge, method="DELETE") == {"purged": 1}
    assert f"/api/deleted/host/{host}" not in _page(base_url)
    for url, method in ((purge, "DELETE"), (f"{api}/{host}/restore", "POST")):
        with pytest.raises(HTTPError) as error:
            _send(url, method=method)
        assert error.value.code == 404


def test_odd_rows(base_url: str) -> None:
    """A type that left the schema, a connection, a document, a damaged name."""
    from homebase.core.config import db

    gone = db.table("zz_oldtype")
    old = gone.create({"title": "zz-old-thing"})
    gone.delete(old)
    hosts = db.table("host")
    damaged = hosts.create({"name": {"oops": 1}})
    hosts.delete(damaged)
    doc = db.docs.create(
        {"title": "zz-gone-doc", "content": [{"type": "text", "text": "# First line"}]}
    )
    db.docs.delete(doc)

    page = unescape(_page(base_url))
    assert "zz-old-thing" in page and "no longer has the type" in page
    assert f'data-url="/api/inventory/zz_oldtype/{old}"' not in page
    assert f"#{damaged}" in page
    assert "zz-gone-doc" in page and "First line" in page
    for table, row in (("zz_oldtype", old), ("host", damaged), ("_documents", doc)):
        _send(f"{base_url}/api/deleted/{table}/{row}", method="DELETE")
    assert "zz-old-thing" not in _page(base_url)


def test_link_is_named_by_its_ends(base_url: str) -> None:
    from homebase.core.config import db, schema
    from homebase.core.schema import EntityDef
    from homebase.server.trash import _record_name

    host = db.table("host").create({"name": "zz-left"})
    link = EntityDef(
        "zz_link",
        {
            "junction": {"left": "host", "right": "host"},
            "fields": {
                "a": {"type": "relation", "target": "host"},
                "b": {"type": "relation", "target": "host"},
            },
        },
    )
    assert "zz_link" not in schema.entities
    name = _record_name(link, 1, {"a": host, "b": 999999})
    assert name.startswith("Link: zz-left – ") and "deleted" in name
    db.table("host").delete(host)
    db.purge(("host", host))


def test_purge_and_expiry(tmp_path: Path, monkeypatch) -> None:
    database = storage.Database(tmp_path / "db.json")
    table = database.table("t")
    first, second = table.create({"n": "secret-a"}), table.create({"n": "secret-b"})
    table.delete(second)
    table.delete(first)
    assert [row["id"] for row in database.deleted()] == [first, second]

    assert database.purge(("t", second)) == 1
    assert "secret-b" not in (tmp_path / "db.json").read_text()
    assert not table.restore(second)
    newest = database.deleted()[0]["at"]
    later = table.create({"n": "c"})
    table.delete(later)
    assert database.purge(before=newest) == 1  # not what was deleted meanwhile
    assert database.purge() == 1

    # Purged ids stay used up, also after a restart.
    again = storage.Database(tmp_path / "db.json").table("t")
    assert again.create({"n": "d"}) > later

    table.delete(table.create({"n": "old"}))
    future = time.time() + storage.TRASH_SECONDS + 1
    monkeypatch.setattr(storage.time, "time", lambda: future)
    assert database.deleted() == []

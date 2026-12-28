"""What a sync writes down, the owner's notes, and reading both."""

import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from tests.test_cli import run
from tests.test_sync import add, call, item, services, sync


def events(base_url: str, about: str) -> list[dict]:
    url = f"{base_url}/api/timeline?limit=500&record={quote(about)}"
    return json.load(urlopen(url))["items"]


def page(base_url: str, path: str, **headers: str) -> str:
    return urlopen(Request(base_url + path, headers=headers)).read().decode()


def test_sync_events(base_url: str) -> None:
    host = f"homebase://host/{add(base_url, 'host', name='tl-nas')}"
    both = [item("a", "tl-a", ports=["80:80/tcp"]), item("b", "tl-b")]

    def after(*items: dict) -> list[dict]:
        """Sync, and return only the events it added."""
        before = len(events(base_url, host))
        sync(base_url, "tl-nas", *items)
        found = events(base_url, host)
        return found[: len(found) - before]

    [first] = after(*both)
    assert (first["kind"], first["text"], first["on"]) == (
        "first",
        "2 services",
        "tl-nas",
    )
    assert after(*both) == []
    # Run-state comes and goes; it is not news.
    assert after(both[0], item("b", "tl-b", state="exited")) == []

    [change] = after(item("a", "tl-a", image="img:2", ports=["81:80/tcp"]), both[1])
    assert [r["name"] for r in change["records"]] == ["tl-a"]
    assert sorted(change["changes"]) == [
        "Image: img:1 → img:2",
        "Published Ports: added 81:80/tcp; removed 80:80/tcp",
    ]

    # Everything that vanished at once is one entry.
    [gone] = after()
    assert gone["kind"] == "missing"
    assert {r["name"] for r in gone["records"]} == {"tl-a", "tl-b"}
    assert after() == []
    # It came back, with another image than before.
    kinds = [e["kind"] for e in after(both[0], both[1], item("c", "tl-c"))]
    assert sorted(kinds) == ["appeared", "changed", "returned"]

    # The record's own page has its events only, without naming it again.
    a = f"homebase://service/{services('tl-nas')['a']['id']}"
    own = events(base_url, a)
    assert [e["kind"] for e in own] == ["changed", "returned", "missing", "changed"]
    assert own[2]["records"] == [] and own[2]["others"] == 1


def test_what_is_only_new_to_homebase_is_no_event(base_url: str, monkeypatch) -> None:
    from homebase.core.config import schema

    fields = schema.collectors["docker"].fields
    with monkeypatch.context() as patch:
        patch.delitem(fields, "image")
        sync(base_url, "tl-late", item("a", "tl-mapped"))
    add(base_url, "host", name="tl-late")  # the host record is written later, too
    sync(base_url, "tl-late", item("a", "tl-mapped"))
    record = services("tl-late")["a"]
    assert record["image"] == "img:1" and record["host"]
    assert events(base_url, "tl-mapped") == []
    sync(base_url, "tl-late", item("a", "tl-mapped", image="img:2"))
    assert len(events(base_url, "tl-mapped")) == 1


def test_facts_that_are_not_mapped_are_dropped(base_url: str) -> None:
    from homebase.core.config import DB_PATH

    for value in ("tl-secret-1", "tl-secret-2"):
        one = item("a", "tl-unmapped")
        one["facts"] |= {"image_id": value, "compose_file": value, "data": [value]}
        sync(base_url, "tl-unmapped", one)
    assert events(base_url, "tl-unmapped") == []
    assert "tl-secret" not in DB_PATH.read_text()


def test_old_events_go_but_notes_stay(base_url: str, monkeypatch) -> None:
    from homebase.core.config import db
    from homebase.server import timeline

    note = call(base_url, "POST", "/api/note", {"text": "tl-keep me"})[1]["id"]
    monkeypatch.setattr(timeline, "KEEP", 2)
    sync(base_url, "tl-prune", item("a", "tl-prune", image="img:0"))
    for n in range(1, 5):
        sync(base_url, "tl-prune", item("a", "tl-prune", image=f"img:{n}"))
    assert len([e for e in db.events.all() if e["kind"] != "note"]) == 2
    assert events(base_url, "tl-prune")[0]["changes"] == ["Image: img:3 → img:4"]
    assert db.events.get(note)


def test_notes(base_url: str) -> None:
    host = add(base_url, "host", name="TL-Box")
    service = add(base_url, "service", name="tl-dns", host=host)
    evil = "<script>alert(1)</script>"

    def note(**body: str) -> tuple[int, dict]:
        return call(base_url, "POST", "/api/note", body)

    status, made = note(record="tl-DNS", text=f" moved {evil} ")
    assert (status, made["record"]) == (201, "tl-dns")
    assert note(record=f"service/{service}", text="again")[0] == 201
    assert note(record="tl-nobody", text="x")[0] == 404
    assert note(record="", text="x")[0] == 404
    assert note(text="  ")[0] == 422
    other = add(base_url, "service", name="tl-box")
    status, error = note(record="tl-box", text="x")
    assert status == 409
    assert f"host/{host}" in error["detail"] and f"service/{other}" in error["detail"]

    # The host shows what happened on it, also after the record is deleted.
    link = f"homebase://host/{host}"
    path = f"/inventory/service/{service}"
    assert [e["text"] for e in events(base_url, link)] == ["again", f"moved {evil}"]
    for url in (
        path,
        f"/inventory/host/{host}",
        "/timeline",
        f"/timeline?record={link}",
    ):
        for headers in ({}, {"HX-Request": "true"}):
            html = page(base_url, url, **headers)
            assert "moved &lt;script&gt;" in html and evil not in html
            assert ("<html" in html) == (not headers)
    call(base_url, "DELETE", f"/api{path}", None)
    assert events(base_url, link)[0]["records"] == [{"name": "tl-dns", "url": None}]
    assert "tl-dns" in page(base_url, f"/timeline?record=homebase://service/{service}")
    call(base_url, "POST", f"/api{path}/restore", None)
    assert events(base_url, link)[0]["records"][0]["url"] == path

    # Deleting a note can be undone, and other events cannot be deleted.
    api = f"/api/note/{made['id']}"
    assert call(base_url, "DELETE", api, None)[0] == 200
    assert len(events(base_url, link)) == 1
    assert f'data-url="{api}"' in page(base_url, "/deleted")
    assert call(base_url, "POST", f"{api}/restore", None)[0] == 200
    assert call(base_url, "POST", f"{api}/restore", None)[0] == 404
    assert len(events(base_url, link)) == 2
    sync(base_url, "tl-del", item("a", "tl-del"))
    sync(base_url, "tl-del")
    [event] = events(base_url, "tl-del")
    assert call(base_url, "DELETE", f"/api/note/{event['id']}", None)[0] == 404


def test_command_line(base_url: str, monkeypatch, capsys) -> None:
    add(base_url, "host", name="tl-cli")

    def cli(*argv: str) -> tuple[int, str, str]:
        code = run(monkeypatch, "--api", f"{base_url}/api", *argv)
        return code, *capsys.readouterr()

    assert cli("note", "TL-cli", "moved DNS to the Pi") == (
        0,
        "note added on tl-cli\n",
        "",
    )
    assert cli("note", "tl-general")[:2] == (0, "note added without a record\n")
    code, _, err = cli("note", "tl-typo", "x")
    assert code == 1 and "No record is called 'tl-typo'" in err
    assert cli("note", "tl-cli", "moved", "DNS")[0] == 2  # forgotten quotes
    code, out, _ = cli("timeline", "tl-cli")
    assert code == 0 and out.endswith("  Note  moved DNS to the Pi\n")
    assert "tl-general" in cli("timeline", "--limit", "1")[1]


def test_create_many_never_reuses_a_deleted_id(tmp_path: Path) -> None:
    from homebase.core.db import Database

    table = Database(tmp_path / "db.json").table("t")
    assert table.create_many([{"n": 1}, {"n": 2}]) == [1, 2]
    table.delete(2)
    table = Database(tmp_path / "db.json").table("t")
    assert table.create_many([{"n": 3}, {"n": 4}]) == [3, 4]
    table.remove_many([1])
    assert [r["id"] for r in table.all()] == [3, 4]

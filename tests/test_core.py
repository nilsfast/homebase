import json
from pathlib import Path

import pytest

from homebase.core.db import Database
from homebase.core.schema import Schema, SchemaError, ValidationError, parse_text

RAW: dict = {
    "entities": {
        "app": {
            "fields": {
                "name": {"type": "string", "required": True},
                "status": {"type": "enum", "options": ["on", "off"], "default": "on"},
                "needs": {"type": "relation", "target": "*", "many": True},
            }
        }
    }
}


def test_partial_update_keeps_defaults_out_and_allows_clearing() -> None:
    schema = Schema(RAW)
    assert schema.validate("app", {"name": "a"}) == {"name": "a", "status": "on"}
    # Sent as None is "no value", not "not mentioned": it gets no default.
    assert schema.validate("app", {"name": "a", "status": None}) == {"name": "a"}
    assert schema.validate("app", {"name": "a"}, partial=True) == {"name": "a"}
    assert schema.validate("app", {"status": None}, partial=True) == {"status": None}
    with pytest.raises(ValidationError):
        schema.validate("app", {"name": None}, partial=True)
    with pytest.raises(ValidationError):
        schema.validate("app", {"name": " "})


def test_update_removes_none_and_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "new" / "folders" / "db.json"
    db = Database(path)
    doc_id = db.docs.create({"title": "a", "description": "b"})
    db.docs.update(doc_id, {"id": 99, "title": "c", "description": None})
    assert Database(path).docs.get(doc_id) == {"id": doc_id, "title": "c"}
    assert [p.name for p in path.parent.iterdir()] == ["db.json"]


def test_failed_write_keeps_old_data(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.json")
    db.docs.create({"title": "a"})
    with pytest.raises(TypeError):
        db.docs.create({"title": object()})
    assert [d["title"] for d in Database(tmp_path / "db.json").docs.all()] == ["a"]
    assert len(list(tmp_path.iterdir())) == 1


def test_parse_text() -> None:
    assert parse_text("string", "13") == "13"
    assert parse_text("number", "13") == 13
    assert parse_text("boolean", "true") is True
    assert parse_text("tags", "a, b") == ["a", "b"]
    assert parse_text("relation", "1") == 1
    assert parse_text("relation", "homebase://a/1,2", many=True) == [
        "homebase://a/1",
        2,
    ]


def test_wildcard_relations_are_reversed() -> None:
    [rel] = Schema(RAW).get_reverse_relations_for("app")
    assert rel["field"] == "needs" and rel["wildcard"]


def test_collector_mapping_is_checked() -> None:
    bad = {"docker": {"entity": "app", "fields": {"image": "nope"}}}
    with pytest.raises(SchemaError, match="nope"):
        Schema(RAW | {"collector": bad})


def test_markdown_is_safe_and_resolves_links() -> None:
    from homebase.core.markdown import render_markdown

    def resolve(link: str) -> tuple[str, str | None]:
        return ("nas", "/x") if link.endswith("/1") else ("<gone>", None)

    html = render_markdown(
        "<script>x</script> [a](javascript:x) <homebase://host/1> "
        "[b](homebase://host/1) <homebase://host/2>\n\n|a|\n|-|\n|1|",
        resolve,
    )
    assert "<script>" not in html and 'href="javascript' not in html
    assert '<a href="/x">nas</a>' in html and '<a href="/x">b</a>' in html
    assert "<span>&lt;gone&gt;</span>" in html and "<table>" in html


def test_cached_markdown_follows_a_rename() -> None:
    from homebase.core.markdown import render_markdown

    for name in ("old", "new"):
        html = render_markdown("on <homebase://host/1>", lambda _: (name, "/x"))
        assert f">{name}</a>" in html


def test_deleted_ids_stay_deleted_and_failed_writes_change_nothing(
    tmp_path, monkeypatch
):
    from homebase.core import db as storage

    path = tmp_path / "db.json"
    table = storage.Database(path).table("t")
    table.create({"n": "a"})
    last = table.create({"n": "b"})
    table.delete(last)
    table.delete(last)  # already gone

    leftover = tmp_path / ".db.json.abc.tmp"
    leftover.write_text("half a wri")
    table = storage.Database(path).table("t")  # a restart
    assert not leftover.exists()
    assert table.create({"n": "c"}) == last + 1

    def full(fd):
        raise OSError(28, "No space left on device")

    before = path.read_bytes()
    monkeypatch.setattr(storage.os, "fsync", full)
    with pytest.raises(storage.StorageError):
        table.create({"n": "d"})
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_file_is_parsed_once_until_it_changes(tmp_path, monkeypatch) -> None:
    from homebase.core import db as storage

    path = tmp_path / "db.json"
    db = Database(path)
    doc_id = db.docs.create({"title": "a"})
    parsed = []
    loads = json.loads

    def counted(text: str):
        parsed.append(text)
        return loads(text)

    monkeypatch.setattr(storage.json, "loads", counted)
    for _ in range(5):
        assert db.docs.get(doc_id) == {"id": doc_id, "title": "a"}
    assert len(parsed) <= 1

    # A failed write must not be visible to later reads.
    with pytest.raises(TypeError):
        db.docs.update(doc_id, {"title": object()})
    assert db.docs.get(doc_id) == {"id": doc_id, "title": "a"}

    # Changing what a read returned changes nothing stored.
    for record in (db.docs.get(doc_id), *db.docs.all()):
        assert record
        record["title"] = "x"
    assert db.docs.get(doc_id) == {"id": doc_id, "title": "a"}

    # A backup copied over the file is noticed.
    path.write_text('{"_documents": {"1": {"title": "restored"}}}')
    assert db.docs.all() == [{"id": 1, "title": "restored"}]

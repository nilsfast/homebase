"""Going back to an earlier state, and saving the schema."""

import errno
import json
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from homebase.core import checkpoints as cp
from homebase.core.db import Database, StorageError
from homebase.core.schema import Schema, SchemaError

OLD = "entities: {a: {fields: {x: string}}}\n"
NEW = "entities: {a: {fields: {x: string}}, b: {fields: {y: string}}}\n"


@pytest.fixture
def box(tmp_path: Path):
    path = tmp_path / "schema.yaml"
    path.write_text(OLD)
    db = Database(tmp_path / "db.json")
    schema = Schema.from_file(path)
    return db, schema, path, cp.Checkpoints(db, tmp_path / "db.json", schema, path)


def names(db: Database) -> list[str]:
    return [r["x"] for r in db.table("a").all()]


def test_restore_older_then_newer_keeps_ids_fresh(box) -> None:
    db, schema, path, points = box
    db.table("a").create({"x": "one"})
    old = points.create("manual")
    db.table("a").create({"x": "two"})
    path.write_text(NEW)
    newer = points.create("manual")

    done = points.restore(old)
    assert (names(db), path.read_text(), done.schema_restored) == (["one"], OLD, True)
    assert schema.entity_names() == ["a"]
    assert len(points.read(done.before)[0]["a"]) == 2
    db.table("a").all()  # fills TinyDB's cache with the older state
    points.restore(newer)
    assert schema.entity_names() == ["a", "b"]
    assert db.table("a").create({"x": "three"}) == 3
    assert names(db) == ["one", "two", "three"]


def test_unchanged_state_makes_no_new_one_unless_by_hand(box) -> None:
    points = box[3]
    first = points.create("daily")  # no database file yet
    assert points.read(first)[0] == {}
    assert points.create("schema") == first
    assert points.create("manual", "mine") != first
    assert points.listing()[0]["name"] == "mine"


def test_retention_counts_each_group(box, monkeypatch) -> None:
    db, *_, points = box
    monkeypatch.setattr(cp, "KEEP", 2)
    made: dict[str, list[str]] = {}
    for i, reason in enumerate(["manual", "daily", "schema", "restore"] * 3):
        db.table("a").create({"x": str(i)})
        made.setdefault(reason, []).append(points.create(reason))
    left = {c["id"] for c in points.listing()}
    risky = [made["schema"][-1], made["restore"][-1]]
    assert left == {*made["manual"], *made["daily"][-2:], *risky}
    oldest = made["manual"][0]
    for _ in range(3):
        db.table("a").create({"x": "more"})
        points.create("restore")
    points.restore(made["daily"][-2])  # pruning must spare the one being restored
    points.delete(oldest)
    assert oldest not in {c["id"] for c in points.listing()}


def test_damaged_and_unknown(box) -> None:
    db, *_, points = box
    good = points.create("manual")
    for bad in ("../", "..", f"{good}/..", "20261227-000000-0000", ""):
        with pytest.raises(cp.NotFound):
            points.restore(bad)
        with pytest.raises(cp.NotFound):
            points.delete(bad)
    for content in ('{"a": [1]}', "nonsense", '{"a": {"x": {}}}'):
        (points.folder / good / "db.json").write_text(content)
        with pytest.raises(cp.Damaged):
            points.restore(good)
    (points.folder / good / "info.json").write_text("[]")
    (points.folder / ".tmp-left").mkdir()
    assert points.listing() == []


def test_failed_database_write_puts_the_schema_back(box, monkeypatch) -> None:
    db, schema, path, points = box
    old = points.create("manual")
    path.write_text("broken by hand: [")

    def fail(data) -> None:
        raise StorageError(errno.ENOSPC, "full")

    monkeypatch.setattr(db, "replace_all", fail)
    with pytest.raises(StorageError):
        points.restore(old)
    assert path.read_text() == "broken by hand: ["
    assert schema.entity_names() == ["a"]


def test_read_only_schema_restores_only_the_database(box, monkeypatch) -> None:
    db, _, path, points = box
    db.table("a").create({"x": "one"})
    old = points.create("manual")
    db.table("a").create({"x": "two"})
    path.write_text(NEW)
    monkeypatch.setattr(cp, "writable", lambda p: False)
    assert points.restore(old).schema_restored is False
    assert (names(db), path.read_text()) == (["one"], NEW)
    with pytest.raises(StorageError):
        cp.write_schema(path, OLD)


def test_daily_once_a_day(box, monkeypatch) -> None:
    db, _, _, points = box
    points.daily()
    assert points.listing() == []  # nothing to keep yet
    db.table("a").create({"x": "one"})
    points.daily()
    db.table("a").create({"x": "two"})
    points.daily()
    assert len(points.listing()) == 1

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date.today() + timedelta(days=1)

    monkeypatch.setattr(cp, "date", Tomorrow)
    points.daily()
    assert len(points.listing()) == 2


def test_a_write_request_makes_the_daily_checkpoint(base_url: str) -> None:
    from homebase.core.config import checkpoints

    form = urlencode({"title": "zz-checkpoint-doc", "markdown": "x"}).encode()
    doc = json.load(urlopen(f"{base_url}/api/document", form))["id"]
    urlopen(Request(f"{base_url}/api/document/{doc}", method="DELETE"))
    assert "daily" in {c["reason"] for c in checkpoints.listing()}


def test_save_schema(base_url: str, tmp_path: Path, monkeypatch) -> None:
    from homebase.core import config

    path = tmp_path / "schema.yaml"
    path.write_text(OLD)
    link = tmp_path / "link.yaml"
    link.symlink_to(path)
    monkeypatch.setattr(config, "SCHEMA_PATH", link)
    live = config.schema
    state = live.__dict__
    try:
        with pytest.raises(SchemaError):
            config.save_schema("meta: {when: 2027-01-01}\n" + OLD)
        with pytest.raises(SchemaError):
            config.save_schema("tags: [a]\n" + OLD)
        assert (config.schema_text(), live.__dict__) == (OLD, state)

        def busy(*args) -> None:
            raise OSError(errno.EBUSY, "busy")

        monkeypatch.setattr(cp, "replace_file", busy)
        config.save_schema(NEW)
        assert link.is_symlink() and path.read_text() == NEW
        assert config.schema is live and live.entity_names() == ["a", "b"]
        assert json.dumps(live.to_dict())
    finally:
        live.__dict__ = state  # the app is shared

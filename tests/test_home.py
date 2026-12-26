"""Start page: handbook link and the "needs attention" list."""

from urllib.request import Request, urlopen

NOW = 1_800_000_000.0  # 2027-01-15
DAY = 86400


def _texts(todo: dict) -> str:
    return "\n".join(e["text"] for e in todo["house"])


def _open(todo: dict) -> list[dict]:
    return [e for key, group in todo.items() if key != "undated" for e in group]


def test_ago(base_url: str) -> None:
    from homebase.server.home import ago

    assert ago(NOW + 30, NOW) == "just now"
    assert ago(NOW - 59, NOW) == "just now"
    assert ago(NOW - 60, NOW) == "1 minute ago"
    assert ago(NOW - 7200, NOW) == "2 hours ago"
    assert ago(NOW - DAY, NOW) == "1 day ago"


def test_attention(base_url: str) -> None:
    from homebase.core.config import schema
    from homebase.server.home import attention

    source, collector = next(iter(schema.collectors.items()))
    entity = schema.get_entity(collector.entity)
    name = entity.display_field
    auto = {"source": source, "missing_since": None}
    records = {
        collector.entity: [
            {"id": i, name: f"new{i}", "_source": auto} for i in range(7)
        ]
        + [
            {"id": 7, name: "gone", "_source": {**auto, "missing_since": NOW}},
            {"id": 8, name: "domain", "renewal_date": "2027-01-01"},
            {"id": 9, name: "later", "renewal_date": "2027-12-01"},
            {"id": 10, name: "broken", "renewal_date": "soon"},
        ]
    }
    sync = {"source": source, "host": "nas", "last_synced": NOW - 3 * DAY}

    records[collector.entity].append(
        {"id": 11, name: "soon", "renewal_date": "2027-01-20"}
    )
    todo = attention(records, [{**sync, "warnings": ["bad label"]}], None, NOW)
    # The order of the page: dates (overdue first), descriptions, housekeeping.
    assert list(todo) == ["dates", "describe", "missing", "house", "undated"]
    assert [(r["name"], r["when"]) for r in todo["dates"]] == [
        ("domain", "overdue by 14 days"),
        ("soon", "in 5 days"),
    ]
    assert todo["dates"][0]["field"] == "renewal_date"
    (group,) = todo["describe"]
    assert group["total"] == f"8 {entity.plural.lower()}"
    assert len(group["rows"]) == 5 and group["more"] == 3
    assert group["rows"][0]["field"] == collector.documentation[0]
    assert [r["name"] for r in todo["missing"]] == ["gone"]
    text = _texts(todo)
    assert "nas" in text and "3 days ago" in text and "1 warning" in text
    assert "never been made" in text

    # One quiet hint per date field, and only if some records already have it.
    (hint,) = todo["undated"]
    assert hint["things"].startswith("8 ") and "_show=renewal_date" in hint["href"]
    bare = {collector.entity: [{"id": 1, name: "a"}, {"id": 2, name: "b"}]}
    assert attention(bare, [], None, NOW)["undated"] == []

    fresh = {**sync, "last_synced": NOW - 60, "warnings": []}
    assert _open(attention({}, [fresh], NOW - DAY, NOW)) == []
    assert "36 days ago" in _texts(attention({}, [fresh], NOW - 36 * DAY, NOW))
    assert "Nothing has been synced" in _texts(attention({}, [], NOW, NOW))


def test_first_start(base_url: str, monkeypatch) -> None:
    from homebase.core.config import db

    class Empty:
        def all(self) -> list:
            return []

    # The database is shared by all tests, so make it look new.
    monkeypatch.setattr(db, "table", lambda _: Empty())
    monkeypatch.setattr(db, "docs", Empty())
    monkeypatch.setattr(db, "syncs", Empty())
    html = urlopen(base_url + "/").read().decode()
    assert "Welcome to homebase" in html and "homebase sync docker" in html
    assert 'data-action="new"' in html and 'data-action="handbook"' in html
    assert "hb-graphics" not in html and "Needs attention" not in html


def test_work_list(base_url: str) -> None:
    from homebase.core.config import db, schema

    source, collector = next(iter(schema.collectors.items()))
    table = db.table(collector.entity)
    record = table.create(
        {
            schema.get_entity(collector.entity).display_field: "home-todo",
            "_source": {"source": source, "host": "x", "key": "home-todo"},
        }
    )
    # Undocumented records of other tests would push this one past the first five.
    try:
        from homebase.server.home import attention

        todo = attention({collector.entity: [table.get(record) or {}]}, [], None, NOW)
        assert todo["describe"][0]["rows"][0]["id"] == record
        html = urlopen(base_url + "/").read().decode()
        assert "not described yet" in html and "data-short" in html
    finally:
        table.delete(record)


def test_page(base_url: str) -> None:
    from homebase.core.config import db

    def page() -> str:
        return urlopen(base_url + "/").read().decode()

    doc = sync = None
    try:
        sync = db.syncs.create(
            {
                "source": "docker",
                "host": "<b>home-test</b>",
                "last_synced": 0,
                "count": 1,
                "warnings": ["<script>x</script>"],
            }
        )
        html = page()
        assert "&lt;b&gt;home-test" in html and "<b>home-test" not in html
        assert "<script>x" not in html

        doc = db.docs.create({"title": "home-test", "content": [], "handbook": True})
        assert 'href="/handbook"' in page()

        fragment = Request(base_url + "/", headers={"HX-Request": "true"})
        assert "<html" not in urlopen(fragment).read().decode()
    finally:
        if doc:
            db.docs.delete(doc)
        if sync:
            db.syncs.delete(sync)

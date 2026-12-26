"""Start page: handbook link and the "needs attention" list."""

from urllib.request import Request, urlopen

NOW = 1_800_000_000.0  # 2027-01-15
DAY = 86400


def _texts(entries: list[dict]) -> str:
    return "\n".join(e["text"] for e in entries)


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

    entries = attention(records, [{**sync, "warnings": ["bad label"]}], None, NOW)
    text = _texts(entries)
    assert f"8 {entity.plural.lower()} not described" in text
    assert f"1 {entity.label.lower()} missing" in text
    assert entries[0]["more"] == 3
    assert "nas" in text and "3 days ago" in text and "1 warning" in text
    assert "never been made" in text
    assert "overdue by 14 days" in text
    assert "later" not in text and "broken" not in text

    fresh = {**sync, "last_synced": NOW - 60, "warnings": []}
    assert attention({}, [fresh], NOW - DAY, NOW) == []
    assert "36 days ago" in _texts(attention({}, [fresh], NOW - 36 * DAY, NOW))
    assert "Nothing has been synced" in _texts(attention({}, [], NOW, NOW))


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

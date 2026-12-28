"""Start page: handbook link and the report."""

from urllib.request import Request, urlopen

NOW = 1_800_000_000.0  # 2027-01-15
DAY = 86400


def test_ago(base_url: str) -> None:
    from homebase.server.helpers import ago

    assert ago(NOW + 30, NOW) == "just now"
    assert ago(NOW - 59, NOW) == "just now"
    assert ago(NOW - 60, NOW) == "1 minute ago"
    assert ago(NOW - 7200, NOW) == "2 hours ago"
    assert ago(NOW - DAY, NOW) == "1 day ago"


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
    assert "hb-graphics" not in html and "home:report" not in html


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
        # A silent host is urgent; its warnings are on the Checks page only.
        assert "Urgent" in html and 'href="/checks?only=syncs"' in html

        doc = db.docs.create({"title": "home-test", "content": [], "handbook": True})
        assert 'href="/handbook"' in page()

        fragment = Request(base_url + "/", headers={"HX-Request": "true"})
        assert "<html" not in urlopen(fragment).read().decode()
    finally:
        if doc:
            db.docs.delete(doc)
        if sync:
            db.syncs.delete(sync)

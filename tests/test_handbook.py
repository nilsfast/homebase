"""The handbook and its reader pages."""

import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest


def _post(url: str, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode()
    request = Request(url, data, {"Content-Type": "application/json"})
    return json.load(urlopen(request))


def _get(url: str) -> str:
    return urlopen(url).read().decode()


def test_create_mark_and_read(base_url: str) -> None:
    from homebase.core.config import db
    from homebase.server.handbook import get_handbook

    before = get_handbook()
    if before is None:
        assert "Create the handbook" in _get(f"{base_url}/handbook")

    created = _post(f"{base_url}/api/handbook")["id"]
    other = None
    try:
        assert _post(f"{base_url}/api/handbook")["id"] == created
        page = _get(f"{base_url}/handbook")
        assert "Who to call first" in page and "To do" in page
        assert 'href="#part-1"' in page
        for control in ("<form", "<button", "<script", "<input", "hx-"):
            assert control not in page
        if before is None:
            assert page.count(f'href="/document/{created}"') == 1

        form = urlencode({"title": "Other handbook"}).encode()
        other = json.load(urlopen(f"{base_url}/api/document", form))["id"]
        _post(f"{base_url}/api/document/{other}/handbook")
        assert [d["id"] for d in db.docs.all() if d.get("handbook")] == [other]
        assert "Other handbook" in _get(f"{base_url}/handbook")
        with pytest.raises(HTTPError) as error:
            _post(f"{base_url}/api/document/999999/handbook")
        assert error.value.code == 404
        assert get_handbook()["id"] == other  # type: ignore[index]
    finally:
        if other is not None:
            db.docs.delete(other)
        if before is None:
            db.docs.delete(created)
        else:
            _post(f"{base_url}/api/document/{before['id']}/handbook")


def test_record_and_document_pages(base_url: str) -> None:
    from homebase.core.config import db

    host = db.table("host").create(
        {
            "name": "reader-host <b>",
            "purpose": "Keeps the **photos**",
            "location": "Under the stairs",
            "specs": {"secret-spec": 1},
            "_source": {"source": "docker", "missing_since": 1772704800},
        }
    )
    link = f"homebase://host/{host}"
    service = db.table("service").create(
        {
            "name": "reader-service",
            "host": host,
            "depends_on": ["homebase://host/999999"],
        }
    )
    doc = db.docs.create(
        {
            "title": "Reader notes",
            "content": [
                {
                    "type": "markdown",
                    "content": f"See <{link}> and <homebase://host/999999>",
                }
            ],
            "related_entities": ["homebase://host/999999"],
        }
    )
    try:
        page = _get(f"{base_url}/handbook/record/host/{host}")
        assert "reader-host &lt;b&gt;" in page and "<strong>photos</strong>" in page
        assert page.index("What is this for?") < page.index("Under the stairs")
        assert "5 March 2026" in page and "Reader notes" in page
        assert "secret-spec" not in page and "_source" not in page

        page = _get(f"{base_url}/handbook/record/service/{service}")
        assert f'href="/handbook/record/host/{host}"' in page
        assert "(deleted)" in page

        page = _get(f"{base_url}/handbook/document/{doc}")
        assert f'href="/handbook/record/host/{host}"' in page
        assert "(deleted)" in page and "Back to the start" in page

        for path in ("record/host/999999", "record/nothing/1", "document/999999"):
            with pytest.raises(HTTPError) as error:
                _get(f"{base_url}/handbook/{path}")
            assert error.value.code == 404
            assert "Back to the start" in error.value.read().decode()
    finally:
        db.docs.delete(doc)
        db.table("service").delete(service)
        db.table("host").delete(host)


def test_collected_facts_are_technical() -> None:
    from homebase.core.config import schema
    from homebase.server.blocks import record_fields

    record = {"id": 1, "name": "x", "image": "x:1", "description": "Photos"}
    entity = schema.get_entity("service")
    plain, technical = (
        [label for label, _ in record_fields(entity, record, lambda *_: None, t)]
        for t in (False, True)
    )
    assert plain == ["Description"] and technical == ["Image"]


def test_new_handbook_says_what_to_do_instead(base_url: str) -> None:
    from homebase.core.config import db
    from homebase.server.handbook import _template_content

    table = db.table("capability")
    service = db.table("service").create({"name": "outage-service"})
    link = f"homebase://service/{service}"
    answered = table.create(
        {"name": "outage-tv", "workaround": "Use the **aerial**", "depends_on": [link]}
    )
    silent = table.create({"name": "outage-silent"})
    doc = db.docs.create({"title": "Outage", "content": _template_content()})
    try:
        page = _get(f"{base_url}/handbook/document/{doc}")
        # Skip the contents list, which has the same headings.
        part = page[page.index('<h2 id="part-3">') : page.index('<h2 id="part-4">')]
        assert "outage-tv" in part and "<strong>aerial</strong>" in part
        assert "outage-silent" not in page

        page = _get(f"{base_url}/handbook/record/capability/{answered}")
        assert f'href="/handbook/record/service/{service}"' in page
        assert f'data-key="capability/{answered}"' in _get(f"{base_url}/graph")
    finally:
        db.docs.delete(doc)
        table.delete(answered)
        table.delete(silent)
        db.table("service").delete(service)

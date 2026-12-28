"""Documents: the text format of the editor, saving, and the ways a save is refused."""

import json
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import pytest


def _json(url: str, body: dict | None = None, method: str = "GET") -> dict:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    return json.load(urlopen(Request(url, data, headers, method=method)))


def _page(url: str) -> str:
    return urlopen(url).read().decode()


def _record(base_url: str, kind: str, body: dict) -> int:
    return _json(f"{base_url}/api/inventory/{kind}", body, "POST")["id"]


def _create(base_url: str, **form: str | list[str]) -> dict:
    data = urlencode(form, doseq=True).encode()
    return json.load(urlopen(f"{base_url}/api/document", data))


def test_text_and_items_are_the_same_document(base_url: str) -> None:
    # base_url first: importing homebase.server opens the database
    from homebase.server.doctext import to_command, to_items, to_text

    items: list[dict] = [
        {"type": "markdown", "content": "# Title\n\nText"},
        {
            "type": "query",
            "entity": "service",
            "where": {"status": "active", "criticality": True, "name": 'a "b" \\ c'},
            "columns": ["name", "host"],
            "filled_only": True,
        },
        {"type": "field", "ref": "homebase://host/1", "field": "ip"},
        {"type": "markdown", "content": "```\n{{table service}}\n```\nend"},
    ]
    assert to_items(to_text(items)) == items
    assert to_command(items[2]) == "{{value host/1 ip}}"

    # A forgotten ``` must not swallow the table below it.
    unclosed = [{"type": "markdown", "content": "```\ncode"}, items[2]]
    assert to_items(to_text(unclosed))[1] == items[2]

    # What cannot be a command is kept as it is, in both directions.
    odd: list[dict] = [
        {"type": "query", "entity": "gone", "where": {"a": "1"}},
        {"type": "nope", "x": 1},
        items[1] | {"where": {"name": "two\nlines"}},
    ]
    assert to_items(to_text(odd)) == odd
    typo = "{{table service nonsense=1}}"
    assert to_items(typo) == [{"type": "markdown", "content": typo}]
    # Names as people see them
    assert to_items("{{table Services}}") == to_items("{{table service}}")


def test_save_and_conflict(base_url: str) -> None:
    host = _record(base_url, "host", {"name": "docs-host", "ip": "10.9.8.7"})
    link = f"homebase://host/{host}"
    doc = _create(base_url, title=" ", related_entities=[link])
    assert doc["title"] == "Untitled" and doc["related"] == [link]
    api = f"{base_url}/api/document/{doc['id']}"

    text = f"**docs bold** <script>alert(1)</script>\n\n{{{{value host/{host} ip}}}}"
    change = {"markdown": text, "title": "docs save", "version": doc["version"]}
    saved = _json(api, change, "PUT")
    now = _json(api)
    assert now["markdown"] == text and now["version"] == saved["version"]
    assert now["related"] == [link]  # a part that is not sent stays

    page = _page(f"{base_url}/document/{doc['id']}")
    assert "<strong>docs bold</strong>" in page and "10.9.8.7" in page
    assert "<script>alert" not in page

    # Someone who still has the old version is refused and gets the current one.
    with pytest.raises(HTTPError) as error:
        _json(api, change | {"title": "docs late"}, "PUT")
    assert error.value.code == 409
    assert json.load(error.value)["title"] == "docs save"

    for bad in ({"markdown": 5}, {"related": ["javascript:alert(1)"]}):
        with pytest.raises(HTTPError) as error:
            _json(api, bad, "PUT")
        assert error.value.code == 422


def test_saving_the_title_leaves_old_items_alone(base_url: str) -> None:
    from homebase.core.config import db

    content = [{"type": "text", "text": "  plain *text*\n"}]
    number = db.docs.create({"title": "docs old", "content": content})
    api = f"{base_url}/api/document/{number}"
    body = {"title": "docs older", "markdown": _json(api)["markdown"]}
    _json(api, body, "PUT")
    stored = db.docs.get(number)
    assert stored and stored["title"] == "docs older" and stored["content"] == content


def test_deleted_links_and_mentions(base_url: str) -> None:
    gone = _record(base_url, "host", {"name": "docs-host-gone"})
    kept = _record(base_url, "host", {"name": "docs-host-kept"})
    links = [f"homebase://host/{gone}"]
    text = f"see <homebase://host/{kept}>"
    doc = _create(base_url, title="docs links", related_entities=links, markdown=text)
    urlopen(Request(f"{base_url}/api/inventory/host/{gone}", method="DELETE"))

    assert "(deleted)" in _page(f"{base_url}/document/{doc['id']}")
    assert _json(f"{base_url}/api/document/{doc['id']}")["related"] == links
    # The record's page lists documents that only mention it.
    assert "docs links" in _page(f"{base_url}/inventory/host/{kept}/docs")


def test_blocks_and_links_for_the_editor(base_url: str) -> None:
    _record(base_url, "service", {"name": "docs-live", "status": "active"})
    url = f"{base_url}/api/block"
    first = _json(f"{url}?line={quote('{{table service name=docs-live}}')}")
    assert "docs-live" in first["html"]
    item = first["item"] | {"columns": ["name", "status"]}
    second = _json(f"{url}?item={quote(json.dumps(item))}")
    assert second["line"] == "{{table service name=docs-live show:name,status}}"
    assert ">Status</th>" in second["html"]

    for bad in ("line=text", "line=%7B%7Btable%20nope%7D%7D", "item=5", "item=x"):
        with pytest.raises(HTTPError) as error:
            urlopen(f"{url}?{bad}")
        assert error.value.code == 422, bad

    names = [link["name"] for link in json.load(urlopen(f"{base_url}/api/links"))]
    assert "docs-live" in names


def test_tasks_and_callouts() -> None:
    from homebase.core.markdown import render_markdown

    html = render_markdown(
        '- [ ] a\n- [x] b\n\n> [!warning] Hot <b>\n> text\n\n> [!tip]\n> t\n\n> [!x" y] z',
        lambda link: (link, None),
    )
    assert "☐ a" in html and "☑ b" in html
    assert 'class="callout callout-warning"' in html
    assert "<strong>Hot &lt;b&gt;</strong><br" in html
    assert "<strong>Tip</strong>" in html and html.count("callout-") == 2


def test_pinned_documents_are_in_the_side_bar(base_url: str) -> None:
    doc = _create(base_url, title="Pin <me>", markdown="x")["id"]
    url = f"{base_url}/api/document/{doc}"
    row = f'data-pinned href="/document/{doc}"'
    pages = (f"{base_url}/document/sidebar", f"{base_url}/")
    try:
        assert not any(row in _page(p) for p in pages)
        _json(url, {"pinned": True}, "PUT")
        assert all(row in _page(p) and "Pin <me>" not in _page(p) for p in pages)
        _json(url, {"title": "Pin <me> too"}, "PUT")
        assert row in _page(pages[0])  # saving the text keeps the pin
        with pytest.raises(HTTPError) as error:
            _json(url, {"pinned": "yes"}, "PUT")
        assert error.value.code == 422
        _json(url, {"pinned": False}, "PUT")
        assert not any(row in _page(p) for p in pages)
    finally:
        _json(url, method="DELETE")

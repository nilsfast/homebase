"""Filters, paging and search on the list and search pages."""

import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest


def _send(url: str, body: dict | None = None, method: str = "POST") -> dict:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    return json.load(urlopen(Request(url, data, headers, method=method)))


def _page(url: str) -> str:
    return urlopen(url).read().decode()


def test_filters_and_paging(base_url: str) -> None:
    api = f"{base_url}/api/inventory/service"
    on = {"criticality": True, "status": "active"}
    off = {"criticality": True, "status": "retired"}
    bodies: list[dict] = [{"name": f"zz-page-{i:02}"} for i in range(57)]
    bodies += [{"name": "zz-page-on", **on}, {"name": "zz-page-off", **off}]
    ids = [_send(api, body)["id"] for body in bodies]
    try:
        _check_filters_and_paging(base_url)
    finally:  # the database is shared: don't push other tests' records off page 1
        for record_id in ids:
            _send(f"{api}/{record_id}", method="DELETE")


def _check_filters_and_paging(base_url: str) -> None:
    api = f"{base_url}/api/inventory/service"
    query = "q=zz-page&criticality=true&status=active"
    found = _send(f"{api}?{query}", method="GET")
    assert [r["name"] for r in found["items"]] == ["zz-page-on"]
    # Never set counts as "no"; an empty value is no filter.
    unset = _send(f"{api}?q=zz-page&criticality=false&status=", method="GET")
    assert unset["total"] == 57

    for bad in ("nonsense=1", "limit=0", "offset=-1"):
        with pytest.raises(HTTPError) as error:
            urlopen(f"{api}?{bad}")
        assert error.value.code == 422, bad
        if bad.startswith("nonsense"):
            assert json.load(error.value)["detail"] == {"nonsense": "unknown field"}

    html = f"{base_url}/inventory/service"
    page = _page(f"{html}?{query}&nonsense=1")
    assert "zz-page-on" in page and "zz-page-off" not in page
    assert '<option value="active" selected>' in page

    first = _page(f"{html}?q=zz-page&criticality=false")
    assert "1–50 of 57" in first and "zz-page-50" not in first
    assert (
        'href="/inventory/service?q=zz-page&amp;criticality=false&amp;offset=50"'
        in (first)
    )
    last = _page(f"{html}?q=zz-page&criticality=false&offset=50")
    assert "51–57 of 57" in last and "zz-page-56" in last and "Next</a>" not in last
    assert "51–57 of 57" in _page(f"{html}?q=zz-page&criticality=false&offset=999")


def test_deleted_relation_target(base_url: str) -> None:
    api = f"{base_url}/api/inventory"
    gone = _send(f"{api}/host", {"name": "zz-gone-host"})["id"]
    kept = _send(f"{api}/host", {"name": "zz-kept-host"})["id"]
    _send(
        f"{api}/service",
        {
            "name": "zz-orphan",
            "host": gone,
            "depends_on": [f"homebase://host/{gone}", f"homebase://host/{kept}"],
            "ports": ["80:80", "443:443"],
        },
    )
    _send(f"{api}/host/{gone}", method="DELETE")

    page = _page(f"{base_url}/inventory/service?q=zz-orphan")
    assert "(deleted)" in page
    assert f'href="/inventory/host/{gone}"' not in page
    assert "/None" not in page and "['" not in page


def test_search_finds_documents(base_url: str) -> None:
    text = {"title": "zz-manual", "description": "about zz-boiler"}
    text["markdown"] = "press the <zz-red> button"
    form = urlencode(text).encode()
    doc = json.load(urlopen(f"{base_url}/api/document", form))["id"]

    for needle in ("zz-manual", "ZZ-BOILER", "zz-red"):
        assert f'href="/document/{doc}"' in _page(f"{base_url}/search?q={needle}")
    assert "zz-manual" in _page(f"{base_url}/document/{doc}")
    empty = _page(f"{base_url}/search?q=")
    assert "Type a word" in empty and f'href="/document/{doc}"' not in empty


def test_search_api(base_url: str) -> None:
    host = _send(
        f"{base_url}/api/inventory/host", {"name": "zz-find-host", "ip": "10.7.7.7"}
    )["id"]
    text = {"title": "zz-find-doc", "markdown": "The router is at 10.7.7.7 today."}
    doc = json.load(urlopen(f"{base_url}/api/document", urlencode(text).encode()))["id"]

    found = _send(f"{base_url}/api/search?q=10.7.7.7", method="GET")
    assert [(f["link"], f["match"]) for f in found] == [
        (f"homebase://host/{host}", "IP Address: 10.7.7.7"),
        (
            f"homebase://document/{doc}",
            "Text: The router is at 10.7.7.7 today.",
        ),
    ]
    assert found[0]["url"] == f"/inventory/host/{host}"
    by_name = _send(f"{base_url}/api/search?q=ZZ-FIND-HOST", method="GET")
    assert by_name[0]["match"] == ""
    assert _send(f"{base_url}/api/search?q=%20", method="GET") == []


def test_list_filters_on_any_field(base_url: str) -> None:
    api = f"{base_url}/api/inventory/service"
    host = _send(f"{base_url}/api/inventory/host", {"name": "zz-any-host"})["id"]
    body = {"name": "zz-any", "host": host, "port": 4711, "ports": ["1:1"]}
    service = _send(api, body)["id"]
    try:
        html = f"{base_url}/inventory/service"
        page = _page(f"{html}?host={host}&port=4711&ports=1:1")
        assert f'href="/inventory/service/{service}"' in page
        assert f'href="/inventory/service/{service}"' not in _page(f"{html}?port=1")
        # Values that cannot be are no reason to fail.
        deep = "[" * 30000
        for name in ("port", "host", "ports", "specs", "created", "criticality"):
            for value in ("x", "1e999", "[{}]", deep):
                _page(f"{html}?{urlencode({name: value})}")
    finally:
        _send(f"{api}/{service}", method="DELETE")

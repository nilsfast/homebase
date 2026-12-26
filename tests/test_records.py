"""Record pages and record writes."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


def _send(method: str, url: str, body: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    req = Request(url, json.dumps(body).encode(), headers, method=method)
    return json.load(urlopen(req))


def _make(base_url: str, kind: str, **fields) -> int:
    return _send("POST", f"{base_url}/api/inventory/{kind}", fields)["id"]


def _get(url: str) -> str:
    return urlopen(url).read().decode()


def _errors(method: str, url: str, body: dict) -> dict:
    with pytest.raises(HTTPError) as info:
        _send(method, url, body)
    assert info.value.code == 422
    return json.load(info.value)["detail"]


def test_links_both_ways_and_deleted_targets(base_url: str) -> None:
    api = f"{base_url}/api/inventory"
    host = _make(base_url, "host", name="rec-host")
    link = f"homebase://host/{host}"
    typed = _make(base_url, "service", name="rec-typed", host=host)
    wild = _make(base_url, "service", name="rec-wild", depends_on=[link])

    related = json.loads(_get(f"{api}/host/{host}/related/service"))["items"]
    assert {r["id"] for r in related} == {typed, wild}
    forward = json.loads(_get(f"{api}/service/{wild}/related/host"))["items"]
    assert [r["id"] for r in forward] == [host]

    page = _get(f"{base_url}/inventory/host/{host}")
    assert "Services: Depends On this" in page
    assert "rec-typed" in page and "rec-wild" in page
    assert "Hosts: Depends On this" not in page
    assert "Linked from 2 records." in page

    urlopen(Request(f"{api}/host/{host}", method="DELETE"))
    for service in (typed, wild):
        for suffix in ("", "/edit"):
            page = _get(f"{base_url}/inventory/service/{service}{suffix}")
            assert f"/inventory/None/{host}" not in page
        assert "(deleted)" in _get(f"{base_url}/inventory/service/{service}")


def test_clearing_fields(base_url: str) -> None:
    service = _make(base_url, "service", name="rec-clear", category="media")
    url = f"{base_url}/api/inventory/service/{service}"

    _send("PUT", url, {"category": None})
    assert "category" not in json.loads(_get(url))
    assert _errors("PUT", url, {"name": None}) == {"name": "required"}


def test_server_keys_and_managed_fields(base_url: str) -> None:
    source: dict[str, object] = {
        "source": "docker",
        "host": "x",
        "key": "x",
        "fields": ["image"],
    }
    service = _make(base_url, "service", name="rec-inject", _source=source, id=999999)
    url = f"{base_url}/api/inventory/service/{service}"
    _send("PUT", url, {"_source": source, "_created": 0})
    stored = json.loads(_get(url))
    assert service != 999999 and "_source" not in stored and stored["_created"] > 0

    # What the collector would write, without going through the API.
    from homebase.core.config import db

    source |= {"label_fields": [], "last_seen": 1.0, "missing_since": 2.0}
    db.table("service").update(service, {"_source": source, "image": "a:1"})

    assert "image" in _errors("PUT", url, {"image": "b:2"})
    assert "image" in _errors("PUT", url, {"image": None})
    _send("PUT", url, {"image": "a:1", "category": "tools"})
    stored = json.loads(_get(url))
    assert stored["image"] == "a:1" and stored["category"] == "tools"

    page = _get(f"{base_url}/inventory/service/{service}")
    for text in ("Undocumented", "Missing since", "Filled in automatically by docker"):
        assert text in page
    assert "Filled in automatically" in _get(
        f"{base_url}/inventory/service/{service}/edit"
    )


def test_edit_form_sends_only_changes(base_url: str) -> None:
    # A browser is needed to run it, so this only guards the check's presence.
    service = _make(base_url, "service", name="rec-form")
    page = _get(f"{base_url}/inventory/service/{service}/edit")
    assert "inputState(el) === initialState[fname]) continue" in page


def test_values_that_cannot_be_saved(base_url: str) -> None:
    api = f"{base_url}/api/inventory/service"
    for extra in ({"port": float("nan")}, {"x": [float("inf")]}, {"name": "\ud800"}):
        assert extra.keys() == _errors("POST", api, {"name": "rec-nan"} | extra).keys()
    _get(api)

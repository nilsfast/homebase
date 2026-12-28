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
        page = _get(f"{base_url}/inventory/service/{service}")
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
    assert "Filled in automatically" in page


def test_editing_one_field_keeps_the_others_exactly(base_url: str) -> None:
    exact = {"name": "rec-form", "description": "a\r\nb", "port": 2**53 + 1}
    service = _make(base_url, "service", **exact)
    url = f"{base_url}/api/inventory/service/{service}"

    _send("PUT", url, {"category": "media"})
    stored = json.loads(_get(url))
    assert {k: stored[k] for k in exact} == exact

    # The edit form is gone; its old address leads to the record.
    with urlopen(f"{base_url}/inventory/service/{service}/edit") as response:
        assert response.url == f"{base_url}/inventory/service/{service}"


def test_new_form_asks_only_for_what_is_needed(base_url: str) -> None:
    page = _get(f"{base_url}/inventory/service/new")
    assert 'id="field-name"' in page and 'id="field-port"' not in page
    prefilled = _get(f"{base_url}/inventory/service/new?port=80")
    assert 'id="field-port"' in prefilled and 'value="80"' in prefilled


def test_values_that_cannot_be_saved(base_url: str) -> None:
    api = f"{base_url}/api/inventory/service"
    for extra in ({"port": float("nan")}, {"x": [float("inf")]}, {"name": "\ud800"}):
        assert extra.keys() == _errors("POST", api, {"name": "rec-nan"} | extra).keys()
    _get(api)


def test_record_page_offers_empty_fields_instead_of_dashes(base_url: str) -> None:
    service = _make(base_url, "service", name="rec-page", category="media")
    url = f"{base_url}/inventory/service/{service}"

    page = _get(url)
    assert "<dt>Category</dt>" in page and "empty-value" in page  # the description
    assert "<dt>Port</dt>" not in page and 'aria-label="Add Port"' in page
    # Tags are no fields: nothing is shown until one is set.
    assert "Critical" not in page.split("<article")[1] and "record-tags" not in page
    api = f"{base_url}/api/inventory/service/{service}"
    _send("PUT", api, {"criticality": False})
    assert "record-tags" not in _get(url) and "<dt>Critical</dt>" not in _get(url)
    _send("PUT", api, {"criticality": True})
    set_page = _get(url)
    assert ">Critical</button>" in set_page and 'aria-label="Edit tags"' in set_page

    with urlopen(f"{url}/docs") as response:
        assert response.url == url


def test_a_new_link_needs_an_existing_record(base_url: str) -> None:
    api = f"{base_url}/api/inventory"
    for link in ({"host": "abc"}, {"host": 999999}, {"depends_on": ["abc"]}):
        errors = _errors("POST", f"{api}/service", {"name": "link-bad"} | link)
        assert errors.keys() == link.keys()

    host = _make(base_url, "host", name="link-host")
    ref = f"homebase://host/{host}"
    made = _make(base_url, "service", name="link-ok", host=host, depends_on=[ref])
    assert "host" in _errors("PUT", f"{api}/service/{made}", {"host": 999999})
    # A link whose record was deleted later does not block saving the rest.
    _send("DELETE", f"{api}/host/{host}", {})
    kept = {"host": host, "depends_on": [ref], "port": 1}
    assert _send("PUT", f"{api}/service/{made}", kept) == {"id": made}


def test_successor_and_predecessors(base_url: str) -> None:
    from fastapi import HTTPException

    from homebase.core.config import db
    from homebase.core.schema import Schema
    from homebase.server.graph import connections
    from homebase.server.inventory import api_update_entity

    old, mid, new = (
        db.table("host").create({"name": f"succession-{n}"}) for n in range(3)
    )
    api_update_entity("host", old, {"successor": mid})
    api_update_entity("host", mid, {"successor": new})
    for wrong, reason in ((new, "itself"), (old, "predecessor"), (mid, "predecessor")):
        with pytest.raises(HTTPException) as error:
            api_update_entity("host", new, {"successor": wrong})
        assert reason in error.value.detail["successor"]  # type: ignore[index]

    found = {
        g["label"]: [r["id"] for r in g["records"]]
        for g in connections("host", mid)["groups"]
    }
    assert found == {"Successor": [new], "Predecessors": [old]}

    # A field of that name in somebody's schema stays theirs.
    own = {"enabled_sections": ["lifecycle_status"]}
    for more in (
        {"information": {"additional_fields": {"successor": "string"}}},
        {"sections": {"x": {"fields": {"successor": "string"}}}},
    ):
        entity = Schema({"entities": {"thing": own | more}}).get_entity("thing")
        assert entity.successor is None and not entity.relation_fields
        assert entity.fields["successor"].type.value == "string"


def test_a_connection_type_without_links_has_its_section(
    base_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    from homebase.core.config import SCHEMA_PATH, schema
    from homebase.core.schema import Schema

    raw = yaml.safe_load(SCHEMA_PATH.read_text())
    raw["entities"]["zz_cable"] = {
        "label": "Cable",
        "junction": {"left": "host", "right": "service"},
        "fields": {
            "a": {"type": "relation", "target": "host"},
            "b": {"type": "relation", "target": "service"},
        },
    }
    host = _make(base_url, "host", name="zz-cabled")
    monkeypatch.setattr(schema, "__dict__", Schema(raw).__dict__)
    page = _get(f"{base_url}/inventory/host/{host}")
    section = page[page.index('<h2 class="section-label">Cables</h2>') :]
    assert 'data-kind="zz_cable"' in section[: section.index("</section>")]

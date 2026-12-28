"""Load every kind of page in the real app."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _post_json(url: str, body: dict) -> int:
    req = Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urlopen(req))["id"]


def test_pages_load(base_url: str) -> None:
    host = _post_json(f"{base_url}/api/inventory/host", {"name": "pve1"})
    link = f"homebase://host/{host}"
    service = _post_json(
        f"{base_url}/api/inventory/service",
        {"name": "jellyfin", "host": host, "depends_on": [link]},
    )
    form = urlencode({"title": "Restart guide", "related_entities": link}).encode()
    doc = json.load(urlopen(f"{base_url}/api/document", form))["id"]

    # urlopen raises on any 4xx/5xx, so loading is the check.
    for path, expected in {
        "/": "<html",
        "/inventory/service?q=jellyfin": "jellyfin",  # other tests fill the first page
        "/inventory/service/new": "Name",
        f"/inventory/service/{service}": "pve1",
        f"/inventory/service/{service}/edit": "jellyfin",
        f"/inventory/host/{host}": "jellyfin",
        f"/inventory/host/{host}/docs": "Restart guide",
        "/document/": "Restart guide",
        "/document/new": "Untitled",
        f"/document/{doc}": "pve1",
        f"/document/{doc}/edit": "Restart guide",
        "/search?q=jelly": "jellyfin",
        "/api/schema": "entities",
    }.items():
        assert expected in urlopen(base_url + path).read().decode(), path

    fragment = Request(f"{base_url}/inventory/host", headers={"HX-Request": "true"})
    assert "<html" not in urlopen(fragment).read().decode()

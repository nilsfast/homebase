"""The network graph: who is on which network, and the page that draws it."""

import urllib.request
from typing import Any

import pytest

from homebase.core.schema import Schema, SchemaError


def _relation(target: str, **more: Any) -> dict:
    return {"type": "relation", "target": target, **more}


SCHEMA: dict[str, Any] = {
    "entities": {
        "box": {
            "acts_as": "host",
            "fields": {"title": "string", "needs": _relation("*", many=True)},
        },
        "gadget": {
            "acts_as": "host",
            "fields": {"title": "string", "lans": _relation("lan", many=True)},
        },
        "lan": {
            "acts_as": "network",
            "fields": {"title": "string", "gateway": _relation("gadget")},
        },
        "person": {"fields": {"title": "string", "lan": _relation("lan")}},
        "port": {
            "junction": {"left": "box", "right": "lan"},
            "fields": {
                "box": _relation("box"),
                "lan": _relation("lan"),
                "main": "boolean",
                "ip": "string",
                "nic": {"type": "string", "label": "Card"},
            },
        },
    }
}


@pytest.fixture(autouse=True)
def _environment(base_url: str) -> None:
    """The module opens the database on import, so it must be the temporary one."""


def _draw(tables: dict[str, list[dict]]) -> Any:
    from homebase.server.network import collect

    return collect(Schema(SCHEMA), tables)


def _rows(*names: str) -> list[dict]:
    return [{"id": i, "title": name} for i, name in enumerate(names, 1)]


def test_links_from_junctions_and_direct_relations() -> None:
    lans = _rows("small", "big", "empty")
    lans[1]["gateway"] = 1
    boxes = _rows("nas", "spare")
    boxes[1]["needs"] = ["homebase://lan/1"]  # needing a network is not being on it
    graph = _draw(
        {
            "box": boxes,
            "gadget": [{"id": 1, "title": "router", "lans": [1, 2, 99]}],
            "lan": lans,
            "person": [{"id": 1, "title": "me", "lan": 3}],
            "port": [
                {"id": 1, "box": 1, "lan": 2, "main": True, "ip": "10.0.0.1"},
                {"id": 2, "box": 1, "lan": 2, "ip": "10.0.0.2", "nic": "eth1"},
                {"id": 3, "box": 1, "lan": 99, "ip": "gone"},
            ],
        }
    )
    links = {(li.host.name, li.network.name): li for li in graph.links}
    assert links.keys() == {("nas", "big"), ("router", "big"), ("router", "small")}
    nas = links["nas", "big"]
    assert nas.short == "10.0.0.1, 10.0.0.2"
    assert nas.details == ["Main: Yes, Ip: 10.0.0.1", "Ip: 10.0.0.2, Card: eth1"]
    assert [n.name for n in graph.networks] == ["big", "small"]
    assert [n.name for n in graph.hosts] == ["nas", "router"]
    assert [n.name for n in graph.loose] == ["empty", "spare"]


def test_the_order_of_records_does_not_matter() -> None:
    tables = {
        "box": _rows(*(f"b{i}" for i in range(30))),
        "lan": _rows(*(f"n{i}" for i in range(6))),
        "port": [
            {"id": i, "box": i % 30 + 1, "lan": i * i % 6 + 1} for i in range(1, 90)
        ],
    }
    assert _draw(tables) == _draw({name: rows[::-1] for name, rows in tables.items()})


@pytest.mark.parametrize(
    "entity",
    [
        {"acts_as": "router", "fields": {"a": "string"}},
        {"acts_as": ["host"], "fields": {"a": "string"}},
        {
            "acts_as": "host",
            "junction": {"left": "b", "right": "b"},
            "fields": {"a": "string"},
        },
        {"acts_as": "host", "assessment": {"of": "*"}},
    ],
)
def test_wrong_roles_are_refused(entity: dict) -> None:
    with pytest.raises(SchemaError, match="acts_as"):
        Schema({"entities": {"a": entity}})


def _page(url: str, htmx: bool = False) -> str:
    headers = {"HX-Request": "true"} if htmx else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as r:
        return str(r.read().decode())


def test_page_and_fragment(base_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from homebase.core.config import schema
    from homebase.core.db import TableService

    page = _page(f"{base_url}/graph/network")
    assert "<!doctype" in page and "No record types are set up" in page
    assert 'href="/graph/network"' in _page(f"{base_url}/graph")

    rows = {
        "box": _rows("net <nas>"),
        "lan": _rows("home"),
        "port": [{"id": 1, "box": 1, "lan": 1, "ip": "<10.0.0.1>"}],
    }
    monkeypatch.setattr(schema, "__dict__", Schema(SCHEMA).__dict__)
    monkeypatch.setattr(TableService, "all", lambda self: [])
    assert "No host is linked" in _page(f"{base_url}/graph/network")
    from homebase.core.config import db

    monkeypatch.setattr(
        type(db),
        "table",
        lambda self, name: type("T", (), {"all": lambda s: rows.get(name, [])})(),
    )
    page = _page(f"{base_url}/graph/network", htmx=True)
    assert "<!doctype" not in page
    assert 'data-key="box/1"' in page and 'data-needs="lan/1"' in page
    assert "&lt;10.0.0.1&gt;" in page and "<10.0" not in page and "<nas>" not in page

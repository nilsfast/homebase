"""The graph page: what belongs in the picture, and where it goes."""

import re
import urllib.error
import urllib.request
from typing import Any

import pytest

from homebase.core.schema import Schema

SCHEMA = {
    "entities": {
        "app": {
            "enabled_sections": ["dependencies", "lifecycle_status"],
            "sections": {
                "x": {
                    "fields": {
                        "box": {"type": "relation", "target": "machine"},
                        "stack": "string",
                    }
                }
            },
        },
        "machine": {"fields": {"title": "string"}},
        "disk": {
            "fields": {
                "title": "string",
                "used_by": {"type": "relation", "target": "app"},
            }
        },
        "wire": {
            "junction": {"left": "machine", "right": "app"},
            "fields": {
                "a": {"type": "relation", "target": "machine"},
                "b": {"type": "relation", "target": "app"},
            },
        },
    },
    "collector": {
        "docker": {
            "entity": "app",
            "host_field": "box",
            "fields": {"name": "name", "project": "stack"},
        }
    },
}


@pytest.fixture(autouse=True)
def _environment(base_url: str) -> None:
    """The module opens the database on import, so it must be the temporary one."""


def _draw(tables: dict[str, list[dict]], raw: dict = SCHEMA, kind: str = "") -> Any:
    from homebase.server.graph import collect, default_kind, place

    schema = Schema(raw)
    return place(collect(schema, tables, kind or default_kind(schema)))


def _app(number: int, *needs: int, **more: Any) -> dict:
    links = [f"homebase://app/{n}" for n in needs]
    return {"id": number, "name": f"app{number}", "depends_on": links, **more}


def _names(graph: Any) -> dict[str, list[str]]:
    return {box.title: [n.name for n in box.members] for box in graph.boxes}


def _pairs(graph: Any) -> list[tuple[str, str]]:
    return [(line["from"], line["to"]) for line in graph.lines]


def test_a_box_per_host_and_projects_together() -> None:
    graph = _draw(
        {
            "machine": [{"id": 1, "title": "nas"}, {"id": 2, "title": "unused"}],
            "app": [
                _app(1, 3, box=1, stack="s"),
                _app(2, box=1, stack="t"),
                _app(3, box=1, stack="s"),
                _app(4, 1),
            ],
        }
    )
    assert _names(graph).keys() == {"nas", "Box: not set"}
    # Being on a machine is shown by the box, not by a line, but it is a need.
    assert _pairs(graph) == [("app/1", "app/3"), ("app/4", "app/1")]
    assert (("app", 1), ("machine", 1)) in graph.needs
    one, three = graph.nodes["app", 1], graph.nodes["app", 3]
    assert one.x == three.x and one.y < three.y
    assert [label[0] for label in graph.boxes[0].labels] == ["s", "t"]


def test_circles_selflinks_and_deleted_targets() -> None:
    from homebase.server.graph import _texts

    graph = _draw({"app": [_app(1, 2), _app(2, 3), _app(3, 1), _app(4, 4, 99)]})
    assert _pairs(graph) == [
        ("app/1", "app/2"),
        ("app/2", "app/3"),
        ("app/3", "app/1"),
    ]
    assert graph.nodes["app", 4].notes == ["broken link"]
    assert _texts(graph)["app", 4] == [
        ("Depends On", [("app4", "/inventory/app/4"), ("App #99 (deleted)", None)])
    ]
    odd = {"id": 1, "name": "x", "box": "abc", "depends_on": ["homebase://gone/1"]}
    assert graph.kind.name == "app" and _pairs(_draw({"app": [odd]})) == []


def test_other_types_only_where_they_are_connected() -> None:
    tables = {
        "machine": [{"id": 1, "title": "nas"}],
        "app": [_app(1, box=1), _app(2, box=1)],
        "disk": [{"id": 1, "title": "d1", "used_by": 1}, {"id": 2, "title": "d2"}],
        "wire": [{"id": 1, "a": 1, "b": 2}, {"id": 2, "a": 1, "b": 77}],
    }
    graph = _draw(tables)
    assert _names(graph) == {"nas": ["app1", "app2"], "Disks": ["d1"]}
    assert list(graph.ties) == [(("machine", 1), ("app", 2))]
    # Machines: the apps on them are counted, not drawn again.
    machines = _draw(tables, kind="machine")
    assert machines.nodes["machine", 1].left_out["app"] == {("app", 1)}


def test_retired_and_missing_are_said_in_words() -> None:
    source = {"source": "docker", "host": "h", "key": "k", "missing_since": 5}
    graph = _draw({"app": [_app(1, status="retired"), _app(2, _source=source)]})
    assert [n.notes for n in graph.boxes[0].members] == [["retired"], ["missing"]]
    assert all(n.off for n in graph.boxes[0].members)


def test_schema_without_a_collector() -> None:
    from homebase.server.graph import default_kind

    raw = {
        "entities": {
            "note": {"fields": {"title": "string"}},
            "thing": {
                "fields": {
                    "title": "string",
                    "parent": {"type": "relation", "target": "thing"},
                }
            },
        }
    }
    assert default_kind(Schema(raw)) == "thing"
    graph = _draw(
        {"thing": [{"id": 1, "title": "a", "parent": 2}, {"id": 2, "title": "b"}]}, raw
    )
    assert _names(graph) == {"Things": ["a", "b"]}
    assert _pairs(graph) == [("thing/1", "thing/2")]
    raw["entities"].pop("thing")
    assert default_kind(Schema(raw)) == "note"


def test_large_picture_is_stable_and_nothing_overlaps() -> None:
    tables = {
        "machine": [{"id": i, "title": f"m{i}"} for i in range(1, 6)],
        "app": [
            _app(i, i % 60 + 1, i * 7 % 60 + 1, box=i % 5 + 1, stack=f"s{i % 9}")
            for i in range(1, 61)
        ],
    }
    graph = _draw(tables)
    again = _draw({name: rows[::-1] for name, rows in tables.items()})
    assert graph.lines == again.lines
    assert [(b.title, b.x, b.y) for b in graph.boxes] == [
        (b.title, b.x, b.y) for b in again.boxes
    ]
    members = [n for box in graph.boxes for n in box.members]
    assert len(members) == 60
    for i, a in enumerate(members):
        assert a.x + a.w <= graph.width and a.y + a.h <= graph.height
        for b in members[i + 1 :]:
            assert abs(a.x - b.x) >= a.w or abs(a.y - b.y) >= a.h
    # Lines that would run behind a node go around instead.
    assert any("Q" in line["path"] for line in graph.lines)


def test_long_names_are_cut() -> None:
    from homebase.server.graph import shorten

    assert shorten("jellyfin", 19) == "jellyfin"
    assert shorten("m" * 300, 19) == "m" * 12 + "…"
    assert len(shorten("写" * 50, 19)) == 10


def _page(url: str, htmx: bool = False) -> str:
    headers = {"HX-Request": "true"} if htmx else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as r:
        return str(r.read().decode())


def test_page_and_fragment(base_url: str) -> None:
    from homebase.core.config import db

    host = db.table("host").create({"name": "graph-host"})
    needed = db.table("service").create({"name": "graph <db>", "host": host})
    link = f"homebase://service/{needed}"
    db.table("service").create({"name": "graph-app", "host": host, "depends_on": link})
    page = _page(f"{base_url}/graph")
    assert 'hx-push-url="true" aria-current="page"' in page and "<!doctype" in page
    assert f'href="/inventory/service/{needed}"' in page
    assert "graph &lt;db&gt;" in page and "graph <db>" not in page
    assert re.search(r"Needed by:</span> <a [^>]*>graph-app</a>", page)
    fragment = _page(f"{base_url}/graph?type=host", htmx=True)
    assert "<!doctype" not in fragment and "graph-host" in fragment
    with pytest.raises(urllib.error.HTTPError, match="404"):
        _page(f"{base_url}/graph?type=nonsense")


def test_empty_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import Request

    from homebase.core.db import TableService
    from homebase.server.graph import html_graph

    assert _draw({}).boxes == []
    monkeypatch.setattr(TableService, "all", lambda self: [])
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/graph",
        "headers": [],
    }
    scope |= {"query_string": b"", "server": ("test", 80), "scheme": "http"}
    page = bytes(html_graph(Request(scope)).body).decode()
    assert "No services yet." in page and "graph-view" not in page

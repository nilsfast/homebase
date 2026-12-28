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


def _draw(tables: dict[str, list[dict]], raw: dict = SCHEMA) -> Any:
    from homebase.server.graph import collect, place

    return place(collect(Schema(raw), tables))


def _app(number: int, *needs: int, **more: Any) -> dict:
    links = [f"homebase://app/{n}" for n in needs]
    return {"id": number, "name": f"app{number}", "depends_on": links, **more}


def _pairs(graph: Any) -> set[tuple[str, str]]:
    return {(line["by"], line["needed"]) for line in graph.lines}


def test_only_dependencies_and_the_host_count() -> None:
    graph = _draw(
        {
            "machine": [{"id": 1, "title": "nas"}, {"id": 2, "title": "unused"}],
            "app": [_app(1, 2, box=1), _app(2, box=1), _app(3, box=1), _app(4)],
            "disk": [{"id": 1, "title": "d1", "used_by": 1}],
            "wire": [{"id": 1, "a": 1, "b": 2}],
        }
    )
    assert graph.needs == {
        ("app", 1): {("machine", 1), ("app", 2)},
        ("app", 2): {("machine", 1)},
        ("app", 3): {("machine", 1)},
    }
    assert [n.name for n in graph.loose] == ["app4"]
    x = {n.name: n.x for n in graph.nodes.values()}
    assert x["nas"] < x["app2"] < x["app1"]


def test_same_connections_share_a_frame_and_a_line() -> None:
    graph = _draw(
        {
            "machine": [{"id": 1, "title": "nas"}],
            "app": [_app(1, box=1), _app(2, box=1)],
        }
    )
    assert [len(g.members) for g in graph.groups] == [2, 1]
    assert _pairs(graph) == {("app/1 app/2", "machine/1")}


def test_circles_selflinks_and_deleted_targets() -> None:
    graph = _draw({"app": [_app(1, 2), _app(2, 3), _app(3, 1), _app(4, 4, 99)]})
    assert _pairs(graph) == {
        ("app/1", "app/2"),
        ("app/2", "app/3"),
        ("app/3", "app/1"),
    }
    assert [n.name for n in graph.loose] == ["app4"]
    # Several circles through the same records
    everyone = [_app(i, *range(1, 7)) for i in range(1, 7)]
    assert len(_draw({"app": everyone}).lines) == 30
    odd = {"id": 1, "name": "x", "box": "abc", "depends_on": ["homebase://gone/1"]}
    assert _draw({"app": [odd]}).lines == []


def test_retired_and_missing_are_said_in_words() -> None:
    source = {"source": "docker", "host": "h", "key": "k", "missing_since": 5}
    graph = _draw({"app": [_app(1, 2, status="retired"), _app(2, _source=source)]})
    assert [n.notes for n in graph.nodes.values()] == [["retired"], ["missing"]]


def test_large_picture_is_stable_and_nothing_overlaps() -> None:
    tables = {
        "machine": [{"id": i, "title": f"m{i}"} for i in range(1, 6)],
        "app": [
            _app(i, *([i // 3, i // 7] if i % 2 else []), box=i % 5 + 1)
            for i in range(1, 91)
        ],
    }
    graph = _draw(tables)
    again = _draw({name: rows[::-1] for name, rows in tables.items()})
    assert graph.lines == again.lines and graph.nodes == again.nodes
    nodes = list(graph.nodes.values())
    assert len(nodes) == 95
    for a in nodes:
        assert 0 <= a.x <= graph.width - 184 and 0 <= a.y <= graph.height - 40
        for target in graph.needs.get(a.key, ()):
            assert graph.nodes[target].x < a.x
    for i, one in enumerate(graph.groups):
        for two in graph.groups[i + 1 :]:
            assert (
                one.x + one.w <= two.x
                or two.x + two.w <= one.x
                or one.y + one.h <= two.y
                or two.y + two.h <= one.y
            )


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
    assert "<!doctype" in page
    assert f'href="/inventory/service/{needed}"' in page
    assert "graph &lt;db&gt;" in page and "graph <db>" not in page
    assert re.search(r">graph-app</a> depends on <a [^>]*>graph &lt;db&gt;</a>", page)
    fragment = _page(f"{base_url}/graph", htmx=True)
    assert "<!doctype" not in fragment and "graph-host" in fragment


def test_empty_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import Request

    from homebase.core.db import TableService
    from homebase.server.graph import html_graph

    assert _draw({}).groups == []
    monkeypatch.setattr(TableService, "all", lambda self: [])
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/graph",
        "headers": [],
    }
    scope |= {"query_string": b"", "server": ("test", 80), "scheme": "http"}
    page = bytes(html_graph(Request(scope)).body).decode()
    assert "Nothing is connected yet." in page and "graph-view" not in page


def test_connections_of_one_record(base_url: str) -> None:
    from homebase.core.config import db
    from homebase.server.blocks import render_block
    from homebase.server.doctext import parse_command, to_command
    from homebase.server.export import _references
    from homebase.server.graph import connections

    host = db.table("host").create({"name": "links-host"})
    base = db.table("service").create({"name": "links-<db>", "host": host})
    needs = [f"homebase://service/{base}", "homebase://service/99999"]
    app = db.table("service").create({"name": "links-app", "depends_on": needs})
    found = connections("service", base)
    # Both directions, each with its number and kind
    groups = {g["label"]: (g["count"], g["records"]) for g in found["groups"]}
    assert groups.keys() == {"Host", "Required by"}
    assert groups["Required by"][0] == "1 Service"
    assert [r["id"] for r in groups["Required by"][1]] == [app]

    line = f"{{{{connections service/{base}}}}}"
    item = parse_command(line)
    assert item and to_command(item) == line
    html = str(render_block(item))
    assert "links-&lt;db&gt;" in html and "links-<db>" not in html
    assert "<hb-links" in html
    # The handbook and paper get it written out, without a script.
    assert "<hb-links" not in render_block(item, lambda *ref: "#")
    records, _ = _references({"content": [item]})
    assert records == {("service", base), ("service", app), ("host", host)}
    assert "deleted" in render_block({**item, "ref": "homebase://service/99999"})

    page = _page(f"{base_url}/inventory/service/{base}")
    assert "<hb-links" in page and ">Connections</h2>" in page
    assert '"name":"links-app"' in _page(f"{base_url}/api/connections/service/{app}")
    lonely = db.table("host").create({"name": "links-lonely"})
    assert ">Connections</h2>" not in _page(f"{base_url}/inventory/host/{lonely}")
    with pytest.raises(urllib.error.HTTPError, match="404"):
        _page(f"{base_url}/api/connections/service/99999")


def test_connections_through_other_fields_and_junctions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from homebase.server import graph, inventory

    rows = {
        "machine": {1: {"id": 1, "title": "nas"}},
        "app": {1: _app(1, box=1)},
        "disk": {1: {"id": 1, "title": "d1", "used_by": 1}},
        "wire": {1: {"id": 1, "a": 1, "b": 1}},
    }

    def table(name: str) -> SimpleNamespace:
        return SimpleNamespace(
            get=rows[name].get,
            search=lambda test: [r for r in rows[name].values() if test(r)],
        )

    for module in (graph, inventory):
        monkeypatch.setattr(module, "schema", Schema(SCHEMA))
        monkeypatch.setattr(module, "db", SimpleNamespace(table=table))
    found = graph.connections("app", 1)
    names = {g["label"]: [r["name"] for r in g["records"]] for g in found["groups"]}
    # A junction shows the record at its other end.
    assert names == {"Box": ["nas"], "Used By this": ["d1"], "Wire": ["nas"]}

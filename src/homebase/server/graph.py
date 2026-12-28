"""The graph page: what stops when something stops, read from left to right.

collect() finds what needs what, place() where it goes, and templates/graph.html
draws that as SVG. The same inventory always gives the same picture.
static/graph.js adds zooming and highlighting; links and scrolling work without it.

connections() is all links of one record, for record pages and {{connections ...}}
in documents.
"""

import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from math import ceil

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from homebase.core.config import db, schema, templates
from homebase.core.schema import Assessment, EntityDef, FieldDef, Schema, is_id
from homebase.server.helpers import (
    Href,
    _base_context,
    _require_doc,
    _require_entity,
    page_href,
    plural,
    record_status,
)
from homebase.server.inventory import _refs, related_records

router = APIRouter()

Key = tuple[str, int]  # (entity type, id)
Needs = dict[Key, set[Key]]

# Sizes in the units of the picture; at 100 % these are pixels.
NODE_W, NODE_H = 184, 40
GAP = 12  # between records in a frame
PAD = 12  # inside a frame
SPACE = 28  # between things above each other
COLUMN = 68  # between columns, where the lines run
MARGIN = 28
LONGEST = 8  # records above each other before a frame gets wider
NAME_WIDTH = 19  # in average letters


@dataclass
class Node:
    key: Key
    name: str
    icon: str
    color: int
    notes: list[str] = field(default_factory=list)  # "missing", "retired"
    x: float = 0
    y: float = 0

    @property
    def id(self) -> str:
        return f"{self.key[0]}/{self.key[1]}"

    @property
    def url(self) -> str | None:
        return page_href(*self.key)

    @property
    def short(self) -> str:
        return shorten(self.name, NAME_WIDTH)

    @property
    def full(self) -> str:
        return ", ".join([self.name, *self.notes])


@dataclass
class Group:
    """Records with exactly the same connections share one frame and its lines."""

    members: list[Node]
    x: float = 0
    y: float = 0
    w: float = NODE_W
    h: float = NODE_H


@dataclass
class Graph:
    nodes: dict[Key, Node]
    needs: Needs
    loose: list[Node]  # connected to nothing
    groups: list[Group] = field(default_factory=list)
    lines: list[dict[str, str]] = field(default_factory=list)
    width: float = 0
    height: float = 0


def shorten(text: str, width: float) -> str:
    """Cut to about this many average letters: SVG text has no ellipsis."""
    used = 0.0
    for i, c in enumerate(text):
        if unicodedata.east_asian_width(c) in "WF":
            used += 2
        elif c in "mwMW@%":
            used += 1.5
        elif c.isupper():
            used += 1.2
        else:
            used += 0.5 if c in "iljtf.,:;'|!() " else 1
        if used > width:
            return text[:i].rstrip() + "…"
    return text


def _dependencies(entity: EntityDef) -> list[FieldDef]:
    section = entity.sections.get("dependencies")
    return list(section.fields.values()) if section and section.predefined else []


def need_fields(schema: Schema, entity: EntityDef) -> list[FieldDef]:
    """The links that mean "stops without it": the ready-made dependencies, and
    the host a collector fills in. Any other link could mean anything."""
    found = _dependencies(entity)
    for collector in schema.collectors.values():
        if collector.entity == entity.name and collector.host_field:
            host = entity.fields[collector.host_field]
            if host not in found:
                found.append(host)
    return [f for f in found if f.is_relation]


def _targets(fdef: FieldDef, value: object) -> list[Key]:
    found = []
    for ref in _refs(value):
        kind, _, number = str(ref).removeprefix("homebase://").partition("/")
        if fdef.target != "*":
            kind, number = str(fdef.target), str(ref)
        if is_id(number):
            found.append((kind, int(number)))
    return found


def _node(entity: EntityDef, record: dict) -> Node:
    missing = record_status(entity.name, record)["missing_since"]
    notes = ["missing"] if missing else []
    notes += ["retired"] if entity.stage(record) == "retired" else []
    name = str(record.get(entity.display_field) or f"#{record['id']}")
    key = (entity.name, record["id"])
    return Node(key, name, entity.icon, entity.color_id or 1, notes)


def collect(schema: Schema, tables: dict[str, list[dict]]) -> Graph:
    nodes: dict[Key, Node] = {}
    links: Needs = {}
    for name, entity in schema.entities.items():
        if entity.junction:
            continue
        fields = need_fields(schema, entity)
        for r in tables.get(name, []):
            key = (name, r["id"])
            nodes[key] = _node(entity, r)
            if fields:
                links[key] = {t for f in fields for t in _targets(f, r.get(f.name))}
    nodes = dict(sorted(nodes.items(), key=lambda n: (n[1].name.casefold(), n[0])))
    # A link to a deleted record or to itself says nothing here.
    needs = {
        key: found
        for key in nodes
        if (found := {t for t in links.get(key, ()) if t in nodes and t != key})
    }
    connected = set(needs).union(*needs.values())
    loose = [n for key, n in nodes.items() if key in links and key not in connected]
    return Graph({k: n for k, n in nodes.items() if k in connected}, needs, loose)


def _ranks(below: dict[int, set[int]]) -> dict[int, int]:
    """The column of each group: to the right of everything it needs."""
    below = {g: set(needed) for g, needed in below.items()}
    while True:
        try:
            order = list(TopologicalSorter(below).static_order())
            break
        except CycleError as e:
            # A circle has no left end; ignore one of its links to get one.
            first, second = e.args[1][:2]
            below[second].discard(first)
    rank: dict[int, int] = {}
    for g in order:
        rank[g] = 1 + max((rank[b] for b in below[g]), default=-1)
    for g in order:
        above = [rank[a] for a in below if g in below[a]]
        if not below[g] and above:
            rank[g] = min(above) - 1  # close to what needs it
    return rank


def _group(graph: Graph) -> dict[int, set[int]]:
    """Make the frames; returns which of them each one needs, by their number."""
    needed_by: Needs = defaultdict(set)
    for key, targets in graph.needs.items():
        for target in targets:
            needed_by[target].add(key)
    same: dict[tuple, list[Node]] = defaultdict(list)
    for key, node in graph.nodes.items():
        needs = frozenset(graph.needs.get(key, ()))
        same[needs, frozenset(needed_by[key])].append(node)
    graph.groups = [Group(members) for members in same.values()]
    group_of = {n.key: i for i, g in enumerate(graph.groups) for n in g.members}
    below: dict[int, set[int]] = {i: set() for i in range(len(graph.groups))}
    for key, targets in graph.needs.items():
        below[group_of[key]] |= {group_of[target] for target in targets}
    return below


def _rows(group: Group) -> int:
    """Records above each other in a frame."""
    n = len(group.members)
    return ceil(n / ceil(n / LONGEST))


class _Columns:
    """What stands in each column: groups, and room for lines passing through.

    Both are numbered; the numbers after the groups are the room for lines.
    """

    def __init__(self, groups: list[Group], below: dict[int, set[int]]):
        self.groups = groups
        self.rank = _ranks(below)
        self.layers: list[list[int]] = [[] for _ in range(max(self.rank.values()) + 1)]
        self.size: dict[int, float] = {}
        for i, g in enumerate(groups):
            n = len(g.members)
            if n > 1:
                wide = ceil(n / LONGEST)
                g.w = wide * (NODE_W + GAP) - GAP + 2 * PAD
                g.h = _rows(g) * (NODE_H + GAP) - GAP + 2 * PAD
            self.layers[self.rank[i]].append(i)
            self.size[i] = g.h
        self.ways: list[tuple[int, int, list[int]]] = []  # needed, needing, stops
        self.left: dict[int, list[int]] = defaultdict(list)
        self.right: dict[int, list[int]] = defaultdict(list)
        for a, lower in below.items():
            for b in sorted(lower):
                self._route(a, b)
        self.middle = {
            i: float(n) for layer in self.layers for n, i in enumerate(layer)
        }
        self.span: dict[int, tuple[float, float]] = {}  # edges of its column

    def _route(self, needing: int, needed: int) -> None:
        """The stops of a line, one in every column it passes."""
        low, high = sorted((needing, needed), key=lambda g: self.rank[g])
        stops = [low]
        for layer in self.layers[self.rank[low] + 1 : self.rank[high]]:
            room = len(self.size)
            self.size[room] = 0
            layer.append(room)
            stops.append(room)
        stops.append(high)
        self.ways.append((needed, needing, stops))
        if self.rank[low] != self.rank[high]:
            for one, two in zip(stops, stops[1:]):
                self.right[one].append(two)
                self.left[two].append(one)

    def _pull(self, layer: list[int], near: dict[int, list[int]]) -> None:
        """Move one column towards what it is connected to on one side."""
        middle, size = self.middle, self.size
        want = {
            i: sum(middle[n] for n in near[i]) / len(near[i]) if near[i] else middle[i]
            for i in layer
        }
        layer.sort(key=lambda i: want[i])
        end = float("-inf")
        for i in layer:
            middle[i] = max(want[i], end + SPACE + size[i] / 2)
            end = middle[i] + size[i] / 2
        shift = sum(want[i] - middle[i] for i in layer) / len(layer)
        for i in layer:
            middle[i] += shift

    def settle(self) -> float:
        """Move everything until it settles; returns the height of the picture."""
        for _ in range(8):
            for layer in self.layers:
                self._pull(layer, self.left)
            for layer in reversed(self.layers):
                self._pull(layer, self.right)
        top = min(self.middle[i] - self.size[i] / 2 for i in self.size) - MARGIN
        self.middle = {i: round(y - top, 1) for i, y in self.middle.items()}
        return max(self.middle[i] + self.size[i] / 2 for i in self.size) + MARGIN

    def spread(self) -> float:
        """Put frames and records at their places; returns the width."""
        x = float(MARGIN)
        for layer in self.layers:
            here = [self.groups[i] for i in layer if i < len(self.groups)]
            width = max((g.w for g in here), default=0)
            self.span.update((i, (x, x + width)) for i in layer)
            for i in layer:
                if i < len(self.groups):
                    g = self.groups[i]
                    g.x, g.y = x, self.middle[i] - g.h / 2
                    pad = PAD if len(g.members) > 1 else 0
                    tall = _rows(g)
                    for n, node in enumerate(g.members):
                        node.x = g.x + pad + n // tall * (NODE_W + GAP)
                        node.y = g.y + pad + n % tall * (NODE_H + GAP)
            x += width + COLUMN
        return x - COLUMN + MARGIN

    def line(self, needed: int, needing: int, stops: list[int]) -> dict[str, str]:
        middle, span = self.middle, self.span
        start = self.groups[stops[0]]
        path = f"M{start.x + start.w:g} {middle[stops[0]]:g}"
        if self.rank[needed] == self.rank[needing]:  # only in circles: around the right
            end = self.groups[stops[-1]]
            out = span[stops[0]][1] + COLUMN / 2
            path += f"C{out:g} {middle[stops[0]]:g} {out:g} {middle[stops[-1]]:g} "
            path += f"{end.x + end.w:g} {middle[stops[-1]]:g}"
        else:
            for one, two in zip(stops, stops[1:]):
                x1, x2 = span[one][1], span[two][0]
                half = (x1 + x2) / 2
                y1, y2 = middle[one], middle[two]
                path += f"H{x1:g}C{half:g} {y1:g} {half:g} {y2:g} {x2:g} {y2:g}"
        return {
            "needed": " ".join(n.id for n in self.groups[needed].members),
            "by": " ".join(n.id for n in self.groups[needing].members),
            "path": path,
        }


def place(graph: Graph) -> Graph:
    """Give everything a position."""
    below = _group(graph)
    if not graph.groups:
        return graph
    columns = _Columns(graph.groups, below)
    graph.height = columns.settle()
    graph.width = columns.spread()
    graph.lines = [columns.line(*way) for way in columns.ways]
    return graph


@router.get("/graph", response_class=HTMLResponse)
def html_graph(request: Request):
    with db.lock:
        tables = {name: db.table(name).all() for name in schema.entities}
    graph = place(collect(schema, tables))
    labels = [f.label for e in schema.entities.values() for f in need_fields(schema, e)]
    return templates.TemplateResponse(
        request,
        "graph.html",
        {
            **_base_context(request=request),
            "graph": graph,
            "needs": {
                key: [
                    n for k, n in graph.nodes.items() if k in graph.needs.get(key, ())
                ]
                for key in graph.nodes
            },
            "fillable": labels[0] if labels else None,
        },
    )


# --- One record and its connections ---


def connections(kind: str, number: int) -> dict:
    """A record and all its connections in both directions, by kind of connection
    and type of record. Plain data: static/links.js gets the same as JSON."""
    entity = schema.get_entity(kind)
    record = db.table(kind).get(number)
    if record is None:
        raise ValueError(f"The {entity.label} shown here has been deleted.")
    found: dict[str, set[Key]] = defaultdict(set)
    # Assessments have a place of their own on the record page, and are not
    # for the readers of the handbook.
    for f in entity.relation_fields:
        if entity.assessment and f.name == Assessment.SUBJECT:
            continue
        found[f.label].update(_targets(f, record.get(f.name)))
    for rel, records in related_records(kind, number):
        other = schema.get_entity(rel["entity"])
        field = other.fields[rel["field"]]
        if other.assessment and field.name == Assessment.SUBJECT:
            continue
        if other.junction:
            # What matters is the record at the other end of the link.
            for f in other.relation_fields:
                if f is not field:
                    for r in records:
                        found[other.label].update(_targets(f, r.get(f.name)))
            continue
        label = field.related_name or f"{field.label} this"
        if field in _dependencies(other):
            label = "Required by"
        found[label].update((other.name, r["id"]) for r in records)

    def card(node: Node) -> dict:
        return {
            "type": node.key[0],
            "id": node.key[1],
            "name": node.name,
            "notes": ", ".join(node.notes),
            "icon": node.icon,
            "color": node.color,
            "url": node.url,
        }

    groups = []
    for label, keys in found.items():
        for name, other in schema.entities.items():
            nodes = [
                _node(other, row)
                for k, n in keys - {(kind, number)}
                if k == name and (row := db.table(k).get(n))
            ]
            if nodes:
                nodes.sort(key=lambda n: (n.name.casefold(), n.key))
                groups.append(
                    {
                        "label": label,
                        "count": plural(len(nodes), other.label, other.plural),
                        "color": other.color_id or 1,
                        "records": [card(n) for n in nodes],
                    }
                )
    return {**card(_node(entity, record)), "groups": groups}


def connections_html(kind: str, number: int, href: Href = page_href) -> Markup:
    template = templates.env.get_template("blocks/connections.html")
    # Readers (handbook, print) get everything written out, without a script.
    return Markup(
        template.render(
            start=connections(kind, number), href=href, app=href is page_href
        )
    )


templates.env.globals["connections_html"] = connections_html


@router.get("/api/connections/{entity_type}/{doc_id}")
def api_connections(entity_type: str, doc_id: int):
    _require_entity(entity_type)
    _require_doc(entity_type, doc_id)
    return connections(entity_type, doc_id)

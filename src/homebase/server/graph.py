"""The graph page: every record of one type and how they hang together.

collect() works out what belongs in the picture, place() where it goes, and
templates/graph.html draws that as SVG. Both only depend on their arguments, so
the same inventory always gives the same picture. static/graph.js adds zooming
and highlighting; links and scrolling work without it.
"""

import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from math import ceil, sqrt

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.schema import EntityDef, FieldDef, FieldType, Schema, is_id
from homebase.server.helpers import (
    _base_context,
    _require_entity,
    page_href,
    record_status,
)
from homebase.server.home import plural
from homebase.server.inventory import _refs

router = APIRouter()

Key = tuple[str, int]  # (entity type, id)

# Sizes in the units of the picture; at 100 % these are pixels.
NODE_W, NODE_H = 184, 40
ROW = NODE_H + 12
COLUMN = NODE_W + 56  # the space between columns is where lines run
PAD = 20
HEAD = 40  # the name of a box
LABEL = 24  # the name of a project
GAP = 48  # between boxes
MARGIN = 42
LANES = 6  # detours side by side in one gap
SHAPE = 1.6  # width to height the picture should have
LONGEST = 10  # nodes in one column before a project goes on in the next one
NAME_WIDTH = 19  # in average letters


@dataclass
class Node:
    key: Key
    name: str
    icon: str
    color: int
    project: str = ""
    notes: list[str] = field(default_factory=list)  # "missing", "retired", ...
    links: list[tuple[str, str, Key | None]] = field(default_factory=list)
    x: float = 0
    y: float = 0
    w: float = NODE_W
    h: float = NODE_H
    row: float = 0  # top of its row of boxes
    left_out: dict[str, set[Key]] = field(
        default_factory=dict
    )  # by type, see collect()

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
    def off(self) -> bool:
        return "missing" in self.notes or "retired" in self.notes

    @property
    def more(self) -> str:
        return ", ".join(
            plural(
                len(keys),
                schema.get_entity(kind).label.lower(),
                schema.get_entity(kind).plural.lower(),
            )
            for kind, keys in self.left_out.items()
            if keys
        )

    @property
    def full(self) -> str:
        return ", ".join([self.name, *self.notes])


@dataclass
class Box:
    title: str
    members: list[Node]
    head: Node | None = None  # the record the box stands for, e.g. a host
    labels: list[tuple[str, float, float, float]] = field(default_factory=list)
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0

    @property
    def short(self) -> str:
        return shorten(self.title, (self.w - 2 * PAD - 24) / 8.5)


@dataclass
class Graph:
    kind: EntityDef
    group: FieldDef | None
    boxes: list[Box]
    # What a record needs, with the labels of the fields that say so
    needs: dict[tuple[Key, Key], list[str]]
    ties: dict[tuple[Key, Key], list[str]]  # connected, neither needs the other
    inside: set[tuple[Key, Key]]  # shown by the box, not by a line
    lines: list[dict] = field(default_factory=list)
    width: float = 0
    height: float = 0

    @property
    def group_label(self) -> str | None:
        return self.group.label if self.group else None

    @property
    def nodes(self) -> dict[Key, Node]:
        heads = [b.head for b in self.boxes if b.head]
        return {n.key: n for n in [*heads, *(n for b in self.boxes for n in b.members)]}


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


def default_kind(schema: Schema) -> str:
    """The type meant by "all services": what a collector fills, or else the first
    type with the ready-made dependencies, with links, or at all."""
    for collector in schema.collectors.values():
        return collector.entity
    kinds = [e for e in schema.entities.values() if not e.junction]
    for test in (_dependencies, lambda e: e.relation_fields):
        for entity in kinds:
            if test(entity):
                return entity.name
    return (kinds or list(schema.entities.values()))[0].name


def _dependencies(entity: EntityDef) -> list[FieldDef]:
    section = entity.sections.get("dependencies")
    return list(section.fields.values()) if section and section.predefined else []


def group_field(schema: Schema, kind: str) -> FieldDef | None:
    """The link that says where a record lives: one box per target."""
    entity = schema.get_entity(kind)
    for collector in schema.collectors.values():
        if collector.entity == kind and collector.host_field:
            return entity.fields[collector.host_field]
    for f in entity.relation_fields:
        if f.many or f.target in ("*", kind) or f.target is None:
            continue
        if not schema.get_entity(f.target).junction:
            return f
    return None


def _project_field(schema: Schema, kind: str) -> str | None:
    """Where a collector writes its fact "project"."""
    for collector in schema.collectors.values():
        if collector.entity == kind and "project" in collector.fields:
            return collector.fields["project"]
    return None


def _retired(entity: EntityDef, record: dict) -> bool:
    section = entity.sections.get("lifecycle_status")
    if not section or not section.predefined:
        return False
    # The last stage of the ready-made section is the end.
    return any(
        f.type == FieldType.ENUM and f.options and record.get(f.name) == f.options[-1]
        for f in section.fields.values()
    )


def _targets(schema: Schema, fdef: FieldDef, value) -> list[tuple[str, int] | str]:
    """Stored links as keys, or as text where they cannot be read."""
    found: list[tuple[str, int] | str] = []
    for ref in _refs(value):
        kind, _, number = str(ref).removeprefix("homebase://").partition("/")
        if fdef.target != "*":
            kind, number = str(fdef.target), str(ref)
        if kind in schema.entities and is_id(number):
            found.append((kind, int(number)))
        else:
            found.append(str(ref))
    return found


def _reach(start: set[Key], steps: dict[Key, set[Key]]) -> set[Key]:
    seen, queue = set(start), list(start)
    while queue:
        for key in steps.get(queue.pop(), ()):
            if key not in seen:
                seen.add(key)
                queue.append(key)
    return seen


def collect(schema: Schema, tables: dict[str, list[dict]], kind: str) -> Graph:
    entity = schema.get_entity(kind)
    group = group_field(schema, kind)
    project = _project_field(schema, kind)

    nodes: dict[Key, Node] = {}
    records: list[tuple[EntityDef, Key, dict]] = []
    for name, edef in schema.entities.items():
        if edef.junction and name != kind:
            continue
        for r in tables.get(name, []):
            key = (name, r["id"])
            records.append((edef, key, r))
            notes = []
            if record_status(name, r)["missing_since"]:
                notes.append("missing")
            if _retired(edef, r):
                notes.append("retired")
            nodes[key] = Node(
                key,
                str(r.get(edef.display_field) or f"#{r['id']}"),
                edef.icon,
                edef.color_id or 1,
                project=str(r.get(project) or "") if name == kind and project else "",
                notes=notes,
            )

    needs: dict[tuple[Key, Key], list[str]] = defaultdict(list)
    ties: dict[tuple[Key, Key], list[str]] = defaultdict(list)
    home: dict[Key, Key] = {}
    main_group = group_field(schema, default_kind(schema))
    for edef, key, r in records:
        for f in edef.relation_fields:
            for target in _targets(schema, f, r.get(f.name)):
                if isinstance(target, str) or target not in nodes:
                    label = (
                        target
                        if isinstance(target, str)
                        else f"{schema.get_entity(target[0]).label} #{target[1]} (deleted)"
                    )
                    nodes[key].links.append((f.label, label, None))
                    if "broken link" not in nodes[key].notes:
                        nodes[key].notes.append("broken link")
                    continue
                nodes[key].links.append((f.label, nodes[target].name, target))
                if target == key:
                    continue
                if f is group and edef.name == kind:
                    home[key] = target
                elif f is main_group and target[0] == kind:
                    # "Hosts" would show every service again; just count them.
                    nodes[target].left_out.setdefault(edef.name, set()).add(key)
                    continue
                if f.label not in needs[key, target]:
                    needs[key, target].append(f.label)
    for edef in schema.entities.values():
        if not edef.junction or edef.name == kind:
            continue
        for r in tables.get(edef.name, []):
            ends = [
                t
                for f in edef.relation_fields
                for t in _targets(schema, f, r.get(f.name))
                if not isinstance(t, str) and t in nodes
            ][:2]
            if len(ends) == 2 and ends[0] != ends[1]:
                if edef.label not in ties[ends[0], ends[1]]:
                    ties[ends[0], ends[1]].append(edef.label)

    # The records asked for, what they need and what needs them, step by step.
    shown = {key for key in nodes if key[0] == kind}
    forward: dict[Key, set[Key]] = defaultdict(set)
    back: dict[Key, set[Key]] = defaultdict(set)
    for a, b in needs:
        forward[a].add(b)
        back[b].add(a)
    seeds = shown | set(home.values())
    present = _reach(seeds, forward) | _reach(seeds, back)
    for a, b in ties:
        if a in seeds or b in seeds:
            present |= {a, b}

    for key in present:
        for hidden in nodes[key].left_out.values():
            hidden -= present

    members: dict[Key | str | None, list[Node]] = defaultdict(list)
    heads = set(home.values())
    for key in sorted(present, key=lambda k: (nodes[k].name.casefold(), k)):
        if key in shown:
            members[home.get(key)].append(nodes[key])
        elif key not in heads:
            members[key[0]].append(nodes[key])
    boxes = [
        Box(nodes[k].name, members[k], nodes[k])
        for k in sorted(heads, key=lambda k: (nodes[k].name.casefold(), k))
    ]
    if members[None]:
        boxes.append(
            Box(f"{group.label}: not set" if group else entity.plural, members[None])
        )
    boxes += [
        Box(edef.plural, members[name])
        for name, edef in schema.entities.items()
        if members.get(name)
    ]

    def visible(links: dict) -> dict:
        return {
            pair: labels
            for pair, labels in sorted(links.items())
            if pair[0] in present and pair[1] in present
        }

    return Graph(
        entity,
        group,
        boxes,
        needs=visible(needs),
        ties=visible(ties),
        inside=set(home.items()),
    )


def _columns(box: Box, needs: dict) -> list[list[tuple[str, list[Node]]]]:
    """Projects spread over columns of about the same height."""
    projects: dict[str, list[Node]] = defaultdict(list)
    for node in box.members:
        projects[node.project].append(node)
    chunks = []
    for name, nodes in projects.items():
        # What needs something stands above it. A circle has no top; the number
        # of rounds is limited, so it ends up in some fixed order.
        rank = {n.key: 0 for n in nodes}
        within = [(a, b) for a, b in needs if a in rank and b in rank]
        for _ in range(min(len(nodes), 20)):
            for a, b in within:
                rank[b] = max(rank[b], rank[a] + 1)
        nodes.sort(key=lambda n: rank[n.key])
        # A project of one with its own name needs no heading.
        label = "" if len(nodes) == 1 and name == nodes[0].name else name
        chunks += [
            (label, nodes[i : i + LONGEST]) for i in range(0, len(nodes), LONGEST)
        ]

    def height(chunk: tuple[str, list[Node]]) -> int:
        return len(chunk[1]) * ROW + (LABEL if chunk[0] else 0) + 12

    chunks.sort(key=lambda c: (-height(c), c[0].casefold()))
    wanted = ceil(sqrt(SHAPE * sum(map(height, chunks)) / COLUMN))
    columns: list[list] = [[] for _ in range(max(1, min(wanted, len(chunks))))]
    for chunk in chunks:
        min(columns, key=lambda c: sum(map(height, c))).append(chunk)
    return columns


def _place_box(box: Box, needs: dict) -> None:
    """Positions inside the box, counted from its corner."""
    columns = _columns(box, needs)
    bottom = HEAD
    for i, column in enumerate(columns):
        x, y = PAD + i * COLUMN, HEAD + 8
        for label, nodes in column:
            top = y
            y += LABEL if label else 0
            for node in nodes:
                node.x, node.y = x, y
                y += ROW
            if label:
                box.labels.append((shorten(label, 24), x, top, y - top))
            y += 12
        bottom = max(bottom, y - 12)
    box.w = 2 * PAD + (len(columns) - 1) * COLUMN + NODE_W
    box.h = bottom - 12 + PAD if box.members else HEAD
    if box.head:
        box.head.w, box.head.h = box.w, HEAD


def _ends(a: Node, b: Node) -> tuple[float, float, int, int]:
    """Where a line leaves a and enters b, and on which side (1: right, -1: left)."""
    if b.x >= a.x + a.w:
        return a.x + a.w, b.x, 1, -1
    if b.x + b.w <= a.x:
        return a.x, b.x + b.w, -1, 1
    return a.x + a.w, b.x + b.w, 1, 1  # above each other: around the right side


def _line(a: Node, b: Node, others: list[Node], lane: int) -> str:
    """The way from a to b: a curve, or a detour if that would run behind a node."""
    ax, bx, out, into = _ends(a, b)
    ay, by = a.y + a.h / 2, b.y + b.h / 2
    bend = min(24 + abs(by - ay) / 12, 44) if out == into else abs(bx - ax) / 2
    bend = max(bend, 24)
    x1, x2 = ax + out * bend, bx + into * bend

    def point(t: float) -> tuple[float, float]:
        s = 1 - t
        p, q, r, u = s**3, 3 * s * s * t, 3 * s * t * t, t**3
        return p * ax + q * x1 + r * x2 + u * bx, (p + q) * ay + (r + u) * by

    points = [point(i / 24) for i in range(25)]
    if not any(
        n.x < x < n.x + n.w and n.y < y < n.y + n.h
        for n in others
        if n is not a and n is not b
        for x, y in points
    ):
        return f"M{ax:g} {ay:g}C{x1:g} {ay:g} {x2:g} {by:g} {bx:g} {by:g}"
    # Between the columns, then along the space above the lower row of boxes.
    x1 = ax + out * (12 + 5 * lane)
    x2 = bx + into * (14 + 5 * lane)
    y = max(a.row, b.row) - 6 - 6 * lane
    corners = [(ax, ay), (x1, ay), (x1, y), (x2, y), (x2, by), (bx, by)]
    path = f"M{ax:g} {ay:g}"
    for (px, py), (cx, cy), (nx, ny) in zip(corners, corners[1:], corners[2:]):
        before, after = abs(cx - px) + abs(cy - py), abs(nx - cx) + abs(ny - cy)
        r = min(8, before / 2, after / 2)
        if r:
            path += f"L{cx + (px - cx) / before * r:g} {cy + (py - cy) / before * r:g}"
            path += f"Q{cx:g} {cy:g} {cx + (nx - cx) / after * r:g} {cy + (ny - cy) / after * r:g}"
    return path + f"L{bx:g} {by:g}"


def _arrow(a: Node, b: Node) -> str:
    _, x, _, side = _ends(a, b)
    y = b.y + b.h / 2
    return f"M{x + side * 8:g} {y - 5:g}L{x:g} {y:g}L{x + side * 8:g} {y + 5:g}"


def _rows(
    boxes: list[Box], limit: float
) -> tuple[list[tuple[float, float]], float, float]:
    """Boxes one after the other, like words in a text: corners, width, height."""
    corners = []
    x = y = float(MARGIN)
    row_height = width = 0.0
    for box in boxes:
        if x > MARGIN and x + box.w > MARGIN + limit:
            x, y, row_height = MARGIN, y + row_height + GAP, 0
        corners.append((x, y))
        x += box.w + GAP
        width = max(width, x - GAP + MARGIN)
        row_height = max(row_height, box.h)
    return corners, width, y + row_height + MARGIN


def place(graph: Graph) -> Graph:
    """Give everything a position."""
    for box in graph.boxes:
        _place_box(box, graph.needs)
    if graph.boxes:
        # Of all places to end the first row, the one that suits a wide screen best.
        limits = [
            sum(b.w + GAP for b in graph.boxes[:n])
            for n in range(1, len(graph.boxes) + 1)
        ]
        layouts = [_rows(graph.boxes, limit) for limit in limits]
        corners, graph.width, graph.height = min(
            layouts, key=lambda found: max(found[1] / SHAPE, found[2])
        )
        for box, (x, y) in zip(graph.boxes, corners):
            box.x, box.y = x, y
            for node in box.members + ([box.head] if box.head else []):
                node.x += x
                node.y += y
                node.row = y
            box.labels = [(t, lx + x, ly + y, h) for t, lx, ly, h in box.labels]

    nodes = graph.nodes
    members = [n for box in graph.boxes for n in box.members]
    detours = 0
    for links, arrow in ((graph.needs, True), (graph.ties, False)):
        for (a, b), labels in links.items():
            if (a, b) in graph.inside:
                continue
            path = _line(nodes[a], nodes[b], members, detours % LANES)
            detours += "Q" in path
            word = "→" if arrow else "–"
            graph.lines.append(
                {
                    "from": nodes[a].id,
                    "to": nodes[b].id,
                    "arrow": arrow,
                    "path": path + (_arrow(nodes[a], nodes[b]) if arrow else ""),
                    "title": f"{nodes[a].name} {word} {nodes[b].name} ({', '.join(labels)})",
                }
            )
    return graph


def _texts(graph: Graph) -> dict[Key, list[tuple[str, list[tuple[str, str | None]]]]]:
    """The same links in words: per record, "Depends On" and what is behind it."""
    said: dict[Key, dict[str, list]] = {}
    nodes = graph.nodes
    for key, node in nodes.items():
        rows = said.setdefault(key, {})
        for label, name, target in node.links:
            if target and (key, target) in graph.inside and label == graph.group_label:
                continue  # the heading says so
            rows.setdefault(label, []).append(
                (name, page_href(*target) if target else None)
            )
    for a, b in graph.needs:
        if (a, b) not in graph.inside:
            said[b].setdefault("Needed by", []).append((nodes[a].name, nodes[a].url))
    for (a, b), labels in graph.ties.items():
        for one, other in ((a, b), (b, a)):
            said[one].setdefault(", ".join(labels), []).append(
                (nodes[other].name, nodes[other].url)
            )
    return {key: list(rows.items()) for key, rows in said.items()}


@router.get("/graph", response_class=HTMLResponse)
def html_graph(request: Request, type: str | None = None):
    kind = type or default_kind(schema)
    entity = _require_entity(kind)
    with db.lock:
        tables = {name: db.table(name).all() for name in schema.entities}
    graph = place(collect(schema, tables, kind))
    needs: dict[Key, list[str]] = defaultdict(list)
    for a, b in graph.needs:
        needs[a].append(f"{b[0]}/{b[1]}")
    lines = [labels for pair, labels in graph.needs.items() if pair not in graph.inside]
    # The field to fill in when there is no line yet
    fillable = _dependencies(entity) or [
        f for f in entity.relation_fields if f is not graph.group
    ]
    return templates.TemplateResponse(
        request,
        "graph.html",
        {
            **_base_context(request=request),
            "graph": graph,
            "kind": entity,
            "group": schema.get_entity(str(graph.group.target))
            if graph.group
            else None,
            "needs": needs,
            "texts": _texts(graph),
            "line_labels": sorted({label for labels in lines for label in labels}),
            "fillable": fillable[0].label if fillable else None,
            "sizes": {"pad": PAD, "column": NODE_W + 16},
        },
    )

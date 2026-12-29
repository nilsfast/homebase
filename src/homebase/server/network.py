"""The network graph: hosts and networks as nodes, and an edge for every link.

What is a host or a network says `acts_as` in the schema; nothing is guessed.
This finds the links; static/network.js places the nodes, with d3-force.
"""

from dataclasses import dataclass, field
from itertools import product

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.schema import EntityDef, FieldType, Schema
from homebase.server.blocks import _text
from homebase.server.graph import Key, Node, _node, _targets, shorten
from homebase.server.helpers import _base_context

router = APIRouter()

LABEL_WIDTH = 24  # in average letters


@dataclass
class Link:
    host: Node
    network: Node
    names: list[str] = field(default_factory=list)  # one per junction record: its IP
    details: list[str] = field(default_factory=list)  # the same with everything

    @property
    def short(self) -> str:
        return shorten(", ".join(self.names), LABEL_WIDTH)

    @property
    def full(self) -> str:
        details = f" ({'; '.join(self.details)})" if self.details else ""
        return f"{self.network.full}{details}"


@dataclass
class Network:
    hosts: list[Node]
    networks: list[Node]
    links: list[Link]
    loose: list[Node]  # on no network, or a network without hosts

    def of(self, node: Node) -> list[Link]:
        return [li for li in self.links if node in (li.host, li.network)]


def _details(entity: EntityDef, record: dict) -> tuple[str, str]:
    """What a junction record says about its link: the first value, and all."""
    fields = [
        f
        for f in entity.fields.values()
        if f.type not in (FieldType.RELATION, FieldType.MARKDOWN, FieldType.JSON)
        and record.get(f.name) not in (None, "", [])
    ]
    if entity.sections:  # the built-in name comes first, but says the least
        fields.sort(key=lambda f: f.name == next(iter(entity.fields)))
    texts = [(f, _text(record[f.name])) for f in fields]
    # "Yes" means nothing without its label
    first = next((t for f, t in texts if f.type != FieldType.BOOLEAN), "")
    return first, ", ".join(f"{f.label}: {t}" for f, t in texts)


def collect(schema: Schema, tables: dict[str, list[dict]]) -> Network:
    role = {name: e.acts_as for name, e in schema.entities.items() if e.acts_as}
    nodes: dict[Key, Node] = {
        (name, r["id"]): _node(schema.entities[name], r)
        for name in role
        for r in tables.get(name, [])
    }
    links: dict[tuple[Key, Key], Link] = {}

    def link(ends: list[Key], first: str = "", details: str = "") -> None:
        # A deleted record is in no table, so it is not in nodes either.
        there = [k for k in dict.fromkeys(ends) if k in nodes]
        hosts = [k for k in there if role[k[0]] == "host"]
        networks = [k for k in there if role[k[0]] == "network"]
        for h, n in product(hosts, networks):
            found = links.setdefault((h, n), Link(nodes[h], nodes[n]))
            if first:
                found.names.append(first)
            if details:
                found.details.append(details)

    for name, entity in schema.entities.items():
        if not entity.junction and name not in role:
            continue
        for r in sorted(tables.get(name, []), key=lambda r: r["id"]):
            if entity.junction:
                ends = [
                    t
                    for f in entity.relation_fields
                    for t in _targets(f, r.get(f.name))
                ]
                link(ends, *_details(entity, r))
                continue
            # A link to any type, such as "depends on", does not mean "is on".
            for f in entity.relation_fields:
                if f.target != "*":
                    for target in _targets(f, r.get(f.name)):
                        link([(name, r["id"]), target])

    ordered = sorted(nodes.values(), key=lambda n: (n.name.casefold(), n.key))
    linked = {key for ends in links for key in ends}
    drawn = [n for n in ordered if n.key in linked]
    place = {n.key: i for i, n in enumerate(drawn)}
    return Network(
        [n for n in drawn if role[n.key[0]] == "host"],
        [n for n in drawn if role[n.key[0]] == "network"],
        [
            links[ends]
            for ends in sorted(links, key=lambda e: (place[e[0]], place[e[1]]))
        ],
        [n for n in ordered if n.key not in linked],
    )


@router.get("/graph/network", response_class=HTMLResponse)
def html_network(request: Request):
    with db.lock:
        tables = {name: db.table(name).all() for name in schema.entities}
    return templates.TemplateResponse(
        request,
        "network.html",
        {
            **_base_context(request=request),
            "graph": collect(schema, tables),
            "roles": {e.acts_as for e in schema.entities.values() if e.acts_as},
        },
    )

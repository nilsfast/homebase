import json
import re
from collections.abc import Callable

from fastapi import HTTPException, Request
from homebase.core.schema import EntityDef, FieldDef, FieldType, is_id, parse_text
from homebase.core.config import schema, db, templates
from homebase.core.markdown import render_markdown
from markupsafe import Markup


def _require_entity(entity_type: str) -> EntityDef:
    if entity_type not in schema.entities:
        raise HTTPException(404, f"Unknown entity: {entity_type}")
    return schema.get_entity(entity_type)


def _require_doc(entity_type: str, doc_id: int) -> dict:
    doc = db.table(entity_type).get(doc_id)
    if doc is None:
        raise HTTPException(404, "Not found")
    return doc


def _resolve_relation(
    target_entity: str, doc_id_or_link
) -> tuple[str, str | None, int | None]:
    """Return (display, entity_type, id) for a stored reference.

    entity_type and id are None when the record is gone or the reference is
    malformed: show `display` as plain text then, not as a link.
    """
    if target_entity == "*":
        link = str(doc_id_or_link)
        target_entity, _, id_text = link.removeprefix("homebase://").partition("/")
        if not link.startswith("homebase://") or target_entity not in schema.entities:
            return link, None, None
    else:
        id_text = str(doc_id_or_link)
    if not is_id(id_text):
        return str(doc_id_or_link), None, None
    doc_id = int(id_text)
    edef = schema.get_entity(target_entity)
    doc = db.table(target_entity).get(doc_id)
    if doc is None:
        return f"{edef.label} #{doc_id} (deleted)", None, None
    return str(doc.get(edef.display_field, f"#{doc_id}")), target_entity, doc_id


def page_href(kind: str, record_id: int) -> str | None:
    """URL of a record or document page. `kind` is an entity type or "document"."""
    if kind == "document" and kind not in schema.entities:
        return f"/document/{record_id}"
    return f"/inventory/{kind}/{record_id}"


# Turns (kind, id) into a link target, or None to show plain text.
Href = Callable[[str, int], str | None]


def resolve_reference(link: str, href: Href = page_href) -> tuple[str, str | None]:
    """(current name, URL or None) for homebase://<entity>/<id> or .../document/<id>."""
    kind, _, id_text = link.removeprefix("homebase://").partition("/")
    if kind == "document" and kind not in schema.entities and is_id(id_text):
        doc = db.docs.get(int(id_text))
        if doc is None:
            return f"Document #{id_text} (deleted)", None
        return doc["title"], href("document", int(id_text))
    display, entity_type, record_id = _resolve_relation("*", link)
    if entity_type is None or record_id is None:
        return display, None
    return display, href(entity_type, record_id)


def markdown_html(text: str, href: Href = page_href) -> Markup:
    return render_markdown(text, lambda link: resolve_reference(link, href))


templates.env.filters["markdown"] = markdown_html
templates.env.globals["resolve_reference"] = resolve_reference


def record_status(entity_type: str, item: dict) -> dict:
    """What the collector knows about a record. See server/sync.py for `_source`.

    managed: fields filled by the collector or a label, read-only for people
    missing_since: timestamp when the container disappeared, or None
    undocumented: collected, but nobody has described it yet
    """
    source = item.get("_source")
    if not source:
        return {"managed": set(), "missing_since": None, "undocumented": False}
    collector = schema.collectors.get(source["source"])
    docs = collector.documentation if collector else []
    return {
        "managed": {*source.get("fields", []), *source.get("label_fields", [])},
        "missing_since": source.get("missing_since"),
        "undocumented": bool(docs) and not any(item.get(f) for f in docs),
    }


UNTITLED = "Untitled"


DATES_AHEAD = 60  # days: what counts as "soon"


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else many or word + 's'}"


def ago(ts: float, now: float) -> str:
    seconds = now - ts  # negative (clock skew) also counts as "just now"
    if seconds < 60:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            break
    return f"{plural(int(seconds // size), unit)} ago"


def _name(entity_type: str, record: dict) -> str:
    field = schema.get_entity(entity_type).display_field
    return str(record.get(field) or f"#{record['id']}")


def _noun(entity_type: str, n: int) -> str:
    entity = schema.get_entity(entity_type)
    return plural(n, entity.label.lower(), entity.plural.lower())


def _row(entity_type: str, record: dict, **extra) -> dict:
    entity = schema.get_entity(entity_type)
    return {
        "entity": entity_type,
        "id": record["id"],
        "name": _name(entity_type, record),
        "href": f"/inventory/{entity_type}/{record['id']}",
        "icon": entity.icon,
        "color": entity.color_id,
        **extra,
    }


def record_entry(name: str, record: dict) -> dict:
    """A record as /api/links and /api/search list it."""
    edef = schema.get_entity(name)
    return {
        "link": f"homebase://{name}/{record['id']}",
        "name": str(record.get(edef.display_field) or f"#{record['id']}"),
        "kind": edef.label,
        "icon": edef.icon,
        "color": edef.color_id,
        "url": page_href(name, record["id"]),
        "junction": bool(edef.junction),
    }


def document_entry(doc: dict) -> dict:
    return {
        "link": f"homebase://document/{doc['id']}",
        "name": doc.get("title") or UNTITLED,
        "kind": "Document",
        "icon": "book-open",
        "color": 8,
        "url": f"/document/{doc['id']}",
        "junction": False,
    }


def documents_about(link: str) -> list[dict]:
    """Documents that belong to this record or mention it in their content."""
    pattern = re.compile(re.escape(link) + r"(?!\d)")
    return [
        d
        for d in db.docs.all()
        if pattern.search(json.dumps([d.get("related_entities"), d.get("content")]))
    ]


def _matches(value, wanted, fdef: FieldDef) -> bool:
    if isinstance(wanted, str):
        wanted = parse_text(fdef.type.value, wanted)
    if fdef.type == FieldType.BOOLEAN:
        return bool(value) == wanted  # never set counts as "no"
    if isinstance(value, list):
        wanted = wanted if isinstance(wanted, list) else [wanted]
        return all(w in value for w in wanted)
    return value is not None and value == wanted


def filter_records(
    entity_type: str, where: dict | None = None, q: str | None = None
) -> list[dict]:
    """Records matching every `where` field and the search text.

    The only filter implementation: list pages, the API, the CLI and live blocks
    in documents all go through here. `where` values may be text from a query
    string. Lists (tags, many-relations) match when they contain the value.
    Raises ValueError for a field the entity does not have.
    """
    entity = schema.get_entity(entity_type)
    where = where or {}
    if unknown := where.keys() - entity.fields.keys():
        raise ValueError(f"unknown field: {', '.join(sorted(unknown))}")
    needle = (q or "").lower()
    return [
        r
        for r in db.table(entity_type).all()
        if all(_matches(r.get(k), v, entity.fields[k]) for k, v in where.items())
        and (
            not needle
            or any(
                needle in str(r.get(f.name, "")).lower()
                for f in entity.searchable_fields
            )
        )
    ]


def _relation_options(entity_type: str) -> dict[str, list[dict]]:
    entity = schema.get_entity(entity_type)
    opts: dict[str, list[dict]] = {}
    for f in entity.relation_fields:
        assert f.target is not None
        if f.target == "*":
            all_opts: list[dict[str, str]] = []
            for entity_slug, target_edef in schema.entities.items():
                all_opts.extend(
                    {
                        "id": f"homebase://{entity_slug}/{r['id']}",
                        "display": f"{target_edef.label}: {r.get(target_edef.display_field, f'#{r["id"]}')}",
                    }
                    for r in db.table(entity_slug).all()
                )
            opts["*"] = all_opts
        elif f.target not in opts:
            target_edef = schema.get_entity(f.target)
            opts[f.target] = [
                {
                    "id": r["id"],
                    "display": r.get(target_edef.display_field, f"#{r['id']}"),
                }
                for r in db.table(f.target).all()
            ]
    return opts


def _base_context(
    active_entity: str | None = None, request: Request | None = None
) -> dict:
    is_htmx = request is not None and request.headers.get("HX-Request") == "true"
    return {
        "entities": schema.entities,
        "counts": db.counts(schema.entities),
        "active_entity": active_entity,
        "schema_entities": schema.entities,
        "sidebar_entities": {
            name: edef for name, edef in schema.entities.items() if not edef.junction
        },
        "resolve_relation": _resolve_relation,
        "record_status": record_status,
        "base_template": "_shell.html" if is_htmx else "base.html",
    }


def _fields_json(entity_type: str) -> str:
    entity = schema.get_entity(entity_type)
    return json.dumps({fname: fdef.to_dict() for fname, fdef in entity.fields.items()})

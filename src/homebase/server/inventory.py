import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from homebase.core.config import db, schema, templates
from homebase.core.schema import (
    Assessment,
    EntityDef,
    FieldDef,
    FieldType,
    ValidationError,
    is_id,
    parse_text,
)
from homebase.server.assessments import (
    answers,
    assessed_on,
    name_it,
    neighbours,
    question_sections,
    split_related,
)
from homebase.server.blocks import long_date
from homebase.server.doctext import to_command
from homebase.server.helpers import (
    _base_context,
    _fields_json,
    _relation_options,
    _require_doc,
    _require_entity,
    _resolve_relation,
    document_entry,
    documents_about,
    filter_records,
    page_href,
    record_entry,
    record_status,
)


router = APIRouter()


MANAGED_ERROR = "filled in automatically; change it where the service is deployed"

templates.env.filters["readable_time"] = lambda ts: datetime.fromtimestamp(ts).strftime(
    "%d %B %Y, %H:%M"
)


def _age(ts: float) -> str:
    """How long ago, so that old collected data shows it."""
    days = int((time.time() - ts) // 86400)
    return "today" if days < 1 else "1 day ago" if days == 1 else f"{days} days ago"


templates.env.filters["age"] = _age
templates.env.filters["pretty_json"] = lambda value: json.dumps(
    value, indent=2, ensure_ascii=False
)


def _refs(value) -> list:
    """A stored relation value (one, many or none) as a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _referencing(rel: dict, entity_type: str, doc_id: int) -> list[dict]:
    """Records that point at this one through the reverse relation `rel`."""
    wanted = f"homebase://{entity_type}/{doc_id}" if rel["wildcard"] else str(doc_id)
    return db.table(rel["entity"]).search(
        lambda d: wanted in [str(v) for v in _refs(d.get(rel["field"]))]
    )


def related_records(entity_type: str, doc_id: int) -> list[tuple[dict, list[dict]]]:
    """The reverse relations of a record, with a heading, and who points at it."""
    reverse_rels = schema.get_reverse_relations_for(entity_type)
    typed = [rel["entity"] for rel in reverse_rels if not rel["wildcard"]]
    related = []
    for rel in reverse_rels:
        found = _referencing(rel, entity_type, doc_id)
        # Any record type may point here: only show the links that exist.
        if rel["wildcard"] and not found:
            continue
        other = schema.get_entity(rel["entity"])
        heading = rel["related_name"] or other.plural
        if not rel["related_name"] and (
            rel["wildcard"] or typed.count(rel["entity"]) > 1
        ):
            heading += f": {other.fields[rel['field']].label} this"
        related.append(({**rel, "heading": heading}, found))
    return related


def _delete_warning(entity_type: str, doc_id: int) -> str:
    """Text telling how much links to a record, shown beside Delete."""
    records = {
        (rel["entity"], r["id"])
        for rel in schema.get_reverse_relations_for(entity_type)
        for r in _referencing(rel, entity_type, doc_id)
    }
    docs = documents_about(f"homebase://{entity_type}/{doc_id}")
    parts = [
        f"{len(found)} {word}{'' if len(found) == 1 else 's'}"
        for found, word in ((records, "record"), (docs, "document"))
        if found
    ]
    return f" Linked from {' and '.join(parts)}." if parts else ""


templates.env.globals["delete_warning"] = _delete_warning


def _client_data(body: dict) -> dict:
    """Drop keys only the server may set: the id and collector data (`_...`)."""
    return {k: v for k, v in body.items() if k != "id" and not k.startswith("_")}


def _check_links(entity: EntityDef, data: dict, stored: dict) -> None:
    """Refuse a new link to a record that does not exist, and a successor that is
    the record itself or one of its predecessors.

    Links that were there before may stay: their record can have been deleted.
    """
    errors = {}
    for f in entity.relation_fields:
        known = {str(v) for v in _refs(stored.get(f.name))}
        for ref in _refs(data.get(f.name)):
            if str(ref) in known:
                continue
            kind = _resolve_relation(f.target or "*", ref)[1]
            if kind is None:
                errors[f.name] = f"there is no record “{ref}”"
            elif (
                entity.assessment
                and f.name == Assessment.SUBJECT
                and not schema.can_be_assessed(kind)
            ):
                errors[f.name] = "junctions and assessments cannot be assessed"
            elif f is entity.successor and "id" in stored:
                step, seen = ref, set()
                while step is not None and step not in seen:
                    if step == stored["id"]:
                        errors[f.name] = (
                            "a record cannot succeed itself"
                            if ref == step
                            else "this is already a predecessor of the record"
                        )
                        break
                    seen.add(step)
                    step = (db.table(entity.name).get(step) or {}).get(f.name)
    if errors:
        raise HTTPException(422, detail=errors)


PAGE_SIZE = 50


SEARCH_PER_KIND = 5
SEARCH_DOCUMENTS = 10


def _snippet(text: str, needle: str) -> str:
    """The found text with a little around it, on one line."""
    text = " ".join(text.split())
    at = max(text.lower().find(needle), 0)
    start, end = max(at - 20, 0), at + len(needle) + 40
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _where_found(entity: EntityDef, record: dict, needle: str) -> str:
    """ "IP Address: 192.168.1.20", or "" when the name itself matched."""
    if needle in str(record.get(entity.display_field, "")).lower():
        return ""
    for f in entity.searchable_fields:
        value = record.get(f.name)
        values = value if isinstance(value, list) else [value]
        for v in values:
            if v is not None and needle in str(v).lower():
                return f"{f.label}: {_snippet(str(v), needle)}"
    return ""


def _document_match(doc: dict, needle: str) -> str | None:
    """Where the text is in a document; None if it is not."""
    if needle in str(doc.get("title") or "").lower():
        return ""
    texts = [("Description", doc.get("description"))]
    for item in doc.get("content") or []:
        if item.get("type") in ("text", "markdown"):
            texts.append(("Text", item.get("text") or item.get("content")))
    for label, text in texts:
        # Links read as their text, not as their address.
        flat = " ".join(
            re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(text or "")).split()
        )
        if needle in flat.lower():
            return f"{label}: {_snippet(flat, needle)}"
    return None


def _search(q: str):
    """Records by kind, and documents, that contain the text: the one search."""
    needle = q.lower()
    records = []
    documents = []
    if needle:
        for entity_type, entity in schema.entities.items():
            if found := filter_records(entity_type, q=q):
                # Names that match come before matches in other fields.
                found.sort(key=lambda r: _where_found(entity, r, needle) != "")
                records.append((entity, found))
        for doc in db.docs.all():
            if (match := _document_match(doc, needle)) is not None:
                documents.append((doc, match))
    return records, documents


@router.get("/search", response_class=HTMLResponse)
def html_search(request: Request, q: str = ""):
    q = q.strip()
    records, documents = _search(q)
    return templates.TemplateResponse(
        request,
        "search_results.html",
        {
            **_base_context(request=request),
            "q": q,
            "results": [
                (
                    entity,
                    [
                        (r, _where_found(entity, r, q.lower()))
                        for r in found[:SEARCH_PER_KIND]
                    ],
                    len(found),
                )
                for entity, found in records
            ],
            "documents": documents,
        },
    )


@router.get("/api/search")
def api_search(q: str = ""):
    """Like /api/links, only what contains `q`, with `match` saying where."""
    q = q.strip()
    needle = q.lower()
    records, documents = _search(q)
    return [
        record_entry(entity.name, record)
        | {"match": _where_found(entity, record, needle)}
        for entity, found in records
        for record in found[:SEARCH_PER_KIND]
    ] + [
        document_entry(doc) | {"match": match}
        for doc, match in documents[:SEARCH_DOCUMENTS]
    ]


@router.get("/api/inventory/{entity_type}")
def api_list_entities(
    request: Request,
    entity_type: str,
    q: str | None = None,
    limit: int = Query(20, ge=1),
    offset: int = Query(0, ge=0),
):
    entity = _require_entity(entity_type)
    params = {
        k: v
        for k, v in request.query_params.items()
        if k not in ("q", "limit", "offset")
    }
    if unknown := params.keys() - entity.fields.keys():
        raise HTTPException(422, detail={k: "unknown field" for k in unknown})
    where = {k: v for k, v in params.items() if v}
    results = filter_records(entity_type, where, q)

    return {"items": results[offset : offset + limit], "total": len(results)}


@router.get("/api/inventory/{entity_type}/{doc_id}")
def api_get_entity(entity_type: str, doc_id: int):
    _require_entity(entity_type)
    return _require_doc(entity_type, doc_id)


@router.post("/api/inventory/{entity_type}", status_code=201)
def api_create_entity(entity_type: str, body: dict):
    entity = _require_entity(entity_type)
    data = _client_data(body)
    if entity.assessment and data.get(Assessment.DATE) in (None, ""):
        data[Assessment.DATE] = date.today().isoformat()
    try:
        cleaned = schema.validate(entity_type, data)
    except ValidationError as e:
        raise HTTPException(422, detail=e.errors)

    cleaned["_created"] = cleaned["_updated"] = time.time()
    with db.lock:
        _check_links(entity, cleaned, {})
        if entity.assessment:
            name_it(entity, cleaned, {})
        doc_id = db.table(entity_type).create(cleaned)
    return {"id": doc_id}


@router.put("/api/inventory/{entity_type}/{doc_id}")
def api_update_entity(entity_type: str, doc_id: int, body: dict):
    entity = _require_entity(entity_type)
    data = _client_data(body)
    with db.lock:
        stored = _require_doc(entity_type, doc_id)
        errors = {}
        for name in record_status(entity_type, stored)["managed"] & data.keys():
            old, new = (
                None if v in ("", []) else v for v in (stored.get(name), data[name])
            )
            fdef = entity.fields.get(name)
            if fdef and fdef.is_relation:
                old, new = str(old), str(new)
            if old == new:
                del data[name]
            else:
                errors[name] = MANAGED_ERROR
        if errors:
            raise HTTPException(422, detail=errors)

        try:
            cleaned = schema.validate(entity_type, data, partial=True)
        except ValidationError as e:
            raise HTTPException(422, detail=e.errors)
        _check_links(entity, cleaned, stored)
        if entity.assessment:
            name_it(entity, cleaned, stored)

        cleaned["_updated"] = time.time()
        db.table(entity_type).update(doc_id, cleaned)
    return {"id": doc_id}


@router.delete("/api/inventory/{entity_type}/{doc_id}")
def api_delete_entity(entity_type: str, doc_id: int):
    _require_entity(entity_type)
    _require_doc(entity_type, doc_id)
    db.table(entity_type).delete(doc_id)
    return {"deleted": doc_id}


def _source_key(source: dict | None) -> tuple | None:
    return (source["source"], source["host"], source["key"]) if source else None


@router.post("/api/inventory/{entity_type}/{doc_id}/restore")
def api_restore_entity(entity_type: str, doc_id: int):
    _require_entity(entity_type)
    with db.lock:
        # A sync may have created it again meanwhile. Two records must not claim
        # the same thing, so this one comes back as a person's own record.
        source = next(
            (
                r["record"].get("_source")
                for r in db.deleted()
                if (r["table"], r["id"]) == (entity_type, doc_id)
            ),
            None,
        )
        key = _source_key(source)
        taken = key and any(
            _source_key(r.get("_source")) == key for r in db.table(entity_type).all()
        )
        if not db.table(entity_type).restore(doc_id, ("_source",) if taken else ()):
            raise HTTPException(404, "There is nothing to restore")
    return {"id": doc_id}


@router.get("/api/inventory/{entity_type}/{doc_id}/related/{target_type}")
def api_get_related(entity_type: str, doc_id: int, target_type: str):
    """Records of `target_type` linked to this one, in either direction."""
    entity_def = _require_entity(entity_type)
    _require_entity(target_type)
    source_doc = _require_doc(entity_type, doc_id)

    forward = [f for f in entity_def.relation_fields if f.target in (target_type, "*")]
    reverse = [
        rel
        for rel in schema.get_reverse_relations_for(entity_type)
        if rel["entity"] == target_type
    ]
    if not forward and not reverse:
        raise HTTPException(400, f"No relation between {entity_type} and {target_type}")

    found: dict[int, dict] = {}
    for f in forward:
        assert f.target is not None
        for ref in _refs(source_doc.get(f.name)):
            _, kind, ref_id = _resolve_relation(f.target, ref)
            if kind == target_type and ref_id is not None:
                found[ref_id] = _require_doc(kind, ref_id)
    for rel in reverse:
        for doc in _referencing(rel, entity_type, doc_id):
            found[doc["id"]] = doc
    return {"items": list(found.values())}


def _shown(fdef: FieldDef, raw: str) -> str:
    """A filter value from the address bar, as people read it."""
    value = parse_text(fdef.type.value, raw, many=fdef.many)
    if fdef.type == FieldType.BOOLEAN and isinstance(value, bool):
        return "Yes" if value else "No"
    if fdef.is_relation:
        refs = [_resolve_relation(fdef.target or "*", v)[0] for v in _refs(value)]
        return ", ".join(map(str, refs))
    return raw


def _natural(text: str) -> list:
    """So that "host9" comes before "host10", and IP addresses sort by number."""
    parts = re.split(r"(\d+)", text.casefold())
    # Numbers are compared as (length, digits): no limit on how long they are.
    return [
        (len(p.lstrip("0")), p.lstrip("0")) if i % 2 else p for i, p in enumerate(parts)
    ]


def _sort_key(fdef: FieldDef, value) -> tuple | None:
    """What a column is sorted by; None for empty. Stored types may be mixed."""
    if value is None or value == "" or value == [] or value == {}:
        return None
    if fdef.is_relation:
        value = [_resolve_relation(fdef.target or "*", v)[0] for v in _refs(value)]
    if isinstance(value, list):
        value = ", ".join(map(str, value))
    if fdef.type == FieldType.NUMBER and isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            pass
    if fdef.type == FieldType.ENUM:  # as in the schema, then what is not in it
        known = value in fdef.options
        return (0, fdef.options.index(value)) if known else (1, _natural(str(value)))
    if isinstance(value, (int, float)):
        return None if value != value else (0, value)  # NaN counts as empty
    return (1, _natural(str(value)))


def _sorted(records: list[dict], fdef: FieldDef, descending: bool) -> list[dict]:
    """Sorted by one field; empty values come last in both directions."""
    keyed = [(_sort_key(fdef, r.get(fdef.name)), r) for r in records]
    filled = sorted(
        ((k, r) for k, r in keyed if k is not None),
        key=lambda pair: pair[0],
        reverse=descending,
    )
    return [r for _, r in filled] + [r for k, r in keyed if k is None]


@dataclass
class _Address:
    """What the address of a list says: what is filtered and how it is shown."""

    entity: str
    active: dict[str, str]  # q, filters, _undocumented
    view: dict[str, str]  # _sort, _show

    @classmethod
    def of(cls, entity: str, active: dict, view: dict) -> "_Address":
        """Leaves out what is empty."""
        active, view = ({k: v for k, v in d.items() if v} for d in (active, view))
        return cls(entity, active, view)

    def query(self, drop: str = "") -> dict[str, str]:
        return {k: v for k, v in (self.active | self.view).items() if k != drop}

    def url(self, query: dict | None = None, drop: str = "", **more) -> str:
        """This list, or `query`, without `drop` and with `more`."""
        text = urlencode((self.query(drop) if query is None else query) | more)
        return f"/inventory/{self.entity}" + (f"?{text}" if text else "")

    def pages(self, offset: int, total: int) -> dict[str, str | None]:
        def page(start: int) -> str:
            return self.url(self.query() | ({"offset": start} if start else {}))

        more = offset + PAGE_SIZE < total
        return {
            "prev_url": page(max(offset - PAGE_SIZE, 0)) if offset else None,
            "next_url": page(offset + PAGE_SIZE) if more else None,
        }

    def heading(self, column: str) -> tuple[str, str | None]:
        """(link, aria-sort): a click goes ascending, descending, unsorted."""
        sort = self.view.get("_sort")
        if sort == column:
            return self.url(drop="_sort", _sort=f"-{column}"), "ascending"
        if sort == f"-{column}":
            return self.url(drop="_sort"), "descending"
        return self.url(drop="_sort", _sort=column), None


def _listed(
    entity: EntityDef, where: dict, q: str, undocumented: bool, sort: str
) -> list[dict]:
    records = filter_records(entity.name, where, q)
    if undocumented:
        records = [r for r in records if record_status(entity.name, r)["undocumented"]]
    if not sort:
        return records
    return _sorted(records, entity.fields[sort.removeprefix("-")], sort.startswith("-"))


def _columns(entity: EntityDef, chosen: list[str]) -> list[str]:
    columns = chosen or [c for c in entity.list_columns if c in entity.fields]
    name = entity.display_field
    if name in entity.fields and name not in columns:
        columns = [name, *columns]  # the name is the link to the record
    return columns


def _page_start(raw: str, total: int) -> int:
    offset = int(raw) if raw.isdecimal() else 0
    if offset >= total:  # e.g. an old bookmark after records were deleted
        offset = max(total - 1, 0) // PAGE_SIZE * PAGE_SIZE
    return offset


def _live_table(entity: EntityDef, where: dict, columns: list[str]) -> str | None:
    line = to_command(
        {"type": "query", "entity": entity.name, "where": where, "columns": columns}
    )
    # An impossible value has no command, only the {{json}} fallback.
    return None if line.startswith("{{json") else line


def _choices(entity: EntityDef, where: dict, address: _Address) -> list[tuple]:
    """Plain links for choosing a filter without JavaScript."""
    found = []
    for f in entity.fields.values():
        if f.type not in (FieldType.ENUM, FieldType.BOOLEAN) or f.name in where:
            continue
        if f.type == FieldType.BOOLEAN:
            options = [("true", "Yes"), ("false", "No")]
        else:
            options = [(o, o) for o in f.options or []]
        for value, label in options:
            url = address.url(address.query() | {f.name: value})
            found.append((f, value, label, url))
    return found


@router.get("/inventory/{entity_type}", response_class=HTMLResponse)
def html_list(request: Request, entity_type: str):
    entity = _require_entity(entity_type)

    if entity.junction:
        return HTMLResponse(
            f"<html><body><h1>{entity.name} is a junction entity and cannot be listed directly.</h1></body></html>"
        )

    params = request.query_params
    q = params.get("q", "")
    # These names belong to the page itself, not to a field of the same name.
    where = {
        name: params[name]
        for name in entity.fields
        if name not in ("q", "offset") and params.get(name)
    }

    collected = any(c.entity == entity_type for c in schema.collectors.values())
    # Leading underscore: cannot clash with a schema field of the same name.
    undocumented = collected and params.get("_undocumented") == "1"
    # Unknown names are ignored: an old link still shows the list.
    sort = params.get("_sort", "")
    if sort.removeprefix("-") not in entity.fields:
        sort = ""
    records = _listed(entity, where, q, undocumented, sort)
    chosen = [
        c
        for c in dict.fromkeys(params.get("_show", "").split(","))
        if c in entity.fields
    ]
    columns = _columns(entity, chosen)

    total = len(records)
    offset = _page_start(params.get("offset", ""), total)

    address = _Address.of(
        entity_type,
        {"q": q, **where, "_undocumented": "1" if undocumented else ""},
        {
            "_sort": sort,
            "_show": ",".join(columns) if chosen else "",
        },
    )

    return templates.TemplateResponse(
        request,
        "entity_list.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "items": records[offset : offset + PAGE_SIZE],
            "columns": columns,
            "headings": {c: address.heading(c) for c in columns},
            "total": total,
            "offset": offset,
            **address.pages(offset, total),
            "list_q": q,
            "where": where,
            # Kept by the search form while typing
            "hidden": address.query(drop="q"),
            "active": [
                (
                    entity.fields[field],
                    _shown(entity.fields[field], value),
                    address.url(drop=field),
                )
                for field, value in where.items()
            ],
            "filtering": bool(address.active),
            "all_url": address.url(address.view),
            "choices": _choices(entity, where, address),
            "collected": collected,
            "undocumented": undocumented,
            "undocumented_url": address.url(drop="_undocumented")
            if undocumented
            else address.url(_undocumented="1"),
            # A table in a document cannot search, so no line while the list does.
            "live_table": None
            if q or undocumented
            else _live_table(entity, where, columns if chosen else []),
            "day": lambda ts: date.fromtimestamp(ts).isoformat(),
        },
    )


@router.get("/inventory/{entity_type}/new", response_class=HTMLResponse)
def html_new(request: Request, entity_type: str):
    """Only what a new record needs: its name, required fields and prefilled ones."""
    entity = _require_entity(entity_type)
    prefill = {
        name: request.query_params[name]
        for name in entity.fields
        if name in request.query_params
    }
    form_fields = [
        f
        for f in entity.fields.values()
        if f.name == entity.display_field
        or f.name in prefill
        or (f.required and f.default is None)
        or (entity.junction and f.is_relation)  # what it connects
    ]
    options = _relation_options(entity_type)
    questionnaire = {}
    if entity.assessment:  # everything it asks, on a page of its own
        source = request.query_params.get("_from", "")
        previous = db.table(entity_type).get(int(source)) if is_id(source) else None
        sections = question_sections(entity)
        if previous and previous.get(Assessment.SUBJECT) is not None:
            prefill.setdefault(Assessment.SUBJECT, previous[Assessment.SUBJECT])
        prefill = (
            {f.name: f.default for _, s in sections for f in s if f.default is not None}
            | (answers(entity, previous) if previous else {})
            | {Assessment.DATE: date.today().isoformat()}
            | prefill
        )
        if entity.assessment.of == "*":
            options[f"@{Assessment.SUBJECT}"] = [
                o for o in options["*"] if schema.can_be_assessed(o["id"].split("/")[2])
            ]
        _, kind, number = _resolve_relation(
            entity.assessment.of, prefill.get(Assessment.SUBJECT)
        )
        when = previous and assessed_on(previous)
        questionnaire = {
            "sections": sections,
            "taken_from": previous and (long_date(when) if when else "an earlier one"),
            "back": page_href(kind, number) if kind and number else None,
        }
    return templates.TemplateResponse(
        request,
        "entity_form.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "item": prefill,
            "form_fields": form_fields,
            "relation_options": options,
            "fields_json": _fields_json(entity_type),
            **questionnaire,
        },
    )


@router.get("/inventory/{entity_type}/{doc_id}", response_class=HTMLResponse)
def html_detail(request: Request, entity_type: str, doc_id: int):
    entity = _require_entity(entity_type)
    item = _require_doc(entity_type, doc_id)

    related, histories = split_related(
        entity_type, doc_id, related_records(entity_type, doc_id)
    )

    return templates.TemplateResponse(
        request,
        "entity_detail.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "item": item,
            "related": related,
            "histories": histories,
            "about": neighbours(entity, item) if entity.assessment else None,
            "long_date": long_date,
            "docs": documents_about(f"homebase://{entity_type}/{doc_id}"),
        },
    )


@router.get("/inventory/{entity_type}/{doc_id}/edit")
def old_edit_page(entity_type: str, doc_id: int):
    """The record page is the editor now."""
    return RedirectResponse(page_href(entity_type, doc_id) or "/", 301)

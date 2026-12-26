import json
import time
from datetime import date, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from homebase.core.config import db, schema, templates
from homebase.core.schema import ValidationError
from homebase.server.helpers import (
    _base_context,
    _fields_json,
    _relation_options,
    _require_doc,
    _require_entity,
    _resolve_relation,
    documents_about,
    filter_records,
    record_status,
)


router = APIRouter()


FIELD_DETAIL_WIDTHS = {
    "string": 40,
    "number": 30,
    "boolean": 20,
    "date": 30,
    "datetime": 40,
    "url": 40,
    "email": 40,
    "enum": 30,
    "tags": 40,
    "markdown": 100,
    "relation": 100,
    "json": 100,
    "list": 100,
}

MANAGED_ERROR = "filled in automatically; change it where the service is deployed"

templates.env.filters["readable_time"] = lambda ts: datetime.fromtimestamp(ts).strftime(
    "%d %B %Y, %H:%M"
)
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


def _delete_warning(entity_type: str, doc_id: int) -> str:
    """Text telling how much links to a record, for the delete confirmation."""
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


PAGE_SIZE = 50


@router.get("/search", response_class=HTMLResponse)
def html_search(request: Request, q: str = ""):
    q = q.strip()
    needle = q.lower()
    results = []
    documents = []
    if needle:
        for entity_type, entity in schema.entities.items():
            if items := filter_records(entity_type, q=q):
                results.append((entity, items[:5], len(items)))
        for doc in db.docs.all():
            texts = [doc.get("title"), doc.get("description")]
            for item in doc.get("content", []):
                if item.get("type") in ("text", "markdown"):
                    texts += [item.get("text"), item.get("content")]
            if any(needle in str(t).lower() for t in texts if t):
                documents.append(doc)

    return templates.TemplateResponse(
        request,
        "search_results.html",
        {
            **_base_context(request=request),
            "q": q,
            "results": results,
            "documents": documents,
        },
    )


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
    _require_entity(entity_type)
    try:
        cleaned = schema.validate(entity_type, _client_data(body))
    except ValidationError as e:
        raise HTTPException(422, detail=e.errors)

    cleaned["_created"] = cleaned["_updated"] = time.time()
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

        cleaned["_updated"] = time.time()
        db.table(entity_type).update(doc_id, cleaned)
    return {"id": doc_id}


@router.delete("/api/inventory/{entity_type}/{doc_id}")
def api_delete_entity(entity_type: str, doc_id: int):
    _require_entity(entity_type)
    _require_doc(entity_type, doc_id)
    db.table(entity_type).delete(doc_id)
    return {"deleted": doc_id}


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


@router.get("/inventory/{entity_type}", response_class=HTMLResponse)
def html_list(request: Request, entity_type: str):
    entity = _require_entity(entity_type)

    if entity.junction:
        return HTMLResponse(
            f"<html><body><h1>{entity.name} is a junction entity and cannot be listed directly.</h1></body></html>"
        )

    params = request.query_params
    q = params.get("q", "")
    filter_fields = [
        f for f in entity.fields.values() if f.type.value in ("enum", "boolean")
    ]
    where = {f.name: params[f.name] for f in filter_fields if params.get(f.name)}
    records = filter_records(entity_type, where, q)

    collected = any(c.entity == entity_type for c in schema.collectors.values())
    # Leading underscore: cannot clash with a schema field of the same name.
    undocumented = collected and params.get("_undocumented") == "1"
    if undocumented:
        records = [r for r in records if record_status(entity_type, r)["undocumented"]]

    total = len(records)
    raw_offset = params.get("offset", "")
    offset = int(raw_offset) if raw_offset.isdecimal() else 0
    if offset >= total:  # e.g. an old bookmark after records were deleted
        offset = max(total - 1, 0) // PAGE_SIZE * PAGE_SIZE

    active = {**({"q": q} if q else {}), **where}
    if undocumented:
        active["_undocumented"] = "1"

    def page_url(start: int) -> str:
        query = urlencode({**active, **({"offset": start} if start else {})})
        return f"/inventory/{entity_type}" + (f"?{query}" if query else "")

    return templates.TemplateResponse(
        request,
        "entity_list.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "items": records[offset : offset + PAGE_SIZE],
            "total": total,
            "offset": offset,
            "prev_url": page_url(max(offset - PAGE_SIZE, 0)) if offset else None,
            "next_url": page_url(offset + PAGE_SIZE)
            if offset + PAGE_SIZE < total
            else None,
            "list_q": q,
            "filter_fields": filter_fields,
            "selected": active,
            "collected": collected,
            "day": lambda ts: date.fromtimestamp(ts).isoformat(),
        },
    )


@router.get("/inventory/{entity_type}/new", response_class=HTMLResponse)
def html_new(request: Request, entity_type: str):
    entity = _require_entity(entity_type)

    prefill = {}
    for field_name in entity.fields:
        if field_name in request.query_params:
            prefill[field_name] = request.query_params[field_name]

    return templates.TemplateResponse(
        request,
        "entity_form.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "item": prefill if prefill else None,
            "edit_mode": False,
            "relation_options": _relation_options(entity_type),
            "fields_json": _fields_json(entity_type),
        },
    )


@router.get("/inventory/{entity_type}/{doc_id}", response_class=HTMLResponse)
def html_detail(request: Request, entity_type: str, doc_id: int):
    entity = _require_entity(entity_type)
    item = _require_doc(entity_type, doc_id)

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

    return templates.TemplateResponse(
        request,
        "entity_detail.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "field_width": FIELD_DETAIL_WIDTHS,
            "item": item,
            "related": related,
            "active_tab": "details",
        },
    )


@router.get("/inventory/{entity_type}/{doc_id}/edit", response_class=HTMLResponse)
def html_edit(request: Request, entity_type: str, doc_id: int):
    entity = _require_entity(entity_type)
    item = _require_doc(entity_type, doc_id)

    return templates.TemplateResponse(
        request,
        "entity_form.html",
        {
            **_base_context(entity_type, request),
            "entity": entity,
            "item": item,
            "edit_mode": True,
            "relation_options": _relation_options(entity_type),
            "fields_json": _fields_json(entity_type),
        },
    )

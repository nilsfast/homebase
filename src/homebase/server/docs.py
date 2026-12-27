"""Documents: the pages, and the JSON API the editor saves through."""

import hashlib
import json
import re
import time
from datetime import date

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from homebase.core.config import db, schema, templates
from homebase.server.blocks import render_block, render_blocks
from homebase.server.doctext import parse_command, to_command, to_items, to_text
from homebase.server.helpers import (
    UNTITLED,
    _base_context,
    document_entry,
    page_href,
    record_entry,
    resolve_reference,
)

router = APIRouter()

# Sidebar count and pinned documents, in every page that extends base.html
templates.env.globals["all_documents"] = db.docs.all


def _get_doc(id: int) -> dict:
    doc = db.docs.get(id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


def _version(doc: dict) -> str:
    """Changes whenever something the editor shows was changed elsewhere."""
    shown = [
        doc.get(k) for k in ("title", "description", "content", "related_entities")
    ]
    return hashlib.sha1(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:12]


def _for_editor(doc: dict) -> dict:
    return {
        "id": doc["id"],
        "title": doc.get("title") or UNTITLED,
        "description": doc.get("description") or "",
        "markdown": to_text(doc.get("content") or []),
        "related": doc.get("related_entities") or [],
        "version": _version(doc),
    }


def _excerpt(doc: dict) -> str:
    """The description, else the first line of the text without Markdown marks."""
    if description := str(doc.get("description") or "").strip():
        return description
    for item in doc.get("content") or []:
        if item.get("type") not in ("text", "markdown"):
            continue
        for line in str(item.get("text") or item.get("content") or "").splitlines():
            line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
            line = re.sub(
                r"^\s*(?:[#>]+|[-*+]|\d+[.)])\s+|\[[ xX!\w]*\]|[*_`~|]+|^>", "", line
            )
            if re.search(r"\w", line):
                return " ".join(line.split())[:200]
    return ""


def _chip(link: str) -> tuple:
    """Arguments of the link_chip macro for one homebase:// link."""
    name, url = resolve_reference(link)
    kind = link.removeprefix("homebase://").partition("/")[0]
    if entity := schema.entities.get(kind):
        return url, name, entity.icon, entity.color_id
    return url, name, "book-open", 8


# --- Pages ---


@router.get("/inventory/{entity_type}/{doc_id}/docs")
def old_docs_page(entity_type: str, doc_id: int):
    """The record page lists its documents now."""
    return RedirectResponse(page_href(entity_type, doc_id) or "/", 301)


@router.get("/document/", response_class=HTMLResponse)
def html_get_docs(request: Request):
    docs = db.docs.all()
    return templates.TemplateResponse(
        request,
        "docs_list.html",
        {
            **_base_context(request=request),
            "docs": [
                (d, _excerpt(d), [_chip(x) for x in d.get("related_entities") or []])
                for d in docs
            ],
            "has_handbook": any(d.get("handbook") is True for d in docs),
        },
    )


@router.get("/document/sidebar", response_class=HTMLResponse)
def html_sidebar_documents(request: Request):
    return templates.TemplateResponse(request, "parts/sidebar_documents.html")


@router.get("/document/new", response_class=HTMLResponse)
def html_new_doc(request: Request, related: list[str] = Query([])):
    """An empty page. The document is created when something is typed."""
    doc = {"title": UNTITLED, "related_entities": related}
    return templates.TemplateResponse(
        request,
        "document.html",
        {**_base_context(request=request), "doc": doc, "blocks": []},
    )


@router.get("/document/{id}", response_class=HTMLResponse)
def html_doc(request: Request, id: int):
    doc = _get_doc(id)
    return templates.TemplateResponse(
        request,
        "document.html",
        {**_base_context(request=request), "doc": doc, "blocks": render_blocks(doc)},
    )


@router.get("/document/{id}/edit")
def old_edit_page(id: int):
    return RedirectResponse(f"/document/{id}", 301)


# --- API ---


@router.post("/api/document")
def api_create_doc(
    title: str = Form(""),
    description: str = Form(""),
    markdown: str = Form(""),
    related_entities: list[str] = Form([]),
):
    created_id = db.docs.create(
        {
            "title": title.strip() or UNTITLED,
            "description": description,
            "content": to_items(markdown),
            "related_entities": related_entities,
            "_created": time.time(),
        }
    )
    return _for_editor(_get_doc(created_id))


@router.get("/api/document/{id}")
def api_get_doc(id: int):
    return _for_editor(_get_doc(id))


@router.put("/api/document/{id}")
def api_update_doc(id: int, body: dict):
    """Saves the given parts; others stay. `version` is what the editor started from.

    409 with the current document if it was changed elsewhere in the meantime.
    """
    changes: dict = {}
    for key in ("title", "description", "markdown"):
        if key in body and not isinstance(body[key], str):
            raise HTTPException(422, f"{key} must be text")
    if "title" in body:
        changes["title"] = body["title"].strip() or UNTITLED
    if "description" in body:
        changes["description"] = body["description"].strip()
    if "pinned" in body:
        if not isinstance(body["pinned"], bool):
            raise HTTPException(422, "pinned must be true or false")
        changes["pinned"] = body["pinned"] or None
    if "last_reviewed" in body:
        try:
            when = body["last_reviewed"]
            changes["last_reviewed"] = when and date.fromisoformat(when).isoformat()
        except (TypeError, ValueError) as error:
            raise HTTPException(422, "last_reviewed must be YYYY-MM-DD") from error
    if "related" in body:
        related = body["related"]
        if not isinstance(related, list) or not all(
            isinstance(r, str) and r.startswith("homebase://") for r in related
        ):
            raise HTTPException(422, "related must be a list of homebase:// links")
        changes["related_entities"] = list(dict.fromkeys(related))
    with db.lock:
        doc = _get_doc(id)
        if body.get("version") not in (None, _version(doc)):
            return JSONResponse(_for_editor(doc), 409)
        # An unchanged text keeps its items exactly as they are stored.
        if body.get("markdown", (old := to_text(doc.get("content") or []))) != old:
            changes["content"] = to_items(body["markdown"])
        if changes:
            db.docs.update(id, changes)
        return {"id": id, "version": _version(_get_doc(id))}


@router.delete("/api/document/{id}")
def api_delete_doc(id: int):
    with db.lock:
        _get_doc(id)
        db.docs.delete(id)
    return {"success": True}


@router.post("/api/document/{id}/restore")
def api_restore_doc(id: int):
    with db.lock:
        # Only one handbook: a restored one gives way to its successor.
        taken = any(d.get("handbook") for d in db.docs.all())
        if not db.docs.restore(id, without=["handbook"] if taken else []):
            raise HTTPException(404, "There is nothing to restore")
    return {"id": id}


@router.get("/api/block")
def api_block(line: str = "", item: str = ""):
    """A live table or value for the editor, from its command line or its item."""
    try:
        if item:
            line = to_command(json.loads(item))
        parsed = parse_command(line)
        if parsed is None:
            raise ValueError("This is not a command.")
    except (ValueError, AttributeError) as error:
        raise HTTPException(422, str(error)) from error
    return {"line": line, "item": parsed, "html": render_block(parsed)}


@router.get("/api/links")
def api_links():
    """Everything a document can link to, for the pickers and the command palette."""
    # ponytail: sends all names at once and the browser filters them. Fine for a
    # few thousand records; search on the server beyond that.
    links = [
        record_entry(name, record)
        for name in schema.entities
        for record in db.table(name).all()
    ]
    return links + [document_entry(doc) for doc in db.docs.all()]

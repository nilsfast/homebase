"""The handbook: one document marked as the starting point for everyone else.

The /handbook pages are written for someone without technical knowledge: no edit
controls (apart from one link for the owner), no JavaScript, no jargon.
"""

import re
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from markupsafe import Markup

from homebase.core.config import db, schema, templates
from homebase.core.schema import FieldType
from homebase.server.blocks import long_date, record_fields, render_blocks
from homebase.server.helpers import (
    documents_about,
    record_status,
    resolve_reference,
)

router = APIRouter()

TITLE = "Handbook"

# (heading, what the owner should write there)
SECTIONS = [
    (
        "Who to call first",
        "the name and phone number of a friend who is good with computers and has "
        "agreed to help, and of a second person if the first cannot be reached.",
    ),
    (
        "What you can switch off today, and what you must not",
        "what can simply be unplugged, what has to stay on, and why.",
    ),
    (
        "What stops working if you do",
        "what people will notice (heating, door lock, photos, email) and "
        "what to do instead.",
    ),
    (
        "Where the photos and documents are, and how to copy them",
        "where they are stored, and the steps to copy them to a USB drive.",
    ),
    (
        "What costs money, and when it renews",
        "who is paid for domains, cloud backup and internet, how much, from "
        "which account, and how to cancel.",
    ),
    (
        "How to get into the password manager",
        "which password manager it is and where its emergency sheet is kept. "
        "Never write a password here.",
    ),
    (
        "What the devices are",
        "what each box looks like and where it is, with a photo if you can.",
    ),
]

_TODO = re.compile(r"^>\W*To do:", re.MULTILINE)


def count_todos(doc: dict) -> int:
    """Sections the owner has not written yet."""
    return sum(
        len(_TODO.findall(item.get("content") or "")) for item in doc.get("content", [])
    )


def get_handbook() -> dict | None:
    """The document marked as the handbook, if there is one."""
    return next((d for d in db.docs.all() if d.get("handbook")), None)


def _live_tables(section_name: str, by_type: FieldType) -> list[dict]:
    """A heading and a live table per entity with fields of this type in a section."""
    items: list[dict] = []
    for name, entity in schema.entities.items():
        section = entity.sections.get(section_name)
        if section is None:
            continue
        columns = [f.name for f in section.fields.values() if f.type == by_type]
        if columns:
            items += [
                {"type": "markdown", "content": f"### {entity.plural}"},
                {
                    "type": "query",
                    "entity": name,
                    "where": {},
                    "columns": [entity.display_field, *columns],
                    "filled_only": True,
                },
            ]
    return items


def _template_content() -> list[dict]:
    # Section number -> live tables below its text.
    live = {
        2: _live_tables("handover", FieldType.MARKDOWN),
        3: _live_tables("outage", FieldType.MARKDOWN),
        5: _live_tables("handover", FieldType.DATE),
    }
    content: list[dict] = []
    for number, (heading, guidance) in enumerate(SECTIONS, start=1):
        text = f"## {heading}\n\n> To do: write down {guidance}"
        content.append({"type": "markdown", "content": text})
        content += live.get(number, [])
    return content


def _get_or_create() -> int:
    with db.lock:
        if doc := get_handbook():
            return doc["id"]
        return db.docs.create(
            {
                "title": TITLE,
                "description": "Start here if you have to look after these "
                "computers and devices.",
                "content": _template_content(),
                "related_entities": [],
                "handbook": True,
                "_created": time.time(),
            }
        )


@router.post("/api/handbook")
def api_create_handbook():
    return {"id": _get_or_create()}


@router.post("/handbook")
def create_handbook_from_page():
    """The button on the empty handbook page. Works without JavaScript."""
    return RedirectResponse(f"/document/{_get_or_create()}", status_code=303)


@router.post("/api/document/{id}/handbook")
def api_mark_handbook(id: int):
    with db.lock:
        if db.docs.get(id) is None:
            raise HTTPException(404, "Document not found")
        # One write, so there is never a moment without a handbook on disk.
        marks: dict[int, dict] = {
            d["id"]: {"handbook": None} for d in db.docs.all() if d.get("handbook")
        }
        db.docs.update_many(marks | {id: {"handbook": True}})
    return {"success": True}


# --- Reader pages ---


def _href(kind: str, record_id: int) -> str:
    if kind == "document" and kind not in schema.entities:
        return f"/handbook/document/{record_id}"
    return f"/handbook/record/{kind}/{record_id}"


def _page(request: Request, view: str, status: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "handbook/reader.html",
        {"view": view, **context},
        status_code=status,
    )


def _not_found(request: Request) -> HTMLResponse:
    return _page(request, "missing", 404, title="This page does not exist")


def _document(doc: dict) -> dict:
    """Rendered content, with anchors on the main headings for the contents list."""
    toc: list[tuple[str, Markup]] = []

    def anchor(match: re.Match) -> str:
        slug = f"part-{len(toc) + 1}"
        # The renderer escaped the text already; only its own tags are removed.
        toc.append((slug, Markup(re.sub(r"<[^>]+>", "", match[1]))))
        return f'<h2 id="{slug}">{match[1]}</h2>'

    blocks = [
        Markup(re.sub(r"<h2>(.*?)</h2>", anchor, str(block), flags=re.DOTALL))
        for block in render_blocks(doc, _href)
    ]
    return {
        "title": doc.get("title") or "Untitled",
        "description": doc.get("description"),
        "blocks": blocks,
        "toc": toc,
        "related": [
            resolve_reference(link, _href) for link in doc.get("related_entities", [])
        ],
    }


@router.get("/handbook", response_class=HTMLResponse)
def html_handbook(request: Request):
    doc = get_handbook()
    if doc is None:
        return _page(request, "empty", title=TITLE)
    return _page(
        request,
        "handbook",
        todos=count_todos(doc),
        doc_id=doc["id"],
        **_document(doc),
    )


@router.get("/handbook/document/{id}", response_class=HTMLResponse)
def html_reader_document(request: Request, id: int):
    doc = db.docs.get(id)
    if doc is None:
        return _not_found(request)
    return _page(request, "document", **_document(doc))


def _mentioning(link: str) -> list[tuple[str, str]]:
    """(title, URL) of every document that refers to this record."""
    return [
        (d.get("title") or "Untitled", _href("document", d["id"]))
        for d in documents_about(link)
    ]


@router.get("/handbook/record/{entity_type}/{id}", response_class=HTMLResponse)
def html_reader_record(request: Request, entity_type: str, id: int):
    entity = schema.entities.get(entity_type)
    item = db.table(entity_type).get(id) if entity else None
    if entity is None or item is None:
        return _not_found(request)
    missing = record_status(entity_type, item)["missing_since"]
    return _page(
        request,
        "record",
        title=str(item.get(entity.display_field) or f"{entity.label} #{id}"),
        kind=entity.label,
        fields=record_fields(entity, item, _href),
        technical=record_fields(entity, item, _href, technical=True),
        missing_since=long_date(datetime.fromtimestamp(missing)) if missing else None,
        documents=_mentioning(f"homebase://{entity_type}/{id}"),
    )

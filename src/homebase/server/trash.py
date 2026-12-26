""" "Recently deleted": what can still be restored, and deleting it for good.

Only what the page shows leaves the server; stored records are not exposed.
"""

import math
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.db import BUILTIN_TABLES, TRASH_SECONDS
from homebase.core.schema import EntityDef, FieldType
from homebase.server.docs import _excerpt
from homebase.server.helpers import (
    UNTITLED,
    _base_context,
    _resolve_relation,
    page_href,
)
from homebase.server.home import ago, plural

router = APIRouter()

DOCUMENTS = BUILTIN_TABLES["docs"]
NOTES = BUILTIN_TABLES["events"]  # only notes can be deleted
DAY = 86400
SOON = 3 * DAY

templates.env.globals["deleted_count"] = lambda: len(db.deleted())


def _scalar(value) -> str:
    """A stored value as one line, or "" if it is nothing a person wrote."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return " ".join(str(value).split())


def _values(entity: EntityDef, record: dict, field: str) -> str:
    fdef = entity.fields[field]
    value = record.get(field)
    values = value if isinstance(value, list) else [value]
    if fdef.type == FieldType.RELATION:
        assert fdef.target is not None
        found = (
            _resolve_relation(fdef.target, v)[0] for v in values if _scalar(v) != ""
        )
        return ", ".join(found)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return ", ".join(filter(None, map(_scalar, values)))


def _record_name(entity: EntityDef, doc_id: int, record: dict) -> str:
    if entity.junction:  # a connection is named by what it connected
        ends = [_values(entity, record, f.name) for f in entity.relation_fields[:2]]
        if any(ends):
            return "Link: " + " – ".join(filter(None, ends))
    return _scalar(record.get(entity.display_field)) or f"#{doc_id}"


def _record_hint(entity: EntityDef, record: dict) -> str:
    """The first filled field, list columns first: tells similar names apart."""
    for name in dict.fromkeys([*entity.list_columns, *entity.fields]):
        fdef = entity.fields[name]
        if name == entity.display_field or (entity.junction and fdef.is_relation):
            continue
        if fdef.type in (FieldType.MARKDOWN, FieldType.JSON):
            continue
        if text := _values(entity, record, name):
            return f"{fdef.label}: {text}"[:200]
    return ""


def _left(seconds: float) -> str:
    if seconds < DAY:
        return "less than a day left"
    return f"{plural(math.ceil(seconds / DAY), 'day')} left"


def _entry(row: dict, now: float) -> dict:
    table, doc_id, record = row["table"], row["id"], row["record"]
    entity = None if table == DOCUMENTS else schema.entities.get(table)
    problem: str | None = None
    api: str | None = None
    page: str | None = None
    color: int | None = None
    if not isinstance(record, dict):
        record, problem = {}, "The stored copy is damaged and cannot be restored."
    if table == DOCUMENTS:
        kind, icon, color = "Document", "book-open", 8
        name = _scalar(record.get("title")) or UNTITLED
        try:
            hint = _excerpt(record)
        except AttributeError, TypeError:  # damaged content
            hint = ""
        api, page = f"/api/document/{doc_id}", f"/document/{doc_id}"
    elif table == NOTES:
        kind, icon = "Note", "pencil"
        name = _scalar(record.get("text"))[:200]
        hint = ", ".join(r["name"] for r in record.get("records", []))
        api, page = f"/api/note/{doc_id}", "/timeline"
    elif entity:
        kind, icon, color = entity.label, entity.icon, entity.color_id
        name = _record_name(entity, doc_id, record)
        hint = _record_hint(entity, record)
        api, page = f"/api/inventory/{table}/{doc_id}", page_href(table, doc_id)
    else:
        kind, icon, color = table, "circle-help", None
        written = (_scalar(v) for k, v in record.items() if not k.startswith("_"))
        name = next(filter(None, written), f"#{doc_id}")
        hint = ""
        problem = (
            f"schema.yaml no longer has the type “{table}”. "
            "Add it again to restore this."
        )
    if not problem and db.table(table).get(doc_id) is not None:
        problem = "Its number belongs to another entry now, so it cannot be restored."
    left = row["at"] + TRASH_SECONDS - now
    return {
        "name": name,
        "kind": kind,
        "icon": icon,
        "color": color,
        "hint": hint,
        "problem": problem,
        "ago": ago(row["at"], now),
        "left": _left(left),
        "soon": left <= SOON,
        "table": table,
        "api": None if problem else api,
        "page": page,
        "purge": f"/api/deleted/{table}/{doc_id}",
    }


@router.get("/deleted", response_class=HTMLResponse)
def html_deleted(request: Request):
    now = time.time()
    with db.lock:
        rows = db.deleted()
        entries = [_entry(row, now) for row in rows]
    return templates.TemplateResponse(
        request,
        "deleted.html",
        {
            **_base_context(request=request),
            "entries": entries,
            # "Empty" removes what was listed, not what is deleted meanwhile.
            "newest": rows[0]["at"] if rows else 0,
            "days": TRASH_SECONDS // DAY,
        },
    )


@router.delete("/api/deleted/{table}/{doc_id}")
def api_purge(table: str, doc_id: int):
    if not db.purge((table, doc_id)):
        raise HTTPException(404, "It is not in Recently deleted any more")
    return {"purged": 1}


@router.delete("/api/deleted")
def api_purge_all(before: float):
    return {"purged": db.purge(before=before)}

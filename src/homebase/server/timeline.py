"""What changed: events a sync notices, and notes the owner writes.

An event keeps the names it mentions, so it can be read after the record is gone:

    {"at", "kind", "records": [{"ref", "name"}], "host": ref of the host record,
     "on": name of the host that synced, "changes": [line of text], "text"}
"""

import time
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, StringConstraints

from homebase.core.config import db, schema, templates
from homebase.core.schema import CollectorDef, EntityDef
from homebase.server.helpers import (
    _base_context,
    _noun,
    _require_doc,
    record_entry,
)
from homebase.server.trash import _values

router = APIRouter()

NOTE = "note"
KINDS = {  # kind -> (title, icon)
    NOTE: ("Note", "pencil"),
    "first": ("First sync", "refresh-cw"),
    "appeared": ("New", "plus"),
    "missing": ("Went missing", "circle-help"),
    "returned": ("Came back", "undo-2"),
    "changed": ("Changed", "arrow-right"),
}
# ponytail: a plain count, because every save writes the whole database file. One
# restless container can push out older events. Notes are never dropped.
KEEP = 1000
PAGE = 50
ON_RECORD = 5
MAX_VALUE = 200

# This fact flaps (nightly backups, crash loops), and is on the record anyway.
_RUN_STATE = "state"


def _short(text: str) -> str:
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 1] + "…"


def _mention(entity_type: str, record: dict) -> dict:
    entry = record_entry(entity_type, record)
    return {"ref": entry["link"], "name": _short(entry["name"])}


def _difference(entity: EntityDef, fname: str, old: dict, new: dict) -> str:
    before, after = old.get(fname), new.get(fname)
    # A field that used to hold one value may hold a list now, or the reverse.
    if {type(before), type(after)} - {type(None)} != {list}:
        texts = (_short(_values(entity, record, fname)) for record in (old, new))
        return " → ".join(text or "—" for text in texts)
    # Of a list only what is different
    before, after = before or [], after or []
    parts = {
        "added": [v for v in after if v not in before],
        "removed": [v for v in before if v not in after],
    }
    return "; ".join(
        f"{word} {_short(_values(entity, {fname: values}, fname))}"
        for word, values in parts.items()
        if values
    )


def fact_changes(
    collector: CollectorDef, record: dict, changes: dict, known: set[str]
) -> list[str]:
    """What a sync is about to change in `record`, in words.

    Only fields in `known`, those this host has reported before: a line added to the
    mapping is new to homebase, but nothing changed on the host.
    """
    entity = schema.get_entity(collector.entity)
    return [
        f"{entity.fields[fname].label}: {_difference(entity, fname, record, changes)}"
        for fact, fname in collector.fields.items()
        if fact != _RUN_STATE and fname in changes and fname in known
    ]


def log_sync(
    collector: CollectorDef,
    host: str,
    host_id: int | None,
    now: float,
    first: bool,
    seen: dict[str, list[dict]],
    changed: list[tuple[dict, list[str]]],
) -> None:
    """Store what one sync found: one event per kind, and one per changed record."""
    kind = collector.entity
    events: list[dict[str, Any]] = [
        {"kind": name, "records": [_mention(kind, r) for r in records]}
        for name, records in seen.items()
        if records
    ]
    if first and events:
        text = _noun(kind, len(seen["appeared"]))
        events = [{"kind": "first", "records": [], "text": text}]
    events += [
        {"kind": "changed", "records": [_mention(kind, record)], "changes": changes}
        for record, changes in changed
    ]
    if not events:
        return
    ref = None
    if collector.host_field and host_id is not None:
        target = schema.get_entity(kind).fields[collector.host_field].target
        ref = f"homebase://{target}/{host_id}"
    with db.lock:
        db.events.create_many(
            [{"at": now, "on": host, "host": ref, **event} for event in events]
        )
        automatic = [e["id"] for e in db.events.all() if e["kind"] != NOTE]
        db.events.remove_many(automatic[:-KEEP])


def _entries() -> dict[str, dict]:
    """Every record by its link, read once instead of once per mention."""
    entries = (record_entry(n, r) for n in schema.entities for r in db.table(n).all())
    return {entry["link"]: entry for entry in entries}


def _find(name: str) -> dict:
    """The entry of the one record with this title, or of "host/1"."""
    entries = _entries()
    for link in (name, f"homebase://{name}"):
        if link in entries:
            return entries[link]
    wanted = name.strip().casefold()
    found = [
        e
        for e in entries.values()
        if not e["junction"] and e["name"].strip().casefold() == wanted
    ]
    if not found:
        raise HTTPException(404, f"No record is called '{name[:MAX_VALUE]}'")
    if len(found) > 1:
        ids = ", ".join(e["link"].removeprefix("homebase://") for e in found)
        raise HTTPException(
            409, f"Several records are called '{name[:MAX_VALUE]}'. Use one of: {ids}"
        )
    return found[0]


def _host_of(link: str) -> str | None:
    """The host a record is on, so that its notes show up there as well."""
    entity_type, _, doc_id = link.removeprefix("homebase://").partition("/")
    record = _require_doc(entity_type, int(doc_id))
    for collector in schema.collectors.values():
        if collector.entity == entity_type and collector.host_field:
            if host := record.get(collector.host_field):
                fdef = schema.get_entity(entity_type).fields[collector.host_field]
                return f"homebase://{fdef.target}/{host}"
    return None


def _timeline(about: str | None = None) -> list[dict]:
    """Newest first; `about` a record, which for a host includes what is on it."""
    events = [
        e
        for e in db.events.all()
        if about is None
        or e.get("host") == about
        or any(r["ref"] == about for r in e["records"])
    ]
    return sorted(events, key=lambda e: (e["at"], e["id"]), reverse=True)


def _rows(events: list[dict], about: str | None = None) -> list[dict]:
    """Events for display, with links to the records that still exist."""
    entries = _entries() if events else {}
    rows = []
    for event in events:
        title, icon = KINDS[event["kind"]]
        # On its own page a record is not named again.
        own = any(r["ref"] == about for r in event["records"])
        shown = [] if own else event["records"]
        rows.append(
            {
                "id": event["id"],
                "at": event["at"],
                "kind": event["kind"],
                "title": title,
                "icon": icon,
                "records": [
                    entries.get(r["ref"]) or {"name": r["name"], "url": None}
                    for r in shown
                ],
                "others": len(event["records"]) - 1 if own else 0,
                "changes": event.get("changes", []),
                "text": event.get("text", ""),
                "on": event.get("on", ""),
            }
        )
    return rows


def _record_timeline(link: str) -> dict:
    events = _timeline(link)
    return {"rows": _rows(events[:ON_RECORD], link), "total": len(events)}


templates.env.globals["record_timeline"] = _record_timeline


def _about(record: str | None) -> str | None:
    """A link is taken as it is: a deleted record still has a timeline."""
    if not record or record.startswith("homebase://"):
        return record or None
    return _find(record)["link"]


@router.get("/timeline", response_class=HTMLResponse)
def html_timeline(
    request: Request, record: str | None = None, offset: int = Query(0, ge=0)
):
    about = _about(record)
    events = _timeline(about)
    entry = _entries().get(about) if about else None
    names = (r["name"] for e in events for r in e["records"] if r["ref"] == about)
    return templates.TemplateResponse(
        request,
        "timeline.html",
        {
            **_base_context(request=request),
            "about": about,
            "name": entry["name"] if entry else next(names, about),
            "url": entry["url"] if entry else None,
            "rows": _rows(events[offset : offset + PAGE], about),
            "total": len(events),
            "offset": offset,
            "page": PAGE,
        },
    )


@router.get("/api/timeline")
def api_timeline(record: str | None = None, limit: int = Query(PAGE, ge=1)):
    about = _about(record)
    return {"items": _rows(_timeline(about)[:limit], about)}


class Note(BaseModel):
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)
    ]
    record: str | None = None  # title, "host/1" or homebase:// link


@router.post("/api/note", status_code=201)
def api_create_note(note: Note):
    with db.lock:
        event: dict[str, Any] = {"at": time.time(), "kind": NOTE, "text": note.text}
        event["records"] = []
        if note.record is not None:
            entry = _find(note.record)
            event["records"] = [{"ref": entry["link"], "name": _short(entry["name"])}]
            event["host"] = _host_of(entry["link"])
        note_id = db.events.create(event)
    names = [r["name"] for r in event["records"]]
    return {"id": note_id, "record": names[0] if names else None}


@router.delete("/api/note/{note_id}")
def api_delete_note(note_id: int):
    with db.lock:
        event = db.events.get(note_id)
        if event is None or event["kind"] != NOTE:
            raise HTTPException(404, "Not found")
        db.events.delete(note_id)
    return {"deleted": note_id}


@router.post("/api/note/{note_id}/restore")
def api_restore_note(note_id: int):
    if not db.events.restore(note_id):
        raise HTTPException(404, "There is nothing to restore")
    return {"id": note_id}

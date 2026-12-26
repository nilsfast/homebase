"""Start page: the handbook for relatives, then what the owner should look at."""

import time
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.schema import FieldType
from homebase.server.helpers import _base_context, record_status

router = APIRouter()

SYNC_STALE = 48 * 3600
EXPORT_STALE = 35 * 86400
DATES_AHEAD = 60  # days
SHOW_NAMES = 5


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


def _record_entry(icon: str, text: str, entity_type: str, records: list[dict]) -> dict:
    return {
        "icon": icon,
        "text": text,
        "href": f"/inventory/{entity_type}",
        "details": [
            (_name(entity_type, r), f"/inventory/{entity_type}/{r['id']}")
            for r in records[:SHOW_NAMES]
        ],
        "more": max(len(records) - SHOW_NAMES, 0),
    }


def _entry(icon: str, text: str, href: str | None = None, details=()) -> dict:
    return {"icon": icon, "text": text, "href": href, "details": details, "more": 0}


def _upcoming_dates(records: dict[str, list[dict]], now: float) -> list[dict]:
    today = date.fromtimestamp(now)
    found = []
    for entity_type, items in records.items():
        section = schema.get_entity(entity_type).sections.get("handover")
        fields = section.fields.values() if section else []
        for field in (f for f in fields if f.type == FieldType.DATE):
            for r in items:
                try:
                    days = (date.fromisoformat(str(r.get(field.name))) - today).days
                except ValueError:
                    continue
                if days > DATES_AHEAD:
                    continue
                when = (
                    "today"
                    if days == 0
                    else f"in {plural(days, 'day')}"
                    if days > 0
                    else f"overdue by {plural(-days, 'day')}"
                )
                text = f"{_name(entity_type, r)}: {field.label} {r[field.name]}, {when}"
                href = f"/inventory/{entity_type}/{r['id']}"
                found.append((days, _entry("calendar-clock", text, href)))
    return [entry for _, entry in sorted(found, key=lambda pair: pair[0])]


def attention(
    records: dict[str, list[dict]],
    syncs: list[dict],
    last_export: float | None,
    now: float,
    export_href: str | None = None,
) -> list[dict]:
    """Everything the owner should look at. `records` maps entity type to records."""
    entries = []
    for entity_type in dict.fromkeys(c.entity for c in schema.collectors.values()):
        items = records.get(entity_type, [])
        status = [(r, record_status(entity_type, r)) for r in items]
        if found := [r for r, s in status if s["undocumented"]]:
            text = f"{_noun(entity_type, len(found))} not described yet"
            entry = _record_entry("pencil", text, entity_type, found)
            entry["href"] += "?_undocumented=1"
            entries.append(entry)
        if found := [r for r, s in status if s["missing_since"]]:
            text = f"{_noun(entity_type, len(found))} missing since the last sync"
            entries.append(_record_entry("circle-help", text, entity_type, found))

    if schema.collectors and not syncs:
        entries.append(
            _entry(
                "refresh-cw",
                "Nothing has been synced yet. "
                f"Run: homebase sync {next(iter(schema.collectors))}",
            )
        )
    for row in syncs:
        collector = schema.collectors.get(row["source"])
        href = f"/inventory/{collector.entity}" if collector else None
        who = f"{row['host']} ({row['source']})"
        if now - row["last_synced"] > SYNC_STALE:
            text = f"{who} was last heard from {ago(row['last_synced'], now)}"
            entries.append(_entry("unplug", text, href))
        if warnings := row.get("warnings"):
            text = f"{who}: {plural(len(warnings), 'warning')} in the last sync"
            details = [(w, None) for w in warnings]
            entries.append(_entry("triangle-alert", text, href, details))

    if last_export is None or now - last_export > EXPORT_STALE:
        when = "never been made" if last_export is None else "not been made lately"
        if last_export is not None:
            when += f" (last one {ago(last_export, now)})"
        text = f"A PDF copy has {when}. Run: homebase export handbook.pdf"
        entries.append(_entry("file-down", text, export_href))

    return entries + _upcoming_dates(records, now)


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    now = time.time()
    context = _base_context(request=request)
    records = {name: db.table(name).all() for name in schema.entities}
    syncs = sorted(db.syncs.all(), key=lambda r: (r["host"], r["source"]))
    last_export = max(
        (r["at"] for r in db.meta.all() if r.get("key") == "last_export"), default=None
    )
    has_handbook = any(d.get("handbook") for d in db.docs.all())

    status = []
    for row in syncs:
        collector = schema.collectors.get(row["source"])
        count = row.get("count", 0)
        things = _noun(collector.entity, count) if collector else plural(count, "item")
        status.append(
            f"{row['host']} ({row['source']}): "
            f"synced {ago(row['last_synced'], now)}, {things}"
        )

    recent = sorted(
        (
            (r["_updated"], name, r)
            for name in context["sidebar_entities"]
            for r in records[name]
            if r.get("_updated")
        ),
        key=lambda item: item[0],
        reverse=True,
    )[:SHOW_NAMES]

    entries = attention(
        records,
        syncs,
        last_export,
        now,
        export_href="/handbook/print" if has_handbook else None,
    )
    up_to_date = None
    if not entries and syncs and last_export is not None:
        newest = max(r["last_synced"] for r in syncs)
        up_to_date = (
            f"Last sync {ago(newest, now)}, last PDF export {ago(last_export, now)}."
        )

    return templates.TemplateResponse(
        request,
        "home.html",
        {
            **context,
            "has_handbook": has_handbook,
            "entries": entries,
            "up_to_date": up_to_date,
            "status": status,
            "recent": [
                (_name(name, r), name, r["id"], ago(ts, now)) for ts, name, r in recent
            ],
        },
    )

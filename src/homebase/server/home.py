"""Start page: the handbook for relatives, then what the owner should look at."""

import time
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.schema import FieldType
from homebase.server.helpers import (
    _base_context,
    _resolve_relation,
    record_status,
)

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


def _known(entity_type: str, record: dict) -> str:
    """Two things the collector found, to tell what a nameless container is."""
    collector = schema.collectors[record["_source"]["source"]]
    entity = schema.get_entity(entity_type)
    found = []
    for name in (collector.host_field, *collector.fields.values()):
        value = record.get(name or "")
        if not value or name == entity.display_field or name not in entity.fields:
            continue
        if entity.fields[name].type == FieldType.RELATION:
            value = _resolve_relation(entity.fields[name].target or "*", value)[0]
        if isinstance(value, str):
            found.append(value)
    return " · ".join(found[:2])


def _dates(records: dict[str, list[dict]], now: float) -> tuple[list, list]:
    """Handover dates that are near or past, and date fields only partly filled in."""
    today = date.fromtimestamp(now)
    soon, undated = [], []
    for entity_type, items in records.items():
        section = schema.get_entity(entity_type).sections.get("handover")
        fields = section.fields.values() if section else []
        for field in (f for f in fields if f.type == FieldType.DATE):
            empty = [r for r in items if not r.get(field.name)]
            if empty and len(empty) < len(items):
                undated.append(
                    {
                        "things": _noun(entity_type, len(empty)),
                        "verb": "has" if len(empty) == 1 else "have",
                        "label": field.label,
                        "href": f"/inventory/{entity_type}?_show={field.name}",
                    }
                )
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
                row = _row(
                    entity_type,
                    r,
                    days=days,
                    when=when,
                    field=field.name,
                    label=field.label,
                    value=r[field.name],
                    managed=field.name in record_status(entity_type, r)["managed"],
                )
                soon.append(row)
    return sorted(soon, key=lambda row: row["days"]), undated


def attention(
    records: dict[str, list[dict]],
    syncs: list[dict],
    last_export: float | None,
    now: float,
    has_handbook: bool = False,
) -> dict[str, list[dict]]:
    """Everything the owner should look at. `records` maps entity type to records.

    The keys are in the order of the page; `undated` is a hint, not a task.
    """
    dates, undated = _dates(records, now)
    describe: list[dict] = []
    missing: list[dict] = []
    house: list[dict] = []
    for entity_type in dict.fromkeys(c.entity for c in schema.collectors.values()):
        items = records.get(entity_type, [])
        status = [(r, record_status(entity_type, r)) for r in items]
        entity = schema.get_entity(entity_type)
        if found := [r for r, s in status if s["undocumented"]]:
            rows = []
            for r in found[:SHOW_NAMES]:
                # The first field that counts as "described" for its collector
                field = schema.collectors[r["_source"]["source"]].documentation[0]
                rows.append(
                    _row(
                        entity_type,
                        r,
                        known=_known(entity_type, r),
                        field=field,
                        label=entity.fields[field].label,
                    )
                )
            describe.append(
                {
                    "total": _noun(entity_type, len(found)),
                    "rows": rows,
                    "more": max(len(found) - SHOW_NAMES, 0),
                    "href": f"/inventory/{entity_type}?_undocumented=1",
                }
            )
        gone = [(r, s["missing_since"]) for r, s in status if s["missing_since"]]
        missing += [
            _row(entity_type, r, when=ago(since, now)) for r, since in gone[:SHOW_NAMES]
        ]
        if len(gone) > SHOW_NAMES:
            text = f"Missing as well: {_noun(entity_type, len(gone) - SHOW_NAMES)}"
            house.append(
                {
                    "icon": "circle-help",
                    "text": text,
                    "href": f"/inventory/{entity_type}",
                }
            )

    if schema.collectors and not syncs:
        house.append(
            {
                "icon": "refresh-cw",
                "text": "Nothing has been synced yet. Run this on a Docker host:",
                "command": f"homebase sync {next(iter(schema.collectors))}",
            }
        )
    for row in syncs:
        collector = schema.collectors.get(row["source"])
        href = f"/inventory/{collector.entity}" if collector else None
        who = f"{row['host']} ({row['source']})"
        if now - row["last_synced"] > SYNC_STALE:
            heard = ago(row["last_synced"], now)
            house.append(
                {
                    "icon": "unplug",
                    "text": f"{who} was last heard from {heard}. "
                    f"Run this on {row['host']}:",
                    "href": href,
                    "command": f"homebase sync {row['source']}",
                }
            )
        if warnings := row.get("warnings"):
            text = f"{who}: {plural(len(warnings), 'warning')} in the last sync"
            house.append(
                {
                    "icon": "triangle-alert",
                    "text": text,
                    "href": href,
                    "details": warnings,
                }
            )

    if last_export is None or now - last_export > EXPORT_STALE:
        when = "never been made" if last_export is None else "not been made lately"
        if last_export is not None:
            when += f" (last one {ago(last_export, now)})"
        house.append(
            {
                "icon": "file-down",
                "text": f"A PDF copy has {when}.",
                "command": "homebase export handbook.pdf",
                "pdf": has_handbook,
            }
        )

    return {
        "dates": dates,
        "describe": describe,
        "missing": missing,
        "house": house,
        "undated": undated,
    }


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    now = time.time()
    context = _base_context(request=request)
    records = {name: db.table(name).all() for name in schema.entities}
    syncs = sorted(db.syncs.all(), key=lambda r: (r["host"], r["source"]))
    last_export = max(
        (r["at"] for r in db.meta.all() if r.get("key") == "last_export"), default=None
    )
    docs = db.docs.all()
    has_handbook = any(d.get("handbook") for d in docs)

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

    todo = attention(records, syncs, last_export, now, has_handbook)
    since = []
    if syncs:
        since.append(f"last sync {ago(max(r['last_synced'] for r in syncs), now)}")
    if last_export is not None:
        since.append(f"last PDF export {ago(last_export, now)}")
    up_to_date = ", ".join(since)

    return templates.TemplateResponse(
        request,
        "home.html",
        {
            **context,
            "first_start": not (docs or syncs or any(records.values())),
            "collectors": list(schema.collectors),
            "has_handbook": has_handbook,
            "todo": todo,
            "open": any(todo[k] for k in ("dates", "describe", "missing", "house")),
            "up_to_date": up_to_date[:1].upper() + up_to_date[1:],
            "status": status,
            "recent": [_row(name, r, when=ago(ts, now)) for ts, name, r in recent],
        },
    )

"""Receives what collectors find and merges it into the inventory.

Runs from a timer, so the same request twice changes nothing but timestamps.
Nothing is ever deleted, and a field a person filled in is never overwritten.
"""

import time
from functools import cache
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, field_validator

from homebase.core.config import db, schema
from homebase.core.schema import (
    CollectorDef,
    FieldDef,
    ValidationError,
    parse_text,
)
from homebase.server.timeline import fact_changes, log_sync


router = APIRouter()

LABEL_PREFIX = "homebase."

Ident = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
MAX_TEXT = 10_000
Text = Annotated[str, StringConstraints(max_length=MAX_TEXT)]


class Item(BaseModel):
    key: Ident
    facts: dict[str, Text | Annotated[list[Text], Field(max_length=500)] | None] = {}
    labels: dict[str, str] = {}  # too long ones are reported, see _merge


class Report(BaseModel):
    host: Ident
    items: list[Item] = Field(max_length=2000)

    @field_validator("items")
    @classmethod
    def unique_keys(cls, items: list[Item]) -> list[Item]:
        if len({i.key for i in items}) != len(items):
            raise ValueError("each key may appear only once per request")
        return items


def _empty(value: Any) -> bool:
    return value in (None, "", [], {})


def _same_name(a: Any, b: str) -> bool:
    return isinstance(a, str) and a.strip().casefold() == b.strip().casefold()


def _check(entity_type: str, fname: str, value: Any) -> Any:
    """Validate one value on its own, so a bad one never blocks the others."""
    return schema.validate(entity_type, {fname: value}, partial=True)[fname]


def _relation(fdef: FieldDef, value: Any, records) -> Any:
    """Turn names written in a label into what a relation field stores."""

    def one(v: Any) -> Any:
        if fdef.target != "*":
            found = [
                r["id"]
                for r in records(fdef.target)
                if r["id"] == v
                or _same_name(
                    r.get(schema.get_entity(str(fdef.target)).display_field), str(v)
                )
            ]
        else:
            found = [
                ref
                for name, entity in schema.entities.items()
                for r in records(name)
                if (ref := f"homebase://{name}/{r['id']}") == v
                or _same_name(r.get(entity.display_field), str(v))
            ]
        if len(found) != 1:
            raise ValidationError({fdef.name: "no single record with that name"})
        return found[0]

    if fdef.many:
        return [one(v) for v in (value if isinstance(value, list) else [value])]
    return one(value)


def _merge(
    collector: CollectorDef,
    item: Item,
    current: dict,
    host_id: int | None,
    records,
    warnings: list[str],
) -> tuple[dict, list[str], list[str]]:
    """What has to change in `current` (empty for a new record).

    Returns the changed fields, the fields owned by facts and by labels.
    """
    entity = schema.get_entity(collector.entity)
    name = current.get(entity.display_field) or item.key
    old = current.get("_source", {})
    # A field taken out of the mapping is a person's again, not locked for ever.
    managed = set(old.get("fields", []))
    managed &= {*collector.fields.values(), collector.host_field}
    labels = {k: v for k, v in item.labels.items() if v.strip()}
    # A removed label leaves its value behind, and the field is a person's again.
    labelled = set(old.get("label_fields", [])) & labels.keys()
    changes: dict[str, Any] = {}

    def put(fname: str, value: Any) -> None:
        stored = current.get(fname)
        if stored != value and not (_empty(stored) and _empty(value)):
            changes[fname] = value

    for fname, text in labels.items():
        fdef = entity.fields.get(fname)
        if fdef is None:
            warnings.append(
                f"{name}: label {LABEL_PREFIX}{fname[:100]} matches no field"
            )
            continue
        if len(text) > MAX_TEXT:
            warnings.append(f"{name}: label {LABEL_PREFIX}{fname} is too long")
            continue
        try:
            value = parse_text(fdef.type, text, many=fdef.many)
            if fdef.is_relation:
                value = _relation(fdef, value, records)
            value = _check(collector.entity, fname, value)
        except ValidationError as e:
            warnings.append(f"{name}: label {LABEL_PREFIX}{fname}: {e.errors[fname]}")
            continue
        stored = current.get(fname)
        if _empty(stored) or fname in managed or fname in labelled:
            put(fname, value)
            labelled.add(fname)
            managed.discard(fname)
        elif stored != value:
            warnings.append(
                f"{name}: label {LABEL_PREFIX}{fname} ignored, "
                f"'{fdef.label}' was filled in by hand"
            )

    facts: dict[str, Any] = {
        fname: item.facts[fact]
        for fact, fname in collector.fields.items()
        if fact in item.facts
    }
    if collector.host_field and host_id is not None:
        facts[collector.host_field] = host_id

    for fname, value in facts.items():
        if fname in labelled or not (
            _empty(current.get(fname)) or fname in managed
        ):  # a label wins, and a person's value stays
            continue
        if _empty(value):
            value = None
        try:
            value = _check(collector.entity, fname, value)
        except ValidationError as e:
            warnings.append(f"{name}: {fname}: {e.errors[fname]}")
            continue
        put(fname, value)
        if value is None:
            managed.discard(fname)
        else:
            managed.add(fname)

    return changes, sorted(managed), sorted(labelled)


@router.post("/api/sync/{source}")
def api_sync(source: str, report: Report):
    collector = schema.collectors.get(source)
    if collector is None:
        raise HTTPException(404, f"Unknown collector source '{source}'")
    entity = schema.get_entity(collector.entity)
    table = db.table(collector.entity)
    host = report.host
    # The fact that carries the record's name, used to adopt and to create
    name_fact = next(
        (f for f, field in collector.fields.items() if field == entity.display_field),
        "name",
    )

    with db.lock:
        now = time.time()
        records = cache(lambda entity_type: db.table(entity_type).all())
        warnings: list[str] = []
        existing = table.all()
        mine = {
            r["_source"]["key"]: r
            for r in existing
            if r.get("_source", {}).get("source") == source
            and r["_source"]["host"] == host
        }
        unclaimed = [r for r in existing if not r.get("_source")]

        host_id = None
        if collector.host_field:
            target = entity.fields[collector.host_field].target
            assert target  # CollectorDef requires a fixed target
            display = schema.get_entity(target).display_field
            host_id = next(
                (r["id"] for r in records(target) if _same_name(r.get(display), host)),
                None,
            )
            if host_id is None and report.items:
                warnings.append(
                    f"No {schema.get_entity(target).label} record is named '{host}', "
                    "so these records are not linked to it"
                )

        previous = db.syncs.search(
            lambda r: r["source"] == source and r["host"] == host
        )
        known = set(previous[0].get("fields", [])) if previous else set()
        # For the timeline
        seen: dict[str, list[dict]] = {"appeared": [], "missing": [], "returned": []}
        changed: list[tuple[dict, list[str]]] = []

        updates: dict[int, dict] = {}
        created = updated = missing = 0
        for item in report.items:
            record = mine.get(item.key)
            adopted = False
            name = item.facts.get(name_fact)
            if record is None and isinstance(name, str) and name:
                matches = [
                    r
                    for r in unclaimed
                    if _same_name(r.get(entity.display_field), name)
                    and (
                        not collector.host_field
                        or _empty(r.get(collector.host_field))
                        or r[collector.host_field] == host_id
                    )
                ]
                if len(matches) == 1:
                    record = matches[0]
                    unclaimed.remove(record)
                    adopted = True
                    warnings.append(
                        f"adopted existing record '{record[entity.display_field]}'"
                    )

            changes, fields, label_fields = _merge(
                collector, item, record or {}, host_id, records, warnings
            )
            meta = {
                "source": source,
                "host": host,
                "key": item.key,
                "fields": fields,
                "label_fields": label_fields,
                "last_seen": now,
                "missing_since": None,
            }

            if record is None:
                try:  # full validation: applies defaults, checks required fields
                    new = schema.validate(collector.entity, changes)
                except ValidationError as e:
                    warnings.append(
                        f"{item.key}: not created, missing {', '.join(e.errors)}"
                    )
                    continue
                # ponytail: one file write per new record; only the first run
                new |= {"_source": meta, "_created": now, "_updated": now}
                seen["appeared"].append(new | {"id": table.create(new)})
                created += 1
                continue

            if adopted:
                seen["appeared"].append(record)
            else:
                if record["_source"].get("missing_since"):
                    seen["returned"].append(record)
                if found := fact_changes(collector, record, changes, known):
                    changed.append((record | changes, found))
            if changes:
                changes["_updated"] = now
            updated += bool(changes) or adopted
            updates[record["id"]] = changes | {"_source": meta}

        received = {item.key for item in report.items}
        for key, record in mine.items():
            if key not in received and not record["_source"].get("missing_since"):
                updates[record["id"]] = {
                    "_source": record["_source"] | {"missing_since": now}
                }
                seen["missing"].append(record)
                missing += 1
        table.update_many(updates)
        log_sync(collector, host, host_id, now, not previous, seen, changed)

        row = {
            "source": source,
            "host": host,
            "last_synced": now,
            "count": len(report.items),
            "warnings": warnings,
            # Every field this host has reported so far, see fact_changes()
            "fields": sorted(
                known.union(
                    fname
                    for fact, fname in collector.fields.items()
                    if any(fact in item.facts for item in report.items)
                )
            ),
        }
        if previous:
            db.syncs.update(previous[0]["id"], row)
        else:
            db.syncs.create(row)

    return {
        "created": created,
        "updated": updated,
        "missing": missing,
        "warnings": warnings,
    }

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


class _Sync:
    """One report of one host being merged. Only used while holding db.lock."""

    def __init__(self, source: str, collector: CollectorDef, report: Report):
        self.source, self.collector = source, collector
        self.host, self.items = report.host, report.items
        self.entity = schema.get_entity(collector.entity)
        self.table = db.table(collector.entity)
        # The fact that carries the record's name, used to adopt
        self.name_fact = next(
            (
                fact
                for fact, fname in collector.fields.items()
                if fname == self.entity.display_field
            ),
            "name",
        )
        self.now = time.time()
        self.records = cache(lambda entity_type: db.table(entity_type).all())
        self.warnings: list[str] = []
        existing = self.table.all()
        self.mine = {
            r["_source"]["key"]: r
            for r in existing
            if r.get("_source", {}).get("source") == source
            and r["_source"]["host"] == self.host
        }
        self.unclaimed = [r for r in existing if not r.get("_source")]
        self.host_id = self._find_host()
        found = db.syncs.search(
            lambda r: r["source"] == source and r["host"] == self.host
        )
        self.previous = found[0] if found else None
        self.known = set(self.previous.get("fields", []) if self.previous else ())
        # For the timeline
        self.seen: dict[str, list[dict]] = {
            "appeared": [],
            "missing": [],
            "returned": [],
        }
        self.changed: list[tuple[dict, list[str]]] = []
        self.updates: dict[int, dict] = {}
        self.created = self.updated = 0

    def _find_host(self) -> int | None:
        """The record named like the reporting host, to link its records to."""
        if not self.collector.host_field:
            return None
        target = self.entity.fields[self.collector.host_field].target
        assert target  # CollectorDef requires a fixed target
        display = schema.get_entity(target).display_field
        for r in self.records(target):
            if _same_name(r.get(display), self.host):
                return r["id"]
        if self.items:
            self.warnings.append(
                f"No {schema.get_entity(target).label} record is named "
                f"'{self.host}', so these records are not linked to it"
            )
        return None

    def _adopt(self, item: Item) -> dict | None:
        """A record a person made for this thing: the only one with its name."""
        name = item.facts.get(self.name_fact)
        if not isinstance(name, str) or not name:
            return None
        link = self.collector.host_field
        matches = [
            r
            for r in self.unclaimed
            if _same_name(r.get(self.entity.display_field), name)
            and (not link or _empty(r.get(link)) or r[link] == self.host_id)
        ]
        if len(matches) != 1:
            return None
        record = matches[0]
        self.unclaimed.remove(record)
        self.warnings.append(
            f"adopted existing record '{record[self.entity.display_field]}'"
        )
        return record

    def merge(self, item: Item) -> None:
        record = self.mine.get(item.key)
        adopted = None if record else self._adopt(item)
        record = record or adopted
        changes, fields, label_fields = _merge(
            self.collector,
            item,
            record or {},
            self.host_id,
            self.records,
            self.warnings,
        )
        meta = {
            "source": self.source,
            "host": self.host,
            "key": item.key,
            "fields": fields,
            "label_fields": label_fields,
            "last_seen": self.now,
            "missing_since": None,
        }
        if record is None:
            self._create(item.key, changes, meta)
            return
        if adopted:
            self.seen["appeared"].append(record)
        else:
            if record["_source"].get("missing_since"):
                self.seen["returned"].append(record)
            if found := fact_changes(self.collector, record, changes, self.known):
                self.changed.append((record | changes, found))
        if changes:
            changes["_updated"] = self.now
        self.updated += bool(changes or adopted)
        self.updates[record["id"]] = changes | {"_source": meta}

    def _create(self, key: str, changes: dict, meta: dict) -> None:
        try:  # full validation: applies defaults, checks required fields
            new = schema.validate(self.collector.entity, changes)
        except ValidationError as e:
            self.warnings.append(f"{key}: not created, missing {', '.join(e.errors)}")
            return
        # ponytail: one file write per new record; only the first run
        new |= {"_source": meta, "_created": self.now, "_updated": self.now}
        self.seen["appeared"].append(new | {"id": self.table.create(new)})
        self.created += 1

    def mark_missing(self) -> None:
        """This host's records that are not in the report any more."""
        received = {item.key for item in self.items}
        for key, record in self.mine.items():
            if key not in received and not record["_source"].get("missing_since"):
                self.updates[record["id"]] = {
                    "_source": record["_source"] | {"missing_since": self.now}
                }
                self.seen["missing"].append(record)

    def save(self) -> None:
        """Write the changes, the timeline and when this host last reported."""
        self.table.update_many(self.updates)
        log_sync(
            self.collector,
            self.host,
            self.host_id,
            self.now,
            not self.previous,
            self.seen,
            self.changed,
        )
        row = {
            "source": self.source,
            "host": self.host,
            "last_synced": self.now,
            "count": len(self.items),
            "warnings": self.warnings,
            # Every field this host has reported so far, see fact_changes()
            "fields": sorted(
                self.known.union(
                    fname
                    for fact, fname in self.collector.fields.items()
                    if any(fact in item.facts for item in self.items)
                )
            ),
        }
        if self.previous:
            db.syncs.update(self.previous["id"], row)
        else:
            db.syncs.create(row)


@router.post("/api/sync/{source}")
def api_sync(source: str, report: Report):
    collector = schema.collectors.get(source)
    if collector is None:
        raise HTTPException(404, f"Unknown collector source '{source}'")
    with db.lock:
        sync = _Sync(source, collector, report)
        for item in report.items:
            sync.merge(item)
        sync.mark_missing()
        sync.save()
    return {
        "created": sync.created,
        "updated": sync.updated,
        "missing": len(sync.seen["missing"]),
        "warnings": sync.warnings,
    }

"""Assessments: records that answer questions about another record at a point in
time (`assessment:` in the schema). What the pages and checks make of them."""

from datetime import date, timedelta
from urllib.parse import urlencode

from homebase.core.config import db, schema
from homebase.core.schema import Assessment, EntityDef, FieldDef, FieldType
from homebase.server.helpers import _resolve_relation

SHOWN = 4  # points in time side by side
_EMPTY: tuple[object, ...] = (None, "", [])


def assessed_on(record: dict) -> date | None:
    try:
        return date.fromisoformat(str(record.get(Assessment.DATE)))
    except ValueError:
        return None


def newest_first(records: list[dict]) -> list[dict]:
    """Of two with the same date, the one made later is the newer one."""
    return sorted(
        records, key=lambda r: (assessed_on(r) or date.min, r["id"]), reverse=True
    )


def due_date(every: int, last: date) -> date:
    return last + min(timedelta(days=every), date.max - last)


def question_sections(entity: EntityDef) -> list[tuple[str, list[FieldDef]]]:
    """The questions under their headings. What every record has comes last."""
    sections = sorted(entity.sections.values(), key=lambda s: s.name == "information")
    return [
        (section.label, fields)
        for section in sections
        if section.name != Assessment.SECTION
        and (fields := [f for f in section.fields.values() if f.name != "name"])
    ]


def answers(entity: EntityDef, record: dict) -> dict:
    """What an earlier assessment answered and can be answered the same again."""
    return {
        f.name: record[f.name]
        for _, fields in question_sections(entity)
        for f in fields
        if record.get(f.name) not in _EMPTY and f.can_show(record[f.name])
    }


def name_it(entity: EntityDef, data: dict, stored: dict) -> None:
    """Name an assessment "<label>: <subject>, <date>" if nobody did, and keep
    that name right. `_auto_name` remembers it; a name a person wrote stays."""
    assert entity.assessment
    record = stored | data
    name = record.get("name")
    if str(name or "").strip():
        moved = any(
            key in data and data[key] != stored.get(key)
            for key in (Assessment.SUBJECT, Assessment.DATE)
        )
        if not (moved and name == stored.get("_auto_name")):
            return
    subject, kind, _ = _resolve_relation(
        entity.assessment.of, record.get(Assessment.SUBJECT)
    )
    if kind and record.get(Assessment.DATE):
        data["name"] = data["_auto_name"] = (
            f"{entity.label}: {subject}, {record[Assessment.DATE]}"
        )


def _comparable(fdef: FieldDef, value: object) -> object:
    if value in _EMPTY:
        return None
    if isinstance(value, list) and fdef.type in (FieldType.TAGS, FieldType.RELATION):
        return sorted(map(str, value))  # the order says nothing
    return value


def history(entity: EntityDef, found: list[dict], subject: int | str) -> dict:
    """The assessments of one type about one record, side by side."""
    assert entity.assessment
    records = newest_first(found)
    rows, unanswered = [], 0
    information = entity.sections["information"].fields
    for _, fields in question_sections(entity):
        for f in fields:
            if all(r.get(f.name) in _EMPTY for r in records):
                unanswered += f.name not in information  # a note is no question
                continue
            values = [_comparable(f, r.get(f.name)) for r in records[: SHOWN + 1]]
            # (the answer, whether it differs from the one before)
            cells = [
                (r.get(f.name), i + 1 < len(values) and values[i] != values[i + 1])
                for i, r in enumerate(records[:SHOWN])
            ]
            rows.append((f, cells))
    last = next(filter(None, map(assessed_on, records)), None)
    due = None
    if entity.assessment.every and last:
        due = due_date(entity.assessment.every, last)
    url = f"/inventory/{entity.name}"
    about = {Assessment.SUBJECT: subject}
    return {
        "entity": entity,
        "shown": [(r, assessed_on(r)) for r in records[:SHOWN]],
        "total": len(records),
        "rows": rows,
        "unanswered": unanswered,
        "due": due,
        "overdue": bool(due and due < date.today()),
        "new": f"{url}/new?{urlencode(about)}",
        "repeat": f"{url}/new?{urlencode(about | {'_from': records[0]['id']})}",
        "all": f"{url}?{urlencode(about)}",
    }


def split_related(
    entity_type: str, doc_id: int, related: list[tuple[dict, list[dict]]]
) -> tuple[list[tuple[dict, list[dict]]], list[dict]]:
    """(the related records left to list, a comparison for each assessment type
    that has something about this record)."""
    others, histories = [], []
    for rel, found in related:
        other = schema.get_entity(rel["entity"])
        if other.assessment and rel["field"] == Assessment.SUBJECT and found:
            subject = (
                f"homebase://{entity_type}/{doc_id}" if rel["wildcard"] else doc_id
            )
            histories.append(history(other, found, subject))
        else:
            others.append((rel, found))
    return others, histories


def neighbours(entity: EntityDef, item: dict) -> dict:
    """The assessments before and after this one, of the same subject."""
    subject = item.get(Assessment.SUBJECT)
    records = []
    if subject not in _EMPTY:
        records = newest_first(
            db.table(entity.name).search(
                lambda d: str(d.get(Assessment.SUBJECT)) == str(subject)
            )
        )
    at = next((i for i, r in enumerate(records) if r["id"] == item["id"]), None)
    older = newer = None
    if at is not None:
        older = records[at + 1] if at + 1 < len(records) else None
        newer = records[at - 1] if at else None
    return {
        "date": assessed_on(item),
        "older": older and (older, assessed_on(older)),
        "newer": newer and (newer, assessed_on(newer)),
    }

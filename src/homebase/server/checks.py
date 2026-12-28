"""Checks: what is out of date, missing or contradictory, and where to fix it.

run() works them all out from plain data. The Checks page lists every open task;
the start page shows the same results as a report.
"""

import time
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.core.schema import Assessment, EntityDef, FieldDef, FieldType
from homebase.server.assessments import assessed_on, due_date
from homebase.server.blocks import long_date
from homebase.server.export import last_export
from homebase.server.graph import _targets, need_fields
from homebase.server.helpers import (
    DATES_AHEAD,
    _base_context,
    _matches,
    _noun,
    _resolve_relation,
    _row,
    ago,
    document_entry,
    plural,
    record_status,
)

router = APIRouter()

SYNC_STALE = 48 * 3600
EXPORT_STALE = 35 * 86400
SHOW = 10  # tasks per check, until it is opened on its own

Records = dict[str, list[dict]]


@dataclass
class Check:
    key: str
    label: str
    about: str
    total: int = 0  # how many things were looked at
    # What to do. `ref` says which thing it is about: one can have several tasks.
    tasks: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # facts, shown in any case
    hints: list[dict] = field(default_factory=list)  # worth a look, not a task

    @property
    def passed(self) -> int:
        return max(self.total - len({t["ref"] for t in self.tasks}), 0)

    @property
    def urgent(self) -> list[dict]:
        return [t for t in self.tasks if t["urgent"]]

    @property
    def state(self) -> str:
        if self.tasks:
            return "bad" if self.urgent else "warn"
        return "good" if self.total else "none"

    @property
    def result(self) -> str:
        if self.tasks:
            return f"{len(self.tasks)} open"
        return "OK" if self.total else "Nothing to check"


def _task(
    entity_type: str,
    record: dict,
    text: str,
    fix: str | None = None,
    urgent: bool = False,
    **extra,
) -> dict:
    """Something to do about a record. `fix` is the field that settles it."""
    managed = fix in record_status(entity_type, record)["managed"]
    return _row(
        entity_type,
        record,
        ref=f"{entity_type}/{record['id']}",
        text=text,
        urgent=urgent,
        fix=schema.get_entity(entity_type).fields[fix] if fix else None,
        value=record.get(fix) if fix else None,
        managed=managed,
        **extra,
    )


def _in_use(entity: EntityDef, record: dict) -> bool:
    return entity.stage(record) not in ("planned", "retired")


def _days_until(value: object, now: float) -> int | None:
    try:
        return (date.fromisoformat(str(value)) - date.fromtimestamp(now)).days
    except ValueError:
        return None


def _when(days: int) -> str:
    if days == 0:
        return "today"
    if days > 0:
        return f"in {plural(days, 'day')}"
    return f"overdue by {plural(-days, 'day')}"


def _add_months(day: date, months: int) -> date:
    """The same day of a later month, or its last day: 31 January, 28 February."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def _renewals(value: str, now: float) -> list[dict[str, str]]:
    """The dates the Renew button offers, counted from the date that is stored."""
    last = date.fromisoformat(value)
    choices = [("Today", date.fromtimestamp(now))] + [
        (name, _add_months(last, months))
        for name, months in (
            ("Month", 1),
            ("Quarter", 3),
            ("Half year", 6),
            ("Year", 12),
        )
    ]
    return [
        {
            "name": name,
            "value": day.isoformat(),
            "hint": f"{long_date(datetime(day.year, day.month, day.day))}, "
            f"{_when((day - date.fromtimestamp(now)).days)}",
        }
        for name, day in choices
    ]


def _dates(records: Records, now: float) -> Iterable[Check]:
    """Handover dates that are near or past, and date fields only partly filled in."""
    check = Check(
        "dates",
        "Dates",
        f"Renewals and other handover dates that are past or within {DATES_AHEAD} days.",
    )
    due = []
    for entity_type, items in records.items():
        section = schema.get_entity(entity_type).sections.get("handover")
        fields = section.fields.values() if section else []
        for f in (f for f in fields if f.type == FieldType.DATE):
            empty = sum(not r.get(f.name) for r in items)
            if 0 < empty < len(items):
                check.hints.append(
                    {
                        "text": f"{_noun(entity_type, empty)} "
                        f"{'has' if empty == 1 else 'have'} no date for “{f.label}”.",
                        "href": f"/inventory/{entity_type}?_show={f.name}",
                    }
                )
            for r in items:
                days = _days_until(r.get(f.name), now)
                if days is None:
                    continue
                check.total += 1
                if days <= DATES_AHEAD:
                    text = f"{f.label}: {_when(days)}"
                    task = _task(entity_type, r, text, f.name, days < 0)
                    if not task["managed"]:
                        task["renew"] = _renewals(str(r[f.name]), now)
                    due.append((days, task))
    check.tasks = [task for _, task in sorted(due, key=lambda d: d[0])]
    yield check


def _collected(records: Records, now: float) -> Iterable[Check]:
    """Records a sync no longer finds, and records nobody has described."""
    if not schema.collectors:
        return
    missing = Check(
        "missing",
        "Missing",
        "Collected records that the last sync no longer found.",
    )
    described = Check(
        "descriptions",
        "Descriptions",
        "Collected records that nobody has described yet.",
    )
    for entity_type in dict.fromkeys(c.entity for c in schema.collectors.values()):
        for r in records.get(entity_type, []):
            if not r.get("_source"):
                continue
            status = record_status(entity_type, r)
            collector = schema.collectors.get(r["_source"]["source"])
            missing.total += 1
            if since := status["missing_since"]:
                text = f"Missing since a sync {ago(since, now)}"
                missing.tasks.append(
                    _task(entity_type, r, text, urgent=True, delete=True)
                )
            if collector and collector.documentation:
                described.total += 1
                if status["undocumented"]:
                    # The first field that counts as "described" for its collector
                    fix = collector.documentation[0]
                    described.tasks.append(
                        _task(entity_type, r, _known(entity_type, r), fix)
                    )
    yield missing
    yield described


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


def _failing_needs(
    name: str, r: dict, needs: list[FieldDef], by_id: dict, outage: bool
) -> Iterable[dict]:
    """What the record needs and is on its way out, or (with `outage`) not there."""
    stage = schema.get_entity(name).stage(r)
    for f in needs:
        targets = _targets(f, r.get(f.name))
        for other, needed in filter(None, map(by_id.get, targets)):
            is_now = other.stage(needed)
            if outage and record_status(other.name, needed)["missing_since"]:
                is_now = "missing"
            # Two that are on their way out together are fine.
            if is_now in ("retired", "missing") or (
                is_now == "deprecated" and stage != "deprecated"
            ):
                text = f"{f.label}: {_row(other.name, needed)['name']} is {is_now}"
                yield _task(name, r, text, f.name, is_now != "deprecated")


def _outage_gaps(
    name: str, r: dict, needs: list[FieldDef], answers: Iterable[FieldDef]
) -> Iterable[dict]:
    """What is not said about an outage."""
    if needs and not any(r.get(f.name) for f in needs):
        yield _task(name, r, "Not linked to what it needs", needs[0].name)
    for f in answers:
        if not r.get(f.name):
            yield _task(name, r, f"No answer to “{f.label}”", f.name)


def _retirement(name: str, r: dict, now: float) -> Iterable[dict]:
    """A retirement date that is near or past, and no successor in sight."""
    entity = schema.get_entity(name)
    days = _days_until(r.get("retirement_date"), now)
    if days is not None and days <= DATES_AHEAD:
        yield _task(name, r, f"Retirement: {_when(days)}", "status", days < 0)
    successor = entity.successor
    if entity.stage(r) == "deprecated" and successor and not r.get(successor.name):
        yield _task(name, r, "Deprecated without a successor", successor.name)


def _lifecycle(records: Records, now: float) -> Iterable[Check]:
    """Stages that contradict each other, and one check per type with an outage
    section: what people use has to rest on something that is still there."""
    stages = Check(
        "lifecycle",
        "Lifecycle",
        "Things in use that depend on something deprecated or retired, retirement "
        "dates that are near or past, and deprecated records without a successor.",
    )
    by_id = {
        (name, r["id"]): (schema.get_entity(name), r)
        for name, items in records.items()
        for r in items
    }
    staged = False
    outages = []
    for name, items in records.items():
        entity = schema.get_entity(name)
        needs = need_fields(schema, entity)
        life = entity.sections.get("lifecycle_status")
        has_life = bool(life and life.predefined)
        staged = staged or has_life
        outage = entity.sections.get("outage")
        check, answers = stages, None
        if outage and outage.predefined:
            answers = outage.fields.values()
            check = Check(
                f"outage-{name}",
                entity.plural,
                "Each one needs its dependencies, all of them still there, and "
                "something to do instead while it is down.",
            )
            outages.append(check)
        elif not has_life and not needs:
            continue
        for r in items:
            check.total += 1
            if not _in_use(entity, r):
                continue
            check.tasks += _failing_needs(name, r, needs, by_id, answers is not None)
            if answers is not None:
                check.tasks += _outage_gaps(name, r, needs, answers)
            if has_life:
                check.tasks += _retirement(name, r, now)
    if staged:
        yield stages
    yield from outages


def _shown(value: object) -> str:
    return ("Yes" if value else "No") if isinstance(value, bool) else str(value)


def _coverage(records: Records) -> Iterable[Check]:
    """The links the schema's `checks: coverage:` asks for."""
    for rule in schema.coverage:
        entity = schema.get_entity(rule.entity)
        source = schema.get_entity(rule.source)
        link = source.fields[rule.field]
        covered = {
            target
            for r in records.get(source.name, [])
            if _in_use(source, r)
            for target in _targets(link, r.get(link.name))
        }
        only = ", ".join(
            f"{entity.fields[k].label}: {_shown(v)}" for k, v in rule.where.items()
        )
        check = Check(
            f"coverage-{entity.name}-{source.name}-{link.name}",
            rule.label,
            f"{entity.plural} that no {source.label.lower()} "
            f"lists under “{link.label}”." + (f" Only {only}." if only else ""),
        )
        for r in records.get(entity.name, []):
            if not _in_use(entity, r) or not all(
                _matches(r.get(k), v, entity.fields[k]) for k, v in rule.where.items()
            ):
                continue
            check.total += 1
            if (entity.name, r["id"]) not in covered:
                text = f"No {source.label.lower()}"
                check.tasks.append(
                    _task(entity.name, r, text, link=link, source=source)
                )
        yield check


def _assessments(records: Records, now: float) -> Iterable[Check]:
    """For each assessment type with `every`: what is due for a new one."""
    today = date.fromtimestamp(now)
    for name, entity in schema.entities.items():
        trait = entity.assessment
        if not trait or not trait.every:
            continue
        subject = entity.fields[Assessment.SUBJECT]
        last: dict[tuple[str, int], date] = {}
        for r in records.get(name, []):
            if day := assessed_on(r):
                for key in _targets(subject, r.get(subject.name)):
                    last[key] = max(day, last.get(key, day))
        word = entity.label.lower()
        if trait.of == "*":
            # Only what somebody has assessed before: not everything must be.
            about = f"Records whose last {word} is older than {trait.every} days."
            wanted = [
                (kind, r)
                for kind, items in records.items()
                if schema.can_be_assessed(kind)
                for r in items
                if (kind, r["id"]) in last
            ]
        else:
            about = (
                f"{schema.get_entity(trait.of).plural} with no {word}, or none in "
                f"the last {plural(trait.every, 'day')}."
            )
            wanted = [(trait.of, r) for r in records.get(trait.of, [])]
        check = Check(f"assessment-{name}", entity.plural, about)
        for kind, r in wanted:
            if not _in_use(schema.get_entity(kind), r):
                continue
            check.total += 1
            day = last.get((kind, r["id"]))
            late = (today - due_date(trait.every, day)).days if day else 0
            if day and late <= 0:
                continue
            text = f"{entity.label}: {_when(-late)}" if day else f"No {word} yet"
            ref = f"homebase://{kind}/{r['id']}" if trait.of == "*" else r["id"]
            check.tasks.append(
                _task(
                    kind,
                    r,
                    text,
                    urgent=late > trait.every,
                    assess=f"/inventory/{name}/new?{urlencode({subject.name: ref})}",
                    action=f"New {word}",
                )
            )
        yield check


def _reviews(records: Records, docs: list[dict], now: float) -> Iterable[Check]:
    check = Check(
        "reviews",
        "Reviews",
        f"Documents and records not reviewed for {plural(schema.review_days, 'day')}. "
        "Read it, correct it, then mark it as reviewed.",
    )

    def overdue(item: dict) -> str | None:
        """Why this needs a review. Never reviewed counts from when it was made."""
        check.total += 1
        days = _days_until(item.get("last_reviewed"), now)
        if days is not None:
            text = f"Last reviewed {plural(-days, 'day')} ago"
        elif created := item.get("_created"):
            days = int((created - now) // 86400) + 1
            text = f"Never reviewed, written {ago(created, now)}"
        else:
            return "Never reviewed"
        return text if -days > schema.review_days else None

    for doc in docs:
        if text := overdue(doc):
            entry = document_entry(doc)
            check.tasks.append(
                {
                    "ref": entry["link"],
                    "name": entry["name"],
                    "href": entry["url"],
                    "icon": entry["icon"],
                    "color": entry["color"],
                    "text": text,
                    "urgent": False,
                    "review": f"/api/document/{doc['id']}",
                    "value": doc.get("last_reviewed"),
                }
            )
    for name, items in records.items():
        entity = schema.get_entity(name)
        section = entity.sections.get("review")
        if not section or not section.predefined:
            continue
        for r in items:
            if _in_use(entity, r) and (text := overdue(r)):
                task = _task(name, r, text, "last_reviewed")
                if not task["managed"]:
                    task["review"] = f"/api/inventory/{name}/{r['id']}"
                check.tasks.append(task)
    yield check


def _syncs(syncs: list[dict], now: float) -> Iterable[Check]:
    if not schema.collectors and not syncs:
        return
    check = Check(
        "syncs", "Syncs", "Every host reports regularly and without warnings."
    )
    check.total = len(syncs)
    if not syncs:
        check.tasks.append(
            {
                "ref": "syncs",
                "urgent": False,
                "icon": "refresh-cw",
                "text": "Nothing has been synced yet. Run this on a Docker host:",
                "command": f"homebase sync {next(iter(schema.collectors))}",
            }
        )
    for row in syncs:
        collector = schema.collectors.get(row["source"])
        who = f"{row['host']} ({row['source']})"
        heard = ago(row["last_synced"], now)
        count = row.get("count", 0)
        things = _noun(collector.entity, count) if collector else plural(count, "item")
        check.notes.append(f"{who}: synced {heard}, {things}")
        base = {
            "ref": who,
            "href": f"/inventory/{collector.entity}" if collector else None,
        }
        if now - row["last_synced"] > SYNC_STALE:
            check.tasks.append(
                {
                    **base,
                    "urgent": True,
                    "icon": "unplug",
                    "text": f"{who} was last heard from {heard}. "
                    f"Run this on {row['host']}:",
                    "command": f"homebase sync {row['source']}",
                }
            )
        if warnings := row.get("warnings"):
            text = f"{who}: {plural(len(warnings), 'warning')} in the last sync"
            check.tasks.append(
                {
                    **base,
                    "urgent": False,
                    "icon": "triangle-alert",
                    "text": text,
                    "details": warnings,
                }
            )
    yield check


def _copy(docs: list[dict], exported: float | None, now: float) -> Iterable[Check]:
    check = Check(
        "copy",
        "PDF copy",
        "A recent copy of the handbook outside the server, for when it is off.",
        total=1,
    )
    if exported is not None:
        check.notes.append(f"Last export {ago(exported, now)}")
    if exported is None or now - exported > EXPORT_STALE:
        when = "never been made" if exported is None else "not been made lately"
        check.tasks.append(
            {
                "ref": "copy",
                "urgent": False,
                "icon": "file-down",
                "text": f"A PDF copy has {when}.",
                "command": "homebase export handbook.pdf",
                "pdf": any(d.get("handbook") for d in docs),
            }
        )
    yield check


def run(
    records: Records,
    docs: list[dict],
    syncs: list[dict],
    exported: float | None,
    now: float,
) -> list[Check]:
    """Every check that makes sense for this schema: urgent ones first, then the
    other open ones, then what is fine."""
    checks = [
        *_dates(records, now),
        *_collected(records, now),
        *_lifecycle(records, now),
        *_coverage(records),
        *_assessments(records, now),
        *_reviews(records, docs, now),
        *_syncs(syncs, now),
        *_copy(docs, exported, now),
    ]
    for check in checks:
        check.tasks.sort(key=lambda t: not t["urgent"])
    order = ("bad", "warn", "good", "none")
    return sorted(checks, key=lambda c: order.index(c.state))


def current() -> list[Check]:
    # ponytail: reads every table each time, as the start page always did. Fine
    # for a few thousand records.
    with db.lock:
        return run(
            {name: db.table(name).all() for name in schema.entities},
            db.docs.all(),
            sorted(db.syncs.all(), key=lambda r: (r["host"], r["source"])),
            last_export(),
            time.time(),
        )


def headline(checks: list[Check]) -> str:
    tasks = sum(len(c.tasks) for c in checks)
    urgent = sum(len(c.urgent) for c in checks)
    if not tasks:
        return "Everything looks up to date"
    if urgent:
        return f"{urgent} urgent" + (
            f", {tasks - urgent} more open" if tasks > urgent else ""
        )
    return f"{tasks} open, none urgent"


@router.get("/checks", response_class=HTMLResponse)
def html_checks(request: Request, only: str | None = None):
    checks = current()
    if only is not None:
        checks = [c for c in checks if c.key == only]
        if not checks:
            raise HTTPException(404, "There is no such check")
    return templates.TemplateResponse(
        request,
        "checks.html",
        {
            **_base_context(request=request),
            "checks": checks,
            "headline": headline(checks),
            "only": only,
            "limit": None if only else SHOW,
        },
    )

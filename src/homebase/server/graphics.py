"""Charts: a {{chart ...}} line drawn from current inventory data, and the charts
of the start page.

Everything is HTML and inline SVG made here, without JavaScript, so a chart works
in documents, in the handbook, on paper and in the PDF. templates/blocks/
chart.html draws what this module works out; static/graphics.css colours it.
"""

import math
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from markupsafe import Markup

from homebase.core.config import db, schema, templates
from homebase.core.schema import EntityDef, FieldDef, FieldType
from homebase.server.blocks import (
    CHART_COLORS,
    _plain,
    _record_name,
    long_date,
    render_block,
    validate_block,
)
from homebase.server.doctext import _as_text, parse_command
from homebase.server.helpers import (
    DATES_AHEAD,
    Href,
    _resolve_relation,
    filter_records,
    page_href,
)

router = APIRouter()

NOT_ANSWERED = "Not answered"
DATES = (FieldType.DATE, FieldType.DATETIME)
# Light values as SVG attributes, for renderers that do not apply our CSS to SVG.
# The first eight are the series colours, in this order; see static/graphics.css.
PALETTE = {
    "s1": "#257de0",
    "s2": "#008a17",
    "s3": "#f2a600",
    "s4": "#7a68b8",
    "s5": "#e87ab8",
    "s6": "#f47230",
    "s7": "#00b894",
    "s8": "#ec4647",
    "other": "#8a8a85",
    "na": "#c9c9c4",
    # One series needs no identity colour: the calmer accent of the app.
    "accent": "#3a5ccc",
}
# How many named groups each form shows unless limit: says otherwise, and at most.
LIMITS = {"bar": (12, 200), "column": (12, 24), "donut": (6, 8)}
MAX_SERIES = 6


def fmt(value: float | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{int(value):,}"


def _number(value: object) -> float | None:
    """A stored number; anything damaged counts as not answered."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and abs(value) < 1e15 else None


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _series(color: str | None) -> str:
    """The colour slot color: names; without one, the accent."""
    return f"s{CHART_COLORS.index(color) + 1}" if color else "accent"


def _hidden(found: list, shown: list) -> list[str]:
    more = len(found) - len(shown)
    return [f"{more} more not shown. Raise limit: to see them."] if more else []


def _empty(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


# --- Grouping ---


def _keys(fdef: FieldDef, record: dict, period: str) -> list[tuple]:
    """(key, label, filter value, record URL parts) for one record; [] unanswered."""
    value = record.get(fdef.name)
    if _empty(value):
        return []
    values = value if isinstance(value, list) else [value]
    found = {}
    for one in values:
        if _empty(one):
            continue
        link, target = None, None
        if fdef.type == FieldType.RELATION:
            label, kind, number = _resolve_relation(fdef.target or "*", one)
            key: object = (kind, number) if kind else str(one)
            if kind:
                link, target = one, (kind, number)
        elif fdef.type == FieldType.BOOLEAN and isinstance(one, bool):
            key = label = "Yes" if one else "No"
            link = one
        elif fdef.type in DATES:
            day = _day(one)
            if day is None:
                key = label = str(one)
            elif period == "year":
                key = label = f"{day.year:04}"
            else:
                key, label = f"{day.year:04}-{day.month:02}", f"{day:%b %Y}"
        else:
            key = label = _plain(one)
            link = one
        found[key] = (key, label, link, target)
    return list(found.values())


def _grouped(fdef: FieldDef, records: list[dict], period: str = "month"):
    """(groups by key, records without an answer)."""
    groups: dict = {}
    unanswered = []
    for record in records:
        keys = _keys(fdef, record, period)
        if not keys:
            unanswered.append(record)
        for key, label, link, target in keys:
            group = groups.setdefault(
                key,
                {
                    "key": key,
                    "label": label,
                    "link": link,
                    "target": target,
                    "records": [],
                },
            )
            group["records"].append(record)
    return groups, unanswered


def _order(fdef: FieldDef, key: object) -> int | None:
    """The place a value has in the schema, so it keeps its place and colour."""
    if fdef.type == FieldType.ENUM and key in fdef.options:
        return fdef.options.index(str(key))
    if fdef.type == FieldType.BOOLEAN and key in ("Yes", "No"):
        return ("Yes", "No").index(str(key))
    return None


def _slot(entity: EntityDef, fdef: FieldDef, key: object, period: str) -> str:
    """The colour of a value: the same in every chart of the field.

    By its place in the schema, else among all values the records have, so that
    neither a filter nor a missing value repaints the others.
    """
    order = _order(fdef, key)
    if order is None:
        records = db.table(entity.name).all()
        keys = {k[0] for r in records for k in _keys(fdef, r, period)}
        ordered = sorted(keys, key=lambda k: (len(str(k)), str(k)))  # ids in order
        order = ordered.index(key) if key in ordered else 0
    return f"s{order % 8 + 1}"


def _distinct(groups: list[dict]) -> None:
    """With more than eight values two can meet in one chart: take a free colour."""
    used: set[str] = set()
    for group in groups:
        free = (f"s{n}" for n in range(1, 9) if f"s{n}" not in used)
        if group["slot"] in used:
            group["slot"] = next(free, group["slot"])
        used.add(group["slot"])


# --- What a chart shows when the line does not say ---


def _life_fields(entity: EntityDef, item: dict) -> tuple:
    """(start, end, colour) fields of a lifecycle chart; any of them may be None.

    Taken by type from the schema's lifecycle_status section, else from all
    fields of the record type: first date to last date, coloured by the first
    enum.
    """
    section = entity.sections.get("lifecycle_status")
    own = list(section.fields.values()) if section else []
    review = entity.sections.get("review")  # says nothing about the thing itself
    dates = [f for f in own if f.type in DATES] or [
        f
        for f in entity.fields.values()
        if f.type in DATES and not (review and f.name in review.fields)
    ]
    enum = next(
        (f for f in [*own, *entity.fields.values()] if f.type == FieldType.ENUM), None
    )
    start = entity.fields.get(item.get("from", ""))
    end = entity.fields.get(item.get("to", ""))
    start = start or next((f for f in dates if f is not end), None)
    end = end or next((f for f in reversed(dates) if f is not start), None)
    by = item.get("by")
    return start, end, entity.fields[by.partition("/")[0]] if by else enum


def _date_fields(entity: EntityDef) -> list[FieldDef]:
    """Handover dates first: those are the ones that fall due, such as renewals."""
    fields = [f for f in entity.fields.values() if f.type in DATES]
    due = _due_fields(entity)
    return sorted(fields, key=lambda f: f.name not in due)


def _due_fields(entity: EntityDef) -> set[str]:
    section = entity.sections.get("handover")
    return set(section.fields) if section else set()


def _default_by(entity: EntityDef, records: list[dict], form: str | None) -> str | None:
    def filled(f: FieldDef) -> int:
        return len({k[0] for r in records for k in _keys(f, r, "month")})

    listed = sorted(
        entity.fields.values(), key=lambda f: f.name not in entity.list_columns
    )
    if form == "timeline":
        dates = _date_fields(entity)
        return next(
            (f.name for f in dates if filled(f)), dates[0].name if dates else None
        )
    if form == "map":
        relations = sorted(
            (f for f in listed if f.type == FieldType.RELATION),
            key=lambda f: (f.target == "*", f is entity.successor),
        )
        return next(
            (f.name for f in relations if filled(f)),
            relations[0].name if relations else None,
        )
    kinds = (
        FieldType.ENUM,
        FieldType.RELATION,
        FieldType.BOOLEAN,
        FieldType.TAGS,
        FieldType.STRING,
    )
    candidates = [
        f
        for kind in kinds
        for f in listed
        if f.type == kind and f.name != entity.display_field
    ]
    counts = {f.name: filled(f) for f in candidates}
    # Telling groups apart: more than one, and not one per record.
    for wanted in (lambda n: 1 < n < max(len(records), 3), lambda n: n > 0):
        for f in candidates:
            if wanted(counts[f.name]):
                return f.name
    return candidates[0].name if candidates and form else None


# --- One chart ---


class _Chart:
    """What every form needs: the records, how to count them and where to link."""

    def __init__(self, item: dict, href: Href):
        self.item = item
        self.href = href
        self.entity = schema.get_entity(item["entity"])
        self.records = filter_records(item["entity"], item["where"])
        self.kind = "avg" if "avg" in item else "sum" if "sum" in item else "count"
        name = item.get("sum") or item.get("avg")
        self.measured = self.entity.fields[name] if name else None
        self._choose()

    def _choose(self) -> None:
        """The form and the fields it draws, filled in where the line says nothing."""
        item, spec = self.item, self.item.get("by")
        form = item.get("form")
        if form is None and spec is None:
            spec = _default_by(self.entity, self.records, None)
            form = "bar" if spec else "number"
        elif form is None:
            form = "bar"
        elif spec is None and form != "number":
            spec = _default_by(self.entity, self.records, form)
        self.start = self.end = None
        if form == "lifecycle":
            self.start, self.end, colour = _life_fields(self.entity, item)
            spec = colour.name if colour else None
        self.form, self.spec = form, spec
        name, _, period = (spec or "").partition("/")
        self.by_name = name
        self.by = self.entity.fields.get(self.by_name)
        self.period = period or "month"

    def value(self, records: list[dict]) -> float | None:
        if self.measured is None:
            return len(records)
        numbers = [
            n for r in records if (n := _number(r.get(self.measured.name))) is not None
        ]
        if not numbers:
            return None
        total = sum(numbers)
        return total / len(numbers) if self.kind == "avg" else total

    def what(self, by: FieldDef | None) -> str:
        """The title when none is given."""
        if self.measured:
            word = "Average" if self.kind == "avg" else "Total"
            text = f"{word} {self.measured.label}"
        else:
            text = self.entity.plural
        return f"{text} by {by.label}" if by else text

    def missing_note(self) -> list[str]:
        if not self.measured:
            return []
        missing = sum(_number(r.get(self.measured.name)) is None for r in self.records)
        if not missing:
            return []
        noun = self.entity.label if missing == 1 else self.entity.plural
        return [
            f"{missing} {noun.lower()} without {self.measured.label} "
            f"{'is' if missing == 1 else 'are'} not counted."
        ]

    def list_url(self, field: str | None = None, value: object = None) -> str | None:
        """The filtered list behind a number. Only in the app: readers have none."""
        if self.href is not page_href or self.entity.junction:
            return None
        where = dict(self.item["where"])
        if field:
            if value is None:
                return None
            where[field] = value
        query = urlencode({k: _as_text(v) for k, v in where.items()})
        return f"/inventory/{self.entity.name}" + (f"?{query}" if query else "")

    def record_url(self, record: dict) -> str | None:
        return self.href(self.entity.name, record["id"])


def _number_form(chart: _Chart) -> dict:
    value = chart.value(chart.records)
    plural = chart.entity.plural.lower()
    noun = chart.entity.label.lower() if len(chart.records) == 1 else plural
    label = chart.what(None) + f" of {len(chart.records)} {noun}"
    if not chart.measured:
        label = noun
    return {
        "number": fmt(value),
        "label": label,
        "url": chart.list_url(),
        "say": f"{fmt(value)} {label}",
        "notes": chart.missing_note(),
    }


def _bars(chart: _Chart) -> dict:
    """bar, column and donut: groups of records, each with one value."""
    by = chart.by
    assert by
    default, most = LIMITS[chart.form]
    limit = min(chart.item.get("limit", default), most)
    groups, unanswered = _grouped(by, chart.records, chart.period)
    for group in groups.values():
        group["value"] = chart.value(group["records"])
    over_time = by.type in DATES and not chart.item.get("sort")
    arrange = _in_time if over_time else _ranked
    named = arrange(chart, list(groups.values()), limit)
    if unanswered:
        named.append(_rest(chart, NOT_ANSWERED, unanswered) | {"slot": "na"})
    _colour_and_link(chart, named)

    notes = chart.missing_note()
    if by.type in (FieldType.TAGS, FieldType.LIST) or by.many:
        notes.append(f"A record with several of “{by.label}” counts in each.")
    data: dict = {"groups": named, "notes": notes, "series": []}
    if "split" in chart.item:
        _split(chart, named, data)
    said = ", ".join(f"{g['label']} {g['text']}" for g in named)
    data["say"] = f"{chart.item.get('title') or chart.what(by)}: {said}."
    return data


def _once(groups: list[dict]) -> list[dict]:
    """The records of several groups, each of them once."""
    return list({r["id"]: r for g in groups for r in g["records"]}.values())


def _in_time(chart: _Chart, groups: list[dict], limit: int) -> list[dict]:
    """Oldest first; what does not fit is added up as "Earlier"."""
    groups.sort(key=lambda g: str(g["key"]))
    groups = _fill_periods(chart, groups, limit)
    if len(groups) <= limit:
        return groups
    early = _rest(chart, "Earlier", _once(groups[: len(groups) - limit]))
    return [early, *groups[len(groups) - limit :]]


def _ranked(chart: _Chart, groups: list[dict], limit: int) -> list[dict]:
    """Largest first, or by name, or as the schema lists the values."""
    by, sort = chart.by, chart.item.get("sort")
    assert by

    def size(group: dict) -> float:
        return -math.inf if group["value"] is None else group["value"]

    groups.sort(key=lambda g: str(g["label"]).casefold())
    if sort != "name":
        groups.sort(key=size, reverse=True)
        if not sort and by.type in (FieldType.ENUM, FieldType.BOOLEAN):
            groups.sort(key=lambda g: _order(by, g["key"]) or 0)
    if len(groups) <= limit:
        return groups
    keep = {g["key"] for g in sorted(groups, key=size, reverse=True)[:limit]}
    rest = [g for g in groups if g["key"] not in keep]
    other = _rest(chart, f"Other ({len(rest)})", _once(rest))
    return [g for g in groups if g["key"] in keep] + [other]


def _colour_and_link(chart: _Chart, groups: list[dict]) -> None:
    by = chart.by
    assert by
    color = _series(chart.item.get("color"))
    for group in groups:
        if chart.form == "donut":
            group.setdefault(
                "slot", _slot(chart.entity, by, group["key"], chart.period)
            )
        else:
            group.setdefault("slot", color)
        url = chart.list_url(by.name, group["link"])
        group["url"] = url
        group["value_url"] = url
        if group["target"]:
            group["url"] = chart.href(*group["target"])
        group["text"] = fmt(group["value"])
    if chart.form == "donut":
        _distinct([g for g in groups if g["slot"].startswith("s")])


def _rest(chart: _Chart, label: str, records: list[dict]) -> dict:
    return {
        "key": label,
        "label": label,
        "link": None,
        "target": None,
        "records": records,
        "value": chart.value(records),
        "slot": "other",
    }


def _fill_periods(chart: _Chart, groups: list[dict], limit: int) -> list:
    """Months or years without records show as zero, so that time is not squeezed."""
    by_key = {g["key"]: g for g in groups}
    keys = [str(k) for k in by_key]
    try:
        if chart.period == "year":
            first, last = int(keys[0]), int(keys[-1])
            wanted = [(f"{y:04}", f"{y:04}") for y in range(first, last + 1)]
        else:
            start, end = (date.fromisoformat(f"{k}-01") for k in (keys[0], keys[-1]))
            months = range(start.year * 12 + start.month - 1, end.year * 12 + end.month)
            days = [date(m // 12, m % 12 + 1, 1) for m in months[: limit + 1]]
            wanted = [(f"{d.year:04}-{d.month:02}", f"{d:%b %Y}") for d in days]
    except IndexError, ValueError:  # nothing to fill, or a damaged date among them
        return groups
    # Only when everything fits: a gap of years would push all records out.
    if len(wanted) > limit or not set(keys) <= {k for k, _ in wanted}:
        return groups
    return [
        by_key.get(key) or _no_slot(_rest(chart, label, [])) | {"key": key}
        for key, label in wanted
    ]


def _no_slot(group: dict) -> dict:
    """An empty month is coloured like the others, not like "Other"."""
    del group["slot"]
    return group


def _split(chart: _Chart, groups: list[dict], data: dict) -> None:
    """Parts of each bar by a second field."""
    if chart.form not in ("bar", "column"):
        raise ValueError("Only bar and column charts can be split. Remove split:.")
    if chart.kind == "avg":
        raise ValueError("Averages cannot be stacked. Use sum: or remove split:.")
    name, _, period = chart.item["split"].partition("/")
    by = chart.entity.fields[name]
    found, _unanswered = _grouped(by, chart.records, period or "month")
    keys = sorted(found, key=lambda k: -len(found[k]["records"]))
    keys.sort(key=lambda k: (_order(by, k) or 0, str(k) if by.type in DATES else ""))
    named = keys[:MAX_SERIES]
    series = [
        {
            "key": k,
            "label": found[k]["label"],
            "slot": _slot(chart.entity, by, k, period or "month"),
        }
        for k in named
    ]
    _distinct(series)
    series += [{"key": "other", "label": "Other", "slot": "other"}] * (
        len(keys) > len(named)
    )
    series.append({"key": None, "label": NOT_ANSWERED, "slot": "na"})

    used = set()
    for group in groups:
        parts: dict = {}
        for record in group["records"]:
            own = [k[0] for k in _keys(by, record, period or "month")]
            # One segment per record, so that the parts add up to the bar.
            first = next((k for k in named if k in own), "other" if own else None)
            parts.setdefault(first, []).append(record)
        group["parts"] = []
        for index, one in enumerate(series):
            if value := chart.value(parts.get(one["key"], [])):
                group["parts"].append(one | {"value": value, "text": fmt(value)})
                used.add(index)
    data["series"] = [s for i, s in enumerate(series) if i in used]


def _place(groups: list[dict], vertical: bool) -> None:
    """Geometry of bars in percent of the plot, from a shared zero line."""
    values = [p["value"] for g in groups for p in g.get("parts", ())]
    values += [g["value"] or 0 for g in groups]
    low, high = min(0, *values), max(0, *values)
    span = (high - low) or 1
    zero = -low / span * 100
    for group in groups:
        offset = zero
        shapes = []
        for part in group.get("parts") or [group]:
            value = part["value"] or 0
            length = abs(value) / span * 100
            start = offset if value >= 0 else offset - length
            if "parts" in group:
                offset += length
            if vertical:
                start = 100 - start - length
            if length:
                shapes.append(
                    {
                        "at": round(start, 2),
                        "size": round(max(length, 0.6), 2),
                        "slot": part["slot"],
                        "negative": value < 0,
                    }
                )
        group["shapes"] = shapes
        group["zero"] = round(100 - zero if vertical else zero, 2)


def _arc(start: float, end: float) -> str:
    """A ring segment between two fractions of a turn, from twelve o'clock."""

    def point(turn: float, radius: int) -> str:
        angle = 2 * math.pi * turn
        x, y = 60 + radius * math.sin(angle), 60 - radius * math.cos(angle)
        return f"{x:.2f} {y:.2f}"

    large = int(end - start > 0.5)
    return (
        f"M{point(start, 56)}A56 56 0 {large} 1 {point(end, 56)}"
        f"L{point(end, 38)}A38 38 0 {large} 0 {point(start, 38)}Z"
    )


def _donut(chart: _Chart, data: dict) -> None:
    by = chart.by
    assert by
    if chart.kind == "avg":
        raise ValueError("A donut shows parts of a whole, not averages. Use as:bar.")
    if by.many or by.type in (FieldType.TAGS, FieldType.LIST):
        raise ValueError(
            f"A donut shows parts of a whole, but one record can have several of "
            f"“{by.label}”. Use as:bar."
        )
    values = [g["value"] or 0 for g in data["groups"]]
    if min(values) < 0:
        raise ValueError("A donut cannot show negative amounts. Use as:bar.")
    total = sum(values)
    if not total:
        raise ValueError("Everything adds up to 0, so there is nothing to draw.")
    at = 0.0
    slices = []
    for number, group in enumerate(data["groups"], start=1):
        share = (group["value"] or 0) / total
        group["share"] = f"{share:.0%}" if share >= 0.005 else "<1%"
        group["number"] = number
        if not share:
            continue
        # A full circle cannot be one arc: its ends would be the same point.
        ends = [at, at + share / 2, at + share] if share > 0.99 else [at, at + share]
        paths = [_arc(a, b) for a, b in zip(ends, ends[1:])]
        middle = 2 * math.pi * (at + share / 2)
        slices.append(
            {
                "paths": paths,
                "slot": group["slot"],
                "number": number if share >= 0.05 else None,
                "x": round(60 + 47 * math.sin(middle), 2),
                "y": round(60 - 47 * math.cos(middle), 2),
            }
        )
        at += share
    data["slices"] = slices
    data["gaps"] = len(slices) > 1
    data["total"] = fmt(total)
    data["unit"] = (
        chart.measured.label
        if chart.measured
        else (chart.entity.label if total == 1 else chart.entity.plural).lower()
    )


def _timeline(chart: _Chart) -> dict:
    by = chart.by
    assert by
    today = date.today()
    dated = []
    unanswered = []
    for record in chart.records:
        day = _day(record.get(by.name))
        if day is None:
            unanswered.append(record)
        else:
            dated.append((day, _record_name(chart.entity, record), record))
    limit = chart.item.get("limit", 12)
    shown = sorted(dated, key=lambda d: (abs((d[0] - today).days), d[1]))[:limit]
    shown.sort(key=lambda d: (d[0], d[1].casefold()))
    days = [d for d, _, _ in shown] + [today]
    low = min(days)
    span = (max(days) - low).days or 1

    def position(day: date) -> float:
        return round(3 + 94 * (day - low).days / span, 2)

    due = by.name in _due_fields(chart.entity)
    color = _series(chart.item.get("color"))
    rows = []
    for day, name, record in shown:
        ahead = (day - today).days
        count = abs(ahead)
        unit = "day" if count == 1 else "days"
        state = "ahead" if ahead >= 0 else "overdue" if due else "past"
        when = (
            "today"
            if ahead == 0
            else f"in {count} {unit}"
            if ahead > 0
            else f"overdue by {count} {unit}"
            if due
            else f"{count} {unit} ago"
        )
        rows.append(
            {
                "name": name,
                "url": chart.record_url(record),
                "date": long_date(day),  # type: ignore[arg-type]
                "when": when,
                "at": position(day),
                "state": state,
                "slot": color,
            }
        )
    notes = []
    if len(dated) > len(shown):
        notes.append(f"{len(dated) - len(shown)} more, further from today, not shown.")
    said = ", ".join(f"{r['name']} {r['date']}, {r['when']}" for r in rows)
    return {
        "rows": rows,
        "today": position(today),
        "today_text": long_date(today),  # type: ignore[arg-type]
        "unanswered": _names(chart, unanswered),
        "notes": notes,
        "say": f"{chart.what(None)}, {by.label}. {said or 'No dates yet'}.",
    }


def _short(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _ticks(low: date, high: date) -> list[tuple[date, str]]:
    """A few round years or months inside the axis."""
    if (high - low).days > 730:
        step = max(1, math.ceil((high.year - low.year) / 5))
        years = range(low.year + 1, high.year + 1, step)
        return [(date(y, 1, 1), str(y)) for y in years]
    first = low.year * 12 + low.month
    last = high.year * 12 + high.month - 1
    # Few enough that "Dec 2026" and "Jan 2027" do not meet on a phone.
    step = next(s for s in (2, 3, 6, 12) if (last - first) / s < 4)
    found = [date(m // 12, m % 12 + 1, 1) for m in range(first, last + 1)]
    return [(d, f"{d:%b %Y}") for d in found if (d.month - 1) % step == 0]


def _life_phrase(start: date | None, end: date | None, today: date) -> tuple:
    """(state, what to notice, the dates) for one record with at least one date."""
    if start and end and end < start:
        dates = f"{_short(start)} – {_short(end)}"
        return "reversed", "ends before it starts", dates
    if end is None:
        assert start
        word = "from" if start > today else "since"
        return "open", "", f"{word} {_short(start)}"
    dates = f"{_short(start)} – {_short(end)}" if start else f"until {_short(end)}"
    days = (end - today).days
    if days < 0:
        return "ended", "ended", dates
    if days <= DATES_AHEAD:
        left = "today" if days == 0 else f"in {days} day{'' if days == 1 else 's'}"
        return "soon", f"ends {left}", dates
    return "running", "", dates


def _lifecycle(chart: _Chart) -> dict:
    start_field, end_field, by = chart.start, chart.end, chart.by
    today = date.today()
    found = []
    unanswered = []
    for record in chart.records:
        start = _day(record.get(start_field.name)) if start_field else None
        end = _day(record.get(end_field.name)) if end_field else None
        if start is None and end is None:
            unanswered.append(record)
        else:
            found.append((_record_name(chart.entity, record), start, end, record))
    order = chart.item.get("sort", "from")
    if order == "name":
        found.sort(key=lambda f: f[0].casefold())
    elif order == "to":  # open ends last
        found.sort(key=lambda f: (f[2] or date.max, f[0].casefold()))
    else:  # unknown starts first: they have been there the longest
        found.sort(key=lambda f: (f[1] or date.min, f[0].casefold()))
    limit = chart.item.get("limit", 40)
    shown = found[:limit]

    days = [d for f in shown for d in f[1:3] if d] + [today]
    low, high = min(days), max(days)
    # At least a quarter, so that dates on one day still have an axis.
    short = max(90 - (high - low).days, 0) // 2
    low, high = low - timedelta(short), high + timedelta(short)
    pad = timedelta(max((high - low).days // 12, 1))  # room for open ends
    low, high = low - pad, high + pad

    def position(day: date) -> float:
        return round(100 * (day - low).days / (high - low).days, 2)

    fixed = _series(chart.item.get("color"))
    rows = []
    for name, start, end, record in shown:
        state, note, words = _life_phrase(start, end, today)
        status, slot = "", fixed
        if by:
            keys = _keys(by, record, "month")
            status = keys[0][1] if keys else NOT_ANSWERED
            slot = _slot(chart.entity, by, keys[0][0], "month") if keys else "na"
        row: dict = {
            "name": name,
            "url": chart.record_url(record),
            "status": status,
            "note": note,
            "words": words,
            "state": state,
            "slot": slot,
            "start": position(start) if start else None,
            "end": position(end) if end else None,
            "solid": None,
            "dashed": None,
        }
        if state == "open":
            # Sure up to today; from there on nobody said when it ends.
            assert start  # "open" means there is a start and no end
            until = max(start, today)
            row["solid"] = (position(start), position(until))
            row["dashed"] = (position(until), 100)
        elif start is None:
            row["dashed"] = (0, row["end"])
        elif state != "reversed":
            row["solid"] = (row["start"], row["end"])
        rows.append(row)
    said = "; ".join(
        " ".join(filter(None, (r["name"], r["status"], r["words"], r["note"])))
        for r in rows
    )
    # Labels are centred on their tick, so keep them off the edges.
    ticks = [(position(d), label) for d, label in _ticks(low, high)]
    ticks = [(at, label) for at, label in ticks if 8 <= at <= 92]
    return {
        "rows": rows,
        "ticks": ticks,
        "today": position(today),
        "today_text": long_date(today),  # type: ignore[arg-type]
        "unanswered": _names(chart, unanswered),
        "notes": _hidden(found, shown),
        "say": f"{chart.entity.plural}, lifecycle. {said or 'No dates yet'}.",
    }


def _names(chart: _Chart, records: list[dict], show: int = 8) -> dict | None:
    """The records without an answer, by name."""
    if not records:
        return None
    names = sorted(
        ((_record_name(chart.entity, r), chart.record_url(r)) for r in records),
        key=lambda n: n[0].casefold(),
    )
    return {
        "count": len(records),
        "names": names[:show],
        "more": max(len(records) - show, 0),
    }


def _map(chart: _Chart) -> dict:
    """A box for each record, inside it what the record names in `by`."""
    by = chart.by
    assert by
    found = []
    unanswered = []
    for record in chart.records:
        if keys := _keys(by, record, "month"):
            found.append((_record_name(chart.entity, record), record, keys))
        else:
            unanswered.append(record)
    by_name = chart.item.get("sort") == "name"
    found.sort(key=lambda f: (0 if by_name else -len(f[2]), f[0].casefold()))
    limit = chart.item.get("limit", 30)
    shown = found[:limit]
    # In how many of the boxes drawn here each linked thing sits. Not counted for a
    # single link per record: "in 8 boxes" on eight boxes in a row says nothing new.
    uses = Counter(key for _, _, keys in shown if by.many for key, *_ in keys)
    boxes: list[dict[str, Any]] = []
    for name, record, keys in shown:
        links = [
            {
                "name": label,
                "url": chart.href(*target) if target else None,
                "kind": schema.get_entity(target[0]).label if target else None,
                "boxes": uses[key],
            }
            for key, label, _link, target in keys
        ]
        links.sort(key=lambda link: link["name"].casefold())
        boxes.append({"name": name, "url": chart.record_url(record), "links": links})
    said = "; ".join(
        f"{box['name']}: {', '.join(link['name'] for link in box['links'])}"
        for box in boxes
    )
    title = chart.item.get("title") or f"{chart.entity.plural}: {by.label}"
    return {
        "boxes": boxes,
        "mixed": len({x["kind"] for b in boxes for x in b["links"] if x["kind"]}) > 1,
        "relation": by.label,
        "unanswered": _names(chart, unanswered),
        "notes": _hidden(found, shown),
        "say": f"{title}. {said or 'Nothing linked'}.",
    }


def _lay_out_bars(chart: _Chart, data: dict) -> None:
    vertical = chart.form == "column"
    if vertical and any((g["value"] or 0) < 0 for g in data["groups"]):
        raise ValueError("Columns cannot show negative amounts. Use as:bar.")
    _place(data["groups"], vertical)


# Per form: what it shows, and what has to be done with that before drawing.
_FORMS: dict[str, tuple[Callable, Callable | None]] = {
    "number": (_number_form, None),
    "bar": (_bars, _lay_out_bars),
    "column": (_bars, _lay_out_bars),
    "donut": (_bars, _donut),
    "timeline": (_timeline, None),
    "map": (_map, None),
    "lifecycle": (_lifecycle, None),
}


def _check_lifecycle(chart: _Chart) -> None:
    """from:, to: and their sorts belong to lifecycle charts, which need dates."""
    sort, by = chart.item.get("sort"), chart.by
    if chart.form != "lifecycle":
        if sort in ("from", "to") or {"from", "to"} & chart.item.keys():
            raise ValueError("Only lifecycle charts have from:, to: and those sorts.")
        return
    if chart.start is None and chart.end is None:
        raise ValueError(f"{chart.entity.plural} have no date field.")
    if by and by.type != FieldType.ENUM:
        raise ValueError(f"by: takes a choice such as a status, not {by.label}.")
    if sort == "value":
        raise ValueError("Sort a lifecycle chart by from, to or name.")


def _check(chart: _Chart) -> None:
    """ValueError if the form cannot draw what the line asks for."""
    form, by, item = chart.form, chart.by, chart.item
    _check_lifecycle(chart)
    if form == "number":
        if chart.spec or "split" in item:
            raise ValueError("A single number has nothing to group. Remove by:.")
    elif by is None and form != "lifecycle":
        wanted = {"timeline": "date field", "map": "field that links to records"}
        raise ValueError(
            f"{chart.entity.plural} have no {wanted.get(form, 'field to group by')}."
        )
    if form == "timeline" and by and by.type not in DATES:
        raise ValueError(f"A timeline needs a date, and {by.label} is not one.")
    if form == "map" and by and by.type != FieldType.RELATION:
        raise ValueError(f"A map needs links, and {by.label} is not one.")
    if form in ("timeline", "map", "lifecycle") and (
        {"sum", "avg", "split"} & item.keys()
    ):
        raise ValueError(
            f"A {form} cannot add up or split. Remove sum:, avg: or split:."
        )


def _title(chart: _Chart) -> str:
    if chart.form == "lifecycle":
        return f"{chart.entity.plural}: lifecycle"
    if chart.form in ("timeline", "map") and chart.by:
        return f"{chart.entity.plural}: {chart.by.label}"
    return chart.what(None if chart.form == "number" else chart.by)


def _data(item: dict, href: Href) -> dict:
    chart = _Chart(item, href)
    data: dict = {
        "form": chart.form,
        "by": chart.by_name,
        "size": item.get("size", "medium"),
        "title": item.get("title"),
    }
    if chart.start:
        data["from"] = chart.start.name
    if chart.end:
        data["to"] = chart.end.name
    try:
        _check(chart)
        data["title"] = data["title"] or _title(chart)
        if not chart.records and chart.form != "number":
            plural = chart.entity.plural.lower()
            data["empty"] = f"There are no {plural} to show here at the moment."
        else:
            draw, finish = _FORMS[chart.form]
            data |= draw(chart)
            if finish:
                finish(chart, data)
    except ValueError as error:
        data["problem"] = str(error)
        data["title"] = data["title"] or chart.what(None)
    if "color" in item:
        data["slot"] = _series(item["color"])
    return data


def chart_html(item: dict, href: Href = page_href) -> Markup:
    """The picture for a validated chart item."""
    template = templates.env.get_template("blocks/chart.html")
    # Readers (handbook, print) get no links between their pages but record links.
    return Markup(
        template.render(chart=_data(item, href), palette=PALETTE, app=href is page_href)
    )


# --- The start page ---

MAX_LINES = 30
KEY = "graphics"


def default_lines() -> list[str]:
    """Charts worth seeing for this schema and these records, until someone chooses."""
    lines: list[str] = []
    found = [
        (name, entity, db.table(name).all())
        for name, entity in schema.entities.items()
        # An assessment is compared on its subject's page, not charted by default.
        if not entity.junction and not entity.assessment
    ]
    for name, entity, records in found:

        def answered(f: FieldDef) -> bool:
            return any(not _empty(r.get(f.name)) for r in records)

        fields = [f for f in entity.fields.values() if answered(f)]
        if due := [
            f for f in fields if f.type in DATES and f.name in _due_fields(entity)
        ]:
            lines.append(
                f"{{{{chart {name} by:{due[0].name} as:timeline size:large}}}}"
            )
        start, end, _ = _life_fields(entity, {})
        if any(f in fields for f in (start, end) if f):
            lines.append(f"{{{{chart {name} as:lifecycle size:large}}}}")
        if relation := [
            f for f in fields if f.type == FieldType.RELATION and f.target != "*"
        ]:
            lines.append(f"{{{{chart {name} by:{relation[0].name}}}}}")
        if enum := [f for f in fields if f.type == FieldType.ENUM]:
            lines.append(f"{{{{chart {name} by:{enum[0].name} as:donut}}}}")
    # Timelines first: they are what needs doing.
    lines.sort(key=lambda line: "as:timeline" not in line)
    return lines[:4]


def _stored() -> dict | None:
    return next((r for r in db.meta.all() if r.get("key") == KEY), None)


def _block(line: str) -> dict:
    """One graphic of the start page. A broken line shows why, it is never dropped."""
    try:
        item = parse_command(line)
        if item is None:
            raise ValueError("This is not a command.")
        item = validate_block(item)
    except (ValueError, AttributeError) as error:
        html = Markup('<p class="block-notice">This part cannot be shown. {}</p>')
        return {
            "line": line,
            "item": None,
            "html": html.format(str(error)),
            "size": "medium",
        }
    return {
        "line": line,
        "item": item,
        "html": render_block(item),
        "size": item.get("size", "medium"),
    }


def start_graphics() -> dict:
    """What the start page shows; also a template global for parts/graphics.html."""
    row = _stored()
    lines = row.get("lines") if row else None
    custom = isinstance(lines, list)
    lines = [str(line) for line in lines or []] if custom else default_lines()
    return {"custom": custom, "blocks": [_block(line) for line in lines]}


templates.env.globals["start_graphics"] = start_graphics


@router.get("/api/graphics")
def api_get_graphics():
    return start_graphics()


@router.put("/api/graphics")
def api_put_graphics(body: dict):
    """{"lines": [...]} saves the list; {"lines": null} goes back to the defaults."""
    lines = body.get("lines", ...)
    if lines is not None and (
        not isinstance(lines, list)
        or len(lines) > MAX_LINES
        or not all(isinstance(line, str) and len(line) <= 2000 for line in lines)
    ):
        raise HTTPException(422, f"lines must be a list of up to {MAX_LINES} commands.")
    # ponytail: the last save wins between two tabs; add a version if that bites.
    with db.lock:
        row = _stored()
        # A line that broke after a schema change may stay, so the rest can change.
        known = set(row.get("lines") or []) if row else set(default_lines())
        for line in lines or []:
            if line in known:
                continue
            try:
                item = parse_command(line)
                if item is None or "\n" in line:
                    raise ValueError("This is not a command.")
                if validate_block(item)["type"] not in ("chart", "query", "field"):
                    raise ValueError(
                        "Only charts, tables and values can be shown here."
                    )
            except (ValueError, AttributeError) as error:
                raise HTTPException(422, str(error)) from error
        entry = {"key": KEY, "lines": lines}
        if row:
            db.meta.update(row["id"], entry)
        elif lines is not None:
            db.meta.create(entry)
    return start_graphics()

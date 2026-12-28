"""Renders the content items of a document to HTML.

Blocks show current inventory data. A handbook must always open and print, so
rendering never raises: a broken item becomes a short notice.
"""

import json
import logging
from datetime import date, datetime

from markupsafe import Markup

from homebase.core.config import db, schema, templates
from homebase.core.schema import (
    EntityDef,
    FieldDef,
    FieldType,
    ValidationError,
    parse_text,
)
from homebase.server.helpers import (
    Href,
    _resolve_relation,
    filter_records,
    markdown_html,
    page_href,
    record_status,
)

_TEXT_KEYS = {"text": "text", "markdown": "content"}

CHART_FORMS = ("bar", "column", "donut", "number", "timeline", "lifecycle", "map")
CHART_COLORS = ("blue", "green", "yellow", "violet", "pink", "orange", "aqua", "red")
CHART_CHOICES = {
    "form": CHART_FORMS,
    "sort": ("value", "name", "from", "to"),
    "color": CHART_COLORS,
    "size": ("small", "medium", "large"),
}


def _entity(name: object) -> EntityDef:
    if not isinstance(name, str) or name not in schema.entities:
        raise ValueError(f"There is no kind of record called “{name}”.")
    return schema.get_entity(name)


def _field(entity: EntityDef, name: object) -> FieldDef:
    if not isinstance(name, str) or name not in entity.fields:
        raise ValueError(f"{entity.plural} have no field called “{name}”.")
    return entity.fields[name]


def _clean_where(entity: EntityDef, where: object) -> dict:
    if not isinstance(where, dict):
        raise ValueError("The filter must be a list of field and value pairs.")
    cleaned = {}
    for name, value in where.items():
        fdef = _field(entity, name)
        if isinstance(value, str):
            value = parse_text(fdef.type.value, value, many=fdef.many)
        if value is None or value == "" or value == []:
            continue
        try:
            valid = schema.validate(entity.name, {name: value}, partial=True)
        except ValidationError as error:
            raise ValueError(
                f"“{value}” is not a possible value for {fdef.label}."
            ) from error
        cleaned[name] = valid[name]
    return cleaned


def _chart_field(entity: EntityDef, spec: object) -> str:
    """A field to group by; dates may say how: "launch_date/year"."""
    name, slash, period = str(spec).partition("/")
    fdef = _field(entity, name)
    if fdef.type in (FieldType.MARKDOWN, FieldType.JSON):
        raise ValueError(f"A chart cannot group by {fdef.label}: it is free text.")
    if slash and (
        fdef.type not in (FieldType.DATE, FieldType.DATETIME)
        or period not in ("month", "year")
    ):
        raise ValueError("Only dates can be grouped, by /month or /year.")
    return str(spec)


def _chart(item: dict) -> dict:
    """Checks each option. Whether they fit together is checked when rendering,
    so that the settings bar stays usable to put it right."""
    entity = _entity(item.get("entity"))
    cleaned: dict = {
        "type": "chart",
        "entity": entity.name,
        "where": _clean_where(entity, item.get("where") or {}),
    }
    for key in ("by", "split"):
        if item.get(key):
            cleaned[key] = _chart_field(entity, item[key])
    for key in ("from", "to"):
        if item.get(key):
            fdef = _field(entity, item[key])
            if fdef.type not in (FieldType.DATE, FieldType.DATETIME):
                raise ValueError(
                    f"{fdef.label} is not a date, so {key}: cannot use it."
                )
            cleaned[key] = fdef.name
    for key in ("sum", "avg"):
        if item.get(key):
            fdef = _field(entity, item[key])
            if fdef.type != FieldType.NUMBER:
                raise ValueError(
                    f"{fdef.label} is not a number, so {key}: cannot use it."
                )
            cleaned[key] = fdef.name
    if "sum" in cleaned and "avg" in cleaned:
        raise ValueError("Use either sum: or avg:, not both.")
    for key, choices in CHART_CHOICES.items():
        if value := item.get(key):
            if value not in choices:
                word = "as" if key == "form" else key
                raise ValueError(f"{word}: must be one of {', '.join(choices)}.")
            cleaned[key] = value
    if (limit := item.get("limit")) not in (None, ""):
        if not str(limit).isdecimal() or not 1 <= int(str(limit)[:4]) <= 200:
            raise ValueError("limit: must be a number from 1 to 200.")
        cleaned["limit"] = int(str(limit))
    if title := item.get("title"):
        if not isinstance(title, str) or len(title) > 120:
            raise ValueError("The title must be a short line of text.")
        if title := " ".join(title.split()):
            cleaned["title"] = title
    return cleaned


def validate_block(item: dict) -> dict:
    """The item with only the keys its type knows. ValueError if it cannot work.

    Whether a referenced record still exists is checked when rendering.
    """
    if not isinstance(item, dict):
        raise ValueError("This content item is damaged.")
    kind = item.get("type")
    if isinstance(kind, str) and kind in _TEXT_KEYS:
        key = _TEXT_KEYS[kind]
        text = item.get(key) or ""
        if not isinstance(text, str):
            raise ValueError("The text of this item is damaged.")
        return {"type": kind, key: text}
    if kind == "query":
        entity = _entity(item.get("entity"))
        columns = item.get("columns") or []
        if not isinstance(columns, list):
            raise ValueError("The columns must be a list of field names.")
        for column in columns:
            _field(entity, column)
        cleaned = {
            "type": kind,
            "entity": entity.name,
            "where": _clean_where(entity, item.get("where") or {}),
            "columns": columns,
        }
        # Leaves out records where every column but the name is empty
        return cleaned | ({"filled_only": True} if item.get("filled_only") else {})
    if kind == "chart":
        return _chart(item)
    if kind in ("field", "connections"):
        ref = item.get("ref")
        name, _, id_text = str(ref).removeprefix("homebase://").partition("/")
        if not str(ref).startswith("homebase://") or not id_text.isdecimal():
            raise ValueError("Please choose the record this item should show.")
        entity = _entity(name)
        if kind == "connections":
            return {"type": kind, "ref": ref}
        _field(entity, item.get("field"))
        return {"type": kind, "ref": ref, "field": item["field"]}
    raise ValueError(f"Unknown kind of content item: “{kind}”.")


def _missing_note(entity_type: str, record: dict) -> str | None:
    since = record_status(entity_type, record)["missing_since"]
    if not since:
        return None
    if isinstance(since, (int, float)):
        since = long_date(datetime.fromtimestamp(since))
    return f"Not found since {since}. It may no longer be running."


def _plain(value: object) -> str:
    """One value inside a list or a JSON object, without Python notation."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _text(value: object) -> str:
    """Any stored value as readable text."""
    if isinstance(value, list):
        return ", ".join(map(_plain, value))
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_plain(v)}" for k, v in value.items())
    return _plain(value)


templates.env.filters["plain"] = _text


def _cell(fdef: FieldDef, value: object, href: Href) -> dict:
    """How to show one value; templates/blocks/macros.html turns it into HTML."""
    kind = fdef.type.value
    # Never answered is not "No": that would reassure a reader wrongly.
    if value is None or value == "" or value == [] or value == {}:
        return {"text": "—"}
    if not fdef.can_show(value):
        return {"text": _text(value)}
    if kind == "boolean":
        return {"text": "Yes" if value else "No"}
    if kind == "relation":
        links = []
        for stored in value if isinstance(value, list) else [value]:
            name, target, record_id = _resolve_relation(fdef.target or "*", stored)
            url = href(target, record_id) if target and record_id else None
            links.append((name, url))
        return {"links": links}
    if kind == "markdown":
        return {"html": markdown_html(str(value), href)}
    if kind == "url":
        return {"links": [(value, value)]}
    if kind == "date":
        try:
            return {"text": long_date(datetime.fromisoformat(str(value)))}
        except ValueError:
            return {"text": str(value)}
    return {"text": _text(value)}


def _record_name(entity: EntityDef, record: dict) -> str:
    return str(record.get(entity.display_field) or f"#{record['id']}")


def _columns(item: dict) -> list[str]:
    entity = schema.get_entity(item["entity"])
    return (
        item["columns"]
        or [c for c in entity.list_columns if c in entity.fields]
        or [entity.display_field]
    )


def query_records(item: dict) -> list[dict]:
    """The records a validated query item shows."""
    records = filter_records(item["entity"], item["where"])
    name = schema.get_entity(item["entity"]).display_field
    details = [c for c in _columns(item) if c != name]
    if item.get("filled_only") and details:
        records = [
            r for r in records if any(r.get(c) not in (None, "", []) for c in details)
        ]
    return records


def _table(item: dict, href: Href) -> Markup:
    entity = schema.get_entity(item["entity"])
    columns = _columns(item)
    rows = []
    for record in query_records(item):
        cells: list[dict] = []
        for column in columns:
            if column == entity.display_field:
                url = href(entity.name, record["id"])
                cells.append({"links": [(_record_name(entity, record), url)]})
            else:
                cells.append(_cell(entity.fields[column], record.get(column), href))
        note_at = (
            columns.index(entity.display_field)
            if entity.display_field in columns
            else 0
        )
        cells[note_at]["note"] = _missing_note(entity.name, record)
        rows.append(cells)
    return Markup(
        templates.env.get_template("blocks/table.html").render(
            labels=[entity.fields[c].label for c in columns],
            rows=rows,
            plural=entity.plural,
            filled_only=item.get("filled_only"),
        )
    )


def _field_line(item: dict, href: Href) -> Markup:
    entity_type, _, id_text = item["ref"].removeprefix("homebase://").partition("/")
    entity = schema.get_entity(entity_type)
    record = db.table(entity_type).get(int(id_text))
    if record is None:
        raise ValueError(f"The {entity.label} shown here has been deleted.")
    fdef = entity.fields[item["field"]]
    return Markup(
        templates.env.get_template("blocks/field.html").render(
            name=_record_name(entity, record),
            url=href(entity_type, record["id"]),
            label=fdef.label,
            cell=_cell(fdef, record.get(fdef.name), href)
            | {"note": _missing_note(entity_type, record)},
        )
    )


def _notice(message: str) -> Markup:
    return Markup('<p class="block-notice">This part cannot be shown. {}</p>').format(
        message
    )


def render_block(item: dict, href: Href = page_href) -> Markup:
    try:
        item = validate_block(item)
        if item["type"] == "markdown":
            return markdown_html(item["content"], href)
        if item["type"] == "query":
            return _table(item, href)
        if item["type"] == "field":
            return _field_line(item, href)
        if item["type"] == "chart":
            # Imported here: graphics.py builds on this module.
            from homebase.server.graphics import chart_html

            return chart_html(item, href)
        if item["type"] == "connections":
            from homebase.server.graph import connections_html

            kind, _, number = item["ref"].removeprefix("homebase://").partition("/")
            return connections_html(kind, int(number), href)
        return Markup('<div class="block-text">{}</div>').format(item["text"])
    except ValueError as error:
        return _notice(str(error))
    except Exception:
        logging.getLogger(__name__).exception("Cannot render content item %r", item)
        return _notice("Something in it is damaged.")


def render_blocks(doc: dict, href: Href = page_href) -> list[Markup]:
    """One piece of read-only HTML per content item, from current data."""
    return [render_block(item, href) for item in doc.get("content") or []]


# --- Whole records, for the handbook and the printed version ---


def long_date(when: date) -> str:
    return f"{when.day} {when:%B %Y}"


def _link(url: str | None, text) -> Markup:
    if url is None:
        return Markup.escape(text)
    return Markup('<a href="{}">{}</a>').format(url, text)


def _value(field: FieldDef, value, href: Href) -> Markup:
    values = value if isinstance(value, list) else [value]
    if not field.can_show(value):
        return Markup.escape(_text(value))
    match field.type:
        case FieldType.MARKDOWN:
            return markdown_html(str(value), href)
        case FieldType.RELATION:
            assert field.target is not None
            links = []
            for stored in values:
                name, kind, number = _resolve_relation(field.target, stored)
                url = href(kind, number) if kind and number is not None else None
                links.append(_link(url, name))
            return Markup(", ").join(links)
        case FieldType.BOOLEAN:
            return Markup("Yes" if value else "No")
        case FieldType.ENUM:
            return Markup.escape(str(value)[:1].upper() + str(value)[1:])
        case FieldType.URL:
            return _link(str(value), value)
        case FieldType.EMAIL:
            return _link(f"mailto:{value}", value)
        case FieldType.DATE | FieldType.DATETIME:
            try:
                when = datetime.fromisoformat(str(value))
            except ValueError:
                return Markup.escape(value)
            clock = f", {when:%H:%M}" if field.type == FieldType.DATETIME else ""
            return Markup.escape(long_date(when) + clock)
    return Markup.escape(", ".join(map(_plain, values)))


def record_fields(
    entity: EntityDef, record: dict, href: Href, technical: bool = False
) -> list[tuple[str, Markup]]:
    """(label, value) for every filled field, what the handbook asks first.

    `technical` selects the facts a collector reads (image, ports, ...) instead of
    everything else.
    """
    collected = {
        name
        for c in schema.collectors.values()
        if c.entity == entity.name
        for name in c.fields.values()
    }
    first = [
        name
        for section in ("handover", "outage")
        if section in entity.sections
        for name in entity.sections[section].fields
    ]
    names = first + [name for name in entity.fields if name not in first]
    return [
        (entity.fields[name].label, _value(entity.fields[name], record[name], href))
        for name in names
        if not name.startswith("_")
        and name != entity.display_field
        and (name in collected) == technical
        and entity.fields[name].type != FieldType.JSON
        and record.get(name) not in (None, "", [])
        # An unset tag says nothing.
        and not (entity.fields[name].is_tag and record[name] is False)
    ]

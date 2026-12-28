"""Settings: the schema as forms and as text, and checkpoints of the database."""

import hashlib
import json
import time
from collections.abc import Callable
from datetime import datetime
from functools import cache

import yaml
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from markupsafe import Markup
from pydantic import BaseModel

from homebase.core.checkpoints import Damaged, NotFound, parse_schema
from homebase.core.config import (
    SCHEMA_PATH,
    checkpoints,
    db,
    save_schema,
    schema,
    schema_text,
    schema_writable,
    templates,
)
from homebase.core.db import BUILTIN_TABLES, StorageError
from homebase.core.schema import (
    _DEFAULT_INFO_FIELDS,
    _PREDEFINED_SECTIONS,
    _flag,
    EntityDef,
    Schema,
    SchemaError,
    ValidationError,
    load_yaml,
)
from homebase.core.schema_edit import apply_changes
from homebase.server.helpers import UNTITLED, _base_context, ago, plural
from homebase.server.trash import _record_name, _scalar

router = APIRouter()
templates.env.filters["flag"] = _flag  # "no" in quotes means no
templates.env.filters["pairs"] = lambda values: [(v, v) for v in values]

DOCUMENTS = BUILTIN_TABLES["docs"]
MAX_SCHEMA = 1_000_000  # bytes
MAX_NAME = 100
NAMES_SHOWN = 10  # per kind of difference
REASONS = {
    "daily": "Before the first change of the day",
    "schema": "Before a schema change",
    "restore": "Before a restore",
    "manual": "Made by hand",
}


def version_of(text: str) -> str:
    """Changes whenever the schema file does, also by hand."""
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _parse(text: str) -> Schema:
    try:
        size = len(text.encode())
    except UnicodeEncodeError:
        raise SchemaError("the text holds a character that cannot be saved") from None
    if size > MAX_SCHEMA:
        raise HTTPException(413, "The schema is larger than 1 MB")
    return parse_schema(text, is_json=SCHEMA_PATH.suffix == ".json")


def _message(error: SchemaError) -> str:
    """A YAML mistake as its line and what is wrong there."""
    cause = error.__cause__
    if isinstance(cause, yaml.MarkedYAMLError) and cause.problem_mark:
        return f"Line {cause.problem_mark.line + 1}: {cause.problem}"
    return str(error)


def _fits(new: Schema, entity: str, field: str, value) -> bool:
    try:
        new.validate(entity, {field: value}, partial=True)
    except ValidationError, TypeError, ValueError:  # e.g. a text as `min`
        return False
    return True


def effects(old: Schema, new: Schema) -> list[str]:
    """What stored records would look like under `new`, as sentences."""
    found = []
    with db.lock:
        for name, before in old.entities.items():
            records = db.table(name).all()
            if not records:
                continue

            def some(n: int) -> str:
                return plural(n, before.label.lower(), before.plural.lower())

            after = new.entities.get(name)
            if after is None:
                found.append(f"{some(len(records))} will no longer be shown")
                continue
            for field, was in before.fields.items():
                values = [
                    r[field] for r in records if r.get(field) not in (None, "", [])
                ]
                now = after.fields.get(field)
                if not values:
                    continue
                if now is None:
                    verb = "has" if len(values) == 1 else "have"
                    found.append(
                        f"{some(len(values))} {verb} a value for “{was.label}”, "
                        "which will no longer be shown"
                    )
                elif now.to_dict() != was.to_dict():
                    # A stored number or link means something else for a new target.
                    moved = was.is_relation and was.target != now.target
                    bad = sum(
                        moved
                        or (
                            not _fits(new, name, field, v)
                            and _fits(old, name, field, v)
                        )
                        for v in values
                    )
                    if bad:
                        verb = "has" if bad == 1 else "have"
                        does = "does" if bad == 1 else "do"
                        found.append(
                            f"{some(bad)} {verb} a value for “{now.label}” "
                            f"that {does} not fit"
                        )
    if found:
        found.append(
            "Nothing is deleted. What is hidden comes back with the old name or type."
        )
    return found


def _conflict(text: str) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "schema.yaml was changed meanwhile",
            "text": text,
            "version": version_of(text),
        },
        409,
    )


def save(text: str, version: str) -> dict | JSONResponse:
    """Put a new schema text into use, after a checkpoint.

    Returns what the page needs to undo it, or a 409 response with the present
    text if the file is not the one `version` was made from.
    """
    if not schema_writable():
        raise HTTPException(
            403, "schema.yaml is read-only, so it cannot be changed here"
        )
    with db.lock:
        previous = schema_text()
        if version != version_of(previous):
            return _conflict(previous)
        try:
            new = _parse(text)
        except SchemaError as e:
            raise HTTPException(422, _message(e)) from None
        changes = effects(schema, new)
        checkpoints.create("schema")
        save_schema(text)
        return {
            "version": version_of(schema_text()),
            "previous": previous,
            "effects": changes,
        }


class SchemaText(BaseModel):
    text: str


class SchemaChange(SchemaText):
    version: str


@router.put("/api/settings/schema")
def api_save_schema(body: SchemaChange):
    return save(body.text, body.version)


@router.post("/api/settings/schema/check")
def api_check_schema(body: SchemaText):
    try:
        return {"effects": effects(schema, _parse(body.text))}
    except SchemaError as e:
        return {"error": _message(e)}


# Changes from the forms


def _load(text: str) -> dict:
    """The file as data, read the way the schema loader reads it."""
    return json.loads(text) if SCHEMA_PATH.suffix == ".json" else load_yaml(text)


def _field_name(rest: list[str]) -> str | None:
    """The field a path below a record type stands for, if it is one."""
    match rest:
        case (
            ["fields", name]
            | ["information", "additional_fields", name]
            | ["sections", _, "fields", name]
        ):
            return name
    return None


def _no(why: str):
    raise HTTPException(422, why)


def _refuse_tag(tag: str, names: dict[str, set[str]]) -> None:
    """A new tag must not have the name of a field: it becomes a field itself."""
    for kind, fields in names.items():
        if schema.entities[kind].assessment:  # they have no tags
            continue
        if tag in fields and tag not in schema.tags:
            label = schema.entities[kind].label
            _no(f"{label} already has a field “{tag}”. Use another name.")


def _refuse_field(entity: EntityDef, fields: set[str], op: str, field: str) -> None:
    """Keep `fields` up to date through the changes, and refuse a second one."""
    if op == "remove":
        fields.discard(field)
    elif op == "add":
        if field in fields:
            _no(f"{entity.label} already has a field “{field}”. Use another name.")
        fields.add(field)


def _refuse_layout(entity: EntityDef, op: str, rest: list[str]) -> None:
    """A part the type's way of laying out fields would not show, and new
    sections named like ready-made ones."""
    layout = ("information", "enabled_sections", "sections")
    if rest[0] in (layout if not entity.sections else ("fields",)):
        _no(
            f"{entity.label} lays out its fields differently, "
            "so this has to be done in the YAML text."
        )
    taken = {*_PREDEFINED_SECTIONS, "information", "assessment"}
    if op == "add" and rest[0] == "sections" and len(rest) == 2 and rest[1] in taken:
        _no(f"“{rest[1]}” is the name of a ready-made section.")


def _refuse_replaced(entity: EntityDef, wanted: object) -> None:
    """A ready-made section about to be enabled must not take over a field."""
    own = {
        f
        for section in entity.sections.values()
        if not section.predefined
        for f in section.fields
    }
    for key in wanted if isinstance(wanted, list) else []:
        if key in entity.sections or key not in _PREDEFINED_SECTIONS:
            continue
        fields = _PREDEFINED_SECTIONS[key]["fields"]
        if clash := sorted(own & set(fields) - {"successor"}):
            _no(
                f"{entity.label} has its own field “{clash[0]}”, which this "
                "section would replace. Remove that field first."
            )


def _refuse(changes: list[dict]) -> None:
    """What the schema would accept, but would silently replace or hide a field."""
    names = {name: set(e.fields) for name, e in schema.entities.items()}
    for change in changes:
        op, path = change["op"], change["path"]
        if op == "add" and path[0] == "tags" and len(path) == 2:
            _refuse_tag(path[1], names)
        if path[0] != "entities" or len(path) < 3 or path[1] not in schema.entities:
            continue
        entity, rest = schema.entities[path[1]], path[2:]
        if field := _field_name(rest):
            _refuse_field(entity, names[path[1]], op, field)
        if op in ("add", "set"):
            _refuse_layout(entity, op, rest)
            if rest == ["enabled_sections"]:
                _refuse_replaced(entity, change["value"])


def _tidy_columns(before: str, after: str) -> str:
    """Take fields that are gone out of their type's list_columns."""
    try:
        old, new = (
            parse_schema(before, is_json=SCHEMA_PATH.suffix == ".json"),
            _load(after),
        )
        tags = Schema(
            {
                **new,
                "entities": {"x": {"fields": {"x": "string"}}},
                "collector": None,
                "checks": None,
            }
        ).tags
        changes: list[dict] = []
        for name, raw in new["entities"].items():
            columns = (raw or {}).get("list_columns")
            if isinstance(columns, str):
                columns = [columns]
            if not columns or name not in old.entities:
                continue
            bare = {
                k: v
                for k, v in raw.items()
                if k not in ("list_columns", "display_field")
            }
            gone = set(old.entities[name].fields) - set(
                EntityDef(name, bare, tags).fields
            )
            kept = [c for c in columns if c not in gone]
            if kept != columns:
                path = ["entities", name, "list_columns"]
                changes.append(
                    {"op": "set", "path": path, "value": kept}
                    if kept
                    else {"op": "remove", "path": path}
                )
    except SchemaError, AttributeError, TypeError, KeyError:
        return after  # not a schema: save() says what is wrong with it
    if not changes:
        return after
    return apply_changes(after, changes, is_json=SCHEMA_PATH.suffix == ".json")


def _state(text: str) -> tuple[dict, Schema]:
    """What the forms work from: the file's data and what its schema makes of it."""
    parsed = parse_schema(text, is_json=SCHEMA_PATH.suffix == ".json")
    raw = _load(text)
    keys = ("entities", "tags", "checks", "collector", "globals")
    state = {
        "version": version_of(text),
        # default=str: an unquoted date in the file is a date object
        "data": json.loads(
            json.dumps(
                {k: raw[k] for k in keys if raw.get(k) is not None},
                default=str,
                skipkeys=True,
            )
        ),
        "types": {name: e.to_dict() for name, e in parsed.entities.items()},
    }
    return state, parsed


class Changes(BaseModel):
    changes: list[dict]
    version: str


@router.patch("/api/settings/schema")
def api_change_schema(body: Changes):
    with db.lock:
        text = schema_text()
        if body.version != version_of(text):
            return _conflict(text)
        try:
            new = apply_changes(
                text, body.changes, is_json=SCHEMA_PATH.suffix == ".json"
            )
            _refuse(body.changes)
            new = _tidy_columns(text, new)
        except SchemaError as e:
            raise HTTPException(422, _message(e)) from None
        try:
            result = save(new, body.version)
        except HTTPException as e:
            ops = {c["op"] for c in body.changes}
            if e.status_code == 422 and "remove" in ops and "add" not in ops:
                e.detail = f"Still in use, so nothing was changed. {e.detail}"
            raise
        if isinstance(result, JSONResponse):
            return result
        return result | _state(schema_text())[0]


class NewCheckpoint(BaseModel):
    name: str = ""


@router.post("/api/settings/checkpoints")
def api_create_checkpoint(body: NewCheckpoint):
    # Half a surrogate pair could be stored but never shown.
    name = body.name.encode(errors="replace").decode().strip()
    if len(name) > MAX_NAME:
        raise HTTPException(422, f"Use at most {MAX_NAME} characters for the name")
    return {"id": checkpoints.create("manual", name)}


def _on_checkpoint[T](run: Callable[[str], T], checkpoint_id: str) -> T:
    """Run a checkpoint operation, with errors a person can read."""
    try:
        return run(checkpoint_id)
    except NotFound:
        raise HTTPException(404, "This checkpoint is not there any more") from None
    except Damaged as e:
        raise HTTPException(422, f"This checkpoint is damaged: {e}") from None
    except StorageError:
        raise  # the app words it
    except OSError as e:
        raise HTTPException(500, f"That did not work ({e.strerror}).") from None


@router.post("/api/settings/checkpoints/{checkpoint_id}/restore")
def api_restore_checkpoint(checkpoint_id: str):
    return _on_checkpoint(checkpoints.restore, checkpoint_id)._asdict()


@router.delete("/api/settings/checkpoints/{checkpoint_id}")
def api_delete_checkpoint(checkpoint_id: str):
    _on_checkpoint(checkpoints.delete, checkpoint_id)
    return {"deleted": 1}


def _bare(record: dict) -> dict:
    """Without server-only keys, or every sync would count as a change."""
    return {k: v for k, v in record.items() if k != "id" and not k.startswith("_")}


@cache
def _old_schema(text: str) -> Schema | None:
    try:
        return parse_schema(text, is_json=SCHEMA_PATH.suffix == ".json")
    except SchemaError:
        return None


def _title(table: str, key: str, record: dict, old: Schema | None) -> str:
    if table == DOCUMENTS:
        return f"{_scalar(record.get('title')) or UNTITLED} (Document)"
    if entity := schema.entities.get(table):
        return f"{_record_name(entity, int(key), record)} ({entity.label})"
    # A type that is gone: its relations may point to types that are gone too.
    entity = old.entities.get(table) if old else None
    name = _scalar(record.get(entity.display_field)) if entity else ""
    return f"{name or f'#{key}'} ({entity.label if entity else table})"


def _differences(data: dict, old: Schema | None, current: Callable) -> list[dict]:
    """What happened since: [{kind, count, names, more}] for new, changed, deleted."""
    tables = {t for t in data if not t.startswith("_")} | {DOCUMENTS}
    tables |= set(schema.entities) | set(old.entities if old else ())
    new, changed, deleted = [], [], []
    for table in sorted(tables):
        then = {key: _bare(r) for key, r in data.get(table, {}).items()}
        now = current(table)
        new += [(table, k, r) for k, r in now.items() if k not in then]
        changed += [(table, k, r) for k, r in now.items() if then.get(k, r) != r]
        deleted += [(table, k, r) for k, r in then.items() if k not in now]
    return [
        {
            "kind": kind,
            "count": len(rows),
            "names": [_title(t, k, r, old) for t, k, r in rows[:NAMES_SHOWN]],
            "more": max(len(rows) - NAMES_SHOWN, 0),
        }
        for kind, rows in (("new", new), ("changed", changed), ("deleted", deleted))
        if rows
    ]


def _entries() -> list[dict]:
    # ponytail: reads and compares every checkpoint on each visit. Fine for a few
    # thousand records; store a summary in info.json if the page gets slow.
    entries = []
    now = time.time()
    with db.lock:
        current = cache(
            lambda table: {str(r["id"]): _bare(r) for r in db.table(table).all()}
        )
        text_now = schema_text()
        for info in checkpoints.listing():
            entry = {
                "id": info["id"],
                "when": f"{datetime.fromtimestamp(info['at']):%Y-%m-%d %H:%M}",
                "ago": ago(info["at"], now),
                "reason": info["name"] or REASONS.get(info["reason"], info["reason"]),
            }
            try:
                data, text = checkpoints.read(info["id"])
                records = sum(
                    len(rows) for t, rows in data.items() if not t.startswith("_")
                )
                entry |= {
                    "records": plural(records, "record"),
                    "documents": plural(len(data.get(DOCUMENTS, {})), "document"),
                    "differences": _differences(data, _old_schema(text), current),
                    "schema_differs": text != text_now,
                }
            except NotFound:  # deleted a moment ago
                continue
            except Damaged:
                entry["damaged"] = True
            entries.append(entry)
    _old_schema.cache_clear()
    return entries


type Entry = tuple[str, str, str, int | None]  # address, label, icon, colour


def _navigation(types: dict[str, EntityDef]) -> dict[str, list[Entry]]:
    """The groups of Settings: the side bar, and the list on a phone."""
    return {
        "Record types": [
            ("/settings", "Overview", "layers", None),
            *(
                (f"/settings/type/{name}", e.plural, e.icon, e.color_id)
                for name, e in types.items()
            ),
        ],
        "All types": [
            ("/settings/tags", "Tags", "tag", None),
            ("/settings/general", "General", "sliders-horizontal", None),
        ],
        "Automation": [
            ("/settings/checks", "Checks", "list-checks", None),
            ("/settings/collector", "Collector", "container", None),
        ],
        "Access": [
            ("/settings/login", "Login", "key-round", None),
            ("/settings/tokens", "Tokens", "key", None),
        ],
        "Data": [
            ("/settings/checkpoints", "Checkpoints", "history", None),
            ("/settings/yaml", "YAML", "code-xml", None),
        ],
    }


# The side bar is part of every page (base.html). parsed: the file's schema, on a
# Settings page.
templates.env.globals["settings_navigation"] = lambda parsed=None: _navigation(
    (parsed or schema).entities
)


def _page(request: Request, template: str, **context):
    groups = _navigation((context.get("parsed") or schema).entities)
    path = request.scope["path"]
    entry = next(
        (e for entries in groups.values() for e in entries if e[0] == path),
        # The file is broken, and the running schema does not know the type.
        (path, context.get("name"), None, None),
    )
    context["entry"] = entry
    return templates.TemplateResponse(
        request, template, {**_base_context(request=request), **context}
    )


TYPE_NAMES = {
    "string": "Text",
    "markdown": "Markdown",
    "number": "Number",
    "boolean": "Boolean",
    "date": "Date",
    "datetime": "Date and time",
    "url": "URL",
    "email": "Email",
    "enum": "Enum",
    "tags": "Tags",
    "relation": "Relation",
    "json": "JSON",
    "list": "List",
}
FACTS = {"docker": ["name", "project", "image", "ports", "state"]}


def _forms(request: Request, template: str, name: str | None = None):
    """A page of forms: they show what is written in the file."""
    text = schema_text()
    try:
        state, parsed = _state(text)
    except SchemaError as e:
        return _page(request, template, broken=_message(e), name=name)
    if name is not None and name not in parsed.entities:
        raise HTTPException(404, "There is no record type of this name")
    # "<" escaped, so that no label can end the <script> it is written into.
    # Not the tojson filter: that sorts keys, and the order of fields matters.
    as_json = Markup(json.dumps(state).replace("<", "\\u003c"))
    return _page(
        request,
        template,
        broken=None,
        name=name,
        data=state["data"],
        parsed=parsed,
        state=as_json,
        writable=schema_writable(),
        record_counts=db.counts(parsed.entities),
        type_names=TYPE_NAMES,
        ready=_PREDEFINED_SECTIONS,
        info_fields=_DEFAULT_INFO_FIELDS,
        facts=FACTS,
    )


@router.get("/settings", response_class=HTMLResponse)
def html_settings(request: Request):
    return _forms(request, "settings_types.html")


@router.get("/settings/type/{name}", response_class=HTMLResponse)
def html_type(request: Request, name: str):
    return _forms(request, "settings_type.html", name)


@router.get("/settings/sidebar", response_class=HTMLResponse)
def html_sidebar_inventory(request: Request):
    return _page(request, "parts/sidebar_inventory.html")


@router.get("/settings/menu", response_class=HTMLResponse)
def html_menu(request: Request):
    """The side bar's Settings entries, loaded again when the schema changes."""
    return _page(request, "parts/settings_menu.html")


@router.get("/settings/yaml", response_class=HTMLResponse)
def html_yaml(request: Request):
    text = schema_text()
    return _page(
        request,
        "settings_yaml.html",
        text=text,
        version=version_of(text),
        writable=schema_writable(),
    )


@router.get("/settings/checkpoints", response_class=HTMLResponse)
def html_checkpoints(
    request: Request, restored: str | None = None, schema_kept: str | None = None
):
    entries = _entries()
    return _page(
        request,
        "settings_checkpoints.html",
        entries=entries,
        # From the address: only an id that is listed is used, nothing is echoed.
        restored=next((e["id"] for e in entries if e["id"] == restored), None),
        schema_kept=schema_kept == "1",
        max_name=MAX_NAME,
    )


@router.get("/settings/{page}", response_class=HTMLResponse)
def html_forms(request: Request, page: str):
    if page not in ("tags", "general", "checks", "collector"):
        raise HTTPException(404, "There is no such page in Settings")
    return _forms(request, f"settings_{page}.html")

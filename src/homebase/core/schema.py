import json
import math
import re
from datetime import date, datetime
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# CONSTANTS

MAX_COLORS = 12  # for auto-assigning entity colors
# Entity names end up in URLs, table names and homebase:// links; "_..." tables
# and homebase://document/<id> are the app's own.
_ENTITY_NAME = re.compile(r"(?!_)[\w-]+")
# What a record type can be on the network graph, see server/network.py
NETWORK_ROLES = ("host", "network")
# Used by the list pages and the API; "_..." keys are written by the server only.
_RESERVED_FIELDS = {"id", "q", "limit", "offset"}

# Predefined section templates activated via enabled_sections
_PREDEFINED_SECTIONS: dict[str, dict] = {
    "lifecycle_status": {
        "label": "Lifecycle Status",
        "fields": {
            "status": {
                "type": "enum",
                "label": "Status",
                "options": ["planned", "active", "deprecated", "retired"],
            },
            "launch_date": {"type": "date", "label": "Launch Date"},
            "retirement_date": {"type": "date", "label": "Retirement Date"},
            # The target is the entity type itself, see _build_from_sections.
            "successor": {
                "type": "relation",
                "label": "Successor",
                "related_name": "Predecessors",
            },
        },
    },
    "dependencies": {
        "label": "Dependencies",
        "fields": {
            "depends_on": {
                "type": "relation",
                "label": "Depends On",
                "target": "*",
                "many": True,
            },
        },
    },
    # Written for the handbook's readers, not for the owner: plain language only.
    "handover": {
        "label": "Handover",
        "fields": {
            "purpose": {"type": "markdown", "label": "What is this for?"},
            "if_off": {
                "type": "markdown",
                "label": "What happens if it is switched off?",
            },
            "who_knows": {"type": "string", "label": "Who else knows about it?"},
            "renewal_date": {"type": "date", "label": "Renews on"},
        },
    },
    # For what people use (photos, TV, heating). Read in the handbook as well.
    "outage": {
        "label": "Outage",
        "fields": {
            "workaround": {"type": "markdown", "label": "What to do instead"},
        },
    },
    # When someone last made sure that what is written here is still true.
    "review": {
        "label": "Review",
        "fields": {
            "last_reviewed": {"type": "date", "label": "Last Reviewed"},
        },
    },
}

# Fields always present in the information section
_DEFAULT_INFO_FIELDS: dict[str, dict] = {
    "name": {"type": "string", "required": True, "label": "Name"},
    "description": {"type": "markdown", "label": "Description"},
}


class FieldType(str, Enum):
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    URL = "url"
    EMAIL = "email"
    ENUM = "enum"
    TAGS = "tags"
    MARKDOWN = "markdown"
    RELATION = "relation"
    JSON = "json"  # arbitrary nested data
    LIST = "list"  # list of primitives


# Per-type validators.  Each returns (ok: bool, cleaned_value | error_msg).
def _validate_string(value: Any, field_def: dict) -> tuple[bool, Any]:
    if not isinstance(value, str):
        return False, "expected string"
    mx = field_def.get("max_length")
    if mx and len(value) > mx:
        return False, f"exceeds max_length ({mx})"
    mn = field_def.get("min_length")
    if mn and len(value) < mn:
        return False, f"below min_length ({mn})"
    pattern = field_def.get("pattern")
    if pattern and not re.match(pattern, value):
        return False, f"does not match pattern {pattern}"
    return True, value


def _validate_number(value: Any, field_def: dict) -> tuple[bool, Any]:
    if isinstance(value, bool):
        return False, "expected number, got bool"
    if not isinstance(value, (int, float)):
        return False, "expected number"
    mn = field_def.get("min")
    if mn is not None and value < mn:
        return False, f"below minimum ({mn})"
    mx = field_def.get("max")
    if mx is not None and value > mx:
        return False, f"exceeds maximum ({mx})"
    return True, value


def _validate_boolean(value: Any, _: dict) -> tuple[bool, Any]:
    if not isinstance(value, bool):
        return False, "expected boolean"
    return True, value


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DT = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _validate_date(value: Any, _: dict) -> tuple[bool, Any]:
    if isinstance(value, date) and not isinstance(value, datetime):
        return True, value.isoformat()
    if isinstance(value, str) and _ISO_DATE.match(value):
        try:
            date.fromisoformat(value)
            return True, value
        except ValueError:
            pass
    return False, "expected ISO date (YYYY-MM-DD)"


def _validate_datetime(value: Any, _: dict) -> tuple[bool, Any]:
    if isinstance(value, datetime):
        return True, value.isoformat()
    if isinstance(value, str) and _ISO_DT.match(value):
        try:
            datetime.fromisoformat(value)
            return True, value
        except ValueError:
            pass
    return False, "expected ISO datetime"


_URL_RE = re.compile(r"^https?://\S+$")


def _validate_url(value: Any, _: dict) -> tuple[bool, Any]:
    if isinstance(value, str) and _URL_RE.match(value):
        return True, value
    return False, "expected a valid URL (http/https)"


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_email(value: Any, _: dict) -> tuple[bool, Any]:
    if isinstance(value, str) and _EMAIL_RE.match(value):
        return True, value.lower()
    return False, "expected a valid email"


def _validate_enum(value: Any, field_def: dict) -> tuple[bool, Any]:
    options = field_def.get("options", [])
    if value not in options:
        return False, f"must be one of: {', '.join(options)}"
    return True, value


def _validate_tags(value: Any, _: dict) -> tuple[bool, Any]:
    if isinstance(value, str):
        value = [t.strip() for t in value.split(",") if t.strip()]
    if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
        return False, "expected list of strings"
    return True, value


def _validate_markdown(value: Any, _: dict) -> tuple[bool, Any]:
    if not isinstance(value, str):
        return False, "expected string (markdown)"
    return True, value


def _validate_relation(value: Any, field_def: dict) -> tuple[bool, Any]:
    many = field_def.get("many", False)
    any = field_def.get("target") == "*"

    if any:
        if many:
            if isinstance(value, list) and all(
                isinstance(v, (str, int)) for v in value
            ):
                return True, value
            return False, "expected list of IDs or homebase:// references"
        if isinstance(value, (str, int)):
            return True, value
        return False, "expected a single ID or homebase:// reference"

    if many:
        if isinstance(value, list) and all(isinstance(v, (str, int)) for v in value):
            return True, value
        return False, "expected list of IDs"
    if isinstance(value, (str, int)):
        return True, value
    return False, "expected a single ID"


def _validate_json(value: Any, _: dict) -> tuple[bool, Any]:
    # Accept anything JSON-serialisable.
    try:
        json.dumps(value)
        return True, value
    except TypeError, ValueError:
        return False, "value is not JSON-serialisable"


def _validate_list(value: Any, field_def: dict) -> tuple[bool, Any]:
    if not isinstance(value, list):
        return False, "expected list"
    item_type = field_def.get("item_type", "string")
    validator = _VALIDATORS.get(item_type, _validate_string)
    cleaned = []
    for i, item in enumerate(value):
        ok, result = validator(item, field_def)
        if not ok:
            return False, f"item [{i}]: {result}"
        cleaned.append(result)
    return True, cleaned


_VALIDATORS: dict[str, Any] = {
    FieldType.STRING: _validate_string,
    FieldType.NUMBER: _validate_number,
    FieldType.BOOLEAN: _validate_boolean,
    FieldType.DATE: _validate_date,
    FieldType.DATETIME: _validate_datetime,
    FieldType.URL: _validate_url,
    FieldType.EMAIL: _validate_email,
    FieldType.ENUM: _validate_enum,
    FieldType.TAGS: _validate_tags,
    FieldType.MARKDOWN: _validate_markdown,
    FieldType.RELATION: _validate_relation,
    FieldType.JSON: _validate_json,
    FieldType.LIST: _validate_list,
}


def is_id(text: str) -> bool:
    """Whether text can be a record number. int() raises on enormous ones."""
    return text.isdecimal() and len(text) <= 18


def parse_text(ftype: str, raw: str, *, many: bool = False) -> Any:
    """Turn text (CLI flag, query string, container label) into a field value.

    Does not validate: text that does not fit the type is returned unchanged, so
    the validator can report it.
    """
    if ftype in ("tags", "list") or (ftype == "relation" and many):
        if raw.lstrip().startswith("["):
            try:
                return json.loads(raw)
            except ValueError, RecursionError:
                return raw
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if ftype == "relation":
            return [parse_text("relation", p) for p in parts]
        return parts
    if ftype == "relation":
        return int(raw) if is_id(raw.strip()) else raw
    if ftype == "boolean":
        return {"true": True, "false": False}.get(raw.strip().lower(), raw)
    if ftype in ("number", "json"):
        try:
            return json.loads(raw)
        except ValueError, RecursionError:
            return raw
    return raw


# Schema loader & manager


class SchemaError(Exception):
    """Raised when the schema definition itself is invalid."""


class ValidationError(Exception):
    """Raised when a document fails validation against its entity schema."""

    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__(f"Validation failed: {errors}")


def _mapping(value: Any, where: str) -> dict:
    """A missing or empty entry is {}; anything but a mapping is a mistake."""
    if not value:
        return {}
    if not isinstance(value, dict):
        raise SchemaError(f"'{where}' must be names with their settings (key: value)")
    return value


def _name_text(raw: dict, key: str, default: str) -> str:
    """A name people read. A number is taken as written, anything else is not set."""
    value = raw.get(key)
    return str(value) if isinstance(value, (str, int, float)) else default


def _flag(value: Any) -> bool:
    """A yes/no setting. In quotes, "no" and "false" still mean no."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "on", "1")
    return bool(value)


class FieldDef:
    """Parsed field definition with helper properties."""

    __slots__ = (
        "name",
        "raw",
        "type",
        "required",
        "default",
        "many",
        "target",
        "options",
        "searchable",
        "hidden",
        "related_name",
        "label",
        "display",
    )

    def __init__(self, name: str, raw: dict):
        if not isinstance(name, str):
            raise SchemaError(f"field name '{name}' is not text, put it in quotes")
        if name in _RESERVED_FIELDS or name.startswith("_"):
            raise SchemaError(
                f"field '{name}': this name is used by homebase, rename the field"
            )
        self.name = name
        self.raw = raw
        try:
            self.type = FieldType(raw.get("type", "string"))
        except ValueError:
            raise SchemaError(
                f"field '{name}': unknown type '{raw['type']}'. "
                f"Types: {', '.join(t.value for t in FieldType)}"
            ) from None
        self.required = _flag(raw.get("required", False))
        self.default = raw.get("default")
        self.many = raw.get("many", False)
        self.target = raw.get("target")  # relation target entity
        # optional reverse relation name
        self.related_name = _name_text(raw, "related_name", "") or None
        self.options = raw.get("options", [])  # enum options
        self.searchable = _flag(raw.get("searchable", True))
        self.hidden = _flag(raw.get("hidden", False))  # hide from list views
        self.label = _name_text(raw, "label", name.replace("_", " ").title())
        self.display = raw.get("display")  # UI display hint, e.g. "chips"
        self._check()

    def _check(self) -> None:
        """Fail at startup for what would otherwise fail on every save."""
        where = f"field '{self.name}'"
        kind: Any = self.type
        if self.type == FieldType.LIST:
            kind = self.raw.get("item_type", "string")
            if not isinstance(kind, str):  # unknown items are text
                self.raw = {k: v for k, v in self.raw.items() if k != "item_type"}
                kind = "string"
            elif kind not in _VALIDATORS:
                kind = "string"
        if kind == FieldType.ENUM and (
            not isinstance(self.options, list)
            or not self.options
            or not all(isinstance(o, str) for o in self.options)
        ):
            # Forms and filters send text; YAML reads yes/no/on/off as true/false
            raise SchemaError(
                f"{where}: enum needs 'options' that are text, written as a list "
                "[a, b]; put numbers and yes/no/on/off in quotes"
            )
        limits = {
            FieldType.STRING: ("min_length", "max_length"),
            FieldType.NUMBER: ("min", "max"),
        }.get(kind, ())
        for key in limits:
            value = self.raw.get(key)
            # A length of 0 or nothing means no limit; for numbers 0 is one.
            if value is None or (key.endswith("length") and not value):
                continue
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise SchemaError(f"{where}: '{key}' must be a number, without quotes")
        if pattern := self.raw.get("pattern"):
            try:
                re.compile(pattern)
            except (re.error, TypeError) as e:
                raise SchemaError(f"{where}: invalid pattern: {e}") from None
        if self.default is not None:
            ok, result = _VALIDATORS[self.type](self.default, self.raw)
            if not ok:
                raise SchemaError(f"{where}: invalid default: {result}")
            self.default = result  # e.g. an unquoted YAML date becomes text
        if self.type == FieldType.RELATION and self.default is not None:
            # A default that is not a link would make creating a record fail.
            refs = self.default if isinstance(self.default, list) else [self.default]
            if not all(
                str(r).startswith("homebase://")
                if self.target == "*"
                else is_id(str(r))
                for r in refs
            ):
                self.default = None

    @property
    def is_relation(self) -> bool:
        return self.type == FieldType.RELATION

    @property
    def is_tag(self) -> bool:
        """Managed as a tag: shown under the record's title, not among its fields."""
        return self.display == "chips" and self.type in (
            FieldType.BOOLEAN,
            FieldType.ENUM,
        )

    def can_show(self, value: Any) -> bool:
        """Whether a stored value can be shown as this type. After a schema change
        it may not; then it is shown as plain text."""
        match self.type:
            case FieldType.JSON:
                return True
            case FieldType.BOOLEAN:
                return isinstance(value, bool)
            case FieldType.MARKDOWN:
                return isinstance(value, str)
            case FieldType.URL:
                return isinstance(value, str) and bool(_URL_RE.match(value))
            case FieldType.RELATION:
                values = value if isinstance(value, list) else [value]
            case FieldType.TAGS | FieldType.LIST:
                if not isinstance(value, list):
                    return False
                values = value
            case _:
                values = [value]
        return all(isinstance(v, (str, int, float)) for v in values) and not (
            isinstance(value, bool)
        )

    def to_dict(self) -> dict:
        """JSON-safe representation for the frontend."""
        d: dict[str, Any] = {
            "type": self.type.value,
            "required": self.required,
            "label": self.label,
        }
        if self.default is not None:
            d["default"] = self.default
        if self.options:
            d["options"] = self.options
        if self.target:
            d["target"] = self.target
            d["many"] = self.many
        if self.hidden:
            d["hidden"] = True
        if self.related_name:
            d["related_name"] = self.related_name
        if self.display:
            d["display"] = self.display
        if self.is_tag:
            d["tag"] = True
        # Forward any extra keys the user put in the field def
        extras = {
            k: v
            for k, v in self.raw.items()
            if k
            not in {
                "type",
                "required",
                "default",
                "options",
                "target",
                "many",
                "searchable",
                "hidden",
                "related_name",
                "label",
                "display",
                "tag",
            }
        }
        d.update(extras)
        return d


class TagDef:
    """A globally defined tag category available across all entities."""

    __slots__ = ("name", "label", "options")

    def __init__(self, name: str, raw: dict):
        self.name = name
        self.label = _name_text(raw, "label", name.replace("_", " ").title())
        # With options a tag has one of these values, without it is yes/no.
        self.options = raw.get("options", [])
        if "options" in raw:
            try:
                FieldDef(name, {"type": "enum", "options": self.options})
            except SchemaError as e:
                raise SchemaError(str(e).replace("field", "tag", 1)) from None

    def to_field_raw(self) -> dict:
        """Return a field definition dict suitable for use in an entity section."""
        raw = {"type": "boolean", "label": self.label, "display": "chips"}
        if self.options:
            raw |= {"type": "enum", "options": self.options}
        return raw

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"label": self.label}
        if self.options:
            d["options"] = self.options
        return d


class SectionDef:
    """A named group of fields within an entity (v2 schema)."""

    __slots__ = ("name", "label", "fields", "predefined")

    def __init__(self, name: str, raw: dict, *, predefined: bool = False):
        self.name = name
        self.predefined = predefined
        self.label = _name_text(raw, "label", name.replace("_", " ").title())
        raw_fields = raw.get("fields") or {}
        self.fields: dict[str, FieldDef] = {
            fname: FieldDef(fname, fdef if isinstance(fdef, dict) else {"type": fdef})
            for fname, fdef in raw_fields.items()
        }

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "predefined": self.predefined,
            "fields": {fname: fdef.to_dict() for fname, fdef in self.fields.items()},
        }


class Assessment:
    """The `assessment:` trait: records that answer questions about another record,
    one record per point in time. Its two fields are added by homebase."""

    SUBJECT = "subject"  # the record it is about
    DATE = "assessed_on"
    SECTION = "assessment"  # the section that holds the two

    __slots__ = ("of", "every")

    def __init__(self, raw: Any):
        raw = raw if isinstance(raw, dict) else {}
        self.of = raw.get("of")  # a record type or "*", checked by Schema
        if not self.of or not isinstance(self.of, str):
            raise SchemaError(
                "add 'of', the record type it is about, or \"*\" for any type"
            )
        self.every = raw.get("every")  # days, or None
        if self.every is not None and not (
            type(self.every) is int and 0 < self.every <= 36500
        ):
            raise SchemaError(
                "'every' must be a whole number of days from 1 to 36500, without quotes"
            )

    def fields(self, plural: str) -> dict[str, dict]:
        return {
            self.SUBJECT: {
                "type": "relation",
                "label": "Subject",
                "target": self.of,
                "required": True,
                "related_name": plural,
            },
            self.DATE: {"type": "date", "label": "Assessed on", "required": True},
        }

    def to_dict(self) -> dict:
        return {
            "of": self.of,
            "every": self.every,
            "subject": self.SUBJECT,
            "date": self.DATE,
        }


class EntityDef:
    """Parsed entity definition."""

    __slots__ = (
        "name",
        "raw",
        "fields",
        "sections",
        "icon",
        "label",
        "plural",
        "list_columns",
        "display_field",
        "junction",
        "assessment",
        "acts_as",
        "color_id",
    )

    def __init__(self, name: str, raw: dict, tags: dict[str, TagDef] | None = None):
        self.name = name
        self.raw = raw
        self.icon = _name_text(raw, "icon", "box")
        self.label = _name_text(raw, "label", name.replace("_", " ").title())
        self.plural = _name_text(raw, "plural", self.label + "s")
        self.junction = raw.get("junction", None)
        try:
            self.assessment = (
                Assessment(raw["assessment"]) if "assessment" in raw else None
            )
        except SchemaError as e:
            raise SchemaError(f"Entity '{name}', assessment: {e}") from None
        if self.assessment:
            self._check_assessment(raw)
        self.acts_as: str | None = raw.get("acts_as")
        if self.acts_as is not None:
            if self.acts_as not in NETWORK_ROLES:
                raise SchemaError(
                    f"Entity '{name}': acts_as must be {' or '.join(NETWORK_ROLES)}"
                )
            if self.junction or self.assessment:
                raise SchemaError(
                    f"Entity '{name}': a junction or assessment cannot use acts_as; "
                    "set it on the types a junction connects"
                )
        color = str(raw.get("color_id"))  # anything but 1 to 12: assigned in order
        colors = map(str, range(1, MAX_COLORS + 1))
        self.color_id = int(color) if color in colors else None
        self.sections: dict[str, SectionDef] = {}
        self.fields: dict[str, FieldDef] = {}

        if self.assessment or any(
            k in raw for k in ("information", "enabled_sections", "sections")
        ):
            # Assessments have no tags.
            self._build_from_sections(raw, {} if self.assessment else tags or {})
        else:
            self._build_from_flat_fields(raw)

        if not self.fields:
            raise SchemaError(f"Entity '{name}' has no fields defined")

        self.display_field = raw.get("display_field", next(iter(self.fields)))
        columns = raw.get("list_columns") or []
        self.list_columns = [columns] if isinstance(columns, str) else list(columns)
        for fname in [self.display_field, *self.list_columns]:
            if fname not in self.fields:
                raise SchemaError(
                    f"Entity '{name}': display_field or list_columns names "
                    f"unknown field '{fname}'"
                )

        if not self.list_columns and self.assessment:
            first = [Assessment.SUBJECT, Assessment.DATE]
            rest = [
                n
                for n, f in self.fields.items()
                if not (f.hidden or f.is_tag) and n not in first
            ]
            rest.remove(self.display_field) if self.display_field in rest else None
            self.list_columns = [*first, *rest][:4]
        if not self.list_columns:
            self.list_columns = [
                f.name
                for f in sorted(
                    self.fields.values(),
                    key=lambda f: (not f.required, f.name),
                )
                if not (f.hidden or f.is_tag) and f.name != self.display_field
            ][:4]
        # The title column links to the record, so every list needs it
        if self.display_field not in self.list_columns:
            self.list_columns = [self.display_field, *self.list_columns]

        if self.junction:
            if not isinstance(self.junction, dict):
                raise SchemaError(
                    f"Entity '{name}': junction must be a dict with 'left' and 'right'"
                )
            if "left" not in self.junction or "right" not in self.junction:
                raise SchemaError(
                    f"Entity '{name}': junction must contain 'left' and 'right' keys"
                )

    def _check_assessment(self, raw: dict) -> None:
        where = f"Entity '{self.name}', assessment"
        if "junction" in raw:
            raise SchemaError(f"{where}: a type cannot also be a junction; remove one")
        if "fields" in raw:
            raise SchemaError(
                f"{where}: 'fields' cannot be used here; move them into 'sections'"
            )
        sections = raw.get("sections") or {}
        if Assessment.SECTION in sections:
            raise SchemaError(
                f"{where}: homebase adds the section '{Assessment.SECTION}', "
                "rename yours"
            )
        info = (raw.get("information") or {}).get("additional_fields") or {}
        own = [*info]
        for section in sections.values():
            own += (section or {}).get("fields") or {}
        for taken in (Assessment.SUBJECT, Assessment.DATE):
            if taken in own:
                raise SchemaError(
                    f"{where}: homebase adds the field '{taken}', rename your field"
                )

    def _build_from_sections(self, raw: dict, tags: dict[str, TagDef]) -> None:
        """Build fields and sections from v2 schema layout."""
        # 1. Information section — default fields + injected tags + additional_fields
        info_raw = raw.get("information") or {}
        info_fields: dict[str, dict] = dict(_DEFAULT_INFO_FIELDS)
        for tag_name, tag_def in tags.items():
            if tag_name in _DEFAULT_INFO_FIELDS:
                raise SchemaError(
                    f"tag '{tag_name}': every record has a field of that name, "
                    "rename the tag"
                )
            info_fields[tag_name] = tag_def.to_field_raw()
        for fname, fdef in (info_raw.get("additional_fields") or {}).items():
            info_fields[fname] = fdef if isinstance(fdef, dict) else {"type": fdef}
        if self.assessment and "name" not in (info_raw.get("additional_fields") or {}):
            # Left empty, the server names it after the subject and the date.
            info_fields["name"] = {**_DEFAULT_INFO_FIELDS["name"], "required": False}
        self.sections["information"] = SectionDef(
            "information", {"label": "Information", "fields": info_fields}
        )
        if self.assessment:
            self.sections[Assessment.SECTION] = SectionDef(
                Assessment.SECTION,
                {"label": "Assessment", "fields": self.assessment.fields(self.plural)},
                predefined=True,
            )

        # 2. Predefined sections activated by enabled_sections
        for section_key in raw.get("enabled_sections") or []:
            if section_key not in _PREDEFINED_SECTIONS:
                raise SchemaError(
                    f"Entity '{self.name}': unknown predefined section '{section_key}'"
                )
            template = _PREDEFINED_SECTIONS[section_key]
            fields = dict(template["fields"])
            if "successor" in fields:
                fields["successor"] = {**fields["successor"], "target": self.name}
                # Schemas from before this field existed may have their own.
                custom = (raw.get("sections") or {}).values()
                if "successor" in info_fields or any(
                    "successor" in ((s or {}).get("fields") or {}) for s in custom
                ):
                    del fields["successor"]
            self.sections[section_key] = SectionDef(
                section_key, {**template, "fields": fields}, predefined=True
            )

        # 3. Custom sections
        for sname, sdef in (raw.get("sections") or {}).items():
            self.sections[sname] = SectionDef(sname, sdef)

        # Flatten all section fields for validation
        for section in self.sections.values():
            self.fields.update(section.fields)

    def _build_from_flat_fields(self, raw: dict) -> None:
        """Build fields from legacy flat fields layout."""
        raw_fields = raw.get("fields") or {}
        if not raw_fields:
            raise SchemaError(f"Entity '{self.name}' has no fields defined")
        self.fields = {
            fname: FieldDef(fname, fdef if isinstance(fdef, dict) else {"type": fdef})
            for fname, fdef in raw_fields.items()
        }

    @property
    def successor(self) -> FieldDef | None:
        """The ready-made field that says what replaces a record."""
        section = self.sections.get("lifecycle_status")
        return section.fields.get("successor") if section else None

    def stage(self, record: dict) -> str | None:
        """planned, active, deprecated or retired; None if nobody said, or if the
        type does not use the ready-made lifecycle_status."""
        section = self.sections.get("lifecycle_status")
        return record.get("status") if section and section.predefined else None

    @property
    def relation_fields(self) -> list[FieldDef]:
        return [f for f in self.fields.values() if f.is_relation]

    @property
    def searchable_fields(self) -> list[FieldDef]:
        return [
            f
            for f in self.fields.values()
            if f.searchable
            and f.type
            in (
                FieldType.STRING,
                FieldType.MARKDOWN,
                FieldType.URL,
                FieldType.EMAIL,
                FieldType.TAGS,
            )
        ]

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "name": self.name,
            "icon": self.icon,
            "label": self.label,
            "plural": self.plural,
            "display_field": self.display_field,
            "list_columns": self.list_columns,
            "fields": {fname: fdef.to_dict() for fname, fdef in self.fields.items()},
            "junction": self.junction,
            "assessment": self.assessment and self.assessment.to_dict(),
            "acts_as": self.acts_as,
            "color_id": self.color_id,
        }
        if self.sections:
            d["sections"] = {
                sname: sdef.to_dict() for sname, sdef in self.sections.items()
            }
        return d


class CollectorDef:
    """Which records and fields a collector source (e.g. docker) fills."""

    __slots__ = ("source", "entity", "fields", "host_field", "documentation")

    def __init__(self, source: str, raw: dict, entities: dict[str, EntityDef]):
        self.source = source
        self.entity: str = raw.get("entity", "")
        if self.entity not in entities:
            raise SchemaError(f"collector '{source}': unknown entity '{self.entity}'")
        known = entities[self.entity].fields
        # Collected fact -> field name, e.g. {"image": "container_image"}
        self.fields: dict[str, str] = _mapping(
            raw.get("fields"), f"collector: {source}: fields"
        )
        # Relation field that points to the record of the reporting host
        self.host_field: str | None = raw.get("host_field")
        # A collected record counts as undocumented while all of these are empty
        self.documentation: list[str] = raw.get(
            "documentation", ["description"] if "description" in known else []
        )
        for fname in [*self.fields.values(), *self.documentation]:
            if fname not in known:
                raise SchemaError(f"collector '{source}': unknown field '{fname}'")
        if self.host_field and (
            self.host_field not in known
            or not known[self.host_field].is_relation
            or known[self.host_field].many
            or known[self.host_field].target == "*"
        ):
            raise SchemaError(
                f"collector '{source}': host_field must be a single relation "
                "with a fixed target"
            )


class CoverageDef:
    """A link every record of a type should have, e.g. a backup that covers it."""

    __slots__ = ("label", "entity", "source", "field", "where")

    def __init__(self, raw: dict, entities: dict[str, EntityDef]):
        self.entity = str(raw.get("entity", ""))
        self.source, _, self.field = str(raw.get("linked_by", "")).partition(".")
        self.where: dict = dict(raw.get("where") or {})
        what = "checks, coverage"
        for name in (self.entity, self.source):
            if name not in entities:
                raise SchemaError(f"{what}: unknown entity '{name}'")
        field = entities[self.source].fields.get(self.field)
        if (
            field is None
            or not field.is_relation
            or field.target not in ("*", self.entity)
        ):
            raise SchemaError(
                f"{what}: linked_by must be a relation that can point to "
                f"'{self.entity}', written as entity.field"
            )
        for name, value in self.where.items():
            wanted = entities[self.entity].fields.get(name)
            if wanted is None:
                raise SchemaError(f"{what}: unknown field '{name}' in where")
            # A typo would match nothing, and the check would always pass.
            if wanted.type == FieldType.ENUM and value not in (wanted.options or []):
                raise SchemaError(f"{what}: '{name}' has no option '{value}'")
            if isinstance(value, str):
                try:
                    parse_text(wanted.type, value)
                except ValueError as e:
                    raise SchemaError(f"{what}: '{name}' in where: {e}") from None
        self.label = _name_text(raw, "label", entities[self.source].plural)


@lru_cache(maxsize=2)  # the text before and after a change
def load_yaml(text: str) -> Any:
    """The text as data, read once for all who need it: never change the result.

    Not CSafeLoader: libyaml accepts texts PyYAML refuses (some tabs and `?`) and
    reads `!` differently, and schema_edit needs yaml.compose() to agree.
    """
    return yaml.safe_load(text)


class Schema:
    """
    The main schema manager.

    Usage:
        schema = Schema.from_file("schema.yaml")
        schema.validate("service", {"name": "Plex", "status": "running"})
        frontend_payload = schema.to_dict()
    """

    def __init__(self, raw: dict):
        raw_entities = raw.get("entities") if isinstance(raw, dict) else None
        if not raw_entities or not isinstance(raw_entities, dict):
            raise SchemaError(
                "Schema must define at least one entity under 'entities:'"
            )

        self.meta: dict = _mapping(raw.get("meta"), "meta")
        self.globals: dict = _mapping(raw.get("globals"), "globals")

        self.tags: dict[str, TagDef] = {
            tname: TagDef(tname, _mapping(tdef, f"tags: {tname}"))
            for tname, tdef in _mapping(raw.get("tags"), "tags").items()
        }

        self.entities: dict[str, EntityDef] = {}
        for ename, edef in raw_entities.items():
            if (
                not isinstance(ename, str)
                or not _ENTITY_NAME.fullmatch(ename)
                or ename == "document"
            ):
                raise SchemaError(
                    f"Entity '{ename}': rename it. Use letters, digits, '-' and '_', "
                    "not starting with '_', and not 'document'"
                )
            try:
                self.entities[ename] = EntityDef(ename, edef or {}, self.tags)
            except SchemaError as e:
                if str(e).startswith("Entity "):
                    raise
                raise SchemaError(f"Entity '{ename}', {e}") from None
            except (AttributeError, TypeError) as e:  # e.g. a list for a mapping
                raise SchemaError(
                    f"Entity '{ename}' is not laid out as expected: {e}"
                ) from e

        self.collectors: dict[str, CollectorDef] = {
            source: CollectorDef(
                source, _mapping(cdef, f"collector: {source}"), self.entities
            )
            for source, cdef in _mapping(raw.get("collector"), "collector").items()
        }

        checks = _mapping(raw.get("checks"), "checks")
        try:
            self.review_days = int(checks.get("review_days", 365))
            self.coverage = [
                CoverageDef(c, self.entities) for c in checks.get("coverage") or []
            ]
        except (AttributeError, TypeError, ValueError, OverflowError) as e:
            raise SchemaError(f"checks is not laid out as expected: {e}") from e

        self._validate_relations()
        self._build_reverse_relations()

        # Assign colors
        for i, ename in enumerate(self.entities):
            if not self.entities[ename].color_id:
                self.entities[ename].color_id = (i % MAX_COLORS) + 1

    # ── Loaders ───────────────────────────────

    @classmethod
    def from_file(cls, path: str | Path) -> "Schema":
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise SchemaError(f"cannot read {path}: {e.strerror}") from e
        except ValueError as e:  # not UTF-8
            raise SchemaError(f"{path} is broken: {e}") from e
        return cls.from_text(text, is_json=path.suffix == ".json", name=str(path))

    @classmethod
    def from_text(
        cls, text: str, *, is_json: bool = False, name: str = "the schema"
    ) -> "Schema":
        """Every problem with the text is a SchemaError; `name` says where it is."""
        try:  # YAML also reads JSON
            data = json.loads(text) if is_json else load_yaml(text)
            # A YAML alias can point at itself, which nothing later survives.
            json.dumps(data, default=str, skipkeys=True)
        except (ValueError, TypeError, RecursionError, yaml.YAMLError) as e:
            raise SchemaError(f"{name} is broken: {' '.join(str(e).split())}") from e
        try:
            return cls(data)
        except (AttributeError, TypeError, ValueError, KeyError, RecursionError) as e:
            raise SchemaError(f"{name} is not laid out as expected: {e}") from e

    # ── Validation ────────────────────────────

    def validate(
        self,
        entity_type: str,
        doc: dict,
        *,
        partial: bool = False,
    ) -> dict:
        """
        Validate a document against its entity schema.

        Args:
            entity_type: Key from schema.yaml entities.
            doc:         The document (dict) to validate.
            partial:     For updates. Omitted fields are left alone, and a field
                         sent as None stays None, which removes it from the record.

        Returns:
            Cleaned document with defaults applied and values coerced.

        Raises:
            SchemaError:     If entity_type is unknown.
            ValidationError: If any field fails validation.
        """
        entity = self._get_entity(entity_type)
        errors: dict[str, str] = {}
        cleaned: dict[str, Any] = {}

        for fname, fdef in entity.fields.items():
            value = doc.get(fname)
            if fname not in doc and not partial:
                value = fdef.default  # sent as None: left open on purpose

            # Handle missing fields. A blank text does not count as filled in.
            if fdef.required and isinstance(value, str) and not value.strip():
                value = None
            if value is None:
                if fdef.required and (not partial or fname in doc):
                    errors[fname] = "required"
                elif partial:
                    if fname in doc:
                        cleaned[fname] = None
                # else: field simply absent — fine.
                continue

            # Run the type validator.
            validator = _VALIDATORS.get(fdef.type, _validate_string)
            ok, result = validator(value, fdef.raw)
            if ok:
                cleaned[fname] = result
            else:
                errors[fname] = result

        # Reject unknown fields (configurable: strict mode).
        if self.globals.get("strict_fields", False):
            extra = set(doc.keys()) - set(entity.fields.keys())
            for key in extra:
                errors[key] = "unknown field"
        else:
            # Permissive: pass through unknown fields untouched.
            for key, val in doc.items():
                if key not in entity.fields and key not in cleaned:
                    cleaned[key] = val

        # NaN, Infinity and half a surrogate pair would break every later page.
        for key, value in cleaned.items():
            try:
                json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
            except TypeError, ValueError:
                errors[key] = "contains a number or character that cannot be saved"

        if errors:
            raise ValidationError(errors)

        return cleaned

    # ── Relationship helpers ──────────────────

    def get_relations_for(self, entity_type: str) -> list[dict]:
        """Forward relations: fields on this entity that point elsewhere."""
        entity = self._get_entity(entity_type)
        return [
            {"field": f.name, "target": f.target, "many": f.many}
            for f in entity.relation_fields
        ]

    def get_reverse_relations_for(self, entity_type: str) -> list[dict]:
        """Reverse relations: other entities that point to this one."""
        return self._reverse_relations.get(entity_type, [])

    # ── Schema export ─────────────────────────

    def entity_names(self) -> list[str]:
        return list(self.entities.keys())

    def get_entity(self, entity_type: str) -> EntityDef:
        return self._get_entity(entity_type)

    def to_dict(self) -> dict:
        """Full schema payload for GET /api/schema."""
        return {
            "meta": self.meta,
            "globals": self.globals,
            "tags": {tname: tdef.to_dict() for tname, tdef in self.tags.items()},
            "entities": {
                ename: edef.to_dict() for ename, edef in self.entities.items()
            },
            "relations": {
                ename: {
                    "forward": self.get_relations_for(ename),
                    "reverse": self.get_reverse_relations_for(ename),
                }
                for ename in self.entities
            },
        }

    # ── Internals ─────────────────────────────

    def _get_entity(self, entity_type: str) -> EntityDef:
        if entity_type not in self.entities:
            raise SchemaError(
                f"Unknown entity type '{entity_type}'. "
                f"Available: {list(self.entities.keys())}"
            )
        return self.entities[entity_type]

    def can_be_assessed(self, entity_type: str) -> bool:
        entity = self.entities[entity_type]
        return not entity.junction and not entity.assessment

    def _validate_relations(self) -> None:
        """Ensure all relation targets reference existing entities."""
        for ename, edef in self.entities.items():
            of = edef.assessment.of if edef.assessment else "*"
            if of != "*":
                where = f"Entity '{ename}', assessment: of"
                if of not in self.entities:
                    raise SchemaError(f"{where}: there is no record type '{of}'")
                if not self.can_be_assessed(of):
                    raise SchemaError(
                        f"{where}: '{of}' cannot be assessed; choose a type that "
                        "is no junction and no assessment"
                    )
            for fdef in edef.relation_fields:
                if fdef.target == "*":
                    continue  # wildcard target allowed
                if not isinstance(fdef.target, str):
                    raise SchemaError(
                        f"Entity '{ename}', field '{fdef.name}': a relation needs "
                        "'target', an entity type or \"*\""
                    )
                if fdef.target not in self.entities:
                    raise SchemaError(
                        f"Entity '{ename}', field '{fdef.name}': "
                        f"relation target '{fdef.target}' does not exist"
                    )

    def _build_reverse_relations(self) -> None:
        """Pre-compute reverse relation map for fast lookups."""
        self._reverse_relations: dict[str, list[dict]] = {
            ename: [] for ename in self.entities
        }
        for ename, edef in self.entities.items():
            for fdef in edef.relation_fields:
                wildcard = fdef.target == "*"
                targets = self.entities if wildcard else [fdef.target]
                if edef.assessment and fdef.name == Assessment.SUBJECT:
                    targets = [t for t in targets if self.can_be_assessed(str(t))]
                for target in targets:
                    self._reverse_relations[target].append(  # type: ignore
                        {
                            "entity": ename,
                            "field": fdef.name,
                            "many": fdef.many,
                            "related_name": fdef.related_name,
                            # Stored as homebase:// links instead of bare ids
                            "wildcard": wildcard,
                        }
                    )

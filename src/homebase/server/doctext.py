"""A document as one Markdown text, the way the editor shows it.

Stored documents are lists of content items (see blocks.py). In the text, a live
table or value is a line of its own:

    {{table service status=active show:name,host only:filled}}
    {{value host/1 ip}}
    {{chart service by:status as:donut}}
    {{connections service/3}}

An item that cannot be written like that becomes {{json {...}}}, so opening and
saving a document never loses anything.
"""

import json
import re
import shlex

from homebase.core.config import schema
from homebase.server.blocks import validate_block

_COMMAND = re.compile(r"\{\{\s*(\w+)\s+(.*?)\s*\}\}\s*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
# Word in a {{chart}} line -> key of the item, in the order they are written.
_CHART = {
    **{k: k for k in ("by", "split", "sum", "avg")},
    "as": "form",
    **{k: k for k in ("from", "to")},
    **{k: k for k in ("sort", "limit", "title", "color", "size")},
}


def _fence_after(line: str, fence: str) -> str:
    """The code fence that is open after this line, or ''."""
    match = _FENCE.match(line)
    if not match:
        return fence
    mark, rest = match.groups()
    if not fence:
        return "" if mark[0] == "`" and "`" in rest else mark
    closes = mark[0] == fence[0] and len(mark) >= len(fence) and not rest.strip()
    return "" if closes else fence


def _entity_name(text: str) -> str:
    """People write the name they see: "services" works as well as "service"."""
    for name, edef in schema.entities.items():
        if text.casefold() in (name.casefold(), edef.label.casefold()):
            return name
        if text.casefold() == edef.plural.casefold():
            return name
    return text


def parse_command(line: str) -> dict | None:
    """The item a line stands for; None if it is ordinary text.

    Raises ValueError with a message for people if the command cannot work.
    """
    match = _COMMAND.fullmatch(line)
    if not match:
        return None
    name, rest = match.groups()
    if name == "json":
        try:
            item = json.loads(rest)
        except ValueError as error:
            raise ValueError("This is not valid JSON.") from error
        if not isinstance(item, dict):
            raise ValueError("This is not a content item.")
        return item
    if name not in ("table", "value", "chart", "connections"):
        raise ValueError(
            f"There is no command “{name}”. "
            "Try “table”, “value”, “chart” or “connections”."
        )
    try:
        first, *words = shlex.split(rest)
    except ValueError as error:
        raise ValueError("A quotation mark is missing.") from error
    if name == "connections":
        kind, _, number = first.partition("/")
        if words:
            raise ValueError("Write it like this: {{connections type/number}}")
        ref = f"homebase://{_entity_name(kind)}/{number}"
        return validate_block({"type": "connections", "ref": ref})
    if name == "value":
        kind, _, number = first.partition("/")
        if len(words) != 1:
            raise ValueError("Write it like this: {{value type/number field}}")
        ref = f"homebase://{_entity_name(kind)}/{number}"
        return validate_block({"type": "field", "ref": ref, "field": words[0]})
    if name == "chart":
        chart: dict = {"type": "chart", "entity": _entity_name(first), "where": {}}
        for word in words:
            key, colon, value = word.partition(":")
            if colon and key in _CHART:
                chart[_CHART[key]] = value
            elif "=" in word:
                field, _, value = word.partition("=")
                chart["where"][field] = value
            else:
                options = ", ".join(f"{k}:" for k in _CHART)
                raise ValueError(
                    f"“{word}” is not part of a chart. "
                    f"Use field=value or one of {options}"
                )
        return validate_block(chart)
    item = {"type": "query", "entity": _entity_name(first), "where": {}, "columns": []}
    for word in words:
        if word == "only:filled":
            item["filled_only"] = True
        elif word.startswith("show:"):
            item["columns"] = [c for c in word[5:].split(",") if c]
        elif "=" in word:
            field, _, value = word.partition("=")
            item["where"][field] = value
        else:
            raise ValueError(f"“{word}” is not a filter. Write it as field=value.")
    return validate_block(item)


def _as_text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ",".join(map(str, value))
    return str(value)


def _quote(text: str) -> str:
    if text and shlex.quote(text) == text:
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_command(item: dict) -> str:
    """The line for a table, value or chart. Parsing it gives the same item again."""
    try:
        valid = validate_block(item)
        if valid["type"] == "field":
            ref = valid["ref"].removeprefix("homebase://")
            line = f"{{{{value {_quote(ref)} {_quote(valid['field'])}}}}}"
        elif valid["type"] == "connections":
            ref = valid["ref"].removeprefix("homebase://")
            line = f"{{{{connections {_quote(ref)}}}}}"
        else:
            filters = [
                f"{_quote(field)}={_quote(_as_text(value))}"
                for field, value in valid["where"].items()
            ]
        if valid["type"] == "chart":
            words = [_quote(valid["entity"])]
            for word, key in _CHART.items():
                if word == "sort":
                    words += filters
                if key in valid:
                    words.append(f"{word}:{_quote(str(valid[key]))}")
            line = f"{{{{chart {' '.join(words)}}}}}"
        elif valid["type"] == "query":
            words = [_quote(valid["entity"]), *filters]
            if valid["columns"]:
                words.append("show:" + _quote(",".join(valid["columns"])))
            if valid.get("filled_only"):
                words.append("only:filled")
            line = f"{{{{table {' '.join(words)}}}}}"
        if parse_command(line) == valid:
            return line
    except ValueError, KeyError:
        pass
    return "{{json " + json.dumps(item, ensure_ascii=False) + "}}"


def to_text(items: list[dict]) -> str:
    parts = []
    for item in items:
        key = {"markdown": "content", "text": "text"}.get(str(item.get("type")))
        if key is None:
            parts.append(to_command(item))
            continue
        text = str(item.get(key) or "").strip("\n")
        fence = ""
        for line in text.split("\n"):
            fence = _fence_after(line, fence)
        # An open code block would swallow the next item.
        parts.append(f"{text}\n{fence}" if fence else text)
    return "\n\n".join(part for part in parts if part)


def to_items(text: str) -> list[dict]:
    """Commands that cannot work (yet) stay in the text, as they were typed."""
    items: list[dict] = []
    lines: list[str] = []

    def flush() -> None:
        content = "\n".join(lines).strip("\n")
        if content.strip():
            items.append({"type": "markdown", "content": content})
        lines.clear()

    fence = ""
    for line in text.replace("\r\n", "\n").split("\n"):
        fence = _fence_after(line, fence)
        item = None
        if not fence:
            try:
                item = parse_command(line)
            except ValueError:
                pass
        if item is None:
            lines.append(line)
        else:
            flush()
            items.append(item)
    flush()
    return items

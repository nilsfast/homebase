"""Edit schema.yaml by program without disturbing the owner's formatting.

The text is spliced at the positions PyYAML reports. Every result has to load as
exactly the data the change describes, or nothing is returned.
"""

import copy
import json
import math
import re

import yaml

from homebase.core.schema import FieldType, SchemaError, load_yaml

_OPS = {"add", "set", "remove", "move"}
_MAX_CHANGES, _MAX_PATH, _MAX_DEPTH, _MAX_ITEMS, _MAX_TEXT = 200, 12, 8, 2000, 10_000
_HAND = "This part of the file has to be edited as text"
_SHORT = {t.value for t in FieldType}


def apply_changes(text: str, changes: list[dict], *, is_json: bool = False) -> str:
    """Return text with the changes made, or raise SchemaError."""
    try:
        _check_changes(changes)
        if is_json:
            data = json.loads(text)
            for change in changes:
                data = _apply(data, change)
            out = json.dumps(data, indent=2, ensure_ascii=False)
            return out + "\n" if text.endswith("\n") else out
        bom = "\ufeff" if text.startswith("\ufeff") else ""
        crlf = "\r\n" in text
        out = text.removeprefix(bom).replace("\r\n", "\n")
        for change in changes:
            out = _change(out, change)
        return bom + (out.replace("\n", "\r\n") if crlf else out)
    except SchemaError:
        raise
    except Exception as e:  # nothing but SchemaError may reach the API
        raise SchemaError(f"{_HAND}: {type(e).__name__}: {e}") from e


# The changes, and what they mean for plain data


def _check_changes(changes: list) -> None:
    if not isinstance(changes, list) or len(changes) > _MAX_CHANGES:
        raise SchemaError(f"changes must be a list of at most {_MAX_CHANGES}")
    count = [0]  # one budget for all, as each name set costs a parse of the file
    for c in changes:
        if not isinstance(c, dict) or c.get("op") not in _OPS:
            raise SchemaError(f"a change needs an op: {', '.join(sorted(_OPS))}")
        path = c.get("path")
        if (
            not isinstance(path, list)
            or not 0 < len(path) <= _MAX_PATH
            or not all(isinstance(p, str) and p for p in path)
        ):
            raise SchemaError(f"a path is a list of 1 to {_MAX_PATH} names")
        _check_value(path, 0, count)
        if c["op"] in ("add", "set"):
            if "value" not in c:
                raise SchemaError(f"'{c['op']}' needs a value")
            _check_value(c["value"], 0, count)
        if c["op"] == "move" and (type(c.get("by")) is not int or abs(c["by"]) != 1):
            raise SchemaError("'move' needs by: -1 or 1")


def _check_value(value: object, depth: int, count: list[int]) -> None:
    count[0] += 1
    if depth > _MAX_DEPTH or count[0] > _MAX_ITEMS:
        raise SchemaError("the value is nested too deeply or too large")
    if isinstance(value, str):
        if len(value) > _MAX_TEXT:
            raise SchemaError("the text is too long")
        value.encode()  # half a surrogate pair cannot be written to a file
    elif isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k:
                raise SchemaError("names in a value must be text")
            _check_value(k, depth + 1, count)
            _check_value(v, depth + 1, count)
    elif isinstance(value, list):
        for v in value:
            _check_value(v, depth + 1, count)
    elif isinstance(value, float) and not math.isfinite(value):
        raise SchemaError("a number must be finite")
    elif isinstance(value, int) and abs(value) > 10**18:
        raise SchemaError("the number is too large")
    elif not (value is None or isinstance(value, (bool, int, float))):
        raise SchemaError("the value is not plain data")


def _apply(data: object, change: dict) -> dict:
    """The change made to loaded data: what the new text has to read back as."""
    op, path = change["op"], change["path"]
    creates = op in ("add", "set")
    where = ".".join(path)
    # Copied level by level, so an alias elsewhere is not changed along with it.
    root = node = dict(data) if isinstance(data, dict) else {}
    if data is not None and not isinstance(data, dict):
        raise SchemaError("the file is not a mapping")
    for key in path[:-1]:
        child = node.get(key)
        if creates and child is None:
            child = {}
        elif creates and isinstance(child, str) and child in _SHORT:
            child = {"type": child}
        elif not isinstance(child, dict):
            raise SchemaError(f"there is no '{where}' to {op}")
        node[key] = node = dict(child)
    last = path[-1]
    if op == "add" and last in node:
        raise SchemaError(f"'{where}' already exists")
    if not creates and last not in node:
        raise SchemaError(f"there is no '{where}' to {op}")
    if creates:
        node[last] = copy.deepcopy(change["value"])
    elif op == "remove":
        del node[last]
    else:
        keys = list(node)
        i = keys.index(last)
        j = i + change["by"]
        if 0 <= j < len(keys):
            keys[i], keys[j] = keys[j], keys[i]
            items = {k: node.pop(k) for k in keys}
            node.update(items)
    return root


def _same(a: object, b: object, seen: set) -> bool:
    """Equal including types: True is not 1."""
    if type(a) is not type(b):
        return False
    if (id(a), id(b)) in seen:
        return True
    seen.add((id(a), id(b)))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(v, b[k], seen) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y, seen) for x, y in zip(a, b))
    return a == b or (a != a and b != b)


def _at(data: object, path: list[str]) -> object:
    for key in path:
        data = data[key]  # type: ignore[index]
    return data


def _change(text: str, change: dict) -> str:
    """One change. A mapping set over a mapping changes only what differs."""
    op, path = change["op"], change["path"]
    before = load_yaml(text)
    after = _apply(before, change)
    if op == "set" and change["value"] and isinstance(change["value"], dict):
        try:
            old = _at(before, path)
        except KeyError, TypeError:
            old = None
        if isinstance(old, dict) and all(isinstance(k, str) for k in old):
            new = change["value"]
            for k in [k for k in old if k not in new]:
                text = _change(text, {"op": "remove", "path": [*path, k]})
            for k, v in new.items():
                text = _change(text, {"op": "set", "path": [*path, k], "value": v})
            return text
    if _same(before, after, set()) and op != "move":
        return text
    out = _splice(text, change, before, after)
    result = load_yaml(out)
    if not _same(result, after, set()) or (
        op == "move" and list(_at(result, path[:-1])) != list(_at(after, path[:-1]))  # type: ignore[call-overload]
    ):
        raise SchemaError(f"{_HAND}: '{'.'.join(path)}' cannot be changed safely")
    return out


# Where things are in the text


def _children(node: yaml.Node) -> list[yaml.Node]:
    if isinstance(node, yaml.MappingNode):
        return [n for pair in node.value for n in pair]
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _survey(root: yaml.Node) -> tuple[set[int], int]:
    """The nodes used more than once (aliases), and the file's indentation step."""
    seen: set[int] = set()
    shared: set[int] = set()
    step = 0
    todo = [root]
    while todo:
        node = todo.pop()
        if id(node) in seen:
            shared.add(id(node))
            continue
        seen.add(id(node))
        if isinstance(node, yaml.MappingNode):
            keys = [(k.tag, str(k.value)) for k, _ in node.value]
            if len(set(keys)) != len(keys):
                line = node.start_mark.line + 1
                raise SchemaError(f"a name is used twice in the block at line {line}")
            for k, v in node.value:
                inner = isinstance(v, yaml.MappingNode) and not v.flow_style
                if inner and v.value and not node.flow_style:
                    col = v.value[0][0].start_mark.column - k.start_mark.column
                    # the outermost, first mapping decides
                    step = step or col
        todo.extend(reversed(_children(node)))
    return shared, step or 2


def _end(text: str, node: yaml.Node) -> int:
    """Where the node's own text ends. PyYAML puts the end of a block collection
    after the comments and blank lines that follow it."""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style and node.value:
        last = node.value[-1]
        if isinstance(node, yaml.MappingNode):
            return _pair_end(text, *last)
        return _end(text, last)
    start, end = node.start_mark.index, node.end_mark.index
    return start + len(text[start:end].rstrip())


def _pair_end(text: str, key: yaml.Node, value: yaml.Node) -> int:
    if value.start_mark.index == value.end_mark.index:  # nothing after the colon
        return text.index(":", key.end_mark.index) + 1
    return _end(text, value)


def _bol(text: str, i: int) -> int:
    return text.rfind("\n", 0, i) + 1


def _eol(text: str, i: int) -> int:
    """The start of the next line."""
    j = text.find("\n", i)
    return len(text) if j < 0 else j + 1


def _lines(text: str, start: int, end: int, col: int) -> tuple[int, int]:
    """The whole lines of an entry: the comments directly above it at its
    indentation, and deeper indented comments directly below it."""
    head = _bol(text, start)
    while head:
        above = _bol(text, head - 1)
        line = text[above:head]
        if not line.lstrip().startswith("#") or len(line) - len(line.lstrip()) != col:
            break
        head = above
    tail = pos = _eol(text, end - 1)
    while pos < len(text):
        line = text[pos : _eol(text, pos)]
        pos = _eol(text, pos)
        if line.strip():
            if not line.lstrip().startswith("#") or (
                len(line) - len(line.lstrip()) <= col
            ):
                break
            tail = pos
    return head, tail


def _entry(text: str, key: yaml.Node, value: yaml.Node) -> tuple[int, int]:
    mark = key.start_mark
    return _lines(text, mark.index, _pair_end(text, key, value), mark.column)


def _commented(text: str, node: yaml.Node) -> bool:
    """Whether a flow collection has comments between its parts."""
    pos, todo, rest = node.start_mark.index, [node], []
    while todo:
        n = todo.pop()
        if isinstance(n, yaml.ScalarNode):
            rest.append(text[pos : n.start_mark.index])
            pos = max(pos, n.end_mark.index)
        todo.extend(reversed(_children(n)))
    rest.append(text[pos : node.end_mark.index])
    return "#" in "".join(rest)


# Writing values


def _scalar(value: object, *, flow: bool, style: str | None = None) -> str:
    """One value as YAML; style is the quoting it had or should prefer."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        r = repr(value)  # YAML reads 1e+20 as text
        return r.replace("e", ".0e") if "e" in r and "." not in r else r
    assert isinstance(value, str)
    if value.isprintable():
        if style == "'":
            return "'" + value.replace("'", "''") + "'"
        if style != '"':
            probe = f"[{value}, 0]" if flow else f"k: {value}"
            try:
                if yaml.safe_load(probe) == ([value, 0] if flow else {"k": value}):
                    return value
            except Exception:  # e.g. ValueError for a date like 2027-13-45
                pass
    quoted = json.dumps(value, ensure_ascii=False)
    return "".join(
        c if c.isprintable() else f"\\u{ord(c):04x}" if c <= "\uffff" else c
        for c in quoted
    )


def _flow(value: object) -> str:
    if isinstance(value, dict):
        pairs = ", ".join(
            f"{_scalar(k, flow=True)}: {_value(v)}" for k, v in value.items()
        )
        return f"{{ {pairs} }}" if pairs else "{}"
    if isinstance(value, list):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    return _scalar(value, flow=True)


def _value(value: object) -> str:
    """The value of a name: text with spaces is quoted, as in 'IP Address'."""
    if isinstance(value, str) and " " in value:
        return _scalar(value, flow=True, style='"')
    return _flow(value)


def _nested(value: object) -> bool:
    """Whether a value is written as an indented block."""
    if isinstance(value, dict):
        return any(
            isinstance(v, dict) or (isinstance(v, list) and _nested(v))
            for v in value.values()
        )
    return isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value)


def _block(key: str, value: object, col: int, step: int) -> str:
    head = " " * col + _scalar(key, flow=False) + ":"
    if _nested(value):
        return head + "\n" + _body(value, col + step, step)
    return f"{head} {_value(value)}\n"


def _body(value: object, col: int, step: int) -> str:
    if isinstance(value, dict):
        return "".join(_block(k, v, col, step) for k, v in value.items())
    assert isinstance(value, list)
    return "".join(_item(v, col, step) for v in value)


def _item(value: object, col: int, step: int) -> str:
    if isinstance(value, dict) and value:
        return " " * col + "- " + _body(value, col + 2, step)[col + 2 :]
    return " " * col + f"- {_flow(value)}\n"


# The edits


def _splice(text: str, change: dict, before: object, after: object) -> str:
    op, path = change["op"], change["path"]
    root = yaml.compose(text)
    if root is None:  # only comments
        gap = "\n" if text and not text.endswith("\n") else ""
        return text + gap + _body(after, 0, 2)
    shared, step = _survey(root)
    node, parent = root, None
    for depth, name in enumerate(path):
        assert isinstance(node, yaml.MappingNode)
        if id(node) in shared or any(
            k.tag.endswith(":merge") for k, _ in node.value
        ):  # changing it would change other places too
            raise SchemaError(f"{_HAND}: it uses anchors, aliases or '<<'")
        found = [
            i
            for i, (k, _) in enumerate(node.value)
            if k.tag == "tag:yaml.org,2002:str" and k.value == name
        ]
        if not found:
            value = _at(after, path[: depth + 1])
            return _insert(text, node, parent, name, value, step)
        key, child = node.value[found[0]]
        if depth == len(path) - 1:
            break
        if not isinstance(child, yaml.MappingNode):
            break  # null or the short form: write the whole mapping here
        node, parent = child, (key, child)
    if _survey(child)[0] | ({id(child)} & shared):
        raise SchemaError(f"{_HAND}: it uses anchors or aliases")
    if op == "remove":
        return _remove(text, node, parent, found[0])
    if op == "move":
        return _move(text, node, found[0], change["by"])
    here = path[: depth + 1]
    old = _at(before, here)
    return _replace(text, node, key, child, old, _at(after, here), step)


def _editable_flow(text: str, node: yaml.Node) -> None:
    if _commented(text, node):
        raise SchemaError(f"{_HAND}: there are comments inside {{ }}")


def _insert(
    text: str,
    node: yaml.MappingNode,
    parent: tuple[yaml.Node, yaml.Node] | None,
    name: str,
    value: object,
    step: int,
) -> str:
    start, end = node.start_mark.index, node.end_mark.index
    if node.flow_style:
        _editable_flow(text, node)
        pair = f"{_scalar(name, flow=True)}: {_value(value)}"
        if not node.value:  # an empty {} opens up into a block
            if parent is None:
                return (
                    text[:start]
                    + _block(name, value, 0, step).rstrip("\n")
                    + (text[end:])
                )
            key = parent[0]
            if _bol(text, start) != _bol(text, key.start_mark.index):
                return text[:start] + f"{{ {pair} }}" + text[end:]
            if text[_bol(text, key.start_mark.index) : key.start_mark.index].strip():
                return text[:start] + f"{{ {pair} }}" + text[end:]
            rest = text[end : _eol(text, end)].rstrip("\n")
            return (
                text[:start].rstrip(" ")
                + rest
                + "\n"
                + _block(name, value, key.start_mark.column + step, step)
                + text[_eol(text, end) :]
            )
        first, (last_key, last) = node.value[0][0], node.value[-1]
        at = _pair_end(text, last_key, last)
        comma = re.compile(r"\s*,").match(text, at)
        if "\n" in text[start : first.start_mark.index]:
            pair = "\n" + " " * last_key.start_mark.column + pair
        else:
            pair = " " + pair
        if comma:
            return text[: comma.end()] + pair + "," + text[comma.end() :]
        return text[:at] + "," + pair + text[at:]
    col = node.value[0][0].start_mark.column
    entries = [_entry(text, *p) for p in node.value]
    head, tail = entries[-1]
    new = _block(name, value, col, step)
    if len(entries) > 1 and head and not text[_bol(text, head - 1) : head].strip():
        new = "\n" + new  # the siblings are separated by blank lines
    if not text[:tail].endswith("\n"):
        new = "\n" + new[:-1]
    return text[:tail] + new + text[tail:]


def _remove(
    text: str,
    node: yaml.MappingNode,
    parent: tuple[yaml.Node, yaml.Node] | None,
    i: int,
) -> str:
    pairs = node.value
    if node.flow_style:
        _editable_flow(text, node)
        if len(pairs) == 1:
            return text[: node.start_mark.index] + "{}" + text[node.end_mark.index :]
        if i < len(pairs) - 1:
            a, b = pairs[i][0].start_mark.index, pairs[i + 1][0].start_mark.index
        else:
            a, b = _pair_end(text, *pairs[i - 1]), _pair_end(text, *pairs[i])
        return text[:a] + text[b:]
    head, tail = _entry(text, *pairs[i])
    before, after = text[:head], text[tail:]
    if len(pairs) == 1:
        if parent is None:
            return before + "{}\n" + after
        colon = text.index(":", parent[0].end_mark.index) + 1
        return text[:colon] + " {}" + text[colon:head].rstrip() + "\n" + after
    # One blank line too many where the entry was.
    blank_above = before.endswith("\n\n")
    if not after:
        before = before.rstrip("\n") + "\n" if blank_above else before
    elif blank_above or i == 0:
        after = re.sub(r"\A(?:[ \t]*\n)+", "", after)
    return before + after


def _move(text: str, node: yaml.MappingNode, i: int, by: int) -> str:
    j = i + by
    if not 0 <= j < len(node.value):
        return text
    first, second = node.value[min(i, j)], node.value[max(i, j)]
    if node.flow_style:
        _editable_flow(text, node)
        a, b = first[0].start_mark.index, _pair_end(text, *first)
        c, d = second[0].start_mark.index, _pair_end(text, *second)
    else:
        a, b = _entry(text, *first)
        c, d = _entry(text, *second)
    one, two = text[a:b], text[c:d]
    if not node.flow_style and not two.endswith("\n"):
        one, two = one.removesuffix("\n"), two + "\n"
    return text[:a] + two + text[b:c] + one + text[d:]


def _replace(
    text: str,
    node: yaml.MappingNode,
    key: yaml.Node,
    old_node: yaml.Node,
    old: object,
    value: object,
    step: int,
) -> str:
    start, end = old_node.start_mark.index, _pair_end(text, key, old_node)
    if isinstance(old_node, yaml.SequenceNode) and isinstance(value, list):
        assert isinstance(old, list)
        if old_node.flow_style:
            return text[:start] + _flow_list(text, old_node, old, value) + text[end:]
        if value and old:
            return _block_list(text, old_node, old, value, step)
    block = _nested(value) and not node.flow_style
    colon = text.index(":", key.end_mark.index) + 1
    comment = ""
    if (
        isinstance(old_node, yaml.CollectionNode) and not old_node.flow_style
    ):  # the value is below the name
        header = text[colon : _eol(text, colon)]
        if header.lstrip().startswith("#"):
            comment = header.rstrip("\n")
        start = colon
    elif start == old_node.end_mark.index:  # no value yet
        start = end = colon
    elif isinstance(old_node, yaml.ScalarNode) and old_node.style in ("|", ">"):
        match = re.match(r"\S*([ \t]+#.*)", text[start:])
        comment = match[1] if match else ""
    if block:
        rest = comment + text[end : _eol(text, end)].rstrip("\n")
        body = _body(value, key.start_mark.column + step, step)
        return text[:start].rstrip(" ") + rest + "\n" + body + text[_eol(text, end) :]
    if isinstance(value, str) and isinstance(old_node, yaml.ScalarNode):
        plain = old_node.style is None and old is not None
        style = old_node.style or (None if plain or " " not in value else '"')
        new = _scalar(value, flow=bool(node.flow_style), style=style)
    else:
        new = _value(value)
    if start == colon:
        new = " " + new
    return text[:start] + new + comment + text[end:]


def _flow_list(
    text: str, node: yaml.SequenceNode, old: list, value: list[object]
) -> str:
    _editable_flow(text, node)
    start, end = node.start_mark.index, node.end_mark.index
    spare = list(range(len(old)))
    items = []
    for v in value:
        i = next((i for i in spare if _same(old[i], v, set())), None)
        if i is None:
            items.append(_flow(v))
        else:
            spare.remove(i)
            item = node.value[i]
            items.append(text[item.start_mark.index : _end(text, item)])
    source = text[start:end]
    if "\n" not in source or not node.value or not items:
        return "[" + ", ".join(items) + "]"
    # One item per line stays one item per line.
    opening = text[start : node.value[0].start_mark.index]
    closing = text[_end(text, node.value[-1]) : end]
    indent = " " * node.value[0].start_mark.column
    sep = ",\n" + indent if "\n" in opening else ", "
    return opening + sep.join(items) + closing


def _block_list(
    text: str,
    node: yaml.SequenceNode,
    old: list,
    value: list[object],
    step: int,
) -> str:
    """Keep the lines of the items that stay, with their comments."""
    col = node.start_mark.column
    spans = []
    for item in node.value:
        dash = text.rfind("-", 0, item.start_mark.index)
        col = dash - _bol(text, dash)
        spans.append(_lines(text, dash, _end(text, item), col))
    first, last = spans[0][0], spans[-1][1]
    blocks = [text[a:b].removesuffix("\n") + "\n" for a, b in spans]
    gaps = [""] + [text[spans[i - 1][1] : spans[i][0]] for i in range(1, len(spans))]
    spare = list(range(len(old)))
    matches: list[int | None] = []
    for v in value:
        i = next((i for i in spare if _same(old[i], v, set())), None)
        if i is not None:
            spare.remove(i)
        matches.append(i)
    out = []
    for n, (v, i) in enumerate(zip(value, matches)):
        gap = gaps[n] if n < len(gaps) else gaps[-1] if "#" not in gaps[-1] else ""
        if i is not None:
            out.append(gap + blocks[i])
            continue
        new = _item(v, col, step)
        if n in spare:  # an item changed in place keeps the comment above it
            spare.remove(n)
            head = spans[n][0]
            new = text[head : _bol(text, node.value[n].start_mark.index)] + new
        out.append(gap + new)
    out += [g for g in gaps[len(value) :] if "#" in g]
    result = "".join(out)
    if not text[:last].endswith("\n"):
        result = result.removesuffix("\n")
    return text[:first] + result + text[last:]

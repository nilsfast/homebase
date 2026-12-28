"""The forms edit schema.yaml in place: only what was asked for may change."""

import difflib
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from homebase.core.schema import SchemaError
from homebase.core.schema_edit import apply_changes

ROOT = Path(__file__).parent.parent
REAL = (ROOT / "schema.yaml").read_text()
DEMO = (ROOT / "demo/schema.yaml").read_text()
FILES = {"real": REAL, "demo": DEMO}
FIELD = {"type": "string", "label": "New One"}
TYPE: dict[str, Any] = {
    "label": "Router",
    "sections": {"a": {"label": "A", "fields": {"x": FIELD}}},
}


def change(op: str, path: str, value: object = None, by: int = 0) -> dict:
    out: dict = {"op": op, "path": path.split(".")}
    if op in ("add", "set"):
        out["value"] = value
    if by:
        out["by"] = by
    return out


def edit(text: str, *changes: dict) -> str:
    return apply_changes(text, list(changes))


def diff(a: str, b: str) -> tuple[list[str], list[str]]:
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), n=0))[2:]
    return (
        [x[1:] for x in lines if x.startswith("-")],
        [x[1:] for x in lines if x.startswith("+")],
    )


def comments(text: str) -> Counter:
    """Each comment block with the line it stands above."""
    found: Counter = Counter()
    block: list[str] = []
    for line in [*text.splitlines(), "end"]:
        s = line.strip()
        if s.startswith("#"):
            block.append(s)
        elif block:
            found[(tuple(block), s)] += 1
            block = []
    return found


def test_label_touches_one_line():
    for text, path in (
        (REAL, "entities.host.sections.network_information.fields.ip.label"),
        (REAL, "entities.backup.label"),
        (DEMO, "entities.service.sections.access.fields.url.label"),
        (DEMO, "tags.danger.label"),
    ):
        removed, added = diff(text, edit(text, change("set", path, "Other Name")))
        assert len(removed) == len(added) == 1 and "Other Name" in added[0]


@pytest.mark.parametrize(
    ("name", "path", "value", "added"),
    [
        (
            "real",
            "entities.host.sections.network_information.fields.mac",
            FIELD,
            ['                    mac: { type: string, label: "New One" }'],
        ),
        (
            "real",
            "entities.service.sections.hosting_information.fields.host.many",
            True,
            ["                            many: true,"],
        ),
        (
            "demo",
            "tags.danger.color",
            "red",
            ["    danger: { label: Dangerous, color: red }"],
        ),
        (
            "real",
            "entities.capability.sections.a",
            TYPE["sections"]["a"],
            [
                "        sections:",
                "            a:",
                "                label: A",
                "                fields:",
                '                    x: { type: string, label: "New One" }',
            ],
        ),
        (
            "demo",
            "entities.router",
            TYPE,
            [
                "    router:",
                "        label: Router",
                "        sections:",
                "            a:",
                "                label: A",
                "                fields:",
                '                    x: { type: string, label: "New One" }',
                "",
            ],
        ),
    ],
)
def test_add(name, path, value, added):
    text = FILES[name]
    out = edit(text, change("add", path, value))
    removed, new = diff(text, out)
    # only a one-line {} has to be rewritten to take another name
    assert removed == [
        x for x in ["    danger: { label: Dangerous }"] if "color" in path
    ]
    assert sorted(new) == sorted(added)
    assert not comments(text) - comments(out)


def block_of(text: str, path: list[str]) -> set[int]:
    """The line numbers of an entry and its comments, found by indentation."""
    node = yaml.compose(text)
    assert node is not None
    for name in path:
        key, node = next((k, v) for k, v in node.value if k.value == name)
    lines = text.splitlines()
    first, col = key.start_mark.line, key.start_mark.column
    last = first + 1
    while last < len(lines):
        s = lines[last].strip()
        indent = len(lines[last]) - len(lines[last].lstrip())
        if s and indent <= col:
            break
        last += 1
    while first and lines[first - 1].startswith(" " * col + "#"):
        first -= 1
    return set(range(first, last))


@pytest.mark.parametrize("name", ["real", "demo"])
@pytest.mark.parametrize("position", [0, 1, -1])
@pytest.mark.parametrize("level", ["field", "type"])
def test_remove(name, position, level):
    text = FILES[name]
    data = yaml.safe_load(text)
    if level == "type":
        path = ["entities", list(data["entities"])[position]]
    else:
        section = {"real": "host.sections.network_information", "demo": "host"}[name]
        if name == "demo":
            section = "host.sections.hardware"
        fields = data["entities"]["host"]["sections"][section.split(".")[-1]]["fields"]
        path = ["entities", *section.split("."), "fields", list(fields)[position]]
    out = edit(text, {"op": "remove", "path": path})
    lines = text.splitlines()
    gone = block_of(text, path)
    kept = [x for i, x in enumerate(lines) if i not in gone and x.strip()]
    assert [x for x in out.splitlines() if x.strip()] == kept
    assert "\n\n\n" not in out and out.endswith("\n") and not out.endswith("\n\n")


@pytest.mark.parametrize("name", ["real", "demo"])
@pytest.mark.parametrize(("key", "by"), [("host", -1), ("host", 1), ("backup", -1)])
def test_move(name, key, by):
    text = FILES[name]
    order = list(yaml.safe_load(text)["entities"])
    i = order.index(key)
    out = edit(text, change("move", f"entities.{key}", by=by))
    if not 0 <= i + by < len(order):
        assert out == text
        return
    order[i], order[i + by] = order[i + by], order[i]
    assert list(yaml.safe_load(out)["entities"]) == order
    assert Counter(out.splitlines()) == Counter(text.splitlines())
    assert comments(out).keys() >= {c for c in comments(text) if "#" in c[0][0]}
    back = edit(out, change("move", f"entities.{key}", by=-by))
    assert back == text


def test_lists():
    path = "entities.service.enabled_sections"
    new = ["handover", "lifecycle_status", "review", "outage"]
    out = edit(REAL, change("set", path, new))
    assert diff(REAL, out)[1][-1] == "            - outage"
    lines = out.splitlines()
    for item in new[:3]:  # the comment moved with its item
        i = lines.index(f"            - {item}")
        assert lines[i - 1] == REAL.splitlines()[REAL.splitlines().index(lines[i]) - 1]
    assert "Dependencies will include" not in out

    flow = "entities.capability.list_columns"
    out = edit(REAL, change("set", flow, ["name", "on", "a, b"]))
    assert diff(REAL, out)[1] == ['        list_columns: [name, "on", "a, b"]']

    one = {**yaml.safe_load(REAL)["checks"]["coverage"][0], "label": "Saved"}
    out = edit(REAL, change("set", "checks.coverage", [one, {"label": "More"}]))
    assert diff(REAL, out) == (
        ["        - label: Backups"],
        ["        - label: Saved", "        - label: More"],
    )
    assert not comments(REAL) - comments(out.replace("label: Saved", "label: Backups"))


@pytest.mark.parametrize(
    "word",
    ["on", "yes", "No", "null", "~", "", " x", "x ", "1.0", "012", "0x1f", "1_000"]
    + ["2027-01-01", "2027-13-45", "a: b", "a:", "# x", "a #b", "*a", "&a", "!a"]
    + ["- a", "? a", "a, b", "[x]", "{x}", "a\nb\n", "a\tb", "\x00", "\x85", "\u2028"]
    + ["\ufeff", 'say "hi"', "it's", "back\\slash", "Über €", "😀", "%x", "@x", "`x"]
    + ["<<", "=", "x" * 400],
)
def test_words_stay_text(word):
    for text, path in (
        ("a:\n    b: c\n", "a.b"),
        ("a: { b: c }\n", "a.b"),
        ("a:\n    b: 'c'\n", "a.b"),
        ("a: [c]\n", "a"),
    ):
        value = [word, "z"] if path == "a" else word
        out = edit(text, change("set", path, value))
        assert yaml.safe_load(out)["a"] == (value if path == "a" else {"b": word})
    out = edit("a: 1\n", {"op": "add", "path": [word or "k"], "value": 2})
    assert yaml.safe_load(out)[word or "k"] == 2


@pytest.mark.parametrize(
    "value", [True, False, None, 0, -3, 1.5, 1e20, 1e-20, {}, [], [[1], {"a": None}]]
)
def test_other_values(value):
    out = edit("a:\n    b: c # why\n    d: 1\n", change("set", "a.b", value))
    assert yaml.safe_load(out) == {"a": {"b": value, "d": 1}}
    assert "# why" in out


@pytest.mark.parametrize(
    ("text", "changes", "expected"),
    [
        # short form and null parent
        (
            "f:\n  c: string # x\n",
            [change("set", "f.c.label", "C")],
            "f:\n  c: { type: string, label: C } # x\n",
        ),
        (
            "b:\nz: 1\n",
            [change("set", "b.label", "B")],
            "b: { label: B }\nz: 1\n",
        ),
        # the last entry goes, and comes back
        (
            "a:\n    b: 1\nz: 1\n",
            [change("remove", "a.b")],
            "a: {}\nz: 1\n",
        ),
        (
            "a: {} # k\nz: 1\n",
            [change("add", "a.b", 1)],
            "a: # k\n  b: 1\nz: 1\n",
        ),
        ("a: { b: 1, c: 2 }\n", [change("remove", "a.c")], "a: { b: 1 }\n"),
        ("a: {b: 1, c: 2}\n", [change("remove", "a.b")], "a: {c: 2}\n"),
        ("a: {b: 1}\n", [change("remove", "a.b")], "a: {}\n"),
        ("a: { b: 1, c: 2 }\n", [change("move", "a.c", by=-1)], "a: { c: 2, b: 1 }\n"),
        # no newline at the end
        ("a: 1\nb: 2", [change("move", "b", by=-1)], "b: 2\na: 1"),
        ("a: 1\nb: 2", [change("add", "c", 3)], "a: 1\nb: 2\nc: 3"),
        ("a: 1\nb: 2", [change("remove", "b")], "a: 1\n"),
        # quoted names, block scalars, CRLF, only comments
        (
            "'a b': |  # n\n  one\n\nc: 1\n",
            [change("set", "a b", "two")],
            "'a b': two  # n\n\nc: 1\n",
        ),
        (
            "a: >\n  one\nc: 1\n",
            [change("move", "c", by=-1)],
            "c: 1\na: >\n  one\n",
        ),
        ("a: 1\r\nb: 2\r\n", [change("set", "b", 3)], "a: 1\r\nb: 3\r\n"),
        ("# hi\n", [change("set", "a.b", 1)], "# hi\na: { b: 1 }\n"),
        # a comment apart from its neighbour belongs to nobody
        (
            "a:\n  # alone\n\n  # mine\n  b: 1\n    # under b\n  # next\n  c: 2\n",
            [change("remove", "a.b")],
            "a:\n  # alone\n\n  # next\n  c: 2\n",
        ),
        # a mapping set over a mapping keeps what did not change
        (
            "a:\n  b: 1 # k\n  c: 2\n",
            [change("set", "a", {"b": 1, "d": 3})],
            "a:\n  b: 1 # k\n  d: 3\n",
        ),
        # an emptied block leaves no hole
        (
            "a:\n  # c\n\n  b: 1\n\nz: 1\n",
            [change("remove", "a.b")],
            "a: {}\n  # c\n\nz: 1\n",
        ),
    ],
)
def test_shapes(text, changes, expected):
    assert edit(text, *changes) == expected


@pytest.mark.parametrize(
    ("text", "changes"),
    [
        ("a: 1\n", [change("add", "a", 2)]),
        ("a: 1\n", [change("remove", "b")]),
        ("a: 1\n", [change("move", "b.c", by=1)]),
        ("a: hello\n", [change("set", "a.b", 2)]),
        ("a: [1]\n", [change("set", "a.b", 2)]),
        ("- 1\n", [change("set", "a", 2)]),
        ("a: 1\na: 2\n", [change("set", "a", 3)]),
        ("a: &x {b: 1}\nc: *x\n", [change("set", "a.b", 2)]),
        ("a: &x {b: 1}\nc: *x\n", [change("set", "c.b", 2)]),
        ("a: &x {b: 1}\nc:\n  <<: *x\n", [change("set", "c.b", 2)]),
        ("a: &x [*x]\n", [change("set", "a", [1])]),
        ("a: { b: 1, # k\n  c: 2 }\n", [change("remove", "a.b")]),
        ("a: [unclosed\n", [change("set", "a", 1)]),
        ("a: 2027-13-45\n", [change("set", "b", 1)]),
        ("a: " + "[" * 3000 + "]" * 3000, [change("set", "b", 1)]),
    ],
)
def test_refused(text, changes):
    with pytest.raises(SchemaError):
        edit(text, *changes)


DEEP: list = []
for _ in range(50):
    DEEP = [DEEP]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "x",
        [None],
        [{}],
        [{"op": "drop", "path": ["a"]}],
        [{"op": [], "path": ["a"]}],
        [{"op": "set", "path": "a", "value": 1}],
        [{"op": "set", "path": [], "value": 1}],
        [{"op": "set", "path": [1], "value": 1}],
        [{"op": "set", "path": ["a"] * 99, "value": 1}],
        [{"op": "set", "path": ["a"]}],
        [{"op": "move", "path": ["a"]}],
        [{"op": "move", "path": ["a"], "by": True}],
        [{"op": "set", "path": ["a"], "value": float("nan")}],
        [{"op": "set", "path": ["a"], "value": {1: 2}}],
        [{"op": "set", "path": ["a"], "value": object()}],
        [{"op": "set", "path": ["a"], "value": "\ud800"}],
        [{"op": "set", "path": ["a"], "value": 10**5000}],
        [{"op": "set", "path": ["a"], "value": DEEP}],
        [{"op": "remove", "path": ["a"]}] * 500,
    ],
)
@pytest.mark.parametrize("is_json", [False, True])
def test_malformed(bad, is_json):
    with pytest.raises(SchemaError):
        apply_changes('{"a": 1}', bad, is_json=is_json)


def test_json():
    text = '{"a": {"b": "string", "c": 1}, "d": null}\n'
    out = apply_changes(
        text,
        [
            change("set", "a.b.label", "Ü"),
            change("move", "a.c", by=-1),
            change("set", "d.e", [1]),
            change("remove", "a.c"),
        ],
        is_json=True,
    )
    expected = {"a": {"b": {"type": "string", "label": "Ü"}}, "d": {"e": [1]}}
    assert out == json.dumps(expected, indent=2, ensure_ascii=False) + "\n"


def mappings(data: dict, path: tuple = ()):
    yield path, data
    for key, value in data.items():
        if isinstance(value, dict):
            yield from mappings(value, (*path, key))


VALUES = [
    "x",
    "two words",
    "on",
    "a, b",
    3,
    True,
    None,
    ["p", "q"],
    [],
    {},
    FIELD,
    TYPE,
]


def random_change(rng: random.Random, data: dict) -> dict:
    path, node = rng.choice(list(mappings(data)))
    op = rng.choice(["add", "set", "remove", "move"])
    if op == "add" or not node:
        return {
            "op": "add",
            "path": [*path, f"new{rng.randrange(10**6)}"],
            "value": rng.choice(VALUES),
        }
    out: dict = {"op": op, "path": [*path, rng.choice(list(node))]}
    if op == "set":
        out["value"] = rng.choice(VALUES)
    if op == "move":
        out["by"] = rng.choice([-1, 1])
    return out


def node_of(text: str, path: list[str]) -> yaml.MappingNode:
    node = yaml.compose(text)
    for name in path:
        node = next(v for k, v in node.value if k.value == name)  # type: ignore[union-attr]
    return node  # type: ignore[return-value]


def touched(text: str, c: dict) -> set[int]:
    """The lines a change may rewrite; all others have to survive."""
    node = yaml.compose(text)
    path: list[str] = []
    for name in c["path"]:
        found = [v for k, v in node.value if k.value == name]  # type: ignore[union-attr]
        if not found or node.flow_style:  # type: ignore[union-attr]
            break
        path.append(name)
        node = found[0]
        if not isinstance(node, yaml.MappingNode):
            break
    if c["op"] == "move":  # lines only change places, except inside { }
        inline = len(path) < len(c["path"]) and node.flow_style
        return block_of(text, path) if inline else set()
    if not path:
        return set()
    lines = block_of(text, path)
    parent = node_of(text, path[:-1])
    if c["op"] == "remove" and len(parent.value) == 1:
        lines |= {parent.start_mark.line - 1}  # its line gets the {}
        lines |= block_of(text, path[:-1]) if parent.flow_style else set()
    # A name added to a mapping may only rewrite the mapping's own line.
    adds = len(path) < len(c["path"]) and isinstance(node, yaml.MappingNode)
    if adds and not node.flow_style:
        return set()
    return lines


@pytest.mark.parametrize("name", ["real", "demo"])
def test_random(name):
    rng = random.Random(7)
    refused: Counter = Counter()
    total = 0
    for _ in range(8):  # range(100) takes 45 s; use it after changing the module
        text = FILES[name]
        for _ in range(rng.randrange(1, 6)):
            data = yaml.safe_load(text)
            c = random_change(rng, data)
            total += 1
            try:
                out = edit(text, c)
            except SchemaError as e:
                refused[str(e).split(":")[0]] += 1
                continue
            expected = json.loads(apply_changes(json.dumps(data), [c], is_json=True))
            result = yaml.safe_load(out)
            assert result == expected, c
            if c["op"] == "move":
                for path, node in mappings(result):
                    wanted = expected
                    for key in path:
                        wanted = wanted[key]
                    assert list(node) == list(wanted), c
            gone = touched(text, c)
            keep = Counter(
                x
                for i, x in enumerate(text.splitlines())
                if i not in gone and x.strip()
            )
            assert not keep - Counter(out.splitlines()), (c, text, out)
            text = out
    print(f"{name}: {total} changes, refused: {dict(refused)}")
    assert sum(refused.values()) < total / 50

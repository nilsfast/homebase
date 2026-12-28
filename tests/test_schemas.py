"""Schemas are the user's own: unlike schema.yaml must work, or fail clearly."""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

from homebase.core.schema import Schema, SchemaError
from tests.conftest import log_in

ODD = """
entities:
  geräte-x:
    fields:
      get: string
      items: {type: string, required: true, default: none yet}
      when: {type: date, default: 2027-01-01}
      flag: {type: boolean, display: chips, default: true}
      extra: json
      parent: {type: relation, target: geräte-x}
      uses: {type: relation, target: "*", many: true}
  new:
    display_field: size
    fields:
      size: number
      a: {type: relation, target: geräte-x}
      b: {type: relation, target: geräte-x}
"""


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "at least one entity"),
        ("entities: [a", "is broken"),
        ("entities: {a: }", "no fields"),
        ("entities: {document: {fields: {x: string}}}", "rename it"),
        ("entities: {_meta: {fields: {x: string}}}", "rename it"),
        ("entities: {a b: {fields: {x: string}}}", "rename it"),
        ("entities: {a: {fields: {q: string}}}", "rename the field"),
        ("entities: {a: {fields: {x: text}}}", "unknown type"),
        ("entities: {a: {fields: {x: {type: enum, options: [yes]}}}}", "quotes"),
        ("entities: {a: {fields: {x: {type: number, default: two}}}}", "default"),
        ("entities: {a: {list_columns: [y], fields: {x: string}}}", "unknown field"),
        ("{tags: {name: }, entities: {a: {sections: {}}}}", "rename the tag"),
        (
            "{tags: {t: {options: [yes]}}, entities: {a: {sections: {}}}}",
            "tag 't': enum needs",
        ),
        ("entities: {a: {fields: {x: {type: enum, options: low}}}}", "as a list"),
        ("entities: {a: {fields: {x: {type: enum, options: {l: L}}}}}", "as a list"),
        ("entities: {a: {fields: {x: {type: list, item_type: enum}}}}", "options"),
        ("entities: {a: {fields: {x: {type: number, min: '1'}}}}", "without quotes"),
        ("entities: {a: {fields: {x: {type: number, max: .nan}}}}", "without quotes"),
        ("entities: {a: {fields: {x: {type: string, max_length: ten}}}}", "max_length"),
        (
            "entities: {a: {fields: {x: {type: list, item_type: number, min: low}}}}",
            "'min' must be a number",
        ),
        ("entities: {a: {fields: {x: {type: relation}}}}", "needs 'target'"),
        (
            "{checks: {review_days: .inf}, entities: {a: {fields: {x: string}}}}",
            "checks",
        ),
    ],
)
def test_bad_schema_says_what_to_change(tmp_path: Path, text: str, message: str):
    path = tmp_path / "schema.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SchemaError, match=message):
        Schema.from_file(path)


def test_cosmetic_mistakes_fall_back():
    schema = Schema.from_text("""
entities:
  a:
    label: [x]
    plural: 7
    icon: {}
    color_id: red
    list_columns: name
    fields:
      name: {type: string, label: 3, required: "no", max_length: ""}
      r: {type: relation, target: a, related_name: [x], default: nas}
      l: {type: list, item_type: [x]}
  b: {color_id: "3", junction: {left: gone, right: a}, fields: {name: string}}
""")
    a, b = schema.entities["a"], schema.entities["b"]
    assert (a.label, a.plural, a.icon, a.color_id) == ("A", "7", "box", 1)
    assert b.color_id == 3
    assert a.list_columns == ["name"]
    assert (a.fields["name"].label, a.fields["name"].required) == ("3", False)
    assert (a.fields["r"].related_name, a.fields["r"].default) == (None, None)
    assert schema.validate("a", {"l": ["x"]})["l"] == ["x"]


def test_title_column_is_always_listed():
    fields = {n: "boolean" for n in "abcde"} | {"z": "string"}
    schema = Schema({"entities": {"x": {"display_field": "z", "fields": fields}}})
    assert schema.entities["x"].list_columns == ["z", "a", "b", "c", "d"]


def test_every_page_works_with_an_unusual_schema(tmp_path: Path):
    path = tmp_path / "schema.yaml"
    path.write_text(ODD, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = os.environ | {
        "HOMEBASE_SCHEMA_PATH": str(path),
        "HOMEBASE_DB_PATH": str(tmp_path / "db.json"),
    }
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "homebase.server.api:app"]
        + ["--port", str(port), "--log-level", "warning"],
        env=env,
    )

    def call(url: str, body: dict | None = None, method: str | None = None) -> str:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            base + quote(url, safe="/?&=%"),
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.read().decode()

    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                log_in(base)
                break
            except urllib.error.URLError:
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)

        api = "/api/inventory/geräte-x"
        gone = json.loads(call(api, {}))["id"]
        link = f"homebase://geräte-x/{gone}"
        kept = json.loads(
            call(api, {"parent": gone, "uses": [link], "extra": {"k": [True, None]}})
        )["id"]
        stored = json.loads(call(f"{api}/{kept}"))
        assert (stored["items"], stored["when"]) == ("none yet", "2027-01-01")
        other = json.loads(call("/api/inventory/new", {"a": kept, "b": gone}))["id"]
        call(f"{api}/{gone}", method="DELETE")
        call("/api/handbook", {})
        call("/api/inventory/new", {})

        # The short form leaves defaults out, and creating still applies them
        short = call("/inventory/geräte-x/new")
        assert 'id="field-get"' in short and 'id="field-flag"' not in short
        assert stored["flag"] is True
        assert 'id="field-flag"' in call("/inventory/geräte-x/new?flag=false")
        queue = {"/", "/search?q=none", "/handbook", "/handbook/print"}
        for kind, number in (("geräte-x", kept), ("new", other)):
            record = f"/inventory/{kind}/{number}"
            queue |= {f"/inventory/{kind}", f"/inventory/{kind}/new", record}
            queue |= {f"{record}/edit", f"{record}/docs"}
            queue |= {f"/handbook/record/{kind}/{number}"}
        seen: set[str] = set()
        while queue:
            url = queue.pop()
            seen.add(url)
            page = call(url)  # raises for 404 and 500
            links = re.findall(r'(?:href|hx-get)="(/(?!static)[^"#]*)', page)
            queue |= set(links) - seen - {"/handbook.pdf"}  # not text
    finally:
        server.terminate()
        server.wait()


@pytest.mark.parametrize(
    "text",
    [
        "tags: [a]",
        "tags: {a: text}",
        "collector: docker",
        "collector: {docker: [a]}",
        "collector: {docker: {entity: a, fields: [x]}}",
        "checks: [a]",
        "checks: {coverage: [text]}",
        "globals: [a]",
        "meta: &m {again: *m}",
        "collector: {docker: {entity: [a]}}",
    ],
)
def test_malformed_parts_are_schema_errors(text: str):
    with pytest.raises(SchemaError):
        Schema.from_text(f"{text}\nentities: {{a: {{fields: {{x: string}}}}}}")


@pytest.mark.parametrize("sections", ["[a]", "text", "{s: text}", "{s: {fields: [a]}}"])
def test_malformed_sections_are_schema_errors(sections: str):
    with pytest.raises(SchemaError):
        Schema.from_text(f"entities: {{a: {{sections: {sections}}}}}")

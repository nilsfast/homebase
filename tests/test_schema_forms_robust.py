"""The schema can change while the server runs: every page must survive that."""

import copy
import hashlib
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
from urllib.parse import quote, urlencode

import pytest
from tests.conftest import log_in

H = "homebase://"


class App:
    """An own server on an own schema and database; remembers every 5xx."""

    def __init__(self, folder: Path, schema: dict):
        self.path = folder / "schema.yaml"
        self.path.write_text(json.dumps(schema), encoding="utf-8")
        self.log = folder / "server.log"
        self.failed: list[str] = []
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        env = os.environ | {
            "HOMEBASE_SCHEMA_PATH": str(self.path),
            "HOMEBASE_DB_PATH": str(folder / "db.json"),
        }
        with self.log.open("w") as log:
            self.server = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "homebase.server.api:app"]
                + ["--port", str(port), "--log-level", "warning"],
                env=env,
                stderr=log,
            )
        deadline = time.monotonic() + 10
        while True:
            try:
                log_in(self.base)
                return
            except urllib.error.URLError:
                assert self.server.poll() is None, self.log.read_text()
                assert time.monotonic() < deadline
                time.sleep(0.05)

    def close(self) -> None:
        self.server.terminate()
        self.server.wait()

    def call(
        self,
        url: str,
        body: dict | None = None,
        method: str | None = None,
        form: dict | None = None,
        htmx: bool = False,
    ) -> tuple[int, str]:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if form is not None:
            data, headers = urlencode(form).encode(), {}
        if htmx:  # the page as a fragment, as a link inside the app loads it
            headers["HX-Request"] = "true"
        request = urllib.request.Request(
            self.base + quote(url, safe="/?&=%:,+"),
            data=data,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            if error.code >= 500:
                self.failed.append(f"{error.code} {method or ''} {url}")
            return error.code, error.read().decode()

    def ok(self, url: str, body: dict | None = None, **kwargs) -> dict:
        status, text = self.call(url, body, **kwargs)
        assert status < 300, f"{status} {url}: {text}\n{self.log.read_text()[-3000:]}"
        return json.loads(text)

    def put_schema(self, schema: dict) -> None:
        version = hashlib.sha1(self.path.read_bytes()).hexdigest()[:12]
        body = {"text": json.dumps(schema), "version": version}
        self.ok("/api/settings/schema", body, method="PUT")

    def check(self) -> None:
        log = self.log.read_text()
        assert not self.failed, "\n".join(self.failed[:40]) + "\n" + log[-4000:]


# Every type a field can have
VARIANTS: dict[str, dict] = {
    "string": {"type": "string"},
    "markdown": {"type": "markdown"},
    "number": {"type": "number"},
    "boolean": {"type": "boolean"},
    "date": {"type": "date"},
    "datetime": {"type": "datetime"},
    "url": {"type": "url"},
    "email": {"type": "email"},
    "enum": {"type": "enum", "options": ["a", "b"]},
    "tags": {"type": "tags"},
    "json": {"type": "json"},
    "list": {"type": "list"},
    "numbers": {"type": "list", "item_type": "number"},
    "rel": {"type": "relation", "target": "host"},
    "rels": {"type": "relation", "target": "host", "many": True},
    "any": {"type": "relation", "target": "*"},
    "anys": {"type": "relation", "target": "*", "many": True},
}
COLLECTED = {"image": "string", "ports": "list", "state": "string"}
FIELDS = {f"f_{name}": raw for name, raw in VARIANTS.items()} | {
    name: VARIANTS[kind] for name, kind in COLLECTED.items()
}
SECTIONS = ["lifecycle_status", "dependencies", "handover", "outage", "review"]

SCHEMA: dict = {
    "tags": {"critical": {"label": "Critical"}},
    "entities": {
        "host": {
            "information": {"additional_fields": {"location": "string"}},
            "enabled_sections": ["lifecycle_status", "review"],
        },
        "thing": {
            "enabled_sections": SECTIONS,
            "sections": {
                "extra": {
                    "label": "Extra",
                    "fields": FIELDS | {"host": {"type": "relation", "target": "host"}},
                }
            },
            "list_columns": list(FIELDS),
        },
    },
    "collector": {
        "docker": {
            "entity": "thing",
            "host_field": "host",
            "fields": {n: n for n in ["name", *COLLECTED]},
        }
    },
    "checks": {
        "review_days": 30,
        "coverage": [
            {
                "label": "Backups",
                "entity": "host",
                "linked_by": "thing.f_rel",
                "where": {"location": "cellar"},
            }
        ],
    },
}

# One line per chart form and kind of block, then a table and a value of each field
LINES = [
    "{{table thing}}",
    "{{table thing show:" + ",".join(FIELDS) + " only:filled}}",
    "{{table thing f_enum=b f_boolean=true f_number=5 f_rel=1 f_tags=x}}",
    "{{chart thing}}",
    "{{chart thing as:number sum:f_number}}",
    "{{chart thing by:f_enum as:donut}}",
    "{{chart thing by:f_tags split:f_boolean}}",
    "{{chart thing by:f_date/month as:column avg:f_number}}",
    "{{chart thing by:f_datetime as:timeline}}",
    "{{chart thing as:lifecycle from:f_date to:f_datetime by:f_enum}}",
    "{{chart thing by:f_rel as:map}}",
    "{{chart thing by:f_anys as:map}}",
    "{{connections thing/1}}",
    *(f"{{{{chart thing by:{name}}}}}" for name in FIELDS),
    *(f"{{{{value thing/1 {name}}}}}" for name in FIELDS),
]


def fill(app: App) -> dict:
    """Records with every field filled, documents, a sync and a deleted record."""
    for name, place in (("nas", "cellar"), ("pi", "attic")):
        app.ok("/api/inventory/host", {"name": name, "location": place})
    values = {
        "f_string": "hello",
        "f_markdown": "**bold**\n\ntext",
        "f_number": 5,
        "f_boolean": True,
        "f_date": "2027-01-05",
        "f_datetime": "2027-01-05T10:00",
        "f_url": "https://example.org/a",
        "f_email": "a@example.org",
        "f_enum": "b",
        "f_tags": ["x", "y"],
        "f_json": {"k": [1, {"z": None}]},
        "f_list": ["one", "two"],
        "f_numbers": [1, 2.5],
        "f_rel": 1,
        "f_rels": [1, 2],
        "f_any": f"{H}host/1",
        "f_anys": [f"{H}host/1", f"{H}host/2"],
        "image": "nginx",
        "ports": ["80", "443"],
        "state": "running",
    }
    full = {"name": "full", "host": 1, "critical": True, "status": "deprecated"}
    full |= {"depends_on": [f"{H}host/1"], "purpose": "why", "if_off": "dark"}
    full |= {"renewal_date": "2027-01-01", "retirement_date": "2027-01-02"}
    app.ok("/api/inventory/thing", full | values)
    app.ok("/api/inventory/thing", {"name": "other", "successor": 1} | values)
    gone = app.ok("/api/inventory/thing", {"name": "gone"} | values)["id"]
    app.ok(f"/api/inventory/thing/{gone}", method="DELETE")
    sync(app)
    app.ok("/api/note", {"text": "a note", "record": "thing/1"})
    handbook = app.ok("/api/handbook", {})["id"]
    content = f"About <{H}thing/1>\n\n" + "\n\n".join(LINES)
    app.ok(f"/api/document/{handbook}", {"markdown": content}, method="PUT")
    # The start page takes no connections and no line that cannot work today.
    refused = ("connections", "by:f_markdown}", "by:f_json}")
    graphics = [line for line in LINES if not any(part in line for part in refused)]
    app.ok("/api/graphics", {"lines": graphics[:30]}, method="PUT")
    return values


def sync(app: App, name: str = "web", version: int = 1) -> None:
    image, ports = f"nginx:{version}", [str(version)]
    facts = {"name": name, "image": image, "ports": ports, "state": "running"}
    report = {"host": "nas", "items": [{"key": name, "facts": facts}]}
    app.call("/api/sync/docker", report)


def pages(app: App, fields: list[str], stored: dict) -> dict[str, str]:
    """Load everything that shows records or the schema."""
    urls = [
        "/",
        "/checks",
        "/graph",
        "/search?q=o",
        "/api/search?q=o",
        "/api/links",
        "/api/schema",
        "/api/graphics",
        "/handbook",
        "/handbook/print",
        "/timeline",
        f"/timeline?record={H}thing/1",
        "/deleted",
        "/document/",
        "/document/1",
        "/document/sidebar",
        "/api/document/1",
        "/handbook/document/1",
        "/settings",
        "/settings/sidebar",
        "/settings/checkpoints",
        "/settings/yaml",
    ]
    for kind in ("host", "thing"):
        urls += [
            f"/inventory/{kind}",
            f"/inventory/{kind}?q=o",
            f"/api/inventory/{kind}",
            f"/inventory/{kind}/new",
            f"/inventory/{kind}/1",
            f"/handbook/record/{kind}/1",
            f"/api/connections/{kind}/1",
        ]
    prefill = {}
    for name in fields:
        value = stored.get(name, "1")
        text = value if isinstance(value, str) else json.dumps(value)
        prefill[name] = text
        urls += [
            f"/inventory/thing?_sort={name}",
            f"/inventory/thing?{urlencode({'_sort': '-' + name, name: text})}",
        ]
    urls.append(f"/inventory/thing/new?{urlencode(prefill)}")
    return {url: app.call(url)[1] for url in urls}


@pytest.fixture
def app(tmp_path: Path):
    app = App(tmp_path, SCHEMA)
    yield app
    app.close()


def test_changing_the_type_of_every_field(app: App):
    values = fill(app)
    names = list(FIELDS)
    kinds = list(VARIANTS)
    pages(app, names, values)
    app.check()
    for shift in range(1, len(kinds)):
        schema = copy.deepcopy(SCHEMA)
        thing = schema["entities"]["thing"]
        for i, name in enumerate(names):
            thing["sections"]["extra"]["fields"][name] = VARIANTS[
                kinds[(i + shift) % len(kinds)]
            ]
        thing["display_field"] = names[shift]
        covers = thing["sections"]["extra"]["fields"]["f_rel"]
        if covers.get("target") not in ("host", "*"):
            del schema["checks"]  # refused: it needs a link to a host
        app.put_schema(schema)
        pages(app, names, values)
        sync(app, version=shift)  # a changed fact goes into the timeline
        sync(app, f"new{shift}")
        # Another field of a record with values that no longer fit can be saved.
        app.ok("/api/inventory/thing/1", {"description": "x"}, method="PUT")
        app.check()
    app.put_schema(SCHEMA)
    record = app.ok("/api/inventory/thing/1")
    assert {k: record[k] for k in values} == values


def test_a_value_that_no_longer_fits_is_shown(app: App):
    app.ok("/api/inventory/host", {"name": "nas"})
    app.ok(
        "/api/inventory/thing",
        {
            "name": "full",
            "f_string": "javascript:alert(1)",
            "f_number": 4711,
            "f_json": {"deep": "kept"},
            "f_tags": ["tagged"],
        },
    )
    app.ok("/api/handbook", {})
    app.ok(
        "/api/document/1",
        {
            "markdown": f"<{H}thing/1>\n\n{{{{table thing show:f_string,f_number,"
            "f_json,f_tags}}"
        },
        method="PUT",
    )
    schema = copy.deepcopy(SCHEMA)
    fields = schema["entities"]["thing"]["sections"]["extra"]["fields"]
    fields["f_string"] = VARIANTS["url"]  # must not become a link that runs
    fields["f_number"] = VARIANTS["tags"]
    fields["f_json"] = VARIANTS["markdown"]
    fields["f_tags"] = VARIANTS["boolean"]  # not just "Yes"
    app.put_schema(schema)
    for url in (
        "/inventory/thing",
        "/inventory/thing/1",
        "/handbook/record/thing/1",
        "/handbook/print",
        "/document/1",
    ):
        status, page = app.call(url)
        assert status == 200, url
        for text in ("4711", "kept", "tagged", "javascript:alert(1)"):
            assert text in page, (url, text)
        assert 'href="javascript:' not in page, url
    app.check()


def _without(*names: str, sections: tuple = (), tags: bool = False) -> dict:
    schema = copy.deepcopy(SCHEMA)
    thing = schema["entities"]["thing"]
    for name in names:
        del thing["sections"]["extra"]["fields"][name]
    thing["list_columns"] = [c for c in thing["list_columns"] if c not in names]
    thing["enabled_sections"] = [s for s in SECTIONS if s not in sections]
    collector = schema["collector"]["docker"]
    collector["fields"] = {
        k: v for k, v in collector["fields"].items() if v not in names
    }
    if "f_rel" in names:
        del schema["checks"]
    if tags:
        del schema["tags"]
    return schema


def test_removing_parts_of_the_schema(app: App):
    values = fill(app)
    names = list(FIELDS)
    stored = app.ok("/api/inventory/thing/1")
    no_collector = _without()
    del no_collector["collector"]
    no_type = _without()
    del no_type["entities"]["thing"], no_type["collector"], no_type["checks"]
    no_target = _without("f_rel", "f_rels", "host")
    del no_target["entities"]["host"], no_target["collector"]["docker"]["host_field"]
    changes = [
        _without(*names[::2]),
        _without(*names[1::2]),
        _without(*names),
        _without(sections=tuple(SECTIONS), tags=True),
        *(_without(sections=(section,)) for section in SECTIONS),
        no_collector,
        no_target,
        no_type,
    ]
    for schema in changes:
        app.put_schema(schema)
        pages(app, names, values)
        sync(app)
        if "thing" in schema["entities"]:
            app.ok("/api/inventory/thing/1", {"description": "x"}, method="PUT")
        app.check()
    app.put_schema(SCHEMA)
    pages(app, names, values)
    app.check()
    record = app.ok("/api/inventory/thing/1")
    ignored = {"_updated", "description"}
    assert {k: v for k, v in record.items() if k not in ignored} == {
        k: v for k, v in stored.items() if k not in ignored
    }


EVIL = '"><img src=x onerror=alert(1)></script><b>'
SOURCE = '"><img src=x onerror=alert(1)>'


def _evil_schema() -> dict:
    def text(raw: dict) -> dict:
        return raw | {"label": EVIL}

    fields = {name: text(raw) for name, raw in FIELDS.items()}
    fields["f_enum"] = text({"type": "enum", "options": [EVIL, "b"]})
    fields["f_rel"] = fields["f_rel"] | {"related_name": EVIL}
    fields["f_anys"] = fields["f_anys"] | {"related_name": EVIL}
    fields["host"] = text({"type": "relation", "target": "host"})
    entity = {"label": EVIL, "plural": EVIL, "icon": EVIL, "color_id": EVIL}
    return {
        "tags": {"critical": {"label": EVIL}},
        "entities": {
            "host": SCHEMA["entities"]["host"]
            | entity
            | {"information": {"additional_fields": {"location": text({})}}},
            "thing": entity
            | {
                "enabled_sections": SECTIONS,
                "sections": {"extra": {"label": EVIL, "fields": fields}},
            },
        },
        "collector": {SOURCE: SCHEMA["collector"]["docker"]},
        "checks": {
            "coverage": [{"label": EVIL, "entity": "host", "linked_by": "thing.f_rel"}]
        },
    }


def test_text_from_the_schema_is_never_html(app: App):
    values = fill(app)
    names = list(FIELDS)
    app.put_schema(_evil_schema())
    app.ok("/api/inventory/thing/1", {"f_enum": EVIL}, method="PUT")
    app.ok(
        f"/api/sync/{SOURCE}",
        {"host": "nas", "items": [{"key": "evil", "facts": {"name": "evil"}}]},
    )
    # A new handbook writes the type names into its own text.
    other = app.ok("/api/document", form={"title": "t", "markdown": "\n".join(LINES)})
    app.ok("/api/document/1", method="DELETE")
    app.ok("/api/handbook", {})
    found = pages(app, names, values | {"f_enum": EVIL})
    for url in (f"/document/{other['id']}", "/document/new", "/handbook/print"):
        found[url] = app.call(url)[1]
    for url in [u for u in found if not u.startswith("/api/")]:
        found[f"{url} "] = app.call(url, htmx=True)[1]
    graphics = json.loads(found.pop("/api/graphics"))["blocks"]
    found["/api/graphics"] = "".join(block["html"] for block in graphics)
    for url, page in found.items():
        if url.startswith("/api/") and url != "/api/graphics":
            continue  # JSON: the browser puts it into the page as text
        for bad in ("<img src=x", "</script><b>"):
            at = page.find(bad)
            assert at < 0, (url, page[max(at - 200, 0) : at + 100])
    # The new names are in use at once.
    assert json.loads(found["/api/schema"])["entities"]["thing"]["label"] == EVIL
    assert re.search(r"&#34;&gt;&lt;img", found["/inventory/thing"])
    app.check()

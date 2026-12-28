"""The schema forms: the pages, and what PATCH /api/settings/schema does.

Everything that saves runs in its own server process.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote, unquote

import pytest
import yaml

from tests.test_schemas import ODD
from tests.test_settings import Call, _caller, running

ROOT = Path(__file__).parents[1]
API = "/api/settings/schema"
SCHEMA = """\
# the top
tags:
  critical: {label: Critical}
entities:
  host:
    label: Host
    # about the address
    information:
      additional_fields:
        ip: {type: string, label: IP Address}  # beside ip
        port: {type: string}
    enabled_sections: [dependencies]
    sections:
      net:
        label: Net
        fields:
          vlan: number
    list_columns: [name, ip, critical, depends_on]
  service:
    list_columns: [title]
    sections:
      main:
        fields:
          title: string
          status: string
          host: {type: relation, target: host}
  flat:
    fields:
      name: string
collector:
  docker:
    entity: host
    fields: {name: name, image: port}
"""


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Call]:
    with running(tmp_path, SCHEMA) as call:
        yield call


def state(call: Call, url: str = "/settings") -> dict:
    """What the forms work from: version, the file's data, the types."""
    page = call(url)[1]
    found = re.search(r'class="settings-state">(.*?)</script>', page, re.S)
    assert found, page
    return json.loads(found[1])


def patch(call: Call, *changes: dict) -> tuple[int, dict]:
    body = {"changes": list(changes), "version": state(call)["version"]}
    return call(API, body, "PATCH")


def text(tmp_path: Path) -> str:
    return (tmp_path / "schema.yaml").read_text(encoding="utf-8")


def change(op: str, *path: str, **more) -> dict:
    return {"op": op, "path": list(path), **more}


def saved(call: Call, *changes: dict) -> dict:
    status, data = patch(call, *changes)
    assert status == 200, data
    return data


def refused(call: Call, *changes: dict) -> str:
    before = state(call)["version"]
    status, data = patch(call, *changes)
    assert status == 422, data
    assert state(call)["version"] == before
    return data["detail"]


HOST = ("entities", "host")
INFO = (*HOST, "information", "additional_fields")


def test_each_op_keeps_comments(server: Call, tmp_path: Path):
    data = saved(server, change("set", *INFO, "ip", "label", value="Address"))
    assert data["previous"] == SCHEMA and data["effects"] == []
    assert data["data"] == state(server)["data"]
    assert data["types"]["host"]["fields"]["ip"]["label"] == "Address"
    saved(server, change("add", *INFO, "os", value={"type": "string"}))
    saved(server, change("move", *INFO, "os", by=-1))
    assert list(state(server)["data"]["entities"]["host"]["information"]
                ["additional_fields"]) == ["ip", "os", "port"]  # fmt: skip
    saved(server, change("remove", *INFO, "os"))
    for comment in ("# the top", "# about the address", "# beside ip"):
        assert comment in text(tmp_path)
    assert "os:" not in text(tmp_path)


def test_move_to_another_section(server: Call):
    ip = {"type": "string", "label": "IP Address"}
    saved(
        server,
        change("remove", *INFO, "ip"),
        change("add", *HOST, "sections", "net", "fields", "ip", value=ip),
    )
    host = state(server)["data"]["entities"]["host"]
    assert "ip" in host["sections"]["net"]["fields"]
    assert "ip" in host["list_columns"]  # it is still a field of the type


def test_list_columns_lose_what_is_gone(server: Call):
    def columns() -> list[str] | None:
        return state(server)["data"]["entities"]["host"].get("list_columns")

    saved(server, change("remove", *INFO, "ip"))
    assert columns() == ["name", "critical", "depends_on"]
    saved(server, change("remove", "tags", "critical"))
    assert columns() == ["name", "depends_on"]
    saved(server, change("set", *HOST, "enabled_sections", value=[]))
    assert columns() == ["name"]
    saved(server, change("set", *HOST, "list_columns", value=["vlan"]))
    saved(server, change("remove", *HOST, "sections", "net"))
    assert columns() is None


@pytest.mark.parametrize(
    "what, message",
    [
        (change("add", *INFO, "name", value="string"), "already has a field “name”"),
        (change("add", *INFO, "vlan", value="string"), "already has a field “vlan”"),
        (change("add", *INFO, "depends_on", value="string"), "already has a field"),
        (change("add", *INFO, "critical", value="string"), "already has a field"),
        (change("add", "tags", "ip", value={}), "already has a field “ip”"),
        (change("add", *HOST, "sections", "review", value={}), "ready-made"),
        (change("add", *HOST, "sections", "assessment", value={}), "ready-made"),
        (change("add", *HOST, "fields", "x", value="string"), "YAML text"),
        (
            change("set", "entities", "flat", "enabled_sections", value=["outage"]),
            "YAML text",
        ),
        (
            change(
                "set",
                "entities",
                "service",
                "enabled_sections",
                value=["lifecycle_status"],
            ),
            "its own field “status”",
        ),
    ],
)
def test_nothing_is_silently_replaced(server: Call, what: dict, message: str):
    assert message in refused(server, what)


@pytest.mark.parametrize(
    "what",
    [
        change("remove", *INFO, "port"),  # the collector fills it
        change("remove", *HOST),  # a relation points there
        change("remove", "entities", "service", "sections", "main", "fields", "title"),
    ],
)
def test_removing_what_is_in_use(server: Call, what: dict):
    if what["path"][-1] == "title":
        saved(
            server,
            change("set", "entities", "service", "display_field", value="title"),
        )
    detail = refused(server, what)
    assert detail.startswith("Still in use, so nothing was changed.")


def test_stale_version_and_bad_requests(server: Call, tmp_path: Path):
    version = state(server)["version"]
    by_hand = SCHEMA.replace("label: Host", "label: Box")
    (tmp_path / "schema.yaml").write_text(by_hand, encoding="utf-8")
    # The file differs from the running schema: the forms show the file
    assert state(server)["data"]["entities"]["host"]["label"] == "Box"
    body = {
        "changes": [change("set", *HOST, "label", value="Old")],
        "version": version,
    }
    status, data = server(API, body, "PATCH")
    assert status == 409 and data["text"] == by_hand
    assert text(tmp_path) == by_hand
    saved(server, change("set", *HOST, "plural", value="Boxes"))
    assert server("/api/schema")[1]["entities"]["host"]["label"] == "Box"
    assert "op" in refused(server, {"path": ["tags"]})
    assert refused(server, change("set", *INFO, "ip", "type", value="nonsense"))
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert server(API, body, "PATCH", cross)[0] == 403


def test_assessment(server: Call):
    host_page = "/settings/type/host"
    assert "Repeat every" not in server(host_page)[1]
    value = {"assessment": {"of": "host"}, "information": {}}
    saved(server, change("add", "entities", "audit", value=value))
    path = ("entities", "audit", "assessment")
    saved(server, change("set", *path, "every", value=30))

    page = server("/settings/type/audit")[1]
    assert "Repeat every" in page
    # Only types that can be assessed are offered: not itself
    offered = page.split('data-kind="assesses">')[1].split("</select>")[0]
    assert re.findall('value="([^"]*)"', offered) == [
        "*",
        "host",
        "service",
        "flat",
    ]
    # The section and its two fields come from homebase: nothing to edit
    assert not re.search(r"data-path='[^']*\"(subject|assessed_on)\"", page)
    assert not re.search(r"data-path='[^']*enabled_sections\", \"assessment", page)

    saved(server, change("set", *path, "of", value="*"))
    assert "assesses any record type" in server("/settings")[1]
    for name in ("subject", "assessed_on"):
        field = change("add", *path[:2], "information", "additional_fields", name,
                       value="string")  # fmt: skip
        assert "already has a field" in refused(server, field)
        tag = change("add", "tags", name, value={})
        assert "already has a field" in refused(server, tag)
    assert "whole number" in refused(
        server, change("set", *path, "every", value="soon")
    )
    junction = {"left": "host", "right": "service"}
    assert "junction" in refused(
        server, change("add", *path[:2], "junction", value=junction)
    )
    flat = change("set", "entities", "flat", "assessment", value={"of": "*"})
    assert "'fields' cannot be used" in refused(server, flat)

    # Set on an ordinary type and taken away again; its columns are tidied
    saved(server, change("set", *HOST, "assessment", "of", value="service"))
    saved(server, change("set", *HOST, "list_columns", value=["name", "subject"]))
    saved(server, change("remove", *HOST, "assessment"))
    host = state(server)["data"]["entities"]["host"]
    assert "assessment" not in host and host["list_columns"] == ["name"]


def check_pages(call: Call):
    types = [f"/settings/type/{quote(name)}" for name in state(call)["types"]]
    pages = ["", "/tags", "/general", "/checks", "/collector", "/yaml", "/checkpoints"]
    for url in [*(f"/settings{p}" for p in pages), *types]:
        status, page = call(url)
        assert status == 200 and "<html" in page, url
        # The side bar's Settings entries are there once, and only this page is marked
        start = page.index('<div class="sidebar-scroll settings-only"')
        nav = page[start : page.index('<div class="sidebar-scroll main-only"')]
        assert "settings-tabs" not in page and 'aria-current="true"' not in nav
        marked = re.findall(r'href="([^"]*)"[^<]*aria-current="page"', nav)
        assert marked == [unquote(url)]
        status, fragment = call(url, headers={"HX-Request": "true"})
        assert status == 200 and "<html" not in fragment, url
    assert call("/settings/type/nope")[0] == 404
    assert call("/settings/nope")[0] == 404


@pytest.mark.parametrize(
    "schema",
    [
        (ROOT / "schema.yaml").read_text(encoding="utf-8"),
        (ROOT / "demo" / "schema.yaml").read_text(encoding="utf-8"),
        ODD,
    ],
    ids=["own", "demo", "odd"],
)
def test_pages(tmp_path: Path, schema: str):
    with running(tmp_path, schema) as call:
        check_pages(call)


def test_menu_follows_the_schema(server: Call):
    value = {"label": "Printer", "information": {}}
    saved(server, change("add", "entities", "printer", value=value))
    status, menu = server("/settings/menu")
    assert status == 200 and "<html" not in menu
    assert 'href="/settings/type/printer"' in menu and "Checkpoints" in menu


def test_broken_file(server: Call, tmp_path: Path):
    (tmp_path / "schema.yaml").write_text("entities: [a\n", encoding="utf-8")
    for url in ("/settings", "/settings/tags", "/settings/type/host"):
        status, page = server(url)
        assert status == 200 and "cannot be read" in page
        assert 'href="/settings/yaml"' in page


def test_read_only(base_url: str, monkeypatch: pytest.MonkeyPatch):
    from homebase.server import settings

    call = _caller(base_url)
    before = settings.schema_text()
    assert "data-writable" in call("/settings")[1]
    monkeypatch.setattr(settings, "schema_writable", lambda: False)
    page = call("/settings")[1]
    assert "data-writable" not in page and "schema.yaml is read-only" in page
    body = {
        "changes": [change("set", "globals", "strict_fields", value=True)],
        "version": settings.version_of(before),
    }
    assert call(API, body, "PATCH")[0] == 403
    assert settings.schema_text() == before


def test_schema_text_is_escaped(tmp_path: Path):
    evil = "</script><img src=x onerror=alert(1)>"
    quoted = json.dumps(evil)
    schema = f"""
tags: {{t: {{label: {quoted}}}}}
entities:
  host:
    label: {quoted}
    plural: {quoted}
    icon: {quoted}
    color_id: {quoted}
    information:
      additional_fields:
        {quoted}: {{type: enum, options: [{quoted}], label: {quoted}}}
    sections:
      {quoted}: {{label: {quoted}, fields: {{x: {{type: string, default: {quoted}}}}}}}
checks:
  coverage:
    - {{label: {quoted}, entity: host, linked_by: host.y}}
  """.replace(
        "    sections:\n", "        y: {type: relation, target: host}\n    sections:\n"
    )
    with running(tmp_path, schema) as call:
        for page_name in ["", "/type/host", "/tags", "/checks", "/collector"]:
            url = f"/settings{page_name}"
            status, page = call(url)
            assert status == 200 and "<img src=x" not in page
        assert state(call)["data"]["entities"]["host"]["label"] == evil


def documented_keys() -> set[str]:
    """The option keys of docs/schema.md for the file, record types and fields."""
    doc = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")

    def part(start: str, end: str) -> str:
        return doc[doc.index(start) : doc.index(end)]

    first = r"^\| `([\w.]+)`"
    keys = set(re.findall(first, part("## Top level", "## Entity types"), re.M))
    keys |= set(re.findall(first, part("## Entity types", "### Ready-made"), re.M))
    fields = part("## Fields", "### Relations")
    types, options = fields.split("These work for every type")
    for row in re.findall(r"^\| `\w+` \|[^|]*\|(.*)\|$", types, re.M):
        keys |= set(re.findall(r"`([a-z_]{3,})`", row.split(". Put")[0]))
    keys |= set(re.findall(first, options, re.M))
    # edited as text only, or the things themselves
    return keys - {"meta", "entities", "yes", "string"}


def test_every_documented_option_has_a_control(tmp_path: Path):
    types = ["string", "markdown", "number", "boolean", "enum", "relation", "list"]
    extra: dict[str, dict] = {"enum": {"options": ["a"]}, "relation": {"target": "a"}}
    fields = {f"f_{t}": {"type": t} | extra.get(t, {}) for t in types}
    schema = {
        "tags": {"t": {}},
        "entities": {
            "a": {"information": {"additional_fields": fields}},
            "b": {
                "junction": {"left": "a", "right": "a"},
                "fields": {"a": {"type": "relation", "target": "a"}},
            },
            "c": {"assessment": {"of": "a"}},
        },
        "collector": {"docker": {"entity": "a"}},
    }
    with running(tmp_path, yaml.safe_dump(schema, sort_keys=False)) as call:
        names = ["", "/tags", "/general", "/checks", "/collector"]
        names += [f"/type/{n}" for n in "abc"]
        pages = "".join(call(f"/settings{n}")[1] for n in names)
    paths = [json.loads(p) for p in re.findall(r"data-path='([^']*)'", pages)]
    controls = {str(part) for path in paths for part in path}
    controls |= {".".join(map(str, path)) for path in paths}
    controls |= {".".join(map(str, path[2:])) for path in paths}
    keys = documented_keys()
    assert {"label", "pattern", "item_type", "enabled_sections"} <= keys
    # "tags" and "checks" are the first name of a path
    assert keys - controls == set()

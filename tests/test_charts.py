"""{{chart}} lines: parsing, what is counted, what is drawn, and the start page."""

import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


@pytest.fixture(autouse=True)
def _tidy(base_url: str) -> Iterator[None]:
    """Removes what a test added: other tests read the first page of the lists."""
    from homebase.core.config import db

    def ids(kind: str) -> set[int]:
        return {record["id"] for record in db.table(kind).all()}

    before = {kind: ids(kind) for kind in ("service", "host")}
    yield
    for kind, old in before.items():
        for new in ids(kind) - old:
            db.table(kind).delete(new)


def _draw(line: str) -> str:
    from homebase.server.blocks import render_block
    from homebase.server.doctext import parse_command

    item = parse_command(line)
    assert item
    return render_block(item)


def test_chart_command_round_trip(base_url: str) -> None:
    from homebase.server.doctext import parse_command, to_command

    for line in [
        "{{chart service}}",
        "{{chart service by:status as:donut}}",
        "{{chart service by:host as:bar status=active sort:name limit:8 "
        'title:"Services per host"}}',
        "{{chart service sum:port split:status color:aqua size:small by:host}}",
        "{{chart service as:lifecycle from:launch_date to:retirement_date "
        "by:status sort:from}}",
        "{{chart service by:launch_date/year as:column}}",
    ]:
        item = parse_command(line)
        assert item and item["type"] == "chart"
        assert parse_command(to_command(item)) == item


@pytest.mark.parametrize(
    ("words", "message"),
    [
        ("nope", "no kind of record"),
        ("service by:nope", "no field called"),
        ("service by:purpose", "free text"),
        ("service as:pie", "as: must be one of"),
        ("service limit:0", "from 1 to 200"),
        ("service limit:many", "from 1 to 200"),
        ("service sum:status", "not a number"),
        ("service sum:port avg:port", "not both"),
        ("service from:status", "not a date"),
        ("service status=nope", "not a possible value"),
        ("service by:host/year", "Only dates"),
        ("service colour:red", "not part of a chart"),
    ],
)
def test_chart_command_errors(base_url: str, words: str, message: str) -> None:
    from homebase.server.doctext import parse_command

    with pytest.raises(ValueError, match=message):
        parse_command(f"{{{{chart {words}}}}}")


def test_chart_counting_and_escaping(base_url: str) -> None:
    from homebase.core.config import db

    host = db.table("host").create({"name": "chart<b>host"})
    for name, status, port in [
        ("chart-a", "active", 10),
        ("chart-b", "active", -30),
        ("chart-c", None, None),
    ]:
        record = {"name": name, "category": "chart-t", "host": host, "port": port}
        db.table("service").create(record | ({"status": status} if status else {}))
    where = "category=chart-t"

    html = _draw(f"{{{{chart service by:status {where}}}}}")
    assert "active 2, Not answered 1." in html and "aria-label=" in html

    # names are escaped; readers get no links to the list pages
    from homebase.server.blocks import render_block

    html = _draw(f"{{{{chart service by:host {where}}}}}")
    assert "chart&lt;b&gt;host" in html and "<b>host" not in html
    item: dict = {"type": "chart", "entity": "service", "by": "status"}
    item["where"] = {"category": "chart-t"}
    assert 'href="/inventory/service?' not in render_block(item, lambda *_: None)

    html = _draw(f'{{{{chart service by:status title:"<i>x" {where}}}}}')
    assert "<i>x" not in html and "&lt;i&gt;x" in html

    html = _draw(f"{{{{chart service sum:port by:status {where}}}}}")
    assert "active -20" in html and "not counted" in html
    assert "negative" in _draw(
        f"{{{{chart service sum:port by:status as:column {where}}}}}"
    )
    html = _draw(f"{{{{chart service avg:port {where}}}}}")
    assert "-10" in html

    assert "no services to show" in _draw(
        "{{chart service by:status category=chart-none}}"
    )
    assert "Remove by:" in _draw("{{chart service by:status as:number}}")


def test_chart_many_groups_and_damaged_values(base_url: str) -> None:
    from homebase.core.config import db

    for number in range(30):
        db.table("service").create(
            {
                "name": f"many-{number}",
                "category": "chart-many",
                "project": f"p{number}",
            }
        )
    db.table("service").create(
        {
            "name": "many-broken",
            "category": "chart-many",
            "host": 987654,
            "port": "lots",
            "launch_date": "someday",
        }
    )
    where = "category=chart-many"
    html = _draw(f"{{{{chart service by:project limit:5 {where}}}}}")
    assert "Other (25)" in html and "Not answered" in html
    for words in [
        "by:host as:map",
        "by:host as:donut",
        "sum:port by:project",
        "by:launch_date as:column",
        "as:lifecycle",
        "by:launch_date as:timeline",
    ]:
        assert "cannot be shown" not in _draw(f"{{{{chart service {words} {where}}}}}")


def test_lifecycle(base_url: str) -> None:
    from homebase.core.config import db, schema
    from homebase.server.graphics import _life_fields

    today = date.today()

    def day(offset: int) -> str:
        return (today + timedelta(offset)).isoformat()

    for name, start, end in [
        ("life-running", -400, 400),
        ("life-open", -100, None),
        ("life-soon", -100, 10),
        ("life-ended", -100, -10),
        ("life-reversed", -10, -100),
        ("life-nostart", None, 100),
        ("life-none", None, None),
    ]:
        record = {"name": name, "category": "chart-life", "status": "active"}
        if start is not None:
            record["launch_date"] = day(start)
        if end is not None:
            record["retirement_date"] = day(end)
        db.table("service").create(record)

    html = _draw("{{chart service as:lifecycle category=chart-life}}")
    for state in ["running", "open", "soon", "ended", "reversed"]:
        assert f'class="is-{state}"' in html
    assert "ends before it starts" in html and "ends in 10 days" in html
    assert "since " in html and "until " in html and "stroke-dasharray" in html
    # nobody gave dates: named, not drawn
    assert html.index("Not answered") < html.index("life-none")

    same = {"name": "life-day", "category": "chart-day"}
    db.table("service").create(
        same | {"launch_date": day(0), "retirement_date": day(0)}
    )
    assert "ends today" in _draw("{{chart service as:lifecycle category=chart-day}}")

    entity = schema.get_entity("service")
    names = [f.name for f in _life_fields(entity, {})]
    assert names == ["launch_date", "retirement_date", "status"]
    # without the predefined section: the type's own date fields and choices
    sections = {k: v for k, v in entity.sections.items() if k != "lifecycle_status"}
    plain = SimpleNamespace(sections=sections, fields=entity.fields)
    start, end, colour = _life_fields(plain, {})  # type: ignore[arg-type]
    assert start and end and colour
    assert (start.name, end.name, colour.name) == (
        "launch_date",
        "renewal_date",  # the last date the type has, except the review
        "status",
    )


def _call(url: str, body: dict | None = None) -> tuple[int, str]:
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    method = "GET" if body is None else "PUT"
    try:
        with urlopen(Request(url, data, headers, method=method)) as response:
            return response.status, response.read().decode()
    except HTTPError as error:
        return error.code, error.read().decode()


def test_start_page_api(base_url: str) -> None:
    from homebase.core.config import db

    url = f"{base_url}/api/graphics"
    # Without any record the start page is the welcome page, which has no charts.
    db.table("host").create({"name": "chart-start"})

    def shown(text: str) -> list[str]:
        return [block["line"] for block in json.loads(text)["blocks"]]

    try:
        lines = ["{{chart service as:number}}", "{{table host}}"]
        status, text = _call(url, {"lines": lines})
        assert status == 200 and json.loads(text)["custom"] and shown(text) == lines
        assert shown(_call(url)[1]) == lines
        assert "hb-graphics" in _call(base_url)[1]

        bad_bodies: list[dict] = [
            {},
            {"lines": "x"},
            {"lines": [1]},
            {"lines": ["plain words"]},
            {"lines": ["{{chart nope}}"]},
            {"lines": ["{{chart service}}"] * 31},
        ]
        for bad in bad_bodies:
            assert _call(url, bad)[0] == 422, bad
        assert shown(_call(url)[1]) == lines

        assert shown(_call(url, {"lines": []})[1]) == []
    finally:
        reset = json.loads(_call(url, {"lines": None})[1])
    assert not reset["custom"]
    assert all(block["item"] for block in reset["blocks"])


def test_print_names_have_details(base_url: str) -> None:
    from homebase.core.config import db
    from homebase.server.export import _references

    host = db.table("host").create({"name": "det-host"})
    record = {"name": "det-a", "category": "chart-det", "host": host}
    service = db.table("service").create(record)
    item = {"type": "chart", "entity": "service", "where": {"category": "chart-det"}}
    records, _ = _references({"content": [item | {"form": "map", "by": "host"}]})
    assert {("service", service), ("host", host)} <= records
    assert not _references({"content": [item | {"by": "host"}]})[0]


def test_value_keeps_its_colour(base_url: str) -> None:
    from homebase.core.config import db

    for name, status in [("hue-a", "active"), ("hue-r", "retired")]:
        record = {"name": name, "category": f"chart-{name}", "status": status}
        db.table("service").create(record)
    # "planned" is absent, a filter leaves one value: the colour stays
    one = "{{chart service by:status as:donut category=chart-hue-a}}"
    assert 'class="c-s2' in _draw(one) and 'class="c-s1' not in _draw(one)


def _boxes(html: str) -> dict[str, list[str]]:
    """The boxes of a map in order: their heading and the text of what is inside."""

    def text(part: str) -> str:
        return " ".join(re.sub(r"<[^>]*>", " ", part).split())

    found = {}
    for box in re.findall(r'class="chart-box-name">(.*?)</ul>', html, re.S):
        name, inside = box.split("<ul>")
        found[text(name)] = [
            text(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", inside, re.S)
        ]
    return found


def test_map_has_a_box_for_each_record(base_url: str) -> None:
    from homebase.core.config import db

    services = db.table("service")

    def add(name: str, **values: object) -> int:
        return services.create({"name": name, "category": "chart-map"} | values)

    def link(number: int) -> str:
        return f"homebase://service/{number}"

    host = db.table("host").create({"name": "map-host"})
    a = add("map-a", host=host)
    b = add("map-<b>", depends_on=[link(a)], host=host)
    services.update(a, {"depends_on": [link(b)]})  # A → B → A
    add("map-c", depends_on=[link(a), f"homebase://host/{host}", link(987654)])
    add("map-none")

    html = _draw("{{chart service as:map by:depends_on category=chart-map}}")
    boxes = _boxes(html)
    # most links first, then by name; inside only what is linked directly
    assert list(boxes) == ["map-c", "map-&lt;b&gt;", "map-a"]
    assert boxes["map-c"] == [
        "map-a Service in 2 boxes",
        "map-host Host",
        "Service #987654 (deleted)",
    ]
    assert boxes["map-a"] == ["map-&lt;b&gt; Service"]
    assert boxes["map-&lt;b&gt;"] == ["map-a Service in 2 boxes"]
    assert "map-<b>" not in html
    assert f'href="/inventory/service/{a}"' in html
    assert "service/987654" not in html
    assert "Services: Depends On" in html
    assert "In each box: what it has as “Depends On”." in html
    assert html.index("Not answered") < html.index("map-none")

    line = "{{chart service as:map by:depends_on sort:name limit:2 category=chart-map}}"
    html = _draw(line)
    assert list(_boxes(html)) == ["map-&lt;b&gt;", "map-a"]
    assert "1 more not shown" in html

    # one link each: no count on every box, and no type when there is only one
    boxes = _boxes(_draw("{{chart service as:map by:host category=chart-map}}"))
    assert boxes == {"map-&lt;b&gt;": ["map-host"], "map-a": ["map-host"]}

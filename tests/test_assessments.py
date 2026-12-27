"""The `assessment:` trait: answers about another record, at points in time."""

import copy
import json
import re
from collections.abc import Iterator
from datetime import date, timedelta

import pytest

from homebase.core.schema import Schema, SchemaError
from tests.test_schema_forms_robust import App

EVIL = "<script>alert(1)</script>"
TODAY = date.today()

SCHEMA: dict = {
    "entities": {
        "service": {"enabled_sections": ["lifecycle_status"]},
        "host": {"information": {}},
        "review": {
            "label": "Risk Review",
            "assessment": {"of": "service", "every": 30},
            "sections": {
                "q": {
                    "label": "Questions",
                    "fields": {
                        "exposed": {"type": "boolean", "label": "Reachable? " + EVIL},
                        "impact": {"type": "enum", "options": ["low", "high"]},
                        "notes": "markdown",
                        "tags_q": "tags",
                        "never": "string",
                    },
                }
            },
        },
        "audit": {
            "assessment": {"of": "*"},
            "sections": {"q": {"fields": {"ok": "boolean"}}},
        },
    }
}


def ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:
    app = App(tmp_path_factory.mktemp("assessments"), SCHEMA)
    yield app
    app.close()


def new(app: App, kind: str, **fields) -> int:
    return app.ok(f"/api/inventory/{kind}", fields)["id"]


def get(app: App, kind: str, number: int) -> dict:
    return app.ok(f"/api/inventory/{kind}/{number}")


def page(app: App, url: str, **kwargs) -> str:
    status, text = app.call(url, **kwargs)
    assert status == 200, (url, status, text)
    return text


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"assessment": {}}, "add 'of'"),
        ({"assessment": {"of": "nothing"}}, "no record type 'nothing'"),
        ({"assessment": {"of": "a"}}, "cannot be assessed"),
        ({"assessment": {"of": "other"}}, "cannot be assessed"),
        ({"assessment": {"of": "link"}}, "cannot be assessed"),
        ({"assessment": {"of": "*", "every": 0}}, "whole number"),
        ({"assessment": {"of": "*", "every": "30"}}, "whole number"),
        ({"assessment": {"of": "*", "every": 1.5}}, "whole number"),
        ({"assessment": {"of": "*", "every": True}}, "whole number"),
        ({"fields": {"x": "string"}}, "'fields' cannot be used"),
        ({"junction": {"left": "s", "right": "s"}}, "cannot also be a junction"),
        ({"sections": {"assessment": {}}}, "rename yours"),
        ({"sections": {"q": {"fields": {"subject": "string"}}}}, "field 'subject'"),
        (
            {"information": {"additional_fields": {"assessed_on": "date"}}},
            "field 'assessed_on'",
        ),
    ],
)
def test_schema_errors(change: dict, message: str) -> None:
    entities = {
        "s": {"information": {}},
        "link": {"fields": {"x": "string"}, "junction": {"left": "s", "right": "s"}},
        "other": {"assessment": {"of": "*"}},
        "a": {"assessment": {"of": "*"}} | change,
    }
    with pytest.raises(SchemaError, match=re.escape(message)):
        Schema({"entities": entities})


def test_schema_shape() -> None:
    schema = Schema(copy.deepcopy(SCHEMA))
    entity = schema.entities["review"]
    assert list(entity.sections) == ["information", "assessment", "q"]
    assert entity.list_columns[:3] == ["name", "subject", "assessed_on"]
    assert not entity.fields["name"].required
    assert schema.to_dict()["entities"]["review"]["assessment"] == {
        "of": "service",
        "every": 30,
        "subject": "subject",
        "date": "assessed_on",
    }
    assert schema.to_dict()["entities"]["service"]["assessment"] is None
    # "*": neither junctions nor assessments are offered
    assert [r["entity"] for r in schema.get_reverse_relations_for("review")] == []


def test_name_and_date(app: App) -> None:
    plex = new(app, "service", name="Plex")
    number = new(app, "review", subject=plex)
    record = get(app, "review", number)
    assert record["assessed_on"] == TODAY.isoformat()
    assert record["name"] == f"Risk Review: Plex, {TODAY}"
    url = f"/api/inventory/review/{number}"
    app.ok(url, {"assessed_on": "2026-01-02"}, method="PUT")
    assert get(app, "review", number)["name"] == "Risk Review: Plex, 2026-01-02"
    # also after the subject was renamed meanwhile
    app.ok(f"/api/inventory/service/{plex}", {"name": "Plex 2"}, method="PUT")
    app.ok(url, {"assessed_on": "2026-01-03"}, method="PUT")
    assert get(app, "review", number)["name"] == "Risk Review: Plex 2, 2026-01-03"
    # a name a person wrote stays; an emptied one is automatic again
    app.ok(url, {"name": "Yearly"}, method="PUT")
    app.ok(url, {"assessed_on": "2026-01-04"}, method="PUT")
    assert get(app, "review", number)["name"] == "Yearly"
    app.ok(url, {"name": None}, method="PUT")
    assert get(app, "review", number)["name"] == "Risk Review: Plex 2, 2026-01-04"
    status, text = app.call(url, {"assessed_on": None}, method="PUT")
    assert status == 422 and "required" in text
    assert app.call("/api/inventory/review", {})[0] == 422


def test_history(app: App) -> None:
    wiki = new(app, "service", name="Wiki " + EVIL)
    old = new(
        app,
        "review",
        subject=wiki,
        assessed_on=ago(100),
        impact="low",
        exposed=False,
        tags_q=["a", "b"],
        notes=EVIL,
    )
    # Two on the same day: the one made later is the newer one.
    same = dict(subject=wiki, assessed_on=ago(90), tags_q=["b", "a"], notes=EVIL)
    first = new(app, "review", impact="low", **same)
    second = new(app, "review", impact="high", **same)

    text = page(app, f"/inventory/service/{wiki}")
    assert EVIL not in text
    table = text.split('class="data-table compare"')[1].split("</table>")[0]
    links = re.findall(r'href="/inventory/review/(\d+)"', table)
    assert [int(n) for n in links] == [second, first, old]
    rows = dict(
        (row.split("</th>")[0].split(">")[-1], row.count('class="changed"'))
        for row in table.split('<th scope="row"')[1:]
    )
    assert rows["Impact"] == 1  # second differs from first
    assert rows["Tags Q"] == 0  # the order of tags says nothing
    assert next(v for k, v in rows.items() if k.startswith("Reachable")) == 1
    assert "1 question never answered" in text
    assert "Overdue since" in text and "Show all 3" in text
    listed = page(app, f"/inventory/review?subject={wiki}")
    assert listed.count("data-row=") == 3

    # repeat: the answers, not the date or the name
    form = page(app, f"/inventory/review/new?subject={wiki}&_from={old}")
    assert "Answers taken over from the assessment of" in form
    assert f'value="{TODAY}"' in form and ago(100) not in form
    assert 'value="false" checked' in form
    assert 'value="low" selected' in form
    assert EVIL not in form and "Risk Review: Wiki" not in form
    assert "never" in form  # every question, also unanswered ones

    own = page(app, f"/inventory/review/{first}", htmx=True)
    assert f'href="/inventory/review/{old}"' in own
    assert f'href="/inventory/review/{second}"' in own and EVIL not in own


def test_due(app: App) -> None:
    never = new(app, "service", name="never-checked")
    late = new(app, "service", name="late")
    very_late = new(app, "service", name="very-late")
    fine = new(app, "service", name="fine")
    gone = new(app, "service", name="gone", status="retired")
    for subject, days in ((late, 31), (very_late, 61), (fine, 30)):
        new(app, "review", subject=subject, assessed_on=ago(days))
    text = page(app, "/checks?only=assessment-review")
    tasks = {n: f"/inventory/review/new?subject={n}" for n in (never, late, very_late)}
    assert all(url in text for url in tasks.values())
    assert f"new?subject={fine}" not in text and f"new?subject={gone}" not in text
    items = {
        name: item
        for item in text.split("<li")
        for name in ("never-checked", "late<", "very-late")
        if name in item
    }
    assert "No risk review yet" in items["never-checked"]
    assert "overdue by 31 days" in items["very-late"]
    assert 'class="overdue"' in items["very-late"]
    assert 'class="dim"' in items["late<"]
    assert "Next due" in page(app, f"/inventory/service/{fine}")
    # no interval, no check
    assert app.call("/checks?only=assessment-audit")[0] == 404
    assert page(app, "/")


def test_any_subject_deleted_and_restored(app: App) -> None:
    host = new(app, "host", name="nas")
    link = f"homebase://host/{host}"
    empty = page(app, f"/inventory/host/{host}")
    assert (
        "history-audit" not in empty and 'data-kind="audit" data-prefill' not in empty
    )
    number = new(app, "audit", subject=link, ok=True)
    assert get(app, "audit", number)["name"] == f"Audit: nas, {TODAY}"
    assert "history-audit" in page(app, f"/inventory/host/{host}")
    status, text = app.call(
        "/api/inventory/audit", {"subject": f"homebase://audit/{number}"}
    )
    assert status == 422 and "cannot be assessed" in text
    form = page(app, "/inventory/audit/new")
    assert (
        f'value="{link}"' in form and f'value="homebase://audit/{number}"' not in form
    )

    app.ok(f"/api/inventory/host/{host}", method="DELETE")
    assert get(app, "audit", number)["subject"] == link
    assert "(deleted)" in page(app, f"/inventory/audit/{number}")
    page(app, f"/inventory/audit/new?_from={number}")
    app.ok(f"/api/inventory/audit/{number}", {"assessed_on": ago(1)}, method="PUT")
    assert get(app, "audit", number)["name"] == f"Audit: nas, {TODAY}"
    app.ok(f"/api/inventory/host/{host}/restore", method="POST")
    app.ok(f"/api/inventory/audit/{number}", method="DELETE")
    page(app, "/deleted")
    app.ok(f"/api/inventory/audit/{number}/restore", method="POST")
    assert get(app, "audit", number)["ok"] is True
    app.check()


def test_trait_comes_and_goes(app: App) -> None:
    subject = new(app, "host", name="pi")
    number = new(app, "audit", subject=f"homebase://host/{subject}", ok=False)
    urls = [
        "/",
        "/checks",
        f"/inventory/host/{subject}",
        f"/inventory/audit/{number}",
        "/inventory/audit",
        "/search?q=pi",
        "/handbook",
        "/deleted",
        "/timeline",
    ]
    without = copy.deepcopy(SCHEMA)
    del without["entities"]["audit"]["assessment"]
    gained = copy.deepcopy(SCHEMA)
    gained["entities"]["host"] = {"assessment": {"of": "service", "every": 1}}
    for schema in (without, gained, SCHEMA):
        app.put_schema(schema)
        for url in urls + [f"{urls[3]}?x=1", "/inventory/audit/new"]:
            page(app, url)
            page(app, url, htmx=True)
    assert get(app, "audit", number)["ok"] is False
    # the type the reviews are about cannot just disappear
    broken = copy.deepcopy(SCHEMA)
    del broken["entities"]["service"]
    with pytest.raises(AssertionError, match="no record type 'service'"):
        app.put_schema(broken)
    assert json.dumps(app.ok("/api/schema"))
    app.check()

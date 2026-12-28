"""The checks behind the Checks page and the report on the start page."""

import json
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from homebase.core.schema import Schema, SchemaError

NOW = 1_800_000_000.0  # 2027-01-15
DAY = 86400


def _run(records=None, docs=(), syncs=(), exported=None, now=NOW) -> dict:
    from homebase.server.checks import run

    checks = run(records or {}, list(docs), list(syncs), exported, now)
    return {c.key: c for c in checks}


def _said(check) -> list[tuple[str, str, bool]]:
    return [(t.get("name", ""), t["text"], t["urgent"]) for t in check.tasks]


def _put(url: str, body: dict) -> None:
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    urlopen(Request(url, data, headers, method="PUT")).close()


def test_dates(base_url: str) -> None:
    dates = _run(
        {
            "service": [
                {"id": 1, "name": "soon", "renewal_date": "2027-01-20"},
                {"id": 2, "name": "domain", "renewal_date": "2027-01-01"},
                {"id": 3, "name": "later", "renewal_date": "2027-12-01"},
                {"id": 4, "name": "broken", "renewal_date": "soon"},
                {"id": 5, "name": "none"},
            ]
        }
    )["dates"]
    assert _said(dates) == [
        ("domain", "Renews on: overdue by 14 days", True),
        ("soon", "Renews on: in 5 days", False),
    ]
    assert (dates.passed, dates.total, dates.state) == (1, 3, "bad")
    # One quiet hint per date field, and only if some records already have it.
    (hint,) = dates.hints
    assert hint["text"].startswith("1 service has no date")
    assert "_show=renewal_date" in hint["href"]
    assert _run({"service": [{"id": 1, "name": "a"}]})["dates"].hints == []


def test_renew_counts_from_the_stored_date(base_url: str) -> None:
    def offered(day: str) -> list[str]:
        record = {"id": 1, "name": "x", "renewal_date": day}
        (task,) = _run({"service": [record]})["dates"].tasks
        return [f"{c['name']}: {c['value']}" for c in task["renew"]]

    assert offered("2026-12-31") == [
        "Today: 2027-01-15",
        "Month: 2027-01-31",
        "Quarter: 2027-03-31",
        "Half year: 2027-06-30",
        "Year: 2027-12-31",
    ]
    # Short months and leap days do not spill into the next month.
    assert offered("2024-02-29")[-1] == "Year: 2025-02-28"
    assert offered("2027-01-31")[1] == "Month: 2027-02-28"

    # A date that comes from a label is changed there, not here.
    source = {"source": "docker", "label_fields": ["renewal_date"]}
    managed = {
        "id": 1,
        "name": "x",
        "renewal_date": "2027-01-01",
        "_source": source,
    }
    assert "renew" not in _run({"service": [managed]})["dates"].tasks[0]


def test_collected_records(base_url: str) -> None:
    auto = {"source": "docker", "missing_since": None}
    checks = _run(
        {
            "service": [
                {"id": 1, "name": "new", "image": "x:1", "_source": auto},
                {"id": 2, "name": "known", "purpose": "Films", "_source": auto},
                {
                    "id": 3,
                    "name": "gone",
                    "purpose": "x",
                    "_source": {**auto, "missing_since": NOW - DAY},
                },
                {"id": 4, "name": "by hand"},
            ]
        }
    )
    assert _said(checks["missing"]) == [
        ("gone", "Missing since a sync 1 day ago", True)
    ]
    assert _said(checks["descriptions"]) == [("new", "x:1", False)]
    assert checks["descriptions"].tasks[0]["fix"].name == "description"
    assert (checks["descriptions"].passed, checks["descriptions"].total) == (2, 3)


def test_lifecycle(base_url: str) -> None:
    lifecycle = _run(
        {
            "host": [
                {"id": 1, "name": "old", "status": "retired"},
                {"id": 2, "name": "fading", "status": "deprecated", "successor": 1},
            ],
            "service": [
                {"id": 1, "name": "a", "status": "active", "host": 1},
                {"id": 2, "name": "b", "depends_on": ["homebase://host/2"]},
                # Not in use, leaving together, or pointing at nothing: fine.
                {"id": 3, "name": "c", "status": "retired", "host": 1},
                {"id": 4, "name": "d", "status": "planned", "host": 1},
                {
                    "id": 5,
                    "name": "e",
                    "status": "deprecated",
                    "host": 2,
                    "successor": 1,
                },
                {"id": 6, "name": "f", "depends_on": ["homebase://host/99"]},
                {"id": 7, "name": "g", "status": "deprecated"},
                {"id": 8, "name": "h", "retirement_date": "2027-01-14"},
                {
                    "id": 9,
                    "name": "i",
                    "retirement_date": "2020-01-01",
                    "status": "retired",
                },
            ],
        }
    )["lifecycle"]
    assert _said(lifecycle) == [
        ("a", "Host: old is retired", True),
        ("h", "Retirement: overdue by 1 day", True),
        ("b", "Depends On: fading is deprecated", False),
        ("g", "Deprecated without a successor", False),
    ]
    assert [t["fix"].name for t in lifecycle.tasks] == [
        "host",
        "status",
        "depends_on",
        "successor",
    ]
    assert (lifecycle.passed, lifecycle.total) == (7, 11)


def test_capabilities(base_url: str) -> None:
    checks = _run(
        {
            "service": [
                {"id": 1, "name": "tv", "_source": {"source": "docker"}},
                {
                    "id": 2,
                    "name": "lost",
                    "_source": {"source": "docker", "missing_since": NOW},
                },
            ],
            "capability": [
                {
                    "id": 1,
                    "name": "TV",
                    "workaround": "Aerial",
                    "depends_on": ["homebase://service/1"],
                },
                {
                    "id": 2,
                    "name": "Photos",
                    "workaround": "USB",
                    "depends_on": ["homebase://service/2"],
                },
                {"id": 3, "name": "Heating"},
            ],
        }
    )
    capabilities = checks["outage-capability"]
    assert capabilities.label == "Capabilities"
    assert _said(capabilities) == [
        ("Photos", "Depends On: lost is missing", True),
        ("Heating", "Not linked to what it needs", False),
        ("Heating", "No answer to “What to do instead”", False),
    ]
    # Two tasks for one capability: it fails once.
    assert (capabilities.passed, capabilities.total) == (1, 3)


def test_coverage(base_url: str) -> None:
    services = [
        {"id": 1, "name": "covered", "criticality": True},
        {"id": 2, "name": "bare", "criticality": True},
        {"id": 3, "name": "minor"},
        {"id": 4, "name": "off", "criticality": True, "status": "retired"},
        {"id": 5, "name": "once", "criticality": True},
    ]
    backups = [
        {"id": 1, "name": "nightly", "covers": ["homebase://service/1"]},
        {
            "id": 2,
            "name": "old",
            "covers": ["homebase://service/5"],
            "status": "retired",
        },
    ]
    check = _run({"service": services, "backup": backups})[
        "coverage-service-backup-covers"
    ]
    assert _said(check) == [("bare", "No backup", False), ("once", "No backup", False)]
    assert (check.passed, check.total) == (1, 3)
    assert "Critical: Yes" in check.about


def test_reviews(base_url: str) -> None:
    old = NOW - 400 * DAY
    reviews = _run(
        {
            "service": [
                {"id": 1, "name": "old", "_created": old},
                {
                    "id": 2,
                    "name": "read",
                    "_created": old,
                    "last_reviewed": "2027-01-01",
                },
                {"id": 3, "name": "new", "_created": NOW - DAY},
                {"id": 4, "name": "off", "_created": old, "status": "retired"},
            ],
            # No review section: not asked for.
            "backup": [{"id": 1, "name": "b", "_created": old}],
        },
        docs=[
            {"id": 1, "title": "Undated"},
            {"id": 2, "title": "Stale", "last_reviewed": "2025-01-15"},
            {"id": 3, "title": "Just in time", "last_reviewed": "2026-01-15"},
        ],
    )["reviews"]
    assert _said(reviews) == [
        ("Undated", "Never reviewed", False),
        ("Stale", "Last reviewed 730 days ago", False),
        ("old", "Never reviewed, written 400 days ago", False),
    ]
    assert (reviews.passed, reviews.total) == (3, 6)


def test_syncs_and_copy(base_url: str) -> None:
    sync = {"source": "docker", "host": "nas", "last_synced": NOW - 3 * DAY}
    checks = _run(syncs=[{**sync, "warnings": ["bad label"]}])
    silent, warned = checks["syncs"].tasks
    assert "nas" in silent["text"] and "3 days ago" in silent["text"]
    assert silent["urgent"] and warned["details"] == ["bad label"]
    assert checks["syncs"].passed == 0
    assert "never been made" in checks["copy"].tasks[0]["text"]

    fresh = {**sync, "last_synced": NOW - 60, "warnings": []}
    checks = _run(syncs=[fresh], exported=NOW - DAY)
    assert [c.key for c in checks.values() if c.tasks] == []
    assert "not been made lately" in str(_run(exported=NOW - 36 * DAY)["copy"].tasks)
    assert "Nothing has been synced" in _run()["syncs"].tasks[0]["text"]


def test_order_and_headline(base_url: str) -> None:
    from homebase.server.checks import headline

    late = {"service": [{"id": 1, "name": "x", "renewal_date": "2020-01-01"}]}
    checks = list(_run(late).values())
    order = ["bad", "warn", "good", "none"]
    places = [order.index(c.state) for c in checks]
    assert checks[0].key == "dates" and places == sorted(places)
    assert headline(checks).startswith("1 urgent, ")
    assert headline([]) == "Everything looks up to date"


def test_page_and_review(base_url: str) -> None:
    from homebase.core.config import db

    doc = db.docs.create({"title": "check <b>me</b>", "content": []})
    url = f"{base_url}/checks?only=reviews"
    api = f"{base_url}/api/document/{doc}"
    today = date.today()

    def page() -> str:
        return urlopen(url).read().decode()

    try:
        html = page()
        assert "check &lt;b&gt;me" in html and f'data-url="/api/document/{doc}"' in html
        _put(api, {"last_reviewed": today.isoformat()})
        assert "check &lt;b&gt;me" not in page()
        _put(api, {"last_reviewed": (today - timedelta(days=366)).isoformat()})
        assert "Last reviewed 366 days ago" in page()
        _put(api, {"last_reviewed": None})
        assert "last_reviewed" not in (db.docs.get(doc) or {})
        for wrong in ("soon", 5):
            with pytest.raises(HTTPError) as error:
                _put(api, {"last_reviewed": wrong})
            assert error.value.code == 422

        fragment = Request(f"{base_url}/checks", headers={"HX-Request": "true"})
        assert "<html" not in urlopen(fragment).read().decode()
        with pytest.raises(HTTPError) as error:
            urlopen(f"{base_url}/checks?only=nothing")
        assert error.value.code == 404
    finally:
        db.docs.delete(doc)


@pytest.mark.parametrize(
    "text, message",
    [
        ("{coverage: [{entity: x, linked_by: b.covers}]}", "unknown entity 'x'"),
        ("{coverage: [{entity: a, linked_by: b.name}]}", "must be a relation"),
        ("{coverage: [{entity: b, linked_by: b.covers}]}", "must be a relation"),
        (
            "{coverage: [{entity: a, linked_by: b.covers, where: {x: 1}}]}",
            "unknown field 'x'",
        ),
        (
            "{coverage: [{entity: a, linked_by: b.covers, where: {kind: tw}}]}",
            "no option 'tw'",
        ),
        ("{review_days: often}", "not laid out as expected"),
        ("{coverage: 5}", "not laid out as expected"),
    ],
)
def test_bad_settings_say_what_to_change(tmp_path: Path, text: str, message: str):
    path = tmp_path / "schema.yaml"
    path.write_text(
        f"checks: {text}\n"
        "entities:\n"
        "  a: {fields: {name: string, kind: {type: enum, options: [one, two]}}}\n"
        "  b: {fields: {name: string, covers: {type: relation, target: a}}}\n"
    )
    with pytest.raises(SchemaError, match=message):
        Schema.from_file(path)

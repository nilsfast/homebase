import json
import time
import urllib.error
import urllib.request


def call(base_url, method, path, body):
    request = urllib.request.Request(
        base_url + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def sync(base_url, host, *items):
    status, body = call(
        base_url, "POST", "/api/sync/docker", {"host": host, "items": list(items)}
    )
    assert status == 200, body
    return body


def item(key, name, image="img:1", ports=(), state="running", **labels):
    facts = {"name": name, "image": image, "ports": list(ports), "state": state}
    return {"key": key, "facts": facts, "labels": labels}


def add(base_url, entity, **fields):
    return call(base_url, "POST", f"/api/inventory/{entity}", fields)[1]["id"]


def services(host):
    from homebase.core.config import db

    return {
        r["_source"]["key"]: r
        for r in db.table("service").all()
        if r.get("_source", {}).get("host") == host
    }


def service(doc_id):
    from homebase.core.config import db

    return db.table("service").get(doc_id)


def test_create_and_second_run(base_url):
    host_id = add(base_url, "host", name="Sync-Alpha")
    items = [item("m/jelly", "sync-jelly", ports=["80:80/tcp"])]
    first = sync(base_url, "sync-alpha", *items)
    assert (first["created"], first["updated"], first["warnings"]) == (1, 0, [])
    before = services("sync-alpha")["m/jelly"]
    assert before["host"] == host_id and before["ports"] == ["80:80/tcp"]
    assert before["_source"]["fields"] == ["host", "image", "name", "ports", "state"]

    second = sync(base_url, "sync-alpha", *items)
    assert (second["created"], second["updated"], second["missing"]) == (0, 0, 0)
    after = services("sync-alpha")["m/jelly"]
    assert after["_source"]["last_seen"] > before["_source"]["last_seen"]
    assert after | {"_source": None} == before | {"_source": None}

    # An empty fact clears a field the collector owns
    sync(base_url, "sync-alpha", item("m/jelly", "sync-jelly"))
    after = services("sync-alpha")["m/jelly"]
    assert "ports" not in after and "ports" not in after["_source"]["fields"]

    from homebase.core.config import db

    [row] = db.syncs.search(lambda r: r["host"] == "sync-alpha")
    assert row["count"] == 1 and row["warnings"] == []


def test_adoption_keeps_what_a_person_wrote(base_url):
    doc_id = add(
        base_url, "service", name="Sync-Plex", image="mine", description="Films"
    )
    result = sync(base_url, "sync-beta", item("m/plex", "sync-plex"))
    assert (result["created"], result["updated"]) == (0, 1)
    assert "adopted existing record 'Sync-Plex'" in result["warnings"]
    record = service(doc_id)
    assert record["name"] == "Sync-Plex" and record["image"] == "mine"
    assert record["description"] == "Films" and record["state"] == "running"

    # Human edits to fields the collector does not own survive later runs
    call(base_url, "PUT", f"/api/inventory/service/{doc_id}", {"description": "TV"})
    sync(base_url, "sync-beta", item("m/plex", "sync-plex", image="img:2"))
    assert service(doc_id)["description"] == "TV"
    assert service(doc_id)["image"] == "mine"


def test_labels(base_url):
    other = add(base_url, "service", name="sync-database")

    def run(**labels):
        app = item("m/app", "sync-app") | {"labels": labels}
        return sync(base_url, "sync-gamma", app)

    run(description="one", depends_on="sync-database")
    record = services("sync-gamma")["m/app"]
    assert record["description"] == "one"
    assert record["depends_on"] == [f"homebase://service/{other}"]
    assert record["_source"]["label_fields"] == ["depends_on", "description"]

    assert run(description="two", image="from-label")["updated"] == 1
    record = services("sync-gamma")["m/app"]
    assert (record["description"], record["image"]) == ("two", "from-label")
    assert "image" not in record["_source"]["fields"]

    # Removed labels leave the value, which then belongs to people, not to facts
    run()
    record = services("sync-gamma")["m/app"]
    assert (record["description"], record["image"]) == ("two", "from-label")
    assert record["_source"]["label_fields"] == []

    [warning] = [w for w in run(description="three")["warnings"] if "by hand" in w]
    assert "sync-app" in warning and "homebase.description" in warning
    assert services("sync-gamma")["m/app"]["description"] == "two"


def test_bad_labels_warn_and_the_rest_applies(base_url):
    result = sync(
        base_url,
        "sync-delta",
        item(
            "m/x",
            "sync-x",
            nonsense="hunter2",
            port="NaN",
            url="not a url",
            depends_on="sync-nobody",
            category="media",
            purpose="x" * 10_001,
        ),
    )
    text = " ".join(result["warnings"])
    for field in ("nonsense", "port", "url", "depends_on", "purpose"):
        assert f"homebase.{field}" in text
    assert "hunter2" not in text
    record = services("sync-delta")["m/x"]
    assert record["category"] == "media"
    bad = {"nonsense", "port", "url", "depends_on", "purpose"}
    assert not bad & record.keys()
    assert any("sync-delta" in w for w in result["warnings"])  # no such host


def test_missing_and_return(base_url):
    both = [item("a", "sync-a"), item("b", "sync-b")]
    sync(base_url, "sync-eps", *both)
    sync(base_url, "sync-zeta", item("a", "sync-a"))  # same key, other host
    assert services("sync-eps")["a"]["id"] != services("sync-zeta")["a"]["id"]

    assert sync(base_url, "sync-eps", both[0])["missing"] == 1
    gone = services("sync-eps")["b"]
    since = gone["_source"]["missing_since"]
    assert since and gone["image"] == "img:1"
    assert sync(base_url, "sync-eps", both[0])["missing"] == 0
    assert services("sync-eps")["b"]["_source"]["missing_since"] == since
    assert services("sync-zeta")["a"]["_source"]["missing_since"] is None

    sync(base_url, "sync-eps", *both)
    assert services("sync-eps")["b"]["_source"]["missing_since"] is None


def test_many_records_are_quick(base_url):
    items = [item(f"k{i}", f"sync-many-{i}") for i in range(60)]
    for _ in range(2):
        start = time.monotonic()
        sync(base_url, "sync-many", *items)
        print(f"60 records: {time.monotonic() - start:.3f}s")
        assert time.monotonic() - start < 5


def test_rejected_requests(base_url):
    ok = item("a", "sync-bad")
    for body in (
        {"host": " ", "items": []},
        {"host": "h", "items": [ok | {"key": ""}]},
        {"host": "h", "items": [ok, ok]},
        {"host": "h"},
    ):
        assert call(base_url, "POST", "/api/sync/docker", body)[0] == 422
    body = {"host": "h", "items": []}
    assert call(base_url, "POST", "/api/sync/nope", body)[0] == 404


def test_update_many(base_url, tmp_path):
    from homebase.core.db import Database

    table = Database(tmp_path / "db.json").table("t")
    a, b = table.create({"n": "a", "x": 1}), table.create({"n": "b"})
    table.update_many({b: {"x": 2}, a: {"x": None}})
    assert table.all() == [{"n": "a", "id": a}, {"n": "b", "x": 2, "id": b}]


def test_field_taken_out_of_the_mapping_is_released(base_url, monkeypatch):
    from homebase.core.config import schema

    sync(base_url, "sync-map", item("m", "sync-map"))
    fields = schema.collectors["docker"].fields
    monkeypatch.delitem(fields, "image")
    sync(base_url, "sync-map", item("m", "sync-map"))
    record = services("sync-map")["m"]
    assert record["image"] == "img:1" and "image" not in record["_source"]["fields"]


def test_restore_after_a_sync_created_it_again(base_url):
    again = item("web/again", "again-web")
    sync(base_url, "again-host", again)
    old = services("again-host")["web/again"]["id"]
    path = f"/api/inventory/service/{old}"
    call(base_url, "PUT", path, {"description": "Written by a person"})

    # Nothing took its place: it comes back as it was.
    call(base_url, "DELETE", path, None)
    call(base_url, "POST", f"{path}/restore", None)
    assert services("again-host")["web/again"]["id"] == old

    call(base_url, "DELETE", path, None)
    assert sync(base_url, "again-host", again)["created"] == 1
    assert call(base_url, "POST", f"{path}/restore", None)[0] == 200
    new = services("again-host")["web/again"]["id"]
    assert new != old and not service(old).get("_source")

    # With the duplicate deleted, the sync takes the described record over again.
    call(base_url, "DELETE", f"/api/inventory/service/{new}", None)
    assert sync(base_url, "again-host", again)["created"] == 0
    assert service(old)["_source"]["key"] == "web/again"
    assert service(old)["description"] == "Written by a person"

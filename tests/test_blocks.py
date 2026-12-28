import pytest


def test_blocks(base_url: str) -> None:
    from homebase.core.config import db
    from homebase.server.blocks import (
        render_block,
        render_blocks,
        validate_block,
    )

    host = db.table("host").create({"name": "blk<nas>", "ip": "10.9.8.7"})
    for name, status in [("blk-on", "active"), ("blk-off", "retired")]:
        db.table("service").create(
            {"name": name, "status": status, "host": host, "category": "blk"}
        )
    query = {
        "type": "query",
        "entity": "service",
        "where": {"category": "blk", "status": ""},
        "columns": ["name", "status", "host", "criticality"],
        "junk": 1,
    }
    assert validate_block(query)["where"] == {"category": "blk"}
    assert "junk" not in validate_block(query)

    html = render_block(query)
    assert '<th scope="col">Status</th>' in html and "blk-off" in html
    assert f'<a href="/inventory/host/{host}">blk&lt;nas&gt;</a>' in html
    assert (
        ">No</td>" not in html
        and ">—</td>" in html
        and "<a" not in render_block(query, lambda *_: None)
    )

    field = {"type": "field", "ref": f"homebase://host/{host}", "field": "ip"}
    assert "IP Address:" in render_block(field) and "10.9.8.7" in render_block(field)

    # filled_only drops records with nothing but a name to show
    db.table("service").create({"name": "blk-described", "purpose": "blk films"})
    filled = {"type": "query", "entity": "service", "columns": ["name", "purpose"]}
    assert "blk-on" in render_block(filled)
    html = render_block(filled | {"filled_only": True})
    assert "blk-described" in html and "blk-on" not in html

    broken: list[dict] = [
        {"type": "nope"},
        {"type": ["not", "text"]},
        {"type": "query", "entity": "nope"},
        query | {"columns": "name"},
        query | {"columns": ["nope"]},
        query | {"where": {"nope": "1"}},
        query | {"where": {"status": "nope"}},
        field | {"field": "nope"},
        field | {"ref": "host/1"},
        {"type": "markdown", "content": 5},
    ]
    for item in broken:
        with pytest.raises(ValueError):
            validate_block(item)
        assert "cannot be shown" in render_block(item)
    deleted = field | {"ref": "homebase://host/999999"}
    assert "has been deleted" in render_block(deleted)
    assert len(render_blocks({"content": [None, *broken]})) == len(broken) + 1
    nothing = query | {"where": {"category": "blk-none"}}
    assert "no Services to show" in render_block(nothing)

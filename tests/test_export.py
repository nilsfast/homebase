import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


def _post(url: str, body: dict) -> int:
    req = Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urlopen(req))["id"]


def test_export(base_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from homebase.core.config import db
    from homebase.server.export import last_export

    hits: list[str] = []

    class Spy(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_error(404)

    spy = ThreadingHTTPServer(("127.0.0.1", 0), Spy)
    threading.Thread(target=spy.serve_forever, daemon=True).start()
    picture = f"http://127.0.0.1:{spy.server_port}/secret.png"

    host = _post(f"{base_url}/api/inventory/host", {"name": "export-host"})
    other = _post(f"{base_url}/api/inventory/host", {"name": "export-unlinked"})
    linked = db.docs.create(
        {
            "title": "Export linked guide",
            "content": [{"type": "text", "text": "Pull the plug."}],
            "related_entities": [f"homebase://host/{host}"],
        }
    )
    marked = [d["id"] for d in db.docs.all() if d.get("handbook")]
    for doc_id in marked:
        db.docs.update(doc_id, {"handbook": None})
    handbook = None
    try:
        for path in ("/handbook/print", "/handbook.pdf"):
            with pytest.raises(HTTPError) as error:
                urlopen(base_url + path)
            assert error.value.code == 404

        text = (
            f"## Start here\n\n<homebase://host/{host}> and [away](/document/{linked})"
            f" and [nowhere](#nope)\n\n![a picture of the rack]({picture})"
        )
        handbook = db.docs.create(
            {
                "title": "Export handbook",
                "handbook": True,
                "content": [{"type": "markdown", "content": text}],
                "related_entities": [],
            }
        )
        page = urlopen(f"{base_url}/handbook/print").read().decode()
        assert f'id="record-host-{host}"' in page
        assert f'href="#record-host-{host}"' in page
        assert f'id="document-{linked}"' in page and "Pull the plug." in page
        assert f"record-host-{other}" not in page
        assert f'href="/document/{linked}"' not in page
        assert set(re.findall(r'href="#([^"]*)"', page)) <= set(
            re.findall(r'id="([^"]*)"', page)
        )

        pdf = urlopen(f"{base_url}/handbook.pdf").read()
        assert pdf.startswith(b"%PDF-")
        assert hits == []

        with monkeypatch.context() as patch:
            patch.setitem(sys.modules, "weasyprint", None)  # as if not installed
            with pytest.raises(HTTPError) as error:
                urlopen(f"{base_url}/handbook.pdf")
            assert error.value.code == 501

        urlopen(Request(f"{base_url}/api/export/recorded", method="POST"))
        first = last_export()
        urlopen(Request(f"{base_url}/api/export/recorded", method="POST"))
        second = last_export()
        assert first is not None and second is not None and second >= first
        assert len([r for r in db.meta.all() if r.get("key") == "last_export"]) == 1
    finally:
        spy.shutdown()
        if handbook is not None:
            db.docs.delete(handbook)
        db.docs.delete(linked)
        for doc_id in marked:
            db.docs.update(doc_id, {"handbook": True})


def test_paper_phone_link_is_not_printed_twice() -> None:
    from homebase.server.export import _paper_links

    link = '<a href="tel:+491701234567">+49 170 123-4567</a>'
    assert 'class="bare"' in _paper_links(link)

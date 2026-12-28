import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

# A real 1x1 PNG, so that WeasyPrint can draw it.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
)


def _send(url: str, body: bytes, **headers: str) -> dict:
    return json.load(urlopen(Request(url, body, headers, method="POST")))


def _status(url: str, body: bytes | None = None, **headers: str) -> int:
    try:
        with urlopen(Request(url, body, headers)) as response:
            return response.status
    except HTTPError as e:
        return e.code


def test_image_type(base_url: str) -> None:
    from homebase.server.files import image_type

    assert image_type(b"\xff\xd8\xff\xe0") == "jpg"
    assert image_type(PNG) == "png"
    assert image_type(b"GIF89a...") == "gif"
    assert image_type(b"RIFF1234WEBPVP8 ") == "webp"
    for fake in (b"<html>", b'<svg xmlns="x"/>', b"<?xml version='1.0'?>", b""):
        assert image_type(fake) is None


def test_upload_and_serve(base_url: str) -> None:
    from homebase.server.files import FOLDER, MAX_BYTES

    api = f"{base_url}/api/files"
    url = _send(api, PNG)["url"]
    assert url.endswith(".png")
    before = sorted(FOLDER.iterdir())
    assert _send(api, PNG)["url"] == url  # the same picture twice is one file
    assert sorted(FOLDER.iterdir()) == before

    with urlopen(base_url + url) as response:
        assert response.read() == PNG
        assert response.headers["Content-Type"] == "image/png"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "immutable" in response.headers["Cache-Control"]

    # A name ending in .jpg or a header saying so changes nothing.
    fake = b"<svg onload=alert(1)>"
    assert _status(api, fake, **{"Content-Type": "image/jpeg"}) == 415
    assert _status(api, PNG + bytes(MAX_BYTES)) == 413
    assert _status(api, PNG, **{"Sec-Fetch-Site": "cross-site"}) == 403
    assert sorted(FOLDER.iterdir()) == before

    for name in (
        "..%2Fdb.json",
        "%2e%2e%2fdb.json",
        "db.json",
        "a" * 64 + ".svg",
        "a" * 64 + ".png",
        url.removeprefix("/files/") + "%00",
        url.removeprefix("/files/").upper(),
    ):
        assert _status(f"{base_url}/files/{name}") == 404, name


def test_photo_in_markdown(base_url: str) -> None:
    from homebase.core.markdown import render_markdown

    def html(text: str) -> str:
        return str(render_markdown(text, lambda link: ("", None)))

    url = f"/files/{'0' * 64}.jpg"
    assert f'<a href="{url}"><img src="{url}" alt="The rack"></a>' in html(
        f"![The rack]({url})"
    )
    assert "&lt;b&gt;" in html(f"![<b>]({url})")
    assert html(f"[![x]({url})](https://example.org)").count("<a ") == 1
    assert "photo" not in html("![x](https://example.org/a.png)")


def test_photo_in_print(base_url: str) -> None:
    url = _send(f"{base_url}/api/files", PNG)["url"]
    gone = f"/files/{'1' * 64}.jpg"
    text = f"![Fuse box]({url})\n\n![Lost label]({gone})"
    from homebase.core.config import db
    from homebase.server.handbook import get_handbook

    _send(f"{base_url}/api/handbook", b"")
    doc = get_handbook()
    assert doc
    content = doc["content"] + [{"type": "markdown", "content": text}]
    db.docs.update(doc["id"], {"content": content})
    try:
        page = urlopen(f"{base_url}/handbook/print").read().decode()
        assert '<img src="data:image/png;base64,' in page
        assert "/files/" not in page
        assert "Fuse box" in page and "Lost label" in page
        assert "Photo missing" in page
        try:
            pdf = urlopen(f"{base_url}/handbook.pdf").read()
        except HTTPError as e:
            assert e.code == 501
            pytest.skip("WeasyPrint is not installed")
        assert b"/Subtype /Image" in pdf
    finally:
        db.docs.update(doc["id"], {"content": doc["content"]})

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from homebase.cli.cli import _text

SERVER = Path(__file__).parents[1] / "src" / "homebase" / "server"


def _status(url: str, method: str = "POST", **headers: str) -> int:
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec_Fetch_Site": "cross-site"},
        {"Sec_Fetch_Site": "same-site"},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
    ],
)
def test_other_sites_cannot_write(base_url: str, headers: dict[str, str]) -> None:
    # The path does not exist: 403 comes from the guard, before routing.
    assert _status(f"{base_url}/no-such-path", "DELETE", **headers) == 403


def test_own_pages_and_tools_can_write(base_url: str) -> None:
    url = f"{base_url}/no-such-path"
    host = base_url.removeprefix("http://")
    assert _status(url) == 404
    assert _status(url, Sec_Fetch_Site="same-origin") == 404
    assert _status(url, Origin=base_url) == 404
    # Behind a TLS proxy that keeps Host.
    assert _status(url, Origin=f"https://{host}") == 404
    assert _status(base_url, "GET", Sec_Fetch_Site="cross-site") == 200


def test_headers(base_url: str) -> None:
    with urllib.request.urlopen(base_url, timeout=5) as response:
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
        assert "Access-Control-Allow-Origin" not in response.headers


def test_pages_are_compressed_and_static_files_revalidate(base_url: str) -> None:
    gzip = {"Accept-Encoding": "gzip"}
    with urllib.request.urlopen(
        urllib.request.Request(f"{base_url}/static/style.css", headers=gzip)
    ) as r:
        assert r.headers["Content-Encoding"] == "gzip"
        assert r.headers["Cache-Control"] == "no-cache"
        etag = r.headers["ETag"]
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(
            urllib.request.Request(
                f"{base_url}/static/style.css", headers=gzip | {"If-None-Match": etag}
            )
        )
    assert e.value.code == 304 and e.value.headers["X-Content-Type-Options"]


def test_no_external_assets(base_url: str) -> None:
    external = re.compile(
        r"""(<(script|link|img|iframe)\b[^>]*\b(src|href)\s*=|url\(|@import)"""
        r"""\s*["']?\s*(https?:)?//""",
        re.IGNORECASE,
    )
    sources = [*SERVER.glob("templates/**/*.html"), SERVER / "static" / "style.css"]
    for path in sources:
        assert not external.search(path.read_text()), path
    with urllib.request.urlopen(base_url, timeout=5) as response:
        page = response.read().decode()
    assert not external.search(page)
    for asset in re.findall(r'(?:src|href)="(/static/[^"]+)"', page):
        assert _status(base_url + asset, "GET") == 200
    assert _status(f"{base_url}/static/InterVariable.woff2", "GET") == 200


def _post(url: str, body: str) -> int:
    request = urllib.request.Request(
        url, data=body.encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as e:
        return e.code


def test_numbers_that_break_pages_are_refused_or_harmless(base_url: str) -> None:
    hosts = f"{base_url}/api/inventory/host"
    for value in ("NaN", "1e999"):
        assert _post(hosts, f'{{"name": "sec-nan", "specs": [{value}]}}') == 422
        assert _post(hosts, f'{{"name": "sec-nan", "extra": {value}}}') == 422
    assert _status(hosts, "GET") == 200

    huge = "1" * 5000
    link = f"[x](homebase://host/{huge}) [y](homebase://document/{huge})"
    body = f'{{"name": "sec-huge", "description": "{link}"}}'
    request = urllib.request.Request(
        hosts, data=body.encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        number = json.load(response)["id"]
    assert _status(f"{base_url}/inventory/host/{number}", "GET") == 200
    assert _status(f"{base_url}/api/inventory/service?port={huge}", "GET") == 200


def test_cli_strips_terminal_commands() -> None:
    assert _text("a\x1b]0;pwn\x07\x9b2J\rb") == "a]0;pwn2Jb"

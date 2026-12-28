"""The side bar and the phone's bottom bar around every page."""

import urllib.request


def _page(url: str | urllib.request.Request) -> str:
    with urllib.request.urlopen(url) as response:
        return str(response.read().decode())


def test_the_current_row_is_marked(base_url: str) -> None:
    page = _page(f"{base_url}/inventory/host")
    assert 'hx-push-url="true" aria-current="page" title="Hosts"' in page
    # A page below a list keeps its row, without claiming to be that page.
    below = _page(f"{base_url}/inventory/host/new")
    assert 'hx-push-url="true" aria-current="true" title="Hosts"' in below
    # The start page's own address is a prefix of every other one.
    assert 'title="Start page"' in below
    assert 'aria-current="true" title="Start page"' not in below


def test_frame_works_as_plain_links(base_url: str) -> None:
    page = _page(f"{base_url}/")
    assert 'href="/inventory/host/new" data-action="new" data-kind="host"' in page
    assert '<a class="search-field" href="/search" data-action="palette">' in page
    assert 'href="#main-content"' in page
    fragment = urllib.request.Request(f"{base_url}/", headers={"HX-Request": "true"})
    assert "sidebar" not in _page(fragment)

"""Printable handbook: one self-contained HTML page, and the same page as a PDF."""

import html
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from markupsafe import Markup

from homebase.core.config import db, schema, templates
from homebase.core.schema import EntityDef
from homebase.server.blocks import (
    long_date,
    query_records,
    record_fields,
    render_block,
    render_blocks,
    validate_block,
)
from homebase.server.files import embed_pictures
from homebase.server.graphics import chart_html
from homebase.server.handbook import count_todos, get_handbook

router = APIRouter()

_STATIC = Path(__file__).parent / "static"
_REFERENCE = re.compile(r"homebase://([\w-]+)/(\d{1,18})(?!\d)")
_STALE_AFTER = 2 * 24 * 3600

_NO_HANDBOOK = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>No handbook yet</title><h1>There is no handbook yet</h1>
<p>Nothing can be printed until one document is marked as the handbook.
<a href="/handbook">Create the handbook</a>.</p></html>"""

_NO_PDF = """This server cannot make PDF files yet.

To fix it, install the PDF extra:  pip install "homebase-server[pdf]"
It also needs the Pango library, for example:  apt install libpango-1.0-0 libpangoft2-1.0-0

Without it you can still print: open /handbook/print and choose "Print" or
"Save as PDF" in your web browser.
"""


# Charts that list records by name, unlike those that only count them.
_NAMING_CHARTS = ("timeline", "lifecycle", "map")


def _references(doc: dict) -> tuple[set[tuple[str, int]], set[int]]:
    """(records, document ids) the document points at."""
    texts = list(doc.get("related_entities", []))
    records: set[tuple[str, int]] = set()
    for item in doc.get("content", []):
        if item.get("type") == "markdown":
            texts.append(item.get("content", ""))
        elif item.get("type") == "field":
            texts.append(item.get("ref", ""))
        elif item.get("type") == "query":
            try:
                rows = query_records(validate_block(item))
            except ValueError:  # the schema changed since the block was saved
                continue
            records.update((item["entity"], row["id"]) for row in rows)
        elif item.get("type") == "chart" and item.get("form") in _NAMING_CHARTS:
            # Drawing it asks for a link per name; those are the records it shows.
            try:
                chart_html(validate_block(item), lambda *ref: records.add(ref))
            except ValueError:
                continue
        elif item.get("type") == "connections":
            render_block(item, lambda *ref: records.add(ref))
    documents = set()
    for kind, number in _REFERENCE.findall(" ".join(map(str, texts))):
        if kind in schema.entities:
            records.add((kind, int(number)))
        elif kind == "document":
            documents.add(int(number))
    return records, documents


def _records(wanted: set[tuple[str, int]]) -> list[tuple[EntityDef, list[dict]]]:
    """The records that still exist, by type (schema order), then by name."""
    groups = []
    for kind, entity in schema.entities.items():
        rows = [db.table(kind).get(n) for k, n in wanted if k == kind]
        found = sorted(
            (row for row in rows if row is not None),
            key=lambda r: (str(r.get(entity.display_field, "")).lower(), r["id"]),
        )
        if found:
            groups.append((entity, found))
    return groups


def _collected(now: float) -> list[dict]:
    rows = []
    for sync in sorted(db.syncs.all(), key=lambda s: (s["host"], s["source"])):
        when = datetime.fromtimestamp(sync["last_synced"])
        rows.append(
            {
                "host": sync["host"],
                "source": sync["source"],
                "when": f"{long_date(when)}, {when:%H:%M}",
                "stale": now - sync["last_synced"] > _STALE_AFTER,
            }
        )
    return rows


def _paper_links(page: str) -> str:
    """Links that work on paper or in a saved file, and nothing else.

    Links into the server become plain text. External links whose text already
    is the address get class "bare", so the address is not printed twice.
    """
    anchors = set(re.findall(r'\sid="([^"]+)"', page))

    def clean(url: str) -> str:
        return unquote(html.unescape(url)).removeprefix("mailto:")

    def fix(match: re.Match[str]) -> str:
        url, rest, text = match.groups()
        if url.startswith("#"):
            return match[0] if url[1:] in anchors else text
        if not url.startswith(("http://", "https://", "mailto:", "tel:")):
            return text
        address, shown = clean(url), clean(text)
        if url.startswith("tel:"):  # "+49 170 12" and tel:+4917012 are the same
            address, shown = (
                re.sub(r"[\s()/.-]", "", s.removeprefix("tel:"))
                for s in (address, shown)
            )
        bare = ' class="bare"' if address == shown else ""
        return f'<a href="{url}"{rest}{bare}>{text}</a>'

    return re.sub(r'<a href="([^"]*)"([^>]*)>(.*?)</a>', fix, page, flags=re.S)


def render_print_html() -> str | None:
    """The handbook and what it points at, as one page. None without a handbook."""
    handbook = get_handbook()
    if handbook is None:
        return None
    wanted, document_ids = _references(handbook)
    groups = _records(wanted)
    included = {(entity.name, r["id"]) for entity, rows in groups for r in rows}
    links = {f"homebase://{kind}/{number}" for kind, number in included}
    documents = sorted(
        (
            d
            for d in db.docs.all()
            if d["id"] != handbook["id"]
            and (
                d["id"] in document_ids
                or links.intersection(d.get("related_entities", []))
            )
        ),
        key=lambda d: (d["title"].lower(), d["id"]),
    )
    document_ids = {d["id"] for d in documents}

    def href(kind: str, number: int) -> str | None:
        if (kind, number) in included:
            return f"#record-{kind}-{number}"
        if kind == "document":
            if number == handbook["id"]:
                return "#handbook"
            if number in document_ids:
                return f"#document-{number}"
        return None

    # The handbook's own headings belong in the table of contents.
    parts: list[tuple[str, Markup]] = []

    def number_heading(match: re.Match[str]) -> str:
        level, title = match.groups()
        anchor = f"part-{len(parts) + 1}"
        parts.append((anchor, Markup(re.sub(r"<[^>]+>", "", title))))
        return f'<h{level} id="{anchor}">{title}</h{level}>'

    body = [
        Markup(re.sub(r"<h([12])>(.*?)</h\1>", number_heading, block, flags=re.S))
        for block in render_blocks(handbook, href)
    ]

    records = [
        (
            entity,
            [
                {
                    "anchor": f"record-{entity.name}-{r['id']}",
                    "name": r.get(entity.display_field, f"#{r['id']}"),
                    "fields": record_fields(entity, r, href),
                    "technical": record_fields(entity, r, href, technical=True),
                    "missing": long_date(datetime.fromtimestamp(since))
                    if (since := r.get("_source", {}).get("missing_since"))
                    else None,
                }
                for r in rows
            ],
        )
        for entity, rows in groups
    ]

    now = time.time()
    page = templates.env.get_template("handbook/print.html").render(
        css=Markup(
            # Chart styles first, so that print.css can adjust them.
            "".join(
                (_STATIC / name).read_text(encoding="utf-8")
                for name in ("graphics.css", "print.css")
            )
        ),
        exported=long_date(datetime.fromtimestamp(now)),
        handbook=handbook,
        body=body,
        todos=count_todos(handbook),
        parts=parts,
        documents=[(d, render_blocks(d, href)) for d in documents],
        records=records,
        collected=_collected(now),
    )
    return embed_pictures(_paper_links(page))


def _pdf(page: str) -> bytes:
    """Raises ImportError or OSError when WeasyPrint or Pango is not installed."""
    from weasyprint import HTML  # type: ignore[import-untyped]
    from weasyprint.urls import URLFetcher  # type: ignore[import-untyped]

    # Document text is untrusted and there is no login: the server must not
    # fetch internal addresses or local files because a picture points there.
    fetcher = URLFetcher(allowed_protocols={"data"}, allow_redirects=False)
    return HTML(string=page, url_fetcher=fetcher).write_pdf()


@router.get("/handbook/print", response_class=HTMLResponse)
def handbook_print():
    page = render_print_html()
    if page is None:
        return HTMLResponse(_NO_HANDBOOK, 404)
    return HTMLResponse(page)


@router.get("/handbook.pdf")
def handbook_pdf():
    page = render_print_html()
    if page is None:
        return HTMLResponse(_NO_HANDBOOK, 404)
    try:
        pdf = _pdf(page)
    except ImportError, OSError:
        return PlainTextResponse(_NO_PDF, 501)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="handbook.pdf"'},
    )


def _export_row() -> dict | None:
    return next((r for r in db.meta.all() if r.get("key") == "last_export"), None)


def last_export() -> float | None:
    """When the handbook was last saved outside the server."""
    row = _export_row()
    return row["at"] if row else None


@router.post("/api/export/recorded")
def record_export():
    with db.lock:
        entry = {"key": "last_export", "at": time.time()}
        if row := _export_row():
            db.meta.update(row["id"], entry)
        else:
            db.meta.create(entry)
    return {"success": True}

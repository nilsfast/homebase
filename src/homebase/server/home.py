"""Start page: the handbook, then a report of all checks."""

import time

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from homebase.core.config import db, schema, templates
from homebase.server.checks import current, headline
from homebase.server.helpers import _base_context, _row, ago

router = APIRouter()

SHOW_NAMES = 5


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    now = time.time()
    context = _base_context(request=request)
    records = {name: db.table(name).all() for name in context["sidebar_entities"]}
    docs = db.docs.all()
    checks = current()

    recent = sorted(
        (
            (r["_updated"], name, r)
            for name, items in records.items()
            for r in items
            if r.get("_updated")
        ),
        key=lambda item: item[0],
        reverse=True,
    )[:SHOW_NAMES]

    return templates.TemplateResponse(
        request,
        "home.html",
        {
            **context,
            "first_start": not (docs or db.syncs.all() or any(records.values())),
            "collectors": list(schema.collectors),
            "has_handbook": any(d.get("handbook") for d in docs),
            "checks": checks,
            "headline": headline(checks),
            "urgent": [task for check in checks for task in check.urgent],
            "show": SHOW_NAMES,
            "recent": [_row(name, r, when=ago(ts, now)) for ts, name, r in recent],
        },
    )

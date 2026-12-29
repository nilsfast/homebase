import os
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from homebase.core.config import DB_PATH, checkpoints, schema
from homebase.core.db import StorageError

from homebase.server import auth

from homebase.server.checks import router as checks_router
from homebase.server.inventory import router as inventory_router
from homebase.server.docs import router as document_router
from homebase.server.export import router as export_router
from homebase.server.files import router as files_router
from homebase.server.graph import router as graph_router
from homebase.server.graphics import router as graphics_router
from homebase.server.handbook import router as handbook_router
from homebase.server.home import router as home_router
from homebase.server.settings import router as settings_router
from homebase.server.network import router as network_router
from homebase.server.sync import router as sync_router
from homebase.server.timeline import router as timeline_router
from homebase.server.trash import router as trash_router


auth.start(DB_PATH)
app = FastAPI(title="homebase", version=version("homebase-server"))


def _cross_site(request: Request) -> bool:
    """Whether a browser says this request was started by another website."""
    if site := request.headers.get("sec-fetch-site"):
        return site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    # Neither header: not a browser (CLI, curl, cron).
    return bool(origin) and urlsplit(origin).netloc != request.headers.get("host")


# The browser must not be usable against us by other sites (the login's forms too),
# and nobody gets past here without what auth.check() asks for.
@app.middleware("http")
async def guard(request: Request, call_next):
    writes = request.method not in ("GET", "HEAD", "OPTIONS")
    path = request.scope["path"]
    response: Response
    if writes and _cross_site(request):
        response = PlainTextResponse("Request from another website refused.", 403)
    elif refused := await run_in_threadpool(auth.check, request):
        response = refused
    else:
        # The state before the first change of a day is kept.
        if writes and path not in ("/login", "/setup", "/logout"):
            await run_in_threadpool(checkpoints.daily)
        response = await call_next(request)
        if request.state.renew and path != "/logout":
            auth.set_cookie(request, response, request.state.renew)
    if path.startswith("/static/"):
        # Ask every time (cheap, by ETag): old scripts must not outlive an update.
        response.headers["Cache-Control"] = "no-cache"
    elif auth.enabled:  # nothing behind the login stays in a cache
        response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


@app.exception_handler(StorageError)
def storage_error(request: Request, e: StorageError):
    detail = f"Could not save ({e.strerror}: {e.filename}). Nothing was changed."
    return JSONResponse({"detail": detail}, 500)


# Pages are mostly repeated markup. Level 1: the default, 9, costs several times more.
app.add_middleware(GZipMiddleware, compresslevel=1)

# Optional, against DNS rebinding: the names under which homebase may be opened.
if hosts := os.environ.get("HOMEBASE_ALLOWED_HOSTS"):
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[h.strip() for h in hosts.split(",")]
        + ["localhost", "127.0.0.1"],
    )
app.mount(
    "/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static"
)
app.include_router(inventory_router)
app.include_router(document_router)
app.include_router(files_router)
app.include_router(home_router)
app.include_router(checks_router)
app.include_router(handbook_router)
app.include_router(export_router)
app.include_router(sync_router)
app.include_router(graphics_router)
app.include_router(graph_router)
app.include_router(network_router)
app.include_router(trash_router)
app.include_router(timeline_router)
app.include_router(auth.router)  # before /settings/{page}
app.include_router(settings_router)


@app.get("/api/schema")
def get_schema():
    return schema.to_dict()

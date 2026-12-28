"""Photos: stored once, named after their content, served as they are.

The one place where homebase serves files. A login has to cover both routes.
"""

import base64
import hashlib
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from homebase.core.config import DB_PATH
from homebase.core.db import StorageError, replace_file
from homebase.core.markdown import PHOTO

router = APIRouter()

# ponytail: unused pictures stay, as checkpoints and recently deleted texts may
# still show them. Deleting them needs a search through all of those.
FOLDER = DB_PATH.parent / "files"
MAX_BYTES = 10 * 1024 * 1024
TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}
_IMG = re.compile(rf'<img src="{PHOTO.pattern}" alt="([^"]*)">')


def image_type(data: bytes) -> str | None:
    """The extension, decided by the first bytes only. SVG is not a picture here."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return None


def _store(data: bytes, extension: str) -> str:
    name = f"{hashlib.sha256(data).hexdigest()}.{extension}"
    path = FOLDER / name
    if not path.exists():  # the name says what is in it, so it never changes
        try:
            FOLDER.mkdir(exist_ok=True)
            replace_file(path, data)
        except OSError as e:
            raise StorageError(e.errno, e.strerror, str(path)) from e
    return name


@router.post("/api/files")
async def upload(request: Request):
    """The body is the picture itself."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "The picture is larger than 10 MB.")
    extension = image_type(bytes(data[:12]))
    if extension is None:
        raise HTTPException(415, "Only JPEG, PNG, WebP and GIF pictures.")
    name = await run_in_threadpool(_store, bytes(data), extension)
    return {"url": f"/files/{name}"}


@router.get("/files/{name}")
def picture(name: str):
    # Only names we made ourselves ever become part of a path.
    match = PHOTO.fullmatch(f"/files/{name}")
    if match is None or not (FOLDER / name).is_file():
        raise HTTPException(404, "Picture not found")
    return FileResponse(
        FOLDER / name,
        media_type=TYPES[name.rpartition(".")[2]],
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


def embed_pictures(page: str) -> str:
    """Put the pictures into the page itself, for paper and the saved file."""

    def data_url(match: re.Match[str]) -> str:
        name, alt = match.groups()
        try:
            data = (FOLDER / name).read_bytes()
        except OSError:
            return '<span class="photo-missing">Photo missing</span>'
        kind = TYPES[name.rpartition(".")[2]]
        return f'<img src="data:{kind};base64,{base64.b64encode(data).decode()}" alt="{alt}">'

    return _IMG.sub(data_url, page)

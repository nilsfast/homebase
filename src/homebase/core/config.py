import os
from pathlib import Path

from fastapi.templating import Jinja2Templates

from homebase.core.checkpoints import (
    Checkpoints,
    parse_schema,
    writable,
    write_schema,
)
from homebase.core.db import Database
from homebase.core.schema import Schema, SchemaError

SCHEMA_PATH = Path(os.environ.get("HOMEBASE_SCHEMA_PATH", "schema.yaml"))
DB_PATH = Path(os.environ.get("HOMEBASE_DB_PATH", "data/db.json"))
HOST = os.environ.get("HOMEBASE_HOST", "127.0.0.1")
PORT = int(os.environ.get("HOMEBASE_PORT", "8000"))


try:
    schema = Schema.from_file(SCHEMA_PATH)
except SchemaError as error:  # one line for the owner instead of a traceback
    raise SystemExit(f"homebase: schema error: {error}") from None
db = Database(DB_PATH)
checkpoints = Checkpoints(db, DB_PATH, schema, SCHEMA_PATH)
templates = Jinja2Templates(
    directory=Path(__file__).parent.parent / "server" / "templates"
)


def schema_writable() -> bool:
    return writable(SCHEMA_PATH)


def schema_text() -> str:
    return SCHEMA_PATH.read_text(encoding="utf-8")


def save_schema(text: str) -> None:
    """Check, write and use a new schema. SchemaError or StorageError: no change."""
    new = parse_schema(text, is_json=SCHEMA_PATH.suffix == ".json")
    with db.lock:
        write_schema(SCHEMA_PATH, text)
        # In place: every module imported the `schema` object by name.
        schema.__dict__ = new.__dict__

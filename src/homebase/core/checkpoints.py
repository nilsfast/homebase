"""Earlier states of the database and schema, as plain files next to the database.

One folder per checkpoint, so it can also be copied back by hand.
"""

import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from typing import Any, NamedTuple

from homebase.core.db import Database, StorageError, replace_file
from homebase.core.schema import Schema, SchemaError

KEEP = 30  # automatic checkpoints per group; hand-made ones are never dropped
_GROUPS = (("daily",), ("schema", "restore"))
_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}", re.ASCII)
_log = logging.getLogger(__name__)


class NotFound(KeyError):
    """There is no checkpoint with this id."""


class Damaged(ValueError):
    """A checkpoint whose files cannot be used."""


class Restored(NamedTuple):
    before: str  # checkpoint of the state that was replaced, for undo
    schema_restored: bool  # False: it differs, but the schema file is read-only


def parse_schema(text: str, *, is_json: bool = False) -> Schema:
    """A schema that is fit to be put into use while the server runs."""
    schema = Schema.from_text(text, is_json=is_json)
    try:
        json.dumps(schema.to_dict(), allow_nan=False)  # GET /api/schema must still work
    except (TypeError, ValueError, RecursionError) as e:
        raise SchemaError(f"the schema holds a value that cannot be used: {e}") from e
    return schema


def writable(path: Path) -> bool:
    return os.access(path.resolve(), os.W_OK)


def _overwrite(path: Path, data: bytes) -> None:
    with path.open("r+b") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def write_schema(path: Path, content: str | bytes) -> None:
    """Replace the schema file, or else write into it. StorageError: unchanged."""
    path = path.resolve()  # keep a symlinked schema a symlink
    data = content.encode() if isinstance(content, str) else content
    try:
        if not writable(path):  # replacing would get around the file's own mode
            raise PermissionError(13, "the schema file is read-only")
        try:
            replace_file(path, data)
        except OSError:
            # A single file mounted into a container cannot be replaced (EBUSY).
            old = path.read_bytes()
            try:
                _overwrite(path, data)
            except OSError:
                with suppress(OSError):
                    _overwrite(path, old)
                raise
    except OSError as e:
        raise StorageError(e.errno, e.strerror, str(path)) from e


def _is_tables(data: Any) -> bool:
    """Whether data has the layout of a database: tables of numbered rows."""
    return isinstance(data, dict) and all(
        isinstance(table, dict)
        and all(k.isdecimal() and isinstance(row, dict) for k, row in table.items())
        for table in data.values()
    )


class Checkpoints:
    def __init__(self, db: Database, db_path: Path, schema: Schema, schema_path: Path):
        self.folder = db_path.parent / "checkpoints"
        self._db = db
        self._db_path = db_path
        self._schema = schema
        self._schema_path = schema_path
        self._is_json = schema_path.suffix == ".json"
        self._schema_name = "schema.json" if self._is_json else "schema.yaml"
        self._day: date | None = None  # the last day known to have its checkpoint
        self._day_lock = threading.Lock()

    def create(self, reason: str, name: str = "") -> str:
        """Keep the present state: "daily", "schema", "restore" or "manual".

        Returns the newest id instead if nothing changed since, except for manual.
        """
        with self._db.lock:
            return self._create(reason, name)

    def daily(self) -> None:
        """Make today's checkpoint unless there is one. Never stops a save."""
        today = date.today()
        if self._day == today:
            return
        with self._day_lock:
            if self._day == today or not self._db_path.exists():
                return
            try:
                if not any(
                    c["reason"] == "daily" and date.fromtimestamp(c["at"]) == today
                    for c in self.listing()
                ):
                    self.create("daily")
            except OSError:
                _log.exception("no daily checkpoint could be made")
                return
            self._day = today

    def listing(self) -> list[dict]:
        """Newest first: {id, at, reason, name}. Damaged ones are left out."""
        found = []
        for folder in self.folder.glob("*"):
            if not _ID.fullmatch(folder.name):
                continue
            try:
                info = json.loads((folder / "info.json").read_bytes())
                at = float(info["at"])
                date.fromtimestamp(at)  # raises for a time no page could show
                found.append(
                    {
                        "id": folder.name,
                        "at": at,
                        "reason": str(info["reason"]),
                        "name": str(info.get("name", "")),
                    }
                )
            except Exception:  # whatever is wrong with it, the others are shown
                _log.warning("damaged checkpoint %s", folder, exc_info=True)
        # Ids only count seconds, so the time decides.
        return sorted(found, key=lambda c: (c["at"], c["id"]), reverse=True)

    def read(self, checkpoint_id: str) -> tuple[dict, str]:
        """The database and the schema text of a checkpoint."""
        folder = self._folder_of(checkpoint_id)
        try:
            data = json.loads((folder / "db.json").read_bytes())
            text = (folder / self._schema_name).read_text(encoding="utf-8")
        except (OSError, ValueError, RecursionError) as e:
            raise Damaged(f"checkpoint {checkpoint_id} cannot be read: {e}") from e
        if not _is_tables(data):
            raise Damaged(f"checkpoint {checkpoint_id} does not hold a database")
        return data, text

    def restore(self, checkpoint_id: str) -> Restored:
        """Put database and schema back, after keeping the present state."""
        with self._db.lock:
            data, text = self.read(checkpoint_id)
            try:
                new = parse_schema(text, is_json=self._is_json)
            except SchemaError as e:
                raise Damaged(f"checkpoint {checkpoint_id}: {e}") from e
            before = self._create("restore", "", keep=checkpoint_id)
            wanted = (self._folder_of(checkpoint_id) / self._schema_name).read_bytes()
            old = self._schema_path.read_bytes()
            old_state = self._schema.__dict__
            differs = wanted != old
            write = differs and writable(self._schema_path)
            if write:
                write_schema(self._schema_path, wanted)
                self._schema.__dict__ = new.__dict__
            try:
                self._db.replace_all(data)
            except BaseException:
                if write:  # not validated: it may have been broken by hand
                    self._schema.__dict__ = old_state
                    write_schema(self._schema_path, old)
                raise
            return Restored(before, write or not differs)

    def delete(self, checkpoint_id: str) -> None:
        with self._db.lock:
            self._remove(self._folder_of(checkpoint_id))

    def _folder_of(self, checkpoint_id: str) -> Path:
        # The id comes from outside: check it before it becomes part of a path.
        if _ID.fullmatch(checkpoint_id):
            folder = self.folder / checkpoint_id
            if folder.is_dir():
                return folder
        raise NotFound(checkpoint_id)

    def _create(self, reason: str, name: str, keep: str = "") -> str:
        """create() while holding the lock; `keep` survives the clean-up."""
        try:
            try:
                data = self._db_path.read_bytes() or b"{}"
            except FileNotFoundError:
                data = b"{}"
            schema = self._schema_path.read_bytes()
            files = {"db.json": data, self._schema_name: schema}
            existing = self.listing()
            if reason != "manual" and existing:
                newest = existing[0]["id"]
                if self._holds(self.folder / newest, files):
                    return newest
            self.folder.mkdir(parents=True, exist_ok=True)
            for leftover in self.folder.glob(".tmp-*"):
                shutil.rmtree(leftover, ignore_errors=True)
            at = time.time()
            info = {"at": at, "reason": reason, "name": name}
            files["info.json"] = json.dumps(info).encode()
            tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.folder))
            try:
                for filename, content in files.items():
                    replace_file(tmp / filename, content)
                stamp = datetime.fromtimestamp(at)
                new_id = f"{stamp:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
                tmp.rename(self.folder / new_id)
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
        except OSError as e:
            raise StorageError(e.errno, e.strerror, str(self.folder)) from e
        self._prune({new_id, keep})
        return new_id

    def _holds(self, folder: Path, files: dict[str, bytes]) -> bool:
        try:
            return all((folder / n).read_bytes() == c for n, c in files.items())
        except OSError:
            return False

    def _prune(self, keep: set[str]) -> None:
        existing = self.listing()
        for reasons in _GROUPS:
            group = [c["id"] for c in existing if c["reason"] in reasons]
            for old in group[KEEP:]:
                if old not in keep:
                    with suppress(OSError):  # the new checkpoint is made either way
                        self._remove(self.folder / old)

    def _remove(self, folder: Path) -> None:
        # Renamed first: a half-removed checkpoint must not be listed.
        doomed = folder.with_name(f".tmp-{folder.name}")
        folder.rename(doomed)
        shutil.rmtree(doomed, ignore_errors=True)

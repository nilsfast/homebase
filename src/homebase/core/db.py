import glob
import json
import os
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Iterable

from tinydb import TinyDB
from tinydb.storages import Storage
from tinydb.table import Document


def _with_id(doc: Document) -> dict:
    return dict(doc) | {"id": doc.doc_id}


# Attribute on Database -> table name. Entity tables use the entity's own name.
BUILTIN_TABLES = {"docs": "_documents", "syncs": "_syncs", "meta": "_meta"}


class StorageError(OSError):
    """The database could not be written. The old file is still complete."""


class AtomicJSONStorage(Storage):
    """Replaces the file in one step, so a crash leaves the old or the new data."""

    def __init__(self, path: Path):
        self._path = Path(path).resolve()  # keep a symlinked database a symlink
        # Left behind when the process was killed in the middle of a write.
        for tmp in self._path.parent.glob(f".{glob.escape(self._path.name)}.*.tmp"):
            with suppress(OSError):
                tmp.unlink()

    def read(self) -> dict[str, dict[str, Any]] | None:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        return json.loads(text) if text else None

    def write(self, data: dict[str, dict[str, Any]]) -> None:
        try:
            self._replace(data)
        except OSError as e:
            raise StorageError(e.errno, e.strerror, str(self._path)) from e

    def _replace(self, data: dict[str, dict[str, Any]]) -> None:
        fd, tmp = tempfile.mkstemp(
            dir=self._path.parent, prefix=f".{self._path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            if self._path.exists():
                os.chmod(tmp, self._path.stat().st_mode)
            os.replace(tmp, self._path)
        except BaseException:
            os.unlink(tmp)
            raise


class TableService:
    def __init__(self, db: TinyDB, entity_type: str, lock: threading.RLock):
        self._db = db
        self._entity_type = entity_type
        self._lock = lock

    def all(self) -> list[dict]:
        with self._lock:
            return [_with_id(d) for d in self._db.table(self._entity_type).all()]

    def get(self, doc_id: int) -> dict | None:
        with self._lock:
            doc = self._db.table(self._entity_type).get(doc_id=doc_id)
        if doc is None or isinstance(doc, list):
            return None
        return _with_id(doc)

    def search(self, predicate: Callable) -> list[dict]:
        return [d for d in self.all() if predicate(d)]

    def create(self, doc: dict) -> int:
        doc = {k: v for k, v in doc.items() if v is not None and k != "id"}
        with self._lock:
            table = self._db.table(self._entity_type)
            # TinyDB continues from the highest id in the file, so after a restart
            # it would hand out a deleted id again, and old links would silently
            # point to the new record.
            if mark := self._deleted_mark():
                highest = max((d.doc_id for d in table.all()), default=0)
                doc = Document(doc, doc_id=max(mark["last_id"], highest) + 1)
            return table.insert(doc)

    def _deleted_mark(self) -> Document | None:
        """The _meta row with the highest id ever deleted from this table."""
        rows = self._db.table(BUILTIN_TABLES["meta"]).all()
        return next((r for r in rows if r.get("last_id_of") == self._entity_type), None)

    def update(self, doc_id: int, doc: dict) -> None:
        """Merge into the stored record. A key set to None is removed."""
        self.update_many({doc_id: doc})

    def update_many(self, changes: dict[int, dict]) -> None:
        """Like update() for several records, with a single write of the file."""
        if not changes:
            return
        # TinyDB calls merge() once per id, in the order of doc_ids.
        pending = iter(changes.values())

        def merge(stored) -> None:
            for key, value in next(pending).items():
                if key == "id":
                    continue
                if value is None:
                    stored.pop(key, None)
                else:
                    stored[key] = value

        with self._lock:
            self._db.table(self._entity_type).update(merge, doc_ids=list(changes))

    def delete(self, doc_id: int) -> None:
        with self._lock:
            table = self._db.table(self._entity_type)
            if not table.contains(doc_id=doc_id):
                return  # somebody else was faster
            meta = self._db.table(BUILTIN_TABLES["meta"])
            row = {"last_id_of": self._entity_type, "last_id": doc_id}
            mark = self._deleted_mark()
            if mark is None:
                meta.insert(row)
            elif doc_id > mark["last_id"]:
                meta.update(row, doc_ids=[mark.doc_id])
            table.remove(doc_ids=[doc_id])


class Database:
    # Built-in tables, see BUILTIN_TABLES
    docs: TableService
    syncs: TableService
    meta: TableService

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = TinyDB(path, storage=AtomicJSONStorage)
        # Every operation takes this lock. Hold it yourself (`with db.lock:`)
        # around a read followed by a write that depends on it.
        # ponytail: protects one process; the server must be the only writer.
        self.lock = threading.RLock()
        for attribute, table in BUILTIN_TABLES.items():
            setattr(self, attribute, self.table(table))

    def table(self, entity_type: str) -> TableService:
        return TableService(self._db, entity_type, self.lock)

    def counts(self, entity_names: Iterable[str]) -> dict[str, int]:
        with self.lock:
            return {name: len(self._db.table(name)) for name in entity_names}

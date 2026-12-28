import errno
import glob
import json
import os
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Iterable

from tinydb import TinyDB
from tinydb.storages import Storage
from tinydb.table import Document


# Attribute on Database -> table name. Entity tables use the entity's own name.
BUILTIN_TABLES = {
    "docs": "_documents",
    "syncs": "_syncs",
    "meta": "_meta",
    "trash": "_trash",
    "events": "_events",
}

TRASH_SECONDS = 30 * 24 * 3600  # how long a deleted row can be restored


class StorageError(OSError):
    """The database could not be written. The old file is still complete."""


def replace_file(path: Path, content: str | bytes) -> None:
    """Write through a temp file, so a crash leaves the old or the new content."""
    data = content.encode() if isinstance(content, str) else content
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            os.chmod(tmp, path.stat().st_mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


class AtomicJSONStorage(Storage):
    """Replaces the file in one step, so a crash leaves the old or the new data."""

    def __init__(self, path: Path):
        self._path = Path(path).resolve()  # keep a symlinked database a symlink
        # Left behind when the process was killed in the middle of a write.
        for tmp in self._path.parent.glob(f".{glob.escape(self._path.name)}.*.tmp"):
            with suppress(OSError):
                tmp.unlink()
        self._parsed: dict[str, dict[str, Any]] | None = None
        self._stamp: tuple[int, int, int] | None = None

    def parsed(self) -> dict[str, dict[str, Any]] | None:
        """The content of the file, parsed only when the file has changed.

        Shared by all readers: hand out copies of rows, never the rows themselves.
        """
        try:
            stat = self._path.stat()
            stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if stamp != self._stamp:
                text = self._path.read_text(encoding="utf-8")
                self._parsed = json.loads(text) if text else None
                self._stamp = stamp
        except FileNotFoundError:
            return None
        return self._parsed

    def read(self) -> dict[str, dict[str, Any]] | None:
        """What TinyDB reads before a write. It changes the rows it gets, so it gets
        copies: a failed write must not change what later reads see.
        """
        parsed = self.parsed()
        if parsed is None:
            return None
        return {
            table: {row_id: dict(row) for row_id, row in rows.items()}
            for table, rows in parsed.items()
        }

    def write(self, data: dict[str, dict[str, Any]]) -> None:
        try:
            replace_file(self._path, json.dumps(data, ensure_ascii=False))
        except OSError as e:
            raise StorageError(e.errno, e.strerror, str(self._path)) from e
        except ValueError as e:  # half a surrogate pair cannot be encoded
            raise StorageError(errno.EINVAL, str(e), str(self._path)) from e


class TableService:
    def __init__(self, db: TinyDB, entity_type: str, lock: threading.RLock):
        self._db = db
        self._entity_type = entity_type
        self._lock = lock

    # Reads go past TinyDB, which copies every table for each lookup. Values inside
    # a row are shared between reads; replace them, never edit them.

    def _rows(self) -> dict[str, dict]:
        """The stored rows by id. Hold the lock, and copy what leaves this class."""
        tables = self._db.storage.parsed()  # type: ignore[attr-defined]
        return (tables or {}).get(self._entity_type, {})

    def all(self) -> list[dict]:
        with self._lock:
            return [row | {"id": int(i)} for i, row in self._rows().items()]

    def get(self, doc_id: int) -> dict | None:
        with self._lock:
            row = self._rows().get(str(doc_id))
            return None if row is None else row | {"id": doc_id}

    def search(self, predicate: Callable) -> list[dict]:
        return [d for d in self.all() if predicate(d)]

    def create(self, doc: dict) -> int:
        return self.create_many([doc])[0]

    def create_many(self, docs: list[dict]) -> list[int]:
        """Like create() for several records, with a single write of the file."""
        docs = [
            {k: v for k, v in doc.items() if v is not None and k != "id"}
            for doc in docs
        ]
        with self._lock:
            table = self._db.table(self._entity_type)
            # TinyDB continues from the highest id in the file, so after a restart
            # it would hand out a deleted id again, and old links would silently
            # point to the new record.
            if mark := self._deleted_mark():
                highest = max(map(int, self._rows()), default=0)
                start = max(mark["last_id"], highest) + 1
                docs = [Document(d, doc_id=i) for i, d in enumerate(docs, start)]
            return table.insert_multiple(docs)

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
            doc = table.get(doc_id=doc_id)
            if doc is None or isinstance(doc, list):
                return  # somebody else was faster
            self._keep(doc_id, dict(doc))
            meta = self._db.table(BUILTIN_TABLES["meta"])
            row = {"last_id_of": self._entity_type, "last_id": doc_id}
            mark = self._deleted_mark()
            if mark is None:
                meta.insert(row)
            elif doc_id > mark["last_id"]:
                meta.update(row, doc_ids=[mark.doc_id])
            table.remove(doc_ids=[doc_id])

    def remove_many(self, doc_ids: list[int]) -> None:
        """Remove for good, without the trash. Not the newest: ids are reused then."""
        if doc_ids:
            with self._lock:
                self._db.table(self._entity_type).remove(doc_ids=doc_ids)

    def _keep(self, doc_id: int, record: dict) -> None:
        """Copy a row into the trash, dropping what expired. Hold the lock."""
        trash = self._db.table(BUILTIN_TABLES["trash"])
        now = time.time()
        key = (self._entity_type, doc_id)
        trash.remove(
            lambda r: r["at"] < now - TRASH_SECONDS or (r["table"], r["id"]) == key
        )
        trash.insert(
            {"table": self._entity_type, "id": doc_id, "at": now, "record": record}
        )

    def restore(self, doc_id: int, without: Iterable[str] = ()) -> bool:
        """Bring a deleted row back under its old id, minus the `without` keys.

        False if there is nothing to restore. Never overwrites a row.
        """
        with self._lock:
            trash = self._db.table(BUILTIN_TABLES["trash"])
            table = self._db.table(self._entity_type)
            oldest = time.time() - TRASH_SECONDS
            row = next(
                (
                    r
                    for r in trash.all()
                    if (r["table"], r["id"]) == (self._entity_type, doc_id)
                    and r["at"] >= oldest
                ),
                None,
            )
            if row is None or table.contains(doc_id=doc_id):
                return False
            record = {k: v for k, v in row["record"].items() if k not in without}
            table.insert(Document(record, doc_id=doc_id))
            trash.remove(doc_ids=[row.doc_id])
            return True


class Database:
    # Built-in tables, see BUILTIN_TABLES
    docs: TableService
    syncs: TableService
    meta: TableService
    trash: TableService  # deleted rows, see TableService.restore
    events: TableService  # the timeline, see server/timeline.py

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

    def replace_all(self, data: dict[str, dict[str, Any]]) -> None:
        """Put every table in place at once, in a single write of the file."""
        with self.lock:
            self._db.storage.write(data)
            # A cached Table remembers its next id, which may be taken in `data`.
            self._db._tables.clear()

    def deleted(self) -> list[dict]:
        """What can still be restored, newest first: {table, id, at, record}."""
        oldest = time.time() - TRASH_SECONDS
        with self.lock:  # raw rows: their "id" is the deleted record's
            rows = [dict(r) for r in self.trash._rows().values() if r["at"] >= oldest]
        return sorted(rows, key=lambda r: r["at"], reverse=True)

    def purge(
        self, key: tuple[str, int] | None = None, before: float = float("inf")
    ) -> int:
        """Delete for good: one (table, id), or everything deleted up to `before`.

        The id stays used up (see TableService.create). Returns how many rows went.
        """
        with self.lock:
            trash = self._db.table(BUILTIN_TABLES["trash"])
            return len(
                trash.remove(
                    lambda r: (
                        r["at"] <= before
                        and (key is None or (r["table"], r["id"]) == key)
                    )
                )
            )

    def counts(self, entity_names: Iterable[str]) -> dict[str, int]:
        with self.lock:
            tables = self._db.storage.parsed() or {}  # type: ignore[attr-defined]
            return {name: len(tables.get(name, ())) for name in entity_names}

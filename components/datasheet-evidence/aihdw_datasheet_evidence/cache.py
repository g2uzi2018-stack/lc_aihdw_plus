"""Optional PDF caches with a disk-free default."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path
from typing import Protocol


TTL_PDF = 30 * 86400


class PdfCache(Protocol):
    """The deliberately tiny cache seam used by the downloader."""

    def get_cached_pdf(self, url: str) -> bytes | None: ...

    def cache_pdf(self, url: str, data: bytes) -> None: ...

    def delete_cached_pdf(self, url: str) -> None: ...


class NullPdfCache:
    """No-op cache for callers that require zero persistence."""

    def get_cached_pdf(self, _url: str) -> bytes | None:
        return None

    def cache_pdf(self, _url: str, _data: bytes) -> None:
        return None

    def delete_cached_pdf(self, _url: str) -> None:
        return None


class MemoryPdfCache:
    """Process-local cache; it never opens or writes a file."""

    def __init__(self) -> None:
        self._values: dict[str, bytes] = {}

    def get_cached_pdf(self, url: str) -> bytes | None:
        value = self._values.get(url.strip())
        return bytes(value) if value is not None else None

    def cache_pdf(self, url: str, data: bytes) -> None:
        self._values[url.strip()] = bytes(data)

    def delete_cached_pdf(self, url: str) -> None:
        self._values.pop(url.strip(), None)


class SqlitePdfCache:
    """Small explicit-path PDF cache.

    Constructing this class is the opt-in point for disk persistence.  No
    repository-relative or environment-derived path is used.
    """

    def __init__(self, db_path: str | Path) -> None:
        if not str(db_path).strip():
            raise ValueError("db_path must be explicit")
        self.db_path = Path(db_path).expanduser()
        self._conn: sqlite3.Connection | None = None

    @staticmethod
    def _url_hash(url: str) -> str:
        return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.row_factory = sqlite3.Row
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pdf_cache (
                    url_hash TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    data BLOB NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "SqlitePdfCache":
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()

    def get_cached_pdf(self, url: str) -> bytes | None:
        normalized = url.strip()
        row = self.conn.execute(
            "SELECT data,created_at FROM pdf_cache WHERE url_hash=?",
            (self._url_hash(normalized),),
        ).fetchone()
        if row is None:
            return None
        if time.time() - float(row["created_at"]) > TTL_PDF:
            self.delete_cached_pdf(normalized)
            return None
        value = row["data"]
        return bytes(value) if isinstance(value, (bytes, bytearray, memoryview)) else None

    def cache_pdf(self, url: str, data: bytes) -> None:
        normalized = url.strip()
        self.conn.execute(
            """
            INSERT OR REPLACE INTO pdf_cache(url_hash,url,data,created_at)
            VALUES(?,?,?,?)
            """,
            # Keep the NOT NULL column for older databases without persisting the URL.
            (self._url_hash(normalized), "", bytes(data), time.time()),
        )
        self.conn.commit()

    def delete_cached_pdf(self, url: str) -> None:
        self.conn.execute(
            "DELETE FROM pdf_cache WHERE url_hash=?",
            (self._url_hash(url.strip()),),
        )
        self.conn.commit()

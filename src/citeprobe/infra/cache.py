"""Local SQLite key-value cache and lightweight rate limiter."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class CacheMissInReplayError(RuntimeError):
    """Raised when --replay-from-cache is enabled and a requested key is missing."""


class SQLiteCache:
    """Thread-safe local SQLite cache supporting deterministic offline replay."""

    def __init__(
        self, db_path: str | Path = ".cache/citeprobe_cache.sqlite3", replay_only: bool = False
    ) -> None:
        self.db_path = Path(db_path)
        self.replay_only = replay_only
        self._lock = threading.Lock()
        if replay_only:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS kv_cache (
                        namespace TEXT NOT NULL,
                        cache_key TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        PRIMARY KEY (namespace, cache_key)
                    )
                    """
                )
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        if self.replay_only:
            return sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True)
        return sqlite3.connect(str(self.db_path), timeout=30.0)

    @staticmethod
    def make_key(payload: Any) -> str:
        serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def get(self, namespace: str, key: str) -> Any | None:
        if self.replay_only and not self.db_path.is_file():
            raise CacheMissInReplayError(f"Missing replay database: {self.db_path}")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT payload FROM kv_cache WHERE namespace = ? AND cache_key = ?",
                    (namespace, key),
                ).fetchone()
            finally:
                conn.close()
        if row is None:
            if self.replay_only:
                raise CacheMissInReplayError(
                    f"Cache miss in replay-only mode for namespace={namespace!r}, key={key[:16]}..."
                )
            return None
        return json.loads(row[0])

    def set(self, namespace: str, key: str, value: Any) -> None:
        if self.replay_only:
            return
        serialized = json.dumps(value, ensure_ascii=False, default=str)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO kv_cache (namespace, cache_key, payload, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (namespace, key, serialized, time.time()),
                    )
            finally:
                conn.close()


class RateLimiter:
    """Simple per-source minimum-interval rate limiter."""

    def __init__(self, min_interval_sec: float = 1.0) -> None:
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._lock = threading.Lock()
        self._last_ts: float = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_ts
            if elapsed < self.min_interval_sec:
                time.sleep(self.min_interval_sec - elapsed)
            self._last_ts = time.monotonic()

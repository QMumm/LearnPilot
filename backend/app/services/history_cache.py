"""Bounded, connection-local reuse of read-only SQLite history summaries."""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from time import monotonic

from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from ..config import get_settings
from ..tenancy import current_namespace


def read_snapshot(db: Session, subject_id: str) -> tuple | None:
    """Pin a fresh report session to one SQLite snapshot, including the version read."""
    if db.in_transaction() or db.get_bind().dialect.name != "sqlite":
        return None  # Never publish a caller's uncommitted changes.
    conn = db.connection()
    driver = conn.connection.driver_connection
    if driver.in_transaction:
        return None
    conn.exec_driver_sql("BEGIN")
    if not get_settings().history_cache_mb or isinstance(conn.engine.pool, NullPool) or len(subject_id) > 32:
        return None
    # data_version only compares commits by OTHER connections observed from the
    # SAME physical connection. total_changes covers its own writes, including
    # conservative invalidation after a rollback. Pool reconnects get a new token.
    version = conn.exec_driver_sql("PRAGMA main.data_version").scalar_one()
    token = conn.info.setdefault("history_connection", object())
    return current_namespace(), subject_id, token, version, driver.total_changes


@dataclass(frozen=True, slots=True)
class _Entry:
    data: bytes
    created: float
    since: datetime
    until: datetime


class HistoryCache:
    """Store immutable summaries only. No sessions, answer text or mutable DTOs."""

    def __init__(self):
        self._lock = Lock()
        self._entries: OrderedDict[tuple, _Entry] = OrderedDict()
        self._bytes = self._hits = self._misses = self._evictions = self._oversized = 0

    def _expire(self) -> None:
        # At most 128 entries. Also reclaim summaries that are no longer reachable
        # after another commit, a connection replacement or an account removal.
        cutoff = monotonic() - 300
        for key in [key for key, entry in self._entries.items() if entry.created <= cutoff]:
            self._bytes -= len(self._entries.pop(key).data)

    def get(self, key: tuple, now: datetime) -> bytes | None:
        with self._lock:
            self._expire()
            entry = self._entries.get(key)
            if entry and entry.since <= now < entry.until:
                self._entries.move_to_end(key)
                self._hits += 1
                return entry.data
            if entry:
                self._bytes -= len(self._entries.pop(key).data)
            self._misses += 1
            return None

    def put(self, key: tuple, data: bytes, now: datetime, until: datetime = datetime.max) -> None:
        limit = get_settings().history_cache_mb * 1024**2
        with self._lock:
            if len(data) > min(limit, 512 * 1024):
                self._oversized += 1
                return
            if old := self._entries.pop(key, None):
                self._bytes -= len(old.data)
            while len(self._entries) >= 128 or self._bytes + len(data) > limit:
                self._bytes -= len(self._entries.popitem(last=False)[1].data)
                self._evictions += 1
            self._entries[key] = _Entry(data, monotonic(), now, until)
            self._bytes += len(data)

    def snapshot(self) -> dict:
        with self._lock:
            self._expire()
            return dict(entries=len(self._entries), bytes=self._bytes, limit_mb=get_settings().history_cache_mb,
                        hits=self._hits, misses=self._misses, evictions=self._evictions, oversized=self._oversized)


history_cache = HistoryCache()

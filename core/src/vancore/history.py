"""History store seam (R8): a rolling on-disk record of numeric telemetry.

Telemetry on the Bus is point-in-time; graphs need history. The store mirrors
the Bus seam shape: an abstract ``HistoryStore`` with a SQLite implementation
for deployment (the Orin has a 1TB NVMe, so history survives reboots and the
power duty-cycling that makes the 7-day energy view meaningful) and an
in-memory implementation for the fast laptop tests. SQLite is stdlib, so this
adds no dependency.
"""

import sqlite3
import threading
from abc import ABC, abstractmethod

# Generous default given the SSD: keep ~30 days of raw points. The longest
# drill-in range is 7d, so this leaves ample headroom before a prune matters.
DEFAULT_RETENTION_S = 30 * 24 * 60 * 60


class HistoryStore(ABC):
    @abstractmethod
    def record(self, metric: str, ts: float, value: float) -> None:
        """Append one (ts, value) sample for a metric."""

    @abstractmethod
    def query(self, metric: str, since: float, until: float) -> list[tuple[float, float]]:
        """Points for a metric within [since, until], inclusive, time-ordered."""

    @abstractmethod
    def prune(self, before: float) -> int:
        """Drop points older than ``before``; return how many were removed."""


class SqliteHistoryStore(HistoryStore):
    """One table keyed on (metric, ts). Safe to share across threads — the
    recorder writes from the Bus callback thread while the API reads on the
    request thread."""

    def __init__(self, path: str, retention_s: float = DEFAULT_RETENTION_S):
        self.retention_s = retention_s
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS history ("
            "metric TEXT NOT NULL, ts REAL NOT NULL, value REAL NOT NULL)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_history_metric_ts ON history (metric, ts)"
        )
        self._conn.commit()

    def record(self, metric: str, ts: float, value: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO history (metric, ts, value) VALUES (?, ?, ?)",
                (metric, ts, value),
            )
            self._conn.commit()

    def query(self, metric: str, since: float, until: float) -> list[tuple[float, float]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, value FROM history "
                "WHERE metric = ? AND ts >= ? AND ts <= ? ORDER BY ts",
                (metric, since, until),
            ).fetchall()
        return [(ts, value) for ts, value in rows]

    def prune(self, before: float) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM history WHERE ts < ?", (before,))
            self._conn.commit()
            return cur.rowcount

    def close(self) -> None:
        self._conn.close()


class InMemoryHistoryStore(SqliteHistoryStore):
    """`:memory:` SQLite — same logic, no disk. Backs the laptop tests."""

    def __init__(self, retention_s: float = DEFAULT_RETENTION_S):
        super().__init__(":memory:", retention_s)

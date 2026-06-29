"""Reset-proof cycle consumption from router odometer readings (U2, R11/R12).

The RUT955's byte counter is a cumulative odometer that resets to zero on
reboot — including reboots this tile triggers. So we never store a running
total: each poll records the *delta* since the last reading as
``network.data_used`` over the existing history seam, and "used this cycle" is
a sum-query over that series since the billing-cycle start. The only state that
must persist between polls is the single last odometer reading, held in a tiny
JSON store (mirrors layout_store.py's resilient read).

Cycle boundaries are computed in UTC. A few hours' offset from UK local time on
a monthly boundary is immaterial for a data gauge, and UTC keeps it deterministic.
"""

import calendar
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from vancore.history import HistoryStore

log = logging.getLogger(__name__)

_METRIC = "network.data_used"


def delta(prev: int | None, current: int) -> int:
    """Bytes used since the last reading, reset-aware.

    First reading (``prev is None``) is a baseline, not usage -> 0. A counter
    that dropped below the last reading means the router rebooted, so the new
    reading is itself the post-reset usage. Otherwise it's the plain difference.
    """
    if prev is None:
        return 0
    if current < prev:
        return current
    return current - prev


def _last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def cycle_start(now: float, cycle_start_day: int) -> float:
    """Epoch of the most recent billing-cycle start at/before ``now``.

    The cycle starts on ``cycle_start_day`` each month; a day beyond a short
    month's length clamps to that month's last day.
    """
    dt = datetime.fromtimestamp(now, tz=timezone.utc)

    def at(year: int, month: int) -> datetime:
        day = min(cycle_start_day, _last_day(year, month))
        return datetime(year, month, day, tzinfo=timezone.utc)

    candidate = at(dt.year, dt.month)
    if dt >= candidate:
        return candidate.timestamp()
    # before this month's cycle day -> the previous month's occurrence
    year, month = (dt.year, dt.month - 1) if dt.month > 1 else (dt.year - 1, 12)
    return at(year, month).timestamp()


def cycle_used(history: HistoryStore, now: float, cycle_start_day: int) -> int:
    """Sum of recorded data_used deltas since the current cycle start."""
    since = cycle_start(now, cycle_start_day)
    points = history.query(_METRIC, since, now)
    return int(sum(value for _ts, value in points))


class UsageStateStore:
    """Persists only the single last odometer reading as ``{"last": <int>}``.

    Read is total (mirrors layout_store): a missing or corrupt file reads as
    "no prior reading" so a fresh van-web simply rebaselines rather than 500ing.
    """

    def __init__(self, path: str):
        self._path = Path(path)

    def get_last(self) -> int | None:
        if not self._path.exists():
            return None
        try:
            data = json.loads(self._path.read_text())
            value = data.get("last")
            return int(value) if value is not None else None
        except (json.JSONDecodeError, OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning("usage store unreadable at %s (%s); rebaselining", self._path, exc)
            return None

    def set_last(self, value: int) -> None:
        self._path.write_text(json.dumps({"last": int(value)}))

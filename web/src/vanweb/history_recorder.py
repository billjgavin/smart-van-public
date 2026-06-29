"""Bridge the Bus to the HistoryStore (R8).

Subscribes to ``telemetry/*`` and appends each numeric field as a
``domain.field`` metric (e.g. ``telemetry/battery`` payload ``{"soc": 87}`` ->
``battery.soc``). Recording rides the existing Bus seam, so a duty-cycled
publisher simply stops appending and the store degrades to "no recent data"
without consumers changing.
"""

from vancore.bus import Bus
from vancore.history import HistoryStore

# Fields that are never metrics: the sample timestamp and the staleness flag.
_SKIP_FIELDS = frozenset({"ts", "stale"})


class HistoryRecorder:
    def __init__(self, bus: Bus, store: HistoryStore):
        self._store = store
        bus.subscribe("telemetry/", self._on_telemetry)

    def _on_telemetry(self, topic: str, payload: dict) -> None:
        ts = payload.get("ts")
        if ts is None:
            return  # no sample time -> nothing to anchor the points to
        domain = topic.rsplit("/", 1)[-1]
        for field, value in payload.items():
            if field in _SKIP_FIELDS:
                continue
            # bool is a subclass of int — exclude it explicitly so flags like
            # `stale` (already skipped) or any future bool never become a metric.
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            self._store.record(f"{domain}.{field}", float(ts), float(value))

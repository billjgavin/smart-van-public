"""Poll the router and publish telemetry/network (U3, R1/R2/R5/R11/R13).

An in-process daemon thread (mirrors ``start_demo_telemetry``) reads the router
over the van LAN, records the consumption delta through the existing Bus ->
HistoryRecorder seam, and retains the latest status for the tile. No second
systemd unit for v1; an unreachable router simply skips the tick, leaving the
last retained values in place rather than crashing or recording a spurious zero.
"""

import logging
import threading
import time

from vancore.bus import Bus

from vanweb.data_usage import UsageStateStore, delta

log = logging.getLogger(__name__)


def publish_network_sample(client, store: UsageStateStore, bus: Bus, iface: str,
                           now: float | None = None) -> None:
    """One poll: read status + odometer, record the delta, publish status.

    The whole tick is skipped (no publish, no state change) when the router is
    unreachable, so the tile keeps its last good values instead of flickering
    to zero/unavailable on a single missed read.
    """
    now = time.time() if now is None else now
    status = client.status()
    if not status.get("available"):
        log.debug("network poll skipped: router status unavailable")
        return
    current = client.counters(iface)
    if current is None:
        log.debug("network poll skipped: counter read failed")
        return

    used = delta(store.get_last(), current)
    store.set_last(current)

    # Band/EARFCN for display (read-only). A client without channel() or a failed
    # read leaves it null — the tile simply omits the row, never the whole tick.
    channel = client.channel() if hasattr(client, "channel") else None

    payload = {**status, "data_used": used, "channel": channel, "ts": now, "stale": False}
    bus.publish("telemetry/network", payload, retain=True)


def start_network_poller(client, store: UsageStateStore, bus: Bus,
                         interval_s: float, iface: str) -> threading.Thread:
    def loop():
        while True:
            try:
                publish_network_sample(client, store, bus, iface)
            except Exception:  # a poller must never take the web process down
                log.exception("network poll failed")
            time.sleep(interval_s)

    thread = threading.Thread(target=loop, daemon=True, name="network-poller")
    thread.start()
    return thread

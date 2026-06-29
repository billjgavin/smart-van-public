"""Victron telemetry service: BLE advertisements in, retained bus topics out.

Topics: telemetry/battery, telemetry/solar, telemetry/dcdc. Payloads carry
ts and stale so consumers never mistake a frozen value for a live one (a
device that stops advertising gets its topic re-published with stale=true).
"""

import logging
import time

from vancore.bus import Bus
from vancore.victron.normalize import normalize
from vancore.victron.reader import UnknownVictronRecord

log = logging.getLogger(__name__)

VICTRON_MANUFACTURER_ID = 0x02E1


class VictronService:
    def __init__(self, bus: Bus, reader, clock=time.time, max_age_s: float = 300):
        self._bus = bus
        self._reader = reader
        self._clock = clock
        self._max_age_s = max_age_s
        # kind -> (ts, values). Assumes one device per kind (one shunt, one
        # MPPT, one DC-DC) — a second device of the same kind would share a
        # topic and overwrite; revisit topics if the bank ever grows.
        self._last: dict[str, tuple[float, dict]] = {}

    def handle_advertisement(self, mac: str, raw: bytes) -> None:
        try:
            kind, values = normalize(self._reader.parse(mac, raw))
        except UnknownVictronRecord:
            return  # routine non-Instant-Readout frame (e.g. the shunt's 0x02 record)
        except Exception:
            log.warning("could not decode advertisement from %s", mac, exc_info=True)
            return
        now = self._clock()
        self._last[kind] = (now, values)
        self._publish(kind, values, ts=now, stale=False)

    def check_staleness(self) -> None:
        now = self._clock()
        for kind, (ts, values) in self._last.items():
            if now - ts > self._max_age_s:
                self._publish(kind, values, ts=ts, stale=True)

    def _publish(self, kind: str, values: dict, ts: float, stale: bool) -> None:
        self._bus.publish(f"telemetry/{kind}", {**values, "ts": ts, "stale": stale}, retain=True)

    def run(self) -> None:
        """Listen on BLE until interrupted (Orin deployment entry point)."""
        import asyncio

        from bleak import BleakScanner

        async def listen():
            def on_advert(device, advertisement):
                raw = advertisement.manufacturer_data.get(VICTRON_MANUFACTURER_ID)
                if raw:
                    self.handle_advertisement(device.address, raw)

            async with BleakScanner(on_advert):
                while True:
                    await asyncio.sleep(self._max_age_s / 5)
                    self.check_staleness()

        asyncio.run(listen())

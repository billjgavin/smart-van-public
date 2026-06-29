"""Fake telemetry and GPS for laptop demos — no van, no broker, no router.

Used by `python -m vanweb` when run without a config file, so the dashboard
shows live-looking data instead of empty states.
"""

import math
import random
import threading
import time

from vancore.bus import Bus

_state = {"soc": 87.0}


def publish_demo_sample(bus: Bus, now: float | None = None) -> None:
    now = time.time() if now is None else now
    solar = max(0.0, 140 + 60 * math.sin(now / 120) + random.uniform(-10, 10))
    current = round(solar / 13.2 - 4.5, 1)
    _state["soc"] = min(100.0, max(20.0, _state["soc"] + (0.02 if current > 0 else -0.03)))
    bus.publish(
        "telemetry/battery",
        {
            "soc": round(_state["soc"], 1),
            "voltage": round(13.0 + _state["soc"] / 200, 2),
            "current": current,
            "power": round(13.2 * current, 1),
            "consumed_ah": -12.0,
            "remaining_mins": 1240,
            "ts": now,
            "stale": False,
        },
        retain=True,
    )
    bus.publish(
        "telemetry/solar",
        {
            "solar_power": round(solar, 1),
            "battery_charging_current": round(solar / 13.2, 1),
            "battery_voltage": 13.4,
            "yield_today": 0.41,
            "charge_state": "bulk",
            "ts": now,
            "stale": False,
        },
        retain=True,
    )
    # Network: LTE up, signal wandering, a few MB burned each tick so the cycle
    # gauge visibly climbs on the laptop. data_used is the per-sample delta the
    # history recorder sums into "used this cycle" (same path as the van).
    bus.publish(
        "telemetry/network",
        {
            "available": True,
            "link_up": True,
            "conn_type": "LTE",
            "operator": "vodafone UK (demo)",
            "signal_dbm": -68 + int(5 * math.sin(now / 90)),
            "rsrp": -99.0,
            "sinr": 12.0,
            "rsrq": -11.0,
            "iccid": "8944100000000000000",
            "imei": "860000000000000",
            "channel": {"band": "LTE BAND 20", "earfcn": 6300},
            "data_used": round(random.uniform(2_000_000, 6_000_000)),
            "ts": now,
            "stale": False,
        },
        retain=True,
    )


def start_demo_telemetry(bus: Bus, interval_s: float = 2.0) -> None:
    def loop():
        while True:
            publish_demo_sample(bus)
            time.sleep(interval_s)

    threading.Thread(target=loop, daemon=True, name="demo-telemetry").start()


class DemoGPS:
    """Parked outside the Crozier Campers yard, apparently."""

    def location(self) -> dict:
        return {"available": True, "lat": 55.9533, "lon": -3.1883, "speed": 0, "satellites": 11}


class DemoNetwork:
    """Stand-in RouterClient for laptop demos: a small fixed inbox and controls
    that always succeed. Status/consumption come from the demo telemetry above,
    so this only needs to answer the live SMS read and the two controls."""

    def sms_inbox(self) -> list[dict]:
        return [
            {"index": 4, "sender": "EE", "ts": "2026-06-23 18:00:00",
             "text": "Your bill is ready.\nYou used 42.1GB this month.\nLog in to view it."},
            {"index": 3, "sender": "2READ", "ts": "2026-06-23 09:30:00",
             "text": "Your verification code is 563394."},
            {"index": 2, "sender": "Talkmobile", "ts": "2026-05-09 11:15:00",
             "text": "It's great to do friends a favour. Refer a friend and earn vouchers."},
            {"index": 1, "sender": "Talkmobile", "ts": "2026-05-01 14:08:13",
             "text": "Welcome to Talkmobile. Download My Talkmobile from the App Store."},
        ]

    def restart_modem(self) -> dict:
        return {"ok": True}

    def reboot(self) -> dict:
        return {"ok": True}

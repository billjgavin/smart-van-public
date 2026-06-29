"""History recorder + /api/history (R8): telemetry/* -> store -> graphs."""

import time

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry
from vancore.history import InMemoryHistoryStore

from vanweb.app import create_app
from vanweb.history_recorder import HistoryRecorder


@pytest.fixture
def bus():
    return InMemoryBus()


@pytest.fixture
def history():
    return InMemoryHistoryStore()


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


def _gps():
    class _Stub:
        def location(self):
            return {"available": False}

    return _Stub()


@pytest.fixture
def client(bus, registry, history):
    app = create_app(bus=bus, registry=registry, gps=_gps(), history=history)
    return TestClient(app)


class TestRecorder:
    def test_flattens_numeric_fields_skips_ts_and_bools(self, bus, history):
        HistoryRecorder(bus, history)
        bus.publish(
            "telemetry/battery",
            {"soc": 87.0, "voltage": 13.4, "power": -40.0, "ts": 100.0, "stale": False},
            retain=True,
        )
        assert history.query("battery.soc", 0, 1000) == [(100.0, 87.0)]
        assert history.query("battery.voltage", 0, 1000) == [(100.0, 13.4)]
        assert history.query("battery.power", 0, 1000) == [(100.0, -40.0)]
        # ts is the sample time, not a metric; stale is a bool, not a numeric metric
        assert history.query("battery.ts", 0, 1000) == []
        assert history.query("battery.stale", 0, 1000) == []

    def test_skips_non_numeric_fields(self, bus, history):
        HistoryRecorder(bus, history)
        bus.publish(
            "telemetry/solar",
            {"solar_power": 120.0, "charge_state": "bulk", "ts": 5.0, "stale": False},
            retain=True,
        )
        assert history.query("solar.solar_power", 0, 100) == [(5.0, 120.0)]
        assert history.query("solar.charge_state", 0, 100) == []

    def test_payload_without_ts_is_ignored(self, bus, history):
        HistoryRecorder(bus, history)
        bus.publish("telemetry/battery", {"soc": 50.0}, retain=True)  # no ts
        assert history.query("battery.soc", 0, 1e12) == []


class TestHistoryApi:
    def test_returns_recorded_series(self, client, bus):
        # recorder is wired inside create_app, so publishing fills history.
        # ts is wall-clock, and the range window is relative to now.
        now = time.time()
        bus.publish("telemetry/battery", {"soc": 80.0, "ts": now - 20, "stale": False}, retain=True)
        bus.publish("telemetry/battery", {"soc": 82.0, "ts": now - 10, "stale": False}, retain=True)
        data = client.get("/api/history?metric=battery.soc&range=24h").json()
        assert data["metric"] == "battery.soc"
        assert data["points"] == [[now - 20, 80.0], [now - 10, 82.0]]

    def test_range_excludes_points_outside_window(self, client, bus):
        now = time.time()
        bus.publish("telemetry/battery", {"soc": 70.0, "ts": now - 7200, "stale": False}, retain=True)
        bus.publish("telemetry/battery", {"soc": 75.0, "ts": now - 60, "stale": False}, retain=True)
        # 1h window keeps the recent point, drops the 2h-old one
        data = client.get("/api/history?metric=battery.soc&range=1h").json()
        assert data["points"] == [[now - 60, 75.0]]

    def test_unknown_metric_is_empty_series_not_500(self, client):
        r = client.get("/api/history?metric=does.not.exist&range=1h")
        assert r.status_code == 200
        assert r.json() == {"metric": "does.not.exist", "points": []}

    def test_invalid_range_is_422(self, client):
        assert client.get("/api/history?metric=battery.soc&range=10y").status_code == 422

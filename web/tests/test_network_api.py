"""Network API endpoints + tile type (U4, R1-R10).

Status+consumption is read from the latest published telemetry plus a sum-query
over history; SMS and the two controls hit the (fake here) router live. Controls
never 500 — a down router yields a calm `{ok: False}`, mirroring screen_sleep.
"""

import time

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry
from vancore.history import InMemoryHistoryStore

from vanweb.app import create_app


def _gps():
    class _Stub:
        def location(self):
            return {"available": False}

    return _Stub()


class FakeRouter:
    def __init__(self, sms=None, restart_ok=True, reboot_ok=True, raises=False):
        self._sms = sms if sms is not None else []
        self._restart_ok = restart_ok
        self._reboot_ok = reboot_ok
        self._raises = raises

    def sms_inbox(self):
        if self._raises:
            raise RuntimeError("router down")
        return self._sms

    def restart_modem(self):
        if self._raises:
            raise RuntimeError("router down")
        return {"ok": self._restart_ok}

    def reboot(self):
        if self._raises:
            raise RuntimeError("router down")
        return {"ok": self._reboot_ok}


@pytest.fixture
def bus():
    return InMemoryBus()


@pytest.fixture
def history():
    return InMemoryHistoryStore()


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


def _client(bus, registry, history, router, allowance_gb=100.0, cycle_start_day=24):
    app = create_app(
        bus=bus, registry=registry, gps=_gps(), history=history,
        router=router, allowance_gb=allowance_gb, cycle_start_day=cycle_start_day,
    )
    return TestClient(app)


class TestNetworkStatus:
    def test_returns_status_fields_plus_cycle_and_config(self, bus, registry, history):
        now = time.time()
        bus.publish(
            "telemetry/network",
            {"available": True, "link_up": True, "conn_type": "LTE",
             "operator": "vodafone UK", "signal_dbm": -75,
             "data_used": 0, "ts": now, "stale": False},
            retain=True,
        )
        # two recorded deltas this cycle -> cycle_used sums them
        history.record("network.data_used", now - 100, 2_000_000_000)
        history.record("network.data_used", now - 10, 1_000_000_000)

        data = _client(bus, registry, history, FakeRouter()).get("/api/network").json()
        assert data["link_up"] is True
        assert data["conn_type"] == "LTE"
        assert data["signal_dbm"] == -75
        assert data["cycle_used_bytes"] == 3_000_000_000
        assert data["allowance_gb"] == 100.0
        assert data["cycle_start_day"] == 24

    def test_warning_condition_is_representable(self, bus, registry, history):
        # Covers AE1 (server side): 12.5/15 GB is >=80%. Gauge logic lives in U7;
        # here we just confirm the payload carries what the gauge needs.
        now = time.time()
        bus.publish("telemetry/network", {"available": True, "ts": now}, retain=True)
        history.record("network.data_used", now - 5, 12_500_000_000)
        data = _client(bus, registry, history, FakeRouter(), allowance_gb=15.0).get("/api/network").json()
        used_gb = data["cycle_used_bytes"] / 1_000_000_000
        assert used_gb >= 0.8 * data["allowance_gb"]

    def test_router_down_is_calm_not_500(self, bus, registry, history):
        # Covers AE2: no telemetry published, router unavailable.
        r = _client(bus, registry, history, FakeRouter()).get("/api/network")
        assert r.status_code == 200
        assert r.json()["available"] is False


class TestNetworkSms:
    def test_returns_inbox(self, bus, registry, history):
        sms = [{"index": 2, "sender": "Talkmobile", "ts": "2026-06-23 09:30:00", "text": "hi"}]
        data = _client(bus, registry, history, FakeRouter(sms=sms)).get("/api/network/sms").json()
        assert data["messages"] == sms

    def test_empty_inbox_is_empty_list(self, bus, registry, history):
        # Covers AE5.
        data = _client(bus, registry, history, FakeRouter(sms=[])).get("/api/network/sms").json()
        assert data["messages"] == []

    def test_router_raise_is_calm(self, bus, registry, history):
        r = _client(bus, registry, history, FakeRouter(raises=True)).get("/api/network/sms")
        assert r.status_code == 200
        assert r.json()["messages"] == []


class TestNetworkControls:
    def test_modem_restart_ok(self, bus, registry, history):
        r = _client(bus, registry, history, FakeRouter()).post("/api/network/modem-restart")
        assert r.status_code == 200
        assert r.json() == {"ok": True}

    def test_reboot_ok(self, bus, registry, history):
        r = _client(bus, registry, history, FakeRouter()).post("/api/network/reboot")
        assert r.json() == {"ok": True}

    def test_control_failure_is_not_500(self, bus, registry, history):
        # Covers AE3 server side: a failing control reports {ok: False}, not 500.
        c = _client(bus, registry, history, FakeRouter(restart_ok=False, raises=False))
        assert c.post("/api/network/modem-restart").json() == {"ok": False}
        raising = _client(bus, registry, history, FakeRouter(raises=True))
        assert raising.post("/api/network/reboot").status_code == 200
        assert raising.post("/api/network/reboot").json()["ok"] is False


class TestTileType:
    def test_network_tile_type_accepted_by_layout(self, bus, registry, history):
        from vanweb.app import TileModel

        tile = TileModel(id="network", type="network", size="wide", col=0, row=0)
        assert tile.type == "network"


class TestDemoWiring:
    def test_demo_mode_populates_network_tile(self, bus, registry, history):
        # U5 smoke: the demo telemetry + DemoNetwork give a fully populated tile
        # and inbox on a laptop, no van required.
        from vanweb.demo import DemoNetwork, publish_demo_sample
        from vanweb.history_recorder import HistoryRecorder

        HistoryRecorder(bus, history)
        publish_demo_sample(bus, now=time.time())
        client = _client(bus, registry, history, DemoNetwork(), allowance_gb=100.0)

        net = client.get("/api/network").json()
        assert net["available"] is True
        assert net["conn_type"] == "LTE"
        assert net["cycle_used_bytes"] > 0
        assert net["channel"] == {"band": "LTE BAND 20", "earfcn": 6300}
        messages = client.get("/api/network/sms").json()["messages"]
        assert len(messages) == 4
        # The demo inbox includes a multi-line message so the tile demonstrates
        # multi-line bodies rendering as one message (the SMS-stitching fix).
        assert any("\n" in m["text"] for m in messages)

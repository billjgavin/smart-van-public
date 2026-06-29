"""Network poller — drive the accumulator, publish telemetry/network (U3).

The one-shot ``publish_network_sample`` carries the real logic and is tested
directly; ``start_network_poller`` just loops it on a daemon thread (like
``start_demo_telemetry``) and gets a light liveness check.
"""

import time

from vancore.bus import InMemoryBus
from vancore.history import InMemoryHistoryStore

from vanweb.data_usage import UsageStateStore
from vanweb.history_recorder import HistoryRecorder
from vanweb.network_poller import publish_network_sample, start_network_poller

_STATUS = {
    "available": True,
    "link_up": True,
    "conn_type": "LTE",
    "operator": "vodafone UK",
    "signal_dbm": -75,
    "rsrp": -106.0,
    "sinr": 14.7,
    "rsrq": -13.0,
    "iccid": "894410",
    "imei": "865546",
}


class FakeRouter:
    def __init__(self, status=None, odometer=0, channel=None):
        self._status = status if status is not None else dict(_STATUS)
        self.odometer = odometer
        self._channel = channel

    def status(self):
        return self._status

    def counters(self, iface):
        return self.odometer

    def channel(self):
        return self._channel


def _store(tmp_path):
    return UsageStateStore(str(tmp_path / "usage.json"))


class TestPublishSample:
    def test_publishes_status_fields_and_delta(self, tmp_path):
        bus = InMemoryBus()
        history = InMemoryHistoryStore()
        HistoryRecorder(bus, history)
        store = _store(tmp_path)
        store.set_last(1_000)
        client = FakeRouter(odometer=1_500)

        publish_network_sample(client, store, bus, "wwan0", now=100.0)

        latest = bus.latest("telemetry/network")
        assert latest["link_up"] is True
        assert latest["conn_type"] == "LTE"
        assert latest["data_used"] == 500
        assert latest["ts"] == 100.0
        # the delta rode the existing Bus -> recorder -> history seam
        assert history.query("network.data_used", 0, 1e12) == [(100.0, 500.0)]
        assert history.query("network.signal_dbm", 0, 1e12) == [(100.0, -75.0)]
        # last reading advanced for the next delta
        assert store.get_last() == 1_500

    def test_publishes_channel_for_display(self, tmp_path):
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(odometer=100, channel={"band": "LTE BAND 20", "earfcn": 6300})

        publish_network_sample(client, store, bus, "wwan0", now=100.0)

        assert bus.latest("telemetry/network")["channel"] == {"band": "LTE BAND 20", "earfcn": 6300}

    def test_channel_absent_publishes_null(self, tmp_path):
        # A router client without channel data must not block the tick.
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(odometer=100, channel=None)

        publish_network_sample(client, store, bus, "wwan0", now=100.0)

        assert bus.latest("telemetry/network")["channel"] is None

    def test_reset_records_post_reset_delta_not_negative(self, tmp_path):
        # Covers AE4: a reboot zeros the odometer between samples.
        bus = InMemoryBus()
        history = InMemoryHistoryStore()
        HistoryRecorder(bus, history)
        store = _store(tmp_path)
        client = FakeRouter(odometer=8_000)

        publish_network_sample(client, store, bus, "wwan0", now=10.0)   # baseline
        client.odometer = 8_500
        publish_network_sample(client, store, bus, "wwan0", now=20.0)   # +500
        client.odometer = 200                                          # reboot
        publish_network_sample(client, store, bus, "wwan0", now=30.0)   # +200

        used = [v for _t, v in history.query("network.data_used", 0, 1e12)]
        assert used == [0.0, 500.0, 200.0]  # baseline 0, then +500, then post-reset 200

    def test_unreachable_status_publishes_nothing_and_no_raise(self, tmp_path):
        # Covers AE2 / R5.
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(status={"available": False})

        publish_network_sample(client, store, bus, "wwan0", now=100.0)

        assert bus.latest("telemetry/network") is None
        assert store.get_last() is None

    def test_counter_read_failure_publishes_nothing(self, tmp_path):
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(odometer=None)  # counters() returns None

        publish_network_sample(client, store, bus, "wwan0", now=100.0)

        assert bus.latest("telemetry/network") is None

    def test_last_advances_across_samples(self, tmp_path):
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(odometer=100)
        publish_network_sample(client, store, bus, "wwan0", now=1.0)
        assert store.get_last() == 100
        client.odometer = 250
        publish_network_sample(client, store, bus, "wwan0", now=2.0)
        assert store.get_last() == 250


class TestStartPoller:
    def test_spawns_daemon_thread_that_publishes(self, tmp_path):
        bus = InMemoryBus()
        store = _store(tmp_path)
        client = FakeRouter(odometer=500)

        thread = start_network_poller(client, store, bus, interval_s=0.01, iface="wwan0")
        assert thread.daemon is True

        deadline = time.time() + 2.0
        while bus.latest("telemetry/network") is None and time.time() < deadline:
            time.sleep(0.01)
        assert bus.latest("telemetry/network") is not None

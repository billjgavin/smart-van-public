"""History store seam (R8): record numeric metrics over time, query by range."""

import pytest

from vancore.history import HistoryStore, InMemoryHistoryStore, SqliteHistoryStore


@pytest.fixture
def store():
    return InMemoryHistoryStore()


class TestRecordQuery:
    def test_record_then_query_returns_points_in_time_order(self, store):
        store.record("battery.soc", ts=3.0, value=85.0)
        store.record("battery.soc", ts=1.0, value=80.0)
        store.record("battery.soc", ts=2.0, value=82.0)
        points = store.query("battery.soc", since=0.0, until=10.0)
        assert points == [(1.0, 80.0), (2.0, 82.0), (3.0, 85.0)]

    def test_unknown_metric_returns_empty_list_not_error(self, store):
        assert store.query("nope.nope", since=0.0, until=10.0) == []

    def test_query_isolates_by_metric(self, store):
        store.record("battery.soc", ts=1.0, value=80.0)
        store.record("solar.solar_power", ts=1.0, value=120.0)
        assert store.query("battery.soc", since=0.0, until=10.0) == [(1.0, 80.0)]

    def test_range_boundary_inclusive_of_endpoints(self, store):
        for ts in (0.5, 1.0, 2.0, 3.0, 3.5):
            store.record("battery.soc", ts=ts, value=ts)
        points = store.query("battery.soc", since=1.0, until=3.0)
        # boundary points (1.0, 3.0) included; outside (0.5, 3.5) excluded
        assert [ts for ts, _ in points] == [1.0, 2.0, 3.0]


class TestPrune:
    def test_prune_drops_old_points_keeps_newer(self, store):
        for ts in (1.0, 2.0, 3.0, 4.0):
            store.record("battery.soc", ts=ts, value=ts)
        dropped = store.prune(before=3.0)
        assert dropped == 2  # 1.0 and 2.0 removed
        remaining = [ts for ts, _ in store.query("battery.soc", since=0.0, until=10.0)]
        assert remaining == [3.0, 4.0]


class TestSqlitePersistence:
    def test_survives_a_fresh_store_on_same_path(self, tmp_path):
        path = tmp_path / "history.db"
        first = SqliteHistoryStore(str(path))
        first.record("battery.soc", ts=1.0, value=88.0)
        first.close()
        second = SqliteHistoryStore(str(path))
        assert second.query("battery.soc", since=0.0, until=10.0) == [(1.0, 88.0)]


def test_inmemory_is_a_history_store():
    assert isinstance(InMemoryHistoryStore(), HistoryStore)

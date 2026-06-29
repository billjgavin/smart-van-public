"""Data-usage accumulator + last-reading store (U2).

The router's byte counter is a cumulative odometer that zeros on reboot. We
turn successive readings into per-poll deltas (reset-aware), persist only the
single last reading, and sum the recorded series since the billing-cycle start
to get "used this cycle". Reset and month-rollover are where bugs hide, so they
are covered explicitly.
"""

from datetime import datetime, timezone

from vancore.history import InMemoryHistoryStore

from vanweb.data_usage import UsageStateStore, cycle_start, cycle_used, delta


def _epoch(y, mo, d, h=12, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp()


# --- delta() --------------------------------------------------------------


class TestDelta:
    def test_first_reading_is_baseline_not_usage(self):
        assert delta(None, 4_000) == 0

    def test_monotonic_increase(self):
        assert delta(4_00, 4_10) == 10

    def test_reset_records_current_value(self):
        # Covers AE4: odometer 4_10 -> 0_20 after a reboot records 20, not -390.
        assert delta(4_10, 20) == 20

    def test_equal_readings_zero(self):
        assert delta(500, 500) == 0


# --- UsageStateStore ------------------------------------------------------


class TestUsageStateStore:
    def test_round_trips_last(self, tmp_path):
        store = UsageStateStore(str(tmp_path / "usage.json"))
        assert store.get_last() is None
        store.set_last(6_390_904_284)
        assert store.get_last() == 6_390_904_284
        # a fresh handle on the same file reads the persisted value
        assert UsageStateStore(str(tmp_path / "usage.json")).get_last() == 6_390_904_284

    def test_missing_file_reads_as_no_prior(self, tmp_path):
        assert UsageStateStore(str(tmp_path / "nope.json")).get_last() is None

    def test_corrupt_file_reads_as_no_prior(self, tmp_path):
        p = tmp_path / "usage.json"
        p.write_text("{not json")
        assert UsageStateStore(str(p)).get_last() is None


# --- cycle_start() --------------------------------------------------------


class TestCycleStart:
    def test_before_cycle_day_uses_previous_month(self):
        # 23rd, cycle day 24 -> most recent 24th is last month.
        assert cycle_start(_epoch(2026, 6, 23), 24) == _epoch(2026, 5, 24, 0, 0)

    def test_after_cycle_day_uses_this_month(self):
        assert cycle_start(_epoch(2026, 6, 25), 24) == _epoch(2026, 6, 24, 0, 0)

    def test_on_cycle_day_uses_this_month(self):
        assert cycle_start(_epoch(2026, 6, 24, 12), 24) == _epoch(2026, 6, 24, 0, 0)

    def test_january_rolls_to_previous_december(self):
        assert cycle_start(_epoch(2026, 1, 10), 24) == _epoch(2025, 12, 24, 0, 0)

    def test_day_beyond_short_month_clamps(self):
        # cycle day 31, now mid-March -> previous month Feb clamped to the 28th.
        assert cycle_start(_epoch(2026, 3, 15), 31) == _epoch(2026, 2, 28, 0, 0)


# --- cycle_used() ---------------------------------------------------------


class TestCycleUsed:
    def test_sums_only_points_at_or_after_cycle_start(self):
        # Covers AE1 (the data half): cycle total is the sum of deltas since
        # the cycle start; older points are excluded.
        h = InMemoryHistoryStore()
        now = _epoch(2026, 6, 23)
        before = _epoch(2026, 5, 23)  # previous cycle
        h.record("network.data_used", before, 1_000)
        h.record("network.data_used", _epoch(2026, 5, 24, 1), 2_000)
        h.record("network.data_used", _epoch(2026, 6, 1), 3_000)
        # cycle start for now is 2026-05-24, so the 05-23 point is excluded.
        assert cycle_used(h, now, 24) == 2_000 + 3_000

    def test_empty_history_is_zero(self):
        assert cycle_used(InMemoryHistoryStore(), _epoch(2026, 6, 23), 24) == 0

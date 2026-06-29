"""Victron telemetry: normalization, publish shape, staleness, bad-key resilience.

Parsing/decryption belongs to the victron-ble library; these tests cover our
layer with stub parsed objects. Golden-dump tests load real advertisement
fixtures captured on the van (skipped until captured — see fixtures/victron/).
"""

import json
from enum import Enum
from pathlib import Path

import pytest

from vancore.bus import InMemoryBus
from vancore.victron.normalize import normalize
from vancore.victron.service import VictronService

FIXTURES = Path(__file__).parent / "fixtures" / "victron"


class ChargeState(Enum):
    BULK = 3


class StubBatteryMonitor:
    def get_soc(self):
        return 87.0

    def get_voltage(self):
        return 13.2

    def get_current(self):
        return -4.5

    def get_consumed_ah(self):
        return -12.0

    def get_remaining_mins(self):
        return 1240


class StubSolarCharger:
    def get_solar_power(self):
        return 142.0

    def get_battery_charging_current(self):
        return 10.5

    def get_battery_voltage(self):
        return 13.4

    def get_yield_today(self):
        return 0.41

    def get_charge_state(self):
        return ChargeState.BULK


class StubOrion:
    def get_input_voltage(self):
        return 14.2

    def get_output_voltage(self):
        return 13.6

    def get_charge_state(self):
        return ChargeState.BULK


def test_normalize_battery_monitor():
    kind, payload = normalize(StubBatteryMonitor())
    assert kind == "battery"
    assert payload["soc"] == 87.0
    assert payload["voltage"] == 13.2
    assert payload["current"] == -4.5
    assert payload["power"] == pytest.approx(13.2 * -4.5)


def test_normalize_solar_charger():
    kind, payload = normalize(StubSolarCharger())
    assert kind == "solar"
    assert payload["solar_power"] == 142.0
    assert payload["charge_state"] == "bulk"


def test_normalize_orion():
    kind, payload = normalize(StubOrion())
    assert kind == "dcdc"
    assert payload["input_voltage"] == 14.2


def test_unknown_device_kind_rejected():
    with pytest.raises(ValueError):
        normalize(object())


class StubReader:
    """Stands in for the victron-ble decrypt+parse step."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def parse(self, mac, raw):
        if self.error:
            raise self.error
        return self.result


def test_service_publishes_retained_with_timestamp_and_fresh_flag():
    bus = InMemoryBus()
    service = VictronService(bus, StubReader(result=StubBatteryMonitor()), clock=lambda: 1000.0)
    service.handle_advertisement("aa:bb", b"raw")
    payload = bus.latest("telemetry/battery")
    assert payload["soc"] == 87.0
    assert payload["ts"] == 1000.0
    assert payload["stale"] is False


def test_parse_failure_is_swallowed_and_nothing_published():
    bus = InMemoryBus()
    service = VictronService(bus, StubReader(error=ValueError("bad key")), clock=lambda: 0)
    service.handle_advertisement("aa:bb", b"raw")  # must not raise
    assert bus.latest("telemetry/battery") is None


def test_reader_skips_non_instant_readout_record():
    """A non-0x10 record (e.g. the SmartShunt's 0x02 broadcast) is flagged
    skippable rather than raised as a decode error."""
    from vancore.victron.reader import UnknownVictronRecord, VictronReader

    reader = VictronReader({"aa:bb": "00" * 16})
    with pytest.raises(UnknownVictronRecord):
        reader.parse("aa:bb", bytes.fromhex("0286bb1442a0e9e8"))


def test_unknown_record_is_skipped_quietly():
    from vancore.victron.reader import UnknownVictronRecord

    bus = InMemoryBus()
    service = VictronService(bus, StubReader(error=UnknownVictronRecord("x")), clock=lambda: 0)
    service.handle_advertisement("aa:bb", b"\x02whatever")  # must not raise
    assert bus.latest("telemetry/battery") is None


def test_stale_topic_remarked_after_max_age():
    now = {"t": 1000.0}
    bus = InMemoryBus()
    service = VictronService(
        bus, StubReader(result=StubBatteryMonitor()), clock=lambda: now["t"], max_age_s=300
    )
    service.handle_advertisement("aa:bb", b"raw")
    now["t"] = 1400.0
    service.check_staleness()
    payload = bus.latest("telemetry/battery")
    assert payload["stale"] is True
    assert payload["soc"] == 87.0  # values preserved, flagged not frozen


def test_fresh_topic_not_marked_stale():
    bus = InMemoryBus()
    service = VictronService(
        bus, StubReader(result=StubBatteryMonitor()), clock=lambda: 1000.0, max_age_s=300
    )
    service.handle_advertisement("aa:bb", b"raw")
    service.check_staleness()
    assert bus.latest("telemetry/battery")["stale"] is False


golden_files = sorted(FIXTURES.glob("*.json")) if FIXTURES.exists() else []


@pytest.mark.skipif(not golden_files, reason="no golden dumps captured yet (capture on the van)")
@pytest.mark.parametrize("path", golden_files, ids=lambda p: p.stem)
def test_golden_advertisement_decodes(path):
    from vancore.victron.reader import VictronReader

    case = json.loads(path.read_text())
    reader = VictronReader({case["mac"]: case["key"]})
    parsed = reader.parse(case["mac"], bytes.fromhex(case["raw_hex"]))
    kind, payload = normalize(parsed)
    assert kind == case["kind"]
    for field, expected in case["expected"].items():
        assert payload[field] == pytest.approx(expected)

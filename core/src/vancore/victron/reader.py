"""Decrypt-and-parse step over the victron-ble library.

Keys are per-device, pulled from the VictronConnect app (Instant Readout
must be enabled on each device).
"""

from victron_ble.devices import detect_device_type

# Victron's encrypted "Instant Readout" payload is manufacturer record type 0x10.
# Devices also broadcast other record types under the same company id (e.g. the
# SmartShunt emits a 0x02 record); we can neither use nor decrypt those, so they
# are skipped quietly rather than treated as decode failures.
INSTANT_READOUT_RECORD = 0x10


class UnknownVictronRecord(ValueError):
    """Advertisement isn't a decodable Instant Readout product record — skip it."""


class VictronReader:
    def __init__(self, keys: dict[str, str]):
        self._keys = {mac.lower(): key for mac, key in keys.items()}
        self._parsers: dict[str, object] = {}

    def parse(self, mac: str, raw: bytes):
        if not raw or raw[0] != INSTANT_READOUT_RECORD:
            raise UnknownVictronRecord(f"non-Instant-Readout record from {mac}")
        mac = mac.lower()
        key = self._keys.get(mac)
        if key is None:
            raise ValueError(f"no advertisement key configured for {mac}")
        parser = self._parsers.get(mac)
        if parser is None:
            device_class = detect_device_type(raw)
            if device_class is None:
                raise UnknownVictronRecord(f"unrecognized Victron advertisement from {mac}")
            parser = self._parsers[mac] = device_class(key)
        return parser.parse(raw)

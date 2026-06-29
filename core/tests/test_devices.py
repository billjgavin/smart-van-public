"""Driver contract suite: every Light driver must satisfy these behaviors.

The contract runs against FakeLight directly and ShellyLight backed by a
stateful mock Shelly device, so the two drivers are interchangeable to
every consumer (agent tools, web endpoints).
"""

import httpx
import pytest

from vancore.devices.base import LightState
from vancore.devices.fake_light import FakeLight
from vancore.devices.registry import Registry, UnknownDeviceError
from vancore.devices.shelly_light import ShellyLight


class MockShelly:
    """Minimal stateful Gen2+ RPC Light endpoint for one channel."""

    def __init__(self):
        self.on = False
        self.brightness = 100

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if request.url.path == "/rpc/Light.Set":
            if "on" in params:
                self.on = params["on"] == "true"
            if "brightness" in params:
                self.brightness = int(params["brightness"])
            return httpx.Response(200, json={"was_on": self.on})
        if request.url.path == "/rpc/Light.GetStatus":
            return httpx.Response(
                200, json={"id": int(params["id"]), "output": self.on, "brightness": self.brightness}
            )
        return httpx.Response(404, json={"code": 404})


@pytest.fixture(params=["fake", "shelly"])
def light(request):
    if request.param == "fake":
        return FakeLight("bench")
    mock = MockShelly()
    transport = httpx.MockTransport(mock.handler)
    return ShellyLight("bench", host="192.0.2.1", channel=0, transport=transport)


class TestLightContract:
    def test_starts_off(self, light):
        assert light.state().on is False

    def test_switch_on_off(self, light):
        light.switch_on()
        assert light.state().on is True
        light.switch_off()
        assert light.state().on is False

    def test_set_level_turns_on_at_level(self, light):
        light.set_level(0.4)
        state = light.state()
        assert state.on is True
        assert state.level == pytest.approx(0.4, abs=0.01)

    def test_set_level_zero_turns_off(self, light):
        light.set_level(0.8)
        light.set_level(0)
        assert light.state().on is False

    def test_set_level_is_idempotent(self, light):
        light.set_level(0.4)
        first = light.state()
        light.set_level(0.4)
        assert light.state() == first

    def test_rejects_out_of_range_level(self, light):
        with pytest.raises(ValueError):
            light.set_level(1.5)
        with pytest.raises(ValueError):
            light.set_level(-0.1)

    def test_state_is_a_lightstate(self, light):
        assert isinstance(light.state(), LightState)


class TestRegistry:
    CONFIG = {
        "devices": [
            {"name": "spots", "driver": "fake"},
            {"name": "bed", "driver": "fake"},
        ]
    }

    def test_lookup_by_name(self):
        registry = Registry.from_config(self.CONFIG)
        assert registry.get("spots").name == "spots"

    def test_unknown_name_lists_known_devices(self):
        registry = Registry.from_config(self.CONFIG)
        with pytest.raises(UnknownDeviceError) as exc:
            registry.get("garage")
        assert "spots" in str(exc.value) and "bed" in str(exc.value)

    def test_lights_returns_all_light_devices(self):
        registry = Registry.from_config(self.CONFIG)
        assert {light.name for light in registry.lights()} == {"spots", "bed"}

    def test_shelly_from_config(self):
        registry = Registry.from_config(
            {"devices": [{"name": "spots", "driver": "shelly", "host": "192.0.2.1", "channel": 2}]}
        )
        assert isinstance(registry.get("spots"), ShellyLight)

    def test_unknown_driver_rejected(self):
        with pytest.raises(ValueError, match="driver"):
            Registry.from_config({"devices": [{"name": "x", "driver": "zigbee"}]})

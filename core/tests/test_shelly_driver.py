"""Shelly-specific behavior: RPC wire format and failure handling."""

import httpx
import pytest

from vancore.devices.base import DeviceUnavailable
from vancore.devices.shelly_light import ShellyLight


def capture_transport(requests: list, response: httpx.Response | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response or httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def test_set_level_issues_light_set_with_channel_and_brightness():
    seen: list[httpx.Request] = []
    light = ShellyLight("spots", host="192.0.2.1", channel=2, transport=capture_transport(seen))
    light.set_level(0.4)
    request = seen[0]
    assert request.url.path == "/rpc/Light.Set"
    assert request.url.params["id"] == "2"
    assert request.url.params["on"] == "true"
    assert request.url.params["brightness"] == "40"


def test_set_level_zero_sends_off_without_brightness_zero_floor():
    seen: list[httpx.Request] = []
    light = ShellyLight("spots", host="192.0.2.1", channel=0, transport=capture_transport(seen))
    light.set_level(0)
    assert seen[0].url.params["on"] == "false"


def test_connection_failure_raises_device_unavailable():
    def boom(request):
        raise httpx.ConnectError("refused")

    light = ShellyLight("spots", host="192.0.2.1", channel=0, transport=httpx.MockTransport(boom))
    with pytest.raises(DeviceUnavailable, match="spots"):
        light.switch_on()


def test_http_error_status_raises_device_unavailable():
    transport = httpx.MockTransport(lambda r: httpx.Response(500, json={"code": 500}))
    light = ShellyLight("spots", host="192.0.2.1", channel=0, transport=transport)
    with pytest.raises(DeviceUnavailable):
        light.switch_on()


def test_state_clamps_out_of_range_brightness_from_device():
    transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"id": 0, "output": True, "brightness": 102})
    )
    light = ShellyLight("spots", host="192.0.2.1", channel=0, transport=transport)
    assert light.state().level == 1.0

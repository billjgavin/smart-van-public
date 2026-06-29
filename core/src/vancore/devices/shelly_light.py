"""Light driver for a Shelly Plus RGBW PM channel in "light" profile,
spoken over the local Gen2+ RPC HTTP API (no cloud)."""

import httpx

from vancore.devices.base import DeviceUnavailable, Light, LightState, validate_level


class ShellyLight(Light):
    def __init__(self, name: str, host: str, channel: int, transport: httpx.BaseTransport | None = None):
        super().__init__(name)
        self.channel = channel
        self._client = httpx.Client(
            base_url=f"http://{host}", timeout=3.0, transport=transport
        )

    def _rpc(self, method: str, **params) -> dict:
        try:
            response = self._client.get(f"/rpc/{method}", params={"id": self.channel, **params})
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            raise DeviceUnavailable(f"{self.name}: {method} failed ({exc})") from exc

    def set_level(self, level: float) -> None:
        level = validate_level(level)
        if level == 0:
            self._rpc("Light.Set", on="false")
        else:
            self._rpc("Light.Set", on="true", brightness=round(level * 100))

    def switch_on(self) -> None:
        self._rpc("Light.Set", on="true")

    def switch_off(self) -> None:
        self._rpc("Light.Set", on="false")

    def state(self) -> LightState:
        status = self._rpc("Light.GetStatus")
        # clamp: keep the 0–1 LightState contract even if firmware reports oddly
        return LightState(on=status["output"], level=min(max(status["brightness"] / 100, 0.0), 1.0))

"""Config-driven device registry: the single place drivers are wired up."""

from pathlib import Path

import yaml

from vancore.devices.base import DeviceError, Light
from vancore.devices.fake_light import FakeLight
from vancore.devices.shelly_light import ShellyLight


class UnknownDeviceError(DeviceError):
    pass


def _build(spec: dict) -> Light:
    driver = spec.get("driver")
    if driver == "fake":
        return FakeLight(spec["name"])
    if driver == "shelly":
        return ShellyLight(spec["name"], host=spec["host"], channel=spec.get("channel", 0))
    raise ValueError(f"unknown driver {driver!r} for device {spec.get('name')!r}")


class Registry:
    def __init__(self, devices: dict[str, Light]):
        self._devices = devices

    @classmethod
    def from_config(cls, config: dict) -> "Registry":
        devices = [_build(spec) for spec in config.get("devices", [])]
        return cls({device.name: device for device in devices})

    @classmethod
    def from_file(cls, path: str | Path) -> "Registry":
        with open(path) as f:
            return cls.from_config(yaml.safe_load(f))

    def get(self, name: str) -> Light:
        try:
            return self._devices[name]
        except KeyError:
            known = ", ".join(sorted(self._devices)) or "none configured"
            raise UnknownDeviceError(f"no device named {name!r} (known: {known})") from None

    def lights(self) -> list[Light]:
        return [d for d in self._devices.values() if isinstance(d, Light)]

    def light_names(self) -> list[str]:
        return [light.name for light in self.lights()]

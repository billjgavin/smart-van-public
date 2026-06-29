"""Capability interfaces and errors for van devices.

Drivers implement capabilities (Light for v1; heater/electrical later) so
consumers — agent tools, web endpoints — never see driver specifics. New
hardware means a new driver module, not a new interface.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class DeviceError(Exception):
    """Base class for device-layer failures."""


class DeviceUnavailable(DeviceError):
    """The device could not be reached or refused the command."""


@dataclass(frozen=True)
class LightState:
    on: bool
    level: float  # 0.0–1.0, meaningful even while off (last set level)


def validate_level(level: float) -> float:
    if not 0.0 <= level <= 1.0:
        raise ValueError(f"light level must be between 0 and 1, got {level}")
    return float(level)


class Light(ABC):
    """A switchable, dimmable light."""

    def __init__(self, name: str):
        self.name = name

    @abstractmethod
    def set_level(self, level: float) -> None:
        """Set brightness 0.0–1.0; zero switches the light off."""

    @abstractmethod
    def switch_on(self) -> None: ...

    @abstractmethod
    def switch_off(self) -> None: ...

    @abstractmethod
    def state(self) -> LightState: ...

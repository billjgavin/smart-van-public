"""In-memory Light driver: the reference implementation for the contract
suite and the development stand-in until real hardware is wired."""

from vancore.devices.base import Light, LightState, validate_level


class FakeLight(Light):
    def __init__(self, name: str):
        super().__init__(name)
        self._on = False
        self._level = 1.0

    def set_level(self, level: float) -> None:
        level = validate_level(level)
        if level == 0:
            self._on = False
        else:
            self._on = True
            self._level = level

    def switch_on(self) -> None:
        self._on = True

    def switch_off(self) -> None:
        self._on = False

    def state(self) -> LightState:
        return LightState(on=self._on, level=self._level)

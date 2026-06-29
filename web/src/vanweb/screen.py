"""Kiosk screen-power control (R13).

The Chromium kiosk cannot run X commands itself, so the web backend sleeps the
display server-side: ``POST /api/screen/sleep`` -> ``xset dpms force off`` on
the Orin's X session. Wake needs no endpoint — DPMS wakes on any input, so a
screen tap wakes the panel for free.

A ``runner`` callable is injected for tests (mirroring RUT955Client); the
default shells out via subprocess. The laptop/dev default is a no-op so logic
runs with no display attached.
"""

import logging
import shlex
import subprocess
from abc import ABC, abstractmethod

log = logging.getLogger(__name__)

DEFAULT_SLEEP_CMD = "xset dpms force off"


def _subprocess_runner(command: str) -> None:
    subprocess.run(shlex.split(command), check=True, timeout=5)


class ScreenController(ABC):
    @abstractmethod
    def sleep(self) -> None:
        """Put the display to sleep. Raises on failure for the caller to handle."""


class XsetScreenController(ScreenController):
    def __init__(self, command: str = DEFAULT_SLEEP_CMD, runner=None):
        self._command = command
        self._run = runner or _subprocess_runner

    def sleep(self) -> None:
        self._run(self._command)


class NoopScreenController(ScreenController):
    """Laptop/dev default — there is no display to sleep."""

    def sleep(self) -> None:
        pass

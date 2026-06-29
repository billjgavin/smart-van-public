"""Kiosk screen control (R13): POST /api/screen/sleep; wake is DPMS-on-input."""

import subprocess

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry

from vanweb.app import create_app
from vanweb.screen import (
    DEFAULT_SLEEP_CMD,
    NoopScreenController,
    XsetScreenController,
)


def _gps():
    class _Stub:
        def location(self):
            return {"available": False}

    return _Stub()


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


def _client(registry, screen):
    app = create_app(bus=InMemoryBus(), registry=registry, gps=_gps(), screen=screen)
    return TestClient(app)


class TestController:
    def test_xset_runs_configured_command(self):
        calls = []
        ctrl = XsetScreenController(runner=calls.append)
        ctrl.sleep()
        assert calls == [DEFAULT_SLEEP_CMD]

    def test_noop_is_safe(self):
        NoopScreenController().sleep()  # must not raise, must not shell out


class TestScreenApi:
    def test_sleep_invokes_controller_and_returns_200(self, registry):
        calls = []
        client = _client(registry, XsetScreenController(runner=calls.append))
        r = client.post("/api/screen/sleep")
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert calls == [DEFAULT_SLEEP_CMD]

    def test_runner_failure_is_graceful_not_500(self, registry):
        def boom(cmd):
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)

        client = _client(registry, XsetScreenController(runner=boom))
        r = client.post("/api/screen/sleep")
        assert r.status_code == 200
        assert r.json()["ok"] is False

    def test_default_controller_is_noop_safe(self, registry):
        # No screen injected -> laptop default never shells out, still 200.
        app = create_app(bus=InMemoryBus(), registry=registry, gps=_gps())
        assert TestClient(app).post("/api/screen/sleep").json()["ok"] is True

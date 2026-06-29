"""Lights tool: schema sanity and dispatch onto the device layer."""

import pytest

from vancore.devices import FakeLight, Registry

from vanagent.tools import ToolBox


@pytest.fixture
def registry():
    return Registry.from_config(
        {"devices": [{"name": "spots", "driver": "fake"}, {"name": "bed", "driver": "fake"}]}
    )


@pytest.fixture
def toolbox(registry):
    return ToolBox(registry)


def test_definitions_describe_control_lights(toolbox):
    names = [d["function"]["name"] for d in toolbox.definitions()]
    assert "control_lights" in names


def test_on_action_switches_all_lights(toolbox, registry):
    toolbox.call("control_lights", {"action": "on"})
    assert all(light.state().on for light in registry.lights())


def test_off_action(toolbox, registry):
    toolbox.call("control_lights", {"action": "on"})
    toolbox.call("control_lights", {"action": "off"})
    assert not any(light.state().on for light in registry.lights())


def test_dim_action_sets_level_from_percent(toolbox, registry):
    toolbox.call("control_lights", {"action": "dim", "level": 30})
    assert registry.get("spots").state().level == pytest.approx(0.3)


def test_named_light_only(toolbox, registry):
    toolbox.call("control_lights", {"action": "on", "light": "bed"})
    assert registry.get("bed").state().on is True
    assert registry.get("spots").state().on is False


def test_unknown_light_returns_error_string_not_raise(toolbox):
    result = toolbox.call("control_lights", {"action": "on", "light": "garage"})
    assert "garage" in result and "spots" in result


def test_unknown_tool_returns_error_string(toolbox):
    result = toolbox.call("open_roof", {})
    assert "unknown tool" in result.lower()


def test_tool_name_with_stray_invisible_chars_still_dispatches(toolbox, registry):
    # gemma4:e2b sometimes emits a tool name with a trailing zero-width space
    # (U+200B); an exact match would reject it as "unknown tool". The dispatcher
    # normalizes the name so the real tool still fires.
    ok, text = toolbox.invoke("control_lights​", {"action": "on"})
    assert ok
    assert all(light.state().on for light in registry.lights())


def test_device_failure_returns_error_string(registry):
    class BrokenLight(FakeLight):
        def switch_on(self):
            from vancore.devices import DeviceUnavailable

            raise DeviceUnavailable(f"{self.name}: unreachable")

    broken = Registry({"spots": BrokenLight("spots")})
    result = ToolBox(broken).call("control_lights", {"action": "on"})
    assert "unreachable" in result


def test_dim_without_level_defaults_to_50_and_says_so(toolbox, registry):
    result = toolbox.call("control_lights", {"action": "dim"})
    assert registry.get("spots").state().level == pytest.approx(0.5)
    assert "50" in result and "None" not in result


def test_confirmation_is_speakable_not_protocol_ish(toolbox):
    # Tool results are spoken aloud (U1/KTD1), so they read as plain English,
    # not "ok: spots on". The reply ends with a sentence-final period.
    on = toolbox.call("control_lights", {"action": "on"})
    assert on[0].isupper() and on.endswith(".") and "ok:" not in on
    dim = toolbox.call("control_lights", {"action": "dim", "level": 20})
    assert "20%" in dim and dim.endswith(".")


def test_lookup_tools_are_registered_and_dispatched(registry):
    # U5: when a Lookups is injected, its intents are offered to the model and
    # dispatched through invoke(), reading the duck-typed GPS client.
    from vanagent.lookups import Lookups

    class FixedGPS:
        def location(self):
            return {"available": True, "lat": 55.95, "lon": -3.19}

    toolbox = ToolBox(registry, lookups=Lookups(gps=FixedGPS()))
    names = [d["function"]["name"] for d in toolbox.definitions()]
    assert "control_lights" in names and "current_location" in names
    ok, text = toolbox.invoke("current_location", {})
    assert ok and "55.95" in text


def test_lookups_absent_means_only_control_lights(toolbox):
    names = [d["function"]["name"] for d in toolbox.definitions()]
    assert names == ["control_lights"]

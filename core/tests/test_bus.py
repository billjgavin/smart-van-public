"""Bus seam: InMemoryBus is the test/development fake for MQTT."""

from vancore.bus import InMemoryBus


def test_subscriber_receives_published_payload():
    bus = InMemoryBus()
    seen = []
    bus.subscribe("telemetry/", lambda topic, payload: seen.append((topic, payload)))
    bus.publish("telemetry/battery", {"soc": 87})
    assert seen == [("telemetry/battery", {"soc": 87})]


def test_prefix_subscription_ignores_other_topics():
    bus = InMemoryBus()
    seen = []
    bus.subscribe("telemetry/", lambda topic, payload: seen.append(topic))
    bus.publish("lights/spots", {"on": True})
    assert seen == []


def test_retained_payload_available_via_latest():
    bus = InMemoryBus()
    bus.publish("telemetry/battery", {"soc": 87}, retain=True)
    assert bus.latest("telemetry/battery") == {"soc": 87}


def test_latest_returns_none_for_unseen_topic():
    assert InMemoryBus().latest("telemetry/solar") is None

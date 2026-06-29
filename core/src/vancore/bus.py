"""Message bus seam between services (R9 interface, R10 power seam).

InMemoryBus serves tests and single-process development; MqttBus carries the
same contract over mosquitto in deployment. Consumers depend only on Bus.
"""

import json
from abc import ABC, abstractmethod
from collections.abc import Callable

Subscriber = Callable[[str, dict], None]


class Bus(ABC):
    @abstractmethod
    def publish(self, topic: str, payload: dict, retain: bool = False) -> None: ...

    @abstractmethod
    def subscribe(self, prefix: str, callback: Subscriber) -> None: ...

    @abstractmethod
    def latest(self, topic: str) -> dict | None:
        """Most recent retained payload for a topic, if any."""


class InMemoryBus(Bus):
    def __init__(self):
        self._subscribers: list[tuple[str, Subscriber]] = []
        self._retained: dict[str, dict] = {}

    def publish(self, topic: str, payload: dict, retain: bool = False) -> None:
        if retain:
            self._retained[topic] = payload
        for prefix, callback in self._subscribers:
            if topic.startswith(prefix):
                callback(topic, payload)

    def subscribe(self, prefix: str, callback: Subscriber) -> None:
        self._subscribers.append((prefix, callback))

    def latest(self, topic: str) -> dict | None:
        return self._retained.get(topic)


class MqttBus(Bus):
    """Thin adapter over paho-mqtt; verified against mosquitto on the Orin."""

    def __init__(self, host: str = "localhost", port: int = 1883):
        import paho.mqtt.client as mqtt

        self._retained: dict[str, dict] = {}
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self._client.connect(host, port)
        self._client.loop_start()

    def publish(self, topic: str, payload: dict, retain: bool = False) -> None:
        self._client.publish(topic, json.dumps(payload), retain=retain)

    def subscribe(self, prefix: str, callback: Subscriber) -> None:
        def on_message(client, userdata, message):
            payload = json.loads(message.payload)
            self._retained[message.topic] = payload
            callback(message.topic, payload)

        self._client.subscribe(f"{prefix}#")
        self._client.message_callback_add(f"{prefix}#", on_message)

    def latest(self, topic: str) -> dict | None:
        return self._retained.get(topic)

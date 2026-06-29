"""Run the Victron telemetry service (Orin deployment entry point).

    python -m vancore.victron config/van.yaml

Config keys used: mqtt.host, victron.keys (mac -> advertisement key).
"""

import logging
import sys

import yaml

from vancore.bus import MqttBus
from vancore.victron.reader import VictronReader
from vancore.victron.service import VictronService


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = yaml.safe_load(open(sys.argv[1]))
    bus = MqttBus(config.get("mqtt", {}).get("host", "localhost"))
    reader = VictronReader(config["victron"]["keys"])
    VictronService(bus, reader).run()


if __name__ == "__main__":
    main()

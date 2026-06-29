"""Run the web app.

    python -m vanweb [config.yaml]

Config (YAML): devices (vancore registry), mqtt host, rut955 credentials,
camera_url, data_dir. Without a config, runs in demo mode: FakeLight, simulated
telemetry, and a fixed GPS point — full dashboard on a laptop, no van.

The tile dashboard's seams are wired here: an on-disk history store + recorder
and a per-surface layout store in deployment (under data_dir on the Orin's NVMe),
their in-memory/ephemeral equivalents in demo mode. Screen sleep shells xset on
the van and is a no-op off it.
"""

import os
import sys
import tempfile

import uvicorn
import yaml

from vancore.bus import InMemoryBus
from vancore.devices import Registry
from vancore.history import InMemoryHistoryStore, SqliteHistoryStore

from vanweb.app import create_app
from vanweb.data_usage import UsageStateStore
from vanweb.gps import RUT955Client
from vanweb.layout_store import LayoutStore
from vanweb.network_poller import start_network_poller
from vanweb.router import RouterClient
from vanweb.screen import XsetScreenController


def main() -> None:
    if len(sys.argv) > 1:
        config = yaml.safe_load(open(sys.argv[1]))
        from vancore.bus import MqttBus

        bus = MqttBus(config.get("mqtt", {}).get("host", "localhost"))
        bus.subscribe("telemetry/", lambda topic, payload: None)  # warm retained cache
        registry = Registry.from_config(config)
        rut = config.get("rut955")
        if rut:
            gps = RUT955Client(rut["host"], rut.get("ssh_user", "root"))
        else:
            from vanweb.demo import DemoGPS

            gps = DemoGPS()
        camera_url = config.get("camera_url")

        # Persist history + layouts under data_dir (defaults to the user's data
        # home; on the Orin this lands on the 1TB NVMe — survives reboots).
        data_dir = config.get("data_dir") or os.path.expanduser("~/.local/share/vanweb")
        os.makedirs(data_dir, exist_ok=True)
        history = SqliteHistoryStore(os.path.join(data_dir, "history.db"))
        layout = LayoutStore(os.path.join(data_dir, "layouts.json"))
        screen = XsetScreenController()  # kiosk runs under the Orin's X session

        # Network tile: a RouterClient over the same SSH path as GPS, an
        # in-process poller driving reset-proof consumption, and the plan
        # allowance/cycle-start for the gauge. Same host/ssh_user as the router.
        router = None
        allowance_gb = None
        cycle_start_day = 1
        if rut:
            router = RouterClient(rut["host"], rut.get("ssh_user", "root"))
            allowance_gb = rut.get("allowance_gb")
            cycle_start_day = rut.get("cycle_start_day", 1)
            usage_store = UsageStateStore(os.path.join(data_dir, "data_usage.json"))
            start_network_poller(
                router, usage_store, bus,
                interval_s=rut.get("poll_interval_s", 60),
                iface=rut.get("data_iface", "wwan0"),
            )
    else:
        from vanweb.demo import DemoGPS, DemoNetwork, start_demo_telemetry

        bus = InMemoryBus()
        registry = Registry.from_config(
            {"devices": [{"name": "spots", "driver": "fake"}, {"name": "bed", "driver": "fake"}]}
        )
        start_demo_telemetry(bus)
        # Demo network: fake inbox + always-ok controls; status/usage ride the
        # demo telemetry above. A 100GB plan starting on the 24th, like the van.
        router = DemoNetwork()
        allowance_gb = 100.0
        cycle_start_day = 24
        # VANCAM_URL lets a laptop run embed a real go2rtc stream without a config file
        # (e.g. http://localhost:1984/stream.html?src=van). Unset → "camera not configured".
        gps, camera_url = DemoGPS(), os.environ.get("VANCAM_URL")

        # Ephemeral on a laptop: history accumulates in memory, layout edits live
        # in a temp file for the run; screen sleep defaults to a no-op.
        history = InMemoryHistoryStore()
        layout = LayoutStore(os.path.join(tempfile.mkdtemp(prefix="vanweb-demo-"), "layouts.json"))
        screen = None

    app = create_app(
        bus, registry, gps, camera_url, history=history, layout=layout, screen=screen,
        router=router, allowance_gb=allowance_gb, cycle_start_day=cycle_start_day,
    )
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()

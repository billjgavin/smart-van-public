"""GPS position from the Teltonika RUT955.

This RUT955 runs RutOS 6.06, which predates the RutOS 7.x JSON REST API
(`/api/login` + `/api/gps/position/status`). Instead we read the router's
`gpsctl` utility over SSH. gpsctl emits one value per invocation, so a single
ssh round-trip runs them in order and we parse the lines.

A `runner` callable is injected for tests; the default shells out to `ssh`.
How to authenticate to the router (key, the legacy ssh-rsa algos that the old
dropbear needs, identity) lives in the Orin's ~/.ssh/config, not here — the
code just "ssh's to the router and runs gpsctl". The `.location()` contract is
unchanged from the old HTTP client, so the web app and dashboard are untouched.
"""

import logging
import subprocess

log = logging.getLogger(__name__)

# gpsctl prints one value per call; order here MUST match the command below.
_FIELDS = ("status", "lat", "lon", "speed", "satellites")
_GPSCTL_CMD = "gpsctl -s; gpsctl -i; gpsctl -x; gpsctl -v; gpsctl -p"


def _ssh_runner(host: str, user: str):
    argv = [
        "ssh",
        "-o", "BatchMode=yes",      # never prompt — this runs under systemd
        "-o", "ConnectTimeout=4",
        f"{user}@{host}",
        _GPSCTL_CMD,
    ]

    def run() -> str:
        return subprocess.run(
            argv, capture_output=True, text=True, timeout=8, check=True
        ).stdout

    return run


class RUT955Client:
    def __init__(self, host: str, user: str = "root", runner=None):
        self._run = runner or _ssh_runner(host, user)

    def location(self) -> dict:
        try:
            lines = [ln.strip() for ln in self._run().splitlines() if ln.strip()]
            values = dict(zip(_FIELDS, lines))
            lat = float(values["lat"])
            lon = float(values["lon"])
            # No satellite fix → gpsctl returns 0.0/0.0; report unavailable so
            # the dashboard shows "no fix" rather than a point off West Africa.
            if lat == 0.0 and lon == 0.0:
                return {"available": False}
            return {
                "available": True,
                "lat": lat,
                "lon": lon,
                "speed": float(values.get("speed") or 0),
                "satellites": int(float(values.get("satellites") or 0)),
            }
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
            log.warning("GPS unavailable: %s", exc)
            return {"available": False}

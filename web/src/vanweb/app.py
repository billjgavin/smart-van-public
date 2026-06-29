"""FastAPI app: telemetry, GPS, lights, camera embed, dashboard pages.

Dependencies (bus, registry, gps) are injected by the caller so tests run
against fakes and deployment wires MqttBus + real devices + the router.
"""

import logging
import time
import urllib.request
from pathlib import Path
from typing import Literal
from urllib.error import URLError

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from vancore.bus import Bus
from vancore.devices import DeviceUnavailable, Registry, UnknownDeviceError
from vancore.history import HistoryStore

from vanweb.data_usage import cycle_used
from vanweb.history_recorder import HistoryRecorder
from vanweb.layout_store import SURFACES, LayoutStore
from vanweb.screen import NoopScreenController, ScreenController

log = logging.getLogger(__name__)

TEMPLATES = Path(__file__).parent / "templates"
# Paper-Pixels design system + shared dashboard UI, vendored from billgavin-site
# (see static/VENDORED.md). Served locally so the van is offline-safe on 4G.
STATIC = Path(__file__).parent / "static"
TELEMETRY_KINDS = ("battery", "solar", "dcdc")
# MVNO data plans bill in decimal GB (1 GB = 1e9 bytes), so the gauge does too.
BYTES_PER_GB = 1_000_000_000
# Drill-in time ranges (KTD9): label -> window length in seconds.
HISTORY_RANGES = {"1h": 3600, "24h": 86400, "7d": 604800}
# go2rtc endpoints for the "van" stream, reverse-proxied so the camera is
# same-origin and reachable through the Cloudflare tunnel (ADR-028).
CAMERA_SNAPSHOT_PATH = "/api/frame.jpeg?src=van"
CAMERA_STREAM_PATH = "/api/stream.mjpeg?src=van"
_CAMERA_CHUNK = 8192


def _default_camera_opener(url: str):
    # 10s connect/read budget; a hung go2rtc surfaces as a clean 503, not a hang.
    return urllib.request.urlopen(url, timeout=10)  # noqa: S310 (local trusted base)


def _close(resp) -> None:
    close = getattr(resp, "close", None)
    if close:
        close()


class LightCommand(BaseModel):
    level: float = Field(ge=0.0, le=1.0)


class TileModel(BaseModel):
    id: str
    type: Literal["battery", "solar", "lights", "voice", "camera", "location", "network"]
    size: Literal["compact", "wide", "tall", "hero"]
    col: int
    row: int


def create_app(
    bus: Bus,
    registry: Registry,
    gps,
    camera_url: str | None = None,
    history: HistoryStore | None = None,
    layout: LayoutStore | None = None,
    screen: ScreenController | None = None,
    go2rtc_base: str = "http://localhost:1984",
    camera_opener=None,
    router=None,
    allowance_gb: float | None = None,
    cycle_start_day: int = 1,
) -> FastAPI:
    app = FastAPI(title="smart-van")
    templates = Jinja2Templates(directory=TEMPLATES)
    if STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # Keep the live surfaces revalidating so a deploy is always picked up. The
    # dashboard is a graph of vendored ES modules under /static; without a cache
    # directive the browser reuses old modules across a deploy, and because ES
    # imports link by name a stale module missing a newly-added export (e.g.
    # pickSurface) fails the whole graph silently — no tiles render. The same
    # applies to the HTML pages (a stale page carries a stale inline module) and
    # to the JSON API (telemetry must be fresh, not browser-cached). `no-cache`
    # forces a conditional revalidation each load: a cheap 304 when unchanged, the
    # fresh bytes the moment a deploy changes them. ETag/Last-Modified still apply.
    # This matters most when Cloudflare's Browser Cache TTL is "Respect Existing
    # Headers"; setdefault leaves any route that sets its own directive alone.
    @app.middleware("http")
    async def _revalidate_dynamic(request: Request, call_next):
        response = await call_next(request)
        ctype = response.headers.get("content-type", "")
        if (
            request.url.path.startswith("/static/")
            or ctype.startswith("text/html")
            or ctype.startswith("application/json")
        ):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # Reverse-proxy seam: the opener is injected so tests stub go2rtc (ADR-028).
    camera_open = camera_opener or _default_camera_opener

    # Record numeric telemetry over time so the dashboard can graph history.
    if history is not None:
        HistoryRecorder(bus, history)
    # No display attached off the van -> a no-op controller keeps the endpoint live.
    screen = screen or NoopScreenController()

    @app.get("/api/telemetry")
    def telemetry() -> dict:
        return {kind: bus.latest(f"telemetry/{kind}") for kind in TELEMETRY_KINDS}

    @app.get("/api/history")
    def history_series(metric: str, range: str = "24h") -> dict:
        if range not in HISTORY_RANGES:
            raise HTTPException(status_code=422, detail=f"unknown range: {range}")
        if history is None:
            return {"metric": metric, "points": []}
        now = time.time()
        since = now - HISTORY_RANGES[range]
        points = history.query(metric, since=since, until=now)
        return {"metric": metric, "points": [[ts, value] for ts, value in points]}

    @app.get("/api/layout/{surface}")
    def get_layout(surface: str) -> list[dict]:
        if surface not in SURFACES or layout is None:
            raise HTTPException(status_code=404, detail=f"unknown surface: {surface}")
        return layout.get(surface)

    @app.put("/api/layout/{surface}")
    def put_layout(surface: str, tiles: list[TileModel]) -> list[dict]:
        if surface not in SURFACES or layout is None:
            raise HTTPException(status_code=404, detail=f"unknown surface: {surface}")
        saved = [tile.model_dump() for tile in tiles]
        layout.save(surface, saved)
        return saved

    @app.post("/api/screen/sleep")
    def screen_sleep() -> dict:
        # Wake needs no endpoint: DPMS wakes on any input (a screen tap).
        try:
            screen.sleep()
            return {"ok": True}
        except Exception as exc:  # graceful — never 500 on a display hiccup
            log.warning("screen sleep failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    @app.get("/api/location")
    def location() -> dict:
        return gps.location()

    @app.get("/api/network")
    def network() -> dict:
        # Live status is the latest retained telemetry (consistent with
        # /api/telemetry); cycle usage is a sum-query over recorded deltas.
        latest = bus.latest("telemetry/network") or {"available": False}
        used_bytes = 0
        if history is not None:
            used_bytes = cycle_used(history, time.time(), cycle_start_day)
        return {
            **latest,
            "cycle_used_bytes": used_bytes,
            "allowance_gb": allowance_gb,
            "cycle_start_day": cycle_start_day,
        }

    @app.get("/api/network/sms")
    def network_sms() -> dict:
        # SMS is a live read; a down/absent router degrades to an empty inbox.
        if router is None:
            return {"messages": []}
        try:
            return {"messages": router.sms_inbox()}
        except Exception as exc:  # never 500 on a router hiccup
            log.warning("SMS read failed: %s", exc)
            return {"messages": []}

    @app.post("/api/network/modem-restart")
    def network_modem_restart() -> dict:
        return _router_control("restart_modem")

    @app.post("/api/network/reboot")
    def network_reboot() -> dict:
        # Drops the uplink the remote view rides on for ~1-2 min (R10); the
        # warning is surfaced in the UI, the server just fires it.
        return _router_control("reboot")

    def _router_control(action: str) -> dict:
        if router is None:
            return {"ok": False, "error": "router unavailable"}
        try:
            return getattr(router, action)()
        except Exception as exc:  # graceful — mirror screen_sleep, never 500
            log.warning("router %s failed: %s", action, exc)
            return {"ok": False, "error": str(exc)}

    @app.get("/api/voice")
    def voice() -> dict:
        # Latest voice exchange published by the agent process (null until first use).
        return {
            "transcription": bus.latest("voice/transcription"),
            "reply": bus.latest("voice/reply"),
        }

    @app.get("/api/lights")
    def lights() -> list[dict]:
        return [
            {"name": light.name, **vars(light.state())} for light in registry.lights()
        ]

    @app.post("/api/lights/{name}")
    def set_light(name: str, command: LightCommand) -> dict:
        try:
            light = registry.get(name)
            light.set_level(command.level)
            return {"name": name, **vars(light.state())}
        except UnknownDeviceError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DeviceUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Defined as sync `def` so FastAPI runs the blocking urllib I/O in a
    # threadpool. WebRTC can't cross the HTTP-only tunnel; MJPEG/JPEG over plain
    # HTTP proxies trivially (ADR-028).
    @app.get("/api/camera/snapshot")
    def camera_snapshot():
        try:
            resp = camera_open(f"{go2rtc_base}{CAMERA_SNAPSHOT_PATH}")
        except (URLError, OSError) as exc:
            log.warning("camera snapshot upstream unavailable: %s", exc)
            return JSONResponse(status_code=503, content={"error": "camera unavailable"})
        try:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "image/jpeg")
        finally:
            _close(resp)
        return Response(content=data, media_type=ctype)

    @app.get("/api/camera/stream")
    def camera_stream():
        try:
            resp = camera_open(f"{go2rtc_base}{CAMERA_STREAM_PATH}")
        except (URLError, OSError) as exc:
            log.warning("camera stream upstream unavailable: %s", exc)
            return JSONResponse(status_code=503, content={"error": "camera unavailable"})
        # Pass the upstream multipart boundary content-type through unchanged.
        ctype = resp.headers.get("Content-Type", "multipart/x-mixed-replace")

        def relay():
            try:
                while True:
                    chunk = resp.read(_CAMERA_CHUNK)
                    if not chunk:
                        break
                    yield chunk
            finally:
                _close(resp)

        return StreamingResponse(relay(), media_type=ctype)

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        return templates.TemplateResponse(
            request, "dashboard.html", {"camera_url": camera_url, "kiosk": False}
        )

    @app.get("/van", response_class=HTMLResponse)
    def van(request: Request):
        return templates.TemplateResponse(
            request, "dashboard.html", {"camera_url": camera_url, "kiosk": True}
        )

    return app

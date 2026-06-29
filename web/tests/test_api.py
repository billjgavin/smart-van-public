"""Web API against the faked bus, FakeLight registry, and a canned RUT955."""

import subprocess

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry

from vanweb.app import create_app
from vanweb.gps import RUT955Client

# gpsctl output, one value per line: status, lat, lon, speed, satellites.
GPSCTL_FIX = "1\n55.95\n-3.19\n0\n9\n"
GPSCTL_NO_FIX = "0\n0.000000\n0.000000\n0\n0\n"  # gpsd up but no satellite lock


def rut_client(output=GPSCTL_FIX, error=None):
    def runner() -> str:
        if error:
            raise error
        return output

    return RUT955Client("192.168.1.1", runner=runner)


@pytest.fixture
def bus():
    return InMemoryBus()


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


@pytest.fixture
def client(bus, registry):
    return TestClient(create_app(bus=bus, registry=registry, gps=rut_client()))


class TestTelemetry:
    def test_returns_latest_bus_values(self, client, bus):
        bus.publish("telemetry/battery", {"soc": 87, "ts": 1.0, "stale": False}, retain=True)
        bus.publish("telemetry/solar", {"solar_power": 120, "ts": 1.0, "stale": False}, retain=True)
        data = client.get("/api/telemetry").json()
        assert data["battery"]["soc"] == 87
        assert data["solar"]["solar_power"] == 120

    def test_missing_sources_are_null_not_errors(self, client):
        response = client.get("/api/telemetry")
        assert response.status_code == 200
        assert response.json()["battery"] is None

    def test_staleness_flag_passes_through(self, client, bus):
        bus.publish("telemetry/battery", {"soc": 87, "ts": 1.0, "stale": True}, retain=True)
        assert client.get("/api/telemetry").json()["battery"]["stale"] is True


class TestLocation:
    def test_returns_position_from_router(self, client):
        data = client.get("/api/location").json()
        assert data["available"] is True
        assert data["lat"] == 55.95
        assert data["lon"] == -3.19
        assert data["satellites"] == 9

    def test_no_satellite_fix_yields_unavailable(self, bus, registry):
        app = create_app(bus=bus, registry=registry, gps=rut_client(output=GPSCTL_NO_FIX))
        assert TestClient(app).get("/api/location").json()["available"] is False

    def test_router_timeout_yields_unavailable_not_500(self, bus, registry):
        timeout = subprocess.TimeoutExpired(cmd="ssh", timeout=8)
        app = create_app(bus=bus, registry=registry, gps=rut_client(error=timeout))
        response = TestClient(app).get("/api/location")
        assert response.status_code == 200
        assert response.json()["available"] is False


class TestLights:
    def test_list_states(self, client):
        data = client.get("/api/lights").json()
        assert data == [{"name": "spots", "on": False, "level": 1.0}]

    def test_set_level_drives_device(self, client, registry):
        response = client.post("/api/lights/spots", json={"level": 0.4})
        assert response.status_code == 200
        assert registry.get("spots").state().level == pytest.approx(0.4)

    def test_out_of_range_level_is_422(self, client):
        assert client.post("/api/lights/spots", json={"level": 1.5}).status_code == 422

    def test_unknown_light_is_404(self, client):
        assert client.post("/api/lights/garage", json={"level": 0.5}).status_code == 404


class TestVoice:
    def test_returns_latest_voice_exchange(self, client, bus):
        bus.publish("voice/transcription", {"text": "lights off", "ts": 1.0}, retain=True)
        bus.publish("voice/reply", {"text": "Lights off.", "ts": 1.0}, retain=True)
        data = client.get("/api/voice").json()
        assert data["transcription"]["text"] == "lights off"
        assert data["reply"]["text"] == "Lights off."

    def test_null_before_anything_is_said(self, client):
        data = client.get("/api/voice").json()
        assert data["transcription"] is None and data["reply"] is None


class TestPages:
    def test_dashboard_renders_with_empty_state(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert "smart van" in response.text.lower()

    def test_van_route_renders(self, client):
        assert client.get("/van").status_code == 200


class TestDesignSystem:
    """U10: Paper-Pixels design system vendored, wired to ApiSource, offline-safe."""

    def test_css_serves_with_css_content_type(self, client):
        r = client.get("/static/css/design-system.css")
        assert r.status_code == 200
        assert "css" in r.headers["content-type"]

    def test_silkscreen_font_serves(self, client):
        r = client.get("/static/fonts/silkscreen-regular.woff2")
        assert r.status_code == 200
        assert "woff2" in r.headers["content-type"] or "font" in r.headers["content-type"]

    def test_shared_ui_modules_serve(self, client):
        # Entry modules plus the tile modules they import transitively (U5-U7).
        for path in (
            "/static/ui/dashboard.js",
            "/static/ui/sources.js",
            "/static/ui/tiles.js",
            "/static/ui/layout.js",
            "/static/ui/charts.js",
            "/static/ui/drilldown.js",
            "/static/ui/map.js",
        ):
            r = client.get(path)
            assert r.status_code == 200, path
            assert "javascript" in r.headers["content-type"], path

    def test_static_modules_revalidate_so_deploys_are_picked_up(self, client):
        # Guards the stale-ESM-module footgun: vendored modules must not be reused
        # blindly across a deploy, or a new export link-fails the whole graph.
        for path in ("/static/ui/dashboard.js", "/static/ui/layout.js", "/static/css/design-system.css"):
            r = client.get(path)
            assert "no-cache" in r.headers.get("cache-control", ""), path

    def test_html_pages_revalidate(self, client):
        # A stale HTML page carries a stale inline module; both must revalidate so
        # the page and the /static modules it imports stay in lockstep on deploy.
        for path in ("/", "/van"):
            r = client.get(path)
            assert "no-cache" in r.headers.get("cache-control", ""), path

    def test_json_api_not_browser_cached(self, client):
        # Telemetry must be live, never served stale from the browser cache
        # (matters when Cloudflare respects origin headers).
        r = client.get("/api/telemetry")
        assert "no-cache" in r.headers.get("cache-control", "")

    def test_vendored_leaflet_serves_locally(self, client):
        # Live-map dependency vendored, not a CDN (offline-safe).
        js = client.get("/static/vendor/leaflet/leaflet.js")
        assert js.status_code == 200
        assert "javascript" in js.headers["content-type"]
        css = client.get("/static/vendor/leaflet/leaflet.css")
        assert css.status_code == 200
        assert "css" in css.headers["content-type"]

    def test_camera_path_is_same_origin_in_vendored_ui(self, client):
        # The camera tile uses the app's reverse-proxy path, never the Orin host.
        tiles = client.get("/static/ui/tiles.js").text
        assert "/api/camera/snapshot" in tiles
        assert ":1984" not in tiles

    def test_dashboard_links_vendored_assets(self, client):
        html = client.get("/").text
        assert "/static/css/design-system.css" in html
        assert "/static/ui/dashboard.js" in html
        assert "/static/ui/sources.js" in html
        # Leaflet vendored locally and linked (CSS + script).
        assert "/static/vendor/leaflet/leaflet.css" in html
        assert "/static/vendor/leaflet/leaflet.js" in html

    def test_kiosk_view_links_local_design_system(self, client):
        # The in-van /van route must render the Paper-Pixels look from local files.
        html = client.get("/van").text
        assert "/static/css/design-system.css" in html
        assert 'class="kiosk"' in html

    def test_offline_safe_no_billgavin_runtime_dependency(self, client):
        # The served pages never fetch the design system from billgavin.com,
        # and Leaflet is local, not a CDN.
        for path in ("/", "/van"):
            html = client.get(path).text
            assert "billgavin.com" not in html
            assert "unpkg.com" not in html and "cdnjs" not in html

    def test_vendored_css_self_hosts_pixel_font(self, client):
        css = client.get("/static/css/design-system.css").text
        assert "../fonts/silkscreen-regular.woff2" in css  # local, relative
        assert "fonts.googleapis.com" not in css  # no external font CDN


class TestTileDashboard:
    """U8: both surfaces host the tile grid; kiosk gets a screen-off control."""

    def test_both_surfaces_render_the_tile_grid(self, client):
        assert 'id="tile-grid"' in client.get("/").text
        assert 'id="tile-grid"' in client.get("/van").text

    def test_drilldown_root_present(self, client):
        assert 'id="drilldown-root"' in client.get("/").text

    def test_kiosk_renders_screen_off_button(self, client):
        assert 'data-action="screen-off"' in client.get("/van").text

    def test_web_has_no_screen_off_button(self, client):
        assert 'data-action="screen-off"' not in client.get("/").text

    def test_both_surfaces_render_the_edit_toggle(self, client):
        assert 'data-action="edit-toggle"' in client.get("/").text
        assert 'data-action="edit-toggle"' in client.get("/van").text

    def test_web_picks_surface_by_viewport_kiosk_is_fixed(self, client):
        # The web route chooses web/desktop by viewport (pickSurface); /van is fixed.
        web = client.get("/").text
        assert "pickSurface(window.innerWidth)" in web
        assert "const kiosk = false" in web
        assert "const kiosk = true" in client.get("/van").text

    def test_inline_module_has_no_html_escaped_quotes(self, client):
        # Regression guard (first-pass cameraUrl lesson): values injected into the
        # inline module via | tojson must stay valid JS, never &#34;/&amp;.
        text = client.get("/van").text
        assert "&#34;" not in text and "&amp;" not in text


class TestDemoMode:
    def test_demo_tick_publishes_valid_telemetry_shapes(self, bus):
        from vanweb.demo import DemoGPS, publish_demo_sample

        publish_demo_sample(bus, now=1000.0)
        battery = bus.latest("telemetry/battery")
        solar = bus.latest("telemetry/solar")
        assert 0 <= battery["soc"] <= 100 and battery["stale"] is False
        assert solar["solar_power"] >= 0 and solar["ts"] == 1000.0
        assert DemoGPS().location()["available"] is True

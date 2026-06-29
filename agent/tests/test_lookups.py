"""Location-aware lookups (U5 base + U6/U7 intents).

Every lookup reads GPS from an injected client and issues at most one HTTP GET
through an injectable transport (mirroring ShellyLight, KTD6), so the whole
suite runs against canned fixtures with no live network. GPS is duck-typed: any
object with ``location() -> dict`` works, so the agent package never imports the
web package's RUT955Client.
"""

import httpx
import pytest

from vanagent.lookups import Lookups, haversine_km


class FixedGPS:
    def __init__(self, **loc):
        self._loc = loc or {"available": True, "lat": 55.9533, "lon": -3.1883}

    def location(self) -> dict:
        return dict(self._loc)


def _counting_transport(payload, status=200):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler), calls


# === U5: GPS access + reusable HTTP-lookup base =============================

def test_tool_layer_reads_current_gps():
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883))
    result = lk.current_location()
    assert "55.95" in result and "-3.18" in result


def test_current_location_clean_when_gps_unavailable():
    lk = Lookups(gps=FixedGPS(available=False))
    result = lk.current_location()
    assert "location" in result.lower() or "fix" in result.lower()
    # no exception, just a spoken fallback


def test_no_gps_client_is_treated_as_unavailable():
    lk = Lookups(gps=None)
    assert isinstance(lk.current_location(), str)  # no crash


def test_haversine_matches_known_distance():
    # London -> Paris great-circle is ~343 km.
    km = haversine_km(51.5074, -0.1278, 48.8566, 2.3522)
    assert 340 <= km <= 346


def test_base_helper_issues_exactly_one_get_and_parses_json():
    transport, calls = _counting_transport({"ok": True, "value": 42})
    lk = Lookups(gps=FixedGPS(), transport=transport)
    data = lk._get_json("https://example.com/api", params={"q": "1"})
    assert data == {"ok": True, "value": 42}
    assert len(calls) == 1


def test_get_json_sends_a_descriptive_user_agent():
    """OSM Overpass (and Wikipedia's policy) reject the default library
    User-Agent — Overpass replies 406. Identify the app on every lookup GET."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers.get("user-agent", "")
        return httpx.Response(200, json={})

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(handler))
    lk._get_json("https://example.com/api")
    assert "smart-van" in seen["ua"]
    assert "python-httpx" not in seen["ua"]


# === U6: weather + sun-times intents =======================================

import datetime

_FORECAST = {"current": {"temperature_2m": 12.3, "wind_speed_10m": 15.0, "weather_code": 3}}
_AIR_QUALITY = {"current": {"pm2_5": 8.0, "pm10": 12.0, "grass_pollen": 2.0}}


def _weather_transport():
    """Routes the forecast and air-quality hosts to their canned payloads,
    recording every call so we can assert how many GETs were made."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if "air-quality" in request.url.host:
            return httpx.Response(200, json=_AIR_QUALITY)
        return httpx.Response(200, json=_FORECAST)

    return httpx.MockTransport(handler), calls


def test_weather_reads_gps_and_templates_conditions_wind_and_air_quality():
    # AE6: one-sentence forecast from current GPS, surfacing wind + air quality.
    transport, calls = _weather_transport()
    lk = Lookups(gps=FixedGPS(available=True, lat=55.95, lon=-3.19), transport=transport)
    reply = lk.weather()
    assert "12" in reply  # temperature
    assert "15" in reply  # wind
    assert "pm2.5" in reply.lower() or "pollen" in reply.lower()  # air quality/pollen
    assert reply.endswith(".") and len(calls) >= 1


def test_weather_without_gps_is_a_clean_fallback():
    lk = Lookups(gps=FixedGPS(available=False))
    reply = lk.weather()
    assert "weather" in reply.lower() or "fix" in reply.lower()


def test_weather_http_error_is_graceful_no_crash():
    def boom(request):
        return httpx.Response(503, json={"error": True})

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(boom))
    reply = lk.weather()
    assert "sorry" in reply.lower() or "couldn't" in reply.lower()


def test_weather_malformed_body_is_graceful():
    def empty(request):
        return httpx.Response(200, json={})  # no "current" key

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(empty))
    reply = lk.weather()
    assert isinstance(reply, str) and "sorry" in reply.lower()


def test_weather_null_numeric_field_is_graceful():
    # Open-Meteo can return a field as JSON null; formatting None must not crash.
    def nulls(request):
        if "air-quality" in request.url.host:
            return httpx.Response(200, json={"current": {}})
        return httpx.Response(200, json={"current": {"temperature_2m": None, "wind_speed_10m": None}})

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(nulls))
    reply = lk.weather()
    assert isinstance(reply, str) and "sorry" in reply.lower()


def test_sun_times_are_computed_offline_with_no_network():
    transport, calls = _counting_transport({"unused": True})
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883), transport=transport)
    reply = lk.sun_times(date=datetime.date(2026, 6, 28), tz=datetime.timezone.utc)
    assert "03:29" in reply  # sunrise (Edinburgh, UTC)
    assert "21:02" in reply  # sunset
    assert "golden" in reply.lower()
    assert len(calls) == 0  # offline, signal-independent (R15)


def test_sun_times_without_gps_is_a_clean_fallback():
    lk = Lookups(gps=FixedGPS(available=False))
    reply = lk.sun_times(date=datetime.date(2026, 6, 28), tz=datetime.timezone.utc)
    assert "location" in reply.lower() or "fix" in reply.lower()


def test_weather_and_sun_times_are_registered_tools():
    lk = Lookups(gps=FixedGPS())
    names = [d["function"]["name"] for d in lk.definitions()]
    assert "get_weather" in names and "get_sun_times" in names


# === U7: nearest-essentials + what's-near-here =============================

def _overpass_payload(*nodes):
    return {"elements": [{"type": "node", "lat": la, "lon": lo, "tags": tags}
                         for la, lo, tags in nodes]}


_WATER_NEAR = (55.951, -3.191, {"amenity": "drinking_water", "name": "Princes St Tap"})
_WATER_FAR = (55.97, -3.25, {"amenity": "drinking_water", "name": "Distant Spring"})
_FUEL = (55.952, -3.192, {"amenity": "fuel", "name": "Shell Lothian Rd"})
_SUPERMARKET = (55.953, -3.188, {"shop": "supermarket", "name": "Tesco Express"})
_PHARMACY = (55.954, -3.187, {"amenity": "pharmacy", "name": "Boots"})
_DUMP = (55.955, -3.186, {"amenity": "sanitary_dump_station", "name": "Aire Stop"})


def test_nearest_water_picks_closest_by_haversine():
    # AE7: a named result with an approximate distance from current GPS.
    payload = _overpass_payload(_WATER_FAR, _WATER_NEAR)
    transport, _ = _counting_transport(payload)
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883), transport=transport)
    reply = lk.nearest("water")
    assert "Princes St Tap" in reply  # the closer of the two
    assert "km" in reply.lower()


def test_all_five_categories_resolve_from_a_combined_fixture():
    payload = _overpass_payload(_WATER_NEAR, _FUEL, _SUPERMARKET, _PHARMACY, _DUMP)
    transport, _ = _counting_transport(payload)
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883), transport=transport)
    assert "Princes St Tap" in lk.nearest("water")
    assert "Shell" in lk.nearest("fuel")
    assert "Tesco" in lk.nearest("supermarket")
    assert "Boots" in lk.nearest("pharmacy")
    assert "Aire Stop" in lk.nearest("dump")


def test_empty_result_triggers_one_radius_expansion():
    calls = []

    def handler(request):
        calls.append(request.url)
        # First (narrow) query empty; the expanded retry finds the tap.
        if len(calls) == 1:
            return httpx.Response(200, json=_overpass_payload())
        return httpx.Response(200, json=_overpass_payload(_WATER_NEAR))

    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883),
                 transport=httpx.MockTransport(handler))
    reply = lk.nearest("water")
    assert len(calls) == 2  # expanded once
    assert "Princes St Tap" in reply


def test_nothing_nearby_even_after_expansion_is_clean():
    transport, _ = _counting_transport(_overpass_payload())
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883), transport=transport)
    reply = lk.nearest("fuel")
    assert isinstance(reply, str) and ("nothing" in reply.lower() or "couldn't find" in reply.lower())


def test_nearest_overpass_failure_is_graceful():
    def boom(request):
        return httpx.Response(504, json={})

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(boom))
    reply = lk.nearest("water")
    assert "sorry" in reply.lower() or "couldn't" in reply.lower()


def test_whats_near_summarizes_wikipedia_geosearch_titles():
    payload = {"query": {"geosearch": [
        {"title": "Edinburgh Castle", "dist": 800},
        {"title": "Arthur's Seat", "dist": 1500},
        {"title": "Holyrood Palace", "dist": 1100},
    ]}}
    transport, calls = _counting_transport(payload)
    lk = Lookups(gps=FixedGPS(available=True, lat=55.9533, lon=-3.1883), transport=transport)
    reply = lk.whats_near()
    assert "Edinburgh Castle" in reply and "Arthur's Seat" in reply
    assert len(calls) == 1


def test_whats_near_failure_is_graceful():
    def boom(request):
        return httpx.Response(500, json={})

    lk = Lookups(gps=FixedGPS(), transport=httpx.MockTransport(boom))
    assert "sorry" in lk.whats_near().lower() or "couldn't" in lk.whats_near().lower()


def test_nearest_and_whats_near_are_registered_tools():
    names = [d["function"]["name"] for d in Lookups(gps=FixedGPS()).definitions()]
    assert "find_nearest" in names and "whats_near" in names

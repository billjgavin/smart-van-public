"""Location-aware internet lookups for the agent's tool layer.

A van that knows where it is can answer questions a generic chatbot cannot. This
module is the reusable seam for that: ``Lookups`` reads GPS from an injected
client and issues at most one HTTP GET through an injectable ``httpx`` transport,
mirroring ``ShellyLight`` (KTD6) so every intent is unit-tested against canned
fixtures with no live network. Only no-key APIs are used (KTD7).

GPS is duck-typed — anything with ``location() -> dict`` in the
``{available, lat, lon, ...}`` shape works — so the agent package never imports
the web package's RUT955Client; the composition root injects the concrete one.

U5 ships the base (GPS access, the one-GET helper, haversine, and a smoke
``current_location`` intent). U6/U7 register the real intents on top.
"""

import datetime
from math import asin, cos, radians, sin, sqrt

import httpx

EARTH_RADIUS_KM = 6371.0

# No-key Open-Meteo endpoints (KTD7): conditions/wind from the forecast API,
# particulates/pollen from the air-quality API. Both keyed on current GPS.
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_WIKI_URL = "https://en.wikipedia.org/w/api.php"
# OSM Overpass returns 406 for the default library UA, and the OSM/Wikipedia
# usage policies require a descriptive, contactable agent string.
_USER_AGENT = "smart-van/1.0 (+https://billgavin.com; billjgavin@gmail.com)"

# Essential categories -> (OSM tag key/value, spoken label). One Overpass union
# query fetches all of them; the requested category is filtered locally (KTD7).
_ESSENTIALS = {
    "water": (("amenity", "drinking_water"), "drinking water"),
    "dump": (("amenity", "sanitary_dump_station"), "dump station"),
    "fuel": (("amenity", "fuel"), "fuel stop"),
    "supermarket": (("shop", "supermarket"), "supermarket"),
    "pharmacy": (("amenity", "pharmacy"), "pharmacy"),
}
_NEAR_RADIUS_M = 5000          # initial search radius
_NEAR_EXPANDED_M = 15000       # one expansion if the first pass is empty


def _join_natural(items: list[str]) -> str:
    """Join a list for speech: "a", "a and b", or "a, b and c"."""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (straight-line) distance in km between two lat/lon points.
    Computed locally so distance never needs a network call (KTD7)."""
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(a))


class Lookups:
    """Owns the GPS client and the HTTP transport, and registers location-aware
    intents as agent tools. Each intent returns a single speakable sentence."""

    def __init__(self, gps=None, transport: httpx.BaseTransport | None = None, timeout: float = 5.0):
        self._gps = gps
        self._transport = transport
        self._timeout = timeout
        # name -> (tool definition, handler(arguments) -> str)
        self._intents: dict[str, tuple[dict, callable]] = {}
        self._register(
            {
                "type": "function",
                "function": {
                    "name": "current_location",
                    "description": "Report the van's current GPS position.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            lambda _args: self.current_location(),
        )
        self._register(
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": (
                        "Current local weather at the van: temperature, wind, and "
                        "air quality. Use for any 'what's the weather' question."
                    ),
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            lambda _args: self.weather(),
        )
        self._register(
            {
                "type": "function",
                "function": {
                    "name": "get_sun_times",
                    "description": (
                        "Today's sunrise, sunset, and golden hour at the van's "
                        "location. Works offline with no internet."
                    ),
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            lambda _args: self.sun_times(),
        )
        self._register(
            {
                "type": "function",
                "function": {
                    "name": "find_nearest",
                    "description": (
                        "Find the nearest essential place to the van: drinking "
                        "water, a dump station, fuel, a supermarket, or a pharmacy."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "enum": list(_ESSENTIALS),
                            },
                        },
                        "required": ["category"],
                    },
                },
            },
            lambda args: self.nearest(args.get("category")),
        )
        self._register(
            {
                "type": "function",
                "function": {
                    "name": "whats_near",
                    "description": "Find interesting places and landmarks near the van.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            lambda _args: self.whats_near(),
        )

    # --- tool registry -------------------------------------------------------

    def _register(self, definition: dict, handler) -> None:
        self._intents[definition["function"]["name"]] = (definition, handler)

    def definitions(self) -> list[dict]:
        return [definition for definition, _ in self._intents.values()]

    def handles(self, name: str) -> bool:
        return name in self._intents

    def run(self, name: str, arguments: dict) -> str:
        _, handler = self._intents[name]
        return handler(arguments)

    # --- shared helpers (the reusable seam, KTD6) ----------------------------

    def _location(self) -> dict:
        if self._gps is None:
            return {"available": False}
        return self._gps.location()

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        """One HTTP GET through the injected transport; raises httpx.HTTPError on
        a bad response so intents can turn it into a clean spoken fallback.

        Sends a descriptive User-Agent: OSM Overpass rejects the default library
        UA with HTTP 406, and the OSM/Wikipedia usage policies require an
        identifying agent. Open-Meteo doesn't care, so this is safe everywhere."""
        with httpx.Client(
            timeout=self._timeout,
            transport=self._transport,
            headers={"User-Agent": _USER_AGENT},
        ) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()

    # --- intents -------------------------------------------------------------

    def current_location(self) -> str:
        loc = self._location()
        if not loc.get("available"):
            return "I don't have a GPS fix right now."
        return f"You're at latitude {loc['lat']:.4f}, longitude {loc['lon']:.4f}."

    def weather(self) -> str:
        """Templated one-sentence forecast from current GPS (R12/AE6). Two no-key
        GETs (forecast + air quality); the model only picks the tool, so this is
        ≤1 LLM call total (KTD8)."""
        loc = self._location()
        if not loc.get("available"):
            return "I don't have a GPS fix, so I can't check the local weather."
        coords = {"latitude": loc["lat"], "longitude": loc["lon"]}
        try:
            forecast = self._get_json(
                _FORECAST_URL, params={**coords, "current": "temperature_2m,wind_speed_10m"}
            )
            air = self._get_json(
                _AIR_QUALITY_URL, params={**coords, "current": "pm2_5,pm10,grass_pollen"}
            )
        except httpx.HTTPError:
            return "Sorry, I couldn't get the weather right now."
        # Format inside the guard: a missing OR null/non-numeric field (the API
        # can return JSON null) must degrade to a spoken fallback, not crash the
        # turn — TypeError covers None, ValueError covers a non-numeric string.
        try:
            current = forecast["current"]
            parts = [
                f"It's {current['temperature_2m']:.0f}°C "
                f"with wind around {current['wind_speed_10m']:.0f} km/h"
            ]
            air_current = air.get("current", {}) if isinstance(air, dict) else {}
            pm25 = air_current.get("pm2_5")
            pollen = air_current.get("grass_pollen")
            if pm25 is not None:
                parts.append(f"PM2.5 about {pm25:.0f}")
            if pollen is not None:
                parts.append(f"grass pollen {pollen:.0f}")
        except (KeyError, TypeError, ValueError):
            return "Sorry, I couldn't read the weather just now."
        return ", ".join(parts) + "."

    def sun_times(self, date: datetime.date | None = None, tz: datetime.tzinfo | None = None) -> str:
        """Sunrise, sunset, and golden hour computed offline from current GPS
        (R15) — no network, so it works on weak 4G. ``tz`` defaults to the
        system local timezone; tests pin it for determinism."""
        loc = self._location()
        if not loc.get("available"):
            return "I don't have a GPS fix, so I can't work out the sun times here."

        from astral import Observer
        from astral.sun import SunDirection, golden_hour, sun

        day = date or datetime.date.today()
        observer = Observer(latitude=loc["lat"], longitude=loc["lon"])
        try:
            events = sun(observer, date=day, tzinfo=datetime.timezone.utc)
            golden = golden_hour(observer, day, SunDirection.SETTING, tzinfo=datetime.timezone.utc)
        except ValueError:
            return "The sun doesn't rise or set here today."

        def at(moment: datetime.datetime) -> str:
            return moment.astimezone(tz).strftime("%H:%M")

        return (
            f"Sunrise is at {at(events['sunrise'])} and sunset at {at(events['sunset'])}, "
            f"with golden hour from {at(golden[0])}."
        )

    def nearest(self, category: str | None) -> str:
        """Nearest essential of ``category`` from current GPS via OSM Overpass,
        ranked locally by haversine (R13/AE7). One union query covers all
        categories; an empty result expands the radius once before giving up."""
        if category not in _ESSENTIALS:
            return "I'm not sure what to look for there."
        loc = self._location()
        if not loc.get("available"):
            return "I don't have a GPS fix, so I can't find what's nearby."
        lat, lon = loc["lat"], loc["lon"]
        (tag_key, tag_value), label = _ESSENTIALS[category]

        try:
            elements = self._overpass_around(lat, lon, _NEAR_RADIUS_M)
            matches = self._filter(elements, tag_key, tag_value)
            if not matches:  # nothing close — widen the net once
                elements = self._overpass_around(lat, lon, _NEAR_EXPANDED_M)
                matches = self._filter(elements, tag_key, tag_value)
        except httpx.HTTPError:
            return f"Sorry, I couldn't search for the nearest {label} right now."

        if not matches:
            return f"I couldn't find a {label} nearby."
        nearest = min(matches, key=lambda e: haversine_km(lat, lon, e["lat"], e["lon"]))
        distance = haversine_km(lat, lon, nearest["lat"], nearest["lon"])
        name = nearest.get("tags", {}).get("name", f"a {label}")
        return f"The nearest {label} is {name}, about {distance:.1f} km away."

    def whats_near(self) -> str:
        """Interesting places near the van via Wikipedia geosearch (R14). Free-
        form discovery, templated into one spoken sentence (KTD8)."""
        loc = self._location()
        if not loc.get("available"):
            return "I don't have a GPS fix, so I can't tell what's around."
        try:
            data = self._get_json(
                _WIKI_URL,
                params={
                    "action": "query",
                    "list": "geosearch",
                    "gscoord": f"{loc['lat']}|{loc['lon']}",
                    "gsradius": 10000,
                    "gslimit": 5,
                    "format": "json",
                },
            )
        except httpx.HTTPError:
            return "Sorry, I couldn't look up what's nearby right now."
        results = data.get("query", {}).get("geosearch", []) if isinstance(data, dict) else []
        titles = [r.get("title") for r in results if r.get("title")]
        if not titles:
            return "I couldn't find any notable places nearby."
        return "Nearby you'll find " + _join_natural(titles) + "."

    def _overpass_around(self, lat: float, lon: float, radius_m: int) -> list[dict]:
        union = "".join(
            f'node["{key}"="{value}"](around:{radius_m},{lat},{lon});'
            for (key, value), _label in _ESSENTIALS.values()
        )
        query = f"[out:json];({union});out;"
        data = self._get_json(_OVERPASS_URL, params={"data": query})
        return data.get("elements", []) if isinstance(data, dict) else []

    @staticmethod
    def _filter(elements: list[dict], tag_key: str, tag_value: str) -> list[dict]:
        return [
            e for e in elements
            if e.get("tags", {}).get(tag_key) == tag_value and "lat" in e and "lon" in e
        ]

"""Per-surface tile layout persistence (R11, R12).

A single small JSON file holds one layout per surface (``web``, ``desktop``,
``kiosk``). A layout is a list of tiles ``{id, type, size, col, row}``. When a
surface has no saved layout the store returns that surface's authored default —
web (narrow) and desktop (wide) are security-first (camera + location prominent),
kiosk is electrical-first (battery + solar prominent). The desktop default
mirrors the client ``defaultLayout("desktop")`` so the offline fallback matches
(ADR-024). Single user, so layouts are keyed by surface, not device.
"""

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

SURFACES = ("web", "desktop", "kiosk")
PRESET_SIZES = ("compact", "wide", "tall", "hero")
TILE_TYPES = ("battery", "solar", "lights", "voice", "camera", "location", "network")


class UnknownSurfaceError(KeyError):
    """Raised for a surface outside SURFACES."""


def _tile(tile_id: str, type_: str, size: str, col: int, row: int) -> dict:
    return {"id": tile_id, "type": type_, "size": size, "col": col, "row": row}


# Authored defaults. Hero tiles are 2x2; the prominent pair leads each surface.
# Positions are sane and non-overlapping; edit mode (U4 snap/reflow) refines them.
_DEFAULTS = {
    "web": [
        _tile("camera", "camera", "hero", 0, 0),
        _tile("location", "location", "hero", 2, 0),
        _tile("battery", "battery", "wide", 0, 2),
        _tile("solar", "solar", "wide", 2, 2),
        _tile("lights", "lights", "compact", 0, 3),
        _tile("voice", "voice", "compact", 1, 3),
        _tile("network", "network", "compact", 2, 3),
    ],
    # Mirrors billgavin-site layout.js defaultLayout("desktop") (6 logical cols).
    "desktop": [
        _tile("camera", "camera", "hero", 0, 0),
        _tile("location", "location", "hero", 2, 0),
        _tile("battery", "battery", "wide", 4, 0),
        _tile("solar", "solar", "wide", 4, 1),
        _tile("lights", "lights", "compact", 0, 2),
        _tile("voice", "voice", "compact", 1, 2),
        _tile("network", "network", "compact", 2, 2),
    ],
    "kiosk": [
        _tile("battery", "battery", "hero", 0, 0),
        _tile("solar", "solar", "hero", 2, 0),
        _tile("location", "location", "wide", 0, 2),
        _tile("camera", "camera", "wide", 2, 2),
        _tile("lights", "lights", "compact", 0, 3),
        _tile("voice", "voice", "compact", 1, 3),
        _tile("network", "network", "compact", 2, 3),
    ],
}


def default_layout(surface: str) -> list[dict]:
    if surface not in _DEFAULTS:
        raise UnknownSurfaceError(surface)
    # Return a copy so callers can't mutate the module-level default.
    return [dict(tile) for tile in _DEFAULTS[surface]]


class LayoutStore:
    def __init__(self, path: str):
        self._path = Path(path)

    def get(self, surface: str) -> list[dict]:
        if surface not in SURFACES:
            raise UnknownSurfaceError(surface)
        return self._read().get(surface) or default_layout(surface)

    def save(self, surface: str, layout: list[dict]) -> None:
        if surface not in SURFACES:
            raise UnknownSurfaceError(surface)
        data = self._read()
        data[surface] = layout
        self._path.write_text(json.dumps(data))

    def _read(self) -> dict:
        # Read must be total (F1.2): a missing, unreadable, corrupt, or
        # legacy-shaped file falls through to {} so get() serves the surface
        # default. Only save() is allowed to surface a write error — the client
        # tolerates a failed persist (KTD3), but a failed read must never 500.
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("layout store unreadable at %s (%s); using defaults", self._path, exc)
            return {}
        if not isinstance(data, dict):
            log.warning("layout store at %s is not an object; using defaults", self._path)
            return {}
        return data

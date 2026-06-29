"""Per-surface layout persistence (R11, R12): one web layout, one kiosk layout."""

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry

from vanweb.app import create_app
from vanweb.layout_store import LayoutStore


def _gps():
    class _Stub:
        def location(self):
            return {"available": False}

    return _Stub()


@pytest.fixture
def registry():
    return Registry.from_config({"devices": [{"name": "spots", "driver": "fake"}]})


@pytest.fixture
def store(tmp_path):
    return LayoutStore(str(tmp_path / "layouts.json"))


@pytest.fixture
def client(registry, store):
    app = create_app(bus=InMemoryBus(), registry=registry, gps=_gps(), layout=store)
    return TestClient(app)


def _hero_types(layout):
    return {t["type"] for t in layout if t["size"] == "hero"}


class TestStoreDefaults:
    def test_web_default_is_security_first(self, store):
        assert {"camera", "location"} <= _hero_types(store.get("web"))

    def test_kiosk_default_is_electrical_first(self, store):
        assert {"battery", "solar"} <= _hero_types(store.get("kiosk"))

    def test_defaults_differ(self, store):
        assert store.get("web") != store.get("kiosk")  # Covers R11

    def test_desktop_default_is_security_first_and_distinct(self, store):
        # Covers R1: desktop is its own surface, security-first like web but on
        # the 6-column grid, and not identical to the narrow web default.
        desktop = store.get("desktop")
        assert {"camera", "location"} <= _hero_types(desktop)
        assert desktop != store.get("web")
        # every tile fits within 6 logical columns (mirrors client defaultLayout)
        span = {"compact": 1, "wide": 2, "tall": 1, "hero": 2}
        assert all(t["col"] + span[t["size"]] <= 6 for t in desktop)


class TestStorePersistence:
    def test_save_then_get_roundtrips(self, store):
        layout = [{"id": "b1", "type": "battery", "size": "hero", "col": 0, "row": 0}]
        store.save("kiosk", layout)
        assert store.get("kiosk") == layout

    def test_surfaces_are_independent(self, store):
        store.save("web", [{"id": "c1", "type": "camera", "size": "hero", "col": 0, "row": 0}])
        # kiosk still returns its electrical-first default, untouched
        assert {"battery", "solar"} <= _hero_types(store.get("kiosk"))

    def test_persists_across_fresh_store_same_path(self, tmp_path):
        path = str(tmp_path / "layouts.json")
        layout = [{"id": "s1", "type": "solar", "size": "wide", "col": 0, "row": 0}]
        LayoutStore(path).save("kiosk", layout)
        assert LayoutStore(path).get("kiosk") == layout  # Covers R12


class TestStoreResilience:
    """F1.2: a missing/corrupt/legacy file must never raise — return defaults."""

    def test_missing_file_returns_default(self, tmp_path):
        # Fresh path, file never created -> surface default, no raise.
        store = LayoutStore(str(tmp_path / "nope.json"))
        assert {"camera", "location"} <= _hero_types(store.get("web"))

    def test_corrupt_json_returns_default_and_warns(self, tmp_path, caplog):
        path = tmp_path / "layouts.json"
        path.write_text("{ not json")
        store = LayoutStore(str(path))
        with caplog.at_level("WARNING", logger="vanweb.layout_store"):
            web = store.get("web")
        assert {"camera", "location"} <= _hero_types(web)
        assert any("layout" in r.message.lower() for r in caplog.records)

    def test_non_dict_top_level_returns_default(self, tmp_path):
        # Valid JSON whose top level is not an object (legacy/unexpected shape).
        for blob in ("[]", "null", "\"oops\"", "42"):
            path = tmp_path / "layouts.json"
            path.write_text(blob)
            store = LayoutStore(str(path))
            assert {"battery", "solar"} <= _hero_types(store.get("kiosk"))

    def test_corrupt_file_api_returns_200_not_500(self, registry, tmp_path):
        path = tmp_path / "layouts.json"
        path.write_text("{ not json")
        app = create_app(
            bus=InMemoryBus(), registry=registry, gps=_gps(), layout=LayoutStore(str(path))
        )
        client = TestClient(app)
        resp = client.get("/api/layout/desktop")
        assert resp.status_code == 200
        assert {"camera", "location"} <= _hero_types(resp.json())


class TestLayoutApi:
    def test_get_returns_surface_default(self, client):
        web = client.get("/api/layout/web").json()
        assert {"camera", "location"} <= _hero_types(web)

    def test_put_then_get_roundtrips(self, client):
        layout = [{"id": "b1", "type": "battery", "size": "hero", "col": 0, "row": 0}]
        assert client.put("/api/layout/kiosk", json=layout).status_code == 200
        assert client.get("/api/layout/kiosk").json() == layout

    def test_get_desktop_returns_its_default(self, client):
        desktop = client.get("/api/layout/desktop").json()
        assert {"camera", "location"} <= _hero_types(desktop)  # Covers R1/R11

    def test_desktop_put_then_get_roundtrips_without_touching_web(self, client):
        layout = [{"id": "c1", "type": "camera", "size": "hero", "col": 0, "row": 0}]
        assert client.put("/api/layout/desktop", json=layout).status_code == 200
        assert client.get("/api/layout/desktop").json() == layout
        # web keeps its own default, untouched
        assert {"camera", "location"} <= _hero_types(client.get("/api/layout/web").json())

    def test_unknown_surface_get_is_404(self, client):
        assert client.get("/api/layout/phone").status_code == 404

    def test_unknown_surface_put_is_404(self, client):
        body = [{"id": "b1", "type": "battery", "size": "hero", "col": 0, "row": 0}]
        assert client.put("/api/layout/phone", json=body).status_code == 404

    def test_invalid_size_is_422(self, client):
        body = [{"id": "b1", "type": "battery", "size": "gigantic", "col": 0, "row": 0}]
        assert client.put("/api/layout/web", json=body).status_code == 422

    def test_invalid_type_is_422(self, client):
        body = [{"id": "x1", "type": "toaster", "size": "hero", "col": 0, "row": 0}]
        assert client.put("/api/layout/web", json=body).status_code == 422


class TestGridstackSwapContract:
    """Plan 2026-06-24-001 U6 / KTD4: the Gridstack engine swap is client-side
    only — the persisted schema stays {id,type,size,col,row} with `size` as the
    preset discriminator. So a full mixed-preset layout (the shape the Gridstack
    adapter serializes) round-trips losslessly, and an already-saved layout loads
    field-for-field with no migration."""

    MIXED = [
        {"id": "camera", "type": "camera", "size": "hero", "col": 0, "row": 0},
        {"id": "battery", "type": "battery", "size": "wide", "col": 2, "row": 0},
        {"id": "voice", "type": "voice", "size": "tall", "col": 0, "row": 2},
        {"id": "lights", "type": "lights", "size": "compact", "col": 1, "row": 2},
    ]

    def test_mixed_preset_layout_roundtrips_via_api(self, client):
        # Covers R10 / AE6: every preset survives the PUT/GET round-trip.
        assert client.put("/api/layout/desktop", json=self.MIXED).status_code == 200
        assert client.get("/api/layout/desktop").json() == self.MIXED

    def test_stored_schema_is_identity_no_migration(self, store):
        # The swap adds no new persisted field and transforms nothing: a layout
        # saved in the pre-swap shape loads back identical (KTD4 — no migration).
        store.save("web", self.MIXED)
        loaded = store.get("web")
        assert loaded == self.MIXED
        assert all(set(t) == {"id", "type", "size", "col", "row"} for t in loaded)

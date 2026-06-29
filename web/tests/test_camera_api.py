"""Camera reverse-proxy (U6, R7/R8/R9): snapshot + MJPEG stream proxied to
go2rtc so the camera is same-origin, behind the one Access gate, and reachable
remotely without addressing the Orin. The upstream opener is injected so these
run on the laptop against a stub — no go2rtc, no webcam."""

from urllib.error import URLError

import pytest
from fastapi.testclient import TestClient

from vancore.bus import InMemoryBus
from vancore.devices import Registry

from vanweb.app import create_app


def _gps():
    class _Stub:
        def location(self):
            return {"available": False}

    return _Stub()


def _registry():
    return Registry.from_config({"devices": []})


class FakeResp:
    """Stand-in for an http.client.HTTPResponse from urllib."""

    def __init__(self, data=b"", ctype="image/jpeg", chunks=None):
        self._data = data
        self._chunks = list(chunks) if chunks is not None else None
        self.headers = {"Content-Type": ctype}
        self.closed = False

    def read(self, n=-1):
        if self._chunks is not None:
            return self._chunks.pop(0) if self._chunks else b""
        out, self._data = self._data, b""
        return out

    def close(self):
        self.closed = True


def make_client(opener, base=None):
    kwargs = {"camera_opener": opener}
    if base is not None:
        kwargs["go2rtc_base"] = base
    app = create_app(bus=InMemoryBus(), registry=_registry(), gps=_gps(), **kwargs)
    return TestClient(app)


class TestCameraSnapshot:
    def test_returns_upstream_jpeg_bytes(self):
        captured = {}

        def opener(url):
            captured["url"] = url
            return FakeResp(data=b"\xff\xd8jpegbytes", ctype="image/jpeg")

        r = make_client(opener).get("/api/camera/snapshot")
        assert r.status_code == 200
        assert r.content == b"\xff\xd8jpegbytes"
        assert r.headers["content-type"].startswith("image/jpeg")
        # Fetched from go2rtc's frame endpoint for the "van" stream.
        assert "frame.jpeg" in captured["url"] and "src=van" in captured["url"]

    def test_uses_injected_go2rtc_base_not_a_hardcoded_orin_host(self):
        captured = {}

        def opener(url):
            captured["url"] = url
            return FakeResp(b"x")

        make_client(opener, base="http://orin:9999").get("/api/camera/snapshot")
        assert captured["url"].startswith("http://orin:9999")

    def test_upstream_down_is_503_not_500(self):
        def opener(url):
            raise URLError("connection refused")

        r = make_client(opener).get("/api/camera/snapshot")
        assert r.status_code == 503
        assert "error" in r.json()


class TestCameraStream:
    def test_streams_with_upstream_multipart_content_type(self):
        ctype = "multipart/x-mixed-replace; boundary=frame"

        def opener(url):
            assert "stream.mjpeg" in url and "src=van" in url
            return FakeResp(chunks=[b"a", b"b", b"c"], ctype=ctype)

        r = make_client(opener).get("/api/camera/stream")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("multipart/x-mixed-replace")
        assert r.content == b"abc"

    def test_stream_upstream_down_is_503_not_500(self):
        def opener(url):
            raise URLError("connection refused")

        r = make_client(opener).get("/api/camera/stream")
        assert r.status_code == 503

from __future__ import annotations

import pytest

from satori.shade_browser_transport import (
    ShadeBrowserTransportError,
    ShadeDockerBrowserTransport,
    _decode_jpeg_screenshot,
)


def _frame(stream: int, payload: bytes) -> bytes:
    return bytes([stream, 0, 0, 0]) + len(payload).to_bytes(4, "big") + payload


def test_docker_exec_demux_extracts_stdout_and_discards_stderr() -> None:
    data = _frame(1, b'{"ok":') + _frame(2, b"diagnostic") + _frame(1, b"true}")
    assert ShadeDockerBrowserTransport._demux(data, 1024) == b'{"ok":true}'


@pytest.mark.parametrize(
    "data",
    [
        b"short",
        bytes([3, 0, 0, 0]) + (1).to_bytes(4, "big") + b"x",
        bytes([1, 0, 0, 0]) + (8).to_bytes(4, "big") + b"x",
    ],
)
def test_docker_exec_demux_rejects_malformed_or_oversized_frames(data: bytes) -> None:
    with pytest.raises(ShadeBrowserTransportError):
        ShadeDockerBrowserTransport._demux(data, 4)


@pytest.mark.asyncio
async def test_browser_transport_rejects_non_allowlisted_endpoint_before_io() -> None:
    transport = ShadeDockerBrowserTransport()
    try:
        with pytest.raises(ValueError, match="not allowlisted"):
            await transport._call(
                "satori-shade-browser-0123456789abcdef01234567",
                "POST",
                "/internal/v1/browser/debug",
                {},
            )
    finally:
        await transport.aclose()



def test_transport_accepts_only_bounded_jpeg_screenshots() -> None:
    import base64

    jpeg = b"\xff\xd8\xffpayload\xff\xd9"
    assert _decode_jpeg_screenshot(base64.b64encode(jpeg).decode("ascii")) == jpeg
    for invalid in ("bm90LWEtanBlZw==", "%%%invalid%%%", None, 42):
        with pytest.raises(ShadeBrowserTransportError):
            _decode_jpeg_screenshot(invalid)



@pytest.mark.parametrize(
    "jpeg",
    [
        b"not-jpeg" + b"\xff\xd9",
        b"\xff\xd8\xff" + b"truncated",
    ],
)
def test_transport_rejects_jpeg_with_missing_start_or_end_marker(jpeg: bytes) -> None:
    import base64

    with pytest.raises(ShadeBrowserTransportError, match="valid JPEG"):
        _decode_jpeg_screenshot(base64.b64encode(jpeg).decode("ascii"))


@pytest.mark.asyncio
async def test_transport_staged_request_cleanup_uses_container_archive_delete(monkeypatch):
    import httpx

    class CleanupClient:
        def __init__(self, **kwargs):
            self.calls = []

        async def request(self, method, path, **kwargs):
            self.calls.append((method, path))
            return type("Response", (), {"status_code": 200})()

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", CleanupClient)
    transport = ShadeDockerBrowserTransport()
    try:
        await transport._client.request(
            "DELETE",
            "/v1.45/containers/abcdef123456/archive?path=%2Frun%2Fshade%2Frequest-deadbeef.json",
        )
        method, path = transport._client.calls[-1]
        assert method == "DELETE"
        assert path.endswith("/archive?path=%2Frun%2Fshade%2Frequest-deadbeef.json")
    finally:
        await transport.aclose()

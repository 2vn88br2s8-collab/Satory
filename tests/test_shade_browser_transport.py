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
async def test_transport_cleanup_removes_staged_request_from_container(monkeypatch):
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
        await transport._cleanup_staged_request(
            "abcdef123456", "request-deadbeef.json"
        )
        method, path = transport._client.calls[-1]
        assert method == "DELETE"
        assert path.endswith(
            "/archive?path=%2Frun%2Fshade%2Frequest-deadbeef.json"
        )
    finally:
        await transport.aclose()


@pytest.mark.asyncio
async def test_transport_cleans_staged_request_when_exec_creation_fails(monkeypatch):
    import httpx

    class Response:
        def __init__(self, status_code):
            self.status_code = status_code

    class FailingExecClient:
        def __init__(self, **kwargs):
            self.calls = []

        async def request(self, method, path, **kwargs):
            self.calls.append((method, path))
            if method == "PUT":
                return Response(200)
            if method == "DELETE":
                return Response(200)
            raise AssertionError(f"unexpected request: {method}")

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def stream(self, method, path, **kwargs):
            self.calls.append((method, path))
            class Streamed:
                status_code = 500
                headers = {}
                request = None

                async def aiter_bytes(self):
                    yield b""

            yield Streamed()

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", FailingExecClient)
    transport = ShadeDockerBrowserTransport()
    try:
        with pytest.raises(ShadeBrowserTransportError, match="rejected operation"):
            await transport._call(
                "abcdef123456", "POST", "/internal/v1/browser/tabs", {}
            )
        methods = [method for method, _ in transport._client.calls]
        assert methods == ["PUT", "POST", "DELETE"]
        assert "/archive?path=%2Frun%2Fshade%2Frequest-" in transport._client.calls[-1][1]
    finally:
        await transport.aclose()



def test_docker_exec_demux_rejects_nonzero_reserved_header_bytes() -> None:
    malformed = bytes([1, 1, 0, 0]) + (1).to_bytes(4, "big") + b"x"
    with pytest.raises(ShadeBrowserTransportError, match="header"):
        ShadeDockerBrowserTransport._demux(malformed, 1024)


def test_docker_exec_demux_rejects_excessive_frame_count() -> None:
    empty_stderr = _frame(2, b"")
    with pytest.raises(ShadeBrowserTransportError, match="frame"):
        ShadeDockerBrowserTransport._demux(empty_stderr * 4097, 1024)


@pytest.mark.asyncio
async def test_browser_transport_bounds_complete_docker_response(monkeypatch) -> None:
    import httpx

    class LargeResponseClient:
        def __init__(self, **kwargs):
            self.finished = False

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def stream(self, *args, **kwargs):
            client = self

            class Streamed:
                status_code = 200
                headers = {}
                request = None

                async def aiter_bytes(self):
                    yield b"x" * (1024 * 1024)
                    client.finished = True

            yield Streamed()

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", LargeResponseClient)
    transport = ShadeDockerBrowserTransport(max_output_bytes=1024)
    try:
        with pytest.raises(ShadeBrowserTransportError, match="exceeds size limit"):
            await transport._request("GET", "exec/test/json", expected={200})
        assert transport._client.finished is False
    finally:
        await transport.aclose()



@pytest.mark.asyncio
async def test_browser_transport_rejects_non_object_exec_create_response(monkeypatch) -> None:
    import httpx

    class InvalidExecClient:
        def __init__(self, **kwargs):
            self.calls = []

        async def request(self, method, path, **kwargs):
            self.calls.append((method, path))
            if method == "PUT":
                return httpx.Response(200)
            if method == "DELETE":
                return httpx.Response(204)
            raise AssertionError("exec creation uses the bounded stream reader")

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def stream(self, method, path, **kwargs):
            self.calls.append((method, path))
            yield httpx.Response(
                201,
                json=["unexpected"],
                request=httpx.Request(method, "http://docker.test" + path),
            )

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", InvalidExecClient)
    transport = ShadeDockerBrowserTransport()
    try:
        with pytest.raises(ShadeBrowserTransportError, match="identity is invalid"):
            await transport._call("abcdef123456", "POST", "/internal/v1/browser/tabs", {})
        assert [method for method, _ in transport._client.calls] == ["PUT", "POST", "DELETE"]
    finally:
        await transport.aclose()

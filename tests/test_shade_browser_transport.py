from __future__ import annotations

import pytest

from satori.shade_browser_transport import (
    ShadeBrowserTransportError,
    ShadeDockerBrowserTransport,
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

from __future__ import annotations

import asyncio

import pytest

from satori import shade_socks_guard as guard


class RecordingWriter:
    def __init__(self, peer: str = "172.30.80.3") -> None:
        self.peer = peer
        self.payload = bytearray()
        self.closed = False

    def get_extra_info(self, name: str):
        if name == "peername":
            return (self.peer, 43210)
        return None

    def write(self, data: bytes) -> None:
        self.payload.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


def reader_for(payload: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(payload)
    reader.feed_eof()
    return reader


def domain_connect(host: str, port: int = 443, *, command: int = 1) -> bytes:
    encoded = host.encode("ascii")
    return (
        b"\x05\x01\x00"
        + bytes((5, command, 0, 3, len(encoded)))
        + encoded
        + port.to_bytes(2, "big")
    )


@pytest.mark.asyncio
async def test_guard_closes_clients_outside_the_session_subnet_before_reading():
    writer = RecordingWriter("8.8.8.8")

    await guard.handle_client(
        reader_for(b""),
        writer,
        allowed_cidr="172.30.80.0/28",
    )

    assert writer.closed
    assert writer.payload == b""


@pytest.mark.asyncio
async def test_guard_rejects_clearnet_without_opening_tor(monkeypatch):
    async def forbidden_connection(*args, **kwargs):
        raise AssertionError("policy rejection must happen before Tor connection")

    monkeypatch.setattr(guard.asyncio, "open_connection", forbidden_connection)
    writer = RecordingWriter()
    payload = b"\x05\x01\x00" + domain_connect("example.com")

    await guard.handle_client(
        reader_for(payload),
        writer,
        allowed_cidr="172.30.80.0/28",
    )

    assert bytes(writer.payload[:2]) == b"\x05\x00"
    assert bytes(writer.payload[-10:-9]) == b"\x02"
    assert writer.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request", "expected_reply"),
    [
        (b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00", 7),
        (b"\x05\x01\x00\x01\x7f\x00\x00\x01\x01\xbb", 8),
        (domain_connect("a" * 56 + ".onion", 8080), 2),
    ],
)
async def test_guard_rejects_unsupported_socks_commands_addresses_and_ports(
    monkeypatch, request: bytes, expected_reply: int
):
    async def forbidden_connection(*args, **kwargs):
        raise AssertionError("unsupported request must not reach Tor")

    monkeypatch.setattr(guard.asyncio, "open_connection", forbidden_connection)
    writer = RecordingWriter()

    await guard.handle_client(
        reader_for(b"\x05\x01\x00" + request),
        writer,
        allowed_cidr="172.30.80.0/28",
    )

    assert bytes(writer.payload[-10:-9]) == bytes((expected_reply,))
    assert writer.closed


@pytest.mark.asyncio
async def test_guard_rejects_empty_auth_method_list():
    writer = RecordingWriter()

    await guard.handle_client(
        reader_for(b"\x05\x00"),
        writer,
        allowed_cidr="172.30.80.0/28",
    )

    assert bytes(writer.payload) == b"\x05\xff"
    assert writer.closed

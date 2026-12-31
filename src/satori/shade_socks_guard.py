"""Minimal SOCKS5 guard: only v3 onion domains on ports 80/443 reach Tor.

No destination, session, or client data is logged. The guard listens on the
session network; Tor's own SOCKS listener remains bound to loopback.
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import signal

_ONION_V3 = re.compile(r"[a-z2-7]{56}\.onion\Z")
_ALLOWED_PORTS = {80, 443}
_TOR_HOST = "127.0.0.1"
_TOR_PORT = 9051
_GUARD_HOST = "0.0.0.0"
_GUARD_PORT = 9050
_IO_TIMEOUT = 60
_MAX_CLIENTS = 64


def valid_onion_target(host: str, port: int) -> bool:
    """Accept only canonical v3 onion hostnames and HTTP(S) ports."""
    return bool(
        isinstance(host, str)
        and _ONION_V3.fullmatch(host.lower())
        and port in _ALLOWED_PORTS
    )


def validate_session_cidr(cidr: str) -> ipaddress.IPv4Network:
    """Require one canonical private IPv4 /28 for a disposable session."""
    try:
        network = ipaddress.ip_network(cidr, strict=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("SHADE_SESSION_CIDR must be a strict IPv4 network") from exc
    if network.version != 4 or not network.is_private or network.prefixlen != 28:
        raise ValueError("SHADE_SESSION_CIDR must be a private IPv4 /28 session network")
    return network


def peer_allowed(peer: str, cidr: str) -> bool:
    """Limit the public SOCKS guard to the current session network."""
    try:
        return ipaddress.ip_address(peer) in ipaddress.ip_network(cidr, strict=True)
    except (TypeError, ValueError):
        return False


async def _read_socks_reply(reader: asyncio.StreamReader) -> bytes:
    head = await reader.readexactly(4)
    version, reply, reserved, atyp = head
    if version != 5 or reserved != 0 or atyp not in {1, 3, 4} or reply > 8:
        raise ValueError("invalid upstream SOCKS reply")
    if atyp == 1:
        address = await reader.readexactly(4)
    elif atyp == 4:
        address = await reader.readexactly(16)
    else:
        length = (await reader.readexactly(1))[0]
        if length == 0:
            raise ValueError("invalid empty upstream SOCKS domain")
        address = bytes([length]) + await reader.readexactly(length)
    port = await reader.readexactly(2)
    return head + address + port


async def _pipe(
    source: asyncio.StreamReader, destination: asyncio.StreamWriter
) -> None:
    while chunk := await source.read(65536):
        destination.write(chunk)
        await destination.drain()
    try:
        destination.write_eof()
    except (AttributeError, NotImplementedError, OSError, RuntimeError):
        pass


async def _tunnel(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    tor_reader: asyncio.StreamReader,
    tor_writer: asyncio.StreamWriter,
) -> None:
    tasks = {
        asyncio.create_task(_pipe(client_reader, tor_writer)),
        asyncio.create_task(_pipe(tor_reader, client_writer)),
    }
    try:
        done, pending = await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED
        )
        await asyncio.gather(*done, return_exceptions=True)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        tor_writer.close()
        await tor_writer.wait_closed()


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    allowed_cidr: str,
) -> None:
    """Handle one SOCKS5 CONNECT without exposing hostnames in logs."""
    peer_info = writer.get_extra_info("peername")
    peer_ip = str(peer_info[0]) if peer_info else ""
    if not peer_allowed(peer_ip, allowed_cidr):
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return

    tor_writer: asyncio.StreamWriter | None = None
    try:
        async with asyncio.timeout(_IO_TIMEOUT):
            greeting = await reader.readexactly(2)
            version, method_count = greeting
            methods = await reader.readexactly(method_count)
            if version != 5 or 0 not in methods:
                writer.write(b"\x05\xff")
                await writer.drain()
                return
            writer.write(b"\x05\x00")
            await writer.drain()

            request = await reader.readexactly(4)
            version, command, reserved, address_type = request
            if version != 5 or reserved != 0:
                return
            if command != 1:
                writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            if address_type != 3:
                writer.write(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return

            host_length = (await reader.readexactly(1))[0]
            host_bytes = await reader.readexactly(host_length)
            host = host_bytes.decode("ascii", "strict").lower()
            port = int.from_bytes(await reader.readexactly(2), "big")
            if not valid_onion_target(host, port):
                writer.write(b"\x05\x02\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return

            tor_reader, tor_writer = await asyncio.open_connection(_TOR_HOST, _TOR_PORT)
            tor_writer.write(b"\x05\x01\x00")
            await tor_writer.drain()
            if await tor_reader.readexactly(2) != b"\x05\x00":
                raise ConnectionError("Tor SOCKS authentication negotiation failed")

            encoded_host = host.encode("ascii")
            tor_writer.write(
                b"\x05\x01\x00\x03"
                + bytes([len(encoded_host)])
                + encoded_host
                + port.to_bytes(2, "big")
            )
            await tor_writer.drain()
            reply = await _read_socks_reply(tor_reader)
            writer.write(reply)
            await writer.drain()
            if reply[1] != 0:
                return
        await _tunnel(reader, writer, tor_reader, tor_writer)
        tor_writer = None
    except (
        asyncio.IncompleteReadError,
        TimeoutError,
        UnicodeError,
        OSError,
        ValueError,
    ):
        # Deliberately do not log peer addresses, destinations, or protocol payloads.
        pass
    finally:
        if tor_writer is not None:
            tor_writer.close()
            try:
                await tor_writer.wait_closed()
            except OSError:
                pass
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def main() -> None:
    cidr = os.environ.get("SHADE_SESSION_CIDR", "")
    try:
        network = validate_session_cidr(cidr)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    torrc_path = os.environ.get("SHADE_TORRC_PATH", "/etc/tor/torrc")
    if not torrc_path.startswith("/"):
        raise SystemExit("SHADE_TORRC_PATH must be an absolute path")

    tor = await asyncio.create_subprocess_exec(
        "tor", "-f", torrc_path,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)

    try:
        for _ in range(90):
            if tor.returncode is not None:
                raise SystemExit("Tor exited before its local SOCKS listener became ready")
            try:
                _reader, probe_writer = await asyncio.open_connection(_TOR_HOST, _TOR_PORT)
                probe_writer.close()
                await probe_writer.wait_closed()
                break
            except OSError:
                await asyncio.sleep(1)
        else:
            raise SystemExit("Tor local SOCKS listener did not become ready")

        capacity = asyncio.Semaphore(_MAX_CLIENTS)

        async def accept_client(
            client_reader: asyncio.StreamReader,
            client_writer: asyncio.StreamWriter,
        ) -> None:
            if capacity.locked():
                client_writer.close()
                await client_writer.wait_closed()
                return
            async with capacity:
                await handle_client(
                    client_reader,
                    client_writer,
                    allowed_cidr=str(network),
                )

        server = await asyncio.start_server(
            accept_client,
            _GUARD_HOST,
            _GUARD_PORT,
            limit=65536,
            backlog=_MAX_CLIENTS,
        )
        async with server:
            tor_wait = asyncio.create_task(tor.wait())
            stop_wait = asyncio.create_task(stopping.wait())
            done, pending = await asyncio.wait(
                {tor_wait, stop_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if tor_wait in done:
                raise SystemExit("Tor exited; Shade SOCKS guard is shutting down")
    finally:
        if tor.returncode is None:
            tor.terminate()
            try:
                await asyncio.wait_for(tor.wait(), timeout=10)
            except TimeoutError:
                tor.kill()
                await tor.wait()


if __name__ == "__main__":
    asyncio.run(main())

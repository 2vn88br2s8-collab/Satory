#!/usr/bin/env python3
"""Live Shade browser/Tor gateway smoke test; prints no destinations or secrets."""
from __future__ import annotations

import json
import os
import socket
import urllib.request
from pathlib import Path


def receive(sock: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        part = sock.recv(count - len(chunks))
        if not part:
            raise RuntimeError("SOCKS gateway closed the connection")
        chunks.extend(part)
    return bytes(chunks)


def socks_reply(sock: socket.socket) -> int:
    head = receive(sock, 4)
    if head[0] != 5 or head[2] != 0:
        raise RuntimeError("invalid SOCKS reply")
    if head[3] == 1:
        receive(sock, 4)
    elif head[3] == 4:
        receive(sock, 16)
    elif head[3] == 3:
        receive(sock, receive(sock, 1)[0])
    else:
        raise RuntimeError("invalid SOCKS address type")
    receive(sock, 2)
    return head[1]


def probe(command: int, address_type: int, address: bytes, port: int) -> int:
    with socket.create_connection(("shade-tor", 9050), timeout=15) as sock:
        sock.settimeout(30)
        sock.sendall(b"\x05\x01\x00")
        if receive(sock, 2) != b"\x05\x00":
            raise RuntimeError("SOCKS no-auth negotiation failed")
        request = b"\x05" + bytes([command, 0, address_type])
        if address_type == 3:
            request += bytes([len(address)]) + address
        else:
            request += address
        sock.sendall(request + port.to_bytes(2, "big"))
        return socks_reply(sock)


def main() -> None:
    with urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=5) as response:
        if response.status != 200 or json.load(response).get("status") != "ready":
            raise RuntimeError("Shade browser agent is not ready")

    # Confirm the running Chromium process carries the expected remote-DNS SOCKS
    # policy and does not have a direct-network fallback.
    expected_flags = (
        "--proxy-server=socks5://shade-tor:9050",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE shade-tor",
    )
    found = False
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = (entry / "cmdline").read_bytes().decode("utf-8", "ignore").split("\0")
        except OSError:
            continue
        if args and Path(args[0]).name == "chromium":
            if all(flag in args for flag in expected_flags):
                found = True
                break
    if not found:
        raise RuntimeError("Chromium is missing the enforced Shade SOCKS/resolver flags")

    onion = ("a" * 56 + ".onion").encode("ascii")
    onion_reply = probe(1, 3, onion, 80)
    if onion_reply == 2:
        raise RuntimeError("v3 onion domain was rejected by the gateway policy")

    clearnet_reply = probe(1, 3, b"example.com", 443)
    if clearnet_reply != 2:
        raise RuntimeError("clearnet SOCKS request was not rejected")

    ip_reply = probe(1, 1, b"\x7f\x00\x00\x01", 80)
    if ip_reply != 8:
        raise RuntimeError("IP-literal SOCKS request was not rejected")

    udp_reply = probe(3, 1, b"\x00\x00\x00\x00", 0)
    if udp_reply != 7:
        raise RuntimeError("UDP ASSOCIATE request was not rejected")

    print("Shade live smoke test passed: Chromium policy, onion forwarding, clearnet/IP/UDP rejection.")


if __name__ == "__main__":
    main()

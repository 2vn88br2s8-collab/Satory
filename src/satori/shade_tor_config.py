"""Fail-closed Tor pluggable-transport configuration for disposable Shade gateways."""
from __future__ import annotations

import ipaddress
import re
from enum import StrEnum


class TorTransport(StrEnum):
    DIRECT = "direct"
    OBFS4 = "obfs4"
    SNOWFLAKE = "snowflake"


_MAX_BRIDGES = 8
_MAX_BRIDGE_LINE = 1024
_FINGERPRINT = re.compile(r"^[A-Fa-f0-9]{40}$")
_TOKEN = re.compile(r"^[A-Za-z0-9._:/=+,-?&@\\[\\]]+$")


class TorTransportConfigError(ValueError):
    """Invalid or unsafe Tor transport configuration."""


def _validate_endpoint(value: str) -> None:
    host, separator, port_text = value.rpartition(":")
    if not separator or not port_text.isdecimal():
        raise TorTransportConfigError("bridge endpoint is invalid")
    try:
        port = int(port_text)
        ipaddress.ip_address(host.strip("[]"))
    except ValueError as exc:
        raise TorTransportConfigError("bridge endpoint must use an IP address") from exc
    if not 1 <= port <= 65535:
        raise TorTransportConfigError("bridge port is outside the allowed range")


def _validate_bridge_line(line: str, transport: TorTransport) -> str:
    if not isinstance(line, str) or not line or len(line) > _MAX_BRIDGE_LINE:
        raise TorTransportConfigError("bridge line is empty or too long")
    if any(ord(char) < 32 or ord(char) == 127 for char in line):
        raise TorTransportConfigError("bridge line contains control characters")
    parts = line.split()
    if len(parts) < 3 or parts[0] != "Bridge" or parts[1] != transport.value:
        raise TorTransportConfigError("bridge line does not match selected transport")
    if any(not _TOKEN.fullmatch(part) for part in parts):
        raise TorTransportConfigError("bridge line contains unsupported characters")
    _validate_endpoint(parts[2])
    if transport is TorTransport.OBFS4:
        if len(parts) < 4 or not _FINGERPRINT.fullmatch(parts[3]):
            raise TorTransportConfigError("obfs4 bridge fingerprint is invalid")
        options = parts[4:]
        if not any(option.startswith("cert=") for option in options):
            raise TorTransportConfigError("obfs4 bridge certificate is required")
    return " ".join(parts)


def build_tor_transport_directives(
    transport: str, bridge_lines: tuple[str, ...] | list[str] = ()
) -> tuple[str, ...]:
    """Return validated Tor directives; never accepts arbitrary torrc fragments."""
    try:
        selected = TorTransport(transport)
    except ValueError as exc:
        raise TorTransportConfigError("unsupported Tor transport") from exc

    if len(bridge_lines) > _MAX_BRIDGES:
        raise TorTransportConfigError("too many Tor bridges configured")
    if selected is TorTransport.DIRECT:
        if bridge_lines:
            raise TorTransportConfigError("direct mode cannot include bridge lines")
        return ()

    validated = tuple(_validate_bridge_line(line, selected) for line in bridge_lines)
    if selected is TorTransport.OBFS4 and not validated:
        raise TorTransportConfigError("obfs4 mode requires at least one bridge")

    plugin = (
        "ClientTransportPlugin obfs4 exec /usr/bin/obfs4proxy"
        if selected is TorTransport.OBFS4
        else "ClientTransportPlugin snowflake exec /usr/bin/snowflake-client"
    )
    return ("UseBridges 1", plugin, *validated)

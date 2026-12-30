"""Strict destination parsing for the future Shadow onion browser runtime.

This module validates syntax and destination class only. It does not perform
network access; the runtime must still enforce Tor-only egress at the network
namespace/container boundary.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

_ONION_V3 = re.compile(r"[a-z2-7]{56}\\.onion\\Z")
_MAX_URL_LENGTH = 2048
_ALLOWED_PORTS = {80, 443}


class ShadowDestinationError(ValueError):
    """Raised when a destination is outside Shadow's supported URL policy."""


def validate_onion_url(value: str) -> str:
    """Return a normalized HTTP(S) v3 onion URL or fail closed."""
    if not isinstance(value, str) or not value or len(value) > _MAX_URL_LENGTH:
        raise ShadowDestinationError("destination URL is empty or too long")
    if value != value.strip() or any(ord(char) < 0x20 or char.isspace() for char in value):
        raise ShadowDestinationError("destination URL contains whitespace or controls")
    if "\\\\" in value:
        raise ShadowDestinationError("backslashes are not allowed in destination URLs")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ShadowDestinationError("destination URL is malformed") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ShadowDestinationError("only HTTP and HTTPS onion URLs are supported")
    if parsed.username is not None or parsed.password is not None:
        raise ShadowDestinationError("credentials in destination URLs are not allowed")
    host = parsed.hostname
    if not host or not _ONION_V3.fullmatch(host.lower()):
        raise ShadowDestinationError("a valid v3 .onion hostname is required")
    if port is not None and port not in _ALLOWED_PORTS:
        raise ShadowDestinationError("destination port is not allowed")
    if not parsed.netloc or parsed.netloc.endswith("."):
        raise ShadowDestinationError("destination authority is malformed")

    authority = host.lower()
    if port is not None:
        authority = f"{authority}:{port}"
    return f"{scheme}://{authority}{parsed.path or '/'}" + (
        f"?{parsed.query}" if parsed.query else ""
    ) + (f"#{parsed.fragment}" if parsed.fragment else "")

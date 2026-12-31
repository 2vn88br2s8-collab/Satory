"""Compose health check for the private Shade Docker gateway (HTTP dev / mTLS prod)."""
from __future__ import annotations

import os
import ssl
from urllib.request import urlopen


def main() -> None:
    cert = os.getenv("SATORI_SHADE_GATEWAY_TLS_CERT")
    key = os.getenv("SATORI_SHADE_GATEWAY_TLS_KEY")
    ca = os.getenv("SATORI_SHADE_GATEWAY_CLIENT_CA")
    values = (cert, key, ca)
    if any(values) and not all(values):
        raise SystemExit("incomplete Shade gateway mTLS configuration")
    if all(values):
        context = ssl.create_default_context(cafile=ca)
        context.load_cert_chain(certfile=cert, keyfile=key)
        # The health probe is loopback-only; retain CA verification and mTLS
        # while avoiding a DNS SAN requirement for 127.0.0.1.
        context.check_hostname = False
        url = "https://127.0.0.1:8765/health/ready"
    else:
        context = None
        url = "http://127.0.0.1:8765/health/ready"
    with urlopen(url, timeout=3, context=context) as response:
        if response.status != 200:
            raise SystemExit("Shade gateway is not ready")


if __name__ == "__main__":
    main()

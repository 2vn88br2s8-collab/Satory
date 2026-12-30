"""Build a volatile Tor configuration and exec Tor without logging bridge data."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from shade_tor_config import TorTransportConfigError, build_tor_transport_directives


def main() -> int:
    base = Path("/etc/tor/torrc").read_text(encoding="utf-8")
    transport = os.environ.get("SHADE_TOR_TRANSPORT", "direct")
    raw_bridges = os.environ.get("SHADE_BRIDGE_LINES", "")
    bridges = tuple(line.strip() for line in raw_bridges.splitlines() if line.strip())
    try:
        directives = build_tor_transport_directives(transport, bridges)
    except TorTransportConfigError:
        print("Shade Tor transport configuration rejected", file=sys.stderr)
        return 78

    target = Path("/tmp/torrc")
    target.write_text(base.rstrip() + ("\n" + "\n".join(directives) if directives else "") + "\n",
                      encoding="utf-8")
    target.chmod(0o600)
    os.execvp("tor", ["tor", "-f", str(target)])
    return 127


if __name__ == "__main__":
    raise SystemExit(main())

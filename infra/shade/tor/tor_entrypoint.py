"""Build a volatile Tor configuration and exec Tor without logging bridge data."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from shade_tor_config import TorTransportConfigError, build_tor_transport_directives


def main() -> int:
    base = Path("/etc/tor/torrc").read_text(encoding="utf-8")
    transport = os.environ.get("SHADE_TOR_TRANSPORT", "direct")
    bridge_file = Path(os.environ.get("SHADE_BRIDGE_FILE", "/run/shade/bridges"))
    try:
        raw_bridges = bridge_file.read_text(encoding="ascii") if bridge_file.exists() else ""
        bridges = tuple(line.strip() for line in raw_bridges.splitlines() if line.strip())
        directives = build_tor_transport_directives(transport, bridges)
    except (OSError, UnicodeError, TorTransportConfigError):
        print("Shade Tor transport configuration rejected", file=sys.stderr)
        return 78
    finally:
        # The injected source file is no longer needed after parsing. The generated
        # torrc remains on volatile /tmp with mode 0600 for the Tor process.
        try:
            bridge_file.unlink(missing_ok=True)
        except OSError:
            pass

    data_directory = Path("/tmp/tor")
    data_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_directory.chmod(0o700)

    target = Path("/tmp/torrc")
    target.write_text(
        base.rstrip() + ("\n" + "\n".join(directives) if directives else "") + "\n",
        encoding="utf-8",
    )
    target.chmod(0o600)
    # The guard supervises Tor and exposes only filtered SOCKS5 CONNECT traffic
    # on the per-session network. Tor itself stays on loopback:9051.
    os.environ["SHADE_TORRC_PATH"] = str(target)
    os.execvp("python3", ["python3", "/opt/shade/socks_guard.py"])
    return 127


if __name__ == "__main__":
    raise SystemExit(main())

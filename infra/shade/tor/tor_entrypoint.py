"""Build a volatile Tor configuration and exec Tor without logging bridge data."""
from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path

from shade_tor_config import TorTransportConfigError, build_tor_transport_directives

_BRIDGE_FILE = Path("/run/shade/bridges")
_MAX_BRIDGE_BYTES = 8_192
_BRIDGE_WAIT_SECONDS = 10.0


def _read_bridge_lines(path: Path) -> tuple[str, ...]:
    """Read the Docker-injected bridge file without following links or unbounded reads."""
    if path != _BRIDGE_FILE:
        raise OSError("unexpected Shade bridge file path")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return ()
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0:
            raise OSError("invalid Shade bridge file identity")
        if metadata.st_mode & 0o022 or metadata.st_size > _MAX_BRIDGE_BYTES:
            raise OSError("unsafe Shade bridge file permissions or size")
        chunks = bytearray()
        while len(chunks) <= _MAX_BRIDGE_BYTES:
            chunk = os.read(descriptor, min(1024, _MAX_BRIDGE_BYTES + 1 - len(chunks)))
            if not chunk:
                break
            chunks.extend(chunk)
        if len(chunks) > _MAX_BRIDGE_BYTES:
            raise OSError("Shade bridge file exceeds size limit")
        raw = chunks.decode("ascii")
        # Docker archive extraction may expose the destination while it is still
        # being written. Bridge uploads always end with a newline; wait for it.
        if raw and not raw.endswith("\n"):
            return ()
        return tuple(line.strip() for line in raw.splitlines() if line.strip())
    finally:
        os.close(descriptor)


def main() -> int:
    base = Path("/etc/tor/torrc").read_text(encoding="utf-8")
    transport = os.environ.get("SHADE_TOR_TRANSPORT", "direct")
    configured_bridge_file = Path(os.environ.get("SHADE_BRIDGE_FILE", str(_BRIDGE_FILE)))
    try:
        if configured_bridge_file != _BRIDGE_FILE:
            raise OSError("unexpected Shade bridge file path")
        if transport in {"obfs4", "snowflake"}:
            deadline = time.monotonic() + _BRIDGE_WAIT_SECONDS
            bridges = ()
            while not bridges and time.monotonic() < deadline:
                bridges = _read_bridge_lines(_BRIDGE_FILE)
                if not bridges:
                    time.sleep(0.05)
        else:
            bridges = _read_bridge_lines(_BRIDGE_FILE)
        directives = build_tor_transport_directives(transport, bridges)
    except (OSError, UnicodeError, TorTransportConfigError):
        print("Shade Tor transport configuration rejected", file=sys.stderr)
        return 78
    finally:
        try:
            _BRIDGE_FILE.unlink(missing_ok=True)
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
    os.environ["SHADE_TORRC_PATH"] = str(target)
    os.execvp("python3", ["python3", "/opt/shade/socks_guard.py"])
    return 127


if __name__ == "__main__":
    raise SystemExit(main())

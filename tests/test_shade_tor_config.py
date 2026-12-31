from __future__ import annotations

import pytest

from satori.shade_tor_config import (
    TorTransportConfigError,
    build_tor_transport_directives,
)


OBFS4 = (
    "Bridge obfs4 198.51.100.10:443 "
    "0123456789ABCDEF0123456789ABCDEF01234567 "
    "cert=abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG "
    "iat-mode=0"
)
SNOWFLAKE = "Bridge snowflake 198.51.100.11:443"


def test_direct_transport_has_no_bridge_directives():
    assert build_tor_transport_directives("direct") == ()


def test_obfs4_transport_requires_and_emits_valid_bridge():
    result = build_tor_transport_directives("obfs4", [OBFS4])
    assert result[0] == "UseBridges 1"
    assert result[1] == "ClientTransportPlugin obfs4 exec /usr/bin/obfs4proxy"
    assert result[2].startswith("Bridge obfs4 ")


def test_snowflake_transport_uses_native_client_plugin():
    result = build_tor_transport_directives("snowflake", [SNOWFLAKE])
    assert result == (
        "UseBridges 1",
        "ClientTransportPlugin snowflake exec /usr/bin/snowflake-client",
        SNOWFLAKE,
    )


@pytest.mark.parametrize("line", [
    "Bridge obfs4 198.51.100.10:443",
    "Bridge obfs4 198.51.100.10:443 " + "A" * 40,
    "Bridge obfs4 198.51.100.10:443 " + "A" * 40 + " cert=x\nControlPort 9051",
    "Bridge obfs4 example.com:443 " + "A" * 40 + " cert=x",
    "Bridge obfs4 198.51.100.10:99999 " + "A" * 40 + " cert=x",
    "ControlPort 9051",
])
def test_rejects_malformed_or_injected_bridge_lines(line):
    with pytest.raises(TorTransportConfigError):
        build_tor_transport_directives("obfs4", [line])


def test_snowflake_requires_an_explicit_bridge():
    with pytest.raises(TorTransportConfigError):
        build_tor_transport_directives("snowflake")


def test_direct_mode_rejects_bridge_configuration():
    with pytest.raises(TorTransportConfigError):
        build_tor_transport_directives("direct", [SNOWFLAKE])


def test_transport_mismatch_is_rejected():
    with pytest.raises(TorTransportConfigError):
        build_tor_transport_directives("obfs4", [SNOWFLAKE])


def test_bridge_count_is_bounded():
    with pytest.raises(TorTransportConfigError):
        build_tor_transport_directives("snowflake", [SNOWFLAKE] * 9)


def test_tor_entrypoint_starts_the_session_socks_guard_after_building_config():
    from pathlib import Path

    entrypoint = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "shade"
        / "tor"
        / "tor_entrypoint.py"
    ).read_text(encoding="utf-8")

    assert 'data_directory = Path("/tmp/tor")' in entrypoint
    assert "data_directory.mkdir(mode=0o700, parents=True, exist_ok=True)" in entrypoint
    assert 'os.environ["SHADE_TORRC_PATH"] = str(target)' in entrypoint
    assert 'os.execvp("python3", ["python3", "/opt/shade/socks_guard.py"])' in entrypoint
    assert 'os.execvp("tor", ["tor", "-f", str(target)])' not in entrypoint


def test_tor_entrypoint_uses_bounded_no_follow_bridge_file_reader():
    from pathlib import Path

    entrypoint = (Path(__file__).resolve().parents[1] / "infra" / "shade" / "tor" / "tor_entrypoint.py").read_text(encoding="utf-8")
    assert "os.O_NOFOLLOW" in entrypoint
    assert "os.fstat(descriptor)" in entrypoint
    assert "stat.S_ISREG(metadata.st_mode)" in entrypoint
    assert "_MAX_BRIDGE_BYTES = 8_192" in entrypoint
    assert "len(chunks) > _MAX_BRIDGE_BYTES" in entrypoint


def test_tor_entrypoint_rejects_custom_bridge_path_before_cleanup():
    from pathlib import Path

    entrypoint = (Path(__file__).resolve().parents[1] / "infra" / "shade" / "tor" / "tor_entrypoint.py").read_text(encoding="utf-8")
    assert "configured_bridge_file != _BRIDGE_FILE" in entrypoint
    assert "_BRIDGE_FILE.unlink(missing_ok=True)" in entrypoint
    assert "bridge_file.unlink(missing_ok=True)" not in entrypoint

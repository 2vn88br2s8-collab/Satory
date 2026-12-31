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

    entrypoint_path = (
        Path(__file__).resolve().parents[1]
        / "infra" / "shade" / "tor" / "tor_entrypoint.py"
    )
    entrypoint = entrypoint_path.read_text(encoding="utf-8")
    assert "O_NOFOLLOW" in entrypoint
    assert "os.fstat(descriptor)" in entrypoint
    assert "stat.S_ISREG(metadata.st_mode)" in entrypoint
    assert "_MAX_BRIDGE_BYTES = 8_192" in entrypoint
    assert "len(chunks) > _MAX_BRIDGE_BYTES" in entrypoint
    assert "_BRIDGE_WAIT_SECONDS = 10.0" in entrypoint
    assert "while not bridges" in entrypoint


def test_tor_entrypoint_rejects_custom_bridge_path_before_cleanup():
    from pathlib import Path

    entrypoint_path = (
        Path(__file__).resolve().parents[1]
        / "infra" / "shade" / "tor" / "tor_entrypoint.py"
    )
    entrypoint = entrypoint_path.read_text(encoding="utf-8")
    assert "configured_bridge_file != _BRIDGE_FILE" in entrypoint
    assert "_BRIDGE_FILE.unlink(missing_ok=True)" in entrypoint
    assert "bridge_file.unlink(missing_ok=True)" not in entrypoint


def _load_tor_entrypoint(monkeypatch):
    import importlib.util
    from pathlib import Path

    entrypoint_path = (
        Path(__file__).resolve().parents[1]
        / "infra" / "shade" / "tor" / "tor_entrypoint.py"
    )
    source_root = Path(__file__).resolve().parents[1] / "src" / "satori"
    monkeypatch.syspath_prepend(str(source_root))
    monkeypatch.syspath_prepend(str(entrypoint_path.parent))
    spec = importlib.util.spec_from_file_location(
        "satori_shade_tor_entrypoint_test", entrypoint_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tor_entrypoint_reads_root_owned_bridge_file_without_following_links(tmp_path, monkeypatch):
    import stat
    from types import SimpleNamespace

    module = _load_tor_entrypoint(monkeypatch)
    module._BRIDGE_FILE = tmp_path / "bridges"
    bridge = "Bridge snowflake 198.51.100.11:443\n"
    module._BRIDGE_FILE.write_text(bridge, encoding="ascii")
    module._BRIDGE_FILE.chmod(0o444)
    monkeypatch.setattr(
        module.os,
        "fstat",
        lambda descriptor: SimpleNamespace(
            st_mode=stat.S_IFREG | 0o444, st_uid=0, st_size=len(bridge)
        ),
    )

    assert module._read_bridge_lines(module._BRIDGE_FILE) == (bridge.strip(),)


def test_tor_entrypoint_rejects_oversized_bridge_file_before_read(tmp_path, monkeypatch):
    import stat
    from types import SimpleNamespace

    module = _load_tor_entrypoint(monkeypatch)
    module._BRIDGE_FILE = tmp_path / "bridges"
    module._BRIDGE_FILE.write_bytes(b"x" * 8193)
    module._BRIDGE_FILE.chmod(0o444)
    monkeypatch.setattr(
        module.os,
        "fstat",
        lambda descriptor: SimpleNamespace(
            st_mode=stat.S_IFREG | 0o444, st_uid=0, st_size=8193
        ),
    )

    with pytest.raises(OSError, match="permissions or size"):
        module._read_bridge_lines(module._BRIDGE_FILE)


def test_tor_entrypoint_rejects_bridge_symlink(tmp_path, monkeypatch):
    module = _load_tor_entrypoint(monkeypatch)
    target = tmp_path / "actual-bridges"
    target.write_text("Bridge snowflake 198.51.100.11:443\\n", encoding="ascii")
    module._BRIDGE_FILE = tmp_path / "bridges"
    module._BRIDGE_FILE.symlink_to(target)

    with pytest.raises(OSError):
        module._read_bridge_lines(module._BRIDGE_FILE)


def test_tor_entrypoint_waits_for_complete_bridge_archive_write(tmp_path, monkeypatch):
    import stat
    from types import SimpleNamespace

    module = _load_tor_entrypoint(monkeypatch)
    module._BRIDGE_FILE = tmp_path / "bridges"
    module._BRIDGE_FILE.write_text("Bridge snowflake 198.51.100.11:443", encoding="ascii")
    module._BRIDGE_FILE.chmod(0o444)
    monkeypatch.setattr(
        module.os,
        "fstat",
        lambda descriptor: SimpleNamespace(
            st_mode=stat.S_IFREG | 0o444, st_uid=0,
            st_size=len("Bridge snowflake 198.51.100.11:443"),
        ),
    )
    assert module._read_bridge_lines(module._BRIDGE_FILE) == ()

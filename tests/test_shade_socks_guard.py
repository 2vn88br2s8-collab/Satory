from satori.shade_socks_guard import (
    peer_allowed,
    valid_onion_target,
    validate_session_cidr,
)

VALID_ONION = "a" * 56 + ".onion"


def test_guard_accepts_only_v3_onion_http_targets() -> None:
    assert valid_onion_target(VALID_ONION, 80)
    assert valid_onion_target(VALID_ONION.upper(), 443)


def test_guard_rejects_clearnet_invalid_hosts_and_unsupported_ports() -> None:
    for host, port in (
        ("example.com", 443),
        ("a" * 55 + ".onion", 80),
        ("a" * 56 + ".onion.evil.test", 443),
        ("a" * 56 + ".onion", 53),
        ("a" * 56 + ".onion", 8080),
        ("127.0.0.1", 80),
        ("b" * 56 + ".onion", 0),
    ):
        assert not valid_onion_target(host, port)


def test_guard_accepts_only_clients_in_the_session_subnet() -> None:
    cidr = "172.30.80.0/28"
    assert peer_allowed("172.30.80.3", cidr)
    assert not peer_allowed("172.30.81.3", cidr)
    assert not peer_allowed("8.8.8.8", cidr)
    assert not peer_allowed("not-an-ip", cidr)


def test_guard_rejects_invalid_session_networks() -> None:
    assert not peer_allowed("172.30.80.3", "172.30.80.1/28")
    assert not peer_allowed("172.30.80.3", "invalid")


def test_guard_uses_the_generated_volatile_tor_configuration():
    import inspect
    import satori.shade_socks_guard as guard

    source = inspect.getsource(guard.main)
    assert 'os.environ.get("SHADE_TORRC_PATH", "/etc/tor/torrc")' in source
    assert '"tor", "-f", torrc_path' in source



def test_guard_validates_canonical_private_ipv4_session_subnets():
    assert str(validate_session_cidr("172.30.80.0/28")) == "172.30.80.0/28"
    for cidr in (
        "",
        "172.30.80.1/28",
        "172.30.80.0/27",
        "8.8.8.0/28",
        "2001:db8::/124",
        "invalid",
    ):
        import pytest

        with pytest.raises(ValueError):
            validate_session_cidr(cidr)



def test_guard_rejects_ipv6_peer_on_ipv4_session_network():
    assert not peer_allowed("2001:db8::1", "172.30.80.0/28")

import pytest

from satory.shadow_sessions import (
    ShadowSessionBroker,
    ShadowSessionCapacityError,
    ShadowSessionError,
)


def test_shadow_capability_is_random_validated_and_revocable():
    broker = ShadowSessionBroker()
    token, session = broker.create()

    assert len(token) >= 40
    assert session.expires_at > 0
    assert broker.validate(token) == session
    assert broker.revoke(token) is True
    assert broker.revoke(token) is False
    with pytest.raises(ShadowSessionError):
        broker.validate(token)


def test_shadow_broker_stores_only_token_digest():
    broker = ShadowSessionBroker()
    token, _ = broker.create()

    assert token not in repr(broker._sessions)
    assert len(broker._sessions) == 1
    assert next(iter(broker._sessions)) != token.encode()


def test_shadow_sessions_expire_and_capacity_is_bounded():
    now = [100.0]
    broker = ShadowSessionBroker(
        ttl_seconds=30,
        max_sessions=1,
        clock=lambda: now[0],
    )
    token, _ = broker.create()
    with pytest.raises(ShadowSessionCapacityError):
        broker.create()

    now[0] = 131.0
    with pytest.raises(ShadowSessionError):
        broker.validate(token)
    new_token, _ = broker.create()
    assert broker.validate(new_token)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"ttl_seconds": 1},
        {"ttl_seconds": 3601},
        {"max_sessions": 0},
        {"token_bytes": 16},
    ],
)
def test_shadow_broker_rejects_unsafe_limits(kwargs):
    with pytest.raises(ValueError):
        ShadowSessionBroker(**kwargs)


def test_shadow_broker_rejects_malformed_capabilities():
    broker = ShadowSessionBroker()
    for token in ("", "not-ascii-\u2603", "x" * 257):
        with pytest.raises(ShadowSessionError):
            broker.validate(token)

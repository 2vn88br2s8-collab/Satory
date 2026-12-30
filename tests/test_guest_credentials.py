import pytest
from pydantic import SecretStr

from satory.guest_credentials import (
    EphemeralGuestCredentialStore,
    GuestSessionCapacityError,
)


def test_guest_credential_is_available_only_for_matching_provider():
    store = EphemeralGuestCredentialStore()
    token = store.create("nvidia", "guest-provider-secret")

    secret = store.get(token, "nvidia")

    assert isinstance(secret, SecretStr)
    assert secret.get_secret_value() == "guest-provider-secret"
    assert store.get(token, "openai") is None
    assert "guest-provider-secret" not in repr(store)


def test_guest_credential_can_be_revoked_immediately():
    store = EphemeralGuestCredentialStore()
    token = store.create("nvidia", "guest-provider-secret")

    assert store.revoke(token) is True
    assert store.get(token, "nvidia") is None
    assert store.revoke(token) is False


def test_guest_credential_expires_and_is_purged():
    now = [100.0]
    store = EphemeralGuestCredentialStore(ttl_seconds=60, clock=lambda: now[0])
    token = store.create("nvidia", "guest-provider-secret")

    now[0] = 159.9
    assert store.get(token, "nvidia") is not None

    now[0] = 160.0
    assert store.get(token, "nvidia") is None
    assert store.active_sessions == 0


def test_guest_store_is_bounded_and_fails_closed_at_capacity():
    store = EphemeralGuestCredentialStore(max_sessions=1)
    store.create("nvidia", "guest-provider-secret")

    with pytest.raises(GuestSessionCapacityError):
        store.create("openai", "another-provider-secret")

    assert store.active_sessions == 1


def test_guest_store_rejects_invalid_provider_credentials():
    store = EphemeralGuestCredentialStore()

    with pytest.raises(ValueError):
        store.create("unknown/provider", "guest-provider-secret")
    with pytest.raises(ValueError):
        store.create("nvidia", " short ")
    assert store.active_sessions == 0


def test_guest_store_rejects_invalid_or_empty_session_tokens():
    store = EphemeralGuestCredentialStore()
    assert store.get("", "nvidia") is None
    assert store.get("non-ascii-\u2603", "nvidia") is None
    assert store.revoke("") is False
    assert store.revoke("non-ascii-\u2603") is False

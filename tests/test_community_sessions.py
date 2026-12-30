import pytest
from pydantic import SecretStr

from satory.community import AnonymousSessionError, AnonymousSessionTokens


def test_anonymous_session_token_round_trip_and_stable_identity():
    tokens = AnonymousSessionTokens(SecretStr("x" * 48), ttl_seconds=600)
    token = tokens.issue(now=1000)
    first = tokens.identity_digest(token, now=1001)
    second = tokens.identity_digest(token, now=1001)
    assert len(first) == 32
    assert first == second


def test_anonymous_session_token_rejects_expired_tokens():
    tokens = AnonymousSessionTokens(SecretStr("x" * 48), ttl_seconds=600)
    token = tokens.issue(now=1000)
    with pytest.raises(AnonymousSessionError):
        tokens.identity_digest(token, now=1600)


def test_anonymous_session_token_rejects_tampering():
    tokens = AnonymousSessionTokens(SecretStr("x" * 48), ttl_seconds=600)
    token = tokens.issue(now=1000)
    expires, nonce, signature = token.split(".")
    replacement = "A" if signature[0] != "A" else "B"
    tampered = f"{expires}.{nonce}.{replacement}{signature[1:]}"
    with pytest.raises(AnonymousSessionError):
        tokens.identity_digest(tampered, now=1001)


def test_anonymous_session_signing_key_must_be_strong():
    with pytest.raises(ValueError):
        AnonymousSessionTokens(SecretStr("too-short"))

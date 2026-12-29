from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException

from satory.auth import verify_access_token


def _settings(**overrides):
    values = {
        "oidc_issuer": "https://identity.example.test/",
        "oidc_audience": "satory-api",
        "oidc_jwks_url": "https://identity.example.test/.well-known/jwks.json",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_authentication_fails_closed_when_oidc_is_not_configured():
    with pytest.raises(HTTPException) as error:
        verify_access_token("token", _settings(oidc_issuer=None))
    assert error.value.status_code == 503


def _verified_claims(kwargs):
    assert kwargs["algorithms"] == ["RS256"]
    assert kwargs["audience"] == "satory-api"
    assert kwargs["issuer"] == "https://identity.example.test/"
    assert kwargs["options"]["require"] == ["exp", "iat", "sub"]
    return {"sub": "oidc|user-123"}


def test_access_token_requires_verified_oidc_claims(monkeypatch):
    class SigningKey:
        key = "test-public-key"

    class JwksClient:
        def get_signing_key_from_jwt(self, token):
            assert token == "signed-token"
            return SigningKey()

    monkeypatch.setattr("satory.auth._jwks_client", lambda url: JwksClient())
    monkeypatch.setattr(
        jwt,
        "decode",
        lambda *args, **kwargs: _verified_claims(kwargs),
    )

    claims = verify_access_token("signed-token", _settings())
    assert claims["sub"] == "oidc|user-123"


def test_invalid_access_token_returns_401(monkeypatch):
    class SigningKey:
        key = "test-public-key"

    class JwksClient:
        def get_signing_key_from_jwt(self, token):
            return SigningKey()

    monkeypatch.setattr("satory.auth._jwks_client", lambda url: JwksClient())

    def reject_token(*args, **kwargs):
        raise jwt.InvalidTokenError("signature mismatch")

    monkeypatch.setattr(jwt, "decode", reject_token)
    with pytest.raises(HTTPException) as error:
        verify_access_token("invalid", _settings())
    assert error.value.status_code == 401

from types import SimpleNamespace
from uuid import UUID

import jwt
import pytest
from fastapi import HTTPException

from satory.auth import AuthenticatedRequest, require_platform_admin, verify_access_token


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


def test_access_token_signature_and_registered_claims_are_verified_cryptographically(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()

    class SigningKey:
        key = public_key

    class JwksClient:
        def get_signing_key_from_jwt(self, token):
            header = jwt.get_unverified_header(token)
            assert header["kid"] == "satory-test-key"
            return SigningKey()

    monkeypatch.setattr("satory.auth._jwks_client", lambda url: JwksClient())
    now = datetime.now(UTC)
    claims = {
        "sub": "oidc|integration-test-user",
        "iss": "https://identity.example.test/",
        "aud": "satory-api",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    token = jwt.encode(
        claims,
        private_key,
        algorithm="RS256",
        headers={"kid": "satory-test-key"},
    )

    verified = verify_access_token(token, _settings())
    assert verified["sub"] == "oidc|integration-test-user"

    wrong_audience = jwt.encode(
        {**claims, "aud": "another-api"},
        private_key,
        algorithm="RS256",
        headers={"kid": "satory-test-key"},
    )
    with pytest.raises(HTTPException) as audience_error:
        verify_access_token(wrong_audience, _settings())
    assert audience_error.value.status_code == 401

    wrong_issuer = jwt.encode(
        {**claims, "iss": "https://attacker.example.test/"},
        private_key,
        algorithm="RS256",
        headers={"kid": "satory-test-key"},
    )
    with pytest.raises(HTTPException) as issuer_error:
        verify_access_token(wrong_issuer, _settings())
    assert issuer_error.value.status_code == 401

    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(
        claims,
        other_key,
        algorithm="RS256",
        headers={"kid": "satory-test-key"},
    )
    with pytest.raises(HTTPException) as signature_error:
        verify_access_token(forged, _settings())
    assert signature_error.value.status_code == 401


def test_platform_admin_requires_explicit_user_allowlist():
    user_id = UUID("a11ce000-0000-4000-8000-000000000001")
    request = AuthenticatedRequest(
        user_id=user_id,
        display_name="Test",
        workspace_id=None,
        workspace_role=None,
        connection=None,
    )
    with pytest.raises(HTTPException) as error:
        require_platform_admin(request, _settings(platform_admin_user_ids=set()))
    assert error.value.status_code == 403


def test_workspace_admin_role_does_not_grant_platform_admin():
    user_id = UUID("a11ce000-0000-4000-8000-000000000002")
    request = AuthenticatedRequest(
        user_id=user_id,
        display_name="Workspace admin",
        workspace_id=UUID("b11ce000-0000-4000-8000-000000000001"),
        workspace_role="admin",
        connection=None,
    )
    settings = _settings(platform_admin_user_ids={UUID("c11ce000-0000-4000-8000-000000000001")})
    with pytest.raises(HTTPException) as error:
        require_platform_admin(request, settings)
    assert error.value.status_code == 403


def test_platform_admin_is_granted_only_to_allowlisted_user():
    user_id = UUID("a11ce000-0000-4000-8000-000000000003")
    request = AuthenticatedRequest(
        user_id=user_id,
        display_name="Platform admin",
        workspace_id=None,
        workspace_role=None,
        connection=None,
    )
    settings = _settings(platform_admin_user_ids={user_id})
    assert require_platform_admin(request, settings) is request

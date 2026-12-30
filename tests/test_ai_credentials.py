import base64
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from satory.ai_credentials import (
    AICredentialInput,
    AICredentialVault,
    CredentialVaultError,
)


def _vault() -> AICredentialVault:
    encoded = base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")
    return AICredentialVault(SecretStr(encoded))


def test_credential_vault_encrypts_and_decrypts_user_key():
    user_id = uuid4()
    vault = _vault()
    encrypted = vault.encrypt(
        "provider-secret-value",
        provider_id="nvidia",
        user_id=user_id,
        workspace_id=None,
    )

    assert encrypted.ciphertext != b"provider-secret-value"
    assert len(encrypted.nonce) == 12
    assert (
        vault.decrypt(
            encrypted.ciphertext,
            encrypted.nonce,
            provider_id="nvidia",
            user_id=user_id,
            workspace_id=None,
        )
        == "provider-secret-value"
    )


def test_credential_vault_binds_ciphertext_to_provider_and_tenant():
    user_id = uuid4()
    other_user_id = uuid4()
    vault = _vault()
    encrypted = vault.encrypt(
        "provider-secret-value",
        provider_id="nvidia",
        user_id=user_id,
        workspace_id=None,
    )

    for kwargs in (
        {"provider_id": "openai", "user_id": user_id, "workspace_id": None},
        {"provider_id": "nvidia", "user_id": other_user_id, "workspace_id": None},
        {"provider_id": "nvidia", "user_id": None, "workspace_id": uuid4()},
    ):
        with pytest.raises(CredentialVaultError, match="authenticated"):
            vault.decrypt(encrypted.ciphertext, encrypted.nonce, **kwargs)


def test_credential_vault_rejects_invalid_master_keys_and_scope():
    for key in ("not-base64!", base64.urlsafe_b64encode(b"short").decode()):
        with pytest.raises(CredentialVaultError):
            AICredentialVault(key)

    with pytest.raises(CredentialVaultError, match="Exactly one"):
        _vault().encrypt(
            "provider-secret-value",
            provider_id="nvidia",
            user_id=None,
            workspace_id=None,
        )


def test_credential_vault_rejects_unknown_key_versions_and_invalid_nonces():
    vault = _vault()
    with pytest.raises(CredentialVaultError, match="unsupported"):
        vault.decrypt(
            b"ciphertext",
            b"short",
            provider_id="nvidia",
            user_id=uuid4(),
            workspace_id=None,
            key_version=2,
        )


def test_credential_input_redacts_key_and_rejects_whitespace():
    payload = AICredentialInput(
        provider_id="nvidia",
        api_key="secret-provider-key",
    )
    assert "secret-provider-key" not in repr(payload)
    with pytest.raises(ValidationError):
        AICredentialInput(provider_id="nvidia", api_key=" secret-provider-key ")
    with pytest.raises(ValidationError):
        AICredentialInput(provider_id="unknown/provider", api_key="secret-provider-key")


def test_api_credential_validation_never_echoes_submitted_key(monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import satory.main as main

    main.app.dependency_overrides[main.get_request_context] = lambda: SimpleNamespace()
    try:
        response = TestClient(main.app).put(
            "/api/v1/ai/credentials",
            json={"provider_id": "nvidia", "api_key": " secret-provider-key "},
        )
    finally:
        main.app.dependency_overrides.pop(main.get_request_context, None)

    assert response.status_code == 422
    assert "secret-provider-key" not in response.text
    assert "[REDACTED]" in response.text


def test_credential_resolver_prefers_personal_key_over_workspace_key():
    from satory.ai_credentials import resolve_ai_credential

    user_id = uuid4()
    workspace_id = uuid4()
    vault = _vault()
    encrypted_user = vault.encrypt(
        "personal-provider-key",
        provider_id="nvidia",
        user_id=user_id,
        workspace_id=None,
    )
    encrypted_workspace = vault.encrypt(
        "shared-provider-key",
        provider_id="nvidia",
        user_id=None,
        workspace_id=workspace_id,
    )

    class Result:
        def __init__(self, row):
            self.row = row

        def mappings(self):
            return self

        def first(self):
            return self.row

    class Connection:
        def execute(self, _statement, params):
            if params["user_id"] == user_id:
                return Result(
                    {
                        "ciphertext": encrypted_user.ciphertext,
                        "nonce": encrypted_user.nonce,
                        "key_version": encrypted_user.key_version,
                    }
                )
            if params["workspace_id"] == workspace_id:
                return Result(
                    {
                        "ciphertext": encrypted_workspace.ciphertext,
                        "nonce": encrypted_workspace.nonce,
                        "key_version": encrypted_workspace.key_version,
                    }
                )
            return Result(None)

    resolved = resolve_ai_credential(
        Connection(),
        vault,
        provider_id="nvidia",
        user_id=user_id,
        workspace_id=workspace_id,
    )

    assert resolved is not None
    assert resolved.scope == "user"
    assert resolved.secret.get_secret_value() == "personal-provider-key"


def test_credential_resolver_uses_workspace_key_when_personal_key_is_absent():
    from satory.ai_credentials import resolve_ai_credential

    user_id = uuid4()
    workspace_id = uuid4()
    vault = _vault()
    encrypted = vault.encrypt(
        "shared-provider-key",
        provider_id="nvidia",
        user_id=None,
        workspace_id=workspace_id,
    )

    class Result:
        def __init__(self, row):
            self.row = row

        def mappings(self):
            return self

        def first(self):
            return self.row

    class Connection:
        def execute(self, _statement, params):
            if params["workspace_id"] == workspace_id:
                return Result(
                    {
                        "ciphertext": encrypted.ciphertext,
                        "nonce": encrypted.nonce,
                        "key_version": encrypted.key_version,
                    }
                )
            return Result(None)

    resolved = resolve_ai_credential(
        Connection(),
        vault,
        provider_id="nvidia",
        user_id=user_id,
        workspace_id=workspace_id,
    )

    assert resolved is not None
    assert resolved.scope == "workspace"
    assert resolved.secret.get_secret_value() == "shared-provider-key"

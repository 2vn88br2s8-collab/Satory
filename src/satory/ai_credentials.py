import base64
import binascii
import secrets
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class CredentialVaultError(ValueError):
    """A safe, user-facing credential vault configuration or payload error."""


@dataclass(frozen=True, slots=True)
class EncryptedCredential:
    ciphertext: bytes
    nonce: bytes
    key_version: int = 1


class AICredentialVault:
    """Encrypt provider credentials with AES-256-GCM and tenant-bound AAD."""

    KEY_VERSION = 1

    def __init__(self, encoded_key: SecretStr | str | None) -> None:
        if encoded_key is None:
            raise CredentialVaultError("AI credential encryption is not configured")
        value = (
            encoded_key.get_secret_value()
            if isinstance(encoded_key, SecretStr)
            else encoded_key
        )
        try:
            key = base64.b64decode(
                value + "=" * (-len(value) % 4),
                altchars=b"-_",
                validate=True,
            )
        except (ValueError, binascii.Error) as exc:
            raise CredentialVaultError(
                "AI credential encryption key must be URL-safe base64"
            ) from exc
        if len(key) != 32:
            raise CredentialVaultError(
                "AI credential encryption key must decode to exactly 32 bytes"
            )
        self._cipher = AESGCM(key)

    @staticmethod
    def _aad(
        *,
        provider_id: str,
        user_id: UUID | None,
        workspace_id: UUID | None,
        key_version: int,
    ) -> bytes:
        if (user_id is None) == (workspace_id is None):
            raise CredentialVaultError("Exactly one credential owner scope is required")
        scope = f"user:{user_id}" if user_id else f"workspace:{workspace_id}"
        return f"satory-ai-credential:v{key_version}:{scope}:{provider_id}".encode()

    def encrypt(
        self,
        plaintext: str,
        *,
        provider_id: str,
        user_id: UUID | None,
        workspace_id: UUID | None,
    ) -> EncryptedCredential:
        if not plaintext or len(plaintext) > 4096:
            raise CredentialVaultError("Provider API key length is invalid")
        nonce = secrets.token_bytes(12)
        aad = self._aad(
            provider_id=provider_id,
            user_id=user_id,
            workspace_id=workspace_id,
            key_version=self.KEY_VERSION,
        )
        return EncryptedCredential(
            ciphertext=self._cipher.encrypt(nonce, plaintext.encode(), aad),
            nonce=nonce,
        )

    def decrypt(
        self,
        ciphertext: bytes,
        nonce: bytes,
        *,
        provider_id: str,
        user_id: UUID | None,
        workspace_id: UUID | None,
        key_version: int = KEY_VERSION,
    ) -> str:
        if key_version != self.KEY_VERSION or len(nonce) != 12:
            raise CredentialVaultError("Stored AI credential format is unsupported")
        aad = self._aad(
            provider_id=provider_id,
            user_id=user_id,
            workspace_id=workspace_id,
            key_version=key_version,
        )
        try:
            return self._cipher.decrypt(nonce, ciphertext, aad).decode()
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            raise CredentialVaultError(
                "Stored AI credential could not be authenticated"
            ) from exc


class AICredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    api_key: SecretStr = Field(min_length=8, max_length=4096)

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if secret != secret.strip() or any(ord(char) < 32 for char in secret):
            raise ValueError("API key must not contain surrounding or control whitespace")
        return value


@dataclass(frozen=True, slots=True)
class ResolvedAICredential:
    """A decrypted credential held only for the lifetime of one server request."""

    secret: SecretStr
    scope: str


def resolve_ai_credential(
    connection,
    vault: AICredentialVault,
    *,
    provider_id: str,
    user_id: UUID,
    workspace_id: UUID | None,
) -> ResolvedAICredential | None:
    """Resolve the caller's personal key, then an authorized workspace key.

    The caller's transaction-local PostgreSQL RLS context is mandatory. The
    function never falls back to an operator key; the router owns that policy.
    """
    from sqlalchemy import text

    candidates = []
    if workspace_id is not None:
        candidates.append(
            (
                "workspace",
                {"user_id": None, "workspace_id": workspace_id},
            )
        )
    candidates.append(
        (
            "user",
            {"user_id": user_id, "workspace_id": None},
        )
    )

    # Personal credentials take precedence over shared workspace credentials.
    candidates.reverse()
    for scope, owner in candidates:
        row = connection.execute(
            text(
                """
                SELECT ciphertext, nonce, key_version
                FROM osint.ai_provider_credentials
                WHERE provider_id = :provider_id
                  AND user_id IS NOT DISTINCT FROM :user_id
                  AND workspace_id IS NOT DISTINCT FROM :workspace_id
                """
            ),
            {"provider_id": provider_id, **owner},
        ).mappings().first()
        if row is None:
            continue
        plaintext = vault.decrypt(
            bytes(row["ciphertext"]),
            bytes(row["nonce"]),
            provider_id=provider_id,
            user_id=owner["user_id"],
            workspace_id=owner["workspace_id"],
            key_version=row["key_version"],
        )
        return ResolvedAICredential(secret=SecretStr(plaintext), scope=scope)
    return None

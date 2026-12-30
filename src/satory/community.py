"""Anonymous community input contracts and short-lived session tokens."""

import base64
import hashlib
import hmac
import secrets
import time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class CommunityInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ThreadCreate(CommunityInput):
    title: str = Field(min_length=1, max_length=180)
    body: str = Field(min_length=1, max_length=8000)

    @field_validator("title", "body")
    @classmethod
    def reject_blank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class CommentCreate(CommunityInput):
    parent_post_id: UUID
    body: str = Field(min_length=1, max_length=8000)

    @field_validator("body")
    @classmethod
    def reject_blank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class CommunityReportCreate(CommunityInput):
    reason: Literal["spam", "harassment", "illegal", "privacy", "other"]
    details: str | None = Field(default=None, max_length=1000)


class FeedbackCreate(CommunityInput):
    category: Literal["bug", "idea", "general"]
    message: str = Field(min_length=1, max_length=8000)
    page_path: str | None = Field(default=None, max_length=500)

    @field_validator("message")
    @classmethod
    def reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class PostModerationAction(CommunityInput):
    action: Literal["approve", "hide", "remove"]
    reason: str | None = Field(default=None, max_length=1000)


class ReportQueueAction(CommunityInput):
    action: Literal["mark_reviewing", "resolve", "dismiss"]
    reason: str | None = Field(default=None, max_length=1000)


class FeedbackQueueAction(CommunityInput):
    action: Literal["mark_reviewing", "resolve", "close"]
    reason: str | None = Field(default=None, max_length=1000)


class AnonymousSessionError(ValueError):
    """The anonymous session token is invalid or expired."""


class AnonymousSessionTokens:
    """Stateless, signed, expiring anonymous identity tokens."""

    def __init__(self, secret: SecretStr, *, ttl_seconds: int = 30 * 86400) -> None:
        key = secret.get_secret_value().encode("utf-8")
        if len(key) < 32 or ttl_seconds < 300:
            raise ValueError("anonymous session signing configuration is invalid")
        self._key = key
        self.ttl_seconds = ttl_seconds

    def issue(self, *, now: int | None = None) -> str:
        issued = int(time.time()) if now is None else now
        nonce = secrets.token_urlsafe(32)
        payload = f"{issued + self.ttl_seconds}.{nonce}"
        signature = hmac.new(self._key, payload.encode("ascii"), hashlib.sha256).digest()
        encoded = base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")
        return f"{payload}.{encoded}"

    def identity_digest(self, token: str, *, now: int | None = None) -> bytes:
        try:
            expires_text, nonce, signature_text = token.split(".", 2)
            expires = int(expires_text)
            payload = f"{expires_text}.{nonce}"
            supplied = base64.urlsafe_b64decode(signature_text + "=" * (-len(signature_text) % 4))
            expected = hmac.new(self._key, payload.encode("ascii"), hashlib.sha256).digest()
        except (ValueError, TypeError, UnicodeEncodeError):
            raise AnonymousSessionError("invalid anonymous session") from None
        current = int(time.time()) if now is None else now
        if expires <= current or expires > current + self.ttl_seconds + 60:
            raise AnonymousSessionError("invalid anonymous session")
        if not hmac.compare_digest(supplied, expected):
            raise AnonymousSessionError("invalid anonymous session")
        return hashlib.sha256(token.encode("ascii")).digest()

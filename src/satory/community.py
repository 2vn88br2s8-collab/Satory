"""Validated input contracts for Satory's anonymous community features."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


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

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

FetchStatus = Literal["succeeded", "not_modified"]


@dataclass(frozen=True, slots=True)
class FeedItem:
    external_id: str
    canonical_url: str | None
    title: str | None
    summary: str | None
    published_at: datetime | None
    language: str | None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FetchResult:
    status: FetchStatus
    http_status: int
    fetched_at: datetime
    items: tuple[FeedItem, ...]
    raw_payload: bytes | None
    etag: str | None
    last_modified: str | None
    media_type: str | None

class SourceFetchError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable

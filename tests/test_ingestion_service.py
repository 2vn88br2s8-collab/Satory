import asyncio
from dataclasses import dataclass
from uuid import UUID

import httpx

from satory.ingestion.repository import SourceEndpoint
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.service import RSSIngestionService


@dataclass
class FakeRepository:
    endpoint: SourceEndpoint
    failed: bool = False
    not_modified: bool = False
    saved_uri: str | None = None

    def get_enabled_endpoint(self, endpoint_id: UUID) -> SourceEndpoint:
        return self.endpoint

    def start_fetch_run(self, endpoint: SourceEndpoint) -> UUID:
        return UUID("00000000-0000-4000-8000-000000000099")

    def finish_not_modified(self, endpoint, fetch_run_id, result) -> None:
        self.not_modified = True

    def persist_success(self, endpoint, fetch_run_id, result, storage_uri) -> int:
        self.saved_uri = storage_uri
        return 1

    def fail_fetch_run(self, fetch_run_id, *, error_code, error_detail, http_status=None) -> None:
        self.failed = True


class FakeObjectStore:
    def __init__(self) -> None:
        self.payload: bytes | None = None
        self.key: str | None = None

    def put(self, key: str, payload: bytes) -> str:
        self.key = key
        self.payload = payload
        return f"memory://{key}"


def _endpoint() -> SourceEndpoint:
    return SourceEndpoint(
        endpoint_id=UUID("00000000-0000-4000-8000-000000000001"),
        source_id=UUID("00000000-0000-4000-8000-000000000002"),
        url="https://example.org/feed.xml",
        config={},
        max_retention_days=365,
    )


def test_ingestion_service_stores_raw_feed_and_persists_items() -> None:
    payload = (
        b"<rss><channel><item><guid>one</guid><title>Event</title>"
        b"<link>https://example.org/one</link></item></channel></rss>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=payload,
            headers={"Content-Type": "application/rss+xml"},
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            repository = FakeRepository(_endpoint())
            store = FakeObjectStore()
            service = RSSIngestionService(repository, RSSAdapter(client), store)
            summary = await service.fetch_endpoint(repository.endpoint.endpoint_id)
            return summary, repository, store

    summary, repository, store = asyncio.run(run())
    assert summary.status == "succeeded"
    assert summary.items_seen == 1
    assert summary.items_saved == 1
    assert repository.saved_uri == f"memory://{store.key}"
    assert store.payload == payload
    assert store.key is not None
    assert store.key.startswith(str(repository.endpoint.source_id))


def test_ingestion_service_marks_not_modified_fetch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(304, request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            repository = FakeRepository(_endpoint())
            store = FakeObjectStore()
            service = RSSIngestionService(repository, RSSAdapter(client), store)
            summary = await service.fetch_endpoint(repository.endpoint.endpoint_id)
            return summary, repository, store

    summary, repository, store = asyncio.run(run())
    assert summary.status == "not_modified"
    assert repository.not_modified is True
    assert store.payload is None



def test_source_endpoint_full_text_policy_defaults_to_disabled() -> None:
    endpoint = _endpoint()

    assert endpoint.policy_version_id is None
    assert endpoint.allow_full_text_storage is False
    assert endpoint.allowed_content_hosts == ()
    assert endpoint.robots_policy == "not_applicable"

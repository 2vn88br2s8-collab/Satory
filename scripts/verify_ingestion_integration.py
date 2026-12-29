import asyncio
import hashlib
from pathlib import Path
import tempfile
from uuid import UUID

import httpx
from sqlalchemy import text

from satory.db import get_ingestion_engine
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.service import RSSIngestionService
from satory.ingestion.storage import FileObjectStore

SOURCE_ID = UUID("00000000-0000-4000-8000-000000000100")
ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000101")

FEED_XML = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Satory CI feed</title>
    <language>en</language>
    <item>
      <guid>satory-ci-item-1</guid>
      <title>Integration test event</title>
      <link>https://ci.invalid/events/1</link>
      <pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>
      <description>Persistent ingestion integration test.</description>
    </item>
  </channel>
</rss>
"""


async def run_check() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                content=FEED_XML,
                headers={
                    "Content-Type": "application/rss+xml",
                    "ETag": '"satory-ci-etag"',
                    "Last-Modified": "Tue, 29 Dec 2026 10:00:00 GMT",
                },
                request=request,
            )
        if request.headers.get("If-None-Match") != '"satory-ci-etag"':
            raise AssertionError("Worker did not send the stored ETag")
        return httpx.Response(
            304,
            headers={"ETag": '"satory-ci-etag"'},
            request=request,
        )

    engine = get_ingestion_engine()
    repository = PostgresIngestionRepository(engine)
    with tempfile.TemporaryDirectory(prefix="satory-ingestion-ci-") as temp_root:
        object_store = FileObjectStore(Path(temp_root))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            service = RSSIngestionService(repository, RSSAdapter(client), object_store)
            first = await service.fetch_endpoint(ENDPOINT_ID)
            second = await service.fetch_endpoint(ENDPOINT_ID)

        assert first.status == "succeeded"
        assert first.items_seen == 1
        assert first.items_saved == 1
        assert first.raw_storage_uri is not None
        assert second.status == "not_modified"
        assert second.items_seen == 0
        assert calls == 2

        with engine.connect() as connection:
            counts = connection.execute(
                text(
                    """
                    SELECT
                        (
                            SELECT count(*)
                            FROM osint.fetch_runs
                            WHERE source_id = :source_id
                        ) AS fetch_runs,
                        (
                            SELECT count(*)
                            FROM osint.raw_objects
                            WHERE source_id = :source_id
                        ) AS raw_objects,
                        (
                            SELECT count(*)
                            FROM osint.documents
                            WHERE source_id = :source_id
                        ) AS documents,
                        (
                            SELECT count(*)
                            FROM osint.document_versions AS dv
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                        ) AS document_versions,
                        (
                            SELECT count(*)
                            FROM osint.processing_jobs AS pj
                            JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                              AND pj.job_type = 'extract_document'
                        ) AS extraction_jobs
                    """
                ),
                {"source_id": SOURCE_ID},
            ).mappings().one()
            endpoint_config = connection.execute(
                text("SELECT config FROM osint.source_endpoints WHERE id = :endpoint_id"),
                {"endpoint_id": ENDPOINT_ID},
            ).scalar_one()

        expected = {
            "fetch_runs": 2,
            "raw_objects": 1,
            "documents": 1,
            "document_versions": 1,
            "extraction_jobs": 1,
        }
        actual = {key: counts[key] for key in expected}
        if actual != expected:
            raise AssertionError(f"Unexpected ingestion persistence counts: {actual}")
        if endpoint_config.get("etag") != '"satory-ci-etag"':
            raise AssertionError("ETag validator was not persisted")
        if not first.raw_storage_uri.startswith("file://"):
            raise AssertionError("Raw feed object was not stored in the file object store")

        digest = hashlib.sha256(FEED_XML).hexdigest()
        print(f"RSS ingestion integration passed: {actual}; raw sha256={digest}")
    engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_check())

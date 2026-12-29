import asyncio
import hashlib
from dataclasses import replace
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import text

from satory.db import get_ingestion_engine
from satory.ingestion.extraction import DocumentExtractionService
from satory.ingestion.jobs import ProcessingJobQueue
from satory.ingestion.models import FeedItem, FetchResult
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.scheduler import SourceScheduler
from satory.ingestion.rss import RSSAdapter
from satory.ingestion.service import RSSIngestionService
from satory.ingestion.storage import FileObjectStore

SOURCE_ID = UUID("00000000-0000-4000-8000-000000000100")
ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000101")
APPROVED_SOURCE_ID = UUID("00000000-0000-4000-8000-000000000120")
APPROVED_ENDPOINT_ID = UUID("00000000-0000-4000-8000-000000000121")
STALE_POLICY_VERSION_ID = UUID("00000000-0000-4000-8000-000000000122")
APPROVED_POLICY_VERSION_ID = UUID("00000000-0000-4000-8000-000000000123")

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
    reviewed_endpoint = repository.get_enabled_endpoint(ENDPOINT_ID)
    if reviewed_endpoint.policy_version_id is None:
        raise AssertionError("Current reviewed policy version was not exposed")
    if reviewed_endpoint.allow_full_text_storage:
        raise AssertionError("Full-text retrieval must remain disabled by default")
    if reviewed_endpoint.allowed_content_hosts:
        raise AssertionError("Disabled full-text policy must not expose approved hosts")
    if reviewed_endpoint.robots_policy != "not_applicable":
        raise AssertionError("Reviewed robots policy was not exposed")

    with tempfile.TemporaryDirectory(prefix="satory-ingestion-ci-") as temp_root:
        object_store = FileObjectStore(Path(temp_root))
        scheduler = SourceScheduler(engine)
        if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 1:
            raise AssertionError("Due reviewed source endpoint was not scheduled")
        if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 0:
            raise AssertionError("Scheduler enqueued a duplicate job in the same interval")

        queue = ProcessingJobQueue(engine)
        worker_id = "satory-ci-worker"
        fetch_job = queue.claim_one(worker_id, job_types=("fetch_source",))
        if fetch_job is None or fetch_job.object_id != ENDPOINT_ID:
            raise AssertionError(f"Unexpected scheduled fetch job: {fetch_job}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            service = RSSIngestionService(repository, RSSAdapter(client), object_store)
            first = await service.fetch_endpoint(fetch_job.object_id)
            if not queue.complete(fetch_job.id, worker_id):
                raise AssertionError("Fetch worker could not complete the scheduled job")
            if scheduler.enqueue_due_endpoints(source_ids=(SOURCE_ID,)) != 0:
                raise AssertionError("Recently fetched source was scheduled too early")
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
                        ) AS extraction_jobs,
                        (
                            SELECT count(*)
                            FROM osint.processing_jobs AS pj
                            JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                            JOIN osint.documents AS d ON d.id = dv.document_id
                            WHERE d.source_id = :source_id
                              AND pj.job_type = 'fetch_article'
                        ) AS article_fetch_jobs
                    """
                ),
                {"source_id": SOURCE_ID},
            ).mappings().one()
            endpoint_config = connection.execute(
                text("SELECT config FROM osint.source_endpoints WHERE id = :endpoint_id"),
                {"endpoint_id": ENDPOINT_ID},
            ).scalar_one()
            retention = connection.execute(
                text(
                    """
                    SELECT fetched_at, retention_until
                    FROM osint.raw_objects
                    WHERE source_id = :source_id
                    """
                ),
                {"source_id": SOURCE_ID},
            ).mappings().one()

        expected = {
            "fetch_runs": 2,
            "raw_objects": 1,
            "documents": 1,
            "document_versions": 1,
            "extraction_jobs": 1,
            "article_fetch_jobs": 0,
        }
        actual = {key: counts[key] for key in expected}
        if actual != expected:
            raise AssertionError(f"Unexpected ingestion persistence counts: {actual}")
        if endpoint_config.get("etag") != '"satory-ci-etag"':
            raise AssertionError("ETag validator was not persisted")
        if retention["retention_until"] is None:
            raise AssertionError("Source retention policy was not applied to the raw object")
        if retention["retention_until"] <= retention["fetched_at"]:
            raise AssertionError("Raw object retention deadline is invalid")
        if not first.raw_storage_uri.startswith("file://"):
            raise AssertionError("Raw feed object was not stored in the file object store")

        queue = ProcessingJobQueue(engine)
        worker_id = "satory-ci-worker"
        job = queue.claim_one(worker_id)
        if job is None or job.job_type != "extract_document" or job.attempts != 1:
            raise AssertionError(f"Unexpected first queue claim: {job}")
        retry_status = queue.fail(
            job.id,
            worker_id,
            "simulated transient error",
            retry_delay_seconds=0,
        )
        if retry_status != "queued":
            raise AssertionError("Transient job failure was not returned to the queue")

        retry = queue.claim_one(worker_id)
        if retry is None or retry.id != job.id or retry.attempts != 2:
            raise AssertionError(f"Unexpected retry claim: {retry}")

        if not queue.renew_lease(retry.id, worker_id):
            raise AssertionError("Worker could not renew its job lease")

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE osint.processing_jobs
                    SET started_at = now() - interval '10 minutes'
                    WHERE id = :job_id
                    """
                ),
                {"job_id": retry.id},
            )
        if queue.recover_expired(lease_seconds=60) != 1:
            raise AssertionError("Expired worker lease was not recovered")

        final_claim = queue.claim_one(worker_id)
        if final_claim is None or final_claim.attempts != 3:
            raise AssertionError(f"Unexpected post-recovery claim: {final_claim}")
        extraction = DocumentExtractionService(engine)
        chunk_count = extraction.process_version(final_claim.object_id)
        if chunk_count < 1:
            raise AssertionError("Feed title/summary was not converted into a searchable chunk")
        if not queue.complete(final_claim.id, worker_id):
            raise AssertionError("Worker could not complete its claimed job")

        with engine.connect() as connection:
            final_job_status = connection.execute(
                text("SELECT status FROM osint.processing_jobs WHERE id = :job_id"),
                {"job_id": job.id},
            ).scalar_one()
            extraction_status = connection.execute(
                text(
                    """
                    SELECT extraction_status
                    FROM osint.document_versions
                    WHERE id = :version_id
                    """
                ),
                {"version_id": final_claim.object_id},
            ).scalar_one()
            stored_chunks = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.document_chunks
                    WHERE document_version_id = :version_id
                    """
                ),
                {"version_id": final_claim.object_id},
            ).scalar_one()
        if final_job_status != "succeeded":
            raise AssertionError(f"Expected succeeded job, got {final_job_status}")
        if extraction_status != "succeeded" or stored_chunks < 1:
            raise AssertionError(
                f"Document extraction failed: status={extraction_status}, chunks={stored_chunks}"
            )

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO osint.processing_jobs (
                        job_type, object_type, object_id, max_attempts, idempotency_key
                    )
                    VALUES (
                        'ci_dead_letter_test',
                        'test',
                        '00000000-0000-4000-8000-000000000199',
                        1,
                        'satory-ci-dead-letter-test'
                    )
                    """
                )
            )
        dead_letter_job = queue.claim_one(worker_id)
        if dead_letter_job is None or dead_letter_job.job_type != "ci_dead_letter_test":
            raise AssertionError(f"Unexpected dead-letter test claim: {dead_letter_job}")
        if queue.fail(dead_letter_job.id, worker_id, "terminal test error") != "dead_letter":
            raise AssertionError("Exhausted job was not moved to dead_letter")

        approved_endpoint = repository.get_enabled_endpoint(APPROVED_ENDPOINT_ID)
        if not approved_endpoint.allow_full_text_storage:
            raise AssertionError("CI-approved article policy was not exposed")
        if approved_endpoint.policy_version_id != APPROVED_POLICY_VERSION_ID:
            raise AssertionError("Unexpected current article policy version")
        if approved_endpoint.allowed_content_hosts != ("article.ci.invalid",):
            raise AssertionError("CI article host allowlist was not exposed")
        article_item = FeedItem(
            external_id="satory-ci-article-2",
            canonical_url="https://article.ci.invalid/events/2",
            title="Approved article",
            summary="Feed summary before full-text retrieval.",
            published_at=None,
            language="en",
        )
        unapproved_article_item = FeedItem(
            external_id="satory-ci-article-unapproved",
            canonical_url="https://outside.invalid/events/3",
            title="Unapproved host article",
            summary="This URL must not receive an article-fetch job.",
            published_at=None,
            language="en",
        )
        article_result = FetchResult(
            status="succeeded",
            http_status=200,
            fetched_at=datetime.now(UTC),
            items=(article_item, unapproved_article_item),
            raw_payload=b"<rss><channel><title>CI approved article</title></channel></rss>",
            etag=None,
            last_modified=None,
            media_type="application/rss+xml",
        )
        article_fetch_run_id = repository.start_fetch_run(approved_endpoint)
        repository.persist_success(
            approved_endpoint,
            article_fetch_run_id,
            article_result,
            "file://ci-approved-article-fixture",
        )

        with engine.connect() as connection:
            article_row = connection.execute(
                text(
                    """
                    SELECT dv.id, dv.metadata->>'source_policy_version_id' AS policy_version_id
                    FROM osint.document_versions AS dv
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": article_item.canonical_url,
                },
            ).mappings().one()
            article_jobs = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.processing_jobs
                    WHERE job_type = 'fetch_article'
                      AND object_id = :version_id
                    """
                ),
                {"version_id": article_row["id"]},
            ).scalar_one()
        if article_jobs != 1:
            raise AssertionError("Approved exact-host article was not queued exactly once")
        with engine.connect() as connection:
            unapproved_jobs = connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM osint.processing_jobs AS pj
                    JOIN osint.document_versions AS dv ON dv.id = pj.object_id
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE pj.job_type = 'fetch_article'
                      AND d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": unapproved_article_item.canonical_url,
                },
            ).scalar_one()
        if unapproved_jobs != 0:
            raise AssertionError("An unapproved article host was queued")
        if article_row["policy_version_id"] != str(approved_endpoint.policy_version_id):
            raise AssertionError("Document version did not retain its source policy version")

        context = repository.get_article_fetch_context(article_row["id"])
        if (
            context.canonical_url != article_item.canonical_url
            or context.allowed_content_hosts != ("ci.invalid",)
        ):
            raise AssertionError("Article fetch context did not match the approved policy")

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE osint.source_policy_versions
                    SET valid_to = now()
                    WHERE id = :old_policy_id
                    """
                ),
                {"old_policy_id": approved_endpoint.policy_version_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO osint.source_policy_versions (
                        source_id, terms_url, retention_policy, redistribution_policy,
                        robots_policy, reviewed_at, valid_from
                    )
                    VALUES (
                        :source_id, 'https://ci.invalid/terms',
                        '{"allow_raw_feed_storage": true, "allow_full_text_storage": false}'::jsonb,
                        '{"link_to_source": true}'::jsonb,
                        'not_applicable', now(), now()
                    )
                    """
                ),
                {"source_id": SOURCE_ID},
            )
        try:
            repository.get_article_fetch_context(article_row["id"])
        except PermissionError:
            pass
        else:
            raise AssertionError("A superseded source policy was allowed to fetch an article")

        stale_endpoint = replace(
            approved_endpoint,
            policy_version_id=STALE_POLICY_VERSION_ID,
        )
        stale_item = FeedItem(
            external_id="satory-ci-stale-policy-article",
            canonical_url="https://article.ci.invalid/events/stale",
            title="Stale policy article",
            summary="This queued job references an expired policy version.",
            published_at=None,
            language="en",
        )
        stale_result = FetchResult(
            status="succeeded",
            http_status=200,
            fetched_at=datetime.now(UTC),
            items=(stale_item,),
            raw_payload=b"<rss><channel><title>CI stale policy fixture</title></channel></rss>",
            etag=None,
            last_modified=None,
            media_type="application/rss+xml",
        )
        stale_run_id = repository.start_fetch_run(stale_endpoint)
        repository.persist_success(
            stale_endpoint,
            stale_run_id,
            stale_result,
            "file://ci-stale-policy-fixture",
        )
        with engine.connect() as connection:
            stale_version_id = connection.execute(
                text(
                    """
                    SELECT dv.id
                    FROM osint.document_versions AS dv
                    JOIN osint.documents AS d ON d.id = dv.document_id
                    WHERE d.source_id = :source_id
                      AND d.canonical_url = :canonical_url
                    """
                ),
                {
                    "source_id": APPROVED_SOURCE_ID,
                    "canonical_url": stale_item.canonical_url,
                },
            ).scalar_one()
        try:
            repository.get_article_fetch_context(stale_version_id)
        except PermissionError:
            pass
        else:
            raise AssertionError("A superseded source policy was allowed to fetch an article")

        digest = hashlib.sha256(FEED_XML).hexdigest()
        print(f"RSS ingestion integration passed: {actual}; raw sha256={digest}")
    engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_check())

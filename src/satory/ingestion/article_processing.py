import hashlib
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import text

from satory.ingestion.article_fetcher import (
    ContentFetchPolicy,
    PolicyAwareArticleFetcher,
)
from satory.ingestion.content_policy import is_approved_content_url, normalize_content_hosts
from satory.ingestion.repository import PostgresIngestionRepository
from satory.ingestion.storage import ObjectStore

logger = logging.getLogger("satory.article_processing")


class ArticleFetchService:
    """Fetch and persist article content only while its reviewed policy remains current."""

    def __init__(
        self,
        repository: PostgresIngestionRepository,
        object_store: ObjectStore,
        fetcher: PolicyAwareArticleFetcher | None = None,
    ) -> None:
        self._repository = repository
        self._object_store = object_store
        self._fetcher = fetcher or PolicyAwareArticleFetcher()

    async def process_version(self, document_version_id: UUID) -> bool:
        context = self._repository.get_article_fetch_context(document_version_id)
        policy = ContentFetchPolicy(
            allow_full_text_storage=True,
            allowed_content_hosts=context.allowed_content_hosts,
            robots_policy=context.robots_policy,
        )
        article = await self._fetcher.fetch(context.canonical_url, policy)

        # A policy can be withdrawn while the network request is in progress.
        current = self._repository.get_article_fetch_context(document_version_id)
        if current.policy_version_id != context.policy_version_id:
            raise PermissionError("Article policy changed while the fetch was in progress")
        if not is_approved_content_url(article.canonical_url, current.allowed_content_hosts):
            raise PermissionError("Final article URL is no longer on the approved host list")

        raw_hash = hashlib.sha256(article.raw_html).digest()
        storage_key = (
            f"articles/{context.source_id}/"
            f"{document_version_id}/{raw_hash.hex()}.html"
        )
        fetched_at = datetime.fromisoformat(article.fetched_at)
        retention_until = fetched_at + timedelta(days=context.max_retention_days)
        parsed_final_url = urlsplit(article.canonical_url)
        if not parsed_final_url.hostname:
            raise PermissionError("Final article URL has no valid hostname")
        final_host = normalize_content_hosts([parsed_final_url.hostname])[0]
        storage_write_started = False

        try:
            # Serialize duplicate processing for this document version. The policy
            # rows remain locked until the object and provenance records commit.
            with self._repository._engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        SELECT pg_advisory_xact_lock(
                            hashtextextended(CAST(:document_version_id AS text), 0)
                        )
                        """
                    ),
                    {"document_version_id": document_version_id},
                )
                already_saved = connection.execute(
                    text(
                        """
                        SELECT 1
                        FROM osint.article_fetch_results
                        WHERE document_version_id = :document_version_id
                          AND content_sha256 = :content_sha256
                        """
                    ),
                    {
                        "document_version_id": document_version_id,
                        "content_sha256": raw_hash,
                    },
                ).first()
                if already_saved:
                    return False

                policy_is_current = connection.execute(
                    text(
                        """
                        SELECT 1
                        FROM osint.source_policy_versions AS spv
                        JOIN osint.document_versions AS dv
                          ON dv.metadata->>'source_policy_version_id' = spv.id::text
                        JOIN osint.documents AS d ON d.id = dv.document_id
                        JOIN osint.sources AS s ON s.id = d.source_id
                        WHERE dv.id = :document_version_id
                          AND spv.id = :policy_version_id
                          AND spv.reviewed_at IS NOT NULL
                          AND spv.recorded_to IS NULL
                          AND spv.valid_from <= now()
                          AND (spv.valid_to IS NULL OR spv.valid_to > now())
                          AND spv.robots_policy = 'allow'
                          AND spv.retention_policy->>'allow_full_text_storage' = 'true'
                          AND COALESCE(
                              spv.retention_policy->'allowed_content_hosts',
                              '[]'::jsonb
                          ) ? :content_host
                          AND d.status = 'active'
                          AND s.status = 'active'
                        FOR SHARE OF spv, d, s
                        """
                    ),
                    {
                        "document_version_id": document_version_id,
                        "policy_version_id": context.policy_version_id,
                        "content_host": final_host,
                    },
                ).first()
                if policy_is_current is None:
                    raise PermissionError("Article policy was withdrawn before persistence")

                storage_write_started = True
                storage_uri = self._object_store.put(storage_key, article.raw_html)
                raw_object_id = connection.execute(
                    text(
                        """
                        INSERT INTO osint.raw_objects (
                            source_id, external_id, canonical_url, storage_uri,
                            media_type, byte_size, sha256, fetched_at, retention_until,
                            metadata
                        )
                        VALUES (
                            :source_id, :external_id, :canonical_url, :storage_uri,
                            :media_type, :byte_size, :sha256, :fetched_at, :retention_until,
                            CAST(:metadata AS jsonb)
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "source_id": context.source_id,
                        "external_id": f"article:{document_version_id}:{raw_hash.hex()}",
                        "canonical_url": article.canonical_url,
                        "storage_uri": storage_uri,
                        "media_type": article.content_type,
                        "byte_size": len(article.raw_html),
                        "sha256": raw_hash,
                        "fetched_at": fetched_at,
                        "retention_until": retention_until,
                        "metadata": json.dumps(
                            {
                                "document_version_id": str(document_version_id),
                                "policy_version_id": str(context.policy_version_id),
                                "retrieval": "policy_approved_article_fetch",
                            }
                        ),
                    },
                ).scalar_one()

                article_result_id = connection.execute(
                    text(
                        """
                        INSERT INTO osint.article_fetch_results (
                            document_version_id, source_id, raw_object_id,
                            policy_version_id, canonical_url, extracted_text,
                            content_sha256, extraction_method, fetched_at
                        )
                        VALUES (
                            :document_version_id, :source_id, :raw_object_id,
                            :policy_version_id, :canonical_url, :extracted_text,
                            :content_sha256, 'trafilatura', :fetched_at
                        )
                        ON CONFLICT (document_version_id, content_sha256) DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "document_version_id": document_version_id,
                        "source_id": context.source_id,
                        "raw_object_id": raw_object_id,
                        "policy_version_id": context.policy_version_id,
                        "canonical_url": article.canonical_url,
                        "extracted_text": article.text,
                        "content_sha256": raw_hash,
                        "fetched_at": fetched_at,
                    },
                ).scalar_one_or_none()

                if article_result_id is None:
                    raise RuntimeError("Article result conflicted after duplicate lock")

                first_chunk_index = connection.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(chunk_index) + 1, 0)
                        FROM osint.document_chunks
                        WHERE document_version_id = :document_version_id
                        """
                    ),
                    {"document_version_id": document_version_id},
                ).scalar_one()
                for offset, (chunk_text, char_start, char_end) in enumerate(
                    _split_article_text(article.text)
                ):
                    connection.execute(
                        text(
                            """
                            INSERT INTO osint.document_chunks (
                                document_version_id, chunk_index, text_content,
                                char_start, char_end, token_count, content_hash,
                                content_origin, article_fetch_result_id
                            )
                            VALUES (
                                :document_version_id, :chunk_index, :text_content,
                                :char_start, :char_end, :token_count, :content_hash,
                                'article_body', :article_fetch_result_id
                            )
                            """
                        ),
                        {
                            "document_version_id": document_version_id,
                            "chunk_index": first_chunk_index + offset,
                            "text_content": chunk_text,
                            "char_start": char_start,
                            "char_end": char_end,
                            "token_count": len(chunk_text.split()),
                            "content_hash": hashlib.sha256(
                                chunk_text.encode("utf-8")
                            ).digest(),
                            "article_fetch_result_id": article_result_id,
                        },
                    )
            return True
        except BaseException:
            if storage_write_started:
                try:
                    self._object_store.delete(storage_key)
                except Exception:
                    logger.exception(
                        "Failed to clean up uncommitted article object %s", storage_key
                    )
            raise


def _split_article_text(
    value: str, *, max_chunk_chars: int = 2000, overlap_chars: int = 150
) -> Iterator[tuple[str, int, int]]:
    """Split article text into overlapping, source-offset-preserving chunks."""
    start = 0
    while start < len(value):
        end = min(start + max_chunk_chars, len(value))
        if end < len(value):
            boundary = value.rfind(" ", start + max_chunk_chars // 2, end)
            if boundary > start:
                end = boundary
        raw_chunk = value[start:end]
        chunk_text = raw_chunk.strip()
        if chunk_text:
            leading = len(raw_chunk) - len(raw_chunk.lstrip())
            char_start = start + leading
            yield chunk_text, char_start, char_start + len(chunk_text)
        if end >= len(value):
            break
        start = max(end - overlap_chars, start + 1)

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

from satori.ingestion.content_policy import is_approved_content_url
from satori.ingestion.models import FetchResult


@dataclass(frozen=True, slots=True)
class SourceEndpoint:
    endpoint_id: UUID
    source_id: UUID
    url: str
    config: dict[str, Any]
    max_retention_days: int
    access_method: str = "rss"
    format: str = "rss"
    policy_version_id: UUID | None = None
    allow_full_text_storage: bool = False
    allowed_content_hosts: tuple[str, ...] = ()
    robots_policy: str = "not_applicable"


@dataclass(frozen=True, slots=True)
class ArticleFetchContext:
    document_version_id: UUID
    source_id: UUID
    canonical_url: str
    policy_version_id: UUID
    allowed_content_hosts: tuple[str, ...]
    robots_policy: str
    max_retention_days: int


class PostgresIngestionRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_enabled_endpoint(self, endpoint_id: UUID) -> SourceEndpoint:
        query = text(
            """
            SELECT
                se.id, se.source_id, se.endpoint_url, se.access_method, se.format, se.config,
                policy.id AS policy_version_id,
                policy.robots_policy,
                COALESCE(
                    policy.retention_policy->>'allow_full_text_storage' = 'true',
                    false
                ) AS allow_full_text_storage,
                COALESCE(
                    policy.retention_policy->'allowed_content_hosts',
                    '[]'::jsonb
                ) AS allowed_content_hosts,
                COALESCE(
                    NULLIF(policy.retention_policy->>'max_retention_days', '')::integer,
                    365
                ) AS max_retention_days
            FROM osint.source_endpoints AS se
            JOIN osint.sources AS s ON s.id = se.source_id
            JOIN LATERAL (
                SELECT spv.id, spv.retention_policy, spv.robots_policy
                FROM osint.source_policy_versions AS spv
                WHERE spv.source_id = s.id
                  AND spv.reviewed_at IS NOT NULL
                  AND spv.recorded_to IS NULL
                  AND spv.valid_from <= now()
                  AND (spv.valid_to IS NULL OR spv.valid_to > now())
                ORDER BY spv.valid_from DESC, spv.recorded_from DESC
                LIMIT 1
            ) AS policy ON true
            WHERE se.id = :endpoint_id
              AND se.is_enabled = true
              AND s.status = 'active'
              AND se.access_method IN ('rss', 'atom', 'rest')
              AND se.format IN (
                  'rss', 'atom', 'xml', 'geojson',
                  'worldbank_json', 'eurostat_jsonstat', 'ckan_catalog_json',
                  'oecd_sdmx_csv', 'undata_sdmx_csv', 'fred_v2_release_json',
                  'imf_sdmx3_json', 'ilostat_sdmx_csv', 'faostat_csv'
              )
              AND policy.robots_policy IN ('allow', 'not_applicable')
              AND policy.retention_policy->>'allow_raw_feed_storage' = 'true'
            """
        )
        with self._engine.connect() as connection:
            row = connection.execute(query, {"endpoint_id": endpoint_id}).mappings().first()
        if row is None:
            raise LookupError("Enabled reviewed source endpoint was not found")
        return SourceEndpoint(
            endpoint_id=row["id"],
            source_id=row["source_id"],
            url=row["endpoint_url"],
            config=row["config"] or {},
            max_retention_days=row["max_retention_days"],
            access_method=row["access_method"],
            format=row["format"],
            policy_version_id=row["policy_version_id"],
            allow_full_text_storage=row["allow_full_text_storage"],
            allowed_content_hosts=tuple(row["allowed_content_hosts"] or ()),
            robots_policy=row["robots_policy"],
        )

    def get_article_fetch_context(self, document_version_id: UUID) -> ArticleFetchContext:
        """Revalidate the exact policy snapshot before any article network request."""
        query = text(
            """
            SELECT
                dv.id AS document_version_id,
                d.source_id,
                d.canonical_url,
                spv.id AS policy_version_id,
                spv.robots_policy,
                COALESCE(NULLIF(spv.retention_policy->>'max_retention_days', '')::integer, 365)
                    AS max_retention_days,
                COALESCE(
                    spv.retention_policy->'allowed_content_hosts',
                    '[]'::jsonb
                ) AS allowed_content_hosts
            FROM osint.document_versions AS dv
            JOIN osint.documents AS d ON d.id = dv.document_id
            JOIN osint.sources AS s ON s.id = d.source_id
            JOIN osint.source_policy_versions AS spv
              ON spv.source_id = s.id
             AND spv.id::text = dv.metadata->>'source_policy_version_id'
            WHERE dv.id = :document_version_id
              AND d.status = 'active'
              AND s.status = 'active'
              AND spv.reviewed_at IS NOT NULL
              AND spv.recorded_to IS NULL
              AND spv.valid_from <= now()
              AND (spv.valid_to IS NULL OR spv.valid_to > now())
              AND spv.robots_policy = 'allow'
              AND spv.retention_policy->>'allow_full_text_storage' = 'true'
              AND EXISTS (
                  SELECT 1
                  FROM osint.source_endpoints AS se
                  WHERE se.source_id = s.id
                    AND se.is_enabled = true
              )
            """
        )
        with self._engine.connect() as connection:
            row = connection.execute(
                query,
                {"document_version_id": document_version_id},
            ).mappings().first()
        if row is None:
            raise PermissionError("Article-fetch policy is no longer current and approved")

        hosts = tuple(row["allowed_content_hosts"] or ())
        try:
            url_approved = is_approved_content_url(row["canonical_url"] or "", hosts)
        except ValueError:
            url_approved = False
        if not url_approved:
            raise PermissionError("Article URL is outside the current exact-host policy")
        return ArticleFetchContext(
            document_version_id=row["document_version_id"],
            source_id=row["source_id"],
            canonical_url=row["canonical_url"],
            policy_version_id=row["policy_version_id"],
            allowed_content_hosts=hosts,
            robots_policy=row["robots_policy"],
            max_retention_days=row["max_retention_days"],
        )

    def start_fetch_run(self, endpoint: SourceEndpoint) -> UUID:
        query = text(
            """
            INSERT INTO osint.fetch_runs (source_id, endpoint_id, started_at, status)
            VALUES (:source_id, :endpoint_id, now(), 'running')
            RETURNING id
            """
        )
        with self._engine.begin() as connection:
            return connection.execute(
                query,
                {"source_id": endpoint.source_id, "endpoint_id": endpoint.endpoint_id},
            ).scalar_one()

    def finish_fetch_run(
        self,
        fetch_run_id: UUID,
        *,
        items_seen: int,
        items_saved: int,
    ) -> None:
        """Mark a non-feed ingestion run successful with bounded counters."""
        if items_seen < 0 or items_saved < 0 or items_saved > items_seen:
            raise ValueError("Fetch run item counters are invalid")
        with self._engine.begin() as connection:
            result = connection.execute(
                text(
                    """
                    UPDATE osint.fetch_runs
                    SET status = 'succeeded',
                        finished_at = now(),
                        items_seen = :items_seen,
                        items_saved = :items_saved,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE id = :fetch_run_id
                      AND status IN ('running', 'queued')
                    """
                ),
                {
                    "fetch_run_id": fetch_run_id,
                    "items_seen": items_seen,
                    "items_saved": items_saved,
                },
            )
            if result.rowcount != 1:
                raise LookupError("Running fetch run was not found or already finalized")

    def finish_not_modified(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: FetchResult,
    ) -> None:
        with self._engine.begin() as connection:
            self._update_validators(connection, endpoint.endpoint_id, result)
            connection.execute(
                text(
                    """
                    UPDATE osint.fetch_runs
                    SET status = 'succeeded',
                        finished_at = now(),
                        http_status = 304,
                        items_seen = 0,
                        items_saved = 0
                    WHERE id = :fetch_run_id
                    """
                ),
                {"fetch_run_id": fetch_run_id},
            )

    def persist_success(
        self,
        endpoint: SourceEndpoint,
        fetch_run_id: UUID,
        result: FetchResult,
        storage_uri: str,
    ) -> int:
        if result.raw_payload is None:
            raise ValueError("Successful feed response must include its raw payload")

        raw_hash = hashlib.sha256(result.raw_payload).digest()
        http_last_modified = self._parse_http_date(result.last_modified)
        media_type = (result.media_type or "application/xml").split(";", 1)[0][:120]
        saved_count = 0

        with self._engine.begin() as connection:
            raw_object_id = connection.execute(
                text(
                    """
                    INSERT INTO osint.raw_objects (
                        source_id, fetch_run_id, external_id, canonical_url, storage_uri,
                        media_type, byte_size, sha256, etag, http_last_modified,
                        fetched_at, content_language, retention_until, metadata
                    )
                    VALUES (
                        :source_id, :fetch_run_id, :external_id, :canonical_url, :storage_uri,
                        :media_type, :byte_size, :sha256, :etag, :http_last_modified,
                        :fetched_at, :content_language, :retention_until, CAST(:metadata AS jsonb)
                    )
                    RETURNING id
                    """
                ),
                {
                    "source_id": endpoint.source_id,
                    "fetch_run_id": fetch_run_id,
                    "external_id": f"feed-fetch:{fetch_run_id}",
                    "canonical_url": endpoint.url,
                    "storage_uri": storage_uri,
                    "media_type": media_type,
                    "byte_size": len(result.raw_payload),
                    "sha256": raw_hash,
                    "etag": result.etag,
                    "http_last_modified": http_last_modified,
                    "fetched_at": result.fetched_at,
                    "content_language": next(
                        (item.language for item in result.items if item.language), None
                    ),
                    "retention_until": (
                        result.fetched_at + timedelta(days=endpoint.max_retention_days)
                    ),
                    "metadata": json.dumps({"feed_item_count": len(result.items)}),
                },
            ).scalar_one()

            for item in result.items:
                if not item.canonical_url:
                    continue

                document_id = connection.execute(
                    text(
                        """
                        INSERT INTO osint.documents (
                            source_id, canonical_url, document_type, first_seen_at
                        )
                        VALUES (:source_id, :canonical_url, 'article', :captured_at)
                        ON CONFLICT DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "source_id": endpoint.source_id,
                        "canonical_url": item.canonical_url,
                        "captured_at": result.fetched_at,
                    },
                ).scalar_one_or_none()

                if document_id is None:
                    document_id = connection.execute(
                        text(
                            """
                            SELECT id
                            FROM osint.documents
                            WHERE source_id = :source_id
                              AND lower(canonical_url) = lower(:canonical_url)
                            FOR UPDATE
                            """
                        ),
                        {
                            "source_id": endpoint.source_id,
                            "canonical_url": item.canonical_url,
                        },
                    ).scalar_one()

                next_version = connection.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(version_number), 0) + 1
                        FROM osint.document_versions
                        WHERE document_id = :document_id
                        """
                    ),
                    {"document_id": document_id},
                ).scalar_one()

                content_material = "\n".join(
                    [
                        item.external_id,
                        item.title or "",
                        item.summary or "",
                        item.published_at.isoformat() if item.published_at else "",
                    ]
                )
                content_hash = hashlib.sha256(content_material.encode("utf-8")).digest()
                version_id = connection.execute(
                    text(
                        """
                        INSERT INTO osint.document_versions (
                            document_id, raw_object_id, version_number, title, body_text,
                            language, published_at, source_updated_at, captured_at,
                            content_hash, extraction_status, metadata
                        )
                        VALUES (
                            :document_id, :raw_object_id, :version_number, :title, :body_text,
                            :language, :published_at, :source_updated_at, :captured_at,
                            :content_hash, 'pending', CAST(:metadata AS jsonb)
                        )
                        ON CONFLICT (document_id, content_hash) DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "document_id": document_id,
                        "raw_object_id": raw_object_id,
                        "version_number": next_version,
                        "title": item.title,
                        "body_text": item.summary,
                        "language": item.language,
                        "published_at": item.published_at,
                        "source_updated_at": item.published_at,
                        "captured_at": result.fetched_at,
                        "content_hash": content_hash,
                        "metadata": json.dumps(
                            item.metadata
                            | {
                                "feed_external_id": item.external_id,
                                "source_policy_version_id": (
                                    str(endpoint.policy_version_id)
                                    if endpoint.policy_version_id
                                    else None
                                ),
                            }
                        ),
                    },
                ).scalar_one_or_none()

                if version_id is None:
                    continue

                connection.execute(
                    text(
                        """
                        UPDATE osint.documents
                        SET current_version_id = :version_id,
                            latest_version_at = :captured_at
                        WHERE id = :document_id
                        """
                    ),
                    {
                        "version_id": version_id,
                        "captured_at": result.fetched_at,
                        "document_id": document_id,
                    },
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO osint.processing_jobs (
                            job_type, object_type, object_id, status, priority,
                            max_attempts, idempotency_key
                        )
                        VALUES (
                            'extract_document', 'document_version', :version_id,
                            'queued', 0, 5, :idempotency_key
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """
                    ),
                    {
                        "version_id": version_id,
                        "idempotency_key": f"extract:{version_id}",
                    },
                )

                if (
                    isinstance(item.metadata, dict)
                    and item.metadata.get("provider") == "GeoJSON"
                    and isinstance(item.metadata.get("geometry"), dict)
                    and item.metadata["geometry"].get("type")
                    in {"Point", "Polygon", "MultiPolygon"}
                ):
                    connection.execute(
                        text(
                            """
                            INSERT INTO osint.processing_jobs (
                                job_type, object_type, object_id, status, priority,
                                max_attempts, idempotency_key
                            )
                            VALUES (
                                'materialize_geo_event', 'document_version', :version_id,
                                'queued', 1, 5, :idempotency_key
                            )
                            ON CONFLICT (idempotency_key) DO NOTHING
                            """
                        ),
                        {
                            "version_id": version_id,
                            "idempotency_key": f"geo_event:{version_id}",
                        },
                    )

                if (
                    endpoint.allow_full_text_storage is True
                    and endpoint.policy_version_id is not None
                    and endpoint.robots_policy == "allow"
                    and endpoint.allowed_content_hosts
                ):
                    try:
                        article_url_approved = is_approved_content_url(
                            item.canonical_url or "",
                            endpoint.allowed_content_hosts,
                        )
                    except ValueError:
                        article_url_approved = False
                    if article_url_approved:
                        connection.execute(
                            text(
                                """
                                INSERT INTO osint.processing_jobs (
                                    job_type, object_type, object_id, status, priority,
                                    max_attempts, idempotency_key
                                )
                                VALUES (
                                    'fetch_article', 'document_version', :version_id,
                                    'queued', 0, 3, :idempotency_key
                                )
                                ON CONFLICT (idempotency_key) DO NOTHING
                                """
                            ),
                            {
                                "version_id": version_id,
                                "idempotency_key": (
                                    f"fetch_article:{version_id}:{endpoint.policy_version_id}"
                                ),
                            },
                        )
                saved_count += 1

            self._update_validators(connection, endpoint.endpoint_id, result)
            connection.execute(
                text(
                    """
                    UPDATE osint.fetch_runs
                    SET status = 'succeeded',
                        finished_at = now(),
                        http_status = :http_status,
                        items_seen = :items_seen,
                        items_saved = :items_saved
                    WHERE id = :fetch_run_id
                    """
                ),
                {
                    "fetch_run_id": fetch_run_id,
                    "http_status": result.http_status,
                    "items_seen": len(result.items),
                    "items_saved": saved_count,
                },
            )
        return saved_count

    def fail_fetch_run(
        self,
        fetch_run_id: UUID,
        *,
        error_code: str,
        error_detail: str,
        http_status: int | None = None,
    ) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE osint.fetch_runs
                    SET status = 'failed',
                        finished_at = now(),
                        http_status = :http_status,
                        error_code = :error_code,
                        error_detail = :error_detail
                    WHERE id = :fetch_run_id
                      AND status = 'running'
                    """
                ),
                {
                    "fetch_run_id": fetch_run_id,
                    "http_status": http_status,
                    "error_code": error_code[:80],
                    "error_detail": error_detail[:4000],
                },
            )

    @staticmethod
    def _update_validators(connection, endpoint_id: UUID, result: FetchResult) -> None:
        patch = {}
        if result.etag is not None:
            patch["etag"] = result.etag
        if result.last_modified is not None:
            patch["last_modified"] = result.last_modified
        if patch:
            connection.execute(
                text(
                    """
                    UPDATE osint.source_endpoints
                    SET config = config || CAST(:patch AS jsonb)
                    WHERE id = :endpoint_id
                    """
                ),
                {"endpoint_id": endpoint_id, "patch": json.dumps(patch)},
            )

    @staticmethod
    def _parse_http_date(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

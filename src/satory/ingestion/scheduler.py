from uuid import UUID

from sqlalchemy import Engine, text


class SourceScheduler:
    """Enqueues due, reviewed feed and public REST endpoints while respecting source rate limits."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def recover_stale_fetch_runs(self, *, stale_after_seconds: int = 900) -> int:
        query = text(
            """
            UPDATE osint.fetch_runs
            SET status = 'failed',
                finished_at = now(),
                error_code = 'STALE_FETCH_RUN',
                error_detail = COALESCE(error_detail, 'Fetch worker lease expired')
            WHERE status = 'running'
              AND started_at < now() - (:stale_after_seconds * interval '1 second')
            """
        )
        with self._engine.begin() as connection:
            result = connection.execute(
                query,
                {"stale_after_seconds": max(60, stale_after_seconds)},
            )
        return result.rowcount

    def enqueue_due_endpoints(
        self,
        *,
        limit: int = 100,
        source_ids: tuple[UUID, ...] | None = None,
    ) -> int:
        query = text(
            """
            SELECT
                se.id,
                floor(
                    extract(epoch FROM now()) /
                    GREATEST(
                        extract(
                            epoch FROM COALESCE(
                                se.poll_interval,
                                s.expected_interval,
                                interval '1 hour'
                            )
                        ),
                        60
                    )
                )::bigint AS schedule_bucket
            FROM osint.source_endpoints AS se
            JOIN osint.sources AS s ON s.id = se.source_id
            JOIN LATERAL (
                SELECT spv.retention_policy, spv.robots_policy
                FROM osint.source_policy_versions AS spv
                WHERE spv.source_id = s.id
                  AND spv.reviewed_at IS NOT NULL
                  AND spv.recorded_to IS NULL
                  AND spv.valid_from <= now()
                  AND (spv.valid_to IS NULL OR spv.valid_to > now())
                ORDER BY spv.valid_from DESC, spv.recorded_from DESC
                LIMIT 1
            ) AS policy ON true
            WHERE (CAST(:source_ids AS uuid[]) IS NULL
                   OR se.source_id = ANY(CAST(:source_ids AS uuid[])))
              AND se.is_enabled = true
              AND s.status = 'active'
              AND se.access_method IN ('rss', 'atom', 'rest')
              AND se.format IN (
                  'rss', 'atom', 'xml', 'geojson',
                  'worldbank_json', 'eurostat_jsonstat', 'ckan_catalog_json',
                  'oecd_sdmx_csv', 'undata_sdmx_csv', 'fred_v2_release_json',
                  'imf_sdmx3_json'
              )
              AND policy.robots_policy IN ('allow', 'not_applicable')
              AND policy.retention_policy->>'allow_raw_feed_storage' = 'true'
              AND NOT EXISTS (
                  SELECT 1
                  FROM osint.fetch_runs AS active_run
                  WHERE active_run.endpoint_id = se.id
                    AND active_run.status = 'running'
                    AND active_run.started_at >= now() - interval '15 minutes'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM osint.fetch_runs AS recent_success
                  WHERE recent_success.endpoint_id = se.id
                    AND recent_success.status IN ('succeeded', 'partial')
                    AND recent_success.finished_at >
                        now() - COALESCE(
                            se.poll_interval,
                            s.expected_interval,
                            interval '1 hour'
                        )
              )
              AND (
                  se.rate_limit_per_minute IS NULL
                  OR (
                      SELECT count(*)
                      FROM osint.fetch_runs AS recent_minute
                      WHERE recent_minute.endpoint_id = se.id
                        AND recent_minute.started_at >= now() - interval '1 minute'
                  ) < se.rate_limit_per_minute
              )
              AND (
                  se.rate_limit_daily IS NULL
                  OR (
                      SELECT count(*)
                      FROM osint.fetch_runs AS recent_day
                      WHERE recent_day.endpoint_id = se.id
                        AND recent_day.started_at >= now() - interval '1 day'
                  ) < se.rate_limit_daily
              )
            ORDER BY se.created_at ASC
            LIMIT :limit
            """
        )
        insert = text(
            """
            INSERT INTO osint.processing_jobs (
                job_type, object_type, object_id, status, priority,
                max_attempts, idempotency_key
            )
            VALUES (
                'fetch_source', 'source_endpoint', :endpoint_id,
                'queued', 0, 5, :idempotency_key
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            """
        )
        enqueued = 0
        with self._engine.begin() as connection:
            endpoints = connection.execute(
                query,
                {
                    "limit": max(1, limit),
                    "source_ids": list(source_ids) if source_ids else None,
                },
            ).mappings()
            for endpoint in endpoints:
                result = connection.execute(
                    insert,
                    {
                        "endpoint_id": endpoint["id"],
                        "idempotency_key": (
                            f"fetch:{endpoint['id']}:{endpoint['schedule_bucket']}"
                        ),
                    },
                )
                enqueued += max(0, result.rowcount)
        return enqueued

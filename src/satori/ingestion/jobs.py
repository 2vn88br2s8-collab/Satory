from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text


@dataclass(frozen=True, slots=True)
class ProcessingJob:
    id: UUID
    job_type: str
    object_type: str
    object_id: UUID
    attempts: int
    max_attempts: int
    locked_by: str


class ProcessingJobQueue:
    """PostgreSQL job queue using row locks and SKIP LOCKED worker claims."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def claim_one(
        self,
        worker_id: str,
        *,
        job_types: tuple[str, ...] | None = None,
    ) -> ProcessingJob | None:
        query = text(
            """
            WITH candidate AS (
                SELECT id
                FROM osint.processing_jobs
                WHERE status = 'queued'
                  AND available_at <= now()
                  AND attempts < max_attempts
                  AND (
                      CAST(:job_types AS text[]) IS NULL
                      OR job_type = ANY(CAST(:job_types AS text[]))
                  )
                ORDER BY priority DESC, available_at ASC, id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE osint.processing_jobs AS job
            SET status = 'running',
                attempts = job.attempts + 1,
                started_at = now(),
                finished_at = NULL,
                locked_by = :worker_id,
                last_error = NULL
            FROM candidate
            WHERE job.id = candidate.id
            RETURNING
                job.id, job.job_type, job.object_type, job.object_id,
                job.attempts, job.max_attempts, job.locked_by
            """
        )
        with self._engine.begin() as connection:
            row = connection.execute(
                query,
                {
                    "worker_id": worker_id,
                    "job_types": list(job_types) if job_types else None,
                },
            ).mappings().first()
        if row is None:
            return None
        return ProcessingJob(**row)

    def claim_many(
        self,
        worker_id: str,
        *,
        job_types: tuple[str, ...],
        limit: int = 16,
    ) -> list[ProcessingJob]:
        if not job_types:
            return []
        query = text(
            """
            WITH candidates AS (
                SELECT id
                FROM osint.processing_jobs
                WHERE status = 'queued'
                  AND available_at <= now()
                  AND attempts < max_attempts
                  AND job_type = ANY(CAST(:job_types AS text[]))
                ORDER BY priority DESC, available_at ASC, id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT :limit
            )
            UPDATE osint.processing_jobs AS job
            SET status = 'running',
                attempts = job.attempts + 1,
                started_at = now(),
                finished_at = NULL,
                locked_by = :worker_id,
                last_error = NULL
            FROM candidates
            WHERE job.id = candidates.id
            RETURNING
                job.id, job.job_type, job.object_type, job.object_id,
                job.attempts, job.max_attempts, job.locked_by
            """
        )
        with self._engine.begin() as connection:
            rows = connection.execute(
                query,
                {
                    "worker_id": worker_id,
                    "job_types": list(job_types),
                    "limit": min(max(limit, 1), 1000),
                },
            ).mappings().all()
        return [ProcessingJob(**row) for row in rows]

    def renew_lease(self, job_id: UUID, worker_id: str) -> bool:
        query = text(
            """
            UPDATE osint.processing_jobs
            SET started_at = now()
            WHERE id = :job_id
              AND status = 'running'
              AND locked_by = :worker_id
            """
        )
        with self._engine.begin() as connection:
            result = connection.execute(query, {"job_id": job_id, "worker_id": worker_id})
        return result.rowcount == 1

    def complete(self, job_id: UUID, worker_id: str) -> bool:
        query = text(
            """
            UPDATE osint.processing_jobs
            SET status = 'succeeded',
                finished_at = now(),
                locked_by = NULL
            WHERE id = :job_id
              AND status = 'running'
              AND locked_by = :worker_id
            """
        )
        with self._engine.begin() as connection:
            result = connection.execute(query, {"job_id": job_id, "worker_id": worker_id})
        return result.rowcount == 1

    def fail(
        self,
        job_id: UUID,
        worker_id: str,
        error: str,
        *,
        retry_delay_seconds: int = 30,
        retry: bool = True,
    ) -> str | None:
        query = text(
            """
            UPDATE osint.processing_jobs
            SET status = CASE
                    WHEN attempts >= max_attempts OR NOT :retry THEN 'dead_letter'
                    ELSE 'queued'
                END,
                available_at = CASE
                    WHEN attempts >= max_attempts OR NOT :retry THEN available_at
                    ELSE now() + (:retry_delay_seconds * interval '1 second')
                END,
                finished_at = CASE
                    WHEN attempts >= max_attempts OR NOT :retry THEN now()
                    ELSE NULL
                END,
                locked_by = NULL,
                last_error = :error
            WHERE id = :job_id
              AND status = 'running'
              AND locked_by = :worker_id
            RETURNING status
            """
        )
        with self._engine.begin() as connection:
            return connection.execute(
                query,
                {
                    "job_id": job_id,
                    "worker_id": worker_id,
                    "error": error[:4000],
                    "retry_delay_seconds": max(0, retry_delay_seconds),
                    "retry": retry,
                },
            ).scalar_one_or_none()

    def recover_expired(self, *, lease_seconds: int = 300) -> int:
        query = text(
            """
            UPDATE osint.processing_jobs
            SET status = CASE
                    WHEN attempts >= max_attempts THEN 'dead_letter'
                    ELSE 'queued'
                END,
                available_at = now(),
                finished_at = CASE
                    WHEN attempts >= max_attempts THEN now()
                    ELSE NULL
                END,
                locked_by = NULL,
                last_error = COALESCE(last_error, 'Worker lease expired')
            WHERE status = 'running'
              AND started_at < now() - (:lease_seconds * interval '1 second')
            """
        )
        with self._engine.begin() as connection:
            result = connection.execute(query, {"lease_seconds": max(1, lease_seconds)})
        return result.rowcount

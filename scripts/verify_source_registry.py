from sqlalchemy import text

from satory.db import get_admin_engine
from satory.ingestion.registry import SourceRegistryRepository


def main() -> None:
    engine = get_admin_engine()
    repository = SourceRegistryRepository(engine)
    candidate = repository.add_candidate(
        name="Satory CI source registry test",
        source_type="news",
        endpoint_url="https://ci.invalid/registry-check.xml",
        access_method="rss",
        feed_format="rss",
        poll_seconds=3600,
        country_code="US",
        language="en",
    )

    with engine.connect() as connection:
        initial = connection.execute(
            text(
                """
                SELECT s.status, se.is_enabled
                FROM osint.sources AS s
                JOIN osint.source_endpoints AS se ON se.source_id = s.id
                WHERE s.id = :source_id AND se.id = :endpoint_id
                """
            ),
            {"source_id": candidate.source_id, "endpoint_id": candidate.endpoint_id},
        ).mappings().one()
    if initial["status"] != "candidate" or initial["is_enabled"]:
        raise AssertionError(f"Candidate source was activated too early: {initial}")

    repository.approve(
        candidate.source_id,
        terms_url="https://ci.invalid/terms",
        robots_policy="not_applicable",
        allow_raw_feed_storage=True,
        max_retention_days=30,
    )

    with engine.connect() as connection:
        approved = connection.execute(
            text(
                """
                SELECT
                    s.status,
                    se.is_enabled,
                    spv.reviewed_at,
                    spv.retention_policy->>'allow_raw_feed_storage' AS raw_storage,
                    spv.retention_policy->>'max_retention_days' AS retention_days
                FROM osint.sources AS s
                JOIN osint.source_endpoints AS se ON se.source_id = s.id
                JOIN osint.source_policy_versions AS spv ON spv.source_id = s.id
                WHERE s.id = :source_id AND se.id = :endpoint_id
                  AND spv.recorded_to IS NULL
                ORDER BY spv.valid_from DESC
                LIMIT 1
                """
            ),
            {"source_id": candidate.source_id, "endpoint_id": candidate.endpoint_id},
        ).mappings().one()

    if approved["status"] != "active" or not approved["is_enabled"]:
        raise AssertionError(f"Approved source was not activated: {approved}")
    if approved["reviewed_at"] is None or approved["raw_storage"] != "true":
        raise AssertionError(f"Reviewed retention policy was not saved: {approved}")
    if approved["retention_days"] != "30":
        raise AssertionError(f"Retention duration was not saved: {approved}")

    print("Source registry integration passed: candidate -> reviewed policy -> active endpoint")
    engine.dispose()


if __name__ == "__main__":
    main()

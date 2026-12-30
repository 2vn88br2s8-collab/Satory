"""Catalog independent fact-check publishers and their RSS endpoints.

Revision ID: 0017_fact_check_sources
Revises: 0016_community_moderation_audit
"""

from alembic import op

revision = "0017_fact_check_sources"
down_revision = "0016_community_moderation_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        WITH publishers(name, country_code, language, feed_url, catalog_status) AS (
            VALUES
                ('FactCheck.org', 'US', 'en', 'https://www.factcheck.org/feed/', 'candidate'),
                ('Snopes', 'US', 'en', 'https://www.snopes.com/fact-check/feed/', 'candidate'),
                ('Full Fact', 'GB', 'en', 'https://fullfact.org/feed/', 'candidate'),
                ('PolitiFact', 'US', 'en', 'https://www.politifact.com/rss/all/', 'degraded')
        ),
        inserted_sources AS (
            INSERT INTO osint.sources (
                name, source_type, status, country_code, default_language,
                coverage_topics, expected_interval
            )
            SELECT
                p.name,
                'fact_check',
                CASE WHEN p.catalog_status = 'degraded' THEN 'degraded' ELSE 'candidate' END,
                p.country_code,
                p.language,
                ARRAY['fact_checking', 'misinformation', 'public_claims'],
                interval '6 hours'
            FROM publishers AS p
            WHERE NOT EXISTS (
                SELECT 1 FROM osint.sources AS existing
                WHERE existing.source_type = 'fact_check'
                  AND lower(existing.name) = lower(p.name)
            )
            RETURNING id, name
        ),
        all_sources AS (
            SELECT id, name FROM inserted_sources
            UNION ALL
            SELECT existing.id, existing.name
            FROM osint.sources AS existing
            JOIN publishers AS p ON lower(existing.name) = lower(p.name)
            WHERE existing.source_type = 'fact_check'
              AND NOT EXISTS (
                  SELECT 1 FROM inserted_sources AS inserted
                  WHERE inserted.id = existing.id
              )
        )
        INSERT INTO osint.source_endpoints (
            source_id, endpoint_url, access_method, format,
            poll_interval, is_enabled, config
        )
        SELECT
            s.id,
            p.feed_url,
            'rss',
            'rss',
            interval '6 hours',
            false,
            jsonb_build_object(
                'publisher', p.name,
                'catalog_status', p.catalog_status,
                'ingestion_profile', 'fact_check_rss',
                'metadata_only_until_policy_review', true
            )
        FROM publishers AS p
        JOIN all_sources AS s ON lower(s.name) = lower(p.name)
        ON CONFLICT (source_id, endpoint_url) DO NOTHING;

        INSERT INTO osint.source_policy_versions (
            source_id,
            terms_url,
            retention_policy,
            redistribution_policy,
            robots_policy,
            reviewed_at,
            valid_from
        )
        SELECT
            s.id,
            NULL,
            jsonb_build_object(
                'allow_raw_feed_storage', false,
                'allow_full_text_storage', false,
                'max_retention_days', 30,
                'review_required', true
            ),
            jsonb_build_object(
                'allow_public_redistribution', false,
                'review_required', true
            ),
            'not_applicable',
            NULL,
            now()
        FROM osint.sources AS s
        WHERE s.source_type = 'fact_check'
          AND lower(s.name) IN ('factcheck.org', 'snopes', 'full fact', 'politifact')
          AND NOT EXISTS (
              SELECT 1
              FROM osint.source_policy_versions AS existing
              WHERE existing.source_id = s.id
                AND existing.recorded_to IS NULL
          );
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "Fact-check source registry entries may have acquired ingestion history; "
        "use a reviewed forward migration instead of deleting provenance."
    )

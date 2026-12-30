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
        WITH publishers(name, source_type, country_code, language, feed_url, endpoint_status) AS (
            VALUES
                (
                    'FactCheck.org',
                    'fact_check',
                    'US',
                    'en',
                    'https://www.factcheck.org/feed/',
                    'candidate'
                ),
                (
                    'Snopes',
                    'fact_check',
                    'US',
                    'en',
                    'https://www.snopes.com/fact-check/feed/',
                    'candidate'
                ),
                (
                    'Full Fact',
                    'fact_check',
                    'GB',
                    'en',
                    'https://fullfact.org/feed/',
                    'candidate'
                ),
                (
                    'PolitiFact',
                    'fact_check',
                    'US',
                    'en',
                    'https://www.politifact.com/rss/all/',
                    'degraded'
                )
        ),
        inserted_sources AS (
            INSERT INTO osint.sources (
                name, source_type, status, country_code, default_language,
                coverage_topics, expected_interval
            )
            SELECT
                name,
                source_type,
                CASE WHEN endpoint_status = 'degraded' THEN 'degraded' ELSE 'candidate' END,
                country_code,
                language,
                ARRAY['fact_checking', 'misinformation', 'public_claims'],
                interval '6 hours'
            FROM publishers
            ON CONFLICT DO NOTHING
            RETURNING id, name
        ),
        all_sources AS (
            SELECT id, name FROM inserted_sources
            UNION ALL
            SELECT s.id, s.name
            FROM osint.sources AS s
            JOIN publishers AS p ON p.name = s.name
            WHERE NOT EXISTS (
                SELECT 1 FROM inserted_sources AS i WHERE i.name = s.name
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
                'catalog_status', p.endpoint_status,
                'ingestion_profile', 'fact_check_rss',
                'metadata_only_until_policy_review', true
            )
        FROM publishers AS p
        JOIN all_sources AS s ON s.name = p.name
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
            CASE p.name
                WHEN 'FactCheck.org' THEN 'https://www.factcheck.org/terms-of-use/'
                WHEN 'Snopes' THEN 'https://www.snopes.com/terms-of-use/'
                WHEN 'Full Fact' THEN 'https://fullfact.org/about/terms-and-conditions/'
                ELSE 'https://www.politifact.com/'
            END,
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
        FROM (
            VALUES ('FactCheck.org'), ('Snopes'), ('Full Fact'), ('PolitiFact')
        ) AS p(name)
        JOIN osint.sources AS s ON s.name = p.name
        WHERE NOT EXISTS (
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

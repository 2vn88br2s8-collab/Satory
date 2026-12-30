"""Catalog independent fact-check publishers with conservative reuse gates.

Revision ID: 0017_fact_check_sources
Revises: 0016_community_moderation_audit
"""

from alembic import op

revision = "0017_fact_check_sources"
down_revision = "0016_community_moderation_audit"
branch_labels = None
depends_on = None


_PUBLISHERS = """
    SELECT *
    FROM (VALUES
        (
            'FactCheck.org', 'US', 'en',
            'https://www.factcheck.org/feed/', 'candidate',
            'https://www.factcheck.org/copyright-policy/', 'unknown',
            'Online republication requires attribution, a prominent link, and notification to the publisher.'
        ),
        (
            'Snopes', 'US', 'en',
            NULL, 'blocked',
            'https://www.snopes.com/terms-and-conditions/', 'disallow',
            'Terms prohibit automated copying and storage; no public API is offered. Link-only access remains possible.'
        ),
        (
            'Full Fact', 'GB', 'en',
            NULL, 'candidate',
            'https://fullfact.org/terms-and-conditions/', 'unknown',
            'All rights reserved; obtain a license before storing or redistributing publisher content.'
        ),
        (
            'PolitiFact', 'US', 'en',
            'https://api.politifact.com/rss/factchecks/', 'blocked',
            'https://api.politifact.com/copyright/', 'unknown',
            'Terms prohibit storing or archiving significant portions or creating a database from site content.'
        )
    ) AS p(
        name, country_code, language, feed_url, source_status,
        terms_url, robots_policy, policy_reason
    )
"""


def upgrade() -> None:
    # A CTE exists for one SQL statement only. Materialize the small static
    # publisher catalogue in a transaction-local table for both inserts.
    op.get_bind().exec_driver_sql(
        "CREATE TEMP TABLE fact_check_publishers ON COMMIT DROP AS " + _PUBLISHERS
    )
    op.get_bind().exec_driver_sql(
        """
        WITH inserted_sources AS (
            INSERT INTO osint.sources (
                name, source_type, status, country_code, default_language,
                coverage_topics, expected_interval
            )
            SELECT
                p.name,
                'fact_check',
                p.source_status,
                p.country_code,
                p.language,
                ARRAY['fact_checking', 'misinformation', 'public_claims'],
                interval '6 hours'
            FROM fact_check_publishers AS p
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
            JOIN fact_check_publishers AS p ON lower(existing.name) = lower(p.name)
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
                'catalog_status', p.source_status,
                'ingestion_profile', 'fact_check_rss',
                'disabled_reason', p.policy_reason,
                'metadata_only_until_explicit_policy_approval', true
            )
        FROM fact_check_publishers AS p
        JOIN all_sources AS s ON lower(s.name) = lower(p.name)
        WHERE p.feed_url IS NOT NULL
        ON CONFLICT (source_id, endpoint_url) DO NOTHING;
        """
    )
    op.get_bind().exec_driver_sql(
        """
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
            p.terms_url,
            jsonb_build_object(
                'allow_raw_feed_storage', false,
                'allow_full_text_storage', false,
                'allow_metadata_storage', false,
                'max_retention_days', 0,
                'review_required', true,
                'review_note', p.policy_reason
            ),
            jsonb_build_object(
                'allow_public_redistribution', false,
                'allow_link_only_reference', true,
                'review_required', true
            ),
            p.robots_policy,
            NULL,
            now()
        FROM fact_check_publishers AS p
        JOIN osint.sources AS s
          ON s.source_type = 'fact_check'
         AND lower(s.name) = lower(p.name)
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

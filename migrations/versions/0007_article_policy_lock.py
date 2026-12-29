"""Add a narrowly scoped definer function to lock article policy during persistence.

Revision ID: 0007_article_policy_lock
Revises: 0006_article_chunk_provenance
"""

from alembic import op

revision = "0007_article_policy_lock"
down_revision = "0006_article_chunk_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION osint.lock_article_fetch_policy(
            p_document_version_id uuid,
            p_policy_version_id uuid,
            p_content_host text
        )
        RETURNS boolean
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, osint
        AS $$
        DECLARE
            policy_locked boolean;
        BEGIN
            SELECT true
            INTO policy_locked
            FROM osint.source_policy_versions AS spv
            JOIN osint.document_versions AS dv
              ON dv.metadata->>'source_policy_version_id' = spv.id::text
            JOIN osint.documents AS d ON d.id = dv.document_id
            JOIN osint.sources AS s ON s.id = d.source_id
            WHERE dv.id = p_document_version_id
              AND spv.id = p_policy_version_id
              AND spv.reviewed_at IS NOT NULL
              AND spv.recorded_to IS NULL
              AND spv.valid_from <= now()
              AND (spv.valid_to IS NULL OR spv.valid_to > now())
              AND spv.robots_policy = 'allow'
              AND spv.retention_policy->>'allow_full_text_storage' = 'true'
              AND COALESCE(
                  spv.retention_policy->'allowed_content_hosts',
                  '[]'::jsonb
              ) ? p_content_host
              AND d.status = 'active'
              AND s.status = 'active'
            FOR SHARE OF spv, d, s;

            RETURN COALESCE(policy_locked, false);
        END;
        $$;

        REVOKE ALL ON FUNCTION osint.lock_article_fetch_policy(uuid, uuid, text)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION osint.lock_article_fetch_policy(uuid, uuid, text)
            TO satory_worker;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP FUNCTION IF EXISTS osint.lock_article_fetch_policy(uuid, uuid, text);
        """
    )

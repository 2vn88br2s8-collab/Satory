"""Expose only article content fingerprints to authenticated read APIs.

Revision ID: 0018_article_fingerprint_reader
Revises: 0017_fact_check_sources
"""

from alembic import op

revision = "0018_article_fingerprint_reader"
down_revision = "0017_fact_check_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION osint.article_content_fingerprint(
            p_document_version_id uuid
        )
        RETURNS bytea
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, osint
        AS $$
            SELECT afr.content_sha256
            FROM osint.article_fetch_results AS afr
            WHERE afr.document_version_id = p_document_version_id
            ORDER BY afr.fetched_at DESC, afr.created_at DESC
            LIMIT 1
        $$;

        REVOKE ALL ON FUNCTION osint.article_content_fingerprint(uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION osint.article_content_fingerprint(uuid) TO satory_app;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP FUNCTION IF EXISTS osint.article_content_fingerprint(uuid)"
    )

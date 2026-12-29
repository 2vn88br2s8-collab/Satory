"""Add a narrow OIDC subject-to-user resolver for authenticated API requests.

Revision ID: 0004_oidc_identity_resolver
Revises: 0003_ingestion_worker_role
"""

from alembic import op

revision = "0004_oidc_identity_resolver"
down_revision = "0003_ingestion_worker_role"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION osint.resolve_user_id(p_external_subject text)
        RETURNS uuid
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = pg_catalog, osint
        AS $$
            SELECT id
            FROM osint.app_users
            WHERE external_subject = p_external_subject
              AND status = 'active'
            LIMIT 1
        $$;

        REVOKE ALL ON FUNCTION osint.resolve_user_id(text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION osint.resolve_user_id(text) TO satory_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS osint.resolve_user_id(text)")

"""Store encrypted, tenant-scoped AI provider credentials.

Revision ID: 0014_ai_provider_credentials
Revises: 0013_statistical_dimensions
"""

from alembic import op

revision = "0014_ai_provider_credentials"
down_revision = "0013_statistical_dimensions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE osint.ai_provider_credentials (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid REFERENCES osint.app_users(id) ON DELETE CASCADE,
            workspace_id uuid REFERENCES osint.workspaces(id) ON DELETE CASCADE,
            provider_id varchar(64) NOT NULL
                CHECK (provider_id ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
            ciphertext bytea NOT NULL,
            nonce bytea NOT NULL CHECK (octet_length(nonce) = 12),
            key_version smallint NOT NULL DEFAULT 1 CHECK (key_version = 1),
            key_last_four varchar(4) NOT NULL,
            created_by uuid NOT NULL REFERENCES osint.app_users(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((user_id IS NOT NULL) <> (workspace_id IS NOT NULL))
        );

        CREATE UNIQUE INDEX uq_ai_credentials_user_provider
            ON osint.ai_provider_credentials (user_id, provider_id)
            WHERE user_id IS NOT NULL;

        CREATE UNIQUE INDEX uq_ai_credentials_workspace_provider
            ON osint.ai_provider_credentials (workspace_id, provider_id)
            WHERE workspace_id IS NOT NULL;

        CREATE INDEX ix_ai_credentials_workspace
            ON osint.ai_provider_credentials (workspace_id)
            WHERE workspace_id IS NOT NULL;

        ALTER TABLE osint.ai_provider_credentials ENABLE ROW LEVEL SECURITY;
        ALTER TABLE osint.ai_provider_credentials FORCE ROW LEVEL SECURITY;

        CREATE POLICY ai_credentials_read ON osint.ai_provider_credentials
            FOR SELECT
            USING (
                (
                    workspace_id IS NULL
                    AND user_id = osint.request_user_id()
                )
                OR (
                    workspace_id = osint.request_workspace_id()
                    AND osint.is_workspace_member(
                        workspace_id, osint.request_user_id()
                    )
                )
            );

        CREATE POLICY ai_credentials_insert ON osint.ai_provider_credentials
            FOR INSERT
            WITH CHECK (
                created_by = osint.request_user_id()
                AND (
                    (
                        workspace_id IS NULL
                        AND user_id = osint.request_user_id()
                    )
                    OR (
                        workspace_id = osint.request_workspace_id()
                        AND osint.is_workspace_admin(
                            workspace_id, osint.request_user_id()
                        )
                    )
                )
            );

        CREATE POLICY ai_credentials_update ON osint.ai_provider_credentials
            FOR UPDATE
            USING (
                (
                    workspace_id IS NULL
                    AND user_id = osint.request_user_id()
                )
                OR (
                    workspace_id = osint.request_workspace_id()
                    AND osint.is_workspace_admin(
                        workspace_id, osint.request_user_id()
                    )
                )
            )
            WITH CHECK (
                created_by = osint.request_user_id()
                AND (
                    (
                        workspace_id IS NULL
                        AND user_id = osint.request_user_id()
                    )
                    OR (
                        workspace_id = osint.request_workspace_id()
                        AND osint.is_workspace_admin(
                            workspace_id, osint.request_user_id()
                        )
                    )
                )
            );

        CREATE POLICY ai_credentials_delete ON osint.ai_provider_credentials
            FOR DELETE
            USING (
                (
                    workspace_id IS NULL
                    AND user_id = osint.request_user_id()
                )
                OR (
                    workspace_id = osint.request_workspace_id()
                    AND osint.is_workspace_admin(
                        workspace_id, osint.request_user_id()
                    )
                )
            );

        GRANT SELECT, INSERT, UPDATE, DELETE
            ON osint.ai_provider_credentials TO satory_app;
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "AI credential data is security-sensitive. Back up and review credential "
        "retention before removing this table; use a reviewed forward migration."
    )

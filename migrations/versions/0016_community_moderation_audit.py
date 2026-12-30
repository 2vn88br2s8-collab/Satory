"""Add auditable moderation actions.

Revision ID: 0016_community_moderation_audit
Revises: 0015_community_feedback
"""

from alembic import op

revision = "0016_community_moderation_audit"
down_revision = "0015_community_feedback"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE osint.community_moderation_audit (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            actor_user_id uuid NOT NULL
                REFERENCES osint.app_users(id) ON DELETE RESTRICT,
            target_type varchar(16) NOT NULL
                CHECK (target_type IN ('post', 'report', 'feedback')),
            target_id uuid NOT NULL,
            action varchar(24) NOT NULL
                CHECK (action IN (
                    'approve', 'hide', 'remove',
                    'mark_reviewing', 'resolve', 'dismiss', 'close'
                )),
            previous_status varchar(16),
            new_status varchar(16) NOT NULL,
            reason varchar(1000),
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_community_moderation_audit_target
            ON osint.community_moderation_audit (target_type, target_id, created_at DESC);

        CREATE INDEX ix_community_moderation_audit_actor
            ON osint.community_moderation_audit (actor_user_id, created_at DESC);

        GRANT SELECT, INSERT ON osint.community_moderation_audit TO satory_app;
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "Moderation audit is an accountability record; use a reviewed forward migration."
    )

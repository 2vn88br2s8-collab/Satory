"""Add structured metadata to temporal event versions.

Revision ID: 0012_event_version_metadata
Revises: 0011_geo_event_worker_perms
"""

from alembic import op

revision = "0012_event_version_metadata"
down_revision = "0011_geo_event_worker_perms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE osint.event_versions
        ADD COLUMN metadata jsonb NOT NULL DEFAULT '{}'::jsonb;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE osint.event_versions
        DROP COLUMN metadata;
        """
    )

"""Grant the ingestion worker access to canonical event materialization tables.

Revision ID: 0011_geo_event_worker_permissions
Revises: 0010_app_search_read_permissions
"""

from alembic import op

revision = "0011_geo_event_worker_permissions"
down_revision = "0010_app_search_read_permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        GRANT SELECT, INSERT, UPDATE ON osint.events TO satory_worker;
        GRANT SELECT, INSERT, UPDATE ON osint.event_versions TO satory_worker;
        GRANT SELECT, INSERT ON osint.event_documents TO satory_worker;
        GRANT SELECT, INSERT ON osint.event_locations TO satory_worker;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        REVOKE SELECT, INSERT, UPDATE ON osint.events FROM satory_worker;
        REVOKE SELECT, INSERT, UPDATE ON osint.event_versions FROM satory_worker;
        REVOKE SELECT, INSERT ON osint.event_documents FROM satory_worker;
        REVOKE SELECT, INSERT ON osint.event_locations FROM satory_worker;
        """
    )

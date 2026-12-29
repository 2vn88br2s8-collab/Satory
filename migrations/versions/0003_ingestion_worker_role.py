"""Add ingestion worker privileges and correct per-user alert visibility.

Revision ID: 0003_ingestion_worker_role
Revises: 0002_workspace_rls
"""

from alembic import op

revision = "0003_ingestion_worker_role"
down_revision = "0002_workspace_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP POLICY IF EXISTS alerts_delivered_to_user ON osint.alerts;
        CREATE POLICY alerts_delivered_to_user ON osint.alerts
            FOR SELECT
            USING (
                EXISTS (
                    SELECT 1 FROM osint.alert_deliveries AS ad
                    WHERE ad.alert_id = alerts.id
                      AND ad.user_id = osint.request_user_id()
                )
            );

        GRANT USAGE ON SCHEMA osint TO satory_worker;
        GRANT SELECT ON osint.sources, osint.source_endpoints, osint.source_policy_versions TO satory_worker;
        GRANT UPDATE (config) ON osint.source_endpoints TO satory_worker;
        GRANT SELECT, INSERT ON osint.fetch_runs TO satory_worker;
        GRANT UPDATE (
            status, finished_at, http_status, items_seen, items_saved, error_code, error_detail
        ) ON osint.fetch_runs TO satory_worker;
        GRANT SELECT, INSERT ON osint.raw_objects TO satory_worker;
        GRANT SELECT, INSERT ON osint.documents TO satory_worker;
        GRANT UPDATE (current_version_id, latest_version_at) ON osint.documents TO satory_worker;
        GRANT SELECT, INSERT ON osint.document_versions TO satory_worker;
        GRANT UPDATE (extraction_status, metadata) ON osint.document_versions TO satory_worker;
        GRANT SELECT, INSERT, UPDATE ON osint.document_chunks TO satory_worker;
        GRANT SELECT, INSERT, UPDATE ON osint.processing_jobs TO satory_worker;
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "The ingestion role and alert visibility policy are security-sensitive; "
        "roll back with a reviewed forward migration."
    )

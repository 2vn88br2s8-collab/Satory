"""Add monitoring rules and alerts tables for user-defined change detection.

Revision ID: 0019_monitoring_rules_alerts
Revises: 0018_article_fingerprint_reader
"""

from alembic import op

revision = "0019_monitoring_rules_alerts"
down_revision = "0018_article_fingerprint_reader"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS osint.monitoring_rules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES osint.workspaces(id),
            created_by uuid NOT NULL REFERENCES osint.app_users(id),
            name text NOT NULL,
            description text NOT NULL DEFAULT '',
            query_kind text NOT NULL CHECK (query_kind IN ('event_count', 'geo_event', 'news_volume', 'source_health')),
            query_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
            schedule_cron text NOT NULL DEFAULT '*/15 * * * *',
            enabled boolean NOT NULL DEFAULT true,
            last_run_at timestamptz,
            next_run_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        ALTER TABLE osint.monitoring_rules ENABLE ROW LEVEL SECURITY;

        CREATE POLICY monitoring_rules_workspace_isolation ON osint.monitoring_rules
            USING (workspace_id = current_setting('osint.request_workspace_id', true)::uuid);

        GRANT SELECT, INSERT, UPDATE ON osint.monitoring_rules TO satory_app;
        GRANT USAGE, SELECT ON SEQUENCE osint.monitoring_rules_id_seq TO satory_app;

        CREATE TABLE IF NOT EXISTS osint.alerts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            rule_id uuid NOT NULL REFERENCES osint.monitoring_rules(id),
            workspace_id uuid NOT NULL REFERENCES osint.workspaces(id),
            severity text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
            detected_at timestamptz NOT NULL DEFAULT now(),
            resolved_at timestamptz,
            resolved_by uuid REFERENCES osint.app_users(id),
            summary text NOT NULL DEFAULT '',
            evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
            resolution_note text
        );

        ALTER TABLE osint.alerts ENABLE ROW LEVEL SECURITY;

        CREATE POLICY alerts_workspace_isolation ON osint.alerts
            USING (workspace_id = current_setting('osint.request_workspace_id', true)::uuid);

        GRANT SELECT, INSERT, UPDATE ON osint.alerts TO satory_app;
        GRANT USAGE, SELECT ON SEQUENCE osint.alerts_id_seq TO satory_app;

        CREATE INDEX IF NOT EXISTS idx_monitoring_rules_workspace ON osint.monitoring_rules(workspace_id);
        CREATE INDEX IF NOT EXISTS idx_monitoring_rules_next_run ON osint.monitoring_rules(next_run_at);
        CREATE INDEX IF NOT EXISTS idx_alerts_workspace ON osint.alerts(workspace_id);
        CREATE INDEX IF NOT EXISTS idx_alerts_status ON osint.alerts(status);
        CREATE INDEX IF NOT EXISTS idx_alerts_detected_at ON osint.alerts(detected_at DESC);
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP INDEX IF EXISTS idx_alerts_detected_at;
        DROP INDEX IF EXISTS idx_alerts_status;
        DROP INDEX IF EXISTS idx_alerts_workspace;
        DROP INDEX IF EXISTS idx_monitoring_rules_next_run;
        DROP INDEX IF EXISTS idx_monitoring_rules_workspace;
        DROP TABLE IF EXISTS osint.alerts;
        DROP TABLE IF EXISTS osint.monitoring_rules;
        """
    )

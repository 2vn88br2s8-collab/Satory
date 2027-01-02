"""Adapt monitoring and alerting tables to the canonical UUID-based schema.

Revision ID: 0019_monitoring_rules_alerts
Revises: 0018_article_fingerprint_reader
"""

from alembic import op

revision = "0019_monitoring_rules_alerts"
down_revision = "0018_article_fingerprint_reader"
branch_labels = None
depends_on = None

# Columns that the canonical schema (0001_initial_schema.sql) already defines
# on osint.monitoring_rules with UUID primary keys (no sequences).
_MONITORING_RULES_COLUMNS = """
    ALTER TABLE osint.monitoring_rules
        ADD COLUMN IF NOT EXISTS description text NOT NULL DEFAULT '',
        ADD COLUMN IF NOT EXISTS query_kind text
            CHECK (query_kind IN ('event_count', 'geo_event', 'news_volume', 'source_health')),
        ADD COLUMN IF NOT EXISTS query_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
        ADD COLUMN IF NOT EXISTS schedule_cron text NOT NULL DEFAULT '*/15 * * * *',
        ADD COLUMN IF NOT EXISTS last_run_at timestamptz,
        ADD COLUMN IF NOT EXISTS next_run_at timestamptz;
"""

# Columns that the canonical schema already defines on osint.alerts.
_ALERTS_COLUMNS = """
    ALTER TABLE osint.alerts
        ADD COLUMN IF NOT EXISTS rule_id uuid
            REFERENCES osint.monitoring_rules(id),
        ADD COLUMN IF NOT EXISTS workspace_id uuid
            REFERENCES osint.workspaces(id),
        ADD COLUMN IF NOT EXISTS severity text
            CHECK (severity IN ('low', 'medium', 'high', 'critical')),
        ADD COLUMN IF NOT EXISTS detected_at timestamptz NOT NULL DEFAULT now(),
        ADD COLUMN IF NOT EXISTS resolved_at timestamptz,
        ADD COLUMN IF NOT EXISTS resolved_by uuid
            REFERENCES osint.app_users(id),
        ADD COLUMN IF NOT EXISTS evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
        ADD COLUMN IF NOT EXISTS resolution_note text;
"""


def upgrade() -> None:
    # 1. Ensure the canonical tables exist (they are created by 0001 with
    #    UUID primary keys — no sequences). If 0001 has not run yet, this
    #    creates them; if it has, this is a no-op.
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS osint.monitoring_rules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid REFERENCES osint.workspaces(id) ON DELETE CASCADE,
            name text NOT NULL,
            rule_type varchar(40) NOT NULL,
            definition jsonb NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            threshold numeric(18,6),
            scope_filter jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by uuid REFERENCES osint.app_users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE IF NOT EXISTS osint.alerts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            change_detection_id uuid REFERENCES osint.change_detections(id) ON DELETE SET NULL,
            event_id uuid REFERENCES osint.events(id) ON DELETE SET NULL,
            claim_id uuid REFERENCES osint.claims(id) ON DELETE SET NULL,
            title text NOT NULL,
            summary text,
            importance smallint NOT NULL DEFAULT 0,
            status varchar(24) NOT NULL DEFAULT 'new'
                CHECK (status IN ('new','acknowledged','resolved','dismissed','expired')),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz,
            CHECK (expires_at IS NULL OR expires_at >= created_at)
        );
        """
    )

    # 2. Add columns required by the monitoring/alerting API that are not
    #    part of the original schema. IF NOT EXISTS makes this safe on both
    #    fresh databases and upgrades from the existing migration chain.
    op.get_bind().exec_driver_sql(_MONITORING_RULES_COLUMNS)
    op.get_bind().exec_driver_sql(_ALERTS_COLUMNS)

    # 3. Enable RLS and (re)create policies idempotently. The policies from
    #    0002_workspace_rls already exist; we drop and recreate to guarantee
    #    the canonical workspace isolation model.
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE osint.monitoring_rules ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS monitoring_rules_workspace_isolation ON osint.monitoring_rules;
        CREATE POLICY monitoring_rules_workspace_isolation ON osint.monitoring_rules
            FOR ALL
            USING (
                workspace_id = current_setting('osint.request_workspace_id', true)::uuid
                AND osint.is_workspace_member(
                    workspace_id,
                    current_setting('osint.request_user_id', true)::uuid
                )
            )
            WITH CHECK (
                workspace_id = current_setting('osint.request_workspace_id', true)::uuid
                AND created_by = current_setting('osint.request_user_id', true)::uuid
                AND osint.is_workspace_member(
                    workspace_id,
                    current_setting('osint.request_user_id', true)::uuid
                )
            );

        ALTER TABLE osint.alerts ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS alerts_workspace_isolation ON osint.alerts;
        CREATE POLICY alerts_workspace_isolation ON osint.alerts
            FOR ALL
            USING (
                workspace_id = current_setting('osint.request_workspace_id', true)::uuid
                AND osint.is_workspace_member(
                    workspace_id,
                    current_setting('osint.request_user_id', true)::uuid
                )
            )
            WITH CHECK (
                workspace_id = current_setting('osint.request_workspace_id', true)::uuid
                AND osint.is_workspace_member(
                    workspace_id,
                    current_setting('osint.request_user_id', true)::uuid
                )
            );
        """
    )

    # 4. Grants — only on objects that actually exist. UUID PKs mean there
    #    are no *_id_seq sequences to grant.
    op.get_bind().exec_driver_sql(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON osint.monitoring_rules TO satory_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON osint.alerts TO satory_app;
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        DROP POLICY IF EXISTS alerts_workspace_isolation ON osint.alerts;
        DROP POLICY IF EXISTS monitoring_rules_workspace_isolation ON osint.monitoring_rules;
        ALTER TABLE osint.alerts
            DROP COLUMN IF EXISTS rule_id,
            DROP COLUMN IF EXISTS workspace_id,
            DROP COLUMN IF EXISTS severity,
            DROP COLUMN IF EXISTS detected_at,
            DROP COLUMN IF EXISTS resolved_at,
            DROP COLUMN IF EXISTS resolved_by,
            DROP COLUMN IF EXISTS evidence_refs,
            DROP COLUMN IF EXISTS resolution_note;
        ALTER TABLE osint.monitoring_rules
            DROP COLUMN IF EXISTS description,
            DROP COLUMN IF EXISTS query_kind,
            DROP COLUMN IF EXISTS query_spec,
            DROP COLUMN IF EXISTS schedule_cron,
            DROP COLUMN IF EXISTS last_run_at,
            DROP COLUMN IF EXISTS next_run_at;
        """
    )

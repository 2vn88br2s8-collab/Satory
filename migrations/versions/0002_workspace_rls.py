"""Add workspace-scoped row-level security.

Revision ID: 0002_workspace_rls
Revises: 0001_initial_schema
"""

from alembic import op

revision = "0002_workspace_rls"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


RLS_SQL = r"""
CREATE OR REPLACE FUNCTION osint.request_user_id()
RETURNS uuid
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
    SELECT NULLIF(pg_catalog.current_setting('app.user_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION osint.request_workspace_id()
RETURNS uuid
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
    SELECT NULLIF(pg_catalog.current_setting('app.workspace_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION osint.is_workspace_member(p_workspace_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, osint
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM osint.workspace_members AS wm
        WHERE wm.workspace_id = p_workspace_id
          AND wm.user_id = p_user_id
    )
$$;

CREATE OR REPLACE FUNCTION osint.is_workspace_admin(p_workspace_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, osint
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM osint.workspace_members AS wm
        WHERE wm.workspace_id = p_workspace_id
          AND wm.user_id = p_user_id
          AND wm.role IN ('owner', 'admin')
    )
$$;

REVOKE ALL ON FUNCTION osint.request_user_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION osint.request_workspace_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION osint.is_workspace_member(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION osint.is_workspace_admin(uuid, uuid) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION osint.request_user_id() TO satory_app;
GRANT EXECUTE ON FUNCTION osint.request_workspace_id() TO satory_app;
GRANT EXECUTE ON FUNCTION osint.is_workspace_member(uuid, uuid) TO satory_app;
GRANT EXECUTE ON FUNCTION osint.is_workspace_admin(uuid, uuid) TO satory_app;

GRANT USAGE ON SCHEMA osint TO satory_app;
GRANT SELECT ON ALL TABLES IN SCHEMA osint TO satory_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA osint TO satory_app;

ALTER TABLE osint.app_users ENABLE ROW LEVEL SECURITY;
CREATE POLICY app_users_self ON osint.app_users
    USING (id = osint.request_user_id())
    WITH CHECK (id = osint.request_user_id());

ALTER TABLE osint.workspaces ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspaces_read ON osint.workspaces
    FOR SELECT
    USING (
        id = osint.request_workspace_id()
        AND (
            owner_user_id = osint.request_user_id()
            OR osint.is_workspace_member(id, osint.request_user_id())
        )
    );
CREATE POLICY workspaces_create ON osint.workspaces
    FOR INSERT
    WITH CHECK (
        id = osint.request_workspace_id()
        AND owner_user_id = osint.request_user_id()
    );
CREATE POLICY workspaces_update ON osint.workspaces
    FOR UPDATE
    USING (
        id = osint.request_workspace_id()
        AND osint.is_workspace_admin(id, osint.request_user_id())
    )
    WITH CHECK (
        id = osint.request_workspace_id()
        AND osint.is_workspace_admin(id, osint.request_user_id())
    );

ALTER TABLE osint.workspace_members ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_members_read ON osint.workspace_members
    FOR SELECT
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
    );
CREATE POLICY workspace_members_create ON osint.workspace_members
    FOR INSERT
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND (
            (
                user_id = osint.request_user_id()
                AND EXISTS (
                    SELECT 1 FROM osint.workspaces AS w
                    WHERE w.id = workspace_id
                      AND w.owner_user_id = osint.request_user_id()
                )
            )
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    );
CREATE POLICY workspace_members_admin_update ON osint.workspace_members
    FOR UPDATE
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_admin(workspace_id, osint.request_user_id())
    )
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_admin(workspace_id, osint.request_user_id())
    );
CREATE POLICY workspace_members_admin_delete ON osint.workspace_members
    FOR DELETE
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_admin(workspace_id, osint.request_user_id())
    );

ALTER TABLE osint.audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_log_read ON osint.audit_log
    FOR SELECT
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
    );
CREATE POLICY audit_log_append ON osint.audit_log
    FOR INSERT
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND actor_user_id = osint.request_user_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
    );

ALTER TABLE osint.review_tasks ENABLE ROW LEVEL SECURITY;
CREATE POLICY review_tasks_assigned_user ON osint.review_tasks
    FOR SELECT
    USING (assigned_user_id = osint.request_user_id());

ALTER TABLE osint.monitoring_rules ENABLE ROW LEVEL SECURITY;
CREATE POLICY monitoring_rules_read ON osint.monitoring_rules
    FOR SELECT
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
    );
CREATE POLICY monitoring_rules_create ON osint.monitoring_rules
    FOR INSERT
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND created_by = osint.request_user_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
    );
CREATE POLICY monitoring_rules_update ON osint.monitoring_rules
    FOR UPDATE
    USING (
        workspace_id = osint.request_workspace_id()
        AND (
            created_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    )
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND (
            created_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    );
CREATE POLICY monitoring_rules_delete ON osint.monitoring_rules
    FOR DELETE
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_admin(workspace_id, osint.request_user_id())
    );

ALTER TABLE osint.monitoring_subscriptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY monitoring_subscriptions_self ON osint.monitoring_subscriptions
    FOR ALL
    USING (
        user_id = osint.request_user_id()
        AND EXISTS (
            SELECT 1 FROM osint.monitoring_rules AS mr
            WHERE mr.id = rule_id
              AND mr.workspace_id = osint.request_workspace_id()
        )
    )
    WITH CHECK (
        user_id = osint.request_user_id()
        AND EXISTS (
            SELECT 1 FROM osint.monitoring_rules AS mr
            WHERE mr.id = rule_id
              AND mr.workspace_id = osint.request_workspace_id()
        )
    );

ALTER TABLE osint.change_detections ENABLE ROW LEVEL SECURITY;
CREATE POLICY change_detections_workspace_read ON osint.change_detections
    FOR SELECT
    USING (
        rule_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM osint.monitoring_rules AS mr
            WHERE mr.id = rule_id
              AND mr.workspace_id = osint.request_workspace_id()
        )
    );

ALTER TABLE osint.alert_deliveries ENABLE ROW LEVEL SECURITY;
CREATE POLICY alert_deliveries_self ON osint.alert_deliveries
    FOR SELECT
    USING (user_id = osint.request_user_id());
 ALTER TABLE osint.alerts ENABLE ROW LEVEL SECURITY;
CREATE POLICY alerts_delivered_to_user ON osint.alerts
    FOR SELECT
    USING (
        EXISTS (
            SELECT 1 FROM osint.alert_deliveries AS ad
            WHERE ad.alert_id = alerts.id
              AND ad.user_id = osint.request_user_id()
        )
    );

ALTER TABLE osint.research_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY research_runs_workspace_access ON osint.research_runs
    FOR ALL
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    )
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    );

ALTER TABLE osint.research_steps ENABLE ROW LEVEL SECURITY;
CREATE POLICY research_steps_parent_access ON osint.research_steps
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.research_evidence ENABLE ROW LEVEL SECURITY;
CREATE POLICY research_evidence_parent_access ON osint.research_evidence
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.research_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY research_reports_parent_access ON osint.research_reports
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.research_runs AS rr
            WHERE rr.id = research_run_id
              AND rr.workspace_id = osint.request_workspace_id()
              AND (
                  rr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(rr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.scenario_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY scenario_runs_workspace_access ON osint.scenario_runs
    FOR ALL
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    )
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    );

ALTER TABLE osint.scenario_assumptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY scenario_assumptions_parent_access ON osint.scenario_assumptions
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.scenario_runs AS sr
            WHERE sr.id = scenario_run_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.scenario_runs AS sr
            WHERE sr.id = scenario_run_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.scenario_outputs ENABLE ROW LEVEL SECURITY;
CREATE POLICY scenario_outputs_parent_access ON osint.scenario_outputs
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.scenario_runs AS sr
            WHERE sr.id = scenario_run_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.scenario_runs AS sr
            WHERE sr.id = scenario_run_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.scenario_output_evidence ENABLE ROW LEVEL SECURITY;
CREATE POLICY scenario_output_evidence_parent_access ON osint.scenario_output_evidence
    FOR ALL
    USING (
        EXISTS (
            SELECT 1
            FROM osint.scenario_outputs AS so
            JOIN osint.scenario_runs AS sr ON sr.id = so.scenario_run_id
            WHERE so.id = scenario_output_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM osint.scenario_outputs AS so
            JOIN osint.scenario_runs AS sr ON sr.id = so.scenario_run_id
            WHERE so.id = scenario_output_id
              AND sr.workspace_id = osint.request_workspace_id()
              AND (
                  sr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(sr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.planning_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY planning_runs_workspace_access ON osint.planning_runs
    FOR ALL
    USING (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    )
    WITH CHECK (
        workspace_id = osint.request_workspace_id()
        AND osint.is_workspace_member(workspace_id, osint.request_user_id())
        AND (
            requested_by = osint.request_user_id()
            OR osint.is_workspace_admin(workspace_id, osint.request_user_id())
        )
    );

ALTER TABLE osint.planning_options ENABLE ROW LEVEL SECURITY;
CREATE POLICY planning_options_parent_access ON osint.planning_options
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM osint.planning_runs AS pr
            WHERE pr.id = planning_run_id
              AND pr.workspace_id = osint.request_workspace_id()
              AND (
                  pr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(pr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM osint.planning_runs AS pr
            WHERE pr.id = planning_run_id
              AND pr.workspace_id = osint.request_workspace_id()
              AND (
                  pr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(pr.workspace_id, osint.request_user_id())
              )
        )
    );

ALTER TABLE osint.planning_evaluations ENABLE ROW LEVEL SECURITY;
CREATE POLICY planning_evaluations_parent_access ON osint.planning_evaluations
    FOR ALL
    USING (
        EXISTS (
            SELECT 1
            FROM osint.planning_options AS po
            JOIN osint.planning_runs AS pr ON pr.id = po.planning_run_id
            WHERE po.id = planning_option_id
              AND pr.workspace_id = osint.request_workspace_id()
              AND (
                  pr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(pr.workspace_id, osint.request_user_id())
              )
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM osint.planning_options AS po
            JOIN osint.planning_runs AS pr ON pr.id = po.planning_run_id
            WHERE po.id = planning_option_id
              AND pr.workspace_id = osint.request_workspace_id()
              AND (
                  pr.requested_by = osint.request_user_id()
                  OR osint.is_workspace_admin(pr.workspace_id, osint.request_user_id())
              )
        )
    );

GRANT INSERT, UPDATE ON osint.app_users TO satory_app;
GRANT SELECT, INSERT, UPDATE ON osint.workspaces TO satory_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON osint.workspace_members TO satory_app;
GRANT INSERT ON osint.audit_log TO satory_app;
GRANT SELECT ON osint.review_tasks, osint.change_detections, osint.alerts TO satory_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    osint.monitoring_rules,
    osint.monitoring_subscriptions,
    osint.research_runs,
    osint.research_steps,
    osint.research_evidence,
    osint.research_reports,
    osint.scenario_runs,
    osint.scenario_assumptions,
    osint.scenario_outputs,
    osint.scenario_output_evidence,
    osint.planning_runs,
    osint.planning_options,
    osint.planning_evaluations
TO satory_app;
 """

def upgrade() -> None:
    op.get_bind().exec_driver_sql(RLS_SQL)


def downgrade() -> None:
    raise RuntimeError(
        "The workspace RLS migration is security-critical. Roll back by restoring a "
        "verified backup and applying a reviewed forward migration."
    )

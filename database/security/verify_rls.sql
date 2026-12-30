DO $$
DECLARE
    app_is_superuser boolean;
    app_bypasses_rls boolean;
BEGIN
    SELECT rolsuper, rolbypassrls
    INTO app_is_superuser, app_bypasses_rls
    FROM pg_roles
    WHERE rolname = 'satory_app';

    IF app_is_superuser IS DISTINCT FROM false OR app_bypasses_rls IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'satory_app must be a non-superuser without BYPASSRLS';
    END IF;
END
$$;

BEGIN;

INSERT INTO osint.app_users (id, external_subject, display_name)
VALUES
    ('00000000-0000-4000-8000-000000000001', 'rls-test-user-1', 'RLS test user 1'),
    ('00000000-0000-4000-8000-000000000002', 'rls-test-user-2', 'RLS test user 2');

INSERT INTO osint.workspaces (id, name, workspace_type, owner_user_id)
VALUES ('00000000-0000-4000-8000-000000000010', 'RLS test workspace', 'team',
        '00000000-0000-4000-8000-000000000001');

INSERT INTO osint.workspace_members (workspace_id, user_id, role)
VALUES
    ('00000000-0000-4000-8000-000000000010', '00000000-0000-4000-8000-000000000001', 'owner'),
    ('00000000-0000-4000-8000-000000000010', '00000000-0000-4000-8000-000000000002', 'analyst');

INSERT INTO osint.research_runs (
    id, workspace_id, requested_by, question, scope, depth, methodology_version
)
VALUES (
    '00000000-0000-4000-8000-000000000020',
    '00000000-0000-4000-8000-000000000010',
    '00000000-0000-4000-8000-000000000001',
    'RLS isolation test',
    '{}'::jsonb,
    'basic',
    'test'
);

INSERT INTO osint.alerts (id, title, importance)
VALUES
    ('00000000-0000-4000-8000-000000000030', 'Alert for user 1', 1),
    ('00000000-0000-4000-8000-000000000031', 'Alert for user 2', 1);

INSERT INTO osint.alert_deliveries (alert_id, user_id, channel, scheduled_at)
VALUES
    ('00000000-0000-4000-8000-000000000030', '00000000-0000-4000-8000-000000000001', 'test', now()),
    ('00000000-0000-4000-8000-000000000031', '00000000-0000-4000-8000-000000000002', 'test', now());


INSERT INTO osint.ai_provider_credentials (
    id, user_id, workspace_id, provider_id, ciphertext, nonce, key_last_four, created_by
)
VALUES
    (
        '00000000-0000-4000-8000-000000000040',
        '00000000-0000-4000-8000-000000000001',
        NULL,
        'nvidia',
        decode(repeat('a5', 16), 'hex'),
        decode(repeat('01', 12), 'hex'),
        'u001',
        '00000000-0000-4000-8000-000000000001'
    ),
    (
        '00000000-0000-4000-8000-000000000041',
        '00000000-0000-4000-8000-000000000002',
        NULL,
        'nvidia',
        decode(repeat('a5', 16), 'hex'),
        decode(repeat('02', 12), 'hex'),
        'u002',
        '00000000-0000-4000-8000-000000000002'
    ),
    (
        '00000000-0000-4000-8000-000000000042',
        NULL,
        '00000000-0000-4000-8000-000000000010',
        'openai',
        decode(repeat('a5', 16), 'hex'),
        decode(repeat('03', 12), 'hex'),
        'team',
        '00000000-0000-4000-8000-000000000001'
    );

SET LOCAL ROLE satory_app;

DO $auth$
DECLARE
    resolved_user_id uuid;
BEGIN
    SELECT osint.resolve_user_id('rls-test-user-2') INTO resolved_user_id;
    IF resolved_user_id <> '00000000-0000-4000-8000-000000000002'::uuid THEN
        RAISE EXCEPTION 'OIDC subject resolver returned an unexpected user id';
    END IF;
END
$auth$;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000000002', true);
SELECT set_config('app.workspace_id', '00000000-0000-4000-8000-000000000010', true);

DO $$
DECLARE
    visible_workspace_count integer;
    visible_member_count integer;
    visible_research_count integer;
    visible_alert_count integer;
    visible_credential_count integer;
BEGIN
    SELECT count(*) INTO visible_workspace_count FROM osint.workspaces;
    SELECT count(*) INTO visible_member_count FROM osint.workspace_members;
    SELECT count(*) INTO visible_research_count FROM osint.research_runs;
    SELECT count(*) INTO visible_alert_count FROM osint.alerts;
    SELECT count(*) INTO visible_credential_count FROM osint.ai_provider_credentials;

    IF visible_workspace_count <> 1 THEN
        RAISE EXCEPTION 'Expected one visible workspace, found %', visible_workspace_count;
    END IF;
    IF visible_member_count <> 2 THEN
        RAISE EXCEPTION 'Expected two visible workspace members, found %', visible_member_count;
    END IF;
    IF visible_research_count <> 0 THEN
        RAISE EXCEPTION
            'Analyst must not see another member research run; found %',
            visible_research_count;
    END IF;
    IF visible_alert_count <> 1 OR NOT EXISTS (
        SELECT 1 FROM osint.alerts
        WHERE id = '00000000-0000-4000-8000-000000000031'
    ) THEN
        RAISE EXCEPTION
            'Analyst should see only their own delivered alert; found %',
            visible_alert_count;
    END IF;

    IF visible_credential_count <> 2 OR EXISTS (
        SELECT 1 FROM osint.ai_provider_credentials
        WHERE id = '00000000-0000-4000-8000-000000000040'
    ) THEN
        RAISE EXCEPTION 'Analyst must see their own and shared AI keys only; found %',
            visible_credential_count;
    END IF;

    UPDATE osint.ai_provider_credentials
    SET key_last_four = '9999'
    WHERE id = '00000000-0000-4000-8000-000000000042';
    IF NOT EXISTS (
        SELECT 1 FROM osint.ai_provider_credentials
        WHERE id = '00000000-0000-4000-8000-000000000042'
          AND key_last_four = 'team'
    ) THEN
        RAISE EXCEPTION 'Workspace analyst must not update shared AI credentials';
    END IF;

    BEGIN
        INSERT INTO osint.ai_provider_credentials (
            user_id, workspace_id, provider_id, ciphertext, nonce,
            key_last_four, created_by
        )
        VALUES (
            NULL,
            '00000000-0000-4000-8000-000000000010',
            'blocked',
            decode(repeat('a5', 16), 'hex'),
            decode(repeat('04', 12), 'hex'),
            'nope',
            '00000000-0000-4000-8000-000000000002'
        );
        RAISE EXCEPTION 'Workspace analyst unexpectedly inserted a shared AI key';
    EXCEPTION
        WHEN insufficient_privilege THEN NULL;
    END;

END
$$;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000000001', true);

DO $$
DECLARE
    visible_research_count integer;
    visible_alert_count integer;
    visible_credential_count integer;
BEGIN
    SELECT count(*) INTO visible_research_count FROM osint.research_runs;
    SELECT count(*) INTO visible_alert_count FROM osint.alerts;
    SELECT count(*) INTO visible_credential_count FROM osint.ai_provider_credentials;
    IF visible_research_count <> 1 THEN
        RAISE EXCEPTION 'Research owner should see one run, found %', visible_research_count;
    END IF;
    IF visible_alert_count <> 1 OR NOT EXISTS (
        SELECT 1 FROM osint.alerts
        WHERE id = '00000000-0000-4000-8000-000000000030'
    ) THEN
        RAISE EXCEPTION
            'Research owner should see only their own delivered alert; found %',
            visible_alert_count;
    END IF;

    IF visible_credential_count <> 2 OR EXISTS (
        SELECT 1 FROM osint.ai_provider_credentials
        WHERE id = '00000000-0000-4000-8000-000000000041'
    ) THEN
        RAISE EXCEPTION 'Workspace owner must not see another user personal AI key';
    END IF;

    UPDATE osint.ai_provider_credentials
    SET key_last_four = 'ownr'
    WHERE id = '00000000-0000-4000-8000-000000000042';
    IF NOT EXISTS (
        SELECT 1 FROM osint.ai_provider_credentials
        WHERE id = '00000000-0000-4000-8000-000000000042'
          AND key_last_four = 'ownr'
    ) THEN
        RAISE EXCEPTION 'Workspace owner should be able to rotate shared AI credentials';
    END IF;
END
$$;

RESET ROLE;
ROLLBACK;

SELECT 'RLS isolation checks passed' AS result;

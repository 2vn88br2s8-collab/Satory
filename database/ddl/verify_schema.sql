DO $$
DECLARE
    table_count integer;
    required_extension text;
BEGIN
    FOREACH required_extension IN ARRAY ARRAY[
        'pgcrypto', 'postgis', 'vector', 'pg_trgm', 'btree_gist'
    ]
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_extension WHERE extname = required_extension
        ) THEN
            RAISE EXCEPTION 'Required extension is missing: %', required_extension;
        END IF;
    END LOOP;

    SELECT count(*) INTO table_count
    FROM pg_tables
    WHERE schemaname = 'osint';

    IF table_count < 87 THEN
        RAISE EXCEPTION 'Expected at least 87 tables in schema osint, found %', table_count;
    END IF;


    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'osint' AND table_name = 'datasets'
          AND column_name = 'external_code'
    ) THEN
        RAISE EXCEPTION 'Statistical dataset external_code column is missing';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'osint' AND table_name = 'observations'
          AND column_name = 'external_key'
    ) OR NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'osint' AND table_name = 'observations'
          AND column_name = 'metadata'
    ) THEN
        RAISE EXCEPTION 'Statistical observation provenance columns are missing';
    END IF;

    IF to_regclass('osint.observation_dimensions') IS NULL THEN
        RAISE EXCEPTION 'Statistical observation_dimensions table is missing';
    END IF;

    IF to_regclass('osint.uq_datasets_source_external_code') IS NULL
       OR to_regclass('osint.uq_observations_version_external_key') IS NULL
       OR to_regclass('osint.uq_places_country_code') IS NULL THEN
        RAISE EXCEPTION 'Statistical idempotency indexes are missing';
    END IF;

    IF NOT has_table_privilege('satory_worker', 'osint.observation_dimensions', 'INSERT')
       OR NOT has_table_privilege('satory_worker', 'osint.observations', 'INSERT') THEN
        RAISE EXCEPTION 'Worker lacks statistical persistence privileges';
    END IF;

    IF to_regclass('osint.ai_provider_credentials') IS NULL THEN
        RAISE EXCEPTION 'Encrypted AI provider credential table is missing';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_class AS relation
        JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
        WHERE schema.nspname = 'osint'
          AND relation.relname = 'ai_provider_credentials'
          AND relation.relrowsecurity
          AND relation.relforcerowsecurity
    ) THEN
        RAISE EXCEPTION 'AI provider credentials must enforce row-level security';
    END IF;

    IF NOT has_table_privilege(
        'satory_app', 'osint.ai_provider_credentials', 'SELECT,INSERT,UPDATE,DELETE'
    ) THEN
        RAISE EXCEPTION 'Application role lacks AI credential management privileges';
    END IF;

    RAISE NOTICE 'Satori schema check passed: % tables; required extensions present.', table_count;
END
$$;

SELECT
    (SELECT count(*) FROM pg_tables WHERE schemaname = 'osint') AS tables,
    (SELECT count(*) FROM pg_indexes WHERE schemaname = 'osint') AS indexes,
    (SELECT count(*) FROM information_schema.triggers WHERE trigger_schema = 'osint') AS triggers;

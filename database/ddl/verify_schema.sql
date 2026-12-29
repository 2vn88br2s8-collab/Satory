DO $$
DECLARE
    table_count integer;
    required_extension text;
BEGIN
    FOREACH required_extension IN ARRAY ARRAY['pgcrypto', 'postgis', 'vector', 'pg_trgm', 'btree_gist']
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

    RAISE NOTICE 'Satory schema check passed: % tables; required extensions present.', table_count;
END
$$;

SELECT
    (SELECT count(*) FROM pg_tables WHERE schemaname = 'osint') AS tables,
    (SELECT count(*) FROM pg_indexes WHERE schemaname = 'osint') AS indexes,
    (SELECT count(*) FROM information_schema.triggers WHERE trigger_schema = 'osint') AS triggers;

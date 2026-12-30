INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000100',
    'Satory CI RSS integration source',
    'news',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000101',
    '00000000-0000-4000-8000-000000000100',
    'https://ci.invalid/satory-feed.xml',
    'rss',
    'rss',
    true,
    '{}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000100',
    'https://ci.invalid/terms',
    '{"allow_raw_feed_storage": true, "allow_full_text_storage": false, "max_retention_days": 365}'::jsonb,
    '{"republish_full_text": false, "republish_summary": false, "link_to_source": true}'::jsonb,
    'not_applicable',
    now(),
    now()
);

-- An enabled but unreviewed source must never be scheduled.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000110',
    'Satory CI unreviewed source',
    'news',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled
)
VALUES (
    '00000000-0000-4000-8000-000000000111',
    '00000000-0000-4000-8000-000000000110',
    'https://ci.invalid/unreviewed-feed.xml',
    'rss',
    'rss',
    true
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only fixture for approved article-fetch policy gates.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000120',
    'Satory CI approved article source',
    'news',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled
)
VALUES (
    '00000000-0000-4000-8000-000000000121',
    '00000000-0000-4000-8000-000000000120',
    'https://article.ci.invalid/feed.xml',
    'rss',
    'rss',
    true
)
ON CONFLICT (id) DO NOTHING;

-- An expired reviewed policy remains in history to test execution-time staleness.
INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from, valid_to
)
VALUES (
    '00000000-0000-4000-8000-000000000122',
    '00000000-0000-4000-8000-000000000120',
    'https://article.ci.invalid/terms',
    '{"allow_raw_feed_storage": true, "allow_full_text_storage": true, "allowed_content_hosts": ["article.ci.invalid"]}'::jsonb,
    '{"link_to_source": true}'::jsonb,
    'allow',
    now() - interval '2 days',
    now() - interval '3 days',
    now() - interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000123',
    '00000000-0000-4000-8000-000000000120',
    'https://article.ci.invalid/terms',
    '{"allow_raw_feed_storage": true, "allow_full_text_storage": true, "allowed_content_hosts": ["article.ci.invalid"]}'::jsonb,
    '{"link_to_source": true, "republish_full_text": true}'::jsonb,
    'allow',
    now(),
    now() - interval '1 day'
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only GeoJSON point source for event materialization and map tests.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000140',
    'Satory CI GeoJSON map source',
    'news',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000141',
    '00000000-0000-4000-8000-000000000140',
    'https://ci.invalid/geo.json',
    'rest',
    'geojson',
    true,
    '{}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000143',
    '00000000-0000-4000-8000-000000000140',
    'https://ci.invalid/alerts/active',
    'rest',
    'geojson',
    true,
    '{"coverage":"synthetic NWS polygon fixture"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000142',
    '00000000-0000-4000-8000-000000000140',
    'https://ci.invalid/geo-terms',
    '{"allow_raw_feed_storage": true, "allow_full_text_storage": false, "max_retention_days": 365}'::jsonb,
    '{"republish_full_text": false, "republish_summary": true, "link_to_source": true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only World Bank statistical endpoint with an approved storage policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000160',
    'Satory CI World Bank statistics source',
    'statistics',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000161',
    '00000000-0000-4000-8000-000000000160',
    'https://api.worldbank.org/v2/country/all/indicator/SP.POP.TOTL',
    'rest',
    'worldbank_json',
    true,
    interval '1 day',
    '{"country":"all","indicators":"SP.POP.TOTL","dataset_external_code":"WDI","dataset_name":"World Development Indicators"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000162',
    '00000000-0000-4000-8000-000000000160',
    'https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only Eurostat JSON-stat source with approved storage policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000170',
    'Satory CI Eurostat statistics source',
    'statistics',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000171',
    '00000000-0000-4000-8000-000000000170',
    'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_gdp',
    'rest',
    'eurostat_jsonstat',
    true,
    interval '1 day',
    '{"dataset_code":"nama_10_gdp","filters":{"geo":"DE","time":"2024"},"language":"EN"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000172',
    '00000000-0000-4000-8000-000000000170',
    'https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-introduction',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only UNdata SDMX CSV source with approved storage policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000180',
    'Satory CI UNdata statistics source',
    'statistics',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000181',
    '00000000-0000-4000-8000-000000000180',
    'https://data.un.org/legacy/ws/rest/data/UNSD,DF_TEST,1.0/A.DE+FR.SP.POP.TOTL.PS/',
    'rest',
    'undata_sdmx_csv',
    true,
    interval '1 day',
    '{"dataflow_id":"UNSD,DF_TEST,1.0","series_key":"A.DE+FR.SP.POP.TOTL.PS","dataset_name":"Synthetic UNdata fixture","start_period":"2020","end_period":"2024"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000182',
    '00000000-0000-4000-8000-000000000180',
    'https://data.un.org/Host.aspx?Content=API',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only OECD SDMX CSV source with approved storage policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000190',
    'Satory CI OECD statistics source',
    'statistics',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000191',
    '00000000-0000-4000-8000-000000000190',
    'https://sdmx.oecd.org/public/rest/data/OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0/A.DE+FR..',
    'rest',
    'oecd_sdmx_csv',
    true,
    interval '1 day',
    '{"dataflow_ref":"OECD.SDD.NAD,DSD_TEST@DF_TEST,1.0","series_key":"A.DE+FR..","start_period":"2020","end_period":"2024"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000192',
    '00000000-0000-4000-8000-000000000190',
    'https://www.oecd.org/en/data/insights/data-explainers/2024/09/api.html',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only FRED API v2 release source with approved synthetic storage policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000200',
    'Satory CI FRED statistics source',
    'statistics',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000201',
    '00000000-0000-4000-8000-000000000200',
    'https://api.stlouisfed.org/fred/v2/release/observations',
    'rest',
    'fred_v2_release_json',
    true,
    interval '1 day',
    '{"release_id":18,"dataset_name":"Synthetic FRED release"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000202',
    '00000000-0000-4000-8000-000000000200',
    'https://fred.stlouisfed.org/docs/api/terms_of_use.html',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;


-- Isolated CI-only CKAN catalog source with approved metadata snapshot policy.
INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000720',
    'Satory CI CKAN catalog source',
    'catalog',
    'active'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    is_enabled, poll_interval, config
)
VALUES (
    '00000000-0000-4000-8000-000000000721',
    '00000000-0000-4000-8000-000000000720',
    'https://data.gov.uk/api/3/action/package_search',
    'rest',
    'ckan_catalog_json',
    true,
    interval '1 day',
    '{"query":"statistics","rows":10,"max_pages":2}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000722',
    '00000000-0000-4000-8000-000000000720',
    'https://guidance.data.gov.uk/get_data/api_documentation/',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":30}'::jsonb,
    '{"republish_full_text":false,"republish_summary":false,"link_to_source":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;

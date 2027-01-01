INSERT INTO osint.sources (id, name, source_type, status)
VALUES (
    '00000000-0000-4000-8000-000000000100',
    'Satori CI RSS integration source',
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
    'Satori CI unreviewed source',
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
    'Satori CI approved article source',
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
    'Satori CI GeoJSON map source',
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

-- Synthetic World Bank endpoint for policy-gated statistics persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000124',
    '00000000-0000-4000-8000-000000000120',
    'https://api.worldbank.org/v2/country/all/indicator/SP.POP.TOTL',
    'rest',
    'worldbank_json',
    true,
    '{"indicators":"SP.POP.TOTL","country":"all","dataset_external_code":"WDI-CI","dataset_name":"World Development Indicators CI"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- Synthetic CKAN endpoint for catalog persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000125',
    '00000000-0000-4000-8000-000000000120',
    'https://data.gov.uk/api/3/action/package_search',
    'rest',
    'ckan_catalog_json',
    true,
    '{"query":"*:*","rows":1,"max_pages":1}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- Synthetic Eurostat JSON-stat endpoint for statistics persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000126',
    '00000000-0000-4000-8000-000000000120',
    'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/ci_nama_gdp',
    'rest',
    'eurostat_jsonstat',
    true,
    '{"dataset_code":"ci_nama_gdp","filters":{},"language":"EN"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- Synthetic FRED release endpoint for statistics persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000129',
    '00000000-0000-4000-8000-000000000120',
    'https://api.stlouisfed.org/fred/v2/release/observations',
    'rest',
    'fred_v2_release_json',
    true,
    '{"release_id":52,"dataset_name":"FRED CI Employment Situation"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- Synthetic IMF SDMX 3.0 endpoint for normalized observation persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000130',
    '00000000-0000-4000-8000-000000000120',
    'https://api.imf.org/external/sdmx/3.0/data/dataflow/IMF.STA/CPI/+/USA.CPI._T.IX.M',
    'rest',
    'imf_sdmx3_json',
    true,
    '{"agency":"IMF.STA","dataflow_id":"CPI","series_key":"USA.CPI._T.IX.M","indicator_dimension":"INDEX_TYPE","country_dimension":"COUNTRY","dataset_name":"IMF CI Consumer Prices"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

-- Synthetic OECD and UNdata endpoints for shared SDMX persistence integration.
INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format, is_enabled, config
)
VALUES
(
    '00000000-0000-4000-8000-000000000127',
    '00000000-0000-4000-8000-000000000120',
    'https://sdmx.oecd.org/public/rest/data/OECD.CI,DSD_TEST,1.0/A.DE',
    'rest',
    'oecd_sdmx_csv',
    true,
    '{"dataflow_ref":"OECD.CI,DSD_TEST,1.0","series_key":"A.DE","dataset_name":"OECD CI"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000128',
    '00000000-0000-4000-8000-000000000120',
    'https://data.un.org/legacy/ws/rest/data/CI.TEST',
    'rest',
    'undata_sdmx_csv',
    true,
    '{"dataflow_id":"CI.TEST","series_key":"A.DE","dataset_name":"UNdata CI"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

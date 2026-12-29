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

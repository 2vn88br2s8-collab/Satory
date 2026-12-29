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

-- Official open-data source starters. USGS and GDACS remain disabled candidates pending
-- explicit terms/policy review; the NWS API is enabled under its published open-data terms.

INSERT INTO osint.sources (
    id, name, source_type, status, country_code, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES
(
    '00000000-0000-4000-8000-000000000201',
    'US National Weather Service — Active Alerts',
    'emergency_alerts',
    'active',
    'US',
    'en',
    '{"scope":"national","country_code":"US"}'::jsonb,
    ARRAY['weather','emergency_alerts','warnings','advisories'],
    interval '60 seconds'
),
(
    '00000000-0000-4000-8000-000000000204',
    'USGS Earthquake Feeds — All earthquakes, past hour',
    'natural_hazard',
    'candidate',
    NULL,
    'en',
    '{"scope":"global"}'::jsonb,
    ARRAY['earthquakes','natural_hazards'],
    interval '60 seconds'
),
(
    '00000000-0000-4000-8000-000000000206',
    'GDACS — Global disaster alerts, last 24 hours',
    'natural_hazard',
    'candidate',
    NULL,
    'en',
    '{"scope":"global"}'::jsonb,
    ARRAY['earthquakes','cyclones','floods','disaster_alerts'],
    interval '6 minutes'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES
(
    '00000000-0000-4000-8000-000000000202',
    '00000000-0000-4000-8000-000000000201',
    'https://api.weather.gov/alerts/active.atom?region_type=land',
    'atom',
    'atom',
    1,
    1440,
    interval '60 seconds',
    true,
    '{"user_agent_required":true,"coverage":"US land alerts"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000205',
    '00000000-0000-4000-8000-000000000204',
    'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.atom',
    'atom',
    'atom',
    1,
    1440,
    interval '60 seconds',
    false,
    '{"feed_window":"past hour","status_note":"candidate; policy review required"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000207',
    '00000000-0000-4000-8000-000000000206',
    'https://www.gdacs.org/xml/rss_24h.xml',
    'rss',
    'rss',
    1,
    240,
    interval '6 minutes',
    false,
    '{"feed_window":"past 24 hours","status_note":"candidate; policy review required"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_policy_versions (
    id, source_id, terms_url, retention_policy, redistribution_policy,
    robots_policy, reviewed_at, valid_from
)
VALUES (
    '00000000-0000-4000-8000-000000000203',
    '00000000-0000-4000-8000-000000000201',
    'https://www.weather.gov/documentation/services-web-alerts',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":365}'::jsonb,
    '{"republish_full_text":false,"republish_summary":true,"link_to_source":true,"attribution_required":true}'::jsonb,
    'not_applicable',
    now(),
    now()
)
ON CONFLICT (id) DO NOTHING;

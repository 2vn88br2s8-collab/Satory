-- Official open-data source starters. NWS alerts and USGS earthquakes are enabled under
-- their published terms; GDACS, NASA EONET and NASA FIRMS remain disabled candidates pending review.

INSERT INTO osint.sources (
    id, name, source_type, status, country_code, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES
(
    '00000000-0000-4000-8000-000000000201',
    'US National Weather Service — Active Alerts',
    'emergency_alerts', 'active', 'US', 'en',
    '{"scope":"national","country_code":"US"}'::jsonb,
    ARRAY['weather','emergency_alerts','warnings','advisories'],
    interval '60 seconds'
),
(
    '00000000-0000-4000-8000-000000000204',
    'USGS Earthquake Feeds — Global',
    'natural_hazard', 'active', NULL, 'en',
    '{"scope":"global"}'::jsonb,
    ARRAY['earthquakes','natural_hazards'],
    interval '60 seconds'
),
(
    '00000000-0000-4000-8000-000000000206',
    'GDACS — Global disaster alerts, last 24 hours',
    'natural_hazard', 'candidate', NULL, 'en',
    '{"scope":"global"}'::jsonb,
    ARRAY['earthquakes','cyclones','floods','disaster_alerts'],
    interval '6 minutes'
),
(
    '00000000-0000-4000-8000-000000000220',
    'NASA EONET — Global natural events',
    'natural_hazard', 'candidate', NULL, 'en',
    '{"scope":"global"}'::jsonb,
    ARRAY['wildfires','severe_storms','volcanoes','floods','droughts','ice'],
    interval '15 minutes'
),
(
    '00000000-0000-4000-8000-000000000230',
    'NASA FIRMS — Global satellite fire detections',
    'natural_hazard', 'candidate', NULL, 'en',
    '{"scope":"global","coverage_note":"Satellite thermal anomalies; not confirmed fires"}'::jsonb,
    ARRAY['wildfires','thermal_anomalies','satellite_observations'],
    interval '6 minutes'
),
(
    '00000000-0000-4000-8000-000000000240',
    'Ukraine — MeteoAlarm official CAP weather warnings',
    'emergency_alerts', 'candidate', 'UA', 'uk',
    '{"scope":"national","country_code":"UA","hazards":["weather"]}'::jsonb,
    ARRAY['weather','emergency_alerts','warnings','CAP'],
    interval '5 minutes'
)
ON CONFLICT (id) DO UPDATE SET
    status = EXCLUDED.status,
    expected_interval = EXCLUDED.expected_interval,
    coverage_geography = EXCLUDED.coverage_geography,
    coverage_topics = EXCLUDED.coverage_topics;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES
(
    '00000000-0000-4000-8000-000000000202',
    '00000000-0000-4000-8000-000000000201',
    'https://api.weather.gov/alerts/active.atom?region_type=land',
    'atom', 'atom', 1, 1440, interval '60 seconds', true,
    '{"user_agent_required":true,"coverage":"US land alerts"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000211',
    '00000000-0000-4000-8000-000000000201',
    'https://api.weather.gov/alerts/active',
    'rest', 'geojson', 1, 1440, interval '60 seconds', true,
    '{"user_agent_required":true,"coverage":"US land alert polygons","geometry":"Polygon/MultiPolygon"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000205',
    '00000000-0000-4000-8000-000000000204',
    'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson',
    'rest', 'geojson', 1, 1440, interval '60 seconds', true,
    '{"feed_window":"past hour","adapter":"geojson"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000209',
    '00000000-0000-4000-8000-000000000204',
    'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.geojson',
    'rest', 'geojson', 1, 288, interval '5 minutes', true,
    '{"feed_window":"past day","selection":"significant","adapter":"geojson"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000210',
    '00000000-0000-4000-8000-000000000204',
    'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson',
    'rest', 'geojson', 1, 288, interval '5 minutes', true,
    '{"feed_window":"past day","minimum_magnitude":4.5,"adapter":"geojson"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000207',
    '00000000-0000-4000-8000-000000000206',
    'https://www.gdacs.org/xml/rss_24h.xml',
    'rss', 'rss', 1, 240, interval '6 minutes', false,
    '{"feed_window":"past 24 hours","status_note":"candidate; policy review required"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000221',
    '00000000-0000-4000-8000-000000000220',
    'https://eonet.gsfc.nasa.gov/api/v3/events/geojson?status=open',
    'rest', 'geojson', 1, 96, interval '15 minutes', false,
    '{"provider":"NASA EONET v3","coverage":"global curated natural events","status_note":"candidate; licence and retention review required"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000231',
    '00000000-0000-4000-8000-000000000230',
    'https://firms.modaps.eosdis.nasa.gov/api/area/csv',
    'rest', 'firms_csv', 1, 240, interval '6 minutes', false,
    '{"product":"VIIRS_NOAA20_NRT","area":"world","days":1,"max_rows":120000,"status_note":"candidate; requires SATORY_FIRMS_MAP_KEY and terms/retention review"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000241',
    '00000000-0000-4000-8000-000000000240',
    'https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-ukraine',
    'atom', 'atom', 1, 288, interval '5 minutes', false,
    '{"provider":"MeteoAlarm/WMO SWIC CAP directory","country_code":"UA","hazards":["weather"],"status_note":"candidate; disabled until feed, licence and retention review"}'::jsonb
)
ON CONFLICT (id) DO UPDATE SET
    endpoint_url = EXCLUDED.endpoint_url,
    access_method = EXCLUDED.access_method,
    format = EXCLUDED.format,
    rate_limit_per_minute = EXCLUDED.rate_limit_per_minute,
    rate_limit_daily = EXCLUDED.rate_limit_daily,
    poll_interval = EXCLUDED.poll_interval,
    is_enabled = EXCLUDED.is_enabled,
    config = EXCLUDED.config;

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
    'not_applicable', now(), now()
),
(
    '00000000-0000-4000-8000-000000000208',
    '00000000-0000-4000-8000-000000000204',
    'https://earthquake.usgs.gov/earthquakes/feed/policy.php',
    '{"allow_raw_feed_storage":true,"allow_full_text_storage":false,"max_retention_days":365}'::jsonb,
    '{"republish_full_text":false,"republish_summary":true,"link_to_source":true,"attribution_required":true}'::jsonb,
    'not_applicable', now(), now()
)
ON CONFLICT (id) DO NOTHING;


-- World Bank Indicators API v2: disabled until dataset-specific terms and retention are reviewed.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES (
    '00000000-0000-4000-8000-000000000250',
    'World Bank Indicators API v2',
    'statistics',
    'candidate',
    'en',
    '{"scope":"global","country_coverage":"provider-defined"}'::jsonb,
    ARRAY['statistics','development','population','economy','health','education'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000251',
    '00000000-0000-4000-8000-000000000250',
    'https://api.worldbank.org/v2/country/all/indicator/SP.POP.TOTL',
    'rest',
    'worldbank_json',
    30,
    1000,
    interval '1 day',
    false,
    '{"country":"all","indicators":"SP.POP.TOTL","dataset_external_code":"WDI","dataset_name":"World Development Indicators","status_note":"candidate; review dataset-specific reuse terms and retention before activation"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- Eurostat Statistics API: disabled until dataset-level terms and storage are reviewed.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES (
    '00000000-0000-4000-8000-000000000260',
    'Eurostat Statistics API',
    'statistics',
    'candidate',
    'en',
    '{"scope":"European Union and partner countries","country_coverage":"dataset-specific"}'::jsonb,
    ARRAY['statistics','economy','population','labour','trade','regional'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000261',
    '00000000-0000-4000-8000-000000000260',
    'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nama_10_gdp',
    'rest',
    'eurostat_jsonstat',
    20,
    500,
    interval '1 day',
    false,
    '{"dataset_code":"nama_10_gdp","filters":{"geo":"DE","time":"2019:2025"},"language":"EN","status_note":"candidate; review Eurostat terms, extraction size and retention before activation"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- UNdata SDMX REST: DSD and codelist discovery is required before enabling any dataflow.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES (
    '00000000-0000-4000-8000-000000000280',
    'UNdata SDMX REST API',
    'statistics',
    'candidate',
    'en',
    '{"scope":"global","coverage_note":"only dataflows with published SDMX DSDs"}'::jsonb,
    ARRAY['statistics','demography','social','economy','energy','sustainable_development'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000281',
    '00000000-0000-4000-8000-000000000280',
    'https://data.un.org/legacy/ws/rest/data/UNSD,DF_UNDATA_ENERGY,1.0/',
    'rest',
    'undata_sdmx_csv',
    20,
    500,
    interval '1 day',
    false,
    '{"dataflow_id":"UNSD,DF_UNDATA_ENERGY,1.0","status_note":"disabled until dataflow DSD/codelists and exact series key are discovered and reviewed"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- OECD public SDMX API: dataflow DSD and a narrow series key must be reviewed before activation.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES (
    '00000000-0000-4000-8000-000000000290',
    'OECD Data Explorer SDMX API',
    'statistics',
    'candidate',
    'en',
    '{"scope":"OECD members and partner economies","coverage_note":"dataset-specific"}'::jsonb,
    ARRAY['statistics','economy','trade','labour','education','environment','governance'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000291',
    '00000000-0000-4000-8000-000000000290',
    'https://sdmx.oecd.org/public/rest/data/OECD.SDD.NAD,DSD_NAAG@DF_NAAG_I,1.0',
    'rest',
    'oecd_sdmx_csv',
    10,
    200,
    interval '1 day',
    false,
    '{"dataflow_ref":"OECD.SDD.NAD,DSD_NAAG@DF_NAAG_I,1.0","status_note":"candidate; discover DSD/codelists and configure a narrow series key before activation"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- FRED API v2: token is supplied only in the Authorization header; release stays disabled pending key/terms review.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES (
    '00000000-0000-4000-8000-000000000300',
    'Federal Reserve Economic Data (FRED) API v2',
    'statistics',
    'candidate',
    'en',
    '{"scope":"United States and international series","coverage_note":"release and series specific"}'::jsonb,
    ARRAY['statistics','macroeconomy','finance','monetary','labour','prices','trade'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES (
    '00000000-0000-4000-8000-000000000301',
    '00000000-0000-4000-8000-000000000300',
    'https://api.stlouisfed.org/fred/v2/release/observations',
    'rest',
    'fred_v2_release_json',
    5,
    50,
    interval '1 day',
    false,
    '{"release_id":52,"status_note":"candidate; requires SATORY_FRED_API_TOKEN and review of per-series copyright_id/terms before activation"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- National government open-data catalogues (CKAN); disabled pending per-catalog terms review.
INSERT INTO osint.sources (
    id, name, source_type, status, default_language,
    coverage_geography, coverage_topics, expected_interval
)
VALUES
(
    '00000000-0000-4000-8000-000000000400',
    'United Kingdom — data.gov.uk National Data Library',
    'catalog',
    'candidate',
    'en',
    '{"country_code":"GB","scope":"United Kingdom central and local public bodies"}'::jsonb,
    ARRAY['statistics','census','population','economy','government','public_services'],
    interval '1 day'
),
(
    '00000000-0000-4000-8000-000000000402',
    'Canada — Open Government Portal',
    'catalog',
    'candidate',
    'en',
    '{"country_code":"CA","scope":"Canadian federal portal and federated provincial/municipal data"}'::jsonb,
    ARRAY['statistics','census','population','economy','government','public_services'],
    interval '1 day'
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES
(
    '00000000-0000-4000-8000-000000000401',
    '00000000-0000-4000-8000-000000000400',
    'https://data.gov.uk/api/3/action/package_search',
    'rest',
    'ckan_catalog_json',
    5,
    50,
    interval '1 day',
    false,
    '{"query":"statistics OR census OR population OR economy OR labour OR trade","rows":50,"max_pages":5,"status_note":"candidate; public metadata API, review dataset-level licences before activating"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000403',
    '00000000-0000-4000-8000-000000000402',
    'https://open.canada.ca/data/en/api/3/action/package_search',
    'rest',
    'ckan_catalog_json',
    5,
    50,
    interval '1 day',
    false,
    '{"query":"statistics OR census OR population OR economy OR labour OR trade","rows":50,"max_pages":5,"status_note":"candidate; read-only public API, review dataset-level licences before activating"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- Additional national CKAN catalogue candidates. Dataset licences vary individually.
INSERT INTO osint.sources (id, name, source_type, status, default_language, coverage_geography, coverage_topics)
VALUES
(
    '00000000-0000-4000-8000-000000000410',
    'New Zealand — data.govt.nz',
    'catalog', 'candidate', 'en',
    '{"country_code":"NZ","scope":"national government and participating agencies"}'::jsonb,
    ARRAY['statistics','census','population','economy','government','public_services']
),
(
    '00000000-0000-4000-8000-000000000412',
    'Australia — data.gov.au',
    'catalog', 'candidate', 'en',
    '{"country_code":"AU","scope":"federal portal and harvested state/agency datasets"}'::jsonb,
    ARRAY['statistics','census','population','economy','government','public_services']
),
(
    '00000000-0000-4000-8000-000000000414',
    'United States — Data.gov',
    'catalog', 'candidate', 'en',
    '{"country_code":"US","scope":"federal catalog; metadata links to agency datasets"}'::jsonb,
    ARRAY['statistics','census','population','economy','government','public_services']
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO osint.source_endpoints (
    id, source_id, endpoint_url, access_method, format,
    rate_limit_per_minute, rate_limit_daily, poll_interval, is_enabled, config
)
VALUES
(
    '00000000-0000-4000-8000-000000000411',
    '00000000-0000-4000-8000-000000000410',
    'https://catalogue.data.govt.nz/api/3/action/package_search',
    'rest', 'ckan_catalog_json', 5, 50, interval '1 day', false,
    '{"query":"statistics OR census OR population OR economy OR labour OR trade","rows":50,"max_pages":5,"status_note":"public CKAN metadata API; dataset-specific licence applies"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000413',
    '00000000-0000-4000-8000-000000000412',
    'https://data.gov.au/data/api/3/action/package_search',
    'rest', 'ckan_catalog_json', 5, 50, interval '1 day', false,
    '{"query":"statistics OR census OR population OR economy OR labour OR trade","rows":50,"max_pages":5,"status_note":"catalog metadata only; dataset-level licence and publisher terms vary"}'::jsonb
),
(
    '00000000-0000-4000-8000-000000000415',
    '00000000-0000-4000-8000-000000000414',
    'https://catalog.data.gov/api/3/action/package_search',
    'rest', 'ckan_catalog_json', 5, 50, interval '1 day', false,
    '{"query":"statistics OR census OR population OR economy OR labour OR trade","rows":50,"max_pages":5,"status_note":"catalog metadata only; follow each agency dataset URL and licence"}'::jsonb
)
ON CONFLICT (id) DO NOTHING;


-- Institutional identities for national catalogue publishers and commercial data vendors.
INSERT INTO osint.source_publishers (
    id, name, publisher_type, country_code, website_url, description
)
VALUES
('00000000-0000-4000-8000-000000000600','UK Government — data.gov.uk','government','GB','https://www.data.gov.uk/','National public data catalogue publisher'),
('00000000-0000-4000-8000-000000000601','Government of Canada — Open Government Portal','government','CA','https://open.canada.ca/','Federal open data catalogue publisher'),
('00000000-0000-4000-8000-000000000602','New Zealand Government — data.govt.nz','government','NZ','https://www.data.govt.nz/','National public data catalogue publisher'),
('00000000-0000-4000-8000-000000000603','Australian Government — data.gov.au','government','AU','https://data.gov.au/','Federal public data catalogue publisher'),
('00000000-0000-4000-8000-000000000604','United States Government — Data.gov','government','US','https://data.gov/','Federal public data catalogue publisher'),
('00000000-0000-4000-8000-000000000610','Bloomberg','commercial_vendor',NULL,'https://www.bloomberg.com/professional/solution/bloomberg-terminal/','Financial market data and analytics; API and redistribution require contract review'),
('00000000-0000-4000-8000-000000000611','LSEG','commercial_vendor',NULL,'https://www.lseg.com/en/data-analytics','Financial and market data; API and redistribution require contract review'),
('00000000-0000-4000-8000-000000000612','S&P Global Market Intelligence','commercial_vendor',NULL,'https://www.spglobal.com/marketintelligence/','Company, financial and industry intelligence; licensed access'),
('00000000-0000-4000-8000-000000000613','Moody’s','commercial_vendor',NULL,'https://www.moodys.com/','Credit ratings, risk and economic data; licensed access'),
('00000000-0000-4000-8000-000000000614','Fitch Ratings','commercial_vendor',NULL,'https://www.fitchratings.com/','Credit ratings and risk research; licensed access'),
('00000000-0000-4000-8000-000000000615','FactSet','commercial_vendor',NULL,'https://www.factset.com/','Financial data and analytics; API and redistribution require contract review'),
('00000000-0000-4000-8000-000000000616','ICE Data Services','commercial_vendor',NULL,'https://www.ice.com/market-data','Market and reference data; licensed access'),
('00000000-0000-4000-8000-000000000617','Morningstar','commercial_vendor',NULL,'https://www.morningstar.com/business','Investment and fund data; licensed access'),
('00000000-0000-4000-8000-000000000618','Oxford Economics','commercial_vendor',NULL,'https://www.oxfordeconomics.com/','Economic forecasts and country analysis; licensed access'),
('00000000-0000-4000-8000-000000000619','Economist Intelligence Unit','commercial_vendor',NULL,'https://www.eiu.com/','Country risk and economic analysis; licensed access'),
('00000000-0000-4000-8000-000000000620','CEIC Data','commercial_vendor',NULL,'https://www.ceicdata.com/','Macroeconomic and industry data; licensed access'),
('00000000-0000-4000-8000-000000000621','Haver Analytics','commercial_vendor',NULL,'https://www.haver.com/','Economic and financial time series; licensed access'),
('00000000-0000-4000-8000-000000000622','PitchBook','commercial_vendor',NULL,'https://pitchbook.com/','Private capital and company research; licensed access'),
('00000000-0000-4000-8000-000000000623','CB Insights','commercial_vendor',NULL,'https://www.cbinsights.com/','Private company and technology market intelligence; licensed access'),
('00000000-0000-4000-8000-000000000624','Euromonitor International','commercial_vendor',NULL,'https://www.euromonitor.com/','Consumer, industry and market research; licensed access'),
('00000000-0000-4000-8000-000000000625','Rystad Energy','commercial_vendor',NULL,'https://www.rystadenergy.com/','Energy market and asset analytics; licensed access'),
('00000000-0000-4000-8000-000000000626','Wood Mackenzie','commercial_vendor',NULL,'https://www.woodmac.com/','Energy, metals and commodity research; licensed access'),
('00000000-0000-4000-8000-000000000627','Gallup','commercial_vendor',NULL,'https://www.gallup.com/','Polling and public opinion research; licensing varies'),
('00000000-0000-4000-8000-000000000628','Ipsos','commercial_vendor',NULL,'https://www.ipsos.com/','Polling and market research; licensing varies'),
('00000000-0000-4000-8000-000000000629','YouGov','commercial_vendor',NULL,'https://yougov.com/','Polling and public opinion data; licensing varies')
ON CONFLICT (id) DO NOTHING;

UPDATE osint.sources SET publisher_id = '00000000-0000-4000-8000-000000000600'
WHERE id = '00000000-0000-4000-8000-000000000400';
UPDATE osint.sources SET publisher_id = '00000000-0000-4000-8000-000000000601'
WHERE id = '00000000-0000-4000-8000-000000000402';
UPDATE osint.sources SET publisher_id = '00000000-0000-4000-8000-000000000602'
WHERE id = '00000000-0000-4000-8000-000000000410';
UPDATE osint.sources SET publisher_id = '00000000-0000-4000-8000-000000000603'
WHERE id = '00000000-0000-4000-8000-000000000412';
UPDATE osint.sources SET publisher_id = '00000000-0000-4000-8000-000000000604'
WHERE id = '00000000-0000-4000-8000-000000000414';

-- Commercial providers are registry entries only: no endpoint is enabled and no contract is assumed.
INSERT INTO osint.sources (id, publisher_id, name, source_type, status, coverage_topics)
VALUES
('00000000-0000-4000-8000-000000000630','00000000-0000-4000-8000-000000000610','Bloomberg data products','commercial_data','candidate',ARRAY['markets','macroeconomics','companies','fixed_income']),
('00000000-0000-4000-8000-000000000631','00000000-0000-4000-8000-000000000611','LSEG data products','commercial_data','candidate',ARRAY['markets','macroeconomics','companies','risk']),
('00000000-0000-4000-8000-000000000632','00000000-0000-4000-8000-000000000612','S&P Global Market Intelligence data','commercial_data','candidate',ARRAY['companies','credit','industry','commodities']),
('00000000-0000-4000-8000-000000000633','00000000-0000-4000-8000-000000000613','Moody’s data products','commercial_data','candidate',ARRAY['credit','risk','macroeconomics']),
('00000000-0000-4000-8000-000000000634','00000000-0000-4000-8000-000000000614','Fitch data products','commercial_data','candidate',ARRAY['credit','risk','sovereign']),
('00000000-0000-4000-8000-000000000635','00000000-0000-4000-8000-000000000615','FactSet data products','commercial_data','candidate',ARRAY['markets','companies','portfolio']),
('00000000-0000-4000-8000-000000000636','00000000-0000-4000-8000-000000000616','ICE Data products','commercial_data','candidate',ARRAY['markets','fixed_income','commodities']),
('00000000-0000-4000-8000-000000000637','00000000-0000-4000-8000-000000000617','Morningstar data products','commercial_data','candidate',ARRAY['funds','equities','investment']),
('00000000-0000-4000-8000-000000000638','00000000-0000-4000-8000-000000000618','Oxford Economics data products','commercial_data','candidate',ARRAY['macroeconomics','forecasts','country_risk']),
('00000000-0000-4000-8000-000000000639','00000000-0000-4000-8000-000000000619','EIU data products','commercial_data','candidate',ARRAY['country_risk','macroeconomics','forecasts']),
('00000000-0000-4000-8000-000000000640','00000000-0000-4000-8000-000000000620','CEIC data products','commercial_data','candidate',ARRAY['macroeconomics','industry','markets']),
('00000000-0000-4000-8000-000000000641','00000000-0000-4000-8000-000000000621','Haver Analytics data products','commercial_data','candidate',ARRAY['macroeconomics','financial_series']),
('00000000-0000-4000-8000-000000000642','00000000-0000-4000-8000-000000000622','PitchBook data products','commercial_data','candidate',ARRAY['private_equity','venture_capital','companies']),
('00000000-0000-4000-8000-000000000643','00000000-0000-4000-8000-000000000623','CB Insights data products','commercial_data','candidate',ARRAY['startups','technology','venture_capital']),
('00000000-0000-4000-8000-000000000644','00000000-0000-4000-8000-000000000624','Euromonitor data products','commercial_data','candidate',ARRAY['consumer','industry','markets']),
('00000000-0000-4000-8000-000000000645','00000000-0000-4000-8000-000000000625','Rystad Energy data products','commercial_data','candidate',ARRAY['energy','oil_gas','renewables']),
('00000000-0000-4000-8000-000000000646','00000000-0000-4000-8000-000000000626','Wood Mackenzie data products','commercial_data','candidate',ARRAY['energy','metals','commodities']),
('00000000-0000-4000-8000-000000000647','00000000-0000-4000-8000-000000000627','Gallup data products','commercial_data','candidate',ARRAY['polling','public_opinion','social']),
('00000000-0000-4000-8000-000000000648','00000000-0000-4000-8000-000000000628','Ipsos data products','commercial_data','candidate',ARRAY['polling','public_opinion','market_research']),
('00000000-0000-4000-8000-000000000649','00000000-0000-4000-8000-000000000629','YouGov data products','commercial_data','candidate',ARRAY['polling','public_opinion','consumer'])
ON CONFLICT (id) DO NOTHING;

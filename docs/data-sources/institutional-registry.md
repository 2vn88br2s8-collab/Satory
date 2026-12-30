# Government and private analytical/statistical source registry

**Status:** discovery baseline; no claim of complete global coverage.  
**Last reviewed:** 2026-12-29.  
**Integration policy:** candidates remain disabled until endpoint, access, licence, retention, redistribution, rate limits and provenance have been reviewed.

## Objective

Build a country-by-country directory of public institutions and private data providers. Prefer primary statistical releases and original datasets over secondary summaries. An institution may publish multiple datasets through different portals and formats; a website is not evidence that a stable public API exists.

The registry must distinguish:
- **Institution** — the issuing body and its legal/organizational identity.
- **Dataset** — a named statistical or analytical product, with its own methodology and revision policy.
- **Endpoint** — a concrete API, bulk-download, feed or document location.
- **Observation** — a value with unit, geography, reference period, release time and revision vintage.
- **Assessment** — an authored interpretation, kept separate from the underlying observation.

## Institution classes to inventory in every country

| Class | Bodies and datasets to discover |
|---|---|
| National statistics | National statistical office, census bureau, population register statistics, household and business surveys, national accounts, CPI/PPI, labour, migration, trade and regional statistics |
| Monetary and financial | Central bank, treasury, debt office, financial supervisor, securities regulator, deposit insurer, exchange and public financial stability reports |
| Government ministries | Finance, economy, trade, customs, labour, energy, agriculture, transport, health, education, environment, defence procurement and social protection |
| Regulators and infrastructure | Competition, telecom, utilities, energy markets, aviation, maritime, rail, water, food/drug, environmental and data-protection regulators |
| Geospatial and science | Geological survey, mapping/cadastre, hydrometeorological service, oceanographic institute, public research labs, space agency and national archives |
| International institutions | UN agencies, World Bank Group, IMF, OECD, BIS, WTO, WHO, FAO, ILO, UNESCO, UNCTAD, UN Comtrade, regional development banks and regional statistical offices |
| Public research | Universities, publicly funded research institutes, observatories, parliamentary research services and audit offices |
| Private analytical providers | Economic forecasters, market-data vendors, credit/risk agencies, industry research, commodity/energy analysts, polling firms, corporate intelligence and specialist research databases |
| Civil society and think tanks | Policy institutes, humanitarian research organizations, election monitors, academic consortia and independently funded think tanks |

Do not assume every entity is independent or impartial. Record ownership, funding, mandate, methodology and conflicts where disclosed.

## Reusable international APIs — discovery baseline

| Provider | Coverage / data | Access and constraints | Initial status |
|---|---|---|---|
| [World Bank Indicators API v2](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api) | Nearly 16,000 time-series indicators across 45+ databases | Public API; no API key required; preserve indicator metadata and pagination | High-priority adapter |
| [World Bank SDMX API](https://datahelpdesk.worldbank.org/knowledgebase/articles/1886701-sdmx-api-queries) | WDI SDMX data and metadata | SDMX REST; current public dataset availability is narrower than the Indicators API | High-priority discovery |
| [Eurostat APIs](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-introduction) | EU and partner-country statistics | Free REST; Statistics JSON-stat, SDMX 2.1/3.0 and catalogue APIs. Database refreshes twice daily; current values replace prior vintages in the API, so Satory must snapshot observations itself | High-priority adapter |
| [UNdata API](https://data.un.org/Host.aspx?Content=API) | UN statistical datamarts, broad country and topic coverage | SDMX REST/SOAP; governed by UNdata Terms of Use; some legacy service hosts may be inaccessible | High-priority discovery |
| [IMF Data APIs](https://data.imf.org/en/Resource-Pages/IMF-API) | IMF datasets, dataflows and metadata | SDMX 2.1 and 3.0; inspect each dataset's availability, access requirements and terms | High-priority discovery |
| [OECD SDMX services](https://sdmx.oecd.org/public/rest) | OECD statistics and metadata | REST v1/v2 documentation exists; public endpoint reachability and dataset reuse terms must be verified from Satory's deployment environment before activation | Candidate |
| [FRED API v1/v2 + ALFRED vintages](https://fred.stlouisfed.org/docs/api/fred/) | US and international macroeconomic/financial series, releases, maps and revision vintages | API key required; each series may have separate owner restrictions. Include the required non-endorsement notice and attribution; check copyright notes before redistribution | Candidate |
| [WMO SWIC CAP directory](https://severeweather.wmo.int/sources.html) | Official national/regional CAP warning feeds | Directory lists 151 issuing organizations; coverage is not universal and varies by hazard and feed accessibility | Alert-source registry |
| [GDACS API](https://www.gdacs.org/gdacsapi/swagger/index.html) | International disaster events and alert levels | Public GeoJSON/RSS; acknowledge GDACS and review disclaimer/terms; API has request-size/pagination constraints | Disabled candidate |

UNdata uses SDMX REST/SOAP and its own Terms of Use; its API directory warns that some service hostnames may not be reachable externally. IMF publishes SDMX 2.1/3.0 APIs. OECD documents REST v1/v2, but endpoint reachability is not assumed. FRED requires an API key and explicitly warns that third-party series rights remain with their owners; ALFRED exposes vintage dates useful for revision history.\n\nInternational aggregators are not substitutes for national primary sources. For each country, identify its statistics office, central bank, treasury/debt office, customs/trade authority, key ministries and relevant regulators. Compare national releases with international harmonized series; preserve both rather than silently choosing one.

## Private providers — vendor due diligence queue

These are examples to investigate, not connected APIs or approved subscriptions:

- Financial and market data: Bloomberg, LSEG, S&P Global Market Intelligence, Moody's, Fitch, FactSet, ICE and Morningstar.
- Country and macroeconomic forecasts: Oxford Economics, Economist Intelligence Unit, CEIC, Haver Analytics and specialized country-risk providers.
- Industry and company research: PitchBook, CB Insights, Euromonitor, BMI/Fitch Solutions, Rystad Energy and Wood Mackenzie.
- Polling and public opinion: Gallup, Ipsos, YouGov and national polling organizations.
- Corporate and beneficial ownership: commercial company registries and compliance-data providers, subject to lawful use and data protection rules.

For each vendor, record API availability, contract scope, permitted users, redistribution restrictions, derived-data rights, retention, attribution, rate limits, SLA, geography, update cadence, historical depth and total cost. **No paid trial, account, subscription, data purchase or tasking order may be initiated without explicit user approval.** Never scrape or redistribute licensed datasets contrary to their terms.

## Country coverage workflow

1. Enumerate countries and territories using stable ISO 3166 codes; keep disputed/partially recognized territories as explicit records rather than silently merging them.
2. Discover primary institutions from official government directories, central-bank directories, national statistical office directories, SDMX registries and international organization membership lists.
3. For each institution, search for API documentation, data catalogue, bulk download, SDMX, CKAN, OData, DCAT, RSS, CSV/TSV, XLSX, JSON, Parquet, GeoPackage and public reports.
4. Register each dataset and endpoint independently. Record languages, units, classifications, geographic granularity, reference periods, publication cadence, revision policy and historical depth.
5. Store original provider identifiers and links. Keep publication time, observation/reference time, retrieval time and revision/vintage distinct.
6. Compare cross-provider values only after checking definitions, methodology, units, seasonal adjustment, base years and territorial boundaries.
7. Assign a source-quality assessment with evidence; do not infer reliability from government/private status alone.
8. Maintain explicit coverage gaps and last-verified dates. A missing source or empty API response is not evidence that the country has no data.

## Required source metadata

Every source candidate should record:
- canonical institution name, aliases, country/territory, parent body, ownership/mandate and official domain;
- topic taxonomy and dataset names/identifiers;
- endpoint URL, access method, format, API version, authentication class and credential owner;
- licence/terms URL, attribution, storage/retention, excerpt and redistribution permissions;
- cost model, rate limits, quotas, pagination and service-level commitments;
- languages, geographic coverage, granularity, units, time frequency, historical depth and update schedule;
- methodology, known breaks/revisions, source lineage and upstream dependencies;
- last checked time, validation evidence, operational status and reason for any disabled state.

## Integration sequence

1. CAP/WMO and international warning-source normalization; maintain country-level alert gaps separately from statistics.
2. SDMX foundation and metadata/dataflow discovery, then World Bank, Eurostat, UNdata and IMF adapters.
3. Country registry expansion: national statistics offices and central banks first, followed by finance/customs/trade, labour, energy, agriculture, health and environment.
4. Add CKAN/DCAT catalogue discovery and safe bulk-data ingestion for institutions without APIs.
5. Add paid private data providers only after vendor and licence review and explicit approval of any cost.
6. Add research/think-tank and polling publications as attributed documents and assessments, not as canonical official statistics.

## Non-negotiable interpretation rules

- Preserve the original unit, definition, population, geography and reference period.
- Distinguish preliminary, revised, estimated, forecast and final values.
- Keep observation, source statement, analyst assessment and model inference as separate evidence classes.
- Do not treat a private forecast as an official statistic or an official release as automatically unbiased.
- Do not combine series with incompatible definitions without a documented transformation.
- Keep raw datasets and full-text documents only within reviewed licence and retention policies.
- API credentials remain backend-only; never expose keys in browser bundles, logs, URLs or public repository history.


## First statistical API adapter — World Bank Indicators v2

Implemented in `src/satory/statistics.py`:

- Paged REST client for `/v2/country/{country}/indicator/{indicator}`, with multiple indicator codes, optional annual/quarterly/monthly date ranges and provider pagination metadata.
- No API key required by the World Bank Indicators API v2.
- Normalizes country ISO2/ISO3, indicator code/name, period labels and period boundaries, decimal values, units, observation-status flags, decimal precision and footnotes.
- Preserves null-valued observations and raw response pages; no missing value is silently converted to zero.
- Pins DNS to validated public addresses, rejects redirects, limits page/total response bytes, pages and record counts, and classifies rate-limit/server errors for retry.
- Synthetic tests cover pagination, annual/quarterly/monthly periods, null/forecast observations, selector validation, byte limits and HTTP 429.
- GitHub Actions run [#421](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52612221768) passed Python/Ruff, frontend build and PostgreSQL integration on commit `47fac8bf5353413bf66e3523e4bf25be0b9414b3`.
- Added migration `0013_statistical_dimensions`: provider dataset codes, immutable observation external keys, observation metadata and a normalized `observation_dimensions` table; the worker receives only the required statistical table permissions.
- Wired `worldbank_json` through source registry validation, reviewed-policy scheduler, worker dispatch and `WorldBankIngestionService`. The initial World Bank source is seeded as a disabled candidate; it cannot fetch until a current storage policy is reviewed and the endpoint is activated.
- Statistical snapshots are stored as raw NDJSON objects and immutable `dataset_versions`; observations are inserted into `observations`, linked to country `places`, and indexed by country ISO2/ISO3 and period dimensions. Content hashes make repeated identical snapshots idempotent. Null values remain explicit missing-value JSON, provider forecast/estimated/provisional status and footnotes are preserved, and high-precision values fall back to exact text rather than being rounded into numeric(24,8).
- PostgreSQL integration now uses a synthetic World Bank fixture to verify raw-object retention, dataset/version creation, numeric and missing/forecast observations, country-place links, dimensions and duplicate-snapshot idempotence. This is not a live provider call.
- GitHub Actions run [#436](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52613623342) passed Python/Ruff, frontend build and PostgreSQL schema + statistical persistence integration.
- No live World Bank API connectivity or production data has been verified. Next: add Eurostat SDMX/JSON-stat, UNdata and IMF SDMX using the same versioned statistical storage model, then country-specific national statistics offices and central banks.


## Second statistical API adapter — Eurostat JSON-stat 2.0

Official API documentation:
- [Eurostat API introduction](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-introduction): public API access is free; datasets refresh twice daily; the provider exposes only the latest observation version, not historical vintages.
- [Statistics API detailed guide](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/api-statistics): REST endpoint returns JSON-stat 2.0.
- [SDMX API overview](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-introduction): SDMX 2.1/3.0 and Catalogue API provide dataflow/metadata discovery; large extractions can require asynchronous processing.

Implemented:
- `src/satory/eurostat.py`: bounded REST client and JSON-stat 2.0 parser for dense and sparse values, dimension indexes/labels, units, geography, periods and status flags. Explicit status-only missing cells are preserved; invalid dimension indexes, oversized Cartesian cell counts and oversized responses are rejected.
- `src/satory/eurostat_service.py`: policy-gated endpoint ingestion, raw JSON-stat object storage and immutable dataset snapshot persistence.
- `eurostat_jsonstat` is wired through source registry, scheduler and worker. Initial `nama_10_gdp` source is a disabled candidate pending dataset-specific terms/retention review.
- Statistical observations retain all Eurostat dimensions (frequency, unit, geo, time and any dataset-specific dimensions), link ISO2 geographies to country places where possible, preserve provisional/missing status and exact values, and deduplicate snapshots by content hash.
- Synthetic PostgreSQL integration verifies dataset/version/raw object, 4 dimensions per observation, Germany/France place links, provisional value, explicit missing value and duplicate snapshot idempotence. It does not call Eurostat live.
- GitHub Actions run [#454](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52615393449) passed Python/Ruff, frontend build and PostgreSQL integration.
- **Not yet implemented:** Eurostat SDMX 3.0 dataflow/DSD/codelist catalogue discovery and asynchronous extraction. The current adapter is the smaller Statistics API JSON-stat path; large queries must be narrowed until async handling is added.


## Third statistical API adapter — UNdata SDMX REST CSV

Official references:
- [UNdata API manual](https://data.un.org/Host.aspx?Content=API): REST and SOAP SDMX services; CSV is supported for data-only requests and the service is governed by UNdata Terms of Use.
- [UNdata SDMX service endpoints](https://data.un.org/legacy/ws/): current external service listing and REST base.
- [UNSD API catalogue](https://unstats.un.org/unsd/api/): UNdata and other official UNSD API entries.

Implemented:
- `src/satory/undata.py`: bounded CSV parser/client for the UNdata SDMX REST service. It preserves all returned dimensions, observation attributes, values, units, time periods, ISO2 geographies where present, and status-only missing observations.
- The client uses the current `/legacy/ws/rest/data` route, requires an explicit DSD-ordered series key, validates dataflow/key/time selectors, pins DNS, rejects redirects, and caps response bytes and row count.
- `src/satory/undata_service.py` and `PostgresStatisticsRepository.persist_undata_result` store raw CSV, immutable dataset versions, indicators, observations and every returned dimension. Snapshot hashes make repeated identical pulls idempotent.
- `undata_sdmx_csv` is wired through source registry, scheduler and worker. The initial UNdata Energy dataflow is a disabled candidate because its DSD/codelists and exact series key must be discovered before activation.
- UNdata does **not** expose every datamart through SDMX: each datamart needs a Data Structure Definition and codelist mapping. The current adapter downloads configured data slices; it does not yet automate dataflow/DSD/codelist discovery.
- Synthetic PostgreSQL integration verifies dataset/version/raw object, dimensional observations, country-place links, provisional/missing flags, attributes and duplicate snapshot idempotence. No live UNdata request has been verified.
- GitHub Actions run [#472](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52617496003) passed Python/Ruff, frontend build and PostgreSQL integration.


## IMF SDMX structure discovery — metadata connector

Official references:
- [IMF SDMX Central Web Services Guide](https://dsbb.imf.org/content/pdfs/IMFSDMXCentralWebServicesGuide.pdf): public REST structure service at `https://sdmxcentral.imf.org/sdmx/v2/`; supports Dataflows, Data Structures, Codelists and other metadata.
- [IMF Data APIs](https://data.imf.org/en/Resource-Pages/IMF-API): IMF data are published through SDMX 2.1 and SDMX 3.0 APIs; the API explorer/Swagger requires an IMF beta portal account.
- Important distinction: IMF SDMX Central is a **metadata/structure registry**, not the actual IMF data repository. Do not treat a successful structure lookup as proof that a dataflow can be downloaded.

Implemented:
- `src/satory/imf_sdmx.py` provides public structure discovery for IMF SDMX Central: dataflow references, DSD dimension order, codelist references and multilingual code labels.
- `build_imf_series_key` constructs a dimension-ordered SDMX series key, validates selected values against available codelists, and preserves wildcard dimensions as empty segments.
- Requests use the fixed official host, DNS pinning, HTTPS, redirect rejection, response byte caps and defused XML parsing.
- This connector fetches **metadata only**; no IMF Data Portal data endpoint or authentication flow is enabled. The IMF Data API remains a candidate pending an authorized portal account and documented access flow.
- Synthetic SDMX 3.0 XML tests verify dataflow/DSD/codelist parsing, key construction, unknown-code rejection and XML entity protection. No live IMF request has been verified.
- GitHub Actions run [#478](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52618654417) passed Python/Ruff, frontend build and PostgreSQL integration.


## Fourth statistical API adapter — OECD SDMX CSV

Official references:
- [OECD SDMX API explainer](https://www.oecd.org/en/data/insights/data-explainers/2024/09/api.html): public REST access to OECD datasets; no API key is required for public datasets. Rate limits and OECD data licensing/terms still apply.
- [OECD SDMX public service](https://sdmx.oecd.org/public/rest/v1/): SDMX REST data and structure services. Data queries can request `csvfilewithlabels` and `dimensionAtObservation=AllDimensions`.

Implemented:
- `src/satory/oecd.py`: bounded OECD SDMX REST CSV client using the fixed `sdmx.oecd.org` host, DNS pinning, HTTPS, no redirects, response byte/row caps, explicit dataflow reference, series key and time bounds.
- Reuses the shared SDMX CSV normalizer with provider-specific mapping for `MEASURE`, `REF_AREA`, `UNIT_MEASURE`, label columns, `TIME_PERIOD`, observation values and status attributes.
- `OECDIngestionService` routes OECD results through the same policy-gated immutable snapshot persistence as UNdata, with OECD-specific publisher and indicator namespaces.
- `oecd_sdmx_csv` is wired through registry, scheduler and worker. Initial national-accounts dataflow is a disabled candidate until DSD/codelists are inspected and a narrow series key and dataset reuse policy are approved.
- Synthetic PostgreSQL integration verifies raw CSV, dataset/version, dimensions, Germany/France places, exact numeric value, provisional/missing status and duplicate snapshot idempotence. No live OECD API request has been verified.
- GitHub Actions run [#493](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52620051606) passed Python/Ruff, frontend build and PostgreSQL integration.


## Fifth statistical API adapter — FRED API v2 release observations

Official references:
- [FRED API v2 release observations](https://fred.stlouisfed.org/docs/api/fred/v2/release_observations.html): retrieves observations for all series in a release, paginated with `next_cursor`; missing values are represented by `.`; values are strings to avoid numeric precision loss.
- [FRED API v2 API keys](https://fred.stlouisfed.org/docs/api/fred/v2/api_key.html): every request requires a registered API key in the `Authorization: Bearer` header. The key is not a query parameter.
- [FRED Terms of Use](https://fred.stlouisfed.org/docs/api/terms_of_use.html): usage and redistribution conditions apply; series-level `copyright_id` and source attribution must be retained.

Implemented:
- `src/satory/fred.py`: release-level API v2 client with cursor pagination, exact Decimal values, missing-value handling, series metadata, source agencies, per-series last-updated and copyright metadata.
- Backend-only setting `SATORY_FRED_API_TOKEN`; the token is sent only in the Authorization header and is never included in endpoint URLs or raw-object metadata.
- Request safeguards: fixed official host, DNS pinning, HTTPS, no redirects, page/total byte caps, page/observation caps, cursor-cycle detection and conflicting duplicate detection.
- `FREDIngestionService` normalizes release series into the canonical statistical model and persists NDJSON raw pages, immutable snapshots, series indicators, frequency/unit/seasonal-adjustment/time dimensions, exact values and missing flags.
- FRED is represented as an aggregator/publisher; upstream agency and series `copyright_id` are retained. Do not assume all series are public-domain or redistributable.
- Initial release 52 is a disabled candidate. Activation requires a registered FRED API v2 token and review of applicable source/series reuse rights. No account or subscription was created.
- Synthetic integration verifies release snapshot, two monthly observations, exact decimal, missing value, copyright metadata, six dimensions per observation and idempotent repeat.
- GitHub Actions run [#510](https://github.com/2vn88br2s8-collab/Satory/actions/runs/52622405773) passed Python/Ruff, frontend build and PostgreSQL integration.
- Live FRED API access has not been tested; FRED API v2 snapshots preserve what Satory observed on each pull, not a complete historical vintage service.


## National CKAN catalogue adapters — initial five-country coverage

A reusable, read-only CKAN Action API adapter now supports a curated host allowlist and bounded `package_search` pagination. It stores catalogue metadata snapshots, not dataset contents; resource URLs are metadata only and are never fetched by this adapter. Each dataset's own licence, publisher and resource metadata are preserved.

| Country | Portal | Official API endpoint | Notes |
|---|---|---|---|
| United Kingdom | [data.gov.uk](https://www.data.gov.uk/) | `https://data.gov.uk/api/3/action/package_search` | Central/local public body catalogue |
| Canada | [Open Government Portal](https://open.canada.ca/) | `https://open.canada.ca/data/en/api/3/action/package_search` | Federal portal; provincial/municipal portals may be separate |
| New Zealand | [data.govt.nz](https://www.data.govt.nz/) | `https://catalogue.data.govt.nz/api/3/action/package_search` | Official documentation confirms CKAN Action API and dataset-level licences |
| Australia | [data.gov.au](https://data.gov.au/) | `https://data.gov.au/data/api/3/action/package_search` | Catalogue/harvest metadata; check each publisher and licence |
| United States | [Data.gov](https://data.gov/) | `https://catalog.data.gov/api/3/action/package_search` | Catalogue metadata and resource links, not the underlying dataset payload |

- The New Zealand API documentation explicitly states that API data/metadata carry the same licence as the downloadable dataset and describes CKAN metadata and DataStore APIs. Its terms permit API access but do not guarantee completeness, accuracy or availability. [API overview](https://www.data.govt.nz/catalogue-guide/using-data-govt-nz-apis/about-data-govt-nz-apis), [terms and usage](https://data.govt.nz/catalogue-guide/using-data-govt-nz-apis/dos-and-donts-of-using-the-data-govt-nz-api).
- Data.gov's CKAN documentation states that the catalogue contains dataset metadata and URLs, not the underlying dataset content. [Data.gov CKAN API guide](https://data.gov/old-user-guide/).
- CKAN's Action API supports paginated package search; each deployment may customize its schema/extensions. [CKAN API guide](https://docs.ckan.org/en/2.11/api/index.html).
- All five candidates remain disabled pending endpoint reachability, policy and per-dataset licence checks. The adapter never treats a portal-wide licence as applying to every dataset.
- The Australia endpoint path is included in the allowlist based on the current portal's CKAN API convention; live API reachability remains to be verified from deployment CI.


## Direct national statistical-office APIs — next adapters

| Country | Institution | API / protocol | Important caveats |
|---|---|---|---|
| United Kingdom | Office for National Statistics (ONS) | [ONS API](https://developer.ons.gov.uk/) — JSON over HTTPS, `https://api.beta.ons.gov.uk/v1` | No key currently required; explicitly beta, so pin API contract and monitor breaking changes. |
| Canada | Statistics Canada | [Web Data Service](https://www.statcan.gc.ca/en/developers/wds) — JSON methods plus SDMX REST; daily change lists and Delta File | WDS is for discrete updates; use Delta File for large daily changes. Service publishes on business days; rate/availability windows apply. |
| Australia | Australian Bureau of Statistics (ABS) | [Data API](https://www.abs.gov.au/statistics/application-programming-interfaces-apis/data-api-user-guide) — SDMX 2.1 REST, XML/JSON/CSV | Current API is freely accessible without an API key; the old `api.data.abs.gov.au` path was replaced by `data.api.abs.gov.au/rest/`. |
| New Zealand | Stats NZ | [Aotearoa Data Explorer API](https://www.stats.govt.nz/tools/aotearoa-data-explorer/ade-api-user-guide/) — SDMX REST | The legacy Stats NZ Open Data API closed in August 2024. Current API portal requires registration/subscription for API products; confirm product access before activation. |
| United States | US Census Bureau | [Census Data API](https://www.census.gov/data/developers/guidance/api-user-guide.html) — JSON query API | Many datasets are public; some endpoints/limits require a registered API key. Preserve geography/FIPS, variable metadata and survey vintage. |

Official docs confirm these interfaces and their differing contracts: [ONS](https://developer.ons.gov.uk/), [Statistics Canada WDS](https://www.statcan.gc.ca/en/developers/wds), [ABS Data API](https://www.abs.gov.au/statistics/application-programming-interfaces-apis/data-api-user-guide), [Stats NZ API guide](https://www.stats.govt.nz/tools/aotearoa-data-explorer/ade-api-user-guide/), [US Census API guide](https://www.census.gov/data/developers/guidance/api-user-guide.html).

**Adapter plan:** reuse the SDMX metadata/data model for ABS and Stats NZ; implement dedicated bounded JSON adapters for ONS, Statistics Canada WDS and Census. Keep each source disabled until synthetic parser/database tests pass and live endpoint access, authentication and redistribution terms are reviewed. Do not assume a retired API remains operational.

## Private provider registry

Initial commercial publisher records are seeded for Bloomberg, LSEG, S&P Global Market Intelligence, Moody’s, Fitch, FactSet, ICE Data Services, Morningstar, Oxford Economics, Economist Intelligence Unit, CEIC, Haver Analytics, PitchBook, CB Insights, Euromonitor, Rystad Energy, Wood Mackenzie, Gallup, Ipsos and YouGov.

These are **vendor discovery records only**, not connected APIs, free feeds or subscriptions. Each product must be assessed separately for API access, data coverage, historical depth, redistribution/derived-data rights, storage, user seats, rate limits, SLA, geography and total cost. No vendor account, paid trial, subscription or purchase is initiated without explicit user approval.

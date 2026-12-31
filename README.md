# Satori

**Global Intelligence & Situational Awareness Platform**

Satori is an open-source platform concept for building a continuously updated, evidence-grounded picture of global events, relationships, risks, and change over time. It combines open-source information, structured datasets, geospatial context, historical reconstruction, and user-directed analytical workflows.

## Product principles

- **Global scope:** countries, territories, institutions, companies, public actors, events, resources, infrastructure, and cross-border relationships.
- **Evidence first:** important claims should be traceable to source documents and specific supporting passages.
- **Source transparency:** preserve provenance, publication and observation times, licensing, coverage, latency, and known limitations.
- **Epistemic separation:** distinguish verified facts, attributed statements, analytical assessments, hypotheses, and machine-generated inferences.
- **Competing evidence:** expose corroboration, contradictions, source independence, uncertainty, and information gaps.
- **Historical depth:** reconstruct what happened and what was knowable at a given point in time; preserve late-arriving evidence separately.
- **Human-directed foresight:** future scenarios and strategic planning are initiated and parameterized by the user. The system does not autonomously make decisions or take action.
- **Responsible monitoring:** automated signals are prompts for verification, not claims of certainty.

## Planned capabilities

- Interactive 3D Earth globe (CesiumJS) with terrain, independently switchable geospatial layers, time navigation, filters, areas of interest, provenance, and confidence indicators.
- Political, diplomatic, conflict, economic, trade, energy, resource, transport, humanitarian, environmental, and information layers.
- Global emergency and crisis monitoring.
- Historical timelines, state snapshots, playback, and date-to-date comparison.
- Entity and relationship profiles with versioned history.
- Source and document ingestion, deduplication, extraction, claim-level evidence, and research workflows.
- User-configurable passive, active-monitoring, and research modes.
- User-initiated scenario modeling and strategic option analysis.
- Public satellite and Earth-observation catalogues and products.
- Carefully qualified public aviation and maritime context, accounting for incomplete coverage and licensing constraints.

## Architecture direction

The initial direction is a modular monolith:

- Python 3.12 application layer.
- PostgreSQL 16 as the canonical system of record.
- PostGIS for spatial data and pgvector for semantic retrieval.
- S3-compatible object storage for source originals and media.
- SQLAlchemy 2 and Alembic for persistence and migrations.
- Background ingestion and processing jobs with durable state and retries.
- Search, graph, and analytical projections derived from canonical records.

The database design distinguishes sources, documents and versions, events, claims, evidence, observations, relationships, geometries, and temporal versions.

## Repository status

This repository is an initial project foundation. The draft DDL has been applied in disposable PostgreSQL 16 CI with PostGIS and pgvector; it still requires production review. Workspace RLS, alert-delivery isolation, separate database roles, and the OIDC authentication/request-context implementation are covered by automated checks. Authenticated routes remain unavailable until a real OIDC provider is configured and the user's external subject is provisioned in the database.

## Documentation

Project requirements and architecture decisions are being developed alongside this repository. Implementation should follow reviewed specifications and preserve traceability from analytical outputs to their underlying evidence.

Environment configuration now uses the `SATORI_*` prefix. Existing `SATORY_*` variables remain supported during migration; see [the environment migration guide](docs/engineering/ENVIRONMENT_VARIABLE_MIGRATION.md) for precedence and compatibility details.

## License

No license has been selected yet. Until a license is added, default copyright applies; do not assume the code is licensed for reuse.


## Local development

Requirements: Docker Compose and Python 3.12+.

1. Copy `.env.example` to `.env` and set a local database password.
2. Start the services: `docker compose up -d --build`.
3. Apply the versioned database migration and verify the schema: `make db-init`.
4. Open the API health endpoint at `http://127.0.0.1:8000/health/live`.

The database container is built with PostgreSQL 16, PostGIS, and pgvector. Database ports are bound to localhost by default. The initial migration applies `database/ddl/001_initial_schema.sql`; the separate verification script checks required extensions and the expected schema footprint.

Authenticated `GET /api/v1/map/osm` requests use a shared Redis-backed per-user sliding-window rate limiter when `SATORI_REDIS_URL` is configured (defaults: 60 requests per 60 seconds); configure `SATORI_OSM_RATE_LIMIT_REQUESTS` and `SATORI_OSM_RATE_LIMIT_WINDOW_SECONDS` within their validated ranges. Excess requests return HTTP 429 and `Retry-After`. Without Redis, the bounded in-memory limiter is intended only for single-process development.

The API exposes liveness/readiness plus authenticated `/api/v1/me`, `/api/v1/workspace-context`, and `/api/v1/search` endpoints. Search supports lexical PostgreSQL full-text search without an embedding service, plus optional semantic and hybrid retrieval through a separately hosted Text Embeddings Inference endpoint using the pinned BGE-M3 1024-dimensional model. Search results include source/document/version provenance and only return excerpts when the recorded source redistribution policy permits them. The RSS/Atom path persists fetch runs, raw feed objects, document versions, and extraction jobs. A continuously running worker schedules only enabled sources with reviewed retention and robots policies; the PostgreSQL queue supports SKIP LOCKED claims, retry, lease renewal/recovery, and dead-letter handling. CI verifies the end-to-end ingestion path against PostgreSQL 16. Raw objects default to a persistent local Docker volume. An S3-compatible backend can be enabled with `SATORI_OBJECT_STORAGE_BACKEND=s3` and the `SATORI_S3_*` settings; configure provider lifecycle/retention policies separately. The API now validates OIDC bearer tokens and sets transaction-scoped workspace context. Configure `SATORI_OIDC_ISSUER`, `SATORI_OIDC_AUDIENCE`, and `SATORI_OIDC_JWKS_URL` (RS256), and provision each validated token subject in `osint.app_users.external_subject` before using authenticated routes. Workspace selection is supplied through `X-Workspace-ID` and verified against `workspace_members`; RLS context is set inside the same request transaction. No user is auto-provisioned, and workspace data is not exposed when OIDC is unconfigured.

Run Python checks with `pip install -e ".[dev]"`, `ruff check src tests`, and `pytest`.



### Production server deployment

A single-host production Compose overlay is available in `compose.production.yaml`.
It keeps PostgreSQL, Redis and the API off the public host interface, places Caddy in front
of the API for automatic HTTPS, requires explicit production secrets/OIDC configuration,
and provides a guarded deployment script:

```sh
cp .env.example .env
# Set every required production variable described in docs/deployment/PRODUCTION_DEPLOYMENT.md
chmod 0600 .env
make deploy-prod
```

See [Production deployment guide](docs/deployment/PRODUCTION_DEPLOYMENT.md). This baseline
does not close the outstanding Satori Shade Docker-boundary fencing requirement and is not
a production sign-off until real OIDC, backup/restore, source, monitoring and server checks pass.


### Register and approve a source

Sources are created as disabled candidates. Review the provider's terms and robots policy before activating storage:

```bash
docker compose run --rm --entrypoint satori-source migrate add \
  --name "Example public feed" \
  --source-type news \
  --endpoint-url "https://example.org/feed.xml" \
  --access-method rss \
  --format rss \
  --poll-seconds 3600
```

Use the returned source ID to approve the policy:

```bash
docker compose run --rm --entrypoint satori-source migrate approve \
  --source-id "<SOURCE_UUID>" \
  --terms-url "https://example.org/terms" \
  --robots-policy allow \
  --allow-raw-feed-storage \
  --max-retention-days 365
```

Start the scheduler and ingestion worker with:

```bash
docker compose --profile tools up -d worker
```

The worker supports RSS/Atom and GeoJSON REST ingestion, converts feed titles/summaries into searchable chunks, and can fetch full articles only when a current reviewed source policy explicitly permits full-text storage, exact content hosts and robots access. Article HTML, extracted text, policy provenance and article-body chunks are persisted separately; no production source is enabled for full-text retrieval by default.


### Initial source catalog

The database bootstrap seeds three official feeds:

- **Enabled:** US National Weather Service active land alerts (Atom). The API is open data, requires an identifying User-Agent, and recommends no more than one refresh every 30 seconds; Satori polls every 60 seconds.
- **Enabled:** USGS earthquakes for the past hour (GeoJSON REST feed). The feed index documents real-time GeoJSON feeds and the feed lifecycle policy.
- **Candidate, disabled:** GDACS global disaster events for the past 24 hours (RSS). GDACS refreshes its feeds every six minutes; its own terms warn that automated notifications and impact estimates may contain errors and require confirmation from official sources.

NWS alerts and USGS earthquakes are active under their published source terms. GDACS remains disabled until its source-specific storage and redistribution terms are reviewed. The worker now supports RSS/Atom and GeoJSON REST feeds; more global sources and API formats will be added in later stages.


### Database backups and restore

Create and verify a custom-format PostgreSQL backup:

```bash
make backup
```

Optionally set `SATORI_BACKUP_S3_URI` to upload the verified backup to an S3-compatible destination using the AWS CLI. Local backup retention defaults to 14 files and can be changed with `SATORI_BACKUP_KEEP`.

Restore is destructive and requires an explicit confirmation:

```bash
SATORI_CONFIRM_RESTORE=YES make restore BACKUP=./backups/satory_satory_YYYYMMDDTHHMMSSZ.dump
```

Test restores in an isolated environment before relying on backups for production recovery.



### Search and embeddings

The authenticated \`GET /api/v1/search\` endpoint supports:

- \`mode=lexical\` (default): PostgreSQL full-text search with \`websearch_to_tsquery\` and GIN indexing.
- \`mode=semantic\`: dense vector retrieval through pgvector.
- \`mode=hybrid\`: reciprocal-rank fusion of lexical and dense results.

Excerpt visibility is controlled by the source's redistribution policy: article-body excerpts require \`republish_full_text=true\`; feed-summary excerpts require \`republish_summary=true\`. Search can still return source metadata and canonical links when excerpts are not permitted.

The selected baseline embedding model is [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3), pinned by revision in \`SATORI_EMBEDDING_MODEL_KEY\` (MIT, 1024 dimensions). Semantic indexing and semantic/hybrid query modes remain disabled until \`SATORI_EMBEDDING_ENDPOINT\` points to a controlled Text Embeddings Inference \`/embed\` service. The endpoint should be self-hosted or otherwise explicitly approved for the source data being processed. The worker batches chunk jobs (default batch size 16); the core API and worker do not download or load model weights themselves.


### Multilingual retrieval smoke evaluation

With a controlled embedding endpoint configured, run:

\`\`\`bash
python scripts/evaluate_embeddings.py --top-k 5
\`\`\`

The bundled Ukrainian/Russian/English fixture is synthetic and checks cross-language retrieval plumbing, not production quality. The report includes Recall@1, Recall@3, Recall@K, MRR@K and nDCG@K, both in aggregate and grouped by query-to-document language pair. Recall counts all relevant documents rather than only checking the first hit. The fixture is intentionally synthetic: it validates scoring and cross-language plumbing, not model quality. Before enabling semantic search for real users, expand it with reviewed, licensed examples and record latency alongside these ranking metrics.


### Map event layer

The authenticated `GET /api/v1/map/events` endpoint returns a GeoJSON `FeatureCollection` for a requested bounding box:

```text
/api/v1/map/events?west=29&south=49&east=32&north=52&event_type=earthquake
```

The first materialized layer supports point-based GeoJSON source events. Each event is versioned and linked to its source document; map features include the source URL, source name, event time, event type, location precision and method. Bounding-box filtering uses PostGIS and supports antimeridian-crossing extents. This is a data/API layer, not yet a complete interactive map UI or full set of planned layers.

### Shared API rate limiting

The authenticated OSM map endpoint uses an atomic Redis-backed sliding window when `SATORI_REDIS_URL` is configured. Docker Compose starts an ephemeral Redis 7 service for local deployments with a 256 MiB memory ceiling and `volatile-lru` eviction; all limiter and cache keys have expirations, so eviction removes only disposable state. Production replicas should point the setting at a managed or separately operated Redis service with an explicit memory budget and an eviction policy compatible with expiring keys. Redis stores only short-lived hashed subject keys and request timestamps, not user identifiers or canonical Satori data. If the shared limiter is unavailable, the API returns 503 rather than silently falling back to per-process limits. Leaving `SATORI_REDIS_URL` unset enables bounded process-local rate limiting and response caching for single-process development only. The OSM response cache also uses Redis in multi-replica deployments: normalized query keys are SHA-256 hashed, entries expire after five minutes, and each serialized payload is capped at 16 MiB. Redis cache failures are fail-open to the approved Overpass upstreams; the shared rate limiter remains fail-closed. Cache contents are disposable and are not canonical data.

### Live IMF SDMX 3.0 smoke test (read-only)

Before enabling an IMF endpoint for ingestion, fetch and normalize a small official response without writing to the database or object storage:

```bash
python scripts/verify_imf_live.py
```

The default request uses `IMF.STA/CPI` and the `USA.CPI._T.IX.M` series key. Optional `--start-period` and `--end-period` arguments bound the requested periods. The report includes the normalized observation count, a small sample, and a SHA-256 digest of the raw response. A successful run performs zero database writes. A provider/network/authentication error is reported as `BLOCKED`, not as a successful integration test.


### AI Gateway (initial provider registry)

The authenticated `GET /api/v1/ai/providers` endpoint lists only configured, enabled models and never returns provider credentials. Configure providers with the `SATORI_AI_PROVIDERS` JSON environment variable and set `SATORI_AI_ZERO_COST=true` (the default) to hide every model marked `paid`. Models marked `free` or `local` remain eligible in zero-cost mode. Cloud provider base URLs must use HTTPS; local inference services may use internal HTTP URLs such as Ollama on the Compose network.

Example provider configuration (replace placeholders; keep real keys in the uncommitted `.env` file). The `api_key` in this example is an operator-managed shared credential; omit it when users should supply their own key:

```json
[
  {
    "id": "ollama",
    "name": "Local Ollama",
    "kind": "local",
    "base_url": "http://ollama:11434/v1",
    "requires_api_key": false,
    "models": [
      {"id": "qwen2.5-coder:3b", "name": "Qwen Coder 3B", "cost_tier": "local", "supports_tools": false, "context_window": 8192}
    ]
  },
  {
    "id": "nvidia-nim",
    "name": "NVIDIA NIM",
    "kind": "cloud",
    "base_url": "https://integrate.api.nvidia.com/v1",
    "api_key": "REPLACE_WITH_SECRET",
    "models": [
      {"id": "nvidia-model-id", "name": "Configured NVIDIA model", "cost_tier": "free", "supports_tools": false}
    ]
  }
]
```

The initial provider registry and internal OpenAI-compatible router are implemented. The router targets one explicitly selected provider/model and never silently falls back; paid models remain blocked in ZERO-COST mode and otherwise require explicit trusted server authorization.

User/workspace BYO credentials can now be stored through authenticated API routes:
- `PUT /api/v1/ai/credentials` with JSON `{"provider_id":"nvidia-nim","api_key":"..." }` creates or replaces the caller's key.
- `GET /api/v1/ai/credentials` lists provider IDs and only the last four key characters; plaintext and ciphertext are never returned.
- `DELETE /api/v1/ai/credentials/{provider_id}` removes the credential.
- Without `X-Workspace-ID`, credentials belong to the authenticated user. With that header, the credential belongs to the selected workspace; only workspace owners/admins may create, replace or delete shared keys. Members may view the shared key's masked metadata.
- Only enabled cloud providers already defined in `SATORI_AI_PROVIDERS` can receive user keys. Arbitrary user-supplied provider URLs are not accepted.

Set `SATORI_AI_CREDENTIALS_ENCRYPTION_KEY` to a URL-safe/base64-encoded 32-byte key (generate with `openssl rand -base64 32`). The API encrypts keys with AES-256-GCM, random 96-bit nonces and additional authenticated data bound to provider and tenant scope. PostgreSQL applies forced row-level security to the credential table. Keep the master key stable, secret and backed up; key rotation is not yet automated. Never commit this value.

Important limitation: stored BYO keys are not yet connected to chat execution. The router still uses operator-configured provider credentials; user-key resolution, user consent, usage/cost ledger, quotas and spending caps are the next security gates. No user-paid request is made by merely saving a key.


## Fact-checking integrations

The authenticated read-only endpoints provide two distinct operations:

- `GET /api/v1/fact-check/search?q=...` returns publisher-authored ClaimReview records from Google Fact Check Tools.
- `GET /api/v1/fact-check/match?q=...` searches ClaimReview and ranks candidate records by normalized token overlap with the submitted claim or news headline. Each candidate includes a similarity score, algorithm identifier and explicit explanation that text similarity is not fact confirmation.

Both operations preserve each publisher's own rating, review date and source URL. Satori does not create a unified truth verdict. A missing match does not prove a claim true or false. The matcher is intentionally lexical and language-agnostic; it is a candidate-discovery aid, not semantic entailment, event identity resolution or evidence corroboration. The Google API key is configured through `SATORI_GOOGLE_FACT_CHECK_API_KEY`; without it, requests fail closed with HTTP 503.

The source catalog is deliberately conservative:

- **FactCheck.org:** official feed catalogued but disabled. Its copyright policy requires attribution, a prominent link and notification before republication; obtain and record the required approval before enabling the current raw-feed storage pipeline.
- **Snopes:** source blocked for automated ingestion. Its terms prohibit automated copying/storage and it states that no public API is available; use direct links only unless a written data license is obtained.
- **Full Fact:** candidate only; the publisher reserves copyright and asks users to request a license.
- **PolitiFact:** source blocked for database ingestion. Its terms prohibit storing/archiving significant portions or creating a database from site content. Its official RSS feed is catalogued but disabled.

All catalogued source endpoints remain disabled. No publisher feed payload or article text is ingested. The registry records official terms URLs, policy notes and robots review state. Re-evaluate terms before changing a source to enabled. This is an engineering policy gate, not a legal opinion.


Event-linked lookup is available at authenticated, read-only `GET /api/v1/fact-check/events/{event_id}`. It reads the current event title/description from the existing event model, queries ClaimReview, and returns candidate reviews with the same transparent text-similarity score. No event-to-review association is persisted. A disagreement is surfaced only when at least two distinct publishers attach exact, normalized-identical claim text to explicitly opposite unambiguous labels (currently a conservative allowlist of true/false-style labels). Nuanced labels such as “Misleading”, “Mixed” or “Unsubstantiated” remain unclassified and are never forced into a binary direction. A surfaced disagreement means publishers' labels differ; it is not a Satori truth verdict or proof that the reviews concern the same real-world event.


Event source coverage is available at authenticated read-only `GET /api/v1/news/events/{event_id}/coverage`. It summarizes currently linked publication versions, registered sources, publishers and event-document relation types, preserving source URLs and publication timestamps. Repeated relation rows for one document version are deduplicated. These counts describe coverage, not truth or independent corroboration; republications may share one origin. The endpoint does not create new event links or store article text. The `limit` parameter (1–100, default 50) applies to unique publication versions after relation aggregation, not raw relation rows. The response includes `item_limit`, `items_truncated`, and `coverage_truncated`; when truncated, publication/source/publisher counts and duplicate/headline analysis describe only the returned subset and must not be treated as complete event-wide totals. It also exposes `analysis_scope` (`complete_event` or `returned_subset`) and `analysis_is_complete` so downstream clients can reliably distinguish full-event analysis from analysis of the returned page. Coverage supports bounded offset pagination (`limit` 1–100, `offset` 0–10,000), returns `page_offset`, API-calculated `previous_offset`, and `next_offset`, and uses a deterministic tie-breaker. The UI uses the server-provided previous offset rather than reconstructing pagination arithmetic. A later page is always marked as a subset even when it is the final page; clients can navigate back and forward without treating one page as complete event-wide analysis. Relation types are aggregated per document version before pagination so multiple links do not consume the publication limit.


Near-duplicate headline discovery is a separate, conservative candidate signal in event coverage. It compares normalized article headlines across distinct publishers, requires normalized titles of 48–300 characters and at least six words, at least 0.92 character-sequence similarity, and ignores pairs published more than 72 hours apart when both timestamps are known. Pairs already identified by an exact content hash are excluded from this weaker candidate list. It does not compare or expose article bodies, does not prove that two articles contain the same reporting, and never infers a common origin; every candidate keeps `origin_status: unknown` for human review. Exact SHA-256 content matches remain a separate, stronger signal.

The event coverage response also exposes explicit publication-lineage edges from `osint.source_lineage`. The edge list is capped at 200 and includes `provenance_edges_truncated: true` when more records exist; clients must not interpret a truncated list as a complete provenance graph. This endpoint does not recursively traverse lineage and does not infer a canonical origin. The News workspace renders exact-content duplicate groups, probable headline matches (clearly marked for manual review), and recorded parent/child publication links. It shows separate warnings when the publication list or lineage edge list is truncated, and escapes all publisher-controlled text while allowing only HTTP(S) source links. Confidence shown on a lineage edge is the recorded relation confidence, not a Satori verification score.


В интерфейсе coverage рядом с пагинацией показывается порядковый диапазон публикаций текущей страницы (например, «Показаны публикации 51–100») и номер страницы. Счётчик источников и издателей относится только к текущей странице; общий размер набора не выводится, поскольку API не выполняет отдельный полный COUNT-запрос.



### Global statistical provider inventory

`src/satori/statistical_catalog.py` maintains a typed, filterable inventory of international and national statistical providers. It currently covers the seven existing provider families (World Bank, Eurostat, FRED, IMF, OECD, UNdata and CKAN) and adds discovery records for ILOSTAT, FAOSTAT, WHO GHO, UNESCO UIS, UNCTAD, UNEP, IEA, ONS, Statistics Canada, ABS, INE Spain, Stats NZ and Ukraine's State Statistics Service.

The inventory distinguishes `implemented`, `candidate` and `review_required`; candidate records are not enabled ingestion endpoints. Use `list_statistical_providers(region=..., domain=..., status=..., query=...)` for catalogue filtering. Every real endpoint still requires its own reviewed source policy, current provider contract, licensing/retention decision, bounded transport and integration tests. Some entries intentionally have no API root because only a public discovery page is established; do not infer an API from a landing page.



### ILOSTAT data adapter

A bounded read-only ILOSTAT SDMX CSV client is available in `src/satori/ilostat.py`. It fetches an explicitly selected dataflow/key/provider slice, supports start/end periods, caps response bytes and observations, pins the production host by DNS, rejects redirects and validates path selectors. The result retains the original response bytes and decoded CSV rows for a caller-controlled persistence workflow. The adapter does not approve or activate an ingestion endpoint, and no raw payload is persisted automatically. ILOSTAT remains a candidate until its terms/retention policy and canonical statistics persistence mapping are approved.

WHO's legacy GHO OData endpoint is no longer treated as an active candidate: WHO states that it is deprecated and points to the newer World Health Data Hub/xMart API. The replacement is dataset-specific and requires endpoint and public-access review before integration.


### ILOSTAT canonical statistics ingestion

ILOSTAT now has a policy-gated ingestion adapter. Configure an explicitly selected endpoint with format `ilostat_sdmx_csv` and endpoint config fields `flow_ref`, `series_key`, optional `provider_ref` (default `all`), and optional `start_period` / `end_period`. The worker dispatches this format to the ILOSTAT service, which maps SDMX CSV observations (annual, semi-annual, quarterly, monthly, weekly and daily periods) into the shared dimensional statistics model used by UNdata, OECD and IMF.

The adapter preserves the flow, provider and series identifiers, period, frequency and other returned dimensions, unit, observation status, and original area code. Numeric values are parsed as finite decimals; missing values remain missing and malformed values fail the fetch. Dataset snapshots remain immutable and content-hash deduplicated through the existing repository. Raw CSV storage is performed only through the existing reviewed source-policy gate, which requires a current active source policy explicitly permitting raw storage.

**ILOSTAT remains a candidate and is not enabled or scheduled by default.** This integration does not approve source terms, create an endpoint, or authorize retention. A source must independently pass the source-policy review and be explicitly enabled before the worker can fetch it.


### Statistical source integration status

- ILOSTAT uses the reviewed `ilostat_sdmx_csv` endpoint format and is now accepted by the endpoint repository allowlist and worker dispatch. It remains a candidate: an endpoint must still be independently approved and enabled under the current source policy before any fetch or raw retention.
- FAOSTAT's current developer portal documents a bearer-authenticated REST API with domain-scoped data queries and JSON/CSV output. Satori records the production API base `https://faostatservices.fao.org/api/v1` as a discovery candidate only. API credentials/tokens are not embedded in the repository; no automated login or data ingestion is enabled.
- FAOSTAT also publishes bulk archives, but the full A–S and T–Z archives are very large. Prefer explicit bounded domain/dimension slices for a future adapter; confirm dataset-specific licensing, attribution, and redistribution conditions before retention or republication.


### FAOSTAT transport readiness

A bounded read-only FAOSTAT CSV client is available in `src/satori/faostat.py`. It requires an in-memory bearer token per request, restricts requests to the official HTTPS host and explicit domain codes, supports bounded area/year/item/element filters, rejects redirects, pins public DNS, and caps responses at 20 MiB / 10,000 rows. Tokens are not stored in endpoint configuration or logs. The canonical observation adapter and worker dispatch are implemented; FAOSTAT remains candidate-only and no source is enabled. Bulk archives are not supported. Review current FAO terms and dataset-specific reuse rights before any raw storage or redistribution.


### FAOSTAT normalization and ingestion

FAOSTAT domain CSV responses are normalized into the shared statistical observation model. Area, item, element, year, unit, flags, notes and other returned dimensions/attributes are retained. The worker supports the `faostat_csv` endpoint format; a worker-only `SATORI_FAOSTAT_API_TOKEN` supplies the bearer token and is never placed in endpoint configuration. The service checks the current reviewed source policy before any provider request or raw object write. FAOSTAT remains candidate-only: do not enable an endpoint until its source policy and dataset-specific reuse rights have been reviewed.


### Python namespace migration

The canonical Python distribution, source package and command namespace is `satori` (`src/satori/`). The historical `satory` import namespace is retained as a small compatibility shim; new code must use `satori.*`. Configuration prefers the `SATORI_*` environment prefix and continues to accept legacy `SATORY_*` names. Persistent database names, PostgreSQL roles, Docker volumes and storage paths retain their historical identifiers pending separate migrations.


## Satori Shade deployment boundary

Shade session routes are intentionally disabled unless the public API has shared
Redis plus SATORI_SHADE_CONTROL_URL and SATORI_SHADE_CONTROL_SECRET. When enabled,
session creation, New Identity and revocation are forwarded to a separate private
controller over HTTPS. The public API does not receive Docker access. Leave these
settings blank until a private controller is deployed behind TLS/mTLS and its
network is restricted to the API.

The controller is started with satori-shade-controller and requires Redis, a
fixed browser image reference, a fixed Tor gateway image reference, and access to
the Docker Engine socket. Only the isolated controller may receive that socket;
it is effectively host-administrative. Do not publish its port 8081 to the public
internet. The controller binds to 127.0.0.1:8081 by default; only change the bind
host when a private TLS/mTLS ingress and network firewall are in place. Configure
SATORI_SHADE_CONTROL_URL to the private HTTPS endpoint and
generate a unique 256-bit bearer secret for SATORI_SHADE_CONTROL_SECRET, delivered
through a secret manager. Do not put secrets in image layers or source control.

A dedicated non-root Chromium image is defined at
`infra/shade/browser/Dockerfile`. It contains a per-session authenticated browser
agent with tab management, v3 onion navigation, JPEG screenshots and bounded
mouse/text/key/scroll input. Chromium uses the session Tor SOCKS guard; the
browser container has no published ports, host mounts or Docker socket. Browser
control tokens and Tor bridge lines are injected into volatile tmpfs files rather
than Docker environment metadata.

Build the development image with:

```bash
docker build -f infra/shade/browser/Dockerfile -t satori-shade-browser:dev .
```

The browser agent binds to container loopback only; it has no published port and
cannot be reached from the Tor gateway. The host controller still has no private
Docker-exec transport into it, and public/mobile
screenshot streaming and input forwarding are not wired. The current service is
therefore still not a usable public onion browser. Do not enable it for users until
the private relay, TLS deployment, Docker isolation, Tor-only egress and real-daemon
security tests are complete.

# Satory — developer handoff

> Snapshot: 2027-01-01  
> Repository: `2vn88br2s8-collab/Satory`  
> Branch targeted by this handoff: `feature/reintegrate-global-statistics`  
> Status: engineering handoff, not a production-readiness declaration.

## 1. Product and engineering direction

Satory is a global intelligence and situational-awareness platform. It is intended to build an evidence-grounded, continuously updated picture of events, institutions, entities, risks and change over time from open sources and structured datasets.

Core principles:

- Preserve provenance: source, publisher, canonical URL, publication/observation time, retrieval time, licence and retention policy.
- Keep facts, attributed statements, analytical assessments, hypotheses and machine-generated inferences distinct.
- Make claims traceable to source documents and evidence; expose contradictions and uncertainty rather than manufacturing a single truth score.
- Treat automated alerts and similarity matches as review candidates, not confirmation.
- Support historical reconstruction without silently rewriting what was known at an earlier point in time.
- Keep scenario modelling user-directed; the system must not autonomously make consequential decisions or take external action.
- Respect source terms, robots policies, redistribution rights and retention restrictions before ingestion or publication.

The planned user experience includes a 3D Earth (CesiumJS), independently switchable geospatial and thematic layers, timelines, entity profiles, source/document research, event coverage, alerts and user-directed scenario analysis. The README describes planned capabilities; do not assume every listed UI capability is implemented.

## 2. Architecture overview

The current direction is a modular monolith with separately deployed background workers and a security-isolated Satori Shade controller boundary.

```text
External feeds / APIs / datasets
            |
            v
 Source registry + policy approval
            |
            v
 Scheduler -> durable PostgreSQL job queue -> workers
            |                                |
            |                                +--> bounded provider adapters
            |                                +--> parsing / normalization
            |                                +--> object storage (policy-gated)
            v
 PostgreSQL canonical records
   - sources, fetch runs, documents, versions
   - events, claims, evidence, entities, relations
   - statistics datasets / dimensions / observations
   - workspaces, memberships, audit and job state
            |
            +--> lexical search (PostgreSQL FTS)
            +--> optional semantic search (pgvector + external TEI)
            +--> PostGIS map/event queries
            |
            v
 FastAPI API -> authenticated clients / web UI
            |
            +--> optional private Shade control API
                      |
                      v
             isolated Shade controller
                -> Docker-managed sessions
                -> Tor gateway + browser container
```

PostgreSQL is the canonical system of record. Search indexes, map features and other projections must remain traceable to canonical records and be rebuildable where practical. Redis is used for short-lived shared coordination/rate limiting and queue/fencing functions; it is not canonical product data.

### Main boundaries

1. **Source governance** — a source begins as a disabled candidate. Terms, robots, access method, retention and redistribution permissions must be reviewed before activation.
2. **Ingestion** — adapters perform bounded, allowlisted network requests, normalize provider payloads and persist through policy-aware services.
3. **Evidence and analysis** — preserve document/version provenance and distinguish extracted or attributed content from analytical interpretation.
4. **Workspace isolation** — authenticated requests resolve a user and workspace; database RLS provides a second tenant-isolation boundary.
5. **Search and geospatial** — lexical retrieval is available without an embedding service; semantic retrieval is optional. Spatial filtering uses PostGIS.
6. **Shade** — public API must not receive Docker socket access. Only the isolated private controller may manage browser containers.

## 3. Technology stack

| Area | Current implementation / direction |
|---|---|
| Runtime | Python 3.12 |
| API | FastAPI |
| Persistence | SQLAlchemy 2, Alembic |
| Database | PostgreSQL 16 |
| Spatial | PostGIS |
| Vector retrieval | pgvector |
| Queue / shared coordination | PostgreSQL durable jobs; Redis 7.4 for shared short-lived coordination and rate limiting |
| Ingestion | RSS/Atom, GeoJSON REST, bounded provider-specific statistical adapters |
| Semantic embeddings | External Text Embeddings Inference endpoint; selected baseline BAAI/bge-m3, 1024 dimensions |
| Object storage | Persistent local volume for development; optional S3-compatible backend |
| Edge / TLS | Caddy in the production Compose overlay |
| Browser isolation | Docker-based Satori Shade browser and Tor gateway; private controller boundary |
| Frontend / globe | CesiumJS is the stated globe direction; verify actual client implementation before extending it |

Canonical Python distribution and import namespace is `satori` under `src/satori/`. The historical `satory` import namespace remains a compatibility shim. Configuration prefers `SATORI_*`; legacy `SATORY_*` names are accepted during migration. Persistent database, role, volume and storage identifiers may retain historical spellings until separately migrated.

## 4. Data model and persistence

The logical model separates at least:

- **Sources and policy:** source identity, provider, endpoint, access method, terms, robots review, enablement, retention and redistribution controls.
- **Fetch history:** fetch runs, raw feed objects, status, timing, hashes and errors.
- **Documents:** canonical document identity and immutable/versioned content snapshots.
- **Events:** event identity, time, type, location and links to source documents.
- **Claims and evidence:** claim text and attribution separated from evidence references and source passages.
- **Entities and relationships:** stable identity, aliases, typed relationships and temporal history.
- **Statistics:** provider/dataset metadata, dimensional series, periods, units, values, observation flags and immutable snapshots.
- **Workspaces and access:** users, external identity subject, workspace membership, role and audit records.
- **Jobs:** durable queue state, attempts, leases, retries and dead-letter handling.

Use migrations as the source of truth for schema changes. Do not edit an already-applied migration; add a new migration. Review RLS policies and database-role permissions whenever adding a tenant-owned table or query path. Preserve provenance and source-policy checks in every new ingestion adapter.

## 5. Backend capabilities documented in the repository

The current README documents the following implemented or partially implemented paths. Confirm source code and tests before changing contracts:

- OIDC bearer-token validation using configured issuer, audience and JWKS (RS256). Authenticated use requires provisioning the external token subject in `osint.app_users.external_subject`; there is no automatic user provisioning.
- Workspace selection via `X-Workspace-ID`, membership validation and transaction-scoped RLS context.
- Liveness/readiness and authenticated identity, workspace-context and search endpoints.
- PostgreSQL lexical search; optional semantic and hybrid retrieval through an external embedding endpoint.
- RSS/Atom and GeoJSON REST ingestion with durable PostgreSQL jobs, leases, retries and dead-letter handling.
- Source-policy-gated raw storage and article-body retrieval.
- GeoJSON event map API backed by PostGIS.
- Shared Redis-backed rate limiting for the authenticated OSM map path.
- Statistical provider inventory and bounded ILOSTAT / FAOSTAT adapters; candidate status does not mean approved or enabled ingestion.
- Read-only fact-check candidate lookup with explicit similarity limitations; it does not produce a Satory truth verdict.
- AI provider registry and router; BYO credentials are stored encrypted, but the README says user-key resolution is not yet wired into chat execution.
- Satori Shade controller/browser/Tor building blocks, with significant deployment and isolation gaps described below.

Treat endpoint details in README and source as the current contract. Add OpenAPI/API reference documentation when the API surface changes.

## 6. Satori Shade security boundary

Satori Shade is the anonymous Tor browser module. It is security-sensitive and must not be treated as an ordinary web feature.

- The public API must not receive Docker socket access.
- Only the isolated private controller may access the Docker Engine socket; this is effectively host-administrative.
- Do not publish controller port 8081 to the public internet.
- Keep browser containers non-root, without published ports, host mounts or Docker socket access.
- Browser egress must be constrained to the intended Tor path; reject clearnet, direct IP and UDP escape paths.
- Inject browser control tokens and Tor bridge material through volatile tmpfs files, not Docker environment metadata.
- Keep Shade session routes disabled until private controller URL/secret, TLS and network restrictions are correctly deployed.
- Keep controller replicas at one until cross-replica and Docker-boundary fencing is proven.
- Do not call Shade production-ready based only on image builds or unit tests. Real Docker/Tor fault-injection and network-boundary tests are required.

## 7. Development setup

The repository README is the authoritative quick-start. Its documented baseline is:

```bash
cp .env.example .env
# Set a local database password and required local settings.
docker compose up -d --build
make db-init
```

The API liveness endpoint is documented as `http://127.0.0.1:8000/health/live`.

Python checks documented by the repository:

```bash
pip install -e ".[dev]"
ruff check src tests
pytest
```

Before running commands, inspect the current Makefile, Compose files and `.env.example`; do not assume the README has remained synchronized with the branch. Never commit `.env`, provider credentials, OIDC secrets, encryption keys, Shade control secrets or user data.

For source registration, use the repository's source CLI and follow the source-policy approval flow. Never enable a source simply because an adapter exists. For semantic search, configure a controlled and approved TEI endpoint; the API/worker do not load embedding model weights themselves.

## 8. Roadmap and priorities

Priorities below are an engineering sequence, not a promise of delivery dates.

### P0 — establish a reproducible handoff baseline
- Confirm target branch, current commit, CI state and working-tree cleanliness.
- Reconcile README claims with actual source, migrations, tests and Compose configuration.
- Keep a single authoritative architecture decision record and update it when boundaries change.
- Ensure new developers can boot the local stack and run the essential test batch from a clean checkout.

### P1 — close backend correctness and tenant-security gaps
- Audit OIDC issuer/audience/JWKS validation, key rotation behavior, external-subject provisioning and failure modes against a real provider.
- Audit all tenant-owned tables, RLS policies, transaction context and service-role bypass paths.
- Verify workspace authorization on every new endpoint and background job.
- Add bounded pagination, query budgets, timeouts and structured error handling to external-facing APIs.
- Connect BYO AI credentials only after consent, key resolution, usage ledger, quotas and spending caps are implemented.

### P2 — ingestion and global data coverage
- Expand the global source registry across national statistical offices, central banks, ministries, regulators, customs, labor, energy, agriculture, environment, health and education agencies, public research institutes, intergovernmental bodies and reputable private providers.
- For each source, record official API/bulk/feed endpoint, authentication, terms, licence, retention, rate limits, coverage, update cadence and integration status.
- Prefer bounded API slices over enormous bulk archives when practical.
- Keep candidate/review-required sources disabled until their policy and retention review is complete.
- Add provider-specific adapters and integration tests in batches; preserve original identifiers and observation metadata.

### P3 — evidence quality and analytical workflows
- Improve document identity, versioning, deduplication and publication-lineage tracking.
- Make claim/evidence extraction auditable and reviewable; expose source independence and contradictory evidence.
- Improve entity resolution with explicit confidence and human correction.
- Keep fact-check matching, headline similarity and lineage signals clearly labelled as candidate signals, not truth determinations.
- Evaluate multilingual retrieval with reviewed, licensed datasets and record quality and latency metrics.

### P4 — map, timeline and client experience
- Build on the existing event GeoJSON API and CesiumJS direction.
- Add time-aware layers, filters, bounding-box and antimeridian handling, source/provenance display and confidence/uncertainty presentation.
- Implement historical snapshots and date-to-date comparison without rewriting past knowledge.
- Ensure the UI labels incomplete coverage and paginated subsets accurately.

### P5 — production operations and Satori Shade
- Deploy and exercise a real OIDC provider and user provisioning workflow.
- Prove Redis failover-safe fencing/authority for controller actions.
- Complete private controller TLS/mTLS deployment and certificate issuance/rotation.
- Prove Docker-boundary isolation, Tor-only egress and fail-closed behavior using real daemons and fault injection.
- Produce immutable image provenance and pin deployment artifacts by digest.
- Rehearse deployment on a clean server and test backup/restore in an isolated environment.
- Add external metrics, structured logs, dashboards, alerting, SLOs and incident/runbook procedures.
- Keep Shade unavailable to users until these gates pass.

## 9. Known production-readiness blockers

The following were recorded in the project engineering history as unresolved at the 2027-01-01 handoff point. Re-verify before relying on this list:

1. Redis failover-safe fencing / authoritative coordination for Shade controller actions.
2. Real OIDC provider round-trip and external user provisioning.
3. Live TLS certificate issuance/rotation and mTLS handshake at the private controller boundary.
4. Immutable image provenance and digest-pinned release process.
5. Clean-server deployment rehearsal.
6. Real Docker, Redis and Tor crash/fault-injection and isolation tests.
7. Backup/restore rehearsal with measured recovery objectives.
8. External observability, alerting and operational runbooks.

A passing CI run is evidence for the covered automated checks only. It is not evidence that the production deployment, external identity provider, backup recovery or Shade isolation has been validated.

## 10. Status reporting

The latest project notes available for this handoff estimated backend/server implementation readiness at approximately **50%**. This is an estimate, not a measured coverage metric. It must be refreshed against the current branch and verified deployment evidence.

Report three separate dimensions:

- **Implemented:** code and configuration exist.
- **CI-verified:** automated tests/builds pass for the relevant behavior.
- **Production-verified:** exercised against real external services and a representative deployment, including recovery and security tests.

Do not convert CI success into production readiness. Record blockers, evidence, commit SHA and date with every status update.

## 11. First tasks for the incoming developer

1. Read this document and the root README before changing code.
2. Check out the active development branch and record its HEAD SHA.
3. Inspect `pyproject.toml`, `Makefile`, `.env.example`, Compose files, migrations and CI workflows.
4. Run the smallest essential test batch first; then run database/integration suites where Docker is available.
5. Compare this handoff against the actual source tree and update inaccurate statements with evidence.
6. Pick one P0/P1 item, write acceptance criteria, implement it with tests, and update this handoff or a focused follow-up document in the same change.
7. Do not activate new data sources, expose Shade routes, alter RLS or change production secrets without explicit policy/security review.

## 12. Documentation map

- Root `README.md`: product overview, local development and current feature notes.
- `docs/deployment/PRODUCTION_DEPLOYMENT.md`: production Compose baseline and deployment requirements.
- `docs/engineering/ENVIRONMENT_VARIABLE_MIGRATION.md`: environment variable prefix migration.
- `database/ddl/001_initial_schema.sql`: initial schema DDL; versioned migrations remain authoritative for later changes.
- `src/satori/`: canonical application and adapter namespace.
- `infra/shade/`: Shade browser/controller infrastructure.

This handoff is intentionally explicit about uncertainty. When source code, CI or production evidence disagrees with this document, the executable implementation and latest verified evidence take precedence; update the document in the same pull request.

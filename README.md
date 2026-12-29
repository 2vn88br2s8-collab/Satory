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

- Layered interactive world map with time navigation, filters, areas of interest, provenance, and confidence indicators.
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

This repository is an initial project foundation. The database DDL is a draft and must be reviewed and tested against a disposable PostgreSQL 16 environment before production use. Required PostgreSQL extensions must be installed by the database administrator. A workspace-scoped row-level security baseline and a separate least-privileged application role have been applied and smoke-tested against PostgreSQL 16 in CI. Authenticated request-context handling is still pending; do not expose workspace data until authentication and API transaction context are implemented.

## Documentation

Project requirements and architecture decisions are being developed alongside this repository. Implementation should follow reviewed specifications and preserve traceability from analytical outputs to their underlying evidence.

## License

No license has been selected yet. Until a license is added, default copyright applies; do not assume the code is licensed for reuse.


## Local development

Requirements: Docker Compose and Python 3.12+.

1. Copy `.env.example` to `.env` and set a local database password.
2. Start the services: `docker compose up -d --build`.
3. Apply the versioned database migration and verify the schema: `make db-init`.
4. Open the API health endpoint at `http://127.0.0.1:8000/health/live`.

The database container is built with PostgreSQL 16, PostGIS, and pgvector. Database ports are bound to localhost by default. The initial migration applies `database/ddl/001_initial_schema.sql`; the separate verification script checks required extensions and the expected schema footprint.

The API currently exposes liveness and database-readiness endpoints only. A first RSS/Atom adapter is implemented with conditional HTTP requests, ETag/Last-Modified handling, bounded response size, and retry classification; persistence, scheduling, source registry APIs, and authentication are not implemented yet. RLS migrations and isolation smoke tests have passed against an ephemeral PostgreSQL 16 instance in CI (87 tables and all required extensions). The API does not yet set authenticated request context, so workspace data must not be exposed.

Run Python checks with `pip install -e ".[dev]"`, `ruff check src tests`, and `pytest`.

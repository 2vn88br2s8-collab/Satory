-- ============================================================================
-- Global OSINT Platform — PostgreSQL DDL
-- Version: 1.0-draft | PostgreSQL 16+
-- Extensions required: PostGIS, pgvector, pg_trgm, btree_gist
--
-- This script creates the schema only. It does not create a database, roles,
-- secrets, object storage buckets, workers, or application code.
--
-- Review before production:
--   1) Confirm pgvector package/version and embedding model dimensions.
--   2) Confirm retention, RLS/workspace isolation, and source licensing policies.
--   3) Run against a disposable PostgreSQL 16 instance and execute integration tests.
--   4) For production, split into ordered Alembic revisions and deploy with backups.
-- ============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE SCHEMA IF NOT EXISTS osint;
SET LOCAL search_path = osint, public;

-- Common trigger for mutable registry/aggregate rows.
CREATE OR REPLACE FUNCTION osint.set_updated_at()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

-- ============================================================================
-- 1. Users, workspaces, audit
-- ============================================================================

CREATE TABLE app_users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_subject varchar(255) NOT NULL UNIQUE,
    display_name text,
    email_hash bytea,
    status varchar(24) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','disabled','pending','deleted')),
    locale varchar(16),
    timezone varchar(64),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workspaces (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    workspace_type varchar(20) NOT NULL DEFAULT 'personal'
        CHECK (workspace_type IN ('personal','team','organization')),
    owner_user_id uuid REFERENCES app_users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workspace_members (
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    role varchar(32) NOT NULL CHECK (role IN ('owner','admin','analyst','viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);

CREATE TABLE audit_log (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    actor_user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    action varchar(80) NOT NULL,
    object_type varchar(80) NOT NULL,
    object_id uuid,
    before_data jsonb,
    after_data jsonb,
    reason text,
    request_id uuid,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE review_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_type varchar(40) NOT NULL,
    object_type varchar(60) NOT NULL,
    object_id uuid NOT NULL,
    priority smallint NOT NULL DEFAULT 0,
    status varchar(24) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','in_progress','resolved','dismissed')),
    assigned_user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);

-- ============================================================================
-- 2. Source registry, licenses, ingestion and immutable raw objects
-- ============================================================================

CREATE TABLE source_publishers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    publisher_type varchar(40) NOT NULL,
    country_code char(2),
    website_url text,
    description text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE licenses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    license_url text,
    license_code varchar(80),
    terms_summary text,
    allow_storage boolean NOT NULL DEFAULT false,
    allow_derivatives boolean NOT NULL DEFAULT false,
    allow_redistribution boolean NOT NULL DEFAULT false,
    attribution_required boolean NOT NULL DEFAULT true,
    valid_from timestamptz,
    valid_to timestamptz,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from)
);

CREATE TABLE sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    publisher_id uuid REFERENCES source_publishers(id) ON DELETE SET NULL,
    name text NOT NULL,
    source_type varchar(40) NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'candidate'
        CHECK (status IN ('candidate','active','degraded','paused','retired','blocked')),
    country_code char(2),
    default_language varchar(16),
    reliability_grade char(1)
        CHECK (reliability_grade IS NULL OR reliability_grade IN ('A','B','C','D','E','F')),
    coverage_geography jsonb,
    coverage_topics text[],
    expected_interval interval,
    expected_latency interval,
    license_id uuid REFERENCES licenses(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE source_endpoints (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    endpoint_url text NOT NULL,
    access_method varchar(24) NOT NULL,
    format varchar(24) NOT NULL,
    auth_secret_ref text,
    rate_limit_per_minute integer CHECK (rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0),
    rate_limit_daily integer CHECK (rate_limit_daily IS NULL OR rate_limit_daily > 0),
    poll_interval interval,
    is_enabled boolean NOT NULL DEFAULT true,
    config jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id, endpoint_url)
);

CREATE TABLE source_policy_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    license_id uuid REFERENCES licenses(id) ON DELETE SET NULL,
    terms_url text,
    retention_policy jsonb NOT NULL DEFAULT '{}'::jsonb,
    redistribution_policy jsonb NOT NULL DEFAULT '{}'::jsonb,
    robots_policy varchar(24),
    reviewed_at timestamptz,
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from)
);

CREATE TABLE fetch_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    endpoint_id uuid REFERENCES source_endpoints(id) ON DELETE SET NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    status varchar(24) NOT NULL
        CHECK (status IN ('queued','running','succeeded','partial','failed','cancelled')),
    http_status integer CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),
    items_seen integer NOT NULL DEFAULT 0 CHECK (items_seen >= 0),
    items_saved integer NOT NULL DEFAULT 0 CHECK (items_saved >= 0),
    error_code varchar(80),
    error_detail text,
    cursor_before text,
    cursor_after text,
    request_fingerprint bytea,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);

CREATE TABLE raw_objects (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    fetch_run_id uuid REFERENCES fetch_runs(id) ON DELETE SET NULL,
    external_id text,
    canonical_url text,
    storage_uri text NOT NULL,
    media_type varchar(120),
    byte_size bigint CHECK (byte_size IS NULL OR byte_size >= 0),
    sha256 bytea NOT NULL CHECK (octet_length(sha256) = 32),
    etag text,
    http_last_modified timestamptz,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    content_language varchar(16),
    retention_until timestamptz,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE source_lineage (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    child_raw_object_id uuid NOT NULL REFERENCES raw_objects(id) ON DELETE RESTRICT,
    parent_raw_object_id uuid NOT NULL REFERENCES raw_objects(id) ON DELETE RESTRICT,
    lineage_type varchar(32) NOT NULL
        CHECK (lineage_type IN ('republication','translation','quote','derived_from','archive_copy')),
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    method varchar(32) NOT NULL,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (child_raw_object_id <> parent_raw_object_id),
    UNIQUE (child_raw_object_id, parent_raw_object_id, lineage_type)
);

CREATE TABLE source_lineage_groups (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    canonical_origin_raw_object_id uuid REFERENCES raw_objects(id) ON DELETE SET NULL,
    group_method varchar(32) NOT NULL,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- ============================================================================
-- 3. Documents, immutable versions, chunks, embeddings, jobs and model runs
-- ============================================================================

CREATE TABLE documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    canonical_url text,
    document_type varchar(40) NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    latest_version_at timestamptz,
    current_version_id uuid,
    status varchar(24) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','withdrawn','unavailable','restricted','archived')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE document_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES documents(id) ON DELETE RESTRICT,
    raw_object_id uuid NOT NULL REFERENCES raw_objects(id) ON DELETE RESTRICT,
    version_number integer NOT NULL CHECK (version_number > 0),
    title text,
    body_text text,
    language varchar(16),
    published_at timestamptz,
    source_updated_at timestamptz,
    captured_at timestamptz NOT NULL DEFAULT now(),
    content_hash bytea NOT NULL,
    change_summary text,
    extraction_status varchar(24) NOT NULL DEFAULT 'pending'
        CHECK (extraction_status IN ('pending','succeeded','partial','failed','skipped')),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (document_id, version_number),
    UNIQUE (document_id, content_hash),
    UNIQUE (document_id, id)
);

ALTER TABLE documents
    ADD CONSTRAINT fk_documents_current_version
    FOREIGN KEY (id, current_version_id)
    REFERENCES document_versions(document_id, id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE document_chunks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_version_id uuid NOT NULL REFERENCES document_versions(id) ON DELETE RESTRICT,
    chunk_index integer NOT NULL CHECK (chunk_index >= 0),
    text_content text NOT NULL,
    char_start integer,
    char_end integer,
    page_number integer,
    timecode_start interval,
    timecode_end interval,
    token_count integer CHECK (token_count IS NULL OR token_count >= 0),
    content_hash bytea NOT NULL,
    CHECK (char_start IS NULL OR char_start >= 0),
    CHECK (char_end IS NULL OR char_start IS NULL OR char_end >= char_start),
    UNIQUE (document_version_id, chunk_index)
);

-- Dimension intentionally unconstrained until the embedding model is finalized.
CREATE TABLE document_embeddings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_chunk_id uuid NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    model_key varchar(120) NOT NULL,
    embedding vector NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_chunk_id, model_key)
);

CREATE TABLE processing_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_type varchar(60) NOT NULL,
    object_type varchar(60) NOT NULL,
    object_id uuid NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','succeeded','failed','cancelled','dead_letter')),
    priority smallint NOT NULL DEFAULT 0,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
    available_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    locked_by text,
    last_error text,
    idempotency_key text UNIQUE,
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at)
);

CREATE TABLE model_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_type varchar(60) NOT NULL,
    provider varchar(80) NOT NULL,
    model_name varchar(120) NOT NULL,
    model_version varchar(120),
    prompt_version varchar(120),
    input_hash bytea NOT NULL,
    output_hash bytea,
    status varchar(24) NOT NULL
        CHECK (status IN ('running','succeeded','partial','failed','cancelled')),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    input_tokens integer CHECK (input_tokens IS NULL OR input_tokens >= 0),
    output_tokens integer CHECK (output_tokens IS NULL OR output_tokens >= 0),
    cost numeric(14,6) CHECK (cost IS NULL OR cost >= 0),
    error_detail text,
    parameters jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);

-- ============================================================================
-- 4. Entities, names, identifiers and resolution history
-- ============================================================================

CREATE TABLE entities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type varchar(40) NOT NULL,
    canonical_name text NOT NULL,
    short_description text,
    lifecycle_status varchar(24) NOT NULL DEFAULT 'active'
        CHECK (lifecycle_status IN ('active','historical','merged','disputed','unknown')),
    primary_country_code char(2),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE entity_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    version_no integer NOT NULL CHECK (version_no > 0),
    display_name text NOT NULL,
    entity_type varchar(40) NOT NULL,
    description text,
    status varchar(40),
    jurisdiction_code varchar(32),
    valid_from timestamptz,
    valid_to timestamptz,
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    change_reason text,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from),
    UNIQUE (entity_id, version_no)
);

CREATE TABLE entity_names (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    name text NOT NULL,
    normalized_name text NOT NULL,
    language varchar(16),
    name_type varchar(24) NOT NULL
        CHECK (name_type IN ('official','short','alias','former','transliteration','endonym','exonym')),
    script_code varchar(16),
    valid_from date,
    valid_to date,
    source_document_version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE TABLE entity_identifiers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    scheme varchar(80) NOT NULL,
    identifier_value text NOT NULL,
    issuing_authority text,
    valid_from date,
    valid_to date,
    source_document_version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    UNIQUE (scheme, issuing_authority, identifier_value)
);

CREATE TABLE entity_merge_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    target_entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    action varchar(16) NOT NULL CHECK (action IN ('merge','split','reverse')),
    reason text NOT NULL,
    decision_status varchar(24) NOT NULL
        CHECK (decision_status IN ('proposed','approved','rejected','reversed')),
    decided_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    decided_at timestamptz NOT NULL DEFAULT now(),
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    CHECK (source_entity_id <> target_entity_id)
);

-- ============================================================================
-- 5. Places, geometries and territorial boundary history
-- ============================================================================

CREATE TABLE places (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    place_type varchar(40) NOT NULL,
    canonical_name text NOT NULL,
    parent_place_id uuid REFERENCES places(id) ON DELETE SET NULL,
    country_code char(2),
    geonames_id bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE place_names (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    place_id uuid NOT NULL REFERENCES places(id) ON DELETE RESTRICT,
    name text NOT NULL,
    language varchar(16),
    name_type varchar(24) NOT NULL,
    valid_from date,
    valid_to date,
    source_document_version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE TABLE place_geometries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    place_id uuid NOT NULL REFERENCES places(id) ON DELETE RESTRICT,
    geom geometry(Geometry,4326) NOT NULL,
    geometry_type varchar(24) NOT NULL,
    accuracy_m numeric(12,2) CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
    scale_denominator integer CHECK (scale_denominator IS NULL OR scale_denominator > 0),
    method varchar(40) NOT NULL,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    source_document_version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
    valid_from timestamptz,
    valid_to timestamptz,
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    CHECK (ST_IsValid(geom)),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from)
);

CREATE TABLE territories (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    place_id uuid NOT NULL UNIQUE REFERENCES places(id) ON DELETE RESTRICT,
    territory_kind varchar(40) NOT NULL
        CHECK (territory_kind IN ('state','administrative','disputed','claimed','occupied','other')),
    sovereignty_status varchar(40),
    iso_code varchar(16),
    legal_context text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE boundary_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    territory_id uuid NOT NULL REFERENCES territories(id) ON DELETE RESTRICT,
    geom geometry(MultiPolygon,4326) NOT NULL,
    boundary_source text NOT NULL,
    legal_basis text,
    valid_from date,
    valid_to date,
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    notes text,
    CHECK (ST_IsValid(geom)),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from)
);

-- ============================================================================
-- 6. Events, storylines, claims and evidence
-- ============================================================================

CREATE TABLE events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type varchar(60) NOT NULL,
    canonical_title text NOT NULL,
    summary text,
    event_status varchar(24) NOT NULL DEFAULT 'open'
        CHECK (event_status IN ('open','developing','ended','cancelled','disputed','archived')),
    first_observed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE event_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    version_no integer NOT NULL CHECK (version_no > 0),
    title text NOT NULL,
    description text,
    event_type varchar(60) NOT NULL,
    occurred_from timestamptz,
    occurred_to timestamptz,
    date_precision varchar(20) NOT NULL
        CHECK (date_precision IN ('exact','day','month','year','range','approximate','unknown')),
    time_zone varchar(64),
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    status varchar(24) NOT NULL,
    change_reason text,
    CHECK (occurred_to IS NULL OR occurred_from IS NULL OR occurred_to >= occurred_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from),
    UNIQUE (event_id, version_no)
);

CREATE TABLE event_documents (
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    document_version_id uuid NOT NULL REFERENCES document_versions(id) ON DELETE RESTRICT,
    relation_type varchar(32) NOT NULL
        CHECK (relation_type IN ('reports','announces','updates','corrects','analyzes','archives')),
    relevance numeric(5,4) CHECK (relevance IS NULL OR relevance BETWEEN 0 AND 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, document_version_id, relation_type)
);

CREATE TABLE storylines (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL,
    description text,
    status varchar(24) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','paused','resolved','archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE storyline_events (
    storyline_id uuid NOT NULL REFERENCES storylines(id) ON DELETE CASCADE,
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    sequence_no integer,
    relation_type varchar(32) NOT NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    added_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    PRIMARY KEY (storyline_id, event_id)
);

CREATE TABLE claims (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_text text NOT NULL,
    claim_type varchar(40) NOT NULL,
    epistemic_kind varchar(24) NOT NULL
        CHECK (epistemic_kind IN ('fact_assertion','party_statement','estimate','hypothesis','model_inference')),
    status varchar(24) NOT NULL DEFAULT 'unverified'
        CHECK (status IN ('confirmed','probable','unverified','disputed','refuted','withdrawn')),
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    language varchar(16),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_reviewed_at timestamptz,
    review_state varchar(24) NOT NULL DEFAULT 'pending'
        CHECK (review_state IN ('pending','automated','human_reviewed','needs_review')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE claim_entities (
    claim_id uuid NOT NULL REFERENCES claims(id) ON DELETE RESTRICT,
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    semantic_role varchar(32) NOT NULL
        CHECK (semantic_role IN ('subject','object','agent','recipient','affected')),
    PRIMARY KEY (claim_id, entity_id, semantic_role)
);

CREATE TABLE claim_events (
    claim_id uuid NOT NULL REFERENCES claims(id) ON DELETE RESTRICT,
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    relation_type varchar(32) NOT NULL
        CHECK (relation_type IN ('describes','attributes','denies','qualifies')),
    PRIMARY KEY (claim_id, event_id, relation_type)
);

CREATE TABLE claim_places (
    claim_id uuid NOT NULL REFERENCES claims(id) ON DELETE RESTRICT,
    place_id uuid NOT NULL REFERENCES places(id) ON DELETE RESTRICT,
    relation_type varchar(32) NOT NULL
        CHECK (relation_type IN ('occurred_in','affected','mentioned','observed_from')),
    PRIMARY KEY (claim_id, place_id, relation_type)
);

CREATE TABLE evidence_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_version_id uuid REFERENCES document_versions(id) ON DELETE RESTRICT,
    raw_object_id uuid REFERENCES raw_objects(id) ON DELETE RESTRICT,
    document_chunk_id uuid REFERENCES document_chunks(id) ON DELETE RESTRICT,
    evidence_type varchar(32) NOT NULL
        CHECK (evidence_type IN ('quote','table','image','dataset','official_record','observation')),
    locator jsonb NOT NULL,
    exact_excerpt text,
    excerpt_hash bytea,
    captured_at timestamptz NOT NULL DEFAULT now(),
    source_published_at timestamptz,
    quality_notes text,
    limitations text,
    CHECK (document_version_id IS NOT NULL OR raw_object_id IS NOT NULL)
);

CREATE TABLE claim_evidence (
    claim_id uuid NOT NULL REFERENCES claims(id) ON DELETE RESTRICT,
    evidence_item_id uuid NOT NULL REFERENCES evidence_items(id) ON DELETE RESTRICT,
    stance varchar(24) NOT NULL
        CHECK (stance IN ('supports','contradicts','contextualizes','mentions')),
    independence_group_id uuid REFERENCES source_lineage_groups(id) ON DELETE SET NULL,
    weight numeric(6,4) CHECK (weight IS NULL OR weight >= 0),
    assessment text,
    assessed_by varchar(24) NOT NULL CHECK (assessed_by IN ('rule','model','human')),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    PRIMARY KEY (claim_id, evidence_item_id, stance)
);

CREATE TABLE claim_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id uuid NOT NULL REFERENCES claims(id) ON DELETE RESTRICT,
    reviewer_user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    reviewer_type varchar(24) NOT NULL CHECK (reviewer_type IN ('human','automated','system')),
    previous_status varchar(24),
    new_status varchar(24) NOT NULL,
    rationale text NOT NULL,
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL
);

CREATE TABLE event_participants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    participant_role varchar(40) NOT NULL,
    role_description text,
    valid_from timestamptz,
    valid_to timestamptz,
    claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE TABLE event_locations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    place_id uuid REFERENCES places(id) ON DELETE SET NULL,
    geom geometry(Geometry,4326),
    location_role varchar(32) NOT NULL
        CHECK (location_role IN ('event_site','affected_area','report_origin','observation_site')),
    accuracy_m numeric(12,2) CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
    precision_level varchar(24) NOT NULL,
    method varchar(40) NOT NULL,
    source_document_version_id uuid REFERENCES document_versions(id) ON DELETE SET NULL,
    valid_from timestamptz,
    valid_to timestamptz,
    CHECK (geom IS NULL OR ST_IsValid(geom)),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (place_id IS NOT NULL OR geom IS NOT NULL)
);

CREATE TABLE event_relations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    from_event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    to_event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    relation_type varchar(40) NOT NULL
        CHECK (relation_type IN ('caused_by','part_of','escalates','deescalates','follows','related_to')),
    claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    valid_from timestamptz,
    valid_to timestamptz,
    CHECK (from_event_id <> to_event_id),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

-- ============================================================================
-- 7. Entity relationships and geographies
-- ============================================================================

CREATE TABLE relationship_types (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code varchar(80) NOT NULL UNIQUE,
    label text NOT NULL,
    description text,
    is_symmetric boolean NOT NULL DEFAULT false,
    inverse_type_id uuid REFERENCES relationship_types(id) ON DELETE SET NULL,
    domain_entity_types text[],
    range_entity_types text[]
);

CREATE TABLE relationship_assertions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    relationship_type_id uuid NOT NULL REFERENCES relationship_types(id) ON DELETE RESTRICT,
    object_entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    polarity varchar(16) NOT NULL CHECK (polarity IN ('positive','negative','uncertain')),
    epistemic_kind varchar(24) NOT NULL
        CHECK (epistemic_kind IN ('fact_assertion','party_statement','estimate','hypothesis','model_inference')),
    status varchar(24) NOT NULL
        CHECK (status IN ('confirmed','probable','unverified','disputed','refuted','withdrawn')),
    valid_from timestamptz,
    valid_to timestamptz,
    recorded_from timestamptz NOT NULL DEFAULT now(),
    recorded_to timestamptz,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    method varchar(24) NOT NULL CHECK (method IN ('source','rule','manual','analytical')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (subject_entity_id <> object_entity_id),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    CHECK (recorded_to IS NULL OR recorded_to > recorded_from)
);

CREATE TABLE relationship_evidence (
    relationship_id uuid NOT NULL REFERENCES relationship_assertions(id) ON DELETE RESTRICT,
    evidence_item_id uuid NOT NULL REFERENCES evidence_items(id) ON DELETE RESTRICT,
    stance varchar(24) NOT NULL CHECK (stance IN ('supports','contradicts','contextualizes')),
    PRIMARY KEY (relationship_id, evidence_item_id, stance)
);

CREATE TABLE entity_geographies (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    place_id uuid NOT NULL REFERENCES places(id) ON DELETE RESTRICT,
    relation_type varchar(40) NOT NULL
        CHECK (relation_type IN ('headquartered_in','operates_in','located_in','jurisdiction','area_of_activity')),
    valid_from timestamptz,
    valid_to timestamptz,
    source_claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE TABLE entity_mentions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_version_id uuid NOT NULL REFERENCES document_versions(id) ON DELETE RESTRICT,
    document_chunk_id uuid REFERENCES document_chunks(id) ON DELETE SET NULL,
    entity_id uuid REFERENCES entities(id) ON DELETE SET NULL,
    surface_text text NOT NULL,
    start_offset integer,
    end_offset integer,
    mention_role varchar(32),
    resolution_status varchar(24) NOT NULL
        CHECK (resolution_status IN ('resolved','ambiguous','unresolved','rejected')),
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    CHECK (start_offset IS NULL OR start_offset >= 0),
    CHECK (end_offset IS NULL OR start_offset IS NULL OR end_offset >= start_offset)
);

-- ============================================================================
-- 8. Datasets, indicators and observations
-- ============================================================================

CREATE TABLE datasets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    name text NOT NULL,
    description text,
    publisher text,
    dataset_type varchar(40) NOT NULL,
    license_id uuid REFERENCES licenses(id) ON DELETE SET NULL,
    update_frequency interval,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dataset_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id uuid NOT NULL REFERENCES datasets(id) ON DELETE RESTRICT,
    version_label text,
    raw_object_id uuid NOT NULL REFERENCES raw_objects(id) ON DELETE RESTRICT,
    published_at timestamptz,
    retrieved_at timestamptz NOT NULL DEFAULT now(),
    schema_definition jsonb NOT NULL,
    content_hash bytea NOT NULL,
    UNIQUE (dataset_id, content_hash)
);

CREATE TABLE indicators (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code varchar(120) NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    domain varchar(40) NOT NULL,
    default_unit varchar(40),
    aggregation_method varchar(40),
    methodology text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE observations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_version_id uuid NOT NULL REFERENCES dataset_versions(id) ON DELETE RESTRICT,
    indicator_id uuid NOT NULL REFERENCES indicators(id) ON DELETE RESTRICT,
    place_id uuid REFERENCES places(id) ON DELETE RESTRICT,
    entity_id uuid REFERENCES entities(id) ON DELETE RESTRICT,
    period_start timestamptz,
    period_end timestamptz,
    observed_at timestamptz,
    published_at timestamptz,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    value_numeric numeric(24,8),
    value_text text,
    value_json jsonb,
    unit varchar(40),
    sample_size bigint CHECK (sample_size IS NULL OR sample_size >= 0),
    quality_flag varchar(24) NOT NULL DEFAULT 'unknown',
    methodology_version text,
    revision_no integer NOT NULL DEFAULT 1 CHECK (revision_no > 0),
    supersedes_observation_id uuid REFERENCES observations(id) ON DELETE SET NULL,
    CHECK (num_nonnulls(value_numeric, value_text, value_json) = 1),
    CHECK (period_end IS NULL OR period_start IS NULL OR period_end >= period_start)
);

CREATE TABLE observation_geographies (
    observation_id uuid NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
    place_geometry_id uuid NOT NULL REFERENCES place_geometries(id) ON DELETE RESTRICT,
    role varchar(24) NOT NULL,
    PRIMARY KEY (observation_id, place_geometry_id, role)
);

CREATE TABLE indicator_methodology_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    indicator_id uuid NOT NULL REFERENCES indicators(id) ON DELETE RESTRICT,
    version_label varchar(80) NOT NULL,
    methodology text NOT NULL,
    valid_from date,
    valid_to date,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    UNIQUE (indicator_id, version_label)
);

-- ============================================================================
-- 9. Satellite catalog and Earth-observation products
-- ============================================================================

CREATE TABLE satellite_operators (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    operator_type varchar(40) NOT NULL,
    country_code char(2)
);

CREATE TABLE satellite_missions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    operator_id uuid REFERENCES satellite_operators(id) ON DELETE SET NULL,
    name text NOT NULL,
    mission_type varchar(40) NOT NULL,
    status varchar(24) NOT NULL,
    launch_date date,
    end_date date,
    description text,
    CHECK (end_date IS NULL OR launch_date IS NULL OR end_date >= launch_date)
);

CREATE TABLE satellite_assets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    mission_id uuid NOT NULL REFERENCES satellite_missions(id) ON DELETE RESTRICT,
    name text NOT NULL,
    norad_catalog_number integer UNIQUE,
    international_designator varchar(32),
    object_type varchar(32) NOT NULL,
    status varchar(24) NOT NULL
);

CREATE TABLE orbital_element_sets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    satellite_asset_id uuid NOT NULL REFERENCES satellite_assets(id) ON DELETE RESTRICT,
    element_format varchar(16) NOT NULL,
    epoch timestamptz NOT NULL,
    mean_motion numeric(16,10),
    eccentricity numeric(16,12) CHECK (eccentricity IS NULL OR eccentricity BETWEEN 0 AND 1),
    inclination_deg numeric(12,8) CHECK (inclination_deg IS NULL OR inclination_deg BETWEEN 0 AND 180),
    raan_deg numeric(12,8),
    argument_perigee_deg numeric(12,8),
    mean_anomaly_deg numeric(12,8),
    raw_elements text NOT NULL,
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    retrieved_at timestamptz NOT NULL DEFAULT now(),
    valid_until timestamptz,
    quality_notes text,
    CHECK (valid_until IS NULL OR valid_until > epoch)
);

CREATE TABLE earth_observation_products (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    raw_object_id uuid NOT NULL REFERENCES raw_objects(id) ON DELETE RESTRICT,
    product_code text,
    sensor_name text,
    platform_name text,
    product_type varchar(40) NOT NULL,
    acquired_from timestamptz,
    acquired_to timestamptz,
    processing_level varchar(24),
    ground_resolution_m numeric(12,4) CHECK (ground_resolution_m IS NULL OR ground_resolution_m > 0),
    cloud_cover_pct numeric(5,2) CHECK (cloud_cover_pct IS NULL OR cloud_cover_pct BETWEEN 0 AND 100),
    crs varchar(40),
    footprint geometry(MultiPolygon,4326),
    storage_uri text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK (acquired_to IS NULL OR acquired_from IS NULL OR acquired_to >= acquired_from),
    CHECK (footprint IS NULL OR ST_IsValid(footprint))
);

CREATE TABLE eo_product_bands (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id uuid NOT NULL REFERENCES earth_observation_products(id) ON DELETE CASCADE,
    band_name varchar(80) NOT NULL,
    storage_uri text NOT NULL,
    wavelength_min_nm numeric(12,4),
    wavelength_max_nm numeric(12,4),
    nodata_value double precision,
    CHECK (wavelength_max_nm IS NULL OR wavelength_min_nm IS NULL OR wavelength_max_nm >= wavelength_min_nm),
    UNIQUE (product_id, band_name)
);

CREATE TABLE eo_derived_observations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id uuid NOT NULL REFERENCES earth_observation_products(id) ON DELETE RESTRICT,
    indicator_id uuid NOT NULL REFERENCES indicators(id) ON DELETE RESTRICT,
    place_id uuid REFERENCES places(id) ON DELETE RESTRICT,
    geom geometry(Geometry,4326),
    value_numeric numeric(24,8),
    unit varchar(40),
    algorithm_name text NOT NULL,
    algorithm_version text NOT NULL,
    computed_at timestamptz NOT NULL DEFAULT now(),
    quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK (geom IS NULL OR ST_IsValid(geom))
);

-- ============================================================================
-- 10. Transport aggregates and crisis information
-- ============================================================================

CREATE TABLE transport_nodes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    place_id uuid REFERENCES places(id) ON DELETE SET NULL,
    node_type varchar(24) NOT NULL
        CHECK (node_type IN ('airport','port','rail_hub','road_hub','other')),
    name text NOT NULL,
    operator_entity_id uuid REFERENCES entities(id) ON DELETE SET NULL,
    geom geometry(Point,4326),
    properties jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK (geom IS NULL OR ST_IsValid(geom))
);

CREATE TABLE transport_corridors (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    corridor_type varchar(24) NOT NULL,
    geom geometry(LineString,4326),
    status varchar(24) NOT NULL,
    valid_from timestamptz,
    valid_to timestamptz,
    source_claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    CHECK (geom IS NULL OR ST_IsValid(geom)),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);

CREATE TABLE transport_observations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    node_id uuid REFERENCES transport_nodes(id) ON DELETE RESTRICT,
    corridor_id uuid REFERENCES transport_corridors(id) ON DELETE RESTRICT,
    transport_mode varchar(24) NOT NULL,
    metric varchar(60) NOT NULL,
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL,
    value_numeric numeric(24,8),
    unit varchar(40),
    aggregation_level varchar(24) NOT NULL,
    delay_seconds integer CHECK (delay_seconds IS NULL OR delay_seconds >= 0),
    coverage_pct numeric(5,2) CHECK (coverage_pct IS NULL OR coverage_pct BETWEEN 0 AND 100),
    quality jsonb NOT NULL DEFAULT '{}'::jsonb,
    CHECK (period_end >= period_start),
    CHECK (num_nonnulls(node_id, corridor_id) = 1)
);

CREATE TABLE crisis_alerts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    alert_type varchar(40) NOT NULL,
    severity varchar(24),
    alert_status varchar(24) NOT NULL
        CHECK (alert_status IN ('forecast','warning','preliminary','confirmed','ended','cancelled')),
    title text NOT NULL,
    description text,
    issued_at timestamptz NOT NULL,
    effective_from timestamptz,
    effective_to timestamptz,
    area geometry(MultiPolygon,4326),
    instruction_url text,
    event_id uuid REFERENCES events(id) ON DELETE SET NULL,
    raw_object_id uuid REFERENCES raw_objects(id) ON DELETE SET NULL,
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from),
    CHECK (area IS NULL OR ST_IsValid(area))
);

CREATE TABLE crisis_impact_assessments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id uuid NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    place_id uuid REFERENCES places(id) ON DELETE RESTRICT,
    impact_type varchar(40) NOT NULL,
    value_numeric numeric(24,8),
    unit varchar(40),
    assessment_basis text NOT NULL,
    evidence_item_id uuid REFERENCES evidence_items(id) ON DELETE SET NULL,
    valid_at timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)
);

-- ============================================================================
-- 11. Monitoring, change detection and alert delivery
-- ============================================================================

CREATE TABLE monitoring_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE CASCADE,
    name text NOT NULL,
    rule_type varchar(40) NOT NULL,
    definition jsonb NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    threshold numeric(18,6),
    scope_filter jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE monitoring_subscriptions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL REFERENCES monitoring_rules(id) ON DELETE CASCADE,
    delivery_channel varchar(24) NOT NULL,
    quiet_hours jsonb,
    min_importance smallint NOT NULL DEFAULT 0,
    frequency varchar(24) NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (user_id, rule_id, delivery_channel)
);

CREATE TABLE change_detections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_id uuid REFERENCES monitoring_rules(id) ON DELETE SET NULL,
    object_type varchar(60) NOT NULL,
    object_id uuid NOT NULL,
    change_type varchar(40) NOT NULL,
    baseline jsonb,
    observed_value jsonb,
    threshold_value numeric(18,6),
    detected_at timestamptz NOT NULL DEFAULT now(),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    explanation text,
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    review_state varchar(24) NOT NULL DEFAULT 'pending'
);

CREATE TABLE alerts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    change_detection_id uuid REFERENCES change_detections(id) ON DELETE SET NULL,
    event_id uuid REFERENCES events(id) ON DELETE SET NULL,
    claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    title text NOT NULL,
    summary text,
    importance smallint NOT NULL DEFAULT 0,
    status varchar(24) NOT NULL DEFAULT 'new'
        CHECK (status IN ('new','acknowledged','resolved','dismissed','expired')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    CHECK (expires_at IS NULL OR expires_at >= created_at)
);

CREATE TABLE alert_deliveries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    alert_id uuid NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    channel varchar(24) NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sent','failed','skipped')),
    scheduled_at timestamptz NOT NULL,
    sent_at timestamptz,
    error text,
    UNIQUE (alert_id, user_id, channel)
);

-- ============================================================================
-- 12. Research, user-requested scenario runs and strategic planning
-- ============================================================================

CREATE TABLE research_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    requested_by uuid NOT NULL REFERENCES app_users(id) ON DELETE RESTRICT,
    question text NOT NULL,
    scope jsonb NOT NULL,
    depth varchar(24) NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'queued',
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    methodology_version text NOT NULL,
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at)
);

CREATE TABLE research_steps (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    research_run_id uuid NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    step_no integer NOT NULL CHECK (step_no > 0),
    action_type varchar(40) NOT NULL,
    query text,
    result_summary text,
    status varchar(24) NOT NULL,
    started_at timestamptz,
    finished_at timestamptz,
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at),
    UNIQUE (research_run_id, step_no)
);

CREATE TABLE research_evidence (
    research_run_id uuid NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    evidence_item_id uuid NOT NULL REFERENCES evidence_items(id) ON DELETE RESTRICT,
    role varchar(32) NOT NULL,
    relevance numeric(5,4) CHECK (relevance IS NULL OR relevance BETWEEN 0 AND 1),
    PRIMARY KEY (research_run_id, evidence_item_id, role)
);

CREATE TABLE research_reports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    research_run_id uuid NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    version_no integer NOT NULL CHECK (version_no > 0),
    title text NOT NULL,
    body_markdown text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    supersedes_report_id uuid REFERENCES research_reports(id) ON DELETE SET NULL,
    UNIQUE (research_run_id, version_no)
);

CREATE TABLE scenario_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    requested_by uuid NOT NULL REFERENCES app_users(id) ON DELETE RESTRICT,
    question text NOT NULL,
    scope jsonb NOT NULL,
    horizon_start date,
    horizon_end date,
    baseline_as_of timestamptz NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'queued',
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    model_methodology_version text NOT NULL,
    CHECK (horizon_end IS NULL OR horizon_start IS NULL OR horizon_end >= horizon_start)
);

CREATE TABLE scenario_assumptions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    scenario_run_id uuid NOT NULL REFERENCES scenario_runs(id) ON DELETE CASCADE,
    parameter_key varchar(120) NOT NULL,
    parameter_value jsonb NOT NULL,
    assumption_type varchar(32) NOT NULL,
    source_claim_id uuid REFERENCES claims(id) ON DELETE SET NULL,
    user_supplied boolean NOT NULL DEFAULT false,
    description text,
    UNIQUE (scenario_run_id, parameter_key)
);

CREATE TABLE scenario_outputs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    scenario_run_id uuid NOT NULL REFERENCES scenario_runs(id) ON DELETE CASCADE,
    scenario_key varchar(80) NOT NULL,
    title text NOT NULL,
    narrative text NOT NULL,
    probability numeric(5,4) CHECK (probability IS NULL OR probability BETWEEN 0 AND 1),
    probability_method text,
    uncertainty jsonb NOT NULL DEFAULT '{}'::jsonb,
    risk_summary text,
    created_at timestamptz NOT NULL DEFAULT now(),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    CHECK (probability IS NULL OR probability_method IS NOT NULL),
    UNIQUE (scenario_run_id, scenario_key)
);

CREATE TABLE scenario_output_evidence (
    scenario_output_id uuid NOT NULL REFERENCES scenario_outputs(id) ON DELETE CASCADE,
    evidence_item_id uuid NOT NULL REFERENCES evidence_items(id) ON DELETE RESTRICT,
    role varchar(32) NOT NULL,
    PRIMARY KEY (scenario_output_id, evidence_item_id, role)
);

CREATE TABLE planning_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid REFERENCES workspaces(id) ON DELETE SET NULL,
    requested_by uuid NOT NULL REFERENCES app_users(id) ON DELETE RESTRICT,
    objective text NOT NULL,
    constraints jsonb NOT NULL DEFAULT '{}'::jsonb,
    resources jsonb NOT NULL DEFAULT '{}'::jsonb,
    horizon_start date,
    horizon_end date,
    baseline_as_of timestamptz NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'queued',
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    CHECK (horizon_end IS NULL OR horizon_start IS NULL OR horizon_end >= horizon_start)
);

CREATE TABLE planning_options (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    planning_run_id uuid NOT NULL REFERENCES planning_runs(id) ON DELETE CASCADE,
    option_key varchar(80) NOT NULL,
    title text NOT NULL,
    description text,
    action_sequence jsonb NOT NULL DEFAULT '[]'::jsonb,
    required_resources jsonb NOT NULL DEFAULT '{}'::jsonb,
    dependencies jsonb NOT NULL DEFAULT '[]'::jsonb,
    success_factors jsonb NOT NULL DEFAULT '[]'::jsonb,
    risks jsonb NOT NULL DEFAULT '[]'::jsonb,
    side_effects jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (planning_run_id, option_key)
);

CREATE TABLE planning_evaluations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    planning_option_id uuid NOT NULL REFERENCES planning_options(id) ON DELETE CASCADE,
    criterion varchar(80) NOT NULL,
    score numeric(12,4),
    uncertainty jsonb NOT NULL DEFAULT '{}'::jsonb,
    rationale text NOT NULL,
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- ============================================================================
-- 13. Taxonomies and tags
-- ============================================================================

CREATE TABLE taxonomies (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code varchar(80) NOT NULL UNIQUE,
    name text NOT NULL,
    version varchar(40) NOT NULL,
    description text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (code, version)
);

CREATE TABLE taxonomy_terms (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    taxonomy_id uuid NOT NULL REFERENCES taxonomies(id) ON DELETE CASCADE,
    parent_term_id uuid REFERENCES taxonomy_terms(id) ON DELETE RESTRICT,
    code varchar(120) NOT NULL,
    label text NOT NULL,
    description text,
    valid_from date,
    valid_to date,
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
    UNIQUE (taxonomy_id, code)
);

CREATE TABLE object_tags (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    object_type varchar(40) NOT NULL,
    object_id uuid NOT NULL,
    taxonomy_term_id uuid NOT NULL REFERENCES taxonomy_terms(id) ON DELETE RESTRICT,
    assigned_by varchar(24) NOT NULL CHECK (assigned_by IN ('human','rule','model','import')),
    confidence numeric(5,4) CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    model_run_id uuid REFERENCES model_runs(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (object_type, object_id, taxonomy_term_id)
);

-- ============================================================================
-- 14. Cross-domain indexes
-- ============================================================================

CREATE INDEX ix_audit_object_time ON audit_log (object_type, object_id, created_at DESC);
CREATE INDEX ix_review_queue ON review_tasks (status, priority DESC, created_at);
CREATE INDEX ix_review_object ON review_tasks (object_type, object_id);

CREATE INDEX ix_sources_status_type ON sources (status, source_type);
CREATE INDEX ix_endpoints_source_enabled ON source_endpoints (source_id, is_enabled);
CREATE INDEX ix_fetch_source_started ON fetch_runs (source_id, started_at DESC);
CREATE INDEX ix_fetch_status_started ON fetch_runs (status, started_at);
CREATE INDEX ix_raw_source_fetched ON raw_objects (source_id, fetched_at DESC);
CREATE INDEX ix_raw_sha256 ON raw_objects (sha256);
CREATE INDEX ix_raw_external_id ON raw_objects (source_id, external_id) WHERE external_id IS NOT NULL;

CREATE INDEX ix_documents_source_seen ON documents (source_id, first_seen_at DESC);
CREATE UNIQUE INDEX uq_documents_source_canonical_url
    ON documents (source_id, lower(canonical_url))
    WHERE canonical_url IS NOT NULL;
CREATE INDEX ix_doc_versions_doc_captured ON document_versions (document_id, captured_at DESC);
CREATE INDEX ix_doc_versions_hash ON document_versions (content_hash);
CREATE INDEX ix_chunks_version_index ON document_chunks (document_version_id, chunk_index);
CREATE INDEX ix_jobs_ready ON processing_jobs (priority DESC, available_at)
    WHERE status = 'queued';
CREATE INDEX ix_model_runs_task_started ON model_runs (task_type, started_at DESC);

CREATE INDEX ix_entities_type_status ON entities (entity_type, lifecycle_status);
CREATE INDEX ix_entities_name_trgm ON entities USING gin (canonical_name gin_trgm_ops);
CREATE INDEX ix_entity_names_normalized ON entity_names (normalized_name, language);
CREATE INDEX ix_entity_names_entity_type ON entity_names (entity_id, name_type);
CREATE INDEX ix_entity_identifiers_lookup ON entity_identifiers (scheme, identifier_value);
CREATE INDEX ix_entity_mentions_version ON entity_mentions (document_version_id);
CREATE INDEX ix_entity_mentions_entity ON entity_mentions (entity_id) WHERE entity_id IS NOT NULL;

CREATE INDEX ix_places_parent ON places (parent_place_id);
CREATE INDEX ix_places_country_type ON places (country_code, place_type);
CREATE INDEX ix_places_name_trgm ON places USING gin (canonical_name gin_trgm_ops);
CREATE INDEX ix_place_names_lookup ON place_names (name, language);
CREATE INDEX ix_place_geometries_geom ON place_geometries USING gist (geom);
CREATE INDEX ix_boundary_versions_geom ON boundary_versions USING gist (geom);

CREATE INDEX ix_events_type_status ON events (event_type, event_status);
CREATE INDEX ix_events_title_trgm ON events USING gin (canonical_title gin_trgm_ops);
CREATE INDEX ix_event_versions_time ON event_versions (occurred_from, occurred_to);
CREATE INDEX ix_event_documents_doc ON event_documents (document_version_id);
CREATE INDEX ix_event_participants_entity ON event_participants (entity_id, event_id);
CREATE INDEX ix_event_participants_role ON event_participants (event_id, participant_role);
CREATE INDEX ix_event_locations_geom ON event_locations USING gist (geom);
CREATE INDEX ix_event_locations_place ON event_locations (place_id);
CREATE INDEX ix_storyline_events_event ON storyline_events (event_id);
CREATE INDEX ix_event_relations_from ON event_relations (from_event_id, relation_type);
CREATE INDEX ix_event_relations_to ON event_relations (to_event_id, relation_type);

CREATE INDEX ix_claims_status_reviewed ON claims (status, last_reviewed_at DESC);
CREATE INDEX ix_claim_entities_entity ON claim_entities (entity_id);
CREATE INDEX ix_claim_events_event ON claim_events (event_id);
CREATE INDEX ix_claim_places_place ON claim_places (place_id);
CREATE INDEX ix_evidence_doc_version ON evidence_items (document_version_id);
CREATE INDEX ix_evidence_raw_object ON evidence_items (raw_object_id);
CREATE INDEX ix_claim_evidence_evidence ON claim_evidence (evidence_item_id);
CREATE INDEX ix_claim_reviews_claim_time ON claim_reviews (claim_id, reviewed_at DESC);
CREATE INDEX ix_relationship_subject_type ON relationship_assertions (subject_entity_id, relationship_type_id);
CREATE INDEX ix_relationship_object_type ON relationship_assertions (object_entity_id, relationship_type_id);
CREATE INDEX ix_relationship_evidence_evidence ON relationship_evidence (evidence_item_id);
CREATE INDEX ix_entity_geographies_place ON entity_geographies (place_id);

CREATE INDEX ix_observations_indicator_place_period
    ON observations (indicator_id, place_id, period_start DESC);
CREATE INDEX ix_observations_entity_indicator_period
    ON observations (entity_id, indicator_id, period_start DESC);
CREATE INDEX ix_observations_ingested ON observations (ingested_at DESC);
CREATE INDEX ix_eo_products_footprint ON earth_observation_products USING gist (footprint);
CREATE INDEX ix_eo_products_acquired_type ON earth_observation_products (acquired_from, product_type);
CREATE INDEX ix_orbital_asset_epoch ON orbital_element_sets (satellite_asset_id, epoch DESC);
CREATE INDEX ix_transport_nodes_geom ON transport_nodes USING gist (geom);
CREATE INDEX ix_transport_corridors_geom ON transport_corridors USING gist (geom);
CREATE INDEX ix_transport_obs_node_period ON transport_observations (node_id, period_start DESC)
    WHERE node_id IS NOT NULL;
CREATE INDEX ix_transport_obs_corridor_period ON transport_observations (corridor_id, period_start DESC)
    WHERE corridor_id IS NOT NULL;
CREATE INDEX ix_crisis_alerts_area ON crisis_alerts USING gist (area);
CREATE INDEX ix_crisis_alerts_type_issued ON crisis_alerts (alert_type, issued_at DESC);
CREATE INDEX ix_crisis_alerts_status_severity ON crisis_alerts (alert_status, severity);

CREATE INDEX ix_change_detections_rule_time ON change_detections (rule_id, detected_at DESC);
CREATE INDEX ix_change_detections_object ON change_detections (object_type, object_id, detected_at DESC);
CREATE INDEX ix_alerts_status_created ON alerts (status, created_at DESC, importance DESC);
CREATE INDEX ix_alert_deliveries_pending ON alert_deliveries (scheduled_at)
    WHERE status = 'pending';

CREATE INDEX ix_research_runs_workspace_created ON research_runs (workspace_id, created_at DESC);
CREATE INDEX ix_scenario_runs_workspace_created ON scenario_runs (workspace_id, created_at DESC);
CREATE INDEX ix_planning_runs_workspace_created ON planning_runs (workspace_id, created_at DESC);
CREATE INDEX ix_object_tags_object ON object_tags (object_type, object_id);
CREATE INDEX ix_taxonomy_terms_parent ON taxonomy_terms (parent_term_id);

-- ============================================================================
-- 15. Temporal exclusion constraints
-- These prevent two rows for the same logical object from being simultaneously
-- valid AND simultaneously recorded. They intentionally apply only where
-- valid_from is known.
-- ============================================================================

ALTER TABLE entity_versions
    ADD CONSTRAINT ex_entity_versions_bitemporal
    EXCLUDE USING gist (
        entity_id WITH =,
        tstzrange(valid_from, COALESCE(valid_to, 'infinity'::timestamptz), '[)') WITH &&,
        tstzrange(recorded_from, COALESCE(recorded_to, 'infinity'::timestamptz), '[)') WITH &&
    ) WHERE (valid_from IS NOT NULL);

ALTER TABLE place_geometries
    ADD CONSTRAINT ex_place_geometries_bitemporal
    EXCLUDE USING gist (
        place_id WITH =,
        tstzrange(valid_from, COALESCE(valid_to, 'infinity'::timestamptz), '[)') WITH &&,
        tstzrange(recorded_from, COALESCE(recorded_to, 'infinity'::timestamptz), '[)') WITH &&
    ) WHERE (valid_from IS NOT NULL);

ALTER TABLE relationship_assertions
    ADD CONSTRAINT ex_relationships_bitemporal
    EXCLUDE USING gist (
        subject_entity_id WITH =,
        relationship_type_id WITH =,
        object_entity_id WITH =,
        tstzrange(valid_from, COALESCE(valid_to, 'infinity'::timestamptz), '[)') WITH &&,
        tstzrange(recorded_from, COALESCE(recorded_to, 'infinity'::timestamptz), '[)') WITH &&
    ) WHERE (valid_from IS NOT NULL);

-- ============================================================================
-- 16. updated_at triggers
-- ============================================================================

CREATE TRIGGER trg_sources_updated_at
BEFORE UPDATE ON sources FOR EACH ROW EXECUTE FUNCTION osint.set_updated_at();

CREATE TRIGGER trg_entities_updated_at
BEFORE UPDATE ON entities FOR EACH ROW EXECUTE FUNCTION osint.set_updated_at();

CREATE TRIGGER trg_places_updated_at
BEFORE UPDATE ON places FOR EACH ROW EXECUTE FUNCTION osint.set_updated_at();

CREATE TRIGGER trg_events_updated_at
BEFORE UPDATE ON events FOR EACH ROW EXECUTE FUNCTION osint.set_updated_at();

CREATE TRIGGER trg_monitoring_rules_updated_at
BEFORE UPDATE ON monitoring_rules FOR EACH ROW EXECUTE FUNCTION osint.set_updated_at();

COMMIT;

-- ============================================================================
-- 17. Operational notes
-- ============================================================================
-- 1) Set application search_path to: osint, public.
-- 2) Apply row-level security before exposing multi-workspace data to users.
-- 3) Do not store provider credentials in auth_secret_ref; store only secret-manager references.
-- 4) Store original documents/media/rasters in object storage; keep hashes and URIs here.
-- 5) Do not treat AIS/ADS-B gaps as proof that no vessel/aircraft exists.
-- 6) Keep transport observations aggregated and apply source-specific legal/retention policies.
-- 7) Scenario and planning rows must only be created by explicit user-requested runs.
-- 8) The embedding column has no fixed dimension until the selected model is frozen.
-- 9) Add HNSW/IVFFlat vector indexes only after selecting model dimensions and measuring query load.
-- 10) Partition high-volume append-only tables only after measuring volume and query patterns.